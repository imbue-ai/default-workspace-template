"""Parse mngr's common transcript of a grok agent into the web-UI event schema.

mngr's grok plugin writes one append-only file per agent, ``events/grok/common_transcript/events.jsonl``
under the agent's state dir: a ``header`` line, then ``step`` and ``observation`` records in the order
they were written. Grok Build 2.x's own session files hold no tool results, times or ids, so this file,
which mngr builds from them and from grok's hooks, is what the chat reads.

    user step          -> ``user_message``
    system step        -> a notice; a compaction's step -> the "Context was compacted" status
    agent step         -> ``assistant_message``: one for its text, then one for its tool calls; the text of a step
                          whose ``extra.tool_call_ids`` names calls already read goes into the event of those calls,
                          ahead of them
    observation        -> one ``tool_result`` per result, joined to its call by ``tool_call_id``; the result of a
                          call grok did not run (``is_permission_denied`` or ``is_result_missing``) says why, with
                          the reason the workspace's guards recorded for the call when they refused it. A ``Task``
                          call's result names the subagent's session (``extra.subagent_session_id``) and type
                          (``extra.subagent_type``), and its call's event comes again ahead of it, linked to that
                          session.

A step's ``extra.session_id`` names its grok session, and ``extra.parent_session_id`` marks a subagent's.
The agent step that ends a turn carries ``extra.finish_reason`` in grok's own words: ``end_turn``, a
cancel's reason, or a failure's error with ``extra.error_details``. A failed turn becomes an error message
of its own, and the calls a top-level turn left without a result when it ended any other way than
``end_turn`` get an interrupted result, which the call's own result replaces if mngr writes it later.

Event ids start with mngr's record ids, which name the agent, the session and the line, so a re-read
never duplicates an event; a tool result's id is that of its call's step and the call's place in it.
"""

import json
import re
from pathlib import Path
from typing import Any
from typing import Final

from loguru import logger
from pydantic import Field

from imbue.chat.compaction_status import CONTEXT_COMPACTED_CONTENT
from imbue.chat.harnesses.auth_errors import is_auth_error_text
from imbue.chat.harnesses.error_patterns import USAGE_LIMIT_KIND
from imbue.chat.harnesses.error_patterns import classify_api_error
from imbue.chat.harnesses.error_patterns import is_provider_fault
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.events import failed_turn_text
from imbue.chat.harnesses.grok.tool_labels import SHELL_TOOL_NAME
from imbue.chat.harnesses.grok.tool_labels import SUBAGENT_TOOL_NAME
from imbue.chat.harnesses.grok.tool_labels import action_note
from imbue.chat.harnesses.grok.tool_labels import action_parts
from imbue.chat.harnesses.grok.tool_labels import shell_command
from imbue.chat.harnesses.grok.tool_labels import tool_labels
from imbue.chat.harnesses.message_display import stamp_user_message_display
from imbue.chat.harnesses.tool_output import classify_tool_call_display
from imbue.chat.harnesses.tool_output import error_snippet
from imbue.chat.harnesses.tool_output import is_pure_tk_lifecycle_command
from imbue.chat.harnesses.tool_output import is_tk_lifecycle_anywhere
from imbue.chat.harnesses.tool_output import stamp_echoed_requests
from imbue.chat.harnesses.tool_output import stamp_memory_files
from imbue.chat.harnesses.tool_output import tk_stamp
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure

TRANSCRIPT_RELATIVE_PATH: Final[Path] = Path("events") / "grok" / "common_transcript" / "events.jsonl"
# Where the workspace's grok guards record each call they refuse, one JSON line each:
# ``{"session_id": ..., "tool_use_id": ..., "reason": ...}``.
GUARD_REFUSALS_FILENAME: Final[str] = "grok_policy_refusals.jsonl"
SOURCE: Final[str] = "grok/common_transcript"
# The lane of every top-level session's events; a subagent session's lane is its session id.
MAIN_LANE_ID: Final[str] = "main"

_UNKNOWN_MODEL: Final[str] = "unknown"

# Grok's tools that only read files: reading a memory does not name it for the memory recorder.
_READ_ONLY_TOOL_NAMES: Final[frozenset[str]] = frozenset({"Read", "Grep", "Glob"})
# How grok names the end of a turn that ran to its end.
_COMPLETED_FINISH_REASON: Final[str] = "end_turn"
# How grok names a turn that failed because the credential was rejected.
_AUTH_FAILED_FINISH_REASON: Final[str] = "authentication_failed"
# Grok Build's details for a spent plan (2.0.13), which it otherwise names `rate_limit` like a throttle.
_USAGE_LIMIT_DETAILS_RE: Final[re.Pattern[str]] = re.compile(r"hit your usage limit", re.IGNORECASE)
# Grok's names for a failed turn's error, as the shared API-error kinds.
_API_ERROR_KIND_BY_FINISH_REASON: Final[dict[str, str]] = {
    "rate_limit": "rate_limit",
    "invalid_request": "invalid_request",
}
_INTERRUPTED_SNIPPET: Final[str] = "Interrupted."
_PERMISSION_DENIED_TEXT: Final[str] = "Denied by a workspace rule."
_GUARD_BLOCKED_LEAD: Final[str] = "Blocked by a workspace guard"
# How most of the guards' reasons begin, which ``_GUARD_BLOCKED_LEAD`` already says.
_GUARD_REASON_LEAD: Final[str] = "Blocked:"
_NO_RESULT_TEXT: Final[str] = "Grok gave no result for this call."
# The lead of the notice a system step becomes: the harness whose own text it is.
_SYSTEM_STEP_LABEL: Final[str] = "Grok Build"


class _TrackedCall(FrozenModel):
    """A tool call an agent step made."""

    tool_name: str = Field(description="The tool the call invokes")
    calls_event_id: str = Field(description="The id of the assistant_message event holding the call")
    result_event_id: str = Field(description="The id of the call's tool_result event")


class _TurnFailure(FrozenModel):
    """How a failed turn reads in the chat."""

    text: str = Field(description="Grok's details of the failure, or its name for the error when it gave none")
    is_auth_error: bool = Field(description="Whether the credential was rejected")
    api_error_kind: str | None = Field(description="The shared API-error kind, when grok's error has one")


@pure
def transcript_path(agent_state_dir: Path) -> Path:
    return agent_state_dir / TRANSCRIPT_RELATIVE_PATH


@pure
def guard_refusals_path(agent_state_dir: Path) -> Path:
    return agent_state_dir / GUARD_REFUSALS_FILENAME


def parse_guard_refusals(text: str) -> dict[tuple[str, str], str]:
    """Each refusal's reason by its session id and call id; a line that is not a whole refusal is skipped."""
    reasons: dict[tuple[str, str], str] = {}
    for line in text.splitlines():
        try:
            refusal = _as_dict(json.loads(line))
        except json.JSONDecodeError as e:
            logger.warning("Skipping a grok guard refusal line that is not JSON: {}", e)
            continue
        session_id = _as_text(refusal.get("session_id"))
        tool_use_id = _as_text(refusal.get("tool_use_id"))
        reason = _as_text(refusal.get("reason"))
        if session_id is not None and tool_use_id is not None and reason is not None:
            reasons[(session_id, tool_use_id)] = reason
    return reasons


@pure
def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


@pure
def _as_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


@pure
def _message_text(record: dict[str, Any]) -> str:
    message = record.get("message")
    return message if isinstance(message, str) else ""


@pure
def _record_extra(record: dict[str, Any]) -> dict[str, Any]:
    """The ``extra`` that names a record's session: a step's own, an observation's first result's."""
    if record.get("type") != "observation":
        return _as_dict(record.get("extra"))
    results = record.get("results")
    return _as_dict(_as_dict(results[0]).get("extra")) if isinstance(results, list) and results else {}


@pure
def lane_id_of_record(record: dict[str, Any]) -> str:
    """The lane a record's events belong to: a subagent session's own, the main lane for a top-level session."""
    extra = _record_extra(record)
    session_id = _as_text(extra.get("session_id"))
    if _as_text(extra.get("parent_session_id")) is not None and session_id is not None:
        return session_id
    return MAIN_LANE_ID


@pure
def _tool_calls_event_id(event_id: str) -> str:
    return f"{event_id}-tools"


@pure
def _error_event_id(event_id: str) -> str:
    return f"{event_id}-error"


@pure
def _call_result_event_id(step_event_id: str, call_index: int) -> str:
    return f"{step_event_id}-result-{call_index}"


@pure
def _raw_input(tool_call: dict[str, Any]) -> str:
    return json.dumps(_as_dict(tool_call.get("arguments")), indent=2)


@pure
def _labelled_tool_call(tool_call: dict[str, Any]) -> dict[str, Any]:
    """A common-transcript tool call carrying its own human labels; its input stays off the event."""
    tool_name = str(tool_call.get("function_name") or "")
    tool_input = _as_dict(tool_call.get("arguments"))
    raw_input = _raw_input(tool_call)
    header_label, caption_label = tool_labels(tool_name, tool_input)
    action_verb, action_target = action_parts(tool_name, tool_input)
    labelled: dict[str, Any] = {
        "tool_call_id": str(tool_call.get("tool_call_id") or ""),
        "tool_name": tool_name,
        "input_chars": len(raw_input),
        "header_label": header_label,
        "caption_label": caption_label,
        "action_verb": action_verb,
    }
    if action_target:
        labelled["action_target"] = action_target
    note = action_note(tool_name, tool_input)
    if note:
        labelled["action_note"] = note
    command = shell_command(tool_name, tool_input)
    is_pure_tk = command is not None and is_pure_tk_lifecycle_command(command)
    display = classify_tool_call_display(is_pure_tk=is_pure_tk, raw_input=raw_input)
    if display is not None:
        labelled["display"] = display.value
    if command is not None and is_tk_lifecycle_anywhere(command):
        labelled["tk_command"] = command
    if tool_name not in _READ_ONLY_TOOL_NAMES:
        stamp_memory_files(labelled, raw_input)
    description = _as_text(tool_input.get("description"))
    if tool_name == SUBAGENT_TOOL_NAME and description is not None:
        labelled["description"] = description
    return labelled


@pure
def _usage(record: dict[str, Any]) -> dict[str, Any] | None:
    metrics = record.get("metrics")
    if not isinstance(metrics, dict):
        return None
    return {
        "input_tokens": metrics.get("prompt_tokens"),
        "output_tokens": metrics.get("completion_tokens"),
        "cache_read_tokens": metrics.get("cached_tokens"),
        "cache_write_tokens": _as_dict(metrics.get("extra")).get("cache_creation_tokens"),
    }


@pure
def _turn_failure(finish_reason: str | None, error_details: str | None) -> _TurnFailure | None:
    """How the turn failed, or None for a turn that ended any other way.

    Only a failed turn carries ``error_details``; one without them is told by grok's name for its error.
    """
    if finish_reason is None:
        return None
    is_auth_error = finish_reason == _AUTH_FAILED_FINISH_REASON or is_auth_error_text(error_details or "")
    # Grok names a spent plan and a throttle both `rate_limit`; only its details tell them apart.
    if is_auth_error:
        api_error_kind = None
    elif _USAGE_LIMIT_DETAILS_RE.search(error_details or ""):
        api_error_kind = USAGE_LIMIT_KIND
    else:
        api_error_kind = _API_ERROR_KIND_BY_FINISH_REASON.get(finish_reason) or classify_api_error(error_details or "")
    if error_details is None and not is_auth_error and api_error_kind is None:
        return None
    return _TurnFailure(
        text=error_details or finish_reason, is_auth_error=is_auth_error, api_error_kind=api_error_kind
    )


def _result_output(tool_name: str, content: Any, exit_code: int | None) -> str:
    """A result's text as the chat shows it: a finished shell command's output, led by its exit code when it failed.

    Grok gives a command that ran to its end as ``{"output": "...", "exitCode": 0}``, which mngr records with the
    exit code beside it.
    """
    text = content if isinstance(content, str) else ""
    if tool_name != SHELL_TOOL_NAME or exit_code is None:
        return text
    try:
        output = _as_dict(json.loads(text)).get("output")
    except json.JSONDecodeError as e:
        logger.warning("A grok shell result with an exit code is not JSON, showing it as it is: {}", e)
        return text
    if isinstance(output, str):
        text = output
    return f"Exit code {exit_code}\n{text}" if exit_code != 0 else text


@pure
def _exit_code(result_extra: dict[str, Any]) -> int | None:
    exit_code = result_extra.get("exit_code")
    return exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None


@pure
def _not_run_text(result: dict[str, Any], guard_refusal_reasons: dict[tuple[str, str], str]) -> str | None:
    """What the chat says of a call grok did not run, or None for a call that ran."""
    result_extra = _as_dict(result.get("extra"))
    if result_extra.get("is_permission_denied") is True:
        return _PERMISSION_DENIED_TEXT
    if result_extra.get("is_result_missing") is not True:
        return None
    session_id = _as_text(result_extra.get("session_id")) or ""
    reason = guard_refusal_reasons.get((session_id, str(result.get("source_call_id") or "")))
    if reason is None:
        return _NO_RESULT_TEXT
    return f"{_GUARD_BLOCKED_LEAD}: {reason.removeprefix(_GUARD_REASON_LEAD).lstrip()}"


def _result_text(result: dict[str, Any], not_run_text: str | None) -> str:
    """A result's output as the chat shows it: what it says of a call grok did not run, else the call's output."""
    if not_run_text is not None:
        return not_run_text
    result_extra = _as_dict(result.get("extra"))
    return _result_output(str(result_extra.get("tool_name") or ""), result.get("content"), _exit_code(result_extra))


class GrokTranscriptParser(MutableModel):
    """Turns a grok agent's common transcript into chat events, one record at a time, in file order."""

    calls_by_session_id: dict[str, dict[str, _TrackedCall]] = Field(
        default_factory=dict, description="Each session's tool calls, by call id"
    )
    open_call_ids_by_session_id: dict[str, list[str]] = Field(
        default_factory=dict, description="Each top-level session's calls with no result yet, oldest first"
    )
    subagent_metadata_by_session_id: dict[str, dict[str, str]] = Field(
        default_factory=dict,
        description="The type and description of each subagent session a Task call's result named",
    )
    tool_calls_event_by_id: dict[str, dict[str, Any]] = Field(
        default_factory=dict, description="Each assistant_message event that holds tool calls, as last emitted, by id"
    )
    guard_refusal_reasons: dict[tuple[str, str], str] = Field(
        default_factory=dict, description="The reason the workspace's guards gave for each call they refused"
    )

    def parse_record(self, record: dict[str, Any]) -> list[dict[str, Any]]:
        """The events one record becomes, in order; none for the header or a record with no id."""
        event_id = _as_text(record.get("event_id"))
        if event_id is None:
            return []
        record_type = record.get("type")
        if record_type == "observation":
            return self._parse_observation(record, event_id)
        if record_type != "step":
            return []
        source = record.get("source")
        if source == "user":
            return [_user_event(record, event_id)]
        if source == "system":
            return [_system_event(record, event_id)]
        if source == "agent":
            return self._parse_agent_step(record, event_id)
        return []

    def _parse_agent_step(self, record: dict[str, Any], event_id: str) -> list[dict[str, Any]]:
        extra = _as_dict(record.get("extra"))
        session_id = _as_text(extra.get("session_id"))
        is_top_level = _as_text(extra.get("parent_session_id")) is None
        text = _message_text(record)
        raw_tool_calls = [call for call in record.get("tool_calls") or () if isinstance(call, dict)]
        tool_calls = [_labelled_tool_call(call) for call in raw_tool_calls]
        finish_reason = _as_text(extra.get("finish_reason"))
        failure = _turn_failure(finish_reason, _as_text(extra.get("error_details")))
        narrated_event = None if raw_tool_calls else self._narrate_calls(session_id, extra.get("tool_call_ids"), text)

        tools_event_id = _tool_calls_event_id(event_id) if text else event_id

        events: list[dict[str, Any]] = []
        if text and narrated_event is None:
            events.append(_assistant_event(record, event_id, text=text, tool_calls=[]))
        if tool_calls:
            tools_event = _assistant_event(record, tools_event_id, text="", tool_calls=tool_calls)
            self.tool_calls_event_by_id[tools_event_id] = tools_event
            events.append(tools_event)
        if failure is not None:
            failure_event = _assistant_event(
                record, _error_event_id(event_id) if events else event_id, text=failure.text, tool_calls=[]
            )
            failure_event["is_auth_error"] = failure.is_auth_error
            failure_event["is_api_error"] = not failure.is_auth_error
            failure_event["api_error_kind"] = failure.api_error_kind
            failure_event["is_provider_fault"] = is_provider_fault(failure.api_error_kind)
            failure_event.update(failed_turn_text(failure.text, is_api_error=not failure.is_auth_error).model_dump())
            events.append(failure_event)
        if events:
            events[-1]["stop_reason"] = finish_reason
            events[-1]["usage"] = _usage(record)
        if narrated_event is not None:
            events.insert(0, narrated_event)

        if session_id is None:
            return events
        calls = self.calls_by_session_id.setdefault(session_id, {})
        for index, tool_call in enumerate(tool_calls):
            calls[tool_call["tool_call_id"]] = _TrackedCall(
                tool_name=tool_call["tool_name"],
                calls_event_id=tools_event_id,
                result_event_id=_call_result_event_id(event_id, index),
            )
        if not is_top_level:
            return events
        open_call_ids = self.open_call_ids_by_session_id.setdefault(session_id, [])
        open_call_ids.extend(tool_call["tool_call_id"] for tool_call in tool_calls)
        if finish_reason is None:
            return events
        del self.open_call_ids_by_session_id[session_id]
        if finish_reason != _COMPLETED_FINISH_REASON:
            events.extend(_interrupted_result_event(record, call_id, calls[call_id]) for call_id in open_call_ids)
        return events

    def _narrate_calls(self, session_id: str | None, tool_call_ids: Any, text: str) -> dict[str, Any] | None:
        """The event of the calls ``tool_call_ids`` names with ``text`` ahead of them, or None when no such call was
        read. Grok writes a message's text as its tool ends, after the calls it leads."""
        if not text or not isinstance(tool_call_ids, list):
            return None
        calls = self.calls_by_session_id.get(session_id or "", {})
        tracked = next((calls[call_id] for call_id in tool_call_ids if call_id in calls), None)
        if tracked is None:
            return None
        narrated_event = {**self.tool_calls_event_by_id[tracked.calls_event_id], "text": text}
        self.tool_calls_event_by_id[tracked.calls_event_id] = narrated_event
        return narrated_event

    def _link_subagent(
        self, call: _TrackedCall, tool_call_id: str, result_extra: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The event of a ``Task`` call whose result named its subagent's session, with the call linked to that
        session, or None for a result that names none."""
        session_id = _as_text(result_extra.get("subagent_session_id"))
        if session_id is None:
            return None
        calls_event = self.tool_calls_event_by_id[call.calls_event_id]
        (labelled,) = [labelled for labelled in calls_event["tool_calls"] if labelled["tool_call_id"] == tool_call_id]
        metadata = {
            "agent_type": _as_text(result_extra.get("subagent_type")) or "",
            "description": str(labelled.get("description") or ""),
        }
        self.subagent_metadata_by_session_id[session_id] = metadata
        linked = {**labelled, "subagent_metadata": {**metadata, "session_id": session_id}}
        linked_event = {
            **calls_event,
            "tool_calls": [linked if each is labelled else each for each in calls_event["tool_calls"]],
        }
        self.tool_calls_event_by_id[call.calls_event_id] = linked_event
        return linked_event

    def _parse_observation(self, record: dict[str, Any], event_id: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for index, result in enumerate(record.get("results") or ()):
            if not isinstance(result, dict):
                continue
            tool_call_id = _as_text(result.get("source_call_id"))
            if tool_call_id is None:
                continue
            result_extra = _as_dict(result.get("extra"))
            session_id = _as_text(result_extra.get("session_id")) or ""
            call = self.calls_by_session_id.get(session_id, {}).get(tool_call_id)
            open_call_ids = self.open_call_ids_by_session_id.get(session_id, [])
            if tool_call_id in open_call_ids:
                open_call_ids.remove(tool_call_id)
            linked_event = None if call is None else self._link_subagent(call, tool_call_id, result_extra)
            if linked_event is not None:
                events.append(linked_event)
            result_event_id = call.result_event_id if call is not None else f"{event_id}-{index}"
            events.append(
                _tool_result_event(record, result_event_id, tool_call_id, result, self.guard_refusal_reasons)
            )
        return events


@pure
def _base_event(record: dict[str, Any], event_id: str, event_type: str) -> dict[str, Any]:
    event: dict[str, Any] = {
        "timestamp": str(record.get("timestamp") or ""),
        "type": event_type,
        "event_id": event_id,
        "source": SOURCE,
        "message_uuid": event_id,
    }
    session_id = _as_text(_record_extra(record).get("session_id"))
    if session_id is not None:
        event["session_id"] = session_id
    return event


def _user_event(record: dict[str, Any], event_id: str) -> dict[str, Any]:
    content = _message_text(record)
    event = _base_event(record, event_id, "user_message")
    event["role"] = "user"
    event["content"] = content
    stamp_user_message_display(event, content)
    return event


@pure
def _system_event(record: dict[str, Any], event_id: str) -> dict[str, Any]:
    """Text grok wrote itself, as a notice; the step of a compaction, as the compacted status."""
    event = _base_event(record, event_id, "user_message")
    event["role"] = "system"
    if _as_dict(_as_dict(record.get("extra")).get("context_management")).get("type") == "compaction":
        event["content"] = CONTEXT_COMPACTED_CONTENT
        event["display"] = DisplayKind.STATUS
        event["non_turn_tail"] = True
        return event
    event["content"] = _message_text(record)
    event["display"] = DisplayKind.NOTICE
    event["display_label"] = _SYSTEM_STEP_LABEL
    return event


@pure
def _assistant_event(
    record: dict[str, Any], event_id: str, *, text: str, tool_calls: list[dict[str, Any]]
) -> dict[str, Any]:
    event = _base_event(record, event_id, "assistant_message")
    event.update(
        {
            "role": "assistant",
            "model": _as_text(record.get("model_name")) or _UNKNOWN_MODEL,
            "text": text,
            "tool_calls": tool_calls,
            "stop_reason": None,
            "usage": None,
            "is_auth_error": False,
            "is_api_error": False,
            "api_error_kind": None,
            "is_provider_fault": False,
            "api_error_message": None,
        }
    )
    return event


def _tool_result_event(
    record: dict[str, Any],
    event_id: str,
    tool_call_id: str,
    result: dict[str, Any],
    guard_refusal_reasons: dict[tuple[str, str], str],
) -> dict[str, Any]:
    """A result as the chat shows it. A call grok did not run says so in its output and gets no error snippet."""
    result_extra = _as_dict(result.get("extra"))
    tool_name = str(result_extra.get("tool_name") or "")
    exit_code = _exit_code(result_extra)
    not_run_text = _not_run_text(result, guard_refusal_reasons)
    output = _result_text(result, not_run_text)
    is_error = result_extra.get("is_error") is True or bool(exit_code)
    event = _base_event(record, event_id, "tool_result")
    event.update(
        {
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "output_chars": len(output),
            "is_error": is_error,
        }
    )
    stamp_echoed_requests(event, output)
    snippet = error_snippet(output) if is_error and not_run_text is None else ""
    if snippet:
        event["error_snippet"] = snippet
    stamped_tk = tk_stamp(output)
    if stamped_tk:
        event["tk_stamp"] = stamped_tk
    return event


@pure
def _interrupted_result_event(record: dict[str, Any], tool_call_id: str, call: _TrackedCall) -> dict[str, Any]:
    event = _base_event(record, call.result_event_id, "tool_result")
    event.update(
        {
            "tool_call_id": tool_call_id,
            "tool_name": call.tool_name,
            "output_chars": 0,
            "is_error": True,
            "error_snippet": _INTERRUPTED_SNIPPET,
        }
    )
    return event


def parse_event_detail(
    event: dict[str, Any], record: dict[str, Any], guard_refusal_reasons: dict[tuple[str, str], str]
) -> dict[str, Any] | None:
    """The full deferred payloads of ``event`` from the record it was read from: an agent step's tool inputs, or
    a result's output. None when the record holds none for it."""
    if event.get("type") == "tool_result" and record.get("type") == "observation":
        for result in record.get("results") or ():
            if isinstance(result, dict) and result.get("source_call_id") == event.get("tool_call_id"):
                output = _result_text(result, _not_run_text(result, guard_refusal_reasons))
                return {"inputs_by_tool_call_id": {}, "output": output, "thinking": None}
        return None
    if event.get("type") != "assistant_message" or not event.get("tool_calls") or record.get("source") != "agent":
        return None
    inputs_by_tool_call_id = {
        str(call["tool_call_id"]): _raw_input(call)
        for call in record.get("tool_calls") or ()
        if isinstance(call, dict) and call.get("tool_call_id")
    }
    return {"inputs_by_tool_call_id": inputs_by_tool_call_id, "output": None, "thinking": None}

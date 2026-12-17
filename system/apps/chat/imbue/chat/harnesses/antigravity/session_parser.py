"""Turn decoded agy ``steps`` (:class:`DecodedStep`) into the shared web-UI event schema.

The antigravity analogue of ``claude_session_parser`` / ``codex_session_parser``: it maps
agy's steps into the exact dict shapes the frontend consumes (``user_message`` /
``assistant_message`` / ``tool_result``), so the transport, the frontend, and the activity
tracker need no antigravity-specific branches.

Two-phase tool emission (the key to a live activity caption -- see the harness spec §5):
a tool step's ``assistant_message`` + ``tool_call`` are emitted as soon as the row appears
(even while ``RUNNING``), but its ``tool_result`` only once the step settles. So during
execution the call is unmatched (= the ``TOOL_RUNNING`` signal, captioned with the tool's
own label) and after, matched (back to ``THINKING``). Event ids are keyed on agy's stable
per-conversation ``idx`` so a row re-decoded across polls (RUNNING -> DONE) supersedes
rather than duplicating.
"""

from __future__ import annotations

import re
from typing import Any
from typing import Final

from imbue.chat.harnesses.antigravity.agy_transcript import DecodedStep
from imbue.chat.harnesses.antigravity.tool_labels import action_note
from imbue.chat.harnesses.antigravity.tool_labels import action_parts
from imbue.chat.harnesses.antigravity.tool_labels import shell_command
from imbue.chat.harnesses.antigravity.tool_labels import tool_labels
from imbue.chat.harnesses.auth_errors import is_auth_error_text
from imbue.chat.harnesses.error_patterns import USAGE_LIMIT_KIND
from imbue.chat.harnesses.events import failed_turn_text
from imbue.chat.harnesses.message_display import stamp_user_message_display
from imbue.chat.harnesses.tool_output import classify_tool_call_display
from imbue.chat.harnesses.tool_output import error_snippet
from imbue.chat.harnesses.tool_output import is_pure_tk_lifecycle_command
from imbue.chat.harnesses.tool_output import is_tk_lifecycle_anywhere
from imbue.chat.harnesses.tool_output import stamp_echoed_requests
from imbue.chat.harnesses.tool_output import stamp_memory_files
from imbue.chat.harnesses.tool_output import tk_stamp

# "common" here means the normalized/common event *form*, matching the
# ``<harness>/common_transcript`` label claude/codex stamp -- not an on-disk file.
SOURCE: Final[str] = "antigravity/common_transcript"

# agy steps carry no per-message model slug; surface the same placeholder codex uses so the
# frontend's non-optional ``model`` field stays populated.
_UNKNOWN_MODEL: Final[str] = "unknown"

# agy's tools that only read files, current and legacy names: reading a memory does not name it for the memory
# recorder.
_READ_ONLY_TOOL_NAMES: Final[frozenset[str]] = frozenset(
    {"read_file", "view_file", "grep_search", "list_dir", "find_by_name"}
)

# Only an explicit human turn becomes a user bubble; USER_IMPLICIT / SYSTEM inputs are
# framework-injected context (history, checkpoints), not a turn.
_HUMAN_SOURCE: Final[str] = "USER_EXPLICIT"

# agy's wording for a model whose quota ran out, from the strings in its binary.
_USAGE_LIMIT_ERROR_RE: Final[re.Pattern[str]] = re.compile(r"exhausted your quota|usage limit reached", re.IGNORECASE)

# agy wraps the human prompt as ``<USER_REQUEST>\n...\n</USER_REQUEST>`` followed by
# ``<ADDITIONAL_METADATA>`` / ``<USER_SETTINGS_CHANGE>`` trailers we strip.
_USER_REQUEST_RE: Final[re.Pattern[str]] = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)


def _clean_user_text(raw: str) -> str:
    match = _USER_REQUEST_RE.search(raw)
    return match.group(1).strip() if match is not None else raw.strip()


def _event_id(step: DecodedStep, suffix: str) -> str:
    return f"{step.conv_id}:{step.idx}:{suffix}"


# Each event is stamped when what it reports happened: a user message when agy recorded it, a
# reply, error or tool result when its step finished, a tool call when it was issued. A step's
# ``created_at`` is only the fallback: on a planner step it is when the model request went out,
# seconds before the reply. The activity fold only moves forward in time, so these stamps must
# rise in stream order; a tool call stamped at its step's ``created_at`` would read older than
# the reply before it and be skipped.
def _finished_at(step: DecodedStep) -> str:
    return step.completed_at or step.created_at


def _issued_at(step: DecodedStep) -> str:
    return step.finished_generating_at or step.created_at


def _user_message(step: DecodedStep) -> list[dict[str, Any]]:
    text = _clean_user_text(step.user_text or "")
    if not text:
        return []
    event_id = _event_id(step, "user")
    event = {
        "timestamp": step.created_at,
        "type": "user_message",
        "event_id": event_id,
        "source": SOURCE,
        "role": "user",
        "content": text,
        "message_uuid": event_id,
    }
    # The shared render decision -- agy gets the same detector table as claude, codex and pi.
    # This is also what stamps ``non_turn_tail``, which the activity path reads to avoid
    # pinning the indicator on a message no reply is coming for (a /model-style command).
    stamp_user_message_display(event, text)
    return [event]


def _assistant_message(
    step: DecodedStep, *, text: str, tool_calls: list[dict[str, str]], suffix: str, timestamp: str
) -> dict[str, Any]:
    event_id = _event_id(step, suffix)
    event: dict[str, Any] = {
        "timestamp": timestamp,
        "type": "assistant_message",
        "event_id": event_id,
        "source": SOURCE,
        "role": "assistant",
        "model": _UNKNOWN_MODEL,
        "text": text,
        "tool_calls": tool_calls,
        "stop_reason": None,
        "usage": None,
        "message_uuid": event_id,
        "is_auth_error": False,
        # The API-error trio the cross-harness contract requires (Response.ts types them as
        # required). Defaulted here so EVERY assistant event carries them; the error-step path
        # below flips ``is_api_error`` and names a usage limit when agy's text says so. agy's
        # store names no other kind, nor whether the provider was at fault, so those stay
        # None/False rather than guessed.
        "is_api_error": False,
        "api_error_kind": None,
        "is_provider_fault": False,
        "api_error_message": None,
    }
    # agy records readable reasoning; only the FLAG is resident (the payload-free wire
    # contract) -- the text itself is served by the detail endpoint's row re-query.
    if step.thinking:
        event["has_thinking"] = True
    return event


def _tool_events(step: DecodedStep) -> list[dict[str, Any]]:
    call = step.tool_call
    assert call is not None
    call_event_id = _event_id(step, "toolcall")
    header_label, caption_label = tool_labels(call.name, call.args, call.tool_action, call.tool_summary)
    action_verb, action_target = action_parts(call.name, call.args)
    tool_call: dict[str, Any] = {
        "tool_call_id": call_event_id,
        "tool_name": call.name,
        "input_chars": len(call.args),
        "header_label": header_label,
        "caption_label": caption_label,
        "action_verb": action_verb,
    }
    if action_target:
        tool_call["action_target"] = action_target
    note = action_note(call.name, call.args, call.tool_summary)
    if note:
        tool_call["action_note"] = note
    # The render decision ships with the call, exactly as it does for claude/codex/pi: a PURE
    # tk lifecycle call is a hidden structural marker rather than work, and a latchkey POST
    # renders as the permission card (recognised from the INPUT, so the card appears while the
    # request is still pending and has no result yet).
    command = shell_command(call.name, call.args)
    is_pure_tk = command is not None and is_pure_tk_lifecycle_command(command)
    display = classify_tool_call_display(is_pure_tk=is_pure_tk, raw_input=call.args)
    if display is not None:
        tool_call["display"] = display.value
    # The step progress view reads step titles/summaries out of a tk lifecycle command
    # itself, so that one command is stamped resident.
    if command is not None and is_tk_lifecycle_anywhere(command):
        tool_call["tk_command"] = command
    if call.name not in _READ_ONLY_TOOL_NAMES:
        stamp_memory_files(tool_call, call.args)
    events: list[dict[str, Any]] = [
        _assistant_message(step, text="", tool_calls=[tool_call], suffix="toolcall", timestamp=_issued_at(step))
    ]
    # The result only exists once the step settles; withholding it while RUNNING is what
    # keeps the call unmatched (= TOOL_RUNNING) during execution.
    if step.is_terminal and step.tool_result_text is not None:
        result_event_id = _event_id(step, "toolresult")
        # The structured facts lifted from the full output, which itself stays off the
        # event (the payload-free wire contract -- see ``harnesses/tool_output``).
        raw_output = step.tool_result_text
        result_event: dict[str, Any] = {
            "timestamp": _finished_at(step),
            "type": "tool_result",
            "event_id": result_event_id,
            "source": SOURCE,
            "tool_call_id": call_event_id,
            "tool_name": call.name,
            "output_chars": len(raw_output),
            "is_error": step.is_error_result,
            "message_uuid": result_event_id,
        }
        stamp_echoed_requests(result_event, raw_output)
        snippet = error_snippet(raw_output) if step.is_error_result else ""
        if snippet:
            result_event["error_snippet"] = snippet
        stamped_tk = tk_stamp(raw_output)
        if stamped_tk:
            result_event["tk_stamp"] = stamped_tk
        events.append(result_event)
    return events


def parse_step(step: DecodedStep) -> list[dict[str, Any]]:
    """Map one decoded agy step to zero or more UI event dicts.

    A tool step yields its ``assistant_message`` + ``tool_call`` immediately and its
    ``tool_result`` once terminal; a user/planner/error step yields one event; anything
    else (history, system, conversation summary) yields none. The watcher dedups by
    ``event_id`` across polls, so re-decoding a RUNNING row that later settles adds only the
    result.
    """
    if step.tool_call is not None:
        return _tool_events(step)
    if step.step_type_name == "USER_INPUT":
        if step.source_name != _HUMAN_SOURCE:
            return []
        return _user_message(step)
    if step.step_type_name == "PLANNER_RESPONSE":
        # Assistant text joins the transcript only once the step settles; until then the
        # chat shows it as the reply draft (``planner_draft_text``).
        if not step.is_terminal:
            return []
        text = step.assistant_text or ""
        if not text and not step.thinking:
            return []
        return [_assistant_message(step, text=text, tool_calls=[], suffix="assistant", timestamp=_finished_at(step))]
    if step.step_type_name == "ERROR_MESSAGE":
        if not step.is_terminal or not step.error_text:
            return []
        event = _assistant_message(
            step, text=step.error_text, tool_calls=[], suffix="error", timestamp=_finished_at(step)
        )
        # Which error it is decides what the user can do about it. An auth failure is one they
        # can fix by signing in, and it is what the dead-account notice keys on; a spent plan
        # is one they can leave for another provider; everything else is just a failed turn.
        event["is_api_error"] = True
        event["is_auth_error"] = is_auth_error_text(step.error_text)
        event.update(failed_turn_text(step.error_text, is_api_error=True).model_dump())
        if not event["is_auth_error"] and _USAGE_LIMIT_ERROR_RE.search(step.error_text):
            event["api_error_kind"] = USAGE_LIMIT_KIND
        return [event]
    return []


def planner_draft_text(step: DecodedStep) -> str | None:
    """The text of a planner step agy is still writing, or None for any other step."""
    if step.step_type_name != "PLANNER_RESPONSE" or step.is_terminal:
        return None
    return step.assistant_text or None


def parse_step_detail(step: DecodedStep) -> dict[str, dict[str, Any]]:
    """Full deferred payloads by event_id for one decoded agy step.

    The read half of the payload-free wire contract, fed by the watcher's row re-query
    (agy's transcript is a SQLite store, not a byte-addressable file).
    """
    payloads: dict[str, dict[str, Any]] = {}
    if step.tool_call is not None:
        call_event_id = _event_id(step, "toolcall")
        payloads[call_event_id] = {
            "inputs_by_tool_call_id": {call_event_id: step.tool_call.args},
            "output": None,
            "thinking": step.thinking or None,
        }
        if step.is_terminal and step.tool_result_text is not None:
            payloads[_event_id(step, "toolresult")] = {
                "inputs_by_tool_call_id": {},
                "output": step.tool_result_text,
                "thinking": None,
            }
        return payloads
    if step.thinking:
        payloads[_event_id(step, "assistant")] = {
            "inputs_by_tool_call_id": {},
            "output": None,
            "thinking": step.thinking,
        }
    return payloads

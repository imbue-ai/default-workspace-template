"""Parse a codex agent's raw rollout JSONL into the web-UI event schema.

Codex writes its conversation as a "rollout" -- append-only JSONL where each line
is ``{"timestamp", "type", "payload": {"type", ...}}``. mngr_codex mirrors the live
rollout verbatim (no reschematising) to a stable per-agent path
``<agent_state_dir>/logs/codex_transcript/events.jsonl`` (its ``stream_transcript.sh``),
which is what :class:`CodexSessionWatcher` tails.

This module maps those raw rollout lines into the *exact* dict shape the web UI
consumes -- the same shape ``claude_session_parser`` emits for claude -- so the
transport (SSE), the frontend, and the activity tracker need no codex-specific
branches. It is the codex analogue of ``claude_session_parser``.

Sourcing rule (confirmed against codex ``policy.rs`` + real rollouts):
``response_item`` lines are the canonical
conversation state; ``event_msg`` lines are a derived live-display stream. We build
the body from ``response_item`` -- **except** two things taken from ``event_msg``:
(1) user bubbles, the clean human-typed prompt; and (2) the ``turn_aborted`` marker
(a user interrupt), used to clear a stuck activity dot. We take the user bubble from
the display stream rather than the canonical one because ``response_item`` role=user
is the *model-facing* user role: the human prompt PLUS injected ``AGENTS.md`` /
``<environment_context>`` / ``<turn_aborted>`` / ``<subagent_notification>`` content
with no field marking which is which, so it cannot be shown as-is. The display stream
labels the human turn explicitly, which is the clean signal.

Codex has emitted that human turn under two shapes across versions: older codex as
``event_msg`` ``user_message``; newer codex folds every display echo into
``event_msg`` ``item_completed`` with a typed ``item`` (``UserMessage`` for the human
turn, plus ``AgentMessage`` / ``CommandExecution`` / ``Reasoning`` display duplicates
of the canonical ``response_item`` lines). We accept both user-turn shapes and ignore
the rest of ``item_completed`` (already covered by ``response_item``). Everything else
in ``event_msg`` (``agent_message`` echoes) is skipped, except ``token_count``: codex's report
after each model call, which feeds the usage meter and gives that call's reply its ``usage``
(see :data:`REPLY_USAGE_MARKER_TYPE`).

Lossy by design for this first cut -- all deferred to later slices: ``is_auth_error`` (lives in codex's
``logs_2.sqlite``, never the transcript), subagent linkage, tk step-progress.
``stop_reason`` is left null.

Event ids prefer codex's own stable identity (the assistant message ``id``, or a
tool call's ``call_id``) so the watcher dedups codex 0.144.3's re-serialised
duplicates (the same message written to the rollout more than once by the
"paginated" / world_state persistence). Where codex gives no id (an ``event_msg``
``user_message``), we synthesise one from its timestamp + text (see
``_stable_user_event_id``) rather than the physical line index -- position-independent,
so if a rollout is compressed and re-materialised (repointing the marker and forcing a
re-read from byte 0) the same user bubble dedups instead of duplicating.
"""

from __future__ import annotations

import binascii
import hashlib
import json
import re
from datetime import datetime
from datetime import timezone
from typing import Any
from typing import Final

from loguru import logger as _loguru_logger
from pydantic import Field

from imbue.chat.harnesses.auth_errors import is_auth_error_text
from imbue.chat.harnesses.codex.tool_labels import WAIT_TOOL_NAME
from imbue.chat.harnesses.codex.tool_labels import action_parts
from imbue.chat.harnesses.codex.tool_labels import generates_images
from imbue.chat.harnesses.codex.tool_labels import is_single_delegated_call
from imbue.chat.harnesses.codex.tool_labels import shell_command
from imbue.chat.harnesses.codex.tool_labels import shell_commands
from imbue.chat.harnesses.codex.tool_labels import tool_labels
from imbue.chat.harnesses.codex.tool_labels import yielded_cell_id
from imbue.chat.harnesses.error_patterns import CONTEXT_TOO_LONG_KIND
from imbue.chat.harnesses.error_patterns import USAGE_LIMIT_KIND
from imbue.chat.harnesses.error_patterns import classify_api_error
from imbue.chat.harnesses.error_patterns import is_provider_fault
from imbue.chat.harnesses.event_images import EventImage
from imbue.chat.harnesses.event_images import decode_image_data_url
from imbue.chat.harnesses.event_images import served_media_type
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.events import SpecialEventKind
from imbue.chat.harnesses.events import failed_turn_text
from imbue.chat.harnesses.message_display import stamp_user_message_display
from imbue.chat.harnesses.tool_output import classify_tool_call_display
from imbue.chat.harnesses.tool_output import error_snippet
from imbue.chat.harnesses.tool_output import is_pure_tk_lifecycle_command
from imbue.chat.harnesses.tool_output import is_tk_lifecycle_anywhere
from imbue.chat.harnesses.tool_output import stamp_echoed_requests
from imbue.chat.harnesses.tool_output import tk_stamp
from imbue.imbue_common.mutable_model import MutableModel

logger = _loguru_logger

# Kept as ``codex/common_transcript`` to match the ``<harness>/common_transcript``
# label ``claude_session_parser`` stamps -- "common" here means the normalized/common
# event *form*, not the on-disk common-transcript file (which we do NOT read).
# Nothing in the pipeline branches on this string.
SOURCE = "codex/common_transcript"

# Codex rollout messages never carry a per-message model slug, so surface the same
# placeholder ``claude_session_parser`` uses when the model is absent, keeping the
# frontend's non-optional ``model`` field populated.
_UNKNOWN_MODEL = "unknown"

# ``turn_state`` key, present only while a ``thread_settings_applied`` is newer than the latest ``turn_context``.
SETTINGS_CHANGED_SINCE_TURN_KEY: Final[str] = "settings_changed_since_turn"

# ``turn_state`` key: the latest usage codex reported (a ``token_count`` line), in the harness-neutral
# ``usage_state.json`` shape (see :mod:`imbue.chat.usage_state`); absent until the first report.
USAGE_STATE_KEY: Final[str] = "usage_state"

# ``turn_state`` key: the event id of the last assistant event (a message or a tool call) since the
# previous ``token_count``, i.e. the output of the model call that report is about.
_REPLY_AWAITING_USAGE_KEY: Final[str] = "reply_awaiting_usage"

# Codex names a rate limit only by its length; the two lengths the usage meter already names.
_LIMIT_KEY_BY_WINDOW_MINUTES: Final[dict[int, str]] = {300: "five_hour", 10080: "seven_day"}


def _limit_key_of_window(window_minutes: Any) -> str:
    """The usage meter's key for a codex rate limit lasting ``window_minutes``: ``five_hour``, ``30_day``..."""
    if not isinstance(window_minutes, int) or isinstance(window_minutes, bool) or window_minutes <= 0:
        return "limit"
    known = _LIMIT_KEY_BY_WINDOW_MINUTES.get(window_minutes)
    if known is not None:
        return known
    if window_minutes % 1440 == 0:
        return f"{window_minutes // 1440}_day"
    if window_minutes % 60 == 0:
        return f"{window_minutes // 60}_hour"
    return f"{window_minutes}_minute"


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def usage_state_of_token_count(
    payload: dict[str, Any], previous: dict[str, Any] | None, timestamp: str = ""
) -> dict[str, Any] | None:
    """A codex ``token_count`` report as the harness-neutral usage state, or None when it says nothing.

    The context fill is the latest model call's tokens over the model's context window. Codex reports
    no cost. A report without ``info`` (codex sends one before the first call) keeps the previous fill;
    one without ``rate_limits`` (an API-key account has none) carries no limits.

    ``observed_at`` is when codex made the report (the rollout line's ``timestamp``), so a chat whose
    old rollout is re-read after a restart does not pass its old limits off as the account's newest.
    """
    context_used_pct = previous.get("context_used_pct") if previous else None
    info = payload.get("info")
    if isinstance(info, dict):
        last = info.get("last_token_usage")
        window = _number(info.get("model_context_window"))
        total = _number(last.get("total_tokens")) if isinstance(last, dict) else None
        if total is not None and window is not None and window > 0:
            context_used_pct = round(min(100.0, max(0.0, total * 100.0 / window)), 1)
    limits: list[dict[str, Any]] = []
    rate_limits = payload.get("rate_limits")
    if isinstance(rate_limits, dict):
        for slot in ("primary", "secondary"):
            limit = rate_limits.get(slot)
            if not isinstance(limit, dict):
                continue
            used_pct = _number(limit.get("used_percent"))
            if used_pct is None:
                continue
            limits.append(
                {
                    "key": _limit_key_of_window(limit.get("window_minutes")),
                    "used_pct": used_pct,
                    "resets_at": _number(limit.get("resets_at")),
                }
            )
    if context_used_pct is None and not limits:
        return None
    epoch_ms = iso_timestamp_to_epoch_ms(timestamp) if timestamp else None
    return {
        "context_used_pct": context_used_pct,
        "session_cost_usd": None,
        "limits": limits,
        "observed_at": epoch_ms / 1000 if epoch_ms is not None else None,
    }


def reply_usage_of_token_count(payload: dict[str, Any]) -> dict[str, int] | None:
    """The model call a ``token_count`` reports on, as the chat's harness-neutral ``usage``; None without one.

    ``info.last_token_usage`` is that one call. Codex follows OpenAI's convention: ``input_tokens``
    INCLUDES the cached input (``cached_input_tokens``) and any cache write (``cache_write_input_tokens``),
    and ``output_tokens`` includes the reasoning (``last_usage_includes_reasoning``). The chat's keys
    split the input the way claude's do, fresh input apart from cache reads and writes.
    """
    info = payload.get("info")
    last = info.get("last_token_usage") if isinstance(info, dict) else None
    if not isinstance(last, dict):
        return None
    counts = {
        key: _token_count(last.get(key))
        for key in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
    }
    if not any(counts.values()):
        return None
    cached = counts["cached_input_tokens"]
    written = counts["cache_write_input_tokens"]
    return {
        "input_tokens": max(0, counts["input_tokens"] - cached - written),
        "cache_write_tokens": written,
        "cache_read_tokens": cached,
        "output_tokens": counts["output_tokens"],
    }


def _token_count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


# ``turn_state`` key: the event ids of the user messages committed in the open turn, present only
# between a ``task_started`` and that turn's end. Codex commits a message sent while it works (a
# steer) inside the running turn, after the message that opened it.
_TURN_USER_MESSAGE_IDS_KEY: Final[str] = "turn_user_message_ids"

# codex's own `codex_error_info` tags (its `CodexErrorInfo` enum, 0.169.0), mapped to the shared
# kind vocabulary. Preferred over reading the prose: the tag is the part that survives codex
# rewording its messages. codex files a spent plan, a spent API quota and a plan without codex
# all under `usage_limit_exceeded`.
_CODEX_ERROR_KINDS: Final[dict[str, str]] = {
    "internal_server_error": "api_error",
    "rate_limit_exceeded": "rate_limit",
    "server_overloaded": "overloaded",
    "context_window_exceeded": CONTEXT_TOO_LONG_KIND,
    "model_not_found": "not_found",
    "usage_limit_exceeded": USAGE_LIMIT_KIND,
}
# The tag codex gives a credential it could not use or refresh.
_CODEX_UNAUTHORIZED_TAG: Final[str] = "unauthorized"
# codex's wording for a spent plan (0.169.0), read when the turn's tag names no kind.
_USAGE_LIMIT_PROSE_RE: Final[re.Pattern[str]] = re.compile(r"hit your usage limit", re.IGNORECASE)


def _join_output_text(content: Any) -> str:
    """Join the ``text`` of ``content`` blocks whose ``type`` is ``output_text``."""
    if not isinstance(content, list):
        return ""
    return "".join(
        block["text"]
        for block in content
        if isinstance(block, dict) and block.get("type") == "output_text" and isinstance(block.get("text"), str)
    )


def _output_item_texts(output: Any) -> list[str]:
    """The text of each content item of a ``*_output.output``; a string output is one item."""
    if isinstance(output, str):
        return [output]
    if isinstance(output, list):
        parts: list[str] = []
        for item in output:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("output") or ""))
            elif isinstance(item, str):
                parts.append(item)
            else:
                # other item shapes carry no text
                continue
        return parts
    return [] if output is None else [str(output)]


def _output_text(output: Any) -> str:
    """A ``*_output.output`` is either a string or a list of content items; flatten to the
    UNTRUNCATED text (truncation happens at the emit site, after the structured facts the
    chat needs are lifted out whole -- see ``harnesses/tool_output``)."""
    return "".join(_output_item_texts(output))


def _output_image_urls(output: Any) -> list[str]:
    """The ``data:`` URLs of the servable images in a ``*_output.output`` content list, in order."""
    if not isinstance(output, list):
        return []
    urls: list[str] = []
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "input_image":
            continue
        image_url = item.get("image_url")
        if isinstance(image_url, str) and served_media_type(image_url) is not None:
            urls.append(image_url)
    return urls


class ImageGenerationCalls(MutableModel):
    """The tool calls whose output carries images codex generated, tracked across rollout lines.

    A code-mode program that calls image generation usually returns the image on its own
    ``exec`` result, but a program that outlives its yield window returns it on a later
    ``wait`` for the cell it kept running in, so a ``wait`` counts when its cell came from
    such a program. A cell is forgotten once its program ends, or once a program that does not
    generate yields its number: codex numbers cells afresh after a restart, and a program cut
    off by one never ends on the record, so a remembered number would mark an unrelated later
    program.
    """

    call_ids: set[str] = Field(default_factory=set, description="Calls whose output carries generated images")
    cell_ids: set[str] = Field(default_factory=set, description="Running cells of programs that generate images")
    waited_cell_by_call_id: dict[str, str] = Field(
        default_factory=dict, description="The generating cell each such wait call resumes, until its output lands"
    )

    def note_call(self, call_id: str, tool_name: str, raw_input: str) -> None:
        waited_cell_id = _waited_cell_id(raw_input) if tool_name == WAIT_TOOL_NAME else None
        if waited_cell_id is not None and waited_cell_id in self.cell_ids:
            self.call_ids.add(call_id)
            self.waited_cell_by_call_id[call_id] = waited_cell_id
        if generates_images(tool_name, raw_input):
            self.call_ids.add(call_id)

    def note_output(self, call_id: str, output_text: str) -> None:
        running_cell_id = yielded_cell_id(output_text)
        if call_id not in self.call_ids:
            if running_cell_id is not None:
                self.cell_ids.discard(running_cell_id)
            return
        waited_cell_id = self.waited_cell_by_call_id.pop(call_id, None)
        if running_cell_id is not None:
            self.cell_ids.add(running_cell_id)
        elif waited_cell_id is not None:
            self.cell_ids.discard(waited_cell_id)
        else:
            # A generating exec whose program finished within its own result leaves no cell behind.
            pass


def _waited_cell_id(raw_arguments: str) -> str | None:
    """The cell a ``wait`` call resumes, from its JSON arguments."""
    try:
        arguments = json.loads(raw_arguments)
    except (json.JSONDecodeError, RecursionError) as exc:
        logger.warning("Could not decode a codex wait call's arguments: {}", exc)
        return None
    cell_id = arguments.get("cell_id") if isinstance(arguments, dict) else None
    if isinstance(cell_id, bool) or not isinstance(cell_id, (str, int)):
        return None
    return str(cell_id)


def _tool_call_raw_input(payload: dict[str, Any]) -> str:
    """The tool call's raw, untruncated input. ``function_call`` carries ``arguments``
    (a JSON string); ``custom_tool_call`` carries ``input`` (raw text, e.g. an
    apply_patch body)."""
    raw = payload.get("arguments")
    if raw is None:
        raw = payload.get("input")
    return "" if raw is None else str(raw)


_JSON_DECODER: Final[json.JSONDecoder] = json.JSONDecoder()


def _printed_command_stdout(value: Any) -> str | None:
    """The stdout a printed code-mode value carries, or None when it holds no command result.

    ``text(result)`` prints the result envelope, a ``Promise.allSettled`` entry wraps it as
    ``{"status": "fulfilled", "value": <envelope>}``, and ``text(await Promise.all([...]))``
    prints an array of them. Other array members are re-serialized as JSON.
    """
    if isinstance(value, dict):
        stdout = value.get("output")
        if isinstance(value.get("chunk_id"), str) and isinstance(stdout, str):
            return stdout
        if value.keys() == {"status", "value"} and value["status"] == "fulfilled":
            return _printed_command_stdout(value["value"])
        return None
    if isinstance(value, list):
        stdouts = [_printed_command_stdout(member) for member in value]
        if all(stdout is None for stdout in stdouts):
            return None
        return "\n".join(
            json.dumps(member) if stdout is None else stdout for member, stdout in zip(value, stdouts, strict=True)
        )
    return None


def _unwrap_printed_line(line: str) -> str:
    """A line of printed JSON values with each command result replaced by its stdout.

    The line is left as it is unless it is nothing but JSON values and at least one of them
    is a command result: JSON embedded in prose or in a command's stdout is never decoded.
    """
    remaining = line.strip()
    if not remaining.startswith(("{", "[")):
        return line
    pieces: list[str] = []
    is_command_result_found = False
    while remaining:
        try:
            value, end = _JSON_DECODER.raw_decode(remaining)
            stdout = _printed_command_stdout(value)
        except (json.JSONDecodeError, RecursionError) as exc:
            if '"chunk_id"' in remaining:
                logger.warning("Could not decode a code-mode command result envelope: {}", exc)
            return line
        if stdout is None:
            pieces.append(remaining[:end])
        else:
            pieces.append(stdout)
            is_command_result_found = True
        remaining = remaining[end:].lstrip()
    return "\n".join(pieces) if is_command_result_found else line


def _command_result_facts_text(output: Any) -> str:
    """The output the structured facts are read from: code-mode command results unwrapped.

    Code mode records each ``text(...)`` call as its own content item, so each item starts a
    new line here (the raw output joins them with nothing, running a command result into
    whatever was printed beside it). Raw detail keeps the output as recorded.
    """
    item_texts = _output_item_texts(output)
    if not any('"chunk_id"' in text for text in item_texts):
        return "\n".join(item_texts)
    lines = [_unwrap_printed_line(line) for text in item_texts for line in text.splitlines()]
    return "\n".join(lines)


def _result_event_id(call_id: str, timestamp: str, payload: dict[str, Any]) -> str:
    """The event id of a tool result line: its codex ``call_id`` (shared by re-serialised copies)."""
    return f"codex-result-{call_id}" if call_id else _synthetic_event_id("tool_result", timestamp, payload)


def _labelled_tool_call(call_id: str, tool_name: str, raw_input: str) -> dict[str, Any]:
    """A tool call carrying its own human labels.

    Labelled here, where the harness is known, so the frontend renders a string
    rather than having to understand that a codex ``exec`` hides its real operation
    in a JavaScript argument. Labels come from the FULL input; the input itself stays
    off the event (the payload-free wire contract) and is served whole by the detail
    endpoint on expand.
    """
    header_label, caption_label = tool_labels(tool_name, raw_input)
    action_verb, action_target = action_parts(tool_name, raw_input)
    tool_call: dict[str, Any] = {
        "tool_call_id": call_id,
        "tool_name": tool_name,
        "input_chars": len(raw_input),
        "header_label": header_label,
        "caption_label": caption_label,
        "action_verb": action_verb,
    }
    if action_target:
        tool_call["action_target"] = action_target
    # The render decision ships with the call (a hidden tk marker, or the permission
    # card), recognised from the UNTRUNCATED input backend-side.
    #
    # Both verdicts claim the call is ONLY the thing they name, and both are derived from the
    # FIRST delegated call in the program -- so on a batched program they are claims we cannot
    # check. Getting it wrong is not cosmetic: `tk start s1` followed by real work classified
    # HIDDEN and the real work vanished from the chat entirely, which is the exact failure the
    # standalone policies exist to prevent. A batched program renders as ordinary work instead.
    command = shell_command(tool_name, raw_input)
    is_pure_tk = command is not None and is_pure_tk_lifecycle_command(command)
    if is_single_delegated_call(raw_input):
        display = classify_tool_call_display(is_pure_tk=is_pure_tk, raw_input=raw_input)
    else:
        display = None
    if display is not None:
        tool_call["display"] = display.value
    # The step progress view reads step titles/summaries out of a tk lifecycle command
    # itself, so that one command is stamped resident.
    tk_commands = [command for command in shell_commands(tool_name, raw_input) if is_tk_lifecycle_anywhere(command)]
    if tk_commands:
        tool_call["tk_command"] = "\n".join(tk_commands)
    return tool_call


def assistant_message_event_id(message_id: str) -> str:
    """The event id of codex's agent message ``message_id`` (the id its app-server streams the message under)."""
    return f"codex-{message_id}"


def _assistant_event(
    timestamp: str, event_id: str, *, text: str, tool_calls: list[dict[str, Any]], model: str = _UNKNOWN_MODEL
) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "assistant_message",
        "event_id": event_id,
        "source": SOURCE,
        "role": "assistant",
        # The EFFECTIVE per-turn model, sourced from the rollout's ``turn_context.model`` (the model
        # the turn actually RAN on -- which can be a framework fallback differing from the selected
        # setting). ``_UNKNOWN_MODEL`` only until the first ``turn_context`` is seen (§4b).
        "model": model,
        "text": text,
        "tool_calls": tool_calls,
        # deferred (derive from task_complete later)
        "stop_reason": None,
        # Set by the watcher from the ``token_count`` that follows the call (REPLY_USAGE_MARKER_TYPE).
        "usage": None,
        "message_uuid": event_id,
        # A codex failure never arrives as an assistant message -- it arrives on the turn's
        # `task_complete`, which `_turn_error_event` turns into its own message. So an ordinary
        # assistant message is never an error, and these are facts rather than deferrals.
        "is_auth_error": False,
        "is_api_error": False,
        "api_error_kind": None,
        "is_provider_fault": False,
        "api_error_message": None,
    }


def _codex_error_tag(error: Any) -> str:
    """The tag of a turn error's ``codex_error_info``, or "" when it has none we read.

    serde writes a variant without fields as a bare string (``"usage_limit_exceeded"``), and one
    with fields as a one-key object, none of which the kind table names.
    """
    info = error.get("codex_error_info") if isinstance(error, dict) else None
    return info if isinstance(info, str) else ""


def _turn_error_event(
    marker_event_id: str,
    timestamp: str,
    detail: str,
    payload: dict[str, Any],
    turn_state: dict[str, Any] | None,
) -> dict[str, Any]:
    """The failure that ended a turn, as a message the transcript can show.

    Classified off ``codex_error_info`` where codex tells us the kind outright, and off the
    prose otherwise -- the structured tag is the part that survives codex rewording its
    messages. Auth wins either way: `classify_api_error` yields to the auth vocabulary, so a
    message never carries both subtexts.
    """
    tag = _codex_error_tag(payload.get("error"))
    is_auth = tag == _CODEX_UNAUTHORIZED_TAG or is_auth_error_text(detail)
    if is_auth:
        api_error_kind = None
    elif tag in _CODEX_ERROR_KINDS:
        api_error_kind = _CODEX_ERROR_KINDS[tag]
    elif _USAGE_LIMIT_PROSE_RE.search(detail):
        api_error_kind = USAGE_LIMIT_KIND
    else:
        api_error_kind = classify_api_error(detail)
    return {
        "timestamp": timestamp,
        "type": "assistant_message",
        # Distinct from the marker's id, which the marker still uses: two events from one
        # record need two ids or the frontend dedupes one of them away.
        "event_id": f"{marker_event_id}:error",
        "source": SOURCE,
        "role": "assistant",
        "model": (turn_state or {}).get("model") or _UNKNOWN_MODEL,
        "text": detail,
        "tool_calls": [],
        "stop_reason": "error",
        "usage": None,
        "message_uuid": f"{marker_event_id}:error",
        "is_auth_error": is_auth,
        "is_api_error": api_error_kind is not None,
        "api_error_kind": api_error_kind,
        "is_provider_fault": is_provider_fault(api_error_kind),
        **failed_turn_text(detail, is_api_error=api_error_kind is not None).model_dump(),
    }


def iso_timestamp_to_epoch_ms(timestamp: str) -> int | None:
    """Parse an ISO-8601 rollout timestamp into integer epoch-milliseconds, or ``None``.

    The rollout's user-bubble timestamp (e.g. ``2026-08-12T09:20:13.296Z``) equals the
    app-server ``userMessage`` item's ``completedAtMs`` to the millisecond (verified live),
    so normalising both channels to epoch-ms lets the file reader and the live ledger derive
    the SAME anonymous user-turn id for an untagged (no ``client_id``) message. A naive/empty
    timestamp yields ``None`` (the id then omits the ms component)."""
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def codex_user_turn_event_id(client_id: str | None, epoch_ms: int | None, content: str) -> str:
    """The web-UI event id for a user turn -- the shared join key across the two channels.

    A user message is the one thing that is both a live edge (owned by the subscribed ledger)
    and a committed transcript turn (owned by the rollout file reader), so both must derive the
    SAME id or the message double-shows when the live copy meets the file copy on backfill (A3b).

    Primary key: codex's echoed ``client_id``. It is the ONLY identity present in BOTH the
    app-server ``userMessage`` item (``clientId``) and the rollout ``event_msg`` user bubble
    (``client_id``); the app-server ``item.id`` is deliberately not written to the rollout, so
    it cannot join the two (verified live against codex 0.147). An untagged foreign turn carries
    no ``client_id``, so the id falls back to the commit epoch-ms plus a content hash -- stable
    across a re-read of the same rollout (codex re-materialises compressed rollouts), and equal
    across the two channels because the rollout timestamp equals the item's ``completedAtMs``."""
    if client_id:
        return f"codex-user-cid-{client_id}"
    digest = hashlib.sha1(content.encode("utf-8", "replace")).hexdigest()[:16]
    if epoch_ms is not None:
        return f"codex-user-anon-{epoch_ms}-{digest}"
    return f"codex-user-anon-{digest}"


def build_user_turn_event(timestamp: str, content: str, event_id: str, is_delivered_mid_turn: bool) -> dict[str, Any]:
    """The web-UI ``user_message`` event dict -- the single shape both channels emit.

    The rollout file reader builds it on hydration; the live ledger builds an identical one at
    commit. Keeping one builder guarantees the two are byte-identical apart from the (matching)
    ``event_id``, so the frontend renders and dedups them as one message."""
    event: dict[str, Any] = {
        "timestamp": timestamp,
        "type": "user_message",
        "event_id": event_id,
        "source": SOURCE,
        "role": "user",
        "content": content,
        "message_uuid": event_id,
    }
    if is_delivered_mid_turn:
        event["delivered_mid_turn"] = True
    # The shared render decision (fleet nudges, task notifications, latchkey verdicts,
    # model-bar traffic) -- codex gets the same detector table as claude and pi.
    stamp_user_message_display(event, content)
    return event


def _item_content_text(content: Any) -> str | None:
    """Join the text of an ``item_completed`` item's ``content`` blocks, or None.

    The new item schema carries the human prompt as ``content: [{type, text}, ...]``.
    We take any block's ``text`` (a user turn is a single text block in practice).
    """
    if not isinstance(content, list):
        return None
    text = "".join(
        block.get("text", "") for block in content if isinstance(block, dict) and isinstance(block.get("text"), str)
    )
    return text or None


def _extract_compaction_summary(item: dict[str, Any]) -> str | None:
    """Extract a text summary from a ContextCompaction item, or None."""
    for key in ("summary", "text", "body"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    content_text = _item_content_text(item.get("content"))
    if content_text and content_text.strip():
        return content_text.strip()
    return None


def _synthetic_event_id(kind: str, timestamp: str, payload: dict[str, Any]) -> str:
    """A position-independent id for a rollout line codex gave no id of its own.

    Derived from the line's own content (its timestamp plus its payload) so a rollout that is
    compressed and re-materialised, or re-serialised on resume, yields the same id for the same
    line and the store dedups the copies -- and so two codex agents of one chat can never mint
    the same id from the same line number (the spine's rule at the top of ``harnesses/events``).
    """
    digest = hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
    return f"codex-{kind}-{timestamp}-{digest}"


def _marker_event_id(payload: dict[str, Any], payload_type: str, timestamp: str) -> str:
    """The event id for a turn-lifecycle marker, keyed on codex's own ``turn_id``.

    The spine's rule: an ``event_id`` must be the harness's own STABLE id, never a
    physical counter (a counter changes when a rollout is re-materialised from byte 0,
    duplicating the marker, and makes truncation/supersession inexpressible). Codex's
    ``task_started`` / ``task_complete`` / ``turn_aborted`` carry a ``turn_id`` (the
    started/complete pair share one, so the ``payload_type`` suffix keeps them
    distinct). Falls back to a content-derived id only if a marker ever arrives without one.
    """
    turn_id = payload.get("turn_id")
    if isinstance(turn_id, str) and turn_id:
        return f"codex-turn-{turn_id}-{payload_type}"
    return _synthetic_event_id(payload_type, timestamp, payload)


def _marker_turn_id(payload: dict[str, Any]) -> str | None:
    """Codex's own ``turn_id`` for a turn-lifecycle marker, or None when absent.

    The id already rides inside the event_id (``codex-turn-<turn_id>-<payload_type>``), but
    the atomic shoulder-tap needs it directly to ABA-gate the flush against the live open
    turn (see ``activity_state.current_open_turn_id``), so it is surfaced as an explicit
    field on the ``turn_started`` / ``turn_completed`` / ``turn_aborted`` special events.
    """
    turn_id = payload.get("turn_id")
    return turn_id if isinstance(turn_id, str) and turn_id else None


def _user_message_events(
    timestamp: str,
    text: str | None,
    client_id: str | None,
    turn_state: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """The single user-bubble event for a human prompt, or ``[]`` when there is no text.

    Both the old ``event_msg`` ``user_message`` and the new ``item_completed``
    ``UserMessage`` forms route here, sharing one event id (see
    :func:`codex_user_turn_event_id`) so a rollout that somehow carried both dedups to one
    bubble -- and so the SAME message emitted live by the subscribed ledger dedups against this
    committed copy. The id keys on the echoed ``client_id`` when present (the cross-channel join
    key), else on the commit epoch-ms + content.
    """
    if not text:
        return []
    event_id = codex_user_turn_event_id(client_id, iso_timestamp_to_epoch_ms(timestamp), text)
    return [build_user_turn_event(timestamp, text, event_id, _is_steered_into_open_turn(turn_state, event_id))]


def _is_steered_into_open_turn(turn_state: dict[str, Any] | None, event_id: str) -> bool:
    """Record a committed user message against the open turn; True when another one opened it.

    Keyed on the event id so a re-serialised copy of the opening message is not taken for a steer.
    """
    if turn_state is None:
        return False
    turn_ids = turn_state.get(_TURN_USER_MESSAGE_IDS_KEY)
    if not isinstance(turn_ids, list):
        return False
    if event_id in turn_ids:
        return turn_ids.index(event_id) > 0
    turn_ids.append(event_id)
    return len(turn_ids) > 1


# Queue ledger (the codex analogue of Claude's queue-operation records)
#
# A message the user submits while a turn is running is held in codex's TUI queue and
# does not reach the rollout until the turn ends. The patched codex binary writes a full
# queue LEDGER to ``$CODEX_HOME/queued_input.jsonl`` (a sidecar, not the rollout), one
# JSON object per line, keyed by a stable ``queued_id`` (see the fork's
def parse_lines(
    record: dict[str, Any],
    tool_name_by_call_id: dict[str, str],
    turn_state: dict[str, Any] | None = None,
    image_generation: ImageGenerationCalls | None = None,
) -> list[dict[str, Any]]:
    """Map one codex rollout line to zero or more UI event dicts (``[]`` to skip).

    Returns a *list* because one rollout line can expand to more than one event.

    ``tool_name_by_call_id`` is a mutable cross-line map so a ``function_call_output``
    can recover its tool name from the earlier ``function_call``.
    ``turn_state`` is a mutable cross-line dict carrying the EFFECTIVE per-turn model/effort read
    from each ``turn_context`` line (§4b): a ``turn_context`` updates it and every following
    assistant message is stamped with it, so the bar can reflect the model the turn actually ran on
    (a framework fallback, not just the selected setting). It also records, under
    ``SETTINGS_CHANGED_SINCE_TURN_KEY``, whether a ``thread_settings_applied`` line came after that
    ``turn_context``, and the user messages committed in the open turn, so a later one is stamped
    ``delivered_mid_turn``. ``None`` disables the tracking (the model stays ``_UNKNOWN_MODEL`` and
    nothing is stamped) -- used by callers that only want the transcript events.
    ``image_generation`` tracks which calls return generated images across lines, stamping
    ``is_generated_image`` on their results; ``None`` leaves every result unstamped.
    """
    outer = record.get("type")
    payload = record.get("payload")
    timestamp = record.get("timestamp", "")
    if not isinstance(payload, dict) or not isinstance(timestamp, str):
        return []
    payload_type = payload.get("type")

    # turn_context: the per-turn effective model/effort (§4b)
    # Not a transcript event (returns []), but its ``model`` / ``effort`` are the truth of what the
    # turn ran on. Record them in ``turn_state`` so the following assistant messages are stamped and
    # the watcher can reflect a fallback in the model bar.
    if outer == "turn_context":
        if turn_state is not None:
            context_model = payload.get("model")
            if isinstance(context_model, str) and context_model:
                turn_state["model"] = context_model
                context_effort = payload.get("effort")
                turn_state["effort"] = context_effort if isinstance(context_effort, str) and context_effort else None
            turn_state.pop(SETTINGS_CHANGED_SINCE_TURN_KEY, None)
        return []

    # event_msg: the clean human prompt + the turn-abort marker
    if outer == "event_msg":
        # Codex logs the thread's settings whenever it applies them (a user's change, each turn
        # start). Until the next turn_context, the latest one may predate what the agent is set to.
        if payload_type == "thread_settings_applied":
            if turn_state is not None:
                turn_state[SETTINGS_CHANGED_SINCE_TURN_KEY] = True
            return []
        # Codex's usage report after each model call: not a transcript event, but the composer's usage
        # meter reads it (the watcher writes it out as the harness-neutral ``usage_state.json``).
        # It also says what that call cost in tokens, which belongs to the call's last assistant event.
        if payload_type == "token_count":
            if turn_state is None:
                return []
            usage = usage_state_of_token_count(payload, turn_state.get(USAGE_STATE_KEY), timestamp)
            if usage is not None:
                turn_state[USAGE_STATE_KEY] = usage
            reply_usage = reply_usage_of_token_count(payload)
            if reply_usage is None:
                # A report with no call in it (codex sends one before the first) leaves the reply waiting.
                return []
            reply_event_id = turn_state.pop(_REPLY_AWAITING_USAGE_KEY, None)
            if not isinstance(reply_event_id, str):
                return []
            return [{"type": REPLY_USAGE_MARKER_TYPE, "event_id": reply_event_id, "usage": reply_usage}]
        # The clean human prompt. Older codex emitted it as ``user_message``; newer
        # codex folds every display echo into ``item_completed`` carrying a typed
        # ``item``, so the human turn is now ``item_completed`` with
        # ``item.type == "UserMessage"``. We handle both forms: they do not co-occur
        # in a given codex version, and both derive the same content-based event id,
        # so a transitional rollout that carried both would still dedup to one bubble.
        # (Only the user bubble ever came from this display stream -- assistant text
        # and tool calls are sourced from the canonical ``response_item`` lines, which
        # this codex version left unchanged, so nothing else here needs to move.)
        if payload_type == "user_message":
            text = payload.get("message")
            client_id = payload.get("client_id")
            return _user_message_events(
                timestamp,
                text if isinstance(text, str) else None,
                client_id if isinstance(client_id, str) else None,
                turn_state,
            )
        if payload_type == "item_completed":
            item = payload.get("item")
            if isinstance(item, dict):
                if item.get("type") == "UserMessage":
                    # Rollouts use snake_case; the live app-server item uses clientId.
                    client_id = item.get("client_id")
                    return _user_message_events(
                        timestamp,
                        _item_content_text(item.get("content")),
                        client_id if isinstance(client_id, str) else None,
                        turn_state,
                    )
                if item.get("type") == "ContextCompaction":
                    turn_id = payload.get("turn_id")
                    item_id = item.get("id")
                    if isinstance(item_id, str) and item_id:
                        event_id = f"codex-compaction-{item_id}"
                    elif isinstance(turn_id, str) and turn_id:
                        event_id = f"codex-turn-{turn_id}-context_compacted"
                    else:
                        event_id = _synthetic_event_id("context_compacted", timestamp, payload)

                    event: dict[str, Any] = {
                        "timestamp": timestamp,
                        "type": "user_message",
                        "event_id": event_id,
                        "source": SOURCE,
                        "role": "system",
                        "content": "Context was compacted",
                        "message_uuid": event_id,
                        "display": DisplayKind.STATUS,
                        "non_turn_tail": True,
                    }
                    summary = _extract_compaction_summary(item)
                    if summary:
                        event["display_body"] = summary
                    return [event]
            # Other item_completed items (AgentMessage, CommandExecution, Reasoning)
            # are display duplicates of the response_item lines we already parse; skip.
            return []
        # A user interrupt aborts the turn. Codex does NOT persist the synthetic
        # aborted tool output, so an in-flight tool call would otherwise stay
        # unmatched forever and pin the activity dot at "Running". Emit a lightweight
        # turn_aborted marker; the activity layer treats it as resolving every
        # still-open tool call (see ``activity_state.pending_tool_call``).
        if payload_type == "turn_aborted":
            if turn_state is not None:
                turn_state.pop(_TURN_USER_MESSAGE_IDS_KEY, None)
            event_id = _marker_event_id(payload, "turn_aborted", timestamp)
            return [
                {
                    "timestamp": timestamp,
                    "type": SPECIAL_EVENT_TYPE,
                    "kind": SpecialEventKind.TURN_ABORTED.value,
                    "event_id": event_id,
                    "turn_id": _marker_turn_id(payload),
                    "source": SOURCE,
                    "message_uuid": event_id,
                }
            ]
        # Turn-lifecycle markers (task == turn). Codex writes these to the rollout in
        # real time -- ``task_started`` the instant the turn begins, ``task_complete``
        # when it ends -- so the activity layer can bracket "the agent is working"
        # (the codex tracker's folded turn latch). ``task_complete`` lands just after
        # the final assistant message, so the dot clears only once the text is already
        # on screen.
        if payload_type in ("task_started", "task_complete"):
            kind = SpecialEventKind.TURN_STARTED if payload_type == "task_started" else SpecialEventKind.TURN_COMPLETED
            if turn_state is not None:
                if payload_type == "task_started":
                    turn_state[_TURN_USER_MESSAGE_IDS_KEY] = []
                else:
                    turn_state.pop(_TURN_USER_MESSAGE_IDS_KEY, None)
            event_id = _marker_event_id(payload, payload_type, timestamp)
            marker: dict[str, Any] = {
                "timestamp": timestamp,
                "type": SPECIAL_EVENT_TYPE,
                "kind": kind.value,
                "event_id": event_id,
                "turn_id": _marker_turn_id(payload),
                "source": SOURCE,
                "message_uuid": event_id,
            }
            # A turn that ended on a failure carries the reason here, and this is the ONLY
            # durable copy of it: codex classes its live ``EventMsg::Error`` non-persistent, so
            # it never reaches the rollout. Keeping it on the marker alone meant the reason
            # existed but was never shown, and once the turn ended it was unrecoverable.
            #
            # Measured: a bogus key ends the turn with `error.message = "unexpected status 401
            # Unauthorized: Incorrect API key provided: ... auth error code: invalid_api_key"`.
            error = payload.get("error")
            detail = error.get("message", "") if isinstance(error, dict) else ""
            if not detail:
                return [marker]
            error_event = _turn_error_event(event_id, timestamp, detail, payload, turn_state)
            marker["error_text"] = detail
            marker["is_auth_error"] = error_event["is_auth_error"]
            # Surfaced as an assistant message ordered BEFORE the marker, so the transcript
            # reads in the order things happened: the failure, then the turn ending.
            return [error_event, marker]
        return []

    if outer != "response_item":
        # session_meta / other non-content records -> drop (turn_context handled above).
        return []

    # reasoning: codex's readable thinking summaries
    # A reasoning item precedes the assistant output it belongs to. It is not itself a
    # transcript event; the watcher consumes this internal marker to remember the line as
    # the NEXT assistant event's thinking source (has_thinking + the detail endpoint).
    # Only a summary with readable text counts -- the encrypted content is useless.
    if payload_type == "reasoning":
        return [{"type": THINKING_SOURCE_MARKER_TYPE, "readable": bool(_reasoning_summary_text(payload))}]

    # The effective model to stamp on this response's assistant events -- the latest turn_context's
    # model (the model the turn ran on), or the placeholder until one is seen (§4b).
    effective_model = turn_state.get("model") if turn_state is not None else None
    effective_model = effective_model if isinstance(effective_model, str) and effective_model else _UNKNOWN_MODEL

    # response_item: assistant messages + tool calls/results
    if payload_type == "message":
        if payload.get("role") == "assistant":
            # codex re-serialises history; each copy shares the message ``id``, so
            # keying the event id on it dedups the copies.
            msg_id = payload.get("id")
            event_id = (
                assistant_message_event_id(msg_id)
                if isinstance(msg_id, str) and msg_id
                else _synthetic_event_id("assistant", timestamp, payload)
            )
            _note_reply_awaiting_usage(turn_state, event_id)
            return [
                _assistant_event(
                    timestamp,
                    event_id,
                    text=_join_output_text(payload.get("content")),
                    tool_calls=[],
                    model=effective_model,
                )
            ]
        # role=user (and developer/system) -> skip; user bubbles come from event_msg.
        return []

    if payload_type in ("function_call", "custom_tool_call"):
        call_id = str(payload.get("call_id", ""))
        tool_name = str(payload.get("name", ""))
        if call_id and tool_name:
            tool_name_by_call_id[call_id] = tool_name
        if call_id and image_generation is not None:
            image_generation.note_call(call_id, tool_name, _tool_call_raw_input(payload))
        # Same dedup rationale: a re-serialised tool call keeps its ``call_id``.
        event_id = f"codex-call-{call_id}" if call_id else _synthetic_event_id("assistant", timestamp, payload)
        _note_reply_awaiting_usage(turn_state, event_id)
        return [
            _assistant_event(
                timestamp,
                event_id,
                text="",
                tool_calls=[_labelled_tool_call(call_id, tool_name, _tool_call_raw_input(payload))],
                model=effective_model,
            )
        ]

    if payload_type in ("function_call_output", "custom_tool_call_output"):
        call_id = str(payload.get("call_id", ""))
        event_id = _result_event_id(call_id, timestamp, payload)
        raw_output = _output_text(payload.get("output"))
        # The structured facts lifted from the full output, which itself stays off the
        # event (the payload-free wire contract): the request objects the permission and
        # secret cards render from, the tk stamp the step view reads, and the error snippet.
        unwrapped_output = _command_result_facts_text(payload.get("output"))
        # A failed code-mode script writes output starting with "Script failed".
        is_error = raw_output.startswith("Script failed")
        event: dict[str, Any] = {
            "timestamp": timestamp,
            "type": "tool_result",
            "event_id": event_id,
            "source": SOURCE,
            "tool_call_id": call_id,
            "tool_name": tool_name_by_call_id.get(call_id, ""),
            "output_chars": len(raw_output),
            "is_error": is_error,
            "message_uuid": event_id,
        }
        stamp_echoed_requests(event, unwrapped_output)
        snippet = error_snippet(raw_output) if is_error else ""
        if snippet:
            event["error_snippet"] = snippet
        stamped_tk = tk_stamp(unwrapped_output)
        if stamped_tk:
            event["tk_stamp"] = stamped_tk
        image_count = len(_output_image_urls(payload.get("output")))
        if image_count:
            event["image_count"] = image_count
        if image_generation is not None:
            image_generation.note_output(call_id, raw_output)
            if image_count and call_id in image_generation.call_ids:
                event["is_generated_image"] = True
        return [event]

    return []


def _note_reply_awaiting_usage(turn_state: dict[str, Any] | None, event_id: str) -> None:
    """Make ``event_id`` the assistant event the next ``token_count`` reports on.

    The LAST one since the previous report: a call that wrote a message and tool calls is counted once.
    """
    if turn_state is not None:
        turn_state[_REPLY_AWAITING_USAGE_KEY] = event_id


# Internal marker (never ingested into the store, never on the wire): a model call's token counts,
# for the watcher to put on that call's last assistant event (``event_id``), which it has already
# ingested -- codex writes the report after the call's output.
REPLY_USAGE_MARKER_TYPE: Final[str] = "_codex_reply_usage"

# Internal marker (never ingested into the store, never on the wire): tells the watcher
# that this rollout line carries readable reasoning for the next assistant event.
THINKING_SOURCE_MARKER_TYPE: Final[str] = "_codex_thinking_source"


def _reasoning_summary_text(payload: dict[str, Any]) -> str:
    """The readable text of a reasoning item's ``summary`` blocks ('' = none)."""
    summary = payload.get("summary")
    if not isinstance(summary, list):
        return ""
    parts = [
        block.get("text", "")
        for block in summary
        if isinstance(block, dict) and isinstance(block.get("text"), str) and block.get("text")
    ]
    return "\n\n".join(parts)


def parse_line_detail(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Full deferred payloads by event_id for one raw codex rollout line.

    The read half of the payload-free wire contract: tool inputs and outputs are re-read
    whole from the rollout on expand. Thinking is handled separately (the reasoning item is
    a DIFFERENT line than the assistant event; see :func:`parse_reasoning_detail`).
    """
    payload = record.get("payload")
    timestamp = record.get("timestamp", "")
    if record.get("type") != "response_item" or not isinstance(payload, dict) or not isinstance(timestamp, str):
        return {}
    payload_type = payload.get("type")
    if payload_type in ("function_call", "custom_tool_call"):
        call_id = str(payload.get("call_id", ""))
        event_id = f"codex-call-{call_id}" if call_id else _synthetic_event_id("assistant", timestamp, payload)
        return {
            event_id: {
                "inputs_by_tool_call_id": {call_id: _tool_call_raw_input(payload)},
                "output": None,
                "thinking": None,
            }
        }
    if payload_type in ("function_call_output", "custom_tool_call_output"):
        call_id = str(payload.get("call_id", ""))
        event_id = _result_event_id(call_id, timestamp, payload)
        return {
            event_id: {"inputs_by_tool_call_id": {}, "output": _output_text(payload.get("output")), "thinking": None}
        }
    return {}


def parse_line_image(record: dict[str, Any], event_id: str, index: int) -> EventImage | None:
    """Image ``index`` of the tool result ``event_id`` on one raw rollout line, or None when the
    line is not that result or the result has no such image."""
    payload = record.get("payload")
    timestamp = record.get("timestamp", "")
    if record.get("type") != "response_item" or not isinstance(payload, dict) or not isinstance(timestamp, str):
        return None
    if payload.get("type") not in ("function_call_output", "custom_tool_call_output"):
        return None
    call_id = str(payload.get("call_id", ""))
    if _result_event_id(call_id, timestamp, payload) != event_id:
        return None
    image_urls = _output_image_urls(payload.get("output"))
    if not 0 <= index < len(image_urls):
        return None
    try:
        return decode_image_data_url(image_urls[index])
    except binascii.Error as exc:
        logger.warning("Image {} of codex tool result {} is not valid base64: {}", index, event_id, exc)
        return None


def parse_reasoning_detail(record: dict[str, Any]) -> str | None:
    """The readable reasoning text of one rollout reasoning line, or None."""
    payload = record.get("payload")
    if record.get("type") != "response_item" or not isinstance(payload, dict):
        return None
    if payload.get("type") != "reasoning":
        return None
    text = _reasoning_summary_text(payload)
    return text or None

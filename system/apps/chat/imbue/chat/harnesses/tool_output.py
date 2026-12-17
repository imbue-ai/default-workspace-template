"""The structured facts stamped out of a tool result at parse time.

Tool outputs are not resident and never cross the wire (the payload-free event contract in
:mod:`harnesses.events`); whatever the default chat render needs from an output is lifted
out here, whole, while the parser still holds the raw text. Harness-neutral, shared by
every parser:

- **Latchkey permission requests.** An agent asks the user for permission by POSTing to
  the reserved ``latchkey-self.invalid/permission-requests`` host (see the latchkey
  skill); the gateway echoes the created request back on stdout as a JSON object. The
  mechanism is harness-agnostic -- the agent just runs curl -- so every parser detects the
  call from its input (:func:`is_permission_request_call` ->
  ``tool_call.display = "permission_request"``) and lifts the echoed object out of the
  result (:func:`find_permission_request` -> the event's ``permission_request`` field), so
  the card renders from structured data without fetching the output.

  Both readers assume one filing per tool call, with the echo in that call's own
  result. ``system/scripts/agent_latchkey_request_standalone.sh`` and its checker
  ``agent_latchkey_request_check.py`` are what hold the agent to it, on every harness;
  they exist for these two functions and copy ``PERMISSION_REQUEST_HOST`` from here, so
  changing what counts as a request call -- or how many a result can carry -- means
  revisiting that gate too.

- **Secret requests.** The same shape for the connect-external-service skill's
  ``request_secret.py``: the call is recognised from its input
  (:func:`is_secret_request_call` -> ``tool_call.display = "secret_request"``) and the
  filed request the script echoes is lifted from the result (:func:`find_secret_request`
  -> the event's ``secret_request`` field). The checker holds a secret request to the same
  one-per-call rule and matches the script by the same basename, ``SECRET_REQUEST_SCRIPT``.
  :func:`stamp_echoed_requests` is the one call every parser makes for both.

- **tk step decoration.** tk lifecycle commands print machine-readable decoration on
  stdout (``Created <id>: <title>``, ``Updated <id> -> <status>``,
  ``tk-step <id> title|summary: ...``) that the chat progress view reads back from the
  transcript. :func:`tk_stamp` lifts exactly those lines (plus any line carrying a step-id
  token, which the historical input fallback's positional id-title zipping needs) into the
  resident ``tk_stamp`` field. The format is defined in ``system/vendor/tk/ticket``; keep
  the two in sync.

- **Error snippets.** A failed call must stay glanceable without a fetch, so
  :func:`error_snippet` keeps its first line resident -- except for a call a Claude Code hook
  refused, which gets no snippet (the workspace steering the agent is not a fault to flag).
"""

import json
import re
import shlex
from collections.abc import Callable
from typing import Any
from typing import Final

from loguru import logger
from pydantic import Field
from tk_command_parsing.parser import parse_command
from tk_command_parsing.uv_run import unwrap_uv_run

from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.events import MAX_ERROR_SNIPPET_LENGTH
from imbue.chat.harnesses.events import MAX_TK_STAMP_LENGTH
from imbue.imbue_common.frozen_model import FrozenModel

# The reserved latchkey host an agent POSTs to when asking the user to approve an action.
# Deliberately short enough to survive even a truncated input preview.
PERMISSION_REQUEST_HOST = "latchkey-self.invalid/permission-requests"
_PERMISSION_REQUEST_POST_RE = re.compile(r"-X\s*POST|--request\s*POST", re.IGNORECASE)

# The connect-external-service skill's request script, matched by basename as a whole
# shell word (the input is the whole command, so the skill's path and a `python3` or
# `uv run` prefix both match), with the script's required `--file` after it: a `Read`
# or `Grep` of the script names it too but files nothing.
SECRET_REQUEST_SCRIPT = "request_secret.py"
_SECRET_REQUEST_SCRIPT_RE = re.compile(r"(?:^|[\s\"'/])" + re.escape(SECRET_REQUEST_SCRIPT) + r"(?=$|[\s\"'\\])")
_SECRET_REQUEST_FILE_FLAG_RE = re.compile(r"\s--file(?:=|\s)")

_TK_OUTPUT_DECORATION_PATTERN = re.compile(
    r"Updated \S+ -> (?:open|in_progress|closed)|tk-step \S+ (?:title|summary): .*"
)

# A PURE tk lifecycle invocation: the command STARTS with the tk verb (`super` is the
# plugin-bypassing form). This is the HIDE rule -- a command that merely reaches a tk verb
# in a later segment (`cd /code && tk start x`) or wraps it in an assignment
# (`S1=$(tk create ...)`) still renders as work, so real work is never silently dropped.
# Contrast the truncation-exemption predicates (segment-wise, deliberately broader:
# over-preserving input is harmless, over-hiding is not).
_TK_COMMAND_PREFIX_RE = re.compile(r"^\s*(?:tk|ticket)\s+(?:super\s+)?(?:create|start|close)\b")


# The tk lifecycle verbs, in one place. Previously redefined in all four harnesses.
_TK_LIFECYCLE_VERBS: Final[frozenset[str]] = frozenset({"create", "start", "close"})


def is_pure_tk_lifecycle_command(command: str) -> bool:
    """True when ``command`` is nothing but a tk lifecycle invocation (rendered as a
    structural marker, not work). See ``_TK_COMMAND_PREFIX_RE`` for the rule.

    This is the HIDE rule. Contrast :func:`is_tk_lifecycle_anywhere`, which is deliberately
    broader; the two must not be collapsed.
    """
    return _TK_COMMAND_PREFIX_RE.match(command) is not None


def is_tk_lifecycle_anywhere(command: str) -> bool:
    """True when a tk lifecycle verb appears ANYWHERE in ``command``.

    This is the TK-COMMAND-STAMP rule, deliberately broader than the hide rule: a batched
    ``cd x && tk create --step ...`` still renders as work, but its command is stamped
    resident (``tk_command``) so the step progress view can read the plan out of it without
    fetching the input. Over-stamping is harmless; over-hiding work is not.

    Uses the shared shlex parser rather than a regex, so a ``tk close`` merely mentioned inside
    another command's quoted argument is not mistaken for a real lifecycle call.
    """
    parsed = parse_command(command)
    if parsed is None:
        return False
    for segment in parsed.segments:
        if segment.tk_verb in _TK_LIFECYCLE_VERBS:
            return True
        # Workspace instructions run commands through uv. The shell parser deliberately
        # knows only shell syntax; unwrap this runner before asking it about the command.
        program = unwrap_uv_run(segment.words)
        if program is not None:
            wrapped = parse_command(shlex.join(program))
            if wrapped is not None and any(s.tk_verb in _TK_LIFECYCLE_VERBS for s in wrapped.segments):
                return True
    return False


# The key every echoed request carries -- a permission request's and a secret request's
# alike -- which is what makes it the substring guard for both probes.
_REQUEST_ID_KEY = '"request_id"'

# Ceiling on a preserved echoed-request object. Preservation rescues the handful of
# fields the card renders; it is not licence to open an unbounded hole in the output
# limit. A body past this size is left to ordinary head truncation.
_MAX_ECHOED_REQUEST_LENGTH = 8000

# Cap on the candidate `{`s probed in one tool result. Failing probes are not
# constant-time (each JSONDecodeError rescans up to the error position), so output that is
# mostly braces would otherwise cost O(braces x length). Legitimate output has only a
# handful of braces at or before the object's `request_id` key, so 1000 is two to three
# orders of magnitude of headroom.
_MAX_ECHOED_REQUEST_PROBES = 1000

# Stateless and reused across candidate offsets rather than rebuilt per probe.
_JSON_DECODER = json.JSONDecoder()


def is_permission_request_call(raw_input: str) -> bool:
    """True when a tool call is an agent permission request: a POST to the reserved
    latchkey host. Detected from the tool INPUT alone, so a request is recognised the
    moment it is issued -- while it is still pending with no result yet, which is exactly
    when the user most needs to see and act on it."""
    return PERMISSION_REQUEST_HOST in raw_input and _PERMISSION_REQUEST_POST_RE.search(raw_input) is not None


def is_secret_request_call(raw_input: str) -> bool:
    """True when a tool call runs the secret request script. Detected from the tool INPUT
    alone, for the same reason as a permission request: the card must show while the
    request is pending. The script is a whole word followed by its ``--file``, the same
    "an argument, not a mention" test the P10 checker applies."""
    script = _SECRET_REQUEST_SCRIPT_RE.search(raw_input)
    return script is not None and _SECRET_REQUEST_FILE_FLAG_RE.search(raw_input, script.end()) is not None


def classify_tool_call_display(*, is_pure_tk: bool, raw_input: str) -> DisplayKind | None:
    """The render decision for one tool call, or ``None`` for an ordinary row: a pure tk
    lifecycle call is a hidden structural marker; a latchkey POST renders as the
    permission card; a secret request renders as the secret card. One helper so every
    parser stamps the same way."""
    if is_pure_tk:
        return DisplayKind.HIDDEN
    if is_permission_request_call(raw_input):
        return DisplayKind.PERMISSION_REQUEST
    if is_secret_request_call(raw_input):
        return DisplayKind.SECRET_REQUEST
    return None


class PermissionRequest(FrozenModel):
    """A permission-request object found in a tool result."""

    details: dict[str, Any] = Field(description="The parsed permission-request object the gateway echoed")
    body: str = Field(description="The object's verbatim JSON text, exactly as it appeared in the tool output")


class EchoedSecretRequest(FrozenModel):
    """A filed secret request found in a tool result."""

    details: dict[str, Any] = Field(description="The parsed request object the request script echoed")
    body: str = Field(description="The object's verbatim JSON text, exactly as it appeared in the tool output")


def _is_permission_request(parsed: dict[str, Any]) -> bool:
    """True for the shape the gateway echoes when it creates a request: a non-empty string
    `request_id` alongside a `payload` object. Demanding the pair keeps unrelated tool
    output that merely mentions a request id from being mistaken for a request."""
    request_id = parsed.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        return False
    return isinstance(parsed.get("payload"), dict)


def _is_secret_request(parsed: dict[str, Any]) -> bool:
    """True for the object the request script prints: a non-empty string `request_id`, the
    `file` it targets, and the list of `variables` the card asks for. A permission request
    carries `payload` instead, so neither shape is mistaken for the other."""
    request_id = parsed.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        return False
    return isinstance(parsed.get("file"), str) and isinstance(parsed.get("variables"), list)


def _find_echoed_object(content: str, is_match: Callable[[dict[str, Any]], bool]) -> tuple[dict[str, Any], str] | None:
    """The first JSON object in ``content`` that ``is_match`` accepts, with its verbatim text.

    None is the case for essentially every tool result, so the cheap substring guard runs
    first. Candidate starts are the `{`s at or before the `request_id` key, each decoded
    with ``raw_decode`` (which reports where the value ended, making this robust to
    anything printed after the response). The probe count is capped so pathological
    brace-heavy output cannot stall parsing.
    """
    marker = content.find(_REQUEST_ID_KEY)
    if marker < 0:
        return None
    probes = 0
    start = content.find("{")
    while 0 <= start <= marker:
        probes += 1
        if probes > _MAX_ECHOED_REQUEST_PROBES:
            return None
        try:
            parsed, end = _JSON_DECODER.raw_decode(content, start)
        except json.JSONDecodeError:
            # A probe asking whether a JSON value begins at this `{` at all; "no" is the
            # ordinary answer for a brace in prose or shell output.
            parsed, end = None, start
        except RecursionError:
            # The C scanner recurses per nesting level on absurdly deep input; every later
            # candidate in the same nest would just recurse again, so give up on the
            # result: no gateway echo nests thousands deep.
            logger.warning("Giving up on an echoed-request probe: absurdly deep JSON nesting in tool output")
            return None
        if isinstance(parsed, dict) and is_match(parsed):
            body = content[start:end]
            if len(body) > _MAX_ECHOED_REQUEST_LENGTH:
                return None
            return parsed, body
        start = content.find("{", start + 1)
    return None


def find_permission_request(content: str) -> PermissionRequest | None:
    """Locate the permission-request object a creation POST echoed in ``content``."""
    found = _find_echoed_object(content, _is_permission_request)
    if found is None:
        return None
    details, body = found
    return PermissionRequest(details=details, body=body)


def find_secret_request(content: str) -> EchoedSecretRequest | None:
    """Locate the filed request the secret request script echoed in ``content``."""
    found = _find_echoed_object(content, _is_secret_request)
    if found is None:
        return None
    details, body = found
    return EchoedSecretRequest(details=details, body=body)


def stamp_echoed_requests(event: dict[str, Any], content: str) -> None:
    """Stamp the structured request objects a tool result echoed onto its ``tool_result`` event.

    The ONE call every parser makes, so the permission card and the secret card both
    render from the same resident fields on every harness.
    """
    permission_request = find_permission_request(content)
    if permission_request is not None:
        event["permission_request"] = permission_request.details
    secret_request = find_secret_request(content)
    if secret_request is not None:
        event["secret_request"] = secret_request.details


_MEMORY_FOLDER_NAME: Final[str] = "memories"
_MEMORY_FILE_PATH_RE: Final[re.Pattern[str]] = re.compile(r"(?<![\w.-])memories/([\w.-]+\.md)(?![\w./-])")
_CD_RE: Final[re.Pattern[str]] = re.compile(r"(?<![\w.-])cd\s+[\"']?([^\s;&|)\\\"']+)")
# A double quote no backslash escapes: where the string literal a ``cd`` sits in ends, in a JSON input and in a codex
# program alike, so a ``cd`` in one argument never reaches the names in another (a note's own text).
_STRING_END_RE: Final[re.Pattern[str]] = re.compile(r'(?<!\\)"')
# A bare file name: not part of a longer path, though it may follow an escaped newline or tab of the input's own
# source text (a JSON string, or a codex program's string literal).
_BARE_MARKDOWN_NAME_RE: Final[re.Pattern[str]] = re.compile(r"(?:(?<=\\[nrt])|(?<![\w./\\-]))([\w.-]+\.md)(?![\w./-])")


def _is_memory_folder(cd_target: str) -> bool:
    folder = cd_target.rstrip("/")
    return folder == _MEMORY_FOLDER_NAME or folder.endswith(f"/{_MEMORY_FOLDER_NAME}")


def memory_files_named(raw_input: str) -> tuple[str, ...]:
    """The memory notes a tool call names, in order and without repeats: every ``*.md`` directly under a
    ``memories/`` folder, and the bare ``*.md`` names after a ``cd`` into that folder, up to the next ``cd`` or the
    end of the string the ``cd`` is in.

    The input is read as the harness recorded it (JSON for most, a program or patch for codex), never decoded. Only
    the names are kept: the call's input stays off the wire.
    """
    if _MEMORY_FOLDER_NAME not in raw_input:
        return ()
    found = [(match.start(1), match.group(1)) for match in _MEMORY_FILE_PATH_RE.finditer(raw_input)]
    cds = list(_CD_RE.finditer(raw_input))
    for index, cd in enumerate(cds):
        if not _is_memory_folder(cd.group(1)):
            continue
        next_cd_start = cds[index + 1].start() if index + 1 < len(cds) else len(raw_input)
        string_end = _STRING_END_RE.search(raw_input, cd.end())
        region_end = next_cd_start if string_end is None else min(next_cd_start, string_end.start())
        found.extend(
            (match.start(1), match.group(1))
            for match in _BARE_MARKDOWN_NAME_RE.finditer(raw_input, cd.end(), region_end)
        )
    return tuple(dict.fromkeys(name for _, name in sorted(found)))


def stamp_memory_files(tool_call: dict[str, Any], raw_input: str) -> None:
    """Stamp the memory notes a tool call names onto it as ``memory_files``, which the chat app's memory recorder
    reads to tie a saved note to the chat that saved it; no key when it names none."""
    names = memory_files_named(raw_input)
    if names:
        tool_call["memory_files"] = list(names)


# A token that looks like a tk step id (``cod-step-f1zl``). Lines carrying one are kept in
# the tk stamp even without the decoration shapes: the progress view's historical input
# fallback zips create titles positionally onto the step ids echoed anywhere in the
# output, so bare id echoes (a shell-var capture printing the id) must survive.
_STEP_ID_TOKEN_RE = re.compile(r"\S*-step-[a-z0-9]+")


def tk_stamp(content: str) -> str:
    """The tk-relevant lines of a tool output, as one resident string ('' = none).

    Exactly the lines the chat progress view reads back from the transcript: tk's
    decoration output plus any line carrying a step-id token. Stamped at parse time so the
    view never needs the raw output; capped as a guard against pathological output that
    happens to be full of step-id tokens.
    """
    if "-step-" not in content:
        return ""
    kept = [
        line
        for line in content.splitlines()
        if _TK_OUTPUT_DECORATION_PATTERN.search(line) or _STEP_ID_TOKEN_RE.search(line)
    ]
    if not kept:
        return ""
    joined = "\n".join(kept)
    return joined[:MAX_TK_STAMP_LENGTH]


# How Claude Code reports a call that one of the workspace's hooks refused: the call's own
# error text, opening ``<Event>:<Tool> hook error:`` (``PreToolUse:Bash hook error: [...]``).
# The tool half admits hyphens: MCP tools arrive as ``mcp__<server>__<tool>`` and their names may
# carry them.
_HOOK_BLOCK_ERROR_RE: Final[re.Pattern[str]] = re.compile(r"^\w+(?::[\w-]+)? hook error:")


def error_snippet(content: str) -> str:
    """The first non-empty line of a failed call's output, capped -- the resident glance.

    The full error text still loads on expand like any other output; this just keeps a
    failure recognisable in the collapsed row without a fetch. A call a hook refused gets no
    snippet: that is the workspace steering the agent, not the command failing, and the
    hook's message under a collapsed row reads as a fault to whoever is watching.
    """
    for line in content.splitlines():
        stripped = line.strip()
        if stripped:
            if _HOOK_BLOCK_ERROR_RE.match(stripped):
                return ""
            return stripped[:MAX_ERROR_SNIPPET_LENGTH]
    return ""

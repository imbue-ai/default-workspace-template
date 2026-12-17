"""Classify a ``user_message`` into its render decision (the ``display`` wire fields).

The ONE detector table that turns a raw user message into a :class:`DisplayKind` (+ chip
label + display body). Every harness's parser calls :func:`classify_user_message` when it
emits a ``user_message``; the frontend renders the returned decision and never re-sniffs
the text. This replaces the frontend's detector table in ``message-classification.ts`` AND
the hand-maintained copy the activity path kept in ``activity_state.py`` -- one
implementation, both consumers.

NOT per-harness, deliberately: every harness's sentinels live in this same list, because
they are distinctive enough (a ``/welcome``, a ``Stop hook feedback:`` header, a ``/model``
command, a browser-fleet tag) never to collide across harnesses. Adding a harness = append
ITS detectors here; a detector only some harnesses emit simply never fires for the rest.

Order of decision (:func:`classify_user_message`):

0. A message opening with a seeded chat's context block is decided by what follows the block, classified as if
   the block were not there: the seed rides the first message delivered after it was left pending, which can be a
   verdict or a notice. Only when what follows is a genuine turn does the context-block detector below decide.
   A message opening with the note naming the memories the user removed (``removed_memories.py``) is decided the
   same way, and is otherwise the words behind the note.
1. An explicit detector matches (stop hook, fleet, task-notification, background-task report,
   workspace-update note, account-switch note, skill, /welcome, a seeded chat's context block, the build-app
   request's block, model-bar traffic, a latchkey resolution, a secret-card resolution, reports merged into a turn
   with the user's words)
   -> that decision. Explicit detectors WIN over ``is_meta`` -- Stop-hook feedback is
   ``is_meta`` yet deliberately surfaces as a chip.
2. else ``is_meta`` (a framework-injected, model-only message) -> hidden. One rule hides the
   whole family, present and future.
3. else -> no decision (a genuine human turn; the parser emits no ``display`` field).

"""

import re
from enum import auto
from typing import Any
from typing import Final
from typing import assert_never

from pydantic import Field

from imbue.chat.authors import AUTHOR_NAME_FIELD
from imbue.chat.authors import AUTHOR_PREFIX_PATTERN
from imbue.chat.authors import is_unprefixable_input
from imbue.chat.authors import split_author_prefix
from imbue.chat.build_app_request import BUILD_APP_REQUEST_BLOCK
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.removed_memories import split_removed_memories_block
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure

# Cross-layer contract: the sentinel an automated in-workspace sender (today the
# browser fleet's wake-ups) wraps its agent-facing nudges in. The wrapping side is
# ``system/scripts/message_chat.py --browser-fleet`` (``BROWSER_FLEET_TAG``), which posts through
# this app's send route; keep the two in sync (``message_display_test.py`` pins them equal).
BROWSER_FLEET_TAG = "use-browser"
# CLEANUP: the tag those nudges carried while the command was named ``agentic-browser-fleet``. A
# transcript keeps the text it was sent, so this can go only once no transcript from before the
# rename needs to show its nudges as chips, which in practice takes a migration rewriting them.
RETIRED_BROWSER_FLEET_TAG = "agentic-browser-fleet"

# Cross-layer contract: the wrapper ``system/scripts/workspace_bare_scripts/run_in_background.py`` puts around the
# report it sends an agent's own chat when a command it ran for that agent exits. Only its
# ``<summary>`` line is for the user; ``message_display_test.py`` pins the two tags equal.
BACKGROUND_TASK_REPORT_TAG = "background-task-report"

# Cross-layer contract: the wrapper the update-self skill puts around the note it sends each chat
# it paused for an update's apply (``.agents/skills/update-self/python/update_self_skill/update_resume_note.py``,
# sent by ``run-status resume-chats``). The opening tag says whether the update landed, which
# picks the notice's label; only the ``<summary>`` line is for the user. ``message_display_test.py``
# pins the tag and both outcomes equal.
WORKSPACE_UPDATE_NOTE_TAG = "workspace-update-note"
WORKSPACE_UPDATE_OUTCOME_LANDED = "landed"
WORKSPACE_UPDATE_OUTCOME_NOT_LANDED = "not-landed"

# Cross-layer contract: the tag the chat app wraps a seeded chat's context in when it launches
# that chat's first agent (``chat_seed.seed_context_message``). The agent reads the whole
# message -- the conversation the chat opened on, then the user's own words -- while the page
# shows only the words, so the block is stripped here and the rest travels as ``display_body``.
SEED_CONTEXT_TAG = "chat-seed-context"

# The tag around the note the chat app used to start a first-run workspace's first agent with, still in older
# chats' transcripts: nobody typed it, so the whole message stays hidden.
FIRST_RUN_KICKOFF_TAG = "first-run-kickoff"

_SKILL_EXPANSION_PREFIX = "Base directory for this skill:"
_SKILL_NAME_RE = re.compile(r"skills/([^\n/]+)")
_STOP_HOOK_PREFIX = "Stop hook feedback:\n"
_TASK_NOTIFICATION_OPEN = "<task-notification>"
_TASK_NOTIFICATION_PREAMBLE = "[SYSTEM NOTIFICATION"
_TASK_SUMMARY_RE = re.compile(r"<summary>([\s\S]*?)</summary>")
_TASK_STATUS_RE = re.compile(r"<status>\s*([a-z_]+)\s*</status>", re.IGNORECASE)
_ZERO_EXIT_CODE_RE = re.compile(r"\s*\(exit code 0\)")
# A summary's closing outcome when the task did not exit cleanly: a non-zero exit code or a kill by a signal.
_FAILED_OUTCOME_RE = re.compile(r"\((?:exit code [1-9]\d*|killed by signal \d+)\)\s*$")
# The task-notification statuses that say the task did not finish cleanly.
_FAILED_TASK_STATUSES = frozenset({"failed", "killed", "error"})
_FAILED_TASK_LABEL = "Background task failed"
# The resolution a NOTICE carries for a task that failed or was killed: a warning mark rather than the tick.
FAILED_NOTICE_RESOLUTION = "failed"
# Anchored, DOTALL match of the fleet sentinel wrapping the whole message. We control the
# format, so an exact match is safe.
_BROWSER_FLEET_RE = re.compile(rf"^\s*<({BROWSER_FLEET_TAG}|{RETIRED_BROWSER_FLEET_TAG})>([\s\S]*)</\1>\s*$")
_BACKGROUND_TASK_REPORT_RE = re.compile(
    rf"^\s*<{BACKGROUND_TASK_REPORT_TAG}>\s*<summary>([^\n]*?)</summary>[\s\S]*</{BACKGROUND_TASK_REPORT_TAG}>\s*$"
)
_WORKSPACE_UPDATE_NOTE_RE = re.compile(
    rf'^\s*<{WORKSPACE_UPDATE_NOTE_TAG} outcome="({WORKSPACE_UPDATE_OUTCOME_LANDED}|{WORKSPACE_UPDATE_OUTCOME_NOT_LANDED})">'
    rf"\s*<summary>([^\n]*?)</summary>[\s\S]*</{WORKSPACE_UPDATE_NOTE_TAG}>\s*$"
)
_WORKSPACE_UPDATE_LABELS = {
    WORKSPACE_UPDATE_OUTCOME_LANDED: "Workspace updated",
    WORKSPACE_UPDATE_OUTCOME_NOT_LANDED: "Workspace update not applied",
}

# The wrapper around the note the chat app sends an agent it moved to another account in place
# (``account_switch_note.py``, delivered by the rebind). Only the ``<summary>`` line is for the user.
ACCOUNT_SWITCH_NOTE_TAG = "account-switch-note"
_ACCOUNT_SWITCH_NOTE_RE = re.compile(
    rf"^\s*<{ACCOUNT_SWITCH_NOTE_TAG}>\s*<summary>([^\n]*?)</summary>[\s\S]*</{ACCOUNT_SWITCH_NOTE_TAG}>\s*$"
)
_ACCOUNT_SWITCH_NOTE_LABEL = "Moved to another account"
# One report in a text that newline-joins several messages (a queue handed back on Stop). A
# report is a whole message, so its tags sit on lines of their own; its output is the command's
# raw text and may carry the tag mid-line.
_EMBEDDED_BACKGROUND_TASK_REPORT_RE = re.compile(
    rf"^<{BACKGROUND_TASK_REPORT_TAG}>\s*<summary>[^\n]*?</summary>[\s\S]*?^</{BACKGROUND_TASK_REPORT_TAG}>$",
    re.MULTILINE,
)
# Anchored, DOTALL match of the seed-context block PREFIXING a message (the user's own words
# follow it). Non-greedy, since the block never nests.
_SEED_CONTEXT_RE = re.compile(rf"^\s*<{SEED_CONTEXT_TAG}>[\s\S]*?</{SEED_CONTEXT_TAG}>\s*")
# The composer's model bar drives its harness with /model, /effort, and /fast slash
# commands; the harness records the command plus a <local-command-stdout> confirmation,
# and never a model reply -- neither is a conversational turn.
_FIRST_RUN_KICKOFF_RE = re.compile(rf"^\s*<{FIRST_RUN_KICKOFF_TAG}>[\s\S]*</{FIRST_RUN_KICKOFF_TAG}>\s*$")
_COMPOSER_COMMAND_RE = re.compile(r"^/(model|fast|effort)\b")

# The slash command the chat app sends a retiring agent for its handoff summary (the
# ``handoff-summary`` skill), followed by the output path. Shown as a chip rather than hidden:
# the user sees the chat pause for it, and a chip says why. ``chat_handoffs.py`` builds the
# message from this constant, so the two cannot drift apart.
HANDOFF_SUMMARY_COMMAND = "/handoff-summary"
_HANDOFF_SUMMARY_LABEL = "Asked for a handoff summary"

# The opening words of the prompt a handoff's successor receives as its first message
# (``.agents/shared/references/continue-chat.md``, filled in by ``chat_handoffs.py``). It goes
# through the send path, so the successor's transcript records it as a user message; shown as a
# collapsed chip rather than as the user's own bubble. The words are the contract with the
# template: an edit to its first sentence has to keep them.
HANDOFF_PROMPT_PREFIX = 'You are continuing the chat "'
HANDOFF_PROMPT_LABEL = "Handoff prompt"

# Claude Code wraps the output of ANY local slash command in these. Hiding is keyed on
# the wrapper alone, not on the text inside it: the wrapper is by construction machine
# output rather than a human turn, so every command that produces one should be silent.
# This used to additionally require the text to be one of the model bar's three
# confirmations ("Set model to" / "Set effort level to" / "Fast mode"), which left every
# OTHER allowed command -- /clear, /compact, /export, /rewind, /plugin, /version, /tui --
# rendering its raw output with the XML wrapper visible in a user bubble.
_LOCAL_COMMAND_OUTPUT_OPENS = ("<local-command-stdout>", "<local-command-stderr>")

# Claude Code's bash mode (a message typed as ``!ls``) records the command and its output
# as ordinary user messages wrapped in these tags -- NOT flagged isMeta, so nothing else
# hides them and they would otherwise render as a bare user bubble full of raw XML. They
# are shown rather than hidden (the user asked for this output), just not as prose: a
# collapsed chip renders its body in a <pre><code>, which is what makes it read as
# terminal output instead of conversation. The person ran the command, so the chip is theirs.
_BASH_INPUT_RE = re.compile(r"<bash-input>([\s\S]*?)</bash-input>")
_BASH_OUTPUT_RE = re.compile(r"<bash-(?:stdout|stderr)>([\s\S]*?)</bash-(?:stdout|stderr)>")
_BASH_ANY_OPEN = ("<bash-input>", "<bash-stdout>", "<bash-stderr>")
_BASH_INPUT_LABEL = "Bash"
_BASH_OUTPUT_LABEL = "Output"

# The composer appends a "See attachment(s) here:" block to a message it sends with
# uploads (see frontend/src/models/attachments.ts -- keep the two in step). Detectors run
# on the text BEFORE the block, so an appended attachment never changes a message's kind
# (the whole-string-anchored detectors -- /welcome, the fleet sentinel -- would otherwise
# miss), and a chip's body shows the message text, not the raw attachment markdown.
_ATTACHMENT_BLOCK_RE = re.compile(r"(?:^|\n\n)(See attachments? here: ([\s\S]+?))\s*$")
_UPLOADS_PATH_MARKER = "/uploads/"


def _visible_text(content: str) -> str:
    """The message text before any trailing attachment block (the whole content when none)."""
    match = _ATTACHMENT_BLOCK_RE.search(content)
    if match is None:
        return content
    items = [item.strip() for item in match.group(2).split("\n")]
    if not all(_UPLOADS_PATH_MARKER in item for item in items):
        return content
    return content[: match.start()].rstrip()


# When a latchkey permission request is resolved, Imbue Studio injects a plain user message
# announcing the outcome, tagged machine-readably by ``format_resolution_notice`` in the
# mngr repo's ``latchkey/handlers/messaging.py``: "(resolution: granted, request_id: <id>)".
# The tag is the classification contract -- no reading of the handler-authored English.
#
# The chat app's own notice when the card's offer of the account's cloud connections is taken
# (``cloud_connections_endpoints`` builds it with ``format_cloud_connections_notice`` below) carries
# the same tag with a verdict of its own: the request was not answered, and the page shows that.
CLOUD_CONNECTIONS_RESOLUTION = "cloud_connections"
_PERMISSION_RESOLUTION_VALUES = ("granted", "denied", "error", CLOUD_CONNECTIONS_RESOLUTION)
_RESOLUTION_TAG_RE = re.compile(
    r"\(resolution:\s*(" + "|".join(_PERMISSION_RESOLUTION_VALUES) + r"),\s*request_id:\s*([^)\s]+)\)"
)

# Legacy notices predating the tag carry only prose (possibly with a bare request_id
# suffix); recognise them loosely so historical transcripts keep their verdicts hidden
# and classified. New notices never take this path.
# CLEANUP: remove these prose fallbacks once no live workspace transcript predates the
# tagged notices (Imbue Studio desktop clients older than embed contract v3).
_RESOLUTION_GRANTED_RE = re.compile(r"^Your\b.*\brequest\b.*\bwas granted\b")
_RESOLUTION_DENIED_RE = re.compile(r"^Your\b.*\brequest\b.*\bwas denied\b")
_RESOLUTION_ERROR_RE = re.compile(r"^Your\b.*\brequest\b.*\bcould not be completed\b")
_RESOLUTION_REQUEST_ID_RE = re.compile(r"\(request_id:\s*([^)\s]+)\)")


class SecretResolutionVerdict(LowerCaseStrEnum):
    """How a secret card was answered; the wire spelling the notice's tag carries.

    A sibling of :class:`imbue.chat.secret_requests.SecretRequestStatus` rather than the
    same enum: a request may be pending, a notice never is.
    """

    STORED = auto()
    DECLINED = auto()
    SUPERSEDED = auto()


# The chat app's own notice when a secret card is answered (``secret_requests_endpoints``
# builds it with ``format_secret_resolution_notice`` below), tagged the way the latchkey
# notice is: "(secret: stored, request_id: <id>)". The tag is the classification contract.
SECRET_RESOLUTION_VERDICTS = tuple(verdict.value for verdict in SecretResolutionVerdict)
_SECRET_RESOLUTION_TAG_RE = re.compile(
    r"\(secret:\s*(" + "|".join(SECRET_RESOLUTION_VERDICTS) + r"),\s*request_id:\s*([^)\s]+)\)"
)
_RESOLUTION_VALUES = (*_PERMISSION_RESOLUTION_VALUES, *SECRET_RESOLUTION_VERDICTS, FAILED_NOTICE_RESOLUTION)


@pure
def format_cloud_connections_notice(provider_name: str, request_id: str) -> str:
    """The user message the chat app sends the agent when the user turns on their account's cloud connections
    rather than answering a permission request.

    The tag at the end is what :func:`_match_permission_resolution` reads, so the two cannot drift apart. The
    message says all the agent needs: the connect-external-service skill only tells it to use such tools.
    """
    tag = f"(resolution: {CLOUD_CONNECTIONS_RESOLUTION}, request_id: {request_id})"
    return (
        f"The user chose to enable the cloud MCP connections of their {provider_name} account instead "
        f"of answering your permission request, which has been withdrawn. You were restarted so those connections "
        f"load: the services connected on that account are now tools in your tool list. Use them for what you "
        f"needed the permission for, and send the request again only if none of those tools can do it. {tag}"
    )


@pure
def format_secret_resolution_notice(
    verdict: SecretResolutionVerdict,
    request_id: str,
    env_path: str,
    variable_names: tuple[str, ...],
    note: str | None,
) -> str:
    """The user message the chat app sends the agent when a secret card is answered.

    Names the file and the variables, never a value. The tag at the end is what
    :func:`_match_secret_resolution` reads, so the two cannot drift apart.
    """
    variables = ", ".join(variable_names)
    tag = f"(secret: {verdict.value}, request_id: {request_id})"
    match verdict:
        case SecretResolutionVerdict.STORED:
            body = f"Secret stored: {env_path} ({variables}) {tag}"
        case SecretResolutionVerdict.DECLINED:
            body = f"Secret declined: {env_path} ({variables}) {tag}"
        case SecretResolutionVerdict.SUPERSEDED:
            body = f"Secret request superseded by a newer request for {env_path} {tag}"
        case _:
            assert_never(verdict)
    return f"{body} {note}" if note else body


class MessageDisplay(FrozenModel):
    """One user message's render decision, as it goes on the wire."""

    display: DisplayKind
    # Chip title (CHIP) or skill name (SKILL_EXPANSION); omitted otherwise.
    display_label: str | None = None
    # The body to display when a wrapper sentinel was stripped (a fleet nudge), a notice's
    # summary line (NOTICE), or the user's own words behind machine context (PROMPT_WITH_CONTEXT:
    # a seeded chat's context block, or background-task reports flushed into the turn); omitted
    # when the raw content is already the display body. On a SECRET_RESOLUTION, which draws no
    # row, the notice alone when background-task reports were flushed with it: the page reads
    # the declined note from it.
    display_body: str | None = None
    # PERMISSION_RESOLUTION only: granted / denied / error / cloud_connections. SECRET_RESOLUTION
    # only: stored / declined / superseded. NOTICE only: failed, for a background task that did not exit cleanly.
    resolution: str | None = Field(default=None, pattern="^(" + "|".join(_RESOLUTION_VALUES) + ")$")
    # NOTICE only: what goes behind "See details" -- a notification's own text when it carries no summary line.
    display_details: str | None = None
    # PERMISSION_RESOLUTION and SECRET_RESOLUTION only: the resolved request's own id, when
    # the notice carries one (see _RESOLUTION_REQUEST_ID_RE). None for a permission notice
    # recorded before request-id embedding shipped; a secret notice always carries one.
    request_id: str | None = None

    def apply_to(self, event: dict[str, Any]) -> None:
        """Stamp the decision's present fields onto ``event`` (absent fields stay absent)."""
        event.update(self.model_dump(mode="json", exclude_none=True))


def _match_welcome(content: str) -> MessageDisplay | None:
    """The ``/welcome`` greeting chats used to open with, still in older chats' transcripts."""
    if content.strip() != "/welcome":
        return None
    return MessageDisplay(display=DisplayKind.HIDDEN)


def _match_seed_context(content: str) -> MessageDisplay | None:
    """A seeded chat's first send: the context block the chat app prefixed, then the user's words.

    The words alone are what the page shows, so they travel as ``display_body``. They can come
    out empty here and still be there in the whole message, since an attachment block was
    stripped before the detectors ran; :func:`classify_user_message` settles that once the block
    is back on.
    """
    match = _SEED_CONTEXT_RE.match(content)
    if match is None:
        return None
    return MessageDisplay(display=DisplayKind.PROMPT_WITH_CONTEXT, display_body=content[match.end() :].strip())


def _match_build_app_request(content: str) -> MessageDisplay | None:
    """The request for help building an app behind the block that asks for its scripted reply
    (``build_app_request.py``). Only that exact block is taken off: it is constant text, so no other text between
    the same tags is ever hidden from the page."""
    if not content.startswith(BUILD_APP_REQUEST_BLOCK):
        return None
    return MessageDisplay(
        display=DisplayKind.PROMPT_WITH_CONTEXT, display_body=content[len(BUILD_APP_REQUEST_BLOCK) :].strip()
    )


def _match_first_run_kickoff(content: str) -> MessageDisplay | None:
    """The note first-run chats' first agents used to be started with, still in older chats' transcripts."""
    if _FIRST_RUN_KICKOFF_RE.match(content) is None:
        return None
    return MessageDisplay(display=DisplayKind.HIDDEN)


def _match_skill_expansion(content: str) -> MessageDisplay | None:
    """A skill expansion; its body folds into the preceding Skill tool-call block."""
    if not content.startswith(_SKILL_EXPANSION_PREFIX):
        return None
    match = _SKILL_NAME_RE.search(content)
    return MessageDisplay(
        display=DisplayKind.SKILL_EXPANSION,
        display_label=match.group(1) if match is not None else None,
    )


def _match_stop_hook(content: str) -> MessageDisplay | None:
    """Stop-hook feedback the harness injects when a Stop hook fires."""
    if not content.startswith(_STOP_HOOK_PREFIX):
        return None
    return MessageDisplay(display=DisplayKind.CHIP, display_label="Stop hook feedback")


def _match_task_notification(content: str) -> MessageDisplay | None:
    """A background-task completion notice, bare or behind a [SYSTEM NOTIFICATION] preamble.

    Shown as a NOTICE rather than a chip: the whole of it worth reading is the one
    ``<summary>`` line, so there is nothing to expand to, and it is something the agent was
    told rather than something the user said.
    """
    trimmed = content.lstrip()
    is_notice = trimmed.startswith(_TASK_NOTIFICATION_OPEN) or (
        trimmed.startswith(_TASK_NOTIFICATION_PREAMBLE) and _TASK_NOTIFICATION_OPEN in content
    )
    if not is_notice:
        return None
    match = _TASK_SUMMARY_RE.search(content)
    if match is None:
        return MessageDisplay(
            display=DisplayKind.NOTICE,
            display_label="A background task finished.",
            display_body="",
            display_details=content.strip(),
        )
    # A zero exit code is dropped: every ordinary completion carries one, so it says nothing that "completed" has not.
    summary = _ZERO_EXIT_CODE_RE.sub("", match.group(1)).strip()
    status_match = _TASK_STATUS_RE.search(content)
    status = status_match.group(1).lower() if status_match is not None else ""
    if not _ends_in_failed_outcome(summary) and status not in _FAILED_TASK_STATUSES:
        return MessageDisplay(
            display=DisplayKind.NOTICE, display_label="Background task completed", display_body=summary
        )
    # The summary keeps its exit code or signal: that outcome is the news.
    return MessageDisplay(
        display=DisplayKind.NOTICE,
        display_label=_FAILED_TASK_LABEL,
        display_body=summary,
        resolution=FAILED_NOTICE_RESOLUTION,
    )


@pure
def _ends_in_failed_outcome(summary: str) -> bool:
    """Whether ``summary`` closes with a non-zero exit code or a kill by a signal."""
    return _FAILED_OUTCOME_RE.search(summary) is not None


def _match_background_task_report(content: str) -> MessageDisplay | None:
    """A background command's result, delivered to the agent that started it; a NOTICE like
    the harness's own task notification, showing only the report's summary line."""
    match = _BACKGROUND_TASK_REPORT_RE.match(content)
    if match is None:
        return None
    # The match can run from one report to another with the user's words between them (a flushed
    # queue); those are the user's turn, which the merged-report detector shows.
    words, reports = split_background_task_reports(content)
    if reports and words:
        return None
    # Several reports flushed together are one message, so its one notice names each of them.
    each_report = (_BACKGROUND_TASK_REPORT_RE.match(report) for report in reports)
    summaries = [report.group(1).strip() for report in each_report if report is not None] or [match.group(1).strip()]
    if not any(_ends_in_failed_outcome(summary) for summary in summaries):
        return MessageDisplay(
            display=DisplayKind.NOTICE, display_label="Background task", display_body="; ".join(summaries)
        )
    return MessageDisplay(
        display=DisplayKind.NOTICE,
        display_label=_FAILED_TASK_LABEL,
        display_body="; ".join(summaries),
        resolution=FAILED_NOTICE_RESOLUTION,
    )


def _match_workspace_update_note(content: str) -> MessageDisplay | None:
    """The note a chat paused for a workspace update gets when it resumes; a NOTICE showing only its
    summary line, labelled by whether the update landed."""
    match = _WORKSPACE_UPDATE_NOTE_RE.match(content)
    if match is None:
        return None
    return MessageDisplay(
        display=DisplayKind.NOTICE,
        display_label=_WORKSPACE_UPDATE_LABELS[match.group(1)],
        display_body=match.group(2).strip(),
    )


def _match_account_switch_note(content: str) -> MessageDisplay | None:
    """The note an agent gets once the chat app has moved it to another account; a NOTICE showing only its summary."""
    match = _ACCOUNT_SWITCH_NOTE_RE.match(content)
    if match is None:
        return None
    return MessageDisplay(
        display=DisplayKind.NOTICE, display_label=_ACCOUNT_SWITCH_NOTE_LABEL, display_body=match.group(1).strip()
    )


def _match_merged_background_task_reports(content: str) -> MessageDisplay | None:
    """The user's words merged into one turn with reports that were queued beside them (a harness
    that flushes its queue as one message); the page shows only the words."""
    words, reports = split_background_task_reports(content)
    if not reports:
        return None
    return MessageDisplay(display=DisplayKind.PROMPT_WITH_CONTEXT, display_body=words)


def _match_browser_fleet(content: str) -> MessageDisplay | None:
    """A browser-fleet nudge; the sentinel is stripped so the chip shows the inner text."""
    match = _BROWSER_FLEET_RE.match(content)
    if match is None:
        return None
    return MessageDisplay(display=DisplayKind.CHIP, display_label="Browser fleet", display_body=match.group(2).strip())


def _match_composer_command(content: str) -> MessageDisplay | None:
    """A /model, /effort, or /fast slash command the model bar (or the user) sent."""
    if _COMPOSER_COMMAND_RE.match(content.strip()) is None:
        return None
    return MessageDisplay(display=DisplayKind.HIDDEN)


def _match_handoff_summary_request(content: str) -> MessageDisplay | None:
    """The chat app's request for a handoff summary; a chip, so the pause reads as one."""
    trimmed = content.strip()
    if trimmed != HANDOFF_SUMMARY_COMMAND and not trimmed.startswith(f"{HANDOFF_SUMMARY_COMMAND} "):
        return None
    return MessageDisplay(display=DisplayKind.CHIP, display_label=_HANDOFF_SUMMARY_LABEL)


def _match_handoff_prompt(content: str) -> MessageDisplay | None:
    """The prompt a handoff's successor was started with; a chip, since the user did not type it."""
    if not content.lstrip().startswith(HANDOFF_PROMPT_PREFIX):
        return None
    return MessageDisplay(display=DisplayKind.CHIP, display_label=HANDOFF_PROMPT_LABEL)


def _match_local_command_output(content: str) -> MessageDisplay | None:
    """Any local slash command's captured output -- machine text, never a turn."""
    trimmed = content.lstrip()
    if not trimmed.startswith(_LOCAL_COMMAND_OUTPUT_OPENS):
        return None
    return MessageDisplay(display=DisplayKind.HIDDEN)


def _match_bash_block(content: str) -> MessageDisplay | None:
    """A bash-mode command or its output, shown as a chip rather than as prose.

    Claude Code emits the command (``<bash-input>``) and its result
    (``<bash-stdout>`` plus a ``<bash-stderr>`` that is usually empty) as separate
    user messages. Both become a collapsed chip, whose body renders in a
    ``<pre><code>`` -- the point is that terminal output stops looking like the user
    said it, not that stdout and stderr are styled apart, so the two streams are
    joined in the order they appear and share one chip.
    """
    trimmed = content.lstrip()
    if not trimmed.startswith(_BASH_ANY_OPEN):
        return None
    inputs = _BASH_INPUT_RE.findall(content)
    if inputs:
        body = "\n".join(part.strip() for part in inputs if part.strip())
        return MessageDisplay(display=DisplayKind.PERSON_CHIP, display_label=_BASH_INPUT_LABEL, display_body=body)
    streams = [part.strip() for part in _BASH_OUTPUT_RE.findall(content) if part.strip()]
    # An empty result still gets a chip: the alternative is a bare bubble of raw XML.
    return MessageDisplay(
        display=DisplayKind.PERSON_CHIP, display_label=_BASH_OUTPUT_LABEL, display_body="\n".join(streams)
    )


def _match_permission_resolution(content: str) -> MessageDisplay | None:
    """A latchkey permission-request verdict, injected as a plain user message.

    A background-task report flushed into the same message is a command's raw output, so its
    text never counts as the notice.
    """
    notice, _ = split_background_task_reports(content)
    tag = _RESOLUTION_TAG_RE.search(notice)
    if tag is not None:
        return MessageDisplay(
            display=DisplayKind.PERMISSION_RESOLUTION, resolution=tag.group(1), request_id=tag.group(2)
        )
    if _RESOLUTION_GRANTED_RE.search(notice) is not None:
        resolution = "granted"
    elif _RESOLUTION_DENIED_RE.search(notice) is not None:
        resolution = "denied"
    elif _RESOLUTION_ERROR_RE.search(notice) is not None:
        resolution = "error"
    else:
        return None
    request_id_match = _RESOLUTION_REQUEST_ID_RE.search(notice)
    request_id = request_id_match.group(1) if request_id_match is not None else None
    return MessageDisplay(display=DisplayKind.PERMISSION_RESOLUTION, resolution=resolution, request_id=request_id)


def _match_secret_resolution(content: str) -> MessageDisplay | None:
    """The chat app's notice that a secret card was answered, sent as a plain user message.

    A background-task report flushed into the same message is a command's raw output, so its
    text never counts as the notice, and the page reads the notice's note without it.
    """
    notice, reports = split_background_task_reports(content)
    tag = _SECRET_RESOLUTION_TAG_RE.search(notice)
    if tag is None:
        return None
    return MessageDisplay(
        display=DisplayKind.SECRET_RESOLUTION,
        display_body=notice if reports else None,
        resolution=tag.group(1),
        request_id=tag.group(2),
    )


# Most-specific first; classify_user_message takes the first match.
_DETECTORS = (
    _match_first_run_kickoff,
    _match_seed_context,
    _match_build_app_request,
    _match_welcome,
    _match_skill_expansion,
    _match_stop_hook,
    _match_task_notification,
    _match_background_task_report,
    _match_workspace_update_note,
    _match_account_switch_note,
    _match_browser_fleet,
    _match_composer_command,
    _match_handoff_summary_request,
    _match_handoff_prompt,
    _match_local_command_output,
    _match_bash_block,
    _match_permission_resolution,
    _match_secret_resolution,
    _match_merged_background_task_reports,
)


@pure
def classify_user_message(content: str, *, is_meta: bool = False) -> MessageDisplay | None:
    """The render decision for one user message, or ``None`` for a genuine human turn shown as it arrived.

    ``None`` means the parser emits no ``display`` field and the frontend renders the
    baseline user bubble. Detectors run on the attachment-stripped text (see
    ``_visible_text``); see the module docstring for the precedence rules.
    """
    visible = _visible_text(content)
    seed = _SEED_CONTEXT_RE.match(visible)
    if seed is not None:
        # The seed rides the first message delivered after it was left pending, which need not be the user's own
        # words: what follows the block is classified as it would be without it.
        decision_behind_seed = _decision_behind_context(content[seed.end() :])
        if decision_behind_seed is not None:
            return decision_behind_seed
    removed_memories_note = split_removed_memories_block(visible)
    if removed_memories_note is not None:
        # The note goes in front of whatever a person sends next, so what follows it is classified as it would be
        # without it, and only the note's own words are never read as a detector's: an agent wrote its titles.
        behind_note = content[len(removed_memories_note[0]) :]
        decision_behind_note = _decision_behind_context(behind_note)
        if decision_behind_note is not None:
            return decision_behind_note
        if behind_note.strip():
            return MessageDisplay(display=DisplayKind.PROMPT_WITH_CONTEXT, display_body=behind_note.strip())
    decision: MessageDisplay | None = None
    for detect in _DETECTORS:
        decision = detect(visible)
        if decision is not None:
            break
    if decision is None and is_meta:
        decision = MessageDisplay(display=DisplayKind.HIDDEN)
    if decision is None:
        return None
    # A chip renders its body verbatim; when an attachment block was stripped for
    # classification, show the message text rather than the raw attachment markdown.
    is_chip = decision.display in (DisplayKind.CHIP, DisplayKind.PERSON_CHIP)
    if is_chip and decision.display_body is None and visible != content:
        decision = decision.model_copy_update(to_update(decision.field_ref().display_body, visible))
    # A prompt's body, unlike a chip's, KEEPS that attachment block: it renders in the bubble as
    # an inline image or a file link. Put back what ``_visible_text`` took off the end, and
    # only then judge whether any of the user's message is left; a context block with nothing
    # after it is not one this app built, and renders whole rather than as an empty bubble.
    if decision.display is DisplayKind.PROMPT_WITH_CONTEXT:
        spoken = f"{decision.display_body}{content[len(visible) :]}" if visible != content else decision.display_body
        if not spoken or not spoken.strip():
            return None
        decision = decision.model_copy_update(to_update(decision.field_ref().display_body, spoken))
    return decision


def _decision_behind_context(behind: str) -> MessageDisplay | None:
    """The decision for what follows a context block the chat app put in front of a message, as it would be without
    the block; a chip with no body of its own shows that text."""
    decision = classify_user_message(behind)
    if decision is None:
        return None
    is_bare_chip = decision.display in (DisplayKind.CHIP, DisplayKind.PERSON_CHIP) and decision.display_body is None
    if is_bare_chip:
        return decision.model_copy_update(to_update(decision.field_ref().display_body, behind.strip()))
    return decision


def stamp_user_message_display(event: dict[str, Any], content: str, *, is_meta: bool = False) -> None:
    """Stamp the wire's render-decision fields onto one ``user_message`` event.

    The ONE call every user-message emit site makes (each harness's normal path AND
    claude's queued-command attachment path), so a new wire field or a precedence change
    lands everywhere at once instead of in per-parser copies.

    A ``[from: <name>] `` prefix (the multiplayer spec, section 5.3) is read here too: the name
    is stamped as ``author_name`` (the key is joined later, from the chat's annotations), the
    detectors run on the words behind it, and the page is handed those words as the body, so
    the prefix the agent reads is never shown.
    """
    author_name, spoken = split_author_prefix(content)
    if author_name is not None:
        event[AUTHOR_NAME_FIELD] = author_name
    decision = classify_delivered_message(content, is_meta=is_meta)
    if decision is not None:
        decision.apply_to(event)
    if is_non_turn_tail(spoken, is_meta=is_meta):
        event["non_turn_tail"] = True


@pure
def classify_delivered_message(content: str, *, is_meta: bool = False) -> MessageDisplay | None:
    """The render decision for a message as the agent was handed it: the detectors run on the words behind a
    ``[from: <name>] `` prefix, and a message carrying one shows those words as its body."""
    author_name, spoken = split_author_prefix(content)
    decision = classify_user_message(spoken, is_meta=is_meta)
    if decision is None and author_name is not None:
        return MessageDisplay(display=DisplayKind.PROMPT_WITH_CONTEXT, display_body=spoken)
    return decision


_REQUEST_ANSWER_KINDS: Final[frozenset[DisplayKind]] = frozenset(
    {DisplayKind.PERMISSION_RESOLUTION, DisplayKind.SECRET_RESOLUTION}
)


@pure
def answered_request_id(text: str) -> str | None:
    """The id of the permission or secret request a delivered message announces the answer to.

    None for any other message and for a legacy prose notice that names no id. None too for a notice a participant
    could have typed: one behind a ``[from: <name>] `` prefix, or one led by ``/`` or ``!``, which the send route
    leaves unprefixed. The desktop app and the chat app send their notices as the owner, unprefixed and never led so.
    """
    if AUTHOR_PREFIX_PATTERN.match(text) is not None or is_unprefixable_input(text):
        return None
    decision = classify_delivered_message(text)
    if decision is None or decision.display not in _REQUEST_ANSWER_KINDS:
        return None
    return decision.request_id


@pure
def is_spoken_turn(content: str) -> bool:
    """Whether a message about to be delivered is someone's own words, as the transcript will show it.

    A request's verdict, a background command's report, a workspace-update note, a bash-mode block or a command
    the chat app sends is not: each is drawn as something other than a turn of the conversation.
    """
    decision = classify_delivered_message(content)
    return decision is None or decision.display is DisplayKind.PROMPT_WITH_CONTEXT


@pure
def is_non_turn_tail(content: str, *, is_meta: bool = False) -> bool:
    """True for a user message that is NOT a genuine turn awaiting a reply.

    The activity path's signal: a transcript ending on one of these must not pin the
    indicator on "Thinking...", since no model reply is coming for it. Two signals: the
    harness's own framework flag (``is_meta``), and a locally-handled slash command -- the
    command itself, or the output the harness captured for it. The output half is any
    ``<local-command-stdout>`` / ``<local-command-stderr>``, not just the model bar's three
    confirmations; a command the harness ran itself never gets a model reply whichever one
    it was. Deliberately NOT derived from :class:`DisplayKind`: display is how a message
    renders, this is whether a reply follows, and the two disagree (a hidden ``/welcome``
    gets a reply; an is_meta stop-hook chip does not).

    Bash-mode blocks are deliberately NOT counted here. They plausibly belong -- claude
    runs ``!ls`` locally too -- but that was not verified against a live agent, and a wrong
    True strands the indicator on a turn that IS coming.
    """
    if is_meta:
        return True
    # The detectors themselves, so this can never drift from rendering.
    return _match_composer_command(content) is not None or _match_local_command_output(content) is not None


@pure
def opens_turn(event: dict[str, Any]) -> bool:
    """Whether a transcript event is a user message that opens a new turn: one that starts a new section of the
    progress timeline, and was not taken into a turn the agent was already running."""
    if event.get("type") != "user_message" or event.get("delivered_mid_turn"):
        return False
    display = event.get("display")
    return display is None or not DisplayKind(display).is_in_turn


@pure
def split_background_task_reports(block: str) -> tuple[str, tuple[str, ...]]:
    """The joined queue ``block`` without its background-task reports, and the reports themselves.

    The reports are for the agent, not the user, so a queue handed back to the composer keeps
    only the rest; each piece of that is stripped of the newlines that joined it to a report.
    """
    reports = tuple(match.group(0) for match in _EMBEDDED_BACKGROUND_TASK_REPORT_RE.finditer(block))
    if not reports:
        return block, ()
    pieces = (piece.strip("\n") for piece in _EMBEDDED_BACKGROUND_TASK_REPORT_RE.split(block))
    return "\n".join(piece for piece in pieces if piece.strip()), reports

"""The handoff: continuing a chat on another harness (``docs/system/blueprint/chat-agent-split/`` section 5).

A handoff converges the chat's active agent, archives it, and creates its successor with a
summary. Its whole working state lives on the chat record's ``handoff`` entry, and every step
re-checks reality before acting, so a chat-app restart at any point resumes by running the
steps again: each one either finds its work done or does it. The runner here owns the steps;
the manager owns the record, the lock, and the tracked agents, and hands the runner what it
needs as bound callables (``HandoffDeps``), the same shape the harness sessions take.

The steps that replace the chat's agent (stopping and archiving the one that retires, creating
and tracking its successor, moving the record from one to the other, delivering what was held)
are ``ReplacementSteps``, each of which runs by itself. The runner calls them in a handoff's
order; a recurrence, which replaces a chat's agent with no summary to carry, calls the same
steps in its own.

The phases, in order: ``draining`` (wait out an in-flight send, return the queue to the
composer), ``summarizing`` (reuse a fresh summary or ask the retiring agent for one; skipped
outright for a retiring agent that never received a user turn), ``switching`` (stop, archive,
record the segment's length, create the successor silent, apply the model the user picked for
it, deliver the handoff prompt as its first message, then the held sends), then active again
with the ``agent_switch`` chip between the two segments. A create or a model pick that fails
leaves the chat in the ``failed`` phase, which a retry runs the failed step of again: the
successor is created under a pre-minted id, so a retry after a failed pick adopts it rather
than creating another.
"""

import os
import shlex
import string
import threading
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from typing import Final
from typing import assert_never

from chat_background_tasks.markers import TaskSource
from loguru import logger as _loguru_logger
from pydantic import Field

from imbue.chat.account_labels import ACCOUNT_LABEL_KEY
from imbue.chat.account_switch_note import workers_left_behind_section
from imbue.chat.accounts import Account
from imbue.chat.accounts import AccountError
from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import is_lifecycle_dead
from imbue.chat.activity_state import is_working_activity_state
from imbue.chat.activity_state import parse_iso_timestamp_to_epoch
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_discovery import agent_state_dir
from imbue.chat.background_tasks import BackgroundTask
from imbue.chat.background_tasks import command_as_inline_code
from imbue.chat.background_tasks import started_at_text
from imbue.chat.chat_autocompact import ChatAutocompactState
from imbue.chat.chat_records import ChatAgentEntry
from imbue.chat.chat_records import ChatHandoffRecord
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import ChatRecordError
from imbue.chat.chat_records import is_seed_entry
from imbue.chat.chat_transcript import recurrence_membership_of_labels
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.lanes import HARNESS_LABEL
from imbue.chat.harnesses.message_display import HANDOFF_PROMPT_LABEL
from imbue.chat.harnesses.message_display import HANDOFF_SUMMARY_COMMAND
from imbue.chat.harnesses.room.transcript import render_transcript
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session_watcher import TranscriptReader
from imbue.chat.models import AgentDestroyError
from imbue.chat.models import AgentRestartError
from imbue.chat.models import AgentStateItem
from imbue.chat.models import AgentStopError
from imbue.chat.models import HandoffFailedStep
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HeldSend
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import ModelApplyError
from imbue.chat.models import ModelPick
from imbue.chat.models import RecurrenceMembership
from imbue.chat.models import SummaryOutcome
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.primitives import RECURRENCE_ID_LABEL_KEY
from imbue.chat.primitives import RECURRENCE_SEQ_LABEL_KEY
from imbue.chat.worker_labels import CHAT_ID_LABEL_KEY
from imbue.concurrency_group.errors import ConcurrencyGroupError
from imbue.concurrency_group.event_utils import ShutdownEvent
from imbue.concurrency_group.subprocess_utils import FinishedProcess
from imbue.concurrency_group.subprocess_utils import run_local_command_modern_version
from imbue.concurrency_group.thread_utils import ObservableThread
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.mngr.errors import SendFailureKind

logger = _loguru_logger

# The default template of the successor's first message, relative to the repo root every
# supervised program runs from; a reference document so its wording stays editable.
DEFAULT_PROMPT_TEMPLATE_PATH: Final[Path] = Path(".agents/shared/references/continue-chat.md")

# The label only an archival writes, with the archival name, in the same rename.
ARCHIVED_AT_LABEL_KEY: Final[str] = "archived_at"

# How long the retiring agent gets to write its summary once the request was accepted. A
# summary can take a while; an agent that cannot write one (out of tokens, a full context
# window) ends its turn within seconds and is caught by the idle rule long before this.
_SUMMARY_TIMEOUT_SECONDS: Final[float] = 300.0
# The waits before each new try at a held send refused for a reason that can pass. Each try that finds the input
# blocked already waits mngr's own readiness window first, so these add up to a few minutes in all.
_HELD_SEND_RETRY_DELAYS_SECONDS: Final[tuple[float, ...]] = (5.0, 10.0, 20.0, 30.0)
# The refusals that type nothing and can clear without the user. Claude still drawing its input box reads to mngr as
# a blocked input.
_PASSING_HELD_SEND_REFUSAL_KINDS: Final[frozenset[str]] = frozenset(
    (str(SendFailureKind.INPUT_BLOCKED), str(SendFailureKind.NOT_READY), str(SendFailureKind.STATE_UNKNOWN))
)
# The turn the request starts can be shorter than one poll, so an idle reading counts as the
# turn having ended either after a busy reading or after this much time with none.
_SUMMARY_IDLE_GRACE_SECONDS: Final[float] = 10.0
_SUMMARY_POLL_INTERVAL_SECONDS: Final[float] = 1.0

# How long one ``mngr rename`` (a metadata write) may take.
_RENAME_TIMEOUT_SECONDS: Final[float] = 30.0
# The successor's ``mngr create`` provisions, starts, and awaits readiness (45s in this
# workspace) before it returns; the prompt is delivered afterwards, through the send path.
_CREATE_TIMEOUT_SECONDS: Final[float] = 300.0
# How much of a failed create's output the failed phase carries.
_CREATION_OUTPUT_TAIL_LINES: Final[int] = 20

# How the replacement steps name a handoff in the log.
_HANDOFF_OPERATION: Final[str] = "Handoff"

_SUMMARIES_DIRNAME: Final[str] = "summaries"

# A summary up to this size travels inside the handoff prompt; a larger one is left on disk
# for the successor to read first. Measured 2026-09-16 on a docker workspace: pi's inbox
# append is one shell argument, which Linux caps at 128 KiB of the JSON-encoded message, and
# Claude Code's tmux paste was mangled or left unsubmitted twice at 384 KB and above, while
# every send up to 320 KB on every harness landed intact. 64 KB leaves room for the rest of
# the prompt and the user's message under both.
INLINE_SUMMARY_MAX_BYTES: Final[int] = 64 * 1024


class HandoffCancelledError(RuntimeError):
    """The handoff a runner was working on is no longer the chat's (cancelled, or replaced by a retry)."""


class HandoffStepError(RuntimeError):
    """A step of the switch that mngr refused. Past the point of no return it fails the handoff with its
    reason, so the page offers a retry; before it the record keeps its phase for a cancel or a resume."""


class ReplacementStepError(RuntimeError):
    """A replacement step that could not be done; the text is the reason. Raising it is all the step decides: its
    caller fails, retries or undoes."""


class SuccessorAccountError(ReplacementStepError):
    """The account a successor was to be created on is gone; the text is the account store's."""


class SuccessorCreateError(ReplacementStepError):
    """A successor's ``mngr create`` failed; the text is the notice a failed create shows: the reason, then the
    last lines mngr printed."""


class SuccessorModelError(ReplacementStepError):
    """A successor could not be put on the model picked for it; the text is the reason the user sees."""


class SuccessorUntrackedError(ReplacementStepError):
    """The successor exists but the observe stream has not listed it yet: nothing is wrong, and a handoff's
    record keeps its phase for the next resume rather than failing."""


@pure
def converging_detail(phase: HandoffPhase, target_label: str) -> str:
    """What a verb refused while the chat converges tells the user (the 409's ``detail``, shown as is).

    Names the destination in plain words rather than the chat's id: the chat rail and the chat
    page both put this text in front of the user. The destination is the harness for a handoff
    and the account for a rebind (``HandoffState.target_label``).
    """
    match phase:
        case HandoffPhase.DRAINING | HandoffPhase.SUMMARIZING | HandoffPhase.SWITCHING | HandoffPhase.RESTARTING:
            return f"This chat is still moving to {target_label}. Wait for it to finish."
        case HandoffPhase.FAILED:
            return (
                f"This chat did not finish moving to {target_label}. "
                "Use Try again on the notice above the message box first."
            )
        case _ as unreachable:
            assert_never(unreachable)


@pure
def cancel_refused_detail(target_harness: HarnessType) -> str:
    """What a cancel refused past the point of no return tells the user (the 409's ``detail``, shown as is)."""
    return (
        "The switch couldn't be called off. It's already too far along, so this chat is moving to "
        f"{HARNESS_LABEL[target_harness]}."
    )


@pure
def archived_agent_name(seq: int, chat_name: str, agent_id: str) -> str:
    """The archival mngr name (spec 4.3): sorts archived agents together, orders them, stays unique."""
    return f"archived-{seq}-{chat_name}-{agent_id}"


@pure
def _archived_display_name(chat_title: str, seq: int) -> str:
    return f"{chat_title} (archived {seq})"


@pure
def archive_rename_command(
    mngr_binary: str, agent_id: str, archival_name: str, labels: Mapping[str, str]
) -> list[str]:
    """The one ``mngr rename`` that archives a retiring agent: the archival name and every label in one write.

    Pure argv assembly, like the manager's builders, so the repo<->mngr CLI contract is
    testable against the live CLI without a subprocess.
    """
    command = [mngr_binary, "rename", agent_id, archival_name]
    for key, value in labels.items():
        command.extend(["--label", f"{key}={value}"])
    return command


@pure
def archive_label_command(mngr_binary: str, agent_id: str, labels: Mapping[str, str]) -> list[str]:
    """The ``mngr label`` that gives an agent already under its archival name its archival labels: mngr renames
    nothing, and so sets no label, when an agent already has the name it is given. Pure argv assembly (see above)."""
    command = [mngr_binary, "label", agent_id]
    for key, value in labels.items():
        command.extend(["--label", f"{key}={value}"])
    return command


@pure
def summary_path(chat_files_root: Path, chat_id: ChatId, retiring_seq: int) -> Path:
    """Where the retiring agent's summary goes: beside the chat's record, named by its sequence number."""
    return chat_files_root / chat_id / _SUMMARIES_DIRNAME / f"{retiring_seq}.md"


@pure
def prompt_message_id(handoff_id: str) -> str:
    """The send-time id the handoff prompt is delivered under (contract A4), one per handoff."""
    return f"handoff-prompt-{handoff_id}"


@pure
def summary_section(path: Path, text: str) -> str:
    """The prompt's summary passage: the text inline when it fits, else the path to read first."""
    if len(text.encode("utf-8")) <= INLINE_SUMMARY_MAX_BYTES:
        return (
            f"Your predecessor's summary, also on disk at {path}:\n\n"
            f"<predecessor-summary>\n{text.strip()}\n</predecessor-summary>"
        )
    return (
        f"Your predecessor's summary is on disk at {path}. It is too long to carry in this message: "
        "read that file in full before anything else."
    )


@pure
def message_section(trigger_text: str) -> str:
    """The prompt's closing passage: the message the chat switched with, or, for a switch made with none (a worker
    ``switch-account`` moved), what to do without one."""
    if trigger_text:
        return f"The user's message, which you are answering now:\n\n{trigger_text}"
    return (
        "No message came with this switch. If your predecessor's work was unfinished, carry on with it now; "
        "otherwise reply in one short line that you are ready to continue, and end your turn."
    )


@pure
def background_tasks_section(tasks: tuple[BackgroundTask, ...]) -> str:
    """The prompt's table of the tasks the chat waited on as it moved, or '' when there were none.

    Stopping the retiring agent ended all of them. A command it started through ``run_in_background.py`` still
    reports to the chat, so to the successor, saying how it ended; any other (the harness's own) ends unreported.
    """
    if not tasks:
        return ""
    lines = [
        "Background tasks your predecessor was waiting on when the chat moved to you. The switch stopped all of them:",
        "",
        "| Task | Started by | Command | Started | What happens now |",
        "| --- | --- | --- | --- | --- |",
    ]
    for task in tasks:
        cells = (
            task.description or task.id,
            _task_starter(task),
            command_as_inline_code(task.command) if task.command else "(not recorded)",
            started_at_text(task.started_at),
            _task_outcome(task),
        )
        lines.append("| " + " | ".join(_table_cell(cell) for cell in cells) + " |")
    return "\n".join(lines) + "\n\n"


@pure
def _task_starter(task: BackgroundTask) -> str:
    match task.source:
        case TaskSource.RUN_IN_BACKGROUND:
            return "run_in_background.py"
        case TaskSource.HARNESS:
            harness = next(
                (label for harness_type, label in HARNESS_LABEL.items() if harness_type.value == task.harness),
                task.harness,
            )
            return f"{harness}'s own background {task.kind}" if task.kind else f"{harness}'s own background task"
        case _ as unreachable:
            assert_never(unreachable)


@pure
def _task_outcome(task: BackgroundTask) -> str:
    match task.source:
        case TaskSource.RUN_IN_BACKGROUND:
            return "Its report, saying how it ended, arrives in this chat as a message."
        case TaskSource.HARNESS:
            return "Ended with no report. Start it again if it is still needed."
        case _ as unreachable:
            assert_never(unreachable)


@pure
def _table_cell(text: str) -> str:
    """``text`` as one markdown table cell: on one line, with its pipes escaped."""
    return " ".join(text.split()).replace("|", "\\|")


@pure
def summary_request_message(path: Path) -> str:
    """The slash command that asks the retiring agent for its summary (the ``handoff-summary`` skill)."""
    return f"{HANDOFF_SUMMARY_COMMAND} {path}"


@pure
def is_genuine_user_turn(event: dict[str, Any]) -> bool:
    """Whether a transcript event is a turn that carries the user's own words: a ``user_message`` with no
    display decision, one sent with machine context (``prompt_with_context``), or a handoff prompt.

    A chip (the summary request itself, a nudge), a hidden framework line (``/welcome``), or a
    permission verdict is not one. The handoff prompt is, although it renders as a chip: it
    carries the message the user switched with and the summary, so a successor that has only
    received it has context to hand on. So is a message sent with machine context -- a seeded
    chat's first send, or a turn flushed together with background-task reports -- whose context is
    stripped for display but whose words are the user's own.
    """
    if event.get("type") != "user_message":
        return False
    display = event.get("display")
    if display is None or display == DisplayKind.PROMPT_WITH_CONTEXT.value:
        return True
    return event.get("display_label") == HANDOFF_PROMPT_LABEL


@pure
def has_user_turn(events: list[dict[str, Any]]) -> bool:
    """Whether the transcript holds any genuine user turn: what makes a handoff worth a summary at all."""
    return any(is_genuine_user_turn(event) for event in events)


@pure
def last_user_turn_epoch(events: list[dict[str, Any]]) -> float | None:
    """When the transcript's last genuine user turn happened, or None when it has none.

    A genuine turn is one ``is_genuine_user_turn`` accepts.
    """
    for event in reversed(events):
        if is_genuine_user_turn(event):
            return parse_iso_timestamp_to_epoch(event.get("timestamp"))
    return None


@pure
def is_summary_fresh(path_mtime: float | None, last_turn_epoch: float | None) -> bool:
    """A summary is fresh when it was written after the retiring agent's last genuine user turn."""
    if path_mtime is None:
        return False
    return last_turn_epoch is None or path_mtime > last_turn_epoch


@pure
def is_summary_written(path_mtime: float | None, stale_mtime: float | None) -> bool:
    """Whether the requested summary has landed: a non-empty file other than the stale one that was there before."""
    return path_mtime is not None and path_mtime != stale_mtime


@pure
def failure_notice(error: str | None, output_tail: str) -> str:
    """What a failed create's page says: the reason, then the last lines mngr printed."""
    reason = error or "mngr create failed"
    return f"{reason}\n{output_tail}" if output_tail else reason


@pure
def mngr_exit_summary(verb: str, result: FinishedProcess, timeout_seconds: float) -> str:
    """How an mngr verb ended, in one line: the timeout, or the signal or exit code that ended it.

    Never mngr's own output: a failed page shows that as the tail under this line, and a log
    line adds it where it has it.
    """
    if result.is_timed_out:
        return f"mngr {verb} did not finish within {timeout_seconds:.0f}s and was stopped"
    if result.returncode is not None and result.returncode < 0:
        return f"mngr {verb} was stopped by signal {-result.returncode}"
    return f"mngr {verb} exited with code {result.returncode}"


@pure
def mngr_failure_reason(verb: str, result: FinishedProcess, timeout_seconds: float) -> str:
    """Why an mngr verb failed, for a step error: the timeout, mngr's own words, or the signal or exit code that ended it.

    A verb that ran out of time or was killed prints nothing, so its stderr alone would leave
    the step error (the one trace of why the switch stalled) without a reason.
    """
    if result.is_timed_out:
        return mngr_exit_summary(verb, result, timeout_seconds)
    return result.stderr.strip() or mngr_exit_summary(verb, result, timeout_seconds)


@pure
def is_duplicate_id_refusal(output: str, agent_id: str) -> bool:
    """Whether a failed create refused the pre-minted id because a half-made agent already holds it."""
    return "DuplicateAgentIdOnHostError" in output or (agent_id in output and "already exists" in output)


class CreationOutputTail(MutableModel):
    """Keeps the last lines a ``mngr create`` printed, for the notice a failed create shows.

    Every line is also logged as it arrives, so a create that fails is diagnosable from the
    app's log after the fact; the tail is what the chat page can show at once.
    """

    lines: list[str] = Field(default_factory=list)

    def __call__(self, line: str, _is_stdout: bool) -> None:
        stripped = line.rstrip("\n")
        logger.debug("mngr create: {}", stripped)
        self.lines = [*self.lines, stripped][-_CREATION_OUTPUT_TAIL_LINES:]

    def text(self) -> str:
        return "\n".join(self.lines)


# What a held send that did not land tells the user when the harness gave no words of its own.
UNDELIVERED_HELD_SEND_DETAIL: Final[str] = "The agent didn't take the message."


class HeldSendDelivery(FrozenModel):
    """How a held send reaches its agent: the message route's send, the pacing of its retries, and who is told
    when it never lands."""

    model_config = {"arbitrary_types_allowed": True}

    # The message route's send, revival included; raises ``SendFailedError`` like it.
    deliver: Callable[[AgentInfo, str, str], SendOutcome]
    sleep: Callable[[float], None]
    is_stopping: Callable[[], bool]
    # Told the chat, the message id, the reason and its kind for a send that never landed, so the page that sent it
    # can hand it back.
    report_undelivered: Callable[[ChatId, str, str, str], None]


class SuccessorCreateSpec(FrozenModel):
    """What the successor's ``mngr create`` names, for the manager's shared argv builder."""

    name: str = Field(description="The chat's display name; its canonical form is the mngr name the successor takes")
    chat_id: ChatId = Field(description="The chat the successor joins")
    agent_id: str = Field(description="The pre-minted successor id")
    harness: HarnessType = Field(description="The harness the successor runs")
    project_id: str = Field(description="The project label to carry, '' for none")
    account_id: str = Field(description="The account the successor is bound to")
    extra_labels: tuple[str, ...] = Field(
        description="Further ``KEY=VALUE`` labels: the chat membership and its idle compaction setting"
    )
    create_template: CreateTemplate = Field(
        default=CreateTemplate.CHAT, description="The role template the successor is built from"
    )
    recurrence: RecurrenceMembership | None = Field(
        default=None, description="The recurrence the successor is an agent of, or None outside any recurrence"
    )
    work_dir: Path | None = Field(
        default=None, description="Where the successor runs in place; None for the shared work dir every chat runs in"
    )


class SuccessorCreation(FrozenModel):
    """Which agent a replacement creates as the chat's next, and what its create names beyond what every agent of
    the chat is created with."""

    agent_id: str = Field(
        description="The successor's id, minted before its create so a later attempt can tell whether it landed"
    )
    seq: int = Field(ge=2, description="The successor's sequence number in the chat")
    chat_name: str = Field(description="The chat's canonical mngr name, which the successor takes over")
    chat_title: str = Field(description="The name the user sees")
    harness: HarnessType = Field(description="The harness the successor runs")
    account_id: str = Field(
        description="The account the successor is bound to; a room, which runs on none, ignores it"
    )
    project_label: str = Field(description="The project label to carry, '' for none")
    create_template: CreateTemplate = Field(
        default=CreateTemplate.CHAT, description="The role template the successor is built from"
    )
    labels: tuple[str, ...] = Field(
        default=(),
        description=(
            "``KEY=VALUE`` labels beyond the chat membership and its idle compaction setting, which every "
            "successor carries"
        ),
    )
    recurrence: RecurrenceMembership | None = Field(
        default=None, description="The recurrence the successor is an agent of, or None outside any recurrence"
    )
    work_dir: Path | None = Field(
        default=None, description="Where the successor runs in place; None for the shared work dir every chat runs in"
    )


class ReplacementDeps(FrozenModel):
    """What the replacement steps need from the manager and the app state, bound once."""

    model_config = {"arbitrary_types_allowed": True}

    mngr_binary: str
    # The primary agent's work dir: where the successor's create runs, like every chat create.
    work_dir: Path
    shutdown_event: ShutdownEvent
    # Replace the record under the manager's lock, given the current record; raises the caller's cancelled error
    # (``HandoffCancelledError`` for a handoff) when the record no longer carries the switch the id names.
    update_record: Callable[[ChatId, str, Callable[[ChatRecord], ChatRecord]], ChatRecord]
    # Move the next held send onto the delivered list, or clear the switch's entry and return None when none
    # remain; atomic with the message route's hold, so a send can never be appended to a switch that just
    # finished. Raises as ``update_record`` does for another switch.
    take_next_held_send: Callable[[ChatId, str], HeldSend | None]
    get_agent_state: Callable[[str], AgentStateItem | None]
    get_agent_info: Callable[[str], AgentInfo | None]
    resolve_account: Callable[[str], Account]
    # The send path the message route takes, revival included; raises ``SendFailedError``.
    deliver: Callable[[AgentInfo, str, str], SendOutcome]
    # Told of a held send that never landed (``HeldSendDelivery.report_undelivered``).
    report_undelivered: Callable[[ChatId, str, str, str], None]
    # Apply a model pick to a running agent, validated against its option set as the model
    # bar's own pick is; raises ``ModelApplyError`` with the reason the failed page shows.
    apply_model: Callable[[AgentInfo, ModelPick], None]
    # Turn fast mode on for a successor with no pick, when the chat launches fast and the harness
    # takes fast mode as a switch rather than from the launch template; never raises.
    apply_launch_fast_mode: Callable[[ChatId, AgentInfo], None]
    ensure_watcher: Callable[[AgentInfo], TranscriptReader]
    # ``mngr stop`` plus the session's dead-lifecycle teardown, reflected in the tracked state.
    stop_agent: Callable[[AgentInfo], None]
    # ``mngr destroy --force`` of one agent by id; raises ``AgentDestroyError`` when mngr refuses or fails.
    destroy_agent: Callable[[str], None]
    note_agent_renamed: Callable[[str, str, Mapping[str, str]], None]
    note_agent_created: Callable[[AgentStateItem], None]
    build_create_command: Callable[[SuccessorCreateSpec], list[str]]
    get_autocompact_state: Callable[[ChatId], ChatAutocompactState]
    # Run the given append of a switch's successor to the record, then stream the chat's transcript from the switch
    # after the retiring agent of the given seq on: the successor's events reach a chat's stream from then.
    publish_switch: Callable[[ChatId, int, Callable[[], object]], None]
    now: Callable[[], datetime]
    sleep: Callable[[float], None]


class ReplacementSteps:
    """The steps of replacing a chat's active agent that a handoff and a recurrence share.

    The two run them in different orders, so each step runs by itself: it takes what it works on as arguments,
    finds its work done or does it, and raises what it could not do, leaving the answer to that (a failed phase,
    an undo) to its caller. The manager's callables take the manager's lock, so no step may be called with that
    lock held.
    """

    _deps: ReplacementDeps
    # How the log names the operation the steps are run for.
    _operation: str

    @classmethod
    def build(cls, deps: ReplacementDeps, operation: str) -> "ReplacementSteps":
        steps = cls.__new__(cls)
        steps._deps = deps
        steps._operation = operation
        return steps

    def stop_retiring_agent(self, chat_id: ChatId, agent_id: str) -> None:
        """``mngr stop`` the retiring agent, under the name it has when the step runs, whatever its tracked lifecycle
        says. An agent that mngr no longer lists has no process to stop.

        The tracked state can read dead while a process runs: the drain restarts a claude agent, and the observe
        stream can report that restart's stop after the new process is up. ``mngr stop`` of an agent that is
        already stopped does nothing, so the step never asks.

        Raises ``AgentStopError`` when mngr refuses or fails.
        """
        agent_info = self._deps.get_agent_info(agent_id)
        if agent_info is None:
            return
        logger.info("{} of chat {}: stopping agent {}", self._operation, chat_id, agent_id)
        self._deps.stop_agent(agent_info)

    def rename_agent(self, chat_id: ChatId, agent_id: str, name: str) -> None:
        """Give an agent another mngr name, and change nothing else: a recurrence moves the retiring agent aside so
        that its successor can take the chat's name, and back when it does not.

        Raises ``ReplacementStepError`` when mngr refuses the rename.
        """
        result = run_local_command_modern_version(
            command=archive_rename_command(self._deps.mngr_binary, agent_id, name, {}),
            cwd=None,
            is_checked=False,
            timeout=_RENAME_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            raise ReplacementStepError(
                f"could not rename agent {agent_id} of chat {chat_id} to {name}: "
                f"{mngr_failure_reason('rename', result, _RENAME_TIMEOUT_SECONDS)}"
            )
        self._deps.note_agent_renamed(agent_id, name, {})

    def archive_retiring_agent(
        self, chat_id: ChatId, retiring: ChatAgentEntry, archival_name: str, chat_title: str
    ) -> None:
        """Archive the retiring agent under ``archival_name`` with one ``mngr rename`` carrying every label: the
        archival display name, the membership, ``archived_at``. An agent that has its archival name already gets the
        labels with one ``mngr label`` unless it carries ``archived_at``; one that carries both is left as it is, and
        so is one mngr no longer lists.

        Raises ``ReplacementStepError`` when mngr refuses the rename or the labels.
        """
        agent_state = self._deps.get_agent_state(retiring.agent_id)
        if agent_state is None:
            logger.warning(
                "{} of chat {}: agent {} is gone and cannot be archived", self._operation, chat_id, retiring.agent_id
            )
            return
        is_named = agent_state.name == archival_name
        if is_named and ARCHIVED_AT_LABEL_KEY in agent_state.labels:
            return
        labels = {
            "display_name": _archived_display_name(chat_title, retiring.seq),
            CHAT_ID_LABEL_KEY: str(chat_id),
            "chat_seq": str(retiring.seq),
            ARCHIVED_AT_LABEL_KEY: self._deps.now().isoformat(),
        }
        verb = "label" if is_named else "rename"
        result = run_local_command_modern_version(
            command=archive_label_command(self._deps.mngr_binary, retiring.agent_id, labels)
            if is_named
            else archive_rename_command(self._deps.mngr_binary, retiring.agent_id, archival_name, labels),
            cwd=None,
            is_checked=False,
            timeout=_RENAME_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            raise ReplacementStepError(
                f"could not archive agent {retiring.agent_id} of chat {chat_id}: "
                f"{mngr_failure_reason(verb, result, _RENAME_TIMEOUT_SECONDS)}"
            )
        self._deps.note_agent_renamed(retiring.agent_id, archival_name, labels)

    def create_successor(
        self,
        chat_id: ChatId,
        creation: SuccessorCreation,
        # The caller's last check before a create goes out, run once no agent holds the id and the account has
        # resolved; raising from it calls the create off.
        before_create: Callable[[], None],
    ) -> AgentStateItem:
        """Create the successor under its pre-minted id, or adopt the agent an earlier attempt already made under it.

        Returns the state to track it by. Raises ``SuccessorAccountError`` when its account is gone and
        ``SuccessorCreateError`` when the create fails.
        """
        existing = self._deps.get_agent_state(creation.agent_id)
        if existing is not None:
            logger.info(
                "{} of chat {}: adopting agent {} from an earlier attempt", self._operation, chat_id, creation.agent_id
            )
            return existing
        account_id = self._resolved_account_id(creation)
        before_create()
        spec = SuccessorCreateSpec(
            name=creation.chat_title,
            chat_id=chat_id,
            agent_id=creation.agent_id,
            harness=creation.harness,
            project_id=creation.project_label,
            account_id=account_id,
            extra_labels=(
                f"{CHAT_ID_LABEL_KEY}={chat_id}",
                f"chat_seq={creation.seq}",
                self._deps.get_autocompact_state(chat_id).label,
                *creation.labels,
            ),
            create_template=creation.create_template,
            recurrence=creation.recurrence,
            work_dir=creation.work_dir,
        )
        command = self._deps.build_create_command(spec)
        first_error = self._run_create(chat_id, command, spec.harness)
        error = (
            self._recreate_after_destroying_half_made(chat_id, creation.agent_id, command, spec.harness)
            if first_error is not None and is_duplicate_id_refusal(first_error, creation.agent_id)
            else first_error
        )
        if error is not None:
            raise SuccessorCreateError(error)
        return _successor_state(creation.chat_name, spec, spec.work_dir or self._deps.work_dir)

    def _resolved_account_id(self, creation: SuccessorCreation) -> str:
        """The id of the account the successor is created on, once it is known to be there still; '' for a room,
        which runs on no account."""
        if creation.harness is HarnessType.ROOM:
            return ""
        try:
            return self._deps.resolve_account(creation.account_id).id
        except AccountError as e:
            raise SuccessorAccountError(str(e)) from e

    def _recreate_after_destroying_half_made(
        self, chat_id: ChatId, successor_id: str, command: list[str], harness: HarnessType
    ) -> str | None:
        """Destroy the half-made agent holding the successor's id and run the create once more.

        A create this process did not see finish left an agent mngr refuses to reuse the id of.
        Returns the second create's failure notice, or None when it succeeded.
        """
        logger.warning("{} of chat {}: destroying the half-made agent {}", self._operation, chat_id, successor_id)
        try:
            self._deps.destroy_agent(successor_id)
        except AgentDestroyError as e:
            logger.warning(
                "{} of chat {}: could not destroy the half-made agent {}: {}",
                self._operation,
                chat_id,
                successor_id,
                e,
            )
        return self._run_create(chat_id, command, harness)

    def _run_create(self, chat_id: ChatId, command: list[str], harness: HarnessType) -> str | None:
        """Run the successor's create on ``harness``; None on success, else the notice a failed create shows."""
        output_tail = CreationOutputTail()
        logger.info("{} of chat {}: mngr create: {}", self._operation, chat_id, shlex.join(command))
        try:
            result = run_local_command_modern_version(
                command=command,
                cwd=self._deps.work_dir,
                env=create_command_env(harness, os.environ),
                is_checked=False,
                trace_output=True,
                trace_on_line_callback=output_tail,
                shutdown_event=self._deps.shutdown_event,
                timeout=_CREATE_TIMEOUT_SECONDS,
            )
        except (OSError, ConcurrencyGroupError) as e:
            logger.opt(exception=e).error("{} of chat {}: error creating the successor", self._operation, chat_id)
            return failure_notice(str(e), output_tail.text())
        if result.returncode == 0:
            return None
        return failure_notice(f"mngr create exited with code {result.returncode}", output_tail.text())

    def close_retiring_entry(
        self, chat_id: ChatId, transition_id: str, retiring: ChatAgentEntry, chat_name: str
    ) -> ChatAgentEntry:
        """Close the retiring agent's entry on the record: when it ended, its archival name, and its segment's
        length. Returns the closed entry; one that is closed already is returned as it is, with nothing measured
        or written.

        The record has to carry the switch ``transition_id`` names, with ``retiring`` as its last entry.
        """
        if _is_entry_closed(retiring):
            return retiring
        agent_info = self._deps.get_agent_info(retiring.agent_id)
        count = self._deps.ensure_watcher(agent_info).get_total_event_count() if agent_info is not None else 0
        closed = retiring.model_copy_update(
            to_update(retiring.field_ref().ended_at, self._deps.now()),
            to_update(
                retiring.field_ref().archived_name, archived_agent_name(retiring.seq, chat_name, retiring.agent_id)
            ),
            to_update(retiring.field_ref().final_event_count, count),
        )
        self._deps.update_record(chat_id, transition_id, lambda record: _with_last_entry(record, closed))
        return closed

    def track_successor_and_apply_model(
        self, chat_id: ChatId, successor_state: AgentStateItem, model_pick: ModelPick | None
    ) -> None:
        """Track the successor, then put it on the model picked for it; one with no pick keeps its harness's
        default model, and runs fast when the chat launches fast.

        Tracked before it is appended to the record: the record's switch names the successor, so a tracked
        successor the record has yet to append is hidden, whereas an appended one that is not tracked yet would
        list the chat as nothing for that instant. The pick lands before the successor's first message, on an
        agent that is up and idle, so it governs the whole segment.

        Raises ``SuccessorModelError`` when the pick is refused, which leaves the successor tracked, and
        ``SuccessorUntrackedError`` when the tracked list does not hold the successor.
        """
        self._deps.note_agent_created(successor_state)
        successor_info = _require_successor_info(self._deps, chat_id, successor_state.id)
        if model_pick is None:
            self._deps.apply_launch_fast_mode(chat_id, successor_info)
            return
        try:
            self._deps.apply_model(successor_info, model_pick)
        except ModelApplyError as e:
            raise SuccessorModelError(str(e)) from e
        logger.info(
            "{} of chat {}: agent {} runs on model {}",
            self._operation,
            chat_id,
            successor_state.id,
            model_pick.model_id,
        )

    def adopt_successor(
        self, chat_id: ChatId, transition_id: str, retiring: ChatAgentEntry, successor: ChatAgentEntry
    ) -> None:
        """Make the tracked successor the chat's agent: append its entry to the record, and publish the switch, which
        streams the chat's transcript from the switch's marker on, the divider included where a recurrence begins.

        The record has to carry the switch ``transition_id`` names, with ``retiring``, closed, as its last entry.
        """
        self._deps.publish_switch(
            chat_id,
            retiring.seq,
            lambda: self._deps.update_record(
                chat_id,
                transition_id,
                lambda current: current.model_copy_update(
                    to_update(current.field_ref().agents, (*current.agents, successor))
                ),
            ),
        )

    def deliver_held_sends(self, chat_id: ChatId, transition_id: str, successor_id: str) -> None:
        """Deliver the held sends to the successor in order, then finish the switch by clearing its entry.

        The entry is cleared only once the held list is empty, inside the same lock the message route appends
        under, so a send that arrives during delivery is delivered by this loop rather than overtaking one still
        held. A send that does not land leaves the delivered list again, so the page stops showing it.

        Raises ``SuccessorUntrackedError`` while the successor is untracked: the sends stay on the record rather
        than being taken with nothing to receive them.
        """
        successor_info = self._deps.get_agent_info(successor_id)
        if successor_info is None:
            raise SuccessorUntrackedError(
                f"agent {successor_id} of chat {chat_id} is untracked; its held sends stay on the record"
            )
        self._deps.ensure_watcher(successor_info)
        while (held := self._deps.take_next_held_send(chat_id, transition_id)) is not None:
            if not deliver_held_send(_held_send_delivery(self._deps), successor_info, held, chat_id):
                self._deps.update_record(
                    chat_id, transition_id, lambda record: _without_delivered_send(record, held.message_id)
                )
        logger.info("{} of chat {}: now running on agent {}", self._operation, chat_id, successor_id)


class HandoffDeps(ReplacementDeps):
    """Everything the runner needs from the manager and the app state, bound once: what the replacement steps
    take, and what only a handoff does."""

    host_dir: Path
    chat_files_root: Path
    prompt_template_path: Path
    read_record: Callable[[ChatId], ChatRecord | None]
    # Interrupt the agent's turn and return its queue as one block (the stop button's path).
    drain_to_composer: Callable[[AgentInfo], str]
    # The chat's pending background tasks, as the chat app last read them.
    get_background_tasks: Callable[[ChatId], tuple[BackgroundTask, ...]]
    # The label the picker shows for an account, a plain stand-in for one no longer signed in, or "no account" for
    # none (a room).
    account_label: Callable[[str], str]
    # The names of the workers the chat launched that still run on an account (``workers_left_behind``).
    workers_left_behind: Callable[[ChatId, str], tuple[str, ...]]
    monotonic: Callable[[], float]
    summary_timeout_seconds: float = _SUMMARY_TIMEOUT_SECONDS
    summary_idle_grace_seconds: float = _SUMMARY_IDLE_GRACE_SECONDS
    summary_poll_interval_seconds: float = _SUMMARY_POLL_INTERVAL_SECONDS


class HandoffRunner:
    """Runs one chat's handoff through its phases, each step idempotent against mngr's state."""

    _deps: HandoffDeps
    _replacement: ReplacementSteps

    @classmethod
    def build(cls, deps: HandoffDeps) -> "HandoffRunner":
        runner = cls.__new__(cls)
        runner._deps = deps
        runner._replacement = ReplacementSteps.build(deps, _HANDOFF_OPERATION)
        return runner

    def _current(self, chat_id: ChatId, handoff_id: str) -> tuple[ChatRecord, ChatHandoffRecord]:
        if self._deps.shutdown_event.is_set():
            raise HandoffCancelledError("the chat app is shutting down; the handoff resumes on the next start")
        record = self._deps.read_record(chat_id)
        if record is None or record.handoff is None or record.handoff.handoff_id != handoff_id:
            raise HandoffCancelledError(f"chat {chat_id} no longer carries handoff {handoff_id}")
        return record, record.handoff

    def _update_handoff(
        self, chat_id: ChatId, handoff_id: str, change: Callable[[ChatHandoffRecord], ChatHandoffRecord]
    ) -> ChatRecord:
        return self._deps.update_record(chat_id, handoff_id, lambda record: _with_handoff_changed(record, change))

    def run(self, chat_id: ChatId, handoff_id: str) -> None:
        """Take the handoff from whatever phase it is in to active or failed.

        Quiet when the handoff was cancelled or the app is shutting down. A step mngr refused
        while the chat can still be called off (draining, summarizing) is logged and left where
        it is, for a cancel or the next resume; one refused past the point of no return
        (switching) fails the handoff with its reason, since no verb but destroy answers a
        converging chat and only the failed phase has a retry. A successor the observe stream
        has not listed yet is not a refusal: the record keeps its phase for the next resume.
        """
        try:
            self._run_phases(chat_id, handoff_id)
        except HandoffCancelledError as e:
            logger.info("Handoff of chat {} stopped: {}", chat_id, e)
        except SuccessorUntrackedError as e:
            logger.warning("Handoff of chat {} waits for the next resume: {}", chat_id, e)
        except (HandoffStepError, ReplacementStepError, AgentStopError, ChatRecordError, OSError) as e:
            logger.opt(exception=e).error("Handoff of chat {} could not finish its current step", chat_id)
            self._fail_if_past_the_point_of_no_return(chat_id, handoff_id, str(e))

    def _fail_if_past_the_point_of_no_return(self, chat_id: ChatId, handoff_id: str, error: str) -> None:
        """Move a handoff whose switching step was refused to the failed phase; earlier phases keep theirs."""
        try:
            _, handoff = self._current(chat_id, handoff_id)
            if handoff.phase is HandoffPhase.SWITCHING:
                self._fail(chat_id, handoff_id, error, HandoffFailedStep.START)
        except HandoffCancelledError as e:
            logger.info("Handoff of chat {} stopped: {}", chat_id, e)
        except ChatRecordError as e:
            logger.opt(exception=e).error("Handoff of chat {} could not record its failure", chat_id)

    def _run_phases(self, chat_id: ChatId, handoff_id: str) -> None:
        is_done = False
        while not is_done:
            record, handoff = self._current(chat_id, handoff_id)
            match handoff.phase:
                case HandoffPhase.DRAINING:
                    self.drain(chat_id, handoff_id)
                case HandoffPhase.SUMMARIZING:
                    self._summarize(chat_id, handoff_id, record, handoff)
                case HandoffPhase.SWITCHING:
                    self._switch(chat_id, handoff_id, record, handoff)
                    is_done = True
                case HandoffPhase.FAILED:
                    is_done = True
                case HandoffPhase.RESTARTING:
                    raise HandoffStepError(f"the handoff of chat {chat_id} is in the rebind-only phase restarting")
                case _ as unreachable:
                    assert_never(unreachable)

    def drain(self, chat_id: ChatId, handoff_id: str) -> str:
        """Return the retiring agent's queue to the composer and move on to summarizing.

        A confirmed switch is a stop (spec 5.3): the queue cannot be pulled out of a live turn
        without ending it, so the stop button's own interrupt does the draining, which also
        waits out an in-flight send under the message lock. A stopped agent has nothing to
        drain. Returns the block for the composer; the route answers with it, and it also
        stays on the record for a page that reloads. A cancel that lands while the queue is
        being pulled still gets the block returned: the text is out of the agent by then and
        the composer is the only place left for it.
        """
        record, handoff = self._current(chat_id, handoff_id)
        if handoff.phase is not HandoffPhase.DRAINING:
            return handoff.returned_block
        retiring_id = record.agents[-1].agent_id
        agent_state = self._deps.get_agent_state(retiring_id)
        agent_info = self._deps.get_agent_info(retiring_id)
        block = ""
        if agent_state is not None and agent_info is not None and not is_lifecycle_dead(agent_state.state):
            try:
                block = self._deps.drain_to_composer(agent_info)
            except (AgentRestartError, OSError) as e:
                # The switch stops the agent regardless; what was queued is then gone with the
                # session, which the queue contract allows, so this is logged, not fatal.
                logger.warning("Handoff of chat {}: could not drain agent {}: {}", chat_id, retiring_id, e)
        try:
            self._update_handoff(
                chat_id,
                handoff_id,
                lambda current: current.model_copy_update(
                    to_update(current.field_ref().phase, HandoffPhase.SUMMARIZING),
                    to_update(current.field_ref().returned_block, joined_blocks(current.returned_block, block)),
                ),
            )
        except HandoffCancelledError as e:
            logger.info(
                "Handoff of chat {} was cancelled while draining; the drained queue goes to the composer: {}",
                chat_id,
                e,
            )
        return joined_blocks(handoff.returned_block, block)

    def _summarize(self, chat_id: ChatId, handoff_id: str, record: ChatRecord, handoff: ChatHandoffRecord) -> None:
        outcome = self._summary_outcome(chat_id, handoff_id, record, handoff)
        if outcome is SummaryOutcome.SKIPPED:
            # A fresh start: no prompt, and the confirming message (if any) stays a held send,
            # delivered to the successor as an ordinary first message.
            self._update_handoff(
                chat_id,
                handoff_id,
                lambda current: current.model_copy_update(
                    to_update(current.field_ref().phase, HandoffPhase.SWITCHING),
                    to_update(current.field_ref().summary_outcome, outcome),
                ),
            )
            return
        # The prompt is built once, here, and delivered verbatim by whichever attempt lands the
        # successor (spec 5.8); the trigger message rides inside it, so it leaves the held list.
        prompt = self._render_prompt(record, handoff, outcome, handoff.trigger_text)
        self._update_handoff(
            chat_id,
            handoff_id,
            lambda current: current.model_copy_update(
                to_update(current.field_ref().phase, HandoffPhase.SWITCHING),
                to_update(current.field_ref().summary_outcome, outcome),
                to_update(current.field_ref().prompt, prompt),
                to_update(current.field_ref().held_sends, current.held_sends_after_trigger()),
            ),
        )

    def _summary_outcome(
        self, chat_id: ChatId, handoff_id: str, record: ChatRecord, handoff: ChatHandoffRecord
    ) -> SummaryOutcome:
        """Reuse a fresh summary, else ask the retiring agent for one and wait for the proceed conditions (spec 5.5).

        A fresh start (the retiring agent never received a user turn) asks for nothing: there is
        no context for a summary to carry.
        """
        if handoff.is_fresh_start:
            logger.info("Handoff of chat {}: the retiring agent had no user turn, so no summary is asked for", chat_id)
            return SummaryOutcome.SKIPPED
        retiring = record.agents[-1]
        retiring_id = retiring.agent_id
        agent_info = self._deps.get_agent_info(retiring_id)
        if agent_info is None:
            logger.warning(
                "Handoff of chat {}: agent {} is gone, so no summary can be asked for", chat_id, retiring_id
            )
            return SummaryOutcome.MISSING
        path = summary_path(self._deps.chat_files_root, chat_id, handoff.retiring_seq)
        watcher = self._deps.ensure_watcher(agent_info)
        # A room has nobody to ask: its summary is its transcript, written here (the multiplayer spec, section 7.6).
        if retiring.harness is HarnessType.ROOM:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render_transcript(watcher.get_all_events()), encoding="utf-8")
            logger.info("Handoff of chat {}: the room's transcript is its summary, at {}", chat_id, path)
            return SummaryOutcome.WRITTEN
        # A summary already at the path is either fresh (reused) or stale; a stale one stays
        # where it is, so the wait below has to tell the file the agent writes from it.
        stale_mtime = _non_empty_mtime(path)
        if is_summary_fresh(stale_mtime, last_user_turn_epoch(watcher.get_all_events())):
            logger.info("Handoff of chat {}: reusing the fresh summary at {}", chat_id, path)
            return SummaryOutcome.REUSED
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            sent = self._deps.deliver(agent_info, summary_request_message(path), f"handoff-summary-{handoff_id}")
        except SendFailedError as e:
            logger.warning("Handoff of chat {}: the summary request was refused: {}", chat_id, e.detail)
            return SummaryOutcome.MISSING
        if not sent.is_delivered:
            logger.warning("Handoff of chat {}: the summary request did not land ({})", chat_id, sent.value)
            return SummaryOutcome.MISSING
        return self._await_summary(chat_id, handoff_id, retiring_id, path, stale_mtime)

    def _await_summary(
        self, chat_id: ChatId, handoff_id: str, retiring_id: str, path: Path, stale_mtime: float | None
    ) -> SummaryOutcome:
        """Wait for the file, the turn ending without it, or the timeout; cancel is checked on every poll."""
        accepted_at = self._deps.monotonic()
        deadline = accepted_at + self._deps.summary_timeout_seconds
        is_busy_seen = False
        idle_grace_started_at = accepted_at
        outcome: SummaryOutcome | None = None
        while outcome is None:
            self._current(chat_id, handoff_id)
            agent_state = self._deps.get_agent_state(retiring_id)
            activity = agent_state.activity_state if agent_state is not None else None
            now = self._deps.monotonic()
            is_busy = activity is not None and is_working_activity_state(activity)
            # Only a turn proves the summary request was taken up. A compaction queued ahead of it
            # blocks the wait without counting, and the idle grace starts over once it ends, so
            # the compaction's end is not mistaken for the summary turn's. A dead lifecycle reading
            # waits out the grace like an idle one: the request was just delivered, and the reading
            # can be the drain's restart reported late.
            is_busy_seen = is_busy_seen or activity in (ActivityState.THINKING, ActivityState.TOOL_RUNNING)
            if activity == ActivityState.COMPACTING:
                idle_grace_started_at = now
            is_turn_over = not is_busy and (
                is_busy_seen or now - idle_grace_started_at >= self._deps.summary_idle_grace_seconds
            )
            if is_summary_written(_non_empty_mtime(path), stale_mtime):
                outcome = SummaryOutcome.WRITTEN
            elif is_turn_over:
                logger.info("Handoff of chat {}: the summary turn ended with no file at {}", chat_id, path)
                outcome = SummaryOutcome.MISSING
            elif now >= deadline:
                logger.warning("Handoff of chat {}: gave up waiting for a summary at {}", chat_id, path)
                outcome = SummaryOutcome.MISSING
            else:
                self._deps.sleep(self._deps.summary_poll_interval_seconds)
        return outcome

    def _render_prompt(
        self, record: ChatRecord, handoff: ChatHandoffRecord, outcome: SummaryOutcome, trigger_text: str
    ) -> str:
        """Fill the ``continue-chat`` reference in: the summary, the background tasks the chat was waiting on, the
        predecessors, the lanes, the account the chat left and the workers still running on it, the user's message.

        The summary travels inside the prompt when it is no larger than ``INLINE_SUMMARY_MAX_BYTES``,
        so the successor has its context before its first tool call; the path stays beside it for
        a re-read and for the file's own readers. A larger one is pointed at instead.
        """
        template = string.Template(self._deps.prompt_template_path.read_text())
        retiring = record.agents[-1]
        path = summary_path(self._deps.chat_files_root, record.chat_id, handoff.retiring_seq)
        match outcome:
            case SummaryOutcome.REUSED | SummaryOutcome.WRITTEN:
                summary = summary_section(path, path.read_text())
            case SummaryOutcome.MISSING:
                summary = "Your predecessor did not produce a summary; gather context from its transcript before anything else."
            case SummaryOutcome.SKIPPED:
                raise HandoffStepError(f"the handoff of chat {record.chat_id} is a fresh start and takes no prompt")
            case _ as unreachable:
                assert_never(unreachable)
        # A seeded chat's seed segment is no agent mngr knows (``chat_seed.py``): it has no state
        # dir and no transcript ``mngr transcript`` could read, so it is not a predecessor here.
        predecessors = "\n".join(
            f"- seq {entry.seq}: {archival_name_of(entry, handoff.chat_name)}, id "
            f"{entry.agent_id}, harness {entry.harness.value}, state dir {agent_state_dir(self._deps.host_dir, entry.agent_id)}"
            for entry in record.agents
            if not is_seed_entry(entry)
        )
        source_account = self._deps.account_label(retiring.account_id)
        try:
            return template.substitute(
                title=handoff.chat_title,
                chat_id=record.chat_id,
                predecessor_harness=HARNESS_LABEL[retiring.harness],
                successor_harness=HARNESS_LABEL[handoff.target_harness],
                summary=summary,
                background_tasks=background_tasks_section(self._deps.get_background_tasks(record.chat_id)),
                predecessors=predecessors,
                source_lane=retiring.lane,
                source_account=source_account,
                target_lane=handoff.target_lane,
                target_account=handoff.target_account_id,
                workers_left_behind=workers_left_behind_section(
                    source_account, self._deps.workers_left_behind(record.chat_id, retiring.account_id)
                ),
                message=message_section(trigger_text),
            )
        except (KeyError, ValueError) as e:
            # An edited reference document with an unknown placeholder or a stray ``$``.
            raise HandoffStepError(
                f"the handoff prompt template at {self._deps.prompt_template_path} could not be filled in: {e!r}"
            ) from e

    def _switch(self, chat_id: ChatId, handoff_id: str, record: ChatRecord, handoff: ChatHandoffRecord) -> None:
        """Archive the retiring agent, stop it while the successor is created, measure its segment, then set the
        successor's model and hand it the prompt and the held sends.

        The archival rename comes first because the successor is created under the chat's name, which the
        retiring agent holds until then; the stop and the create share no lock, so neither waits on the other.
        The successor is tracked the moment its create returns and only appended to the record
        once its model pick has applied, so a pick that fails leaves the chat listing its
        retiring agent, as a failed create does, and a retry adopts the successor rather than
        creating another. The phase outlasts the successor's appearance in the record: the
        prompt and the held sends are delivered after it is appended, so a resume that finds it
        there (the last process died mid-delivery) has only the delivery left to do.
        """
        if record.agents[-1].agent_id != handoff.next_agent_id:
            retiring = _retiring_entry(record, handoff)
            try:
                self._replacement.archive_retiring_agent(
                    chat_id,
                    retiring,
                    archived_agent_name(retiring.seq, handoff.chat_name, retiring.agent_id),
                    handoff.chat_title,
                )
            except ReplacementStepError:
                # The switch fails here, past the point of no return: the agent the chat still lists stops anyway.
                self._replacement.stop_retiring_agent(chat_id, retiring.agent_id)
                raise
            successor_state = self._create_successor_while_stopping(chat_id, handoff_id, retiring, handoff)
            closed_retiring = self._close_retiring_entry(chat_id, handoff_id, retiring, handoff)
            if successor_state is None:
                return
            if not self._track_successor_on_its_model(chat_id, handoff_id, successor_state, handoff):
                return
            self._replacement.adopt_successor(
                chat_id, handoff_id, closed_retiring, successor_entry(handoff, self._deps.now())
            )
        self._deliver_prompt(chat_id, handoff_id)
        self._replacement.deliver_held_sends(chat_id, handoff_id, handoff.next_agent_id)

    def _create_successor_while_stopping(
        self, chat_id: ChatId, handoff_id: str, retiring: ChatAgentEntry, handoff: ChatHandoffRecord
    ) -> AgentStateItem | None:
        """Create the successor while the retiring agent stops on a thread of its own, and return once both are done.

        Returns what ``_create_successor`` does. The stop's failure is raised once the create is over, so the
        retiring agent's segment is never measured while it may still be writing; the create's own failure wins
        over it, since that is the step the runner has to answer for.
        """
        stopper = ObservableThread(
            target=self._replacement.stop_retiring_agent,
            args=(chat_id, retiring.agent_id),
            name=f"handoff-stop-{str(chat_id)[:14]}",
            silenced_exceptions=(AgentStopError, OSError),
        )
        stopper.start()
        try:
            successor_state = self._create_successor(chat_id, handoff_id, retiring, handoff)
        finally:
            # The plain join: ``ObservableThread.join`` would raise the stop's failure over the create's.
            threading.Thread.join(stopper)
        stopper.maybe_raise()
        return successor_state

    def _close_retiring_entry(
        self, chat_id: ChatId, handoff_id: str, retiring: ChatAgentEntry, handoff: ChatHandoffRecord
    ) -> ChatAgentEntry:
        """The retiring agent's entry, closed: when it ended, its archival name, and its segment's length.

        An entry an earlier attempt closed is read off the record again rather than written, which stops a
        handoff called off since then, or an app that is shutting down, before the successor is tracked.
        """
        if _is_entry_closed(retiring):
            return _retiring_entry(self._current(chat_id, handoff_id)[0], handoff)
        return self._replacement.close_retiring_entry(chat_id, handoff_id, retiring, handoff.chat_name)

    def _create_successor(
        self, chat_id: ChatId, handoff_id: str, retiring: ChatAgentEntry, handoff: ChatHandoffRecord
    ) -> AgentStateItem | None:
        """Create the successor under its pre-minted id, or adopt one an earlier attempt already made.

        A switch inside a recurrence stays in it: the successor is an agent of the retiring agent's recurrence.
        Returns its tracked state, or None once the failed phase has been written.
        """
        creation = SuccessorCreation(
            agent_id=handoff.next_agent_id,
            seq=handoff.next_seq,
            chat_name=handoff.chat_name,
            chat_title=handoff.chat_title,
            harness=handoff.target_harness,
            account_id=handoff.target_account_id,
            project_label=handoff.project_label,
            create_template=handoff.successor_create_template,
            labels=handoff.successor_labels,
            recurrence=self._recurrence_of(retiring.agent_id),
            work_dir=None if handoff.successor_work_dir is None else Path(handoff.successor_work_dir),
        )
        try:
            return self._replacement.create_successor(
                chat_id, creation, lambda: _refuse_a_create_with_no_prompt(chat_id, handoff)
            )
        except SuccessorAccountError as e:
            error = f"The account the chat was moving to is gone: {e}"
        except SuccessorCreateError as e:
            error = str(e)
        self._fail(chat_id, handoff_id, error, HandoffFailedStep.START)
        return None

    def _recurrence_of(self, agent_id: str) -> RecurrenceMembership | None:
        """The recurrence the agent's ``recurrence_id`` and ``recurrence_seq`` labels name, read off its tracked
        labels, since the record has no field for them; None for an agent without ``recurrence_id``, or one mngr no
        longer lists.

        Labels that name no recurrence, or no number for it, are logged and pass nothing on: they must not stop the
        user's switch.
        """
        agent_state = self._deps.get_agent_state(agent_id)
        if agent_state is None:
            return None
        return recurrence_membership_of_labels(agent_id, agent_state.labels)

    def _track_successor_on_its_model(
        self, chat_id: ChatId, handoff_id: str, successor_state: AgentStateItem, handoff: ChatHandoffRecord
    ) -> bool:
        """Track the successor and put it on the model the user picked, or fail the switch at that step. True when
        it is set."""
        try:
            self._replacement.track_successor_and_apply_model(chat_id, successor_state, handoff.model_pick)
        except SuccessorModelError as e:
            self._fail(chat_id, handoff_id, str(e), HandoffFailedStep.MODEL)
            return False
        return True

    def _fail(self, chat_id: ChatId, handoff_id: str, error: str, step: HandoffFailedStep) -> None:
        """The failed phase (spec 5.10): the chat lists its retiring agent, the page shows why, and a retry reruns ``step``."""
        logger.warning("Handoff of chat {} failed at its {} step: {}", chat_id, step.value, error)
        self._update_handoff(
            chat_id,
            handoff_id,
            lambda current: current.model_copy_update(
                to_update(current.field_ref().phase, HandoffPhase.FAILED),
                to_update(current.field_ref().error, error),
                to_update(current.field_ref().failed_step, step),
            ),
        )

    def _deliver_prompt(self, chat_id: ChatId, handoff_id: str) -> None:
        """Hand the successor its handoff prompt as its first message, once.

        The prompt goes through the send path so the model pick lands before the first turn.
        If the successor is still starting after the retry window, keep the prompt and held
        sends on the record for the next attempt. Other refusals are logged as for held sends.
        """
        _, handoff = self._current(chat_id, handoff_id)
        if handoff.prompt is None or handoff.is_prompt_delivered:
            return
        successor_info = _require_successor_info(self._deps, chat_id, handoff.next_agent_id)
        self._deps.ensure_watcher(successor_info)
        delivery = _held_send_delivery(self._deps)
        held = HeldSend(
            message_id=prompt_message_id(handoff_id),
            text=handoff.prompt,
            origin=HeldSendOrigin.SCRIPT,
            received_at=self._deps.now(),
        )
        answer = _retry_held_send(delivery, successor_info, held, chat_id)
        if answer is SendOutcome.NOT_READY:
            if delivery.is_stopping():
                raise HandoffCancelledError("the chat app is shutting down; the handoff resumes on the next start")
            raise HandoffStepError("The new agent is still starting. Try the switch again to send your message.")
        _report_held_send_outcome(delivery, successor_info, held, chat_id, answer)
        self._update_handoff(
            chat_id,
            handoff_id,
            lambda current: current.model_copy_update(to_update(current.field_ref().is_prompt_delivered, True)),
        )


def deliver_held_send(delivery: HeldSendDelivery, agent_info: AgentInfo, held: HeldSend, chat_id: ChatId) -> bool:
    """Hand one held send to an agent through the message route's path; whether it landed.

    A refusal or a miss is logged and reported rather than raised: the send was answered 202 when it
    was held, and one that cannot land must not stop the ones behind it. A refusal that typed nothing
    and can pass (an agent still drawing its input box, a host too loaded to answer) is tried again
    after each of ``_HELD_SEND_RETRY_DELAYS_SECONDS``, since nobody is at a composer to press Retry.
    A send Stop took back, or one the agent took before a dialog blocked it, is not reported: the
    first is in the composer already and the second reached the agent.
    """
    answer = _retry_held_send(delivery, agent_info, held, chat_id)
    return _report_held_send_outcome(delivery, agent_info, held, chat_id, answer)


def _retry_held_send(
    delivery: HeldSendDelivery, agent_info: AgentInfo, held: HeldSend, chat_id: ChatId
) -> SendOutcome | SendFailedError:
    """Retry temporary refusals with the original message ID."""
    for delay_seconds in _HELD_SEND_RETRY_DELAYS_SECONDS:
        answer = _try_held_send(delivery.deliver, agent_info, held)
        is_retryable = answer is SendOutcome.NOT_READY or (
            isinstance(answer, SendFailedError) and _is_held_send_refusal_passing(answer)
        )
        if not is_retryable or delivery.is_stopping():
            return answer
        logger.info(
            "Chat {}: held send {} to agent {} was refused ({}); trying again in {}s",
            chat_id,
            held.message_id,
            agent_info.id,
            answer.kind if isinstance(answer, SendFailedError) else answer.value,
            delay_seconds,
        )
        delivery.sleep(delay_seconds)
        if delivery.is_stopping():
            return answer
    return _try_held_send(delivery.deliver, agent_info, held)


def _report_held_send_outcome(
    delivery: HeldSendDelivery,
    agent_info: AgentInfo,
    held: HeldSend,
    chat_id: ChatId,
    answer: SendOutcome | SendFailedError,
) -> bool:
    """Report the final outcome and return whether the harness confirmed delivery."""
    if isinstance(answer, SendFailedError):
        logger.warning(
            "Handoff of chat {}: held send {} to agent {} was refused: {}",
            chat_id,
            held.message_id,
            agent_info.id,
            answer.detail,
        )
        if not answer.is_delivered:
            delivery.report_undelivered(chat_id, held.message_id, answer.detail, answer.kind)
        return False
    if answer is SendOutcome.WITHDRAWN:
        logger.info(
            "Chat {}: held send {} was taken back by Stop before it reached the agent", chat_id, held.message_id
        )
        return False
    if not answer.is_delivered:
        logger.warning(
            "Handoff of chat {}: held send {} to agent {} did not land ({})",
            chat_id,
            held.message_id,
            agent_info.id,
            answer.value,
        )
        delivery.report_undelivered(chat_id, held.message_id, UNDELIVERED_HELD_SEND_DETAIL, answer.value)
        return False
    return True


def _try_held_send(
    deliver: Callable[[AgentInfo, str, str], SendOutcome], agent_info: AgentInfo, held: HeldSend
) -> SendOutcome | SendFailedError:
    """One try at a held send: how it resolved, or the refusal it raised."""
    try:
        return deliver(agent_info, held.text, held.message_id)
    except SendFailedError as e:
        return e


@pure
def _is_held_send_refusal_passing(error: SendFailedError) -> bool:
    """Whether a held send was refused before anything was typed, for a reason that can clear on its own."""
    return not error.is_delivered and error.kind in _PASSING_HELD_SEND_REFUSAL_KINDS


# The environment a room's ``mngr create`` carries, which the workspace's create guard
# (``system/scripts/require_create_account.py``) honors: the one create that runs on no account.
CREATE_WITHOUT_ACCOUNT_ENV: Final[str] = "MINDS_CREATE_WITHOUT_ACCOUNT"
# mngr's opt-in for a ``-S`` that assigns over a list the local settings filled: a room's create clears the create
# defaults' account label and environment on purpose (``ROOM_CREATE_SETTINGS``), and mngr refuses the clear as a
# narrowing without it.
ALLOW_SETTINGS_NARROWING_ENV: Final[str] = "MNGR__ALLOW_SETTINGS_KEY_ASSIGNMENT_NARROWING"


@pure
def create_command_env(harness: HarnessType, environ: Mapping[str, str]) -> dict[str, str]:
    """The environment a chat's ``mngr create`` runs with, for the manager's create and the handoff's: the
    process's own, plus, for a room, the no-account mark and the opt-in its create needs to clear the create
    defaults' account."""
    if harness is not HarnessType.ROOM:
        return dict(environ)
    return {**environ, CREATE_WITHOUT_ACCOUNT_ENV: "1", ALLOW_SETTINGS_NARROWING_ENV: "true"}


@pure
def created_chat_agent_labels(
    display_name: str,
    account_id: str,
    project_label: str,
    extra_labels: Iterable[str],
    recurrence: RecurrenceMembership | None,
    create_template: CreateTemplate = CreateTemplate.CHAT,
) -> dict[str, str]:
    """The labels a chat agent's ``mngr create`` gives it, for its tracked state before the observe stream lists it;
    a room, which runs on no account, carries no account label, and a worker's successor is not ``user_created``."""
    labels = {"display_name": display_name}
    if create_template is not CreateTemplate.WORKER:
        labels["user_created"] = "true"
    if account_id:
        labels[ACCOUNT_LABEL_KEY] = account_id
    if project_label:
        labels["project"] = project_label
    if recurrence is not None:
        labels[RECURRENCE_ID_LABEL_KEY] = recurrence.recurrence_id
        labels[RECURRENCE_SEQ_LABEL_KEY] = str(recurrence.recurrence_seq)
    for label in extra_labels:
        key, _separator, value = label.partition("=")
        labels[key] = value
    return labels


@pure
def _successor_state(chat_name: str, spec: SuccessorCreateSpec, work_dir: Path) -> AgentStateItem:
    """The tracked state a freshly created successor gets, with the labels its create gave it."""
    return AgentStateItem(
        id=spec.agent_id,
        name=chat_name,
        state="RUNNING",
        labels=created_chat_agent_labels(
            spec.name, spec.account_id, spec.project_id, spec.extra_labels, spec.recurrence, spec.create_template
        ),
        work_dir=str(work_dir),
        harness=spec.harness,
    )


@pure
def successor_entry(handoff: ChatHandoffRecord, started_at: datetime) -> ChatAgentEntry:
    """The entry a replacement's successor joins the record with, a handoff's and a recurrence's alike.

    It keeps the message the user switched with when a prompt was built, which is what folded it in (a fresh
    start builds none and delivers the message as a turn of its own), so the chip can show it.
    """
    is_message_folded = handoff.prompt is not None and bool(handoff.trigger_text)
    return ChatAgentEntry(
        seq=handoff.next_seq,
        agent_id=handoff.next_agent_id,
        lane=handoff.target_lane,
        account_id=handoff.target_account_id,
        harness=handoff.target_harness,
        started_at=started_at,
        opening_message_id=handoff.trigger_message_id if is_message_folded else None,
        opening_message=handoff.trigger_text if is_message_folded else None,
        is_fresh_start=handoff.is_fresh_start,
    )


def _held_send_delivery(deps: ReplacementDeps) -> HeldSendDelivery:
    return HeldSendDelivery(
        deliver=deps.deliver,
        sleep=deps.sleep,
        is_stopping=deps.shutdown_event.is_set,
        report_undelivered=deps.report_undelivered,
    )


def _require_successor_info(deps: ReplacementDeps, chat_id: ChatId, successor_id: str) -> AgentInfo:
    """The tracked successor, or the error that says the tracked list does not hold it yet."""
    successor_info = deps.get_agent_info(successor_id)
    if successor_info is None:
        raise SuccessorUntrackedError(f"agent {successor_id} of chat {chat_id} is untracked")
    return successor_info


@pure
def _refuse_a_create_with_no_prompt(chat_id: ChatId, handoff: ChatHandoffRecord) -> None:
    """Raise for a handoff that is no fresh start and has no prompt: its successor would have nothing to start from."""
    if handoff.prompt is None and not handoff.is_fresh_start:
        raise HandoffStepError(f"the handoff of chat {chat_id} reached switching with no prompt for the successor")


@pure
def archival_name_of(entry: ChatAgentEntry, chat_name: str) -> str:
    """The archival name a member carries, or will: the one recorded when it was archived (a chat rename
    since then leaves it untouched), else the one the retiring agent is about to get under the current name."""
    if entry.archived_name is not None:
        return entry.archived_name
    return archived_agent_name(entry.seq, chat_name, entry.agent_id)


@pure
def _retiring_entry(record: ChatRecord, handoff: ChatHandoffRecord) -> ChatAgentEntry:
    """The entry of the agent the handoff retires: the last one, or the one before a successor already appended."""
    return next(entry for entry in record.agents if entry.seq == handoff.retiring_seq)


@pure
def joined_blocks(first: str, second: str) -> str:
    return "\n".join(block for block in (first, second) if block)


@pure
def _with_handoff_changed(record: ChatRecord, change: Callable[[ChatHandoffRecord], ChatHandoffRecord]) -> ChatRecord:
    assert record.handoff is not None, "update_record only applies to the record carrying this handoff"
    return record.model_copy_update(to_update(record.field_ref().handoff, change(record.handoff)))


@pure
def _without_delivered_send(record: ChatRecord, message_id: str) -> ChatRecord:
    """The record with the send ``message_id`` off its handoff entry's delivered list: it did not land."""
    return _with_handoff_changed(record, lambda current: current.without_delivered_send(message_id))


@pure
def _is_entry_closed(entry: ChatAgentEntry) -> bool:
    """Whether an agent's entry carries both when the agent ended and its segment's length."""
    return entry.ended_at is not None and entry.final_event_count is not None


@pure
def _with_last_entry(record: ChatRecord, entry: ChatAgentEntry) -> ChatRecord:
    """The record with ``entry`` in place of its last one."""
    return record.model_copy_update(to_update(record.field_ref().agents, (*record.agents[:-1], entry)))


def _non_empty_mtime(path: Path) -> float | None:
    """The file's mtime when it exists with content, else None; a summary not yet written is the expected case,
    any other failure to read it propagates (the runner logs it as the step that could not finish)."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_mtime if stat.st_size > 0 else None

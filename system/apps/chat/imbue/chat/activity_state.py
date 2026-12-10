"""Shared primitives for per-agent activity state surfaced on the chat panel.

Holds the common building blocks the harness trackers use: the ``ActivityState``
enum, the ``is_non_turn_tail_event`` reader (the fold's tail-type gate), the
timestamp parser, and the ``is_transcript_tail_stale`` restart guard. The actual
IDLE / THINKING / TOOL_RUNNING *derivation* lives in the two harness peers --
:mod:`claude_activity_state` (lifecycle + transcript tail) and
:mod:`codex_activity_state` (the ``task_started`` / ``task_complete`` turn latch) --
and the harness dispatch is in ``agent_manager._recompute_activity_state``, which also
lays COMPACTING over the derived state (see :mod:`imbue.chat.compaction_status`).

The ``*_process_started`` marker (touched by mngr on every startup/resume) is the
boundary the stale-tail guard compares against: a transcript tail older than the
current process is left over from a turn this process never ran and must not show
"Thinking..." indefinitely after a mid-turn restart.

Activity and lifecycle describe the agent; *busy* describes its chat. A chat is busy
when its agent will resume on its own: its active agent's activity is THINKING or
TOOL_RUNNING (a turn in flight), or the chat has a pending background task, a live
marker in its directory (``chat_background_tasks``) whose completion starts a turn.
mngr reads such a parked agent as WAITING; a pending permission request is not
busy, and neither is a process that will never wake the agent. A busy chat with no
turn in flight reads ``background`` (``agent_manager.chat_status_for_agent``).
"""

from datetime import datetime
from enum import auto
from typing import Any
from typing import assert_never

from pydantic import Field

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure


class ActivityState(UpperCaseStrEnum):
    """The activity state of a chat agent, as surfaced above the message input."""

    IDLE = auto()
    THINKING = auto()
    TOOL_RUNNING = auto()
    # The agent's context is being compacted. Wins over THINKING and TOOL_RUNNING while it lasts.
    COMPACTING = auto()


class CompactionCause(LowerCaseStrEnum):
    """Why a chat's context was compacted, as the ``compaction_cause`` of its compacted event."""

    # The chat app's idle sweep asked for it (mngr's autocompact plugin).
    IDLE = auto()
    # The user asked for it (a /compact typed in the composer or the terminal).
    MANUAL = auto()
    # The harness compacted on its own (Claude's context-limit auto-compaction).
    NATIVE = auto()


class RunningToolCall(FrozenModel):
    """The tool call a chat's agent is running: what the status row names while the agent reads TOOL_RUNNING."""

    tool_call_id: str = Field(description="The call's id, as on its transcript event")
    caption_label: str | None = Field(description="The caption its harness's parser gave it, or None for none")


@pure
def is_working_activity_state(activity_state: ActivityState) -> bool:
    match activity_state:
        case ActivityState.THINKING | ActivityState.TOOL_RUNNING | ActivityState.COMPACTING:
            return True
        case ActivityState.IDLE:
            return False
        case _ as unreachable:
            assert_never(unreachable)


@pure
def is_non_turn_tail_event(event: dict[str, Any]) -> bool:
    """True for a trailing transcript event that is NOT a genuine turn awaiting a reply.

    The PARSER decides (``harnesses/message_display.is_non_turn_tail``, stamped as the
    event's ``non_turn_tail`` field); this just reads the decision. One implementation --
    the detector table that also drives rendering -- instead of the hand-mirrored copy of
    the frontend's regexes that used to live here.
    """
    return bool(event.get("non_turn_tail"))


@pure
def parse_iso_timestamp_to_epoch(timestamp: str | None) -> float | None:
    """Parse an ISO-8601 transcript timestamp (e.g. ``2026-06-08T19:42:15.191Z``)
    into epoch seconds, or ``None`` if it is missing or unparseable.

    Claude writes UTC timestamps with a trailing ``Z``; ``fromisoformat`` accepts
    that on the Python versions this app targets. The result is an absolute epoch,
    directly comparable to a filesystem mtime regardless of timezone.
    """
    if not timestamp:
        return None
    try:
        return datetime.fromisoformat(timestamp).timestamp()
    except ValueError:
        return None


RUNNING_LIFECYCLE_STATES: frozenset[str] = frozenset({"RUNNING", "RUNNING_UNKNOWN_AGENT_TYPE"})

# mngr's lifecycle reports RUNNING iff this marker file exists in the agent state dir while
# the process is alive; every harness's plugin writes the same filename. Reading it directly
# is a *timely* alternative to the observe-reported lifecycle state (see
# :func:`resolve_is_turn_in_flight`).
ACTIVE_MARKER_FILENAME: str = "active"

# The lifecycle state of an alive-but-idle agent (between turns). This is the ONLY state where
# the observe-reported state can trail the real turn: a quick turn sets and clears the `active`
# marker before the observe stream reports RUNNING, leaving the reported state at WAITING the
# whole time.
WAITING_LIFECYCLE_STATE: str = "WAITING"

# The lifecycle of an agent whose turn ended while work it declared is still outstanding: a
# background command, a subagent, a monitor. Alive, and the next thing to move it is that work
# rather than the user -- but no turn is in flight, so this is deliberately not one of
# RUNNING_LIFECYCLE_STATES, which answers that narrower question.
BACKGROUND_LIFECYCLE_STATE: str = "RUNNING_BACKGROUND"

# The lifecycle of an agent whose process exited while its tmux pane lives on: a crash, a kill, an
# out-of-memory shed of the process. A deliberate stop takes the pane with it and reads STOPPED.
EXITED_LIFECYCLE_STATE: str = "DONE"

# The lifecycle of an agent whose pane runs something other than its harness: a process the user started there,
# or a helper of the harness's own that outlived it.
REPLACED_LIFECYCLE_STATE: str = "REPLACED"

# The lifecycle verdict meaning "could not observe", not "dead": mngr maps provider and probe
# failures here (see mngr's ``AgentLifecycleState.UNKNOWN``). Consumers treat it as
# non-evidence, so live state (the activity dot, the queued-message mirror) must never be
# wiped on its account.
UNKNOWN_LIFECYCLE_STATE: str = "UNKNOWN"

# The lifecycle of an agent a mngr create or start is still bringing up: its harness process is not running yet.
STARTING_LIFECYCLE_STATE: str = "STARTING"


@pure
def is_lifecycle_dead(lifecycle_state: str) -> bool:
    """True iff the observe-reported lifecycle positively says the agent process is dead.

    Dead is everything outside the RUNNING states, WAITING (alive between turns),
    RUNNING_BACKGROUND (alive, carrying work past its turn), STARTING (being brought up by a
    mngr operation that is still running) and UNKNOWN (unobservable -- non-evidence, never
    treated as death).
    """
    if is_lifecycle_alive(lifecycle_state):
        return False
    return lifecycle_state not in (STARTING_LIFECYCLE_STATE, UNKNOWN_LIFECYCLE_STATE)


@pure
def is_lifecycle_alive(lifecycle_state: str) -> bool:
    """True iff the observe-reported lifecycle positively says the agent's harness process is up."""
    return lifecycle_state in RUNNING_LIFECYCLE_STATES or lifecycle_state in (
        WAITING_LIFECYCLE_STATE,
        BACKGROUND_LIFECYCLE_STATE,
    )


@pure
def is_harness_process_absent(lifecycle_state: str) -> bool:
    """True iff the lifecycle says no harness process runs: a dead one, or one still being started.

    Its in-memory queue and in-flight turn are gone or not yet there, so its activity settles to IDLE no
    matter what the transcript tail or a turn marker left by an earlier process says.
    """
    return is_lifecycle_dead(lifecycle_state) or lifecycle_state == STARTING_LIFECYCLE_STATE


@pure
def is_turn_cut_off(lifecycle_state: str, is_active_marker_present: bool, is_tail_mid_turn: bool) -> bool:
    """Whether the agent's process died in the middle of a turn: the one read of "interrupted" the chat makes.

    DONE counts: the process exited while its tmux pane lives on, which is what a crash, a kill or an
    out-of-memory shed leaves. So does REPLACED: after a kill of a resumed claude, the agent's background-task
    helper outlives it in the pane for about a minute, and mngr reads that as REPLACED before it settles on
    DONE. A deliberate stop takes the pane with it and reads STOPPED. The turn was in flight when the
    harness's ``active`` marker outlives the process (its turn-end hook never ran; the plugin clears it only
    at the next launch) or when the transcript ends mid-turn, which also covers a harness that writes no
    marker.
    """
    return lifecycle_state in (EXITED_LIFECYCLE_STATE, REPLACED_LIFECYCLE_STATE) and (
        is_active_marker_present or is_tail_mid_turn
    )


@pure
def resolve_is_turn_in_flight(lifecycle_state: str, is_active_marker_present: bool) -> bool:
    """Whether the agent has a turn in flight, preferring the ``active`` marker over the
    (laggy) observe-reported lifecycle state.

    RUNNING states are authoritative. In the alive-but-idle WAITING state the marker breaks the
    tie: the observe stream can miss a short turn, so the reported state stays WAITING while the
    marker itself flips promptly -- trust the marker there. Any other state (STOPPED / EXITED /
    ...) reads as no turn, so a hard-crashed agent's stale marker is never mistaken for a live
    turn. Each harness's plugin also clears the marker at launch, so a marker outliving its
    process cannot be mistaken for a live turn by anything that reads it directly either.

    RUNNING_BACKGROUND reads as no turn in flight, which is the point of it: that agent's turn
    has ended, and work it left behind will start the next one. Whether it is alive at all is
    :func:`is_lifecycle_dead`'s question, not this one's.

    Not to be confused with ``is_turn_in_flight``, which asks the same of an already-derived
    ``ActivityState``; this one resolves the two raw signals it is derived from.
    """
    if lifecycle_state in RUNNING_LIFECYCLE_STATES:
        return True
    if lifecycle_state == WAITING_LIFECYCLE_STATE:
        return is_active_marker_present
    return False


@pure
def is_transcript_tail_stale(
    *,
    tail_event_at: float | None,
    process_started_at: float | None,
) -> bool:
    """True iff the newest transcript event predates the current Claude process.

    ``tail_event_at`` is the epoch time of the final transcript event;
    ``process_started_at`` is the mtime of the agent's ``claude_process_started``
    marker, which mngr touches on every startup/resume (a fresh, not-mid-turn
    process). When the newest event is older than that boundary, it belongs to a
    turn the *current* process never ran -- e.g. a turn abandoned mid-flight when
    a container restart killed Claude. Its "still working" tail (an unmatched
    ``tool_use`` or a trailing ``tool_result``) would otherwise pin the indicator
    at TOOL_RUNNING / THINKING forever, since the dead turn will never emit the
    closing ``assistant_message`` that settles it back to IDLE.

    Returns ``False`` when either input is missing (no marker yet, or a final
    event without a timestamp): we only override on positive evidence of
    staleness, otherwise the transcript signals stand.
    """
    if tail_event_at is None or process_started_at is None:
        return False
    return tail_event_at < process_started_at

"""Per-agent, per-harness activity tracking.

One tracker instance holds ONE agent's cached transcript signals and knows how to
turn them into an :class:`ActivityState`. ``AgentManager`` owns a tracker per
tracked agent (built from the agent's ``harness``) and calls it instead of
branching on the harness itself.

The split is per-SIGNAL-CLASS, not per-harness:

- *Is the process alive and is this transcript current?* Universal, so the base
  :meth:`derive` applies the two gates for every harness -- a positively-dead
  lifecycle settles to IDLE (structurally, not by a caller remembering to
  override; codex's own derivation deliberately ignores the lifecycle, so this
  gate is its ONLY dead-process settle), and a transcript tail predating the
  current process's ``*_process_started`` marker is a turn abandoned by a dead
  process, not a live one.
- *Within a live process, is a turn in flight and is a tool running?* The one
  legitimately per-harness question -- :meth:`_derive_working`. claude/pi infer
  it from the lifecycle + ``active`` marker + transcript tail; codex latches its
  transcript's explicit turn markers, and reads the ``active`` marker for a turn
  its transcript has not shown it.

Signal caching (:meth:`observe`) is likewise shared: every parser emits the same
common event schema, so the pending-tool walk and tail bookkeeping are identical;
a harness with extra signals (codex's turn latch) contributes them via
:meth:`_observe_extra`.

Adding a harness is a new subclass plus one entry in ``harnesses.registry``; no
edits to ``AgentManager``.

The per-harness derivations stay in each harness's pure ``activity_state`` peer --
the subclasses only cache signals and dispatch.

Thread-safety: a tracker holds plain mutable state and takes no lock of its own.
``AgentManager`` mutates it under ``AgentManager._lock``. The ClassVars are class
constants, so they are the members safe to read without the lock (the marker
files are read outside the lock on purpose, to keep filesystem calls off the
hot path).
"""

from abc import ABC
from abc import abstractmethod
from collections.abc import Sequence
from typing import Any
from typing import ClassVar

from imbue.chat.activity_state import ACTIVE_MARKER_FILENAME
from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import RunningToolCall
from imbue.chat.activity_state import is_harness_process_absent
from imbue.chat.activity_state import is_non_turn_tail_event
from imbue.chat.activity_state import is_transcript_tail_stale
from imbue.chat.activity_state import parse_iso_timestamp_to_epoch
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.events import SpecialEventKind
from imbue.chat.harnesses.message_display import opens_turn
from imbue.imbue_common.frozen_model import FrozenModel


class _IssuedCall(FrozenModel):
    """A tool call with no result yet: when it was made (epoch seconds, None when unreadable) and its caption."""

    issued_at: float | None
    caption_label: str | None


def _is_turn_started_marker(event: dict[str, Any]) -> bool:
    """Whether an event is a harness's own record of a turn starting. A live codex user turn reaches the page from
    its ledger and never the tracker, so for codex this marker is what opens the turn."""
    return event.get("type") == SPECIAL_EVENT_TYPE and event.get("kind") == SpecialEventKind.TURN_STARTED.value


class HarnessActivityTracker(ABC):
    """One agent's cached activity signals, for one harness.

    Subclasses declare their marker filenames, contribute any extra cached
    signals via :meth:`_observe_extra`, and implement :meth:`_derive_working`.
    """

    # Filename of the marker mngr touches on every startup/resume for this
    # harness. Its mtime bounds transcript staleness, so it MUST match what the
    # harness's mngr plugin writes (mngr_claude -> claude_process_started,
    # mngr_codex -> codex_process_started, mngr_pi_coding -> pi_process_started).
    marker_filename: ClassVar[str]

    # Filename of the turn-in-flight marker the harness's mngr plugin maintains.
    active_marker_filename: ClassVar[str] = ACTIVE_MARKER_FILENAME

    # Whether the manager polls the turn-in-flight marker for changes. True for a harness whose
    # mngr plugin reports no activity event for a turn (codex), so that ``mngr observe`` says
    # nothing when a turn starts or ends and the marker flipping is the only sign of it.
    is_active_marker_polled: ClassVar[bool] = False

    # Filename of the marker the harness's mngr plugin holds while the agent's context is
    # being compacted, or None when the harness writes none (its compactions show only
    # through the chat's own requests).
    compacting_marker_filename: ClassVar[str | None] = None

    # Whether the harness runs a compaction as a turn of its own (codex), so a compaction the chat
    # asked for reads as a running turn while it runs.
    is_compaction_run_as_turn: ClassVar[bool] = False

    # Filename of the record the harness's mngr plugin writes when a compaction finishes
    # (``{"trigger": ..., "ended_at": ...}``), or None when the harness writes none.
    last_compaction_filename: ClassVar[str | None] = None

    # Signals every harness caches. Declared at class level so a `build()`
    # classmethod (no __init__) can assign them with the type checker happy.
    _running_tool_call: RunningToolCall | None
    _last_event_type: str | None
    _last_event_timestamp: str | None
    # Extra per-harness cached signals (codex's turn latch); () for the rest.
    _extra: tuple[Any, ...]
    # Incremental fold state: the id-keyed tool pairing (order-independent, so
    # re-delivered events cannot corrupt it), the latest turn start, and the
    # timestamp-guarded tail markers.
    _unanswered_calls: dict[str, _IssuedCall]
    _matched_tool_call_ids: set[str]
    _turn_started_at: float | None
    _folded_last_type: str | None
    _folded_last_timestamp: str | None
    _last_turn_type_at: float | None
    _last_event_at: float | None

    @classmethod
    def build(cls) -> "HarnessActivityTracker":
        tracker = cls.__new__(cls)
        tracker.reset()
        return tracker

    def reset(self) -> None:
        """Clear every cached signal so the next :meth:`derive` settles on IDLE.

        Used both to initialize and to force an agent back to IDLE after an
        interrupt/restart, which abandons a transcript mid-turn: the tail is
        still an unmatched ``tool_use`` (or, for codex, an unclosed turn) that
        no later transcript event will close, so the backend must drop the
        cached signals explicitly.
        """
        self._running_tool_call = None
        self._last_event_type = None
        self._last_event_timestamp = None
        self._extra = ()
        self._unanswered_calls = {}
        self._matched_tool_call_ids = set()
        self._turn_started_at = None
        self._folded_last_type = None
        self._folded_last_timestamp = None
        self._last_turn_type_at = None
        self._last_event_at = None
        self._reset_extra()

    @property
    def running_tool_call(self) -> RunningToolCall | None:
        """The latest call of the current turn that has no result yet, or None when there is none."""
        return self._running_tool_call

    @property
    def _has_pending_tool_use(self) -> bool:
        """Whether the current turn has a call with no result yet."""
        return self._running_tool_call is not None

    @property
    def _tail_event_at(self) -> float | None:
        """The cached tail event's timestamp as epoch seconds, or None."""
        return parse_iso_timestamp_to_epoch(self._last_event_timestamp)

    def is_tail_mid_turn(self, process_started_at: float | None) -> bool:
        """Whether the transcript ends inside a turn the process started at ``process_started_at`` ran: a tool call
        with no result, or a prompt or tool result the agent has not answered yet. A tail older than the process is
        a turn an earlier process abandoned. Says nothing about whether the process is still working on it."""
        if is_transcript_tail_stale(tail_event_at=self._tail_event_at, process_started_at=process_started_at):
            return False
        return self._is_tail_mid_turn_signal()

    def _is_tail_mid_turn_signal(self) -> bool:
        """The harness's read of a fresh tail as inside a turn; :meth:`is_tail_mid_turn` applies the staleness gate."""
        return self._has_pending_tool_use or self._last_event_type in ("user_message", "tool_result")

    def is_marked_turn_open(self, marked_turn_id: str) -> bool:
        """Whether the turn the ``active`` marker names (``marked_turn_id``, the marker's content) is still running
        as far as this tracker knows. True unless the harness's marker can outlast the turn's end in the
        transcript and the transcript has shown that end."""
        return True

    def observe(self, events: Sequence[dict[str, Any]]) -> bool:
        """Fold a batch of events into the cached signals.

        Incremental on purpose: the watcher hands over exactly the events it just parsed
        (or the whole backlog once, at seeding), never the full transcript per event -- the
        old full-list rescan was O(N) per event and re-materialised the transcript each
        time. A batch can also carry RE-BROADCAST events (a supersession or a late subagent
        enrichment of an OLD event), so every tail signal advances only for events whose
        timestamp is at or past the signal's current position -- an old event re-delivered
        cannot drag the tail backwards. The tool pairing is id-keyed and order-independent,
        and the turn start only moves forward, so re-delivery cannot corrupt them either.

        The events are the agent's own conversation's, never a subagent's: a subagent the
        agent waits on shows as the agent's own delegating call, and one left running in the
        background is not the agent's activity. A call counts as running only within the
        latest turn: once a new turn opens (a user message that opens one, or the harness's
        own turn-started marker), a call the transcript never answered (its result line lost,
        or its process killed mid-call) is over.

        Returns True iff a signal that affects derivation changed -- callers use that to
        skip an otherwise-pointless recompute (and its marker ``stat``) for streamed events
        that move nothing.
        """
        for event in events:
            event_at = parse_iso_timestamp_to_epoch(event.get("timestamp"))
            self._fold_common(event, event_at)
            self._fold_extra_event(event, event_at)
        new_running = self._latest_call_in_turn()
        new_last_type = self._folded_last_type
        new_extra = self._current_extra()
        if (
            new_running == self._running_tool_call
            and new_last_type == self._last_event_type
            and new_extra == self._extra
        ):
            return False
        self._running_tool_call = new_running
        self._last_event_type = new_last_type
        self._extra = new_extra
        self._last_event_timestamp = self._folded_last_timestamp
        return True

    def _fold_common(self, event: dict[str, Any], event_at: float | None) -> None:
        """Fold one event into the shared signals (tool pairing, tail type/timestamp)."""
        event_type = event.get("type")
        if event_type == "assistant_message":
            for tool_call in event.get("tool_calls") or ():
                tool_call_id = tool_call.get("tool_call_id")
                if tool_call_id and tool_call_id not in self._matched_tool_call_ids:
                    self._unanswered_calls[tool_call_id] = _IssuedCall(
                        issued_at=event_at, caption_label=tool_call.get("caption_label") or None
                    )
        elif event_type == "tool_result":
            tool_call_id = event.get("tool_call_id")
            if tool_call_id:
                self._matched_tool_call_ids.add(tool_call_id)
                self._unanswered_calls.pop(tool_call_id, None)
        elif (opens_turn(event) or _is_turn_started_marker(event)) and event_at is not None:
            if self._turn_started_at is None or event_at > self._turn_started_at:
                self._turn_started_at = event_at
                self._unanswered_calls = {
                    tool_call_id: call
                    for tool_call_id, call in self._unanswered_calls.items()
                    if call.issued_at is None or call.issued_at >= event_at
                }
        else:
            # The other markers and the rest of the user messages carry no tool pairing or turn start.
            pass
        # The tail type skips non-turn events (a bar-sent /model and its confirmation must
        # not pin "Thinking..."); the tail timestamp tracks every event. Both advance only
        # forward in time so a re-broadcast old event cannot regress them; an unparseable
        # timestamp advances.
        if self._advances(event_at, self._last_turn_type_at) and not is_non_turn_tail_event(event):
            self._folded_last_type = event_type if isinstance(event_type, str) else None
            self._last_turn_type_at = event_at if event_at is not None else self._last_turn_type_at
        if self._advances(event_at, self._last_event_at):
            timestamp = event.get("timestamp")
            self._folded_last_timestamp = timestamp if isinstance(timestamp, str) and timestamp else None
            self._last_event_at = event_at if event_at is not None else self._last_event_at

    def _latest_call_in_turn(self) -> RunningToolCall | None:
        """The last-made unanswered call of the latest turn. A call with no readable time is taken as current, since
        it cannot be shown to be older."""
        turn_started_at = self._turn_started_at
        in_turn = [
            (tool_call_id, call)
            for tool_call_id, call in self._unanswered_calls.items()
            if turn_started_at is None or call.issued_at is None or call.issued_at >= turn_started_at
        ]
        if not in_turn:
            return None
        tool_call_id, call = in_turn[-1]
        return RunningToolCall(tool_call_id=tool_call_id, caption_label=call.caption_label)

    @staticmethod
    def _advances(event_at: float | None, current_at: float | None) -> bool:
        """Whether an event at ``event_at`` may advance a tail signal at ``current_at``."""
        return event_at is None or current_at is None or event_at >= current_at

    def _fold_extra_event(self, event: dict[str, Any], event_at: float | None) -> None:  # noqa: B027
        """Fold one event into this harness's extra signals. No-op by default."""

    def _current_extra(self) -> tuple[Any, ...]:
        """This harness's extra cached signals, as folded so far. Empty by default."""
        return ()

    def _reset_extra(self) -> None:  # noqa: B027
        """Clear this harness's extra folded state. No-op by default."""

    def derive(
        self, *, lifecycle_state: str, is_active_marker_present: bool, process_started_at: float | None
    ) -> ActivityState:
        """Derive this agent's activity state from the cached signals.

        The two universal gates run first, for every harness: a lifecycle with no
        harness process (STOPPED and friends, or STARTING -- never UNKNOWN, which is
        non-evidence) settles to IDLE (no in-memory queue or in-flight turn can be
        running), and a transcript tail predating the current process's marker
        (``process_started_at``, the mtime of :attr:`marker_filename`, or None
        when absent) is a turn a dead process abandoned, which
        :meth:`_derive_past_stale_tail` reads. Only then does the harness's own
        :meth:`_derive_working` decide what a live turn reads as.
        """
        if is_harness_process_absent(lifecycle_state):
            return ActivityState.IDLE
        if is_transcript_tail_stale(tail_event_at=self._tail_event_at, process_started_at=process_started_at):
            return self._derive_past_stale_tail(is_active_marker_present=is_active_marker_present)
        return self._derive_working(
            lifecycle_state=lifecycle_state,
            is_active_marker_present=is_active_marker_present,
            process_started_at=process_started_at,
        )

    def _derive_past_stale_tail(self, *, is_active_marker_present: bool) -> ActivityState:
        """What the agent reads as when every cached transcript signal describes a turn an earlier process ran.
        IDLE, unless the harness has a turn signal from outside the transcript that only the current process
        could have set."""
        return ActivityState.IDLE

    @abstractmethod
    def _derive_working(
        self, *, lifecycle_state: str, is_active_marker_present: bool, process_started_at: float | None
    ) -> ActivityState:
        """Is a turn in flight, and is it a tool or thinking? The process is not
        positively dead and the transcript is known current. A harness is free to
        ignore inputs it declares away (codex does not read the lifecycle)."""

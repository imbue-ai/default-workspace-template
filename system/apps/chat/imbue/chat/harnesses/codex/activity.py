"""Codex's activity tracker -- the codex peer of :class:`ClaudeActivityTracker`.

Codex's transcript carries authoritative turn boundaries (``turn_started`` /
``turn_completed`` / ``turn_aborted`` from the rollout in real time), so activity is a
**latch on those** rather than a lifecycle heuristic. The transcript reaches the tracker only
through the chat's session watcher, which exists once something has read, streamed or sent to
the chat, so a turn started any other way (``mngr message``, ``mngr create --message``, a turn
codex opens itself when its background work reports) is read from mngr's ``active`` marker
instead. The shared base owns signal caching (the turn latch rides :meth:`_observe_extra`) and
the universal liveness/staleness gates -- the dead-lifecycle gate matters here: the working
derivation deliberately ignores the mngr lifecycle (it is polled, hence laggy, and unreliable
for codex), and the marker outlives a process that died mid-turn until the next launch removes
it, so the base gate is the ONLY thing that settles a dead codex agent to IDLE.
"""

from typing import Any
from typing import ClassVar

from imbue.chat.activity_state import ActivityState
from imbue.chat.harnesses.activity import HarnessActivityTracker
from imbue.chat.harnesses.codex.activity_state import derive
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.events import SpecialEventKind
from imbue.mngr_codex.codex_config import PROCESS_STARTED_MARKER_FILENAME

# The kinds that close a turn; ``turn_started`` opens one.
_TURN_CLOSING_KINDS = (SpecialEventKind.TURN_COMPLETED.value, SpecialEventKind.TURN_ABORTED.value)


class CodexActivityTracker(HarnessActivityTracker):
    """Codex: a latch on the transcript's real-time turn boundaries, refined to a tool verb."""

    # mngr_codex stamps this on every launch/resume; its mtime bounds transcript staleness so a turn
    # left open by a killed process is not mistaken for a live one.
    marker_filename: ClassVar[str] = PROCESS_STARTED_MARKER_FILENAME

    # mngr_codex emits no activity event for a turn, so the manager has to poll the marker.
    is_active_marker_polled: ClassVar[bool] = True

    # ``thread/compact/start`` runs the compaction as a turn (task_started .. task_complete).
    is_compaction_run_as_turn: ClassVar[bool] = True

    # The turn latch, folded from turn markers as they stream in: whether the newest marker
    # opened a turn, guarded by the marker's timestamp so a re-delivered old marker cannot
    # regress it. ``_last_closed_turn_id`` is the id of the turn the newest closing marker ended.
    _is_turn_open: bool
    _latch_at: float | None
    _last_closed_turn_id: str | None

    def _reset_extra(self) -> None:
        self._is_turn_open = False
        self._latch_at = None
        self._last_closed_turn_id = None

    def _fold_extra_event(self, event: dict[str, Any], event_at: float | None) -> None:
        if event.get("type") != SPECIAL_EVENT_TYPE:
            return
        kind = event.get("kind")
        if kind != SpecialEventKind.TURN_STARTED.value and kind not in _TURN_CLOSING_KINDS:
            return
        if not self._advances(event_at, self._latch_at):
            return
        self._is_turn_open = kind == SpecialEventKind.TURN_STARTED.value
        self._latch_at = event_at if event_at is not None else self._latch_at
        if kind in _TURN_CLOSING_KINDS:
            turn_id = event.get("turn_id")
            self._last_closed_turn_id = turn_id if isinstance(turn_id, str) and turn_id else None

    def _current_extra(self) -> tuple[Any, ...]:
        # Whether the latest turn marker is an open turn (``turn_started`` with no
        # ``turn_completed`` / ``turn_aborted`` after it), and which turn the latest closing marker ended.
        return (self._is_turn_open, self._last_closed_turn_id)

    def is_marked_turn_open(self, marked_turn_id: str) -> bool:
        """False once the transcript has shown the marked turn's end: mngr removes the marker up to a second after
        codex writes that end to the rollout, and the rollout is the earlier and exact reading."""
        last_closed_turn_id = self._extra[1] if self._extra else None
        return last_closed_turn_id is None or marked_turn_id != last_closed_turn_id

    def _is_tail_mid_turn_signal(self) -> bool:
        """Also while the turn latch is open: codex writes commentary inside a turn, so an agent message can be the
        tail of a turn its process never finished."""
        is_turn_open = bool(self._extra[0]) if self._extra else False
        return super()._is_tail_mid_turn_signal() or is_turn_open

    def _derive_past_stale_tail(self, *, is_active_marker_present: bool) -> ActivityState:
        # mngr_codex removes the marker at every launch and writes it only for a turn started since, so a marker
        # beside a transcript an earlier process wrote is a turn of the current process the tracker has not seen.
        return ActivityState.THINKING if is_active_marker_present else ActivityState.IDLE

    def _derive_working(
        self, *, lifecycle_state: str, is_active_marker_present: bool, process_started_at: float | None
    ) -> ActivityState:
        # The mngr lifecycle is intentionally unused; the base's dead gate already settled a
        # positively-dead process. A turn is open when the transcript's latch says so, or when the
        # marker names a turn the transcript has not shown the tracker.
        return derive(
            turn_open=(bool(self._extra[0]) if self._extra else False) or is_active_marker_present,
            has_pending_tool_use=self._has_pending_tool_use,
            tail_event_at=self._tail_event_at,
            process_started_at=process_started_at,
        )

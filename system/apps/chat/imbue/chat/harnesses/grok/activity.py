"""Grok's activity tracker."""

from typing import ClassVar

from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import is_lifecycle_dead
from imbue.chat.activity_state import resolve_is_turn_in_flight
from imbue.chat.harnesses.activity import HarnessActivityTracker


class GrokActivityTracker(HarnessActivityTracker):
    """Grok: mngr's lifecycle and the shared ``active`` marker say whether a turn is in flight.

    The transcript says nothing about a running turn: mngr writes a step once grok has finished it, and a
    tool call once it has its result. So a turn in flight reads THINKING throughout, and whether a dead
    process was cut off mid-turn is the marker's to say.
    """

    # Matches ``PROCESS_STARTED_MARKER_FILENAME`` in mngr_grok's grok_config.py.
    marker_filename: ClassVar[str] = "grok_process_started"

    def derive(
        self, *, lifecycle_state: str, is_active_marker_present: bool, process_started_at: float | None
    ) -> ActivityState:
        if is_lifecycle_dead(lifecycle_state):
            return ActivityState.IDLE
        return self._derive_working(
            lifecycle_state=lifecycle_state,
            is_active_marker_present=is_active_marker_present,
            process_started_at=process_started_at,
        )

    def _derive_working(
        self, *, lifecycle_state: str, is_active_marker_present: bool, process_started_at: float | None
    ) -> ActivityState:
        if resolve_is_turn_in_flight(lifecycle_state, is_active_marker_present):
            return ActivityState.THINKING
        return ActivityState.IDLE

    def _is_tail_mid_turn_signal(self) -> bool:
        return False

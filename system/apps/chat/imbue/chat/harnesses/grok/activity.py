"""Grok's activity tracker."""

from typing import Any
from typing import ClassVar

from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import is_transcript_tail_stale
from imbue.chat.activity_state import resolve_is_turn_in_flight
from imbue.chat.harnesses.activity import HarnessActivityTracker


class GrokActivityTracker(HarnessActivityTracker):
    """Grok: mngr's lifecycle and the shared ``active`` marker say whether a turn is in flight, and a call of that
    turn with no result yet says a tool runs.

    A call stops counting at the next user or system message of its session: grok writes the call of a ``!``
    command, which never gets a result, just ahead of the next prompt, and a subagent's first prompt comes while
    the call that started it runs.
    """

    # The marker mngr's grok plugin touches each time it starts grok.
    marker_filename: ClassVar[str] = "grok_process_started"

    _turn_open_call_ids_by_session_id: dict[str, set[str]]

    def derive(
        self, *, lifecycle_state: str, is_active_marker_present: bool, process_started_at: float | None
    ) -> ActivityState:
        """A turn in flight is never IDLE, though the transcript still ends on an earlier process's turns until its
        prompt lands."""
        return self._derive_working(
            lifecycle_state=lifecycle_state,
            is_active_marker_present=is_active_marker_present,
            process_started_at=process_started_at,
        )

    def _derive_working(
        self, *, lifecycle_state: str, is_active_marker_present: bool, process_started_at: float | None
    ) -> ActivityState:
        if not resolve_is_turn_in_flight(lifecycle_state, is_active_marker_present):
            return ActivityState.IDLE
        is_tail_stale = is_transcript_tail_stale(
            tail_event_at=self._tail_event_at, process_started_at=process_started_at
        )
        if any(self._turn_open_call_ids_by_session_id.values()) and not is_tail_stale:
            return ActivityState.TOOL_RUNNING
        return ActivityState.THINKING

    def _is_tail_mid_turn_signal(self) -> bool:
        return False

    def _fold_extra_event(self, event: dict[str, Any], event_at: float | None) -> None:
        event_type = event.get("type")
        open_call_ids = self._turn_open_call_ids_by_session_id.setdefault(str(event.get("session_id") or ""), set())
        if event_type == "user_message":
            open_call_ids.clear()
        elif event_type == "assistant_message":
            for tool_call in event.get("tool_calls") or ():
                tool_call_id = tool_call.get("tool_call_id")
                if tool_call_id and tool_call_id not in self._matched_tool_call_ids:
                    open_call_ids.add(tool_call_id)
        elif event_type == "tool_result":
            open_call_ids.discard(event.get("tool_call_id"))
        else:
            pass

    def _current_extra(self) -> tuple[Any, ...]:
        return (any(self._turn_open_call_ids_by_session_id.values()),)

    def _reset_extra(self) -> None:
        self._turn_open_call_ids_by_session_id = {}

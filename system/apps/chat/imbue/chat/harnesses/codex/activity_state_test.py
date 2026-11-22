"""Unit tests for codex's activity-state derivation (a transcript turn latch) + its tracker."""

from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import parse_iso_timestamp_to_epoch
from imbue.chat.harnesses.codex.activity import CodexActivityTracker
from imbue.chat.harnesses.codex.activity_state import derive
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.events import SpecialEventKind


def _turn_marker(kind: SpecialEventKind) -> dict[str, object]:
    return {"type": SPECIAL_EVENT_TYPE, "kind": kind.value}


def _folded_turn_open(events: list[dict[str, object]]) -> bool:
    """The tracker's folded turn latch after observing ``events``."""
    tracker = CodexActivityTracker.build()
    tracker.observe(events)
    return bool(tracker._current_extra()[0])


def test_the_folded_turn_latch_follows_the_latest_marker() -> None:
    assert _folded_turn_open([]) is False
    assert _folded_turn_open([_turn_marker(SpecialEventKind.TURN_STARTED)]) is True
    # A completed/aborted marker after the start closes the turn.
    assert (
        _folded_turn_open([_turn_marker(SpecialEventKind.TURN_STARTED), _turn_marker(SpecialEventKind.TURN_COMPLETED)])
        is False
    )
    assert (
        _folded_turn_open([_turn_marker(SpecialEventKind.TURN_STARTED), _turn_marker(SpecialEventKind.TURN_ABORTED)])
        is False
    )
    # Non-marker events between start and now don't close the turn (still mid-tool -> open).
    assert _folded_turn_open([_turn_marker(SpecialEventKind.TURN_STARTED), {"type": "assistant_message"}]) is True


def test_derive_is_a_turn_latch_not_a_lifecycle() -> None:
    # No open turn -> IDLE, regardless of anything else.
    assert derive(turn_open=False, has_pending_tool_use=False) == ActivityState.IDLE
    # Open turn, no tool -> THINKING (the default while working).
    assert derive(turn_open=True, has_pending_tool_use=False) == ActivityState.THINKING
    # Open turn, tool in flight -> TOOL_RUNNING.
    assert derive(turn_open=True, has_pending_tool_use=True) == ActivityState.TOOL_RUNNING


def test_derive_restart_guard_drops_a_stale_open_turn() -> None:
    # An open turn whose tail predates the current process (a mid-turn kill/restart) reads IDLE.
    assert (
        derive(turn_open=True, has_pending_tool_use=False, tail_event_at=10.0, process_started_at=100.0)
        == ActivityState.IDLE
    )


def test_tracker_observe_and_derive_across_a_turn() -> None:
    tracker = CodexActivityTracker.build()
    # No turn marker yet -> IDLE (NOT driven by any lifecycle signal we pass).
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )

    tracker.observe([_turn_marker(SpecialEventKind.TURN_STARTED)])
    assert (
        tracker.derive(lifecycle_state="WAITING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.THINKING
    )

    # A tool call opens -> TOOL_RUNNING; its result closes -> back to THINKING.
    tracker.observe(
        [
            _turn_marker(SpecialEventKind.TURN_STARTED),
            {"type": "assistant_message", "tool_calls": [{"tool_call_id": "c1"}]},
        ]
    )
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.TOOL_RUNNING
    )
    tracker.observe(
        [
            _turn_marker(SpecialEventKind.TURN_STARTED),
            {"type": "assistant_message", "tool_calls": [{"tool_call_id": "c1"}]},
            {"type": "tool_result", "tool_call_id": "c1"},
        ]
    )
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.THINKING
    )

    # The turn completes -> IDLE.
    tracker.observe([_turn_marker(SpecialEventKind.TURN_STARTED), _turn_marker(SpecialEventKind.TURN_COMPLETED)])
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )


def test_tracker_reset_closes_the_turn() -> None:
    tracker = CodexActivityTracker.build()
    tracker.observe([_turn_marker(SpecialEventKind.TURN_STARTED)])
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.THINKING
    )
    tracker.reset()
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )


def test_an_open_turn_whose_tail_is_commentary_is_mid_turn() -> None:
    """Codex writes commentary inside a turn, so its latch, not the tail's type, says the turn is unfinished."""
    tracker = CodexActivityTracker.build()
    tracker.observe(
        [
            {**_turn_marker(SpecialEventKind.TURN_STARTED), "timestamp": "2026-01-01T00:00:00Z"},
            {"type": "assistant_message", "timestamp": "2026-01-01T00:00:01Z", "text": "Looking at the tests."},
        ]
    )
    tail_at = parse_iso_timestamp_to_epoch("2026-01-01T00:00:01Z")
    assert tail_at is not None
    assert tracker.is_tail_mid_turn(tail_at - 10) is True
    assert tracker.is_tail_mid_turn(tail_at + 10) is False

    tracker.observe([{**_turn_marker(SpecialEventKind.TURN_COMPLETED), "timestamp": "2026-01-01T00:00:02Z"}])
    assert tracker.is_tail_mid_turn(tail_at - 10) is False

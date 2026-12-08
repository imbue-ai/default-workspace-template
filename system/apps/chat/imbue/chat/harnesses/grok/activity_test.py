import pytest

from imbue.chat.activity_state import ActivityState
from imbue.chat.harnesses.grok.activity import GrokActivityTracker
from imbue.chat.harnesses.grok.testing import parse_records
from imbue.chat.harnesses.grok.testing import read_fixture_records
from imbue.chat.harnesses.grok.testing import step_record
from imbue.chat.harnesses.grok.testing import tool_call

# After every event of the recorded transcripts (2026-12-08): a process started now ran none of them.
_STARTED_AFTER_THE_TRANSCRIPT: float = 1_900_000_000.0


@pytest.mark.parametrize(
    "lifecycle_state, is_active_marker_present, expected",
    [
        pytest.param("RUNNING", True, ActivityState.THINKING, id="running"),
        pytest.param(
            "WAITING", True, ActivityState.THINKING, id="waiting_with_the_marker_is_a_turn_mngr_has_not_reported"
        ),
        pytest.param("WAITING", False, ActivityState.IDLE, id="waiting"),
        pytest.param("RUNNING_BACKGROUND", False, ActivityState.IDLE, id="background_work_is_no_turn"),
        pytest.param("STOPPED", True, ActivityState.IDLE, id="a_dead_process_runs_no_turn"),
        pytest.param("DONE", True, ActivityState.IDLE, id="an_exited_process_runs_no_turn"),
    ],
)
def test_the_dot_follows_mngrs_lifecycle_and_active_marker(
    lifecycle_state: str, is_active_marker_present: bool, expected: ActivityState
) -> None:
    tracker = GrokActivityTracker.build()
    tracker.observe(parse_records(read_fixture_records("shell_call")))

    state = tracker.derive(
        lifecycle_state=lifecycle_state, is_active_marker_present=is_active_marker_present, process_started_at=None
    )

    assert state == expected


def test_a_turn_reads_thinking_before_the_transcript_holds_any_of_it() -> None:
    """mngr writes a turn's steps once grok has finished them, so the transcript of a process that just started
    its first turn still ends on the turns of the process before it."""
    tracker = GrokActivityTracker.build()
    tracker.observe(parse_records(read_fixture_records("shell_call")))

    state = tracker.derive(
        lifecycle_state="RUNNING", is_active_marker_present=True, process_started_at=_STARTED_AFTER_THE_TRANSCRIPT
    )

    assert state == ActivityState.THINKING


def test_a_call_with_no_result_never_reads_as_a_running_tool_or_a_turn_cut_off() -> None:
    """A call a guard refused has no result in the transcript, and its turn ran on to its end."""
    tracker = GrokActivityTracker.build()
    tracker.observe(
        parse_records(
            [
                step_record("line-0-user", "user", "sleep for a while"),
                step_record(
                    "line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": "sleep 30"})]
                ),
            ]
        )
    )

    state = tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=True, process_started_at=None)

    assert state == ActivityState.THINKING
    assert tracker.is_tail_mid_turn(process_started_at=None) is False

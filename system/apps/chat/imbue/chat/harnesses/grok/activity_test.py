import pytest

from imbue.chat.activity_state import ActivityState
from imbue.chat.harnesses.activity import HarnessActivityTracker
from imbue.chat.harnesses.grok.activity import GrokActivityTracker
from imbue.chat.harnesses.grok.testing import observation_record
from imbue.chat.harnesses.grok.testing import parse_records
from imbue.chat.harnesses.grok.testing import read_fixture_records
from imbue.chat.harnesses.grok.testing import step_record
from imbue.chat.harnesses.grok.testing import tool_call

# Later than every event of the recorded transcripts.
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


def _derive_mid_turn(tracker: HarnessActivityTracker, process_started_at: float | None = None) -> ActivityState:
    return tracker.derive(
        lifecycle_state="RUNNING", is_active_marker_present=True, process_started_at=process_started_at
    )


def test_a_tool_reads_as_running_from_its_call_until_its_result() -> None:
    running_events = parse_records(read_fixture_records("slow_tool_running"))
    finished_events = parse_records(read_fixture_records("slow_tool"))
    tracker = GrokActivityTracker.build()

    tracker.observe(running_events)
    while_running = _derive_mid_turn(tracker)
    tracker.observe(finished_events[len(running_events) :])

    assert while_running == ActivityState.TOOL_RUNNING
    assert _derive_mid_turn(tracker) == ActivityState.THINKING


def test_a_subagent_reads_as_a_running_tool_while_it_runs() -> None:
    """The subagent's own prompt lands while the call that started it runs."""
    running_events = parse_records(read_fixture_records("foreground_subagent_running"))
    finished_events = parse_records(read_fixture_records("foreground_subagent"))
    tracker = GrokActivityTracker.build()

    tracker.observe(running_events)
    while_running = _derive_mid_turn(tracker)
    tracker.observe(finished_events[len(running_events) :])

    assert running_events[-1]["type"] == "user_message"
    assert while_running == ActivityState.TOOL_RUNNING
    assert _derive_mid_turn(tracker) == ActivityState.THINKING


def test_a_call_with_no_result_yet_is_never_a_turn_cut_off() -> None:
    """The turn's end is mngr's lifecycle to say, not the transcript's tail."""
    tracker = GrokActivityTracker.build()
    tracker.observe(parse_records(read_fixture_records("slow_tool_running")))

    assert tracker.is_tail_mid_turn(process_started_at=None) is False


def test_a_finished_call_stays_finished_when_its_text_lands_after_its_result() -> None:
    """The step carrying a quick tool's text, which names the call, can come after the call's result."""
    tracker = GrokActivityTracker.build()
    tracker.observe(
        parse_records(
            [
                step_record("line-0-user", "user", "run a quick tool"),
                step_record("line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": "true"})]),
                observation_record(
                    "result-1", "call-1", "Shell", '{"output":"","exitCode":0}', extra={"exit_code": 0}
                ),
                step_record("line-2-agent", "agent", "Running it now.", extra={"tool_call_ids": ["call-1"]}),
            ]
        )
    )

    assert _derive_mid_turn(tracker) == ActivityState.THINKING


def test_a_call_a_guard_refused_stops_reading_as_running_once_its_missing_result_lands() -> None:
    tracker = GrokActivityTracker.build()
    tracker.observe(parse_records(read_fixture_records("guard_refused_call")))

    assert _derive_mid_turn(tracker) == ActivityState.THINKING


def test_a_call_that_never_gets_a_result_reads_as_running_in_no_later_turn() -> None:
    """Grok writes the call of a ``!`` command, which no hook reports, just ahead of the next prompt."""
    tracker = GrokActivityTracker.build()
    tracker.observe(
        parse_records(
            [
                step_record("line-0-system", "system", "Run the following command: sleep 5"),
                step_record(
                    "line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": "sleep 5"})]
                ),
                step_record("line-2-user", "user", "what next?"),
            ]
        )
    )

    assert _derive_mid_turn(tracker) == ActivityState.THINKING


def test_a_call_an_earlier_process_left_open_does_not_read_as_running() -> None:
    tracker = GrokActivityTracker.build()
    tracker.observe(parse_records(read_fixture_records("slow_tool_running")))

    assert _derive_mid_turn(tracker, _STARTED_AFTER_THE_TRANSCRIPT) == ActivityState.THINKING

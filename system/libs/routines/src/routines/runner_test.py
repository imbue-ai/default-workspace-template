import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from pathlib import Path

import pytest

from chat_background_tasks.markers import is_pid_alive
from chat_background_tasks.markers import is_process_live
from chat_background_tasks.markers import process_start_time
from imbue.imbue_common.model_update import to_update
from routines.cli import resumed_wake_of
from routines.data_types import CurrentRun
from routines.data_types import LastRun
from routines.data_types import PausedRun
from routines.data_types import RUN_STARTED_EVENT
from routines.data_types import RecurrenceRefused
from routines.data_types import RoutineDefinition
from routines.data_types import RoutineState
from routines.data_types import RunFinishedEvent
from routines.data_types import RunResult
from routines.data_types import RunStartedEvent
from routines.data_types import ScheduleOverride
from routines.data_types import UpdatePauseReport
from routines.data_types import WakeInFlight
from routines.definitions import FileDefinitionStore
from routines.errors import DefinitionValidationError
from routines.errors import RoutinesPausedError
from routines.errors import RunInFlightError
from routines.errors import UpdateNotInFlightError
from routines.ledger import FileLedger
from routines.locks import held_lock
from routines.mock_chat_app_test import BrokenChatApp
from routines.mock_chat_app_test import RunWatchingChatApp
from routines.mock_chat_app_test import ScriptedChatApp
from routines.mock_clock_test import FakeClock
from routines.mock_ledger_test import StateWatchingLedger
from routines.mock_notifier_test import RecordingNotifier
from routines.mock_state_store_test import OneRefusingStateStore
from routines.mock_state_store_test import StaleReadStateStore
from routines.paths import RoutinesPaths
from routines.primitives import ChatStatusWord
from routines.primitives import Duration
from routines.primitives import RUN_EVENTS_SOURCE
from routines.primitives import RecurrenceRefusalReason
from routines.primitives import RecurrenceRequestId
from routines.primitives import RoutineId
from routines.primitives import RunId
from routines.primitives import RunKind
from routines.primitives import RunOutcome
from routines.primitives import RunTrigger
from routines.primitives import RunWarning
from routines.run_results import read_result
from routines.run_results import report_chat_failure
from routines.run_results import report_failure
from routines.runner import INTERRUPTED_SUMMARY
from routines.runner import NEXT_DUE_CEILING
from routines.runner import RESUMES_RUN_ID_ENV
from routines.runner import RUNNER_FAILED_SUMMARY
from routines.runner import Runner
from routines.runner import reap_in_background
from routines.runner import spawn_run_process
from routines.state import FileStateStore
from routines.testing import started_answer
from routines.testing import update_watch_of
from routines.testing import wait_for_last_run
from routines.testing import write_app_definition
from routines.testing import write_update_run_record

SYNC = RoutineId("nightly-sync")
UPDATE_LEAD = "update-lead-48213"
REQUEST_ID = RecurrenceRequestId("wake-1")


def _command_routine(definitions: FileDefinitionStore, *command: str, **fields: object) -> None:
    values: dict[str, object] = {"title": "Nightly sync", "what": "Syncs.", "every": "1d", "command": list(command)}
    values.update(fields)
    definitions.add(SYNC, RoutineDefinition.model_validate(values))


def _skill_routine(definitions: FileDefinitionStore, **fields: object) -> None:
    values: dict[str, object] = {"title": "Morning digest", "what": "Digests.", "every": "1d", "skill": "digest"}
    values.update(fields)
    definitions.add(SYNC, RoutineDefinition.model_validate(values))


def _dead_pid() -> int:
    """The pid of a process that has already exited, for a run whose runner is gone."""
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    return dead.pid


def _with_command_group(run_id: RunId, pgid: int) -> Callable[[RoutineState], RoutineState]:
    """Note a command's process group on the run in flight, as the runner does once the command starts."""

    def record(state: RoutineState) -> RoutineState:
        assert state.current_run is not None and state.current_run.run_id == run_id
        current = state.current_run.model_copy_update(to_update(state.current_run.field_ref().command_pgid, pgid))
        return state.model_copy_update(to_update(state.field_ref().current_run, current))

    return record


def _record_current_run(
    states: FileStateStore,
    run_id: RunId,
    pid: int,
    started_at: datetime,
    trigger: RunTrigger = RunTrigger.SCHEDULED,
    pid_start: str = "",
    requesting_chat_id: str | None = None,
    wake: WakeInFlight | None = None,
    resumes: PausedRun | None = None,
) -> None:
    """Write a run in flight into the routine's state, as the runner does when it starts one."""
    current = CurrentRun(
        run_id=run_id,
        pid=pid,
        pid_start=pid_start,
        trigger=trigger,
        requesting_chat_id=requesting_chat_id,
        started_at=started_at,
        wake=wake,
        resumes=resumes,
    )
    states.update(SYNC, lambda state: state.model_copy_update(to_update(state.field_ref().current_run, current)))


def test_a_command_run_streams_its_output_records_both_events_and_updates_the_state(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, ledger: FileLedger
) -> None:
    _command_routine(definitions, "sh", "-c", 'echo "hello from the run"; echo "stderr too" >&2')

    event = runner.run(SYNC, RunTrigger.MANUAL, None, None)

    assert event.outcome is RunOutcome.SUCCEEDED
    assert event.exit_code == 0
    assert "hello from the run" in event.output_tail
    assert "stderr too" in event.output_tail
    log = runner.paths.run_log_path(SYNC, event.run_id).read_text()
    assert "hello from the run" in log
    state = states.read(SYNC)
    assert state.current_run is None
    assert state.last_succeeded_at == runner.clock.now()
    assert state.last_success_started_at == state.last_started_at
    assert state.consecutive_failures == 0
    assert state.last_run is not None
    assert state.last_run.run_id == event.run_id
    assert state.last_run.trigger is RunTrigger.MANUAL
    events = ledger.events_of_run(SYNC, event.run_id)
    assert isinstance(events[0], RunStartedEvent)
    assert isinstance(events[1], RunFinishedEvent)
    # Quoted as a shell would need it, so the ledger's line is the command that ran.
    assert events[0].command == 'sh -c \'echo "hello from the run"; echo "stderr too" >&2\''


def test_a_command_sees_its_run_directory_and_its_result_file_becomes_the_summary(
    runner: Runner, definitions: FileDefinitionStore
) -> None:
    script = 'printf \'{"summary": "3 things synced", "links": [{"label": "Note", "url": "/x"}]}\' > "$ROUTINES_RUN_DIR/result.json"'
    _command_routine(definitions, "sh", "-c", script)

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.summary == "3 things synced"
    assert runner.paths.result_path(SYNC, event.run_id).is_file()


@pytest.mark.parametrize(("trigger", "spelling"), [(RunTrigger.MANUAL, "manual"), (RunTrigger.SCHEDULED, "scheduled")])
def test_a_command_sees_what_started_its_run(
    runner: Runner, definitions: FileDefinitionStore, trigger: RunTrigger, spelling: str
) -> None:
    script = 'printf \'{"summary": "started by %s"}\' "$ROUTINES_TRIGGER" > "$ROUTINES_RUN_DIR/result.json"'
    _command_routine(definitions, "sh", "-c", script)

    event = runner.run(SYNC, trigger, None, None)

    assert event.summary == f"started by {spelling}"


def test_a_result_file_can_name_how_a_failed_run_ended_and_what_it_had_to_say(
    runner: Runner, definitions: FileDefinitionStore
) -> None:
    """What a wake inside the run leaves: a timed-out wake is a timed-out run, and its warning is the run's."""
    result = '{"summary": "Still going", "outcome": "TIMED_OUT", "warnings": ["RESTARTED_PREVIOUS_RUN"]}'
    _command_routine(definitions, "sh", "-c", f"printf '{result}' > \"$ROUTINES_RUN_DIR/result.json\"; exit 1")

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.outcome is RunOutcome.TIMED_OUT
    assert event.warnings == (RunWarning.RESTARTED_PREVIOUS_RUN,)
    assert event.summary == "Still going"


def test_a_result_file_cannot_turn_a_failed_exit_into_a_success(
    runner: Runner, definitions: FileDefinitionStore
) -> None:
    _command_routine(
        definitions, "sh", "-c", 'printf \'{"outcome": "SUCCEEDED"}\' > "$ROUTINES_RUN_DIR/result.json"; exit 1'
    )

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.outcome is RunOutcome.FAILED


@pytest.mark.parametrize(
    ("reported", "expected"), [("FAILED", RunOutcome.FAILED), ("TIMED_OUT", RunOutcome.SUCCEEDED)]
)
def test_a_result_file_reporting_the_work_failed_fails_a_run_that_exited_0_and_no_other_outcome_does(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, reported: str, expected: RunOutcome
) -> None:
    result = f'{{"summary": "Kept the last copy: the fetch was refused", "outcome": "{reported}"}}'
    _command_routine(definitions, "sh", "-c", f"printf '%s' '{result}' > \"$ROUTINES_RUN_DIR/result.json\"")

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert (event.outcome, event.exit_code) == (expected, 0)
    assert event.summary == "Kept the last copy: the fetch was refused"
    assert states.read(SYNC).consecutive_failures == (1 if expected is RunOutcome.FAILED else 0)


def test_a_failing_command_counts_toward_the_streak_and_tells_the_feed_at_the_threshold(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, notifier: RecordingNotifier
) -> None:
    _command_routine(definitions, "sh", "-c", "echo boom; exit 3", notify_after_failures=2)

    first = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert first.outcome is RunOutcome.FAILED
    assert first.exit_code == 3
    assert notifier.sent == []

    second = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert second.outcome is RunOutcome.FAILED
    assert states.read(SYNC).consecutive_failures == 2
    assert notifier.sent == [(SYNC, "Nightly sync", "Nightly sync has failed 2 times in a row.")]

    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert len(notifier.sent) == 1, "a streak notifies once"


def test_a_success_after_a_notified_streak_says_it_is_working_again(
    runner: Runner, definitions: FileDefinitionStore, notifier: RecordingNotifier, states: FileStateStore
) -> None:
    marker = runner.paths.repo_root / "fail-once"
    marker.write_text("")
    _command_routine(
        definitions, "sh", "-c", f'if [ -e "{marker}" ]; then rm "{marker}"; exit 1; fi', notify_after_failures=1
    )

    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert notifier.sent == [
        (SYNC, "Nightly sync", "Nightly sync has failed once."),
        (SYNC, "Nightly sync", "Nightly sync is working again."),
    ]
    assert states.read(SYNC).is_failure_notified is False


def test_a_command_whose_executable_is_missing_is_a_failed_run_with_the_reason(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore
) -> None:
    _command_routine(definitions, "/nowhere/no-such-program", "--flag")

    event = runner.run(SYNC, RunTrigger.MANUAL, None, None)

    assert event.outcome is RunOutcome.FAILED
    assert event.exit_code == 127
    assert "No such file or directory" in event.summary
    assert "could not start the command" in runner.paths.run_log_path(SYNC, event.run_id).read_text()
    assert states.read(SYNC).consecutive_failures == 1


def test_a_command_past_its_timeout_is_killed_with_its_whole_process_group(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore
) -> None:
    pid_file = runner.paths.repo_root / "child.pid"
    _command_routine(definitions, "sh", "-c", f'sleep 73841 & echo $! > "{pid_file}"; wait', timeout="1s")

    event = runner.run(SYNC, RunTrigger.MANUAL, None, None)

    assert event.outcome is RunOutcome.TIMED_OUT
    child_pid = int(pid_file.read_text())
    assert not is_pid_alive(child_pid), "the sleep the command left in its process group outlived the run"
    assert states.read(SYNC).consecutive_failures == 1


def test_a_spawned_process_is_collected_once_it_exits_without_the_spawner_waiting() -> None:
    process = subprocess.Popen(["true"], stdin=subprocess.DEVNULL, start_new_session=True)
    reap_in_background(process)
    deadline = time.monotonic() + 10
    while process.returncode is None and time.monotonic() < deadline:
        threading.Event().wait(0.05)
    assert process.returncode == 0


def test_an_error_in_the_runner_closes_the_books_as_failed_and_still_surfaces(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, ledger: FileLedger
) -> None:
    _skill_routine(definitions)
    runner = runner.model_copy_update(to_update(runner.field_ref().chat_app, BrokenChatApp()))

    with pytest.raises(OSError, match="vanished"):
        runner.run(SYNC, RunTrigger.MANUAL, None, None)

    state = states.read(SYNC)
    assert state.current_run is None
    assert state.last_run is not None
    assert state.last_run.outcome is RunOutcome.FAILED
    assert state.last_run.summary == RUNNER_FAILED_SUMMARY
    assert state.consecutive_failures == 1
    finished = ledger.recent_events(SYNC, run_limit=1)[0]
    assert isinstance(finished, RunFinishedEvent)
    assert finished.outcome is RunOutcome.FAILED


def test_a_second_run_is_refused_while_one_holds_the_lock(runner: Runner, definitions: FileDefinitionStore) -> None:
    _command_routine(definitions, "true")
    with held_lock(runner.paths.run_lock_path(SYNC), "A run"):
        with pytest.raises(RunInFlightError):
            runner.run(SYNC, RunTrigger.MANUAL, None, None)


def test_a_broken_definition_cannot_run(runner: Runner, definitions: FileDefinitionStore) -> None:
    (definitions.paths.definitions_dir / f"{SYNC}.toml").write_text('title = "x"\n')
    with pytest.raises(DefinitionValidationError):
        runner.run(SYNC, RunTrigger.MANUAL, None, None)


def test_a_skill_run_wakes_the_chat_and_records_it(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, chat_app: ScriptedChatApp
) -> None:
    _skill_routine(definitions)
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script(
        "agent-created", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done: 3 messages summarized.\nMore."
    )

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.outcome is RunOutcome.SUCCEEDED
    assert event.summary == "Done: 3 messages summarized."
    assert event.chat_id == "agent-created"
    assert [(call.routine_id, call.title, call.opening_message) for call in chat_app.calls] == [
        (SYNC, "Morning digest", "/digest")
    ]
    assert states.read(SYNC).chat_id == "agent-created"
    assert states.read(SYNC).last_run is not None


@pytest.mark.parametrize(
    ("why", "summary"),
    [
        ("The Gmail sign-in has expired.\nIt asked for a password at 07:02.", "The Gmail sign-in has expired."),
        # A report with no reason fails the run under the agent's own summary.
        ("", "I could not read the inbox."),
    ],
)
def test_a_skill_run_whose_agent_reported_its_work_failed_is_a_failed_run_with_its_reason(
    runner: Runner,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    chat_app: ScriptedChatApp,
    why: str,
    summary: str,
) -> None:
    _skill_routine(definitions)
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "I could not read the inbox.")

    def report_as_the_agent() -> None:
        report_failure(runner.paths, states, why, run_dir="", chat_id="agent-created")

    chat_app.on_reply = report_as_the_agent

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert (event.outcome, event.summary) == (RunOutcome.FAILED, summary)
    assert states.read(SYNC).consecutive_failures == 1
    assert not runner.paths.failure_report_path(SYNC).exists()
    assert runner.paths.run_log_path(SYNC, event.run_id).read_text() == f"failed: {summary}\n"


def test_a_failure_report_left_by_an_earlier_turn_does_not_fail_the_next_run(
    runner: Runner, definitions: FileDefinitionStore, chat_app: ScriptedChatApp
) -> None:
    _skill_routine(definitions)
    report_chat_failure(runner.paths, SYNC, "The Gmail sign-in has expired.")
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done: 3 messages summarized.")

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert (event.outcome, event.summary) == (RunOutcome.SUCCEEDED, "Done: 3 messages summarized.")


def test_a_skill_run_whose_agent_waits_on_the_user_is_recorded_blocked_and_notified(
    runner: Runner,
    definitions: FileDefinitionStore,
    chat_app: ScriptedChatApp,
    notifier: RecordingNotifier,
    ledger: FileLedger,
) -> None:
    _skill_routine(definitions)
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script(
        "agent-created", (ChatStatusWord.WORKING, ChatStatusWord.ATTENTION, ChatStatusWord.IDLE), "Answered."
    )

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.outcome is RunOutcome.SUCCEEDED
    assert notifier.sent == [(SYNC, "Morning digest", "Morning digest needs you.")]
    assert [type(e).__name__ for e in ledger.events_of_run(SYNC, event.run_id)] == [
        "RunStartedEvent",
        "RunBlockedEvent",
        "RunFinishedEvent",
    ]


def test_a_skill_run_calls_with_its_own_run_id_on_every_attempt(
    runner: Runner, definitions: FileDefinitionStore, chat_app: ScriptedChatApp
) -> None:
    _skill_routine(definitions)
    chat_app.recurrence_answers = [
        RecurrenceRefused(reason=RecurrenceRefusalReason.CONVERGING, detail="A handoff is in flight."),
        started_answer("agent-1", is_chat_created=False),
    ]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.outcome is RunOutcome.SUCCEEDED
    assert [call.request_id for call in chat_app.calls] == [event.run_id, event.run_id]


def test_a_run_that_replaced_a_busy_recurrence_carries_the_warning(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, chat_app: ScriptedChatApp
) -> None:
    _skill_routine(definitions)
    chat_app.recurrence_answers = [started_answer("agent-old", is_chat_created=False, is_busy_replaced=True)]
    chat_app.script("agent-old", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "ok")

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.outcome is RunOutcome.SUCCEEDED
    assert event.warnings == (RunWarning.RESTARTED_PREVIOUS_RUN,)
    last_run = states.read(SYNC).last_run
    assert last_run is not None and last_run.warnings == (RunWarning.RESTARTED_PREVIOUS_RUN,)


def test_the_tick_closes_off_a_run_whose_process_is_gone(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, ledger: FileLedger, clock: FakeClock
) -> None:
    _command_routine(definitions, "true", enabled=False)
    run_id = RunId.generate()
    _record_current_run(
        states, run_id, _dead_pid(), clock.now(), trigger=RunTrigger.MANUAL, requesting_chat_id="fix-chat"
    )

    report = runner.tick()

    assert report.reaped == (SYNC,)
    assert report.started == ()
    state = states.read(SYNC)
    assert state.current_run is None
    assert state.last_run is not None
    assert state.last_run.outcome is RunOutcome.INTERRUPTED
    assert state.last_run.summary == INTERRUPTED_SUMMARY
    assert state.last_run.requesting_chat_id == "fix-chat"
    finished = ledger.events_of_run(SYNC, run_id)[-1]
    assert isinstance(finished, RunFinishedEvent)
    assert finished.outcome is RunOutcome.INTERRUPTED


def test_the_tick_goes_on_past_a_routine_whose_state_cannot_be_read(
    runner: Runner, paths: RoutinesPaths, definitions: FileDefinitionStore, clock: FakeClock
) -> None:
    """One broken state file must not keep every other routine from being reaped or started, tick after tick."""
    states = OneRefusingStateStore(paths=paths, refused_id=RoutineId("broken"))
    definitions.add(
        RoutineId("broken"),
        RoutineDefinition.model_validate({"title": "B", "what": "W", "every": "1h", "command": ["true"]}),
    )
    _command_routine(definitions, "true", enabled=False)
    _record_current_run(states, RunId.generate(), _dead_pid(), clock.now())
    runner = runner.model_copy_update(to_update(runner.field_ref().states, states))

    report = runner.tick()

    assert report.reaped == (SYNC,)
    assert report.started == ()


def test_the_tick_skips_a_routine_that_is_off_or_not_due(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    _command_routine(definitions, "true", enabled=False)
    assert runner.tick().started == ()
    states.update(SYNC, lambda state: state.model_copy_update(to_update(state.field_ref().is_enabled, True)))
    states.update(
        SYNC, lambda state: state.model_copy_update(to_update(state.field_ref().last_succeeded_at, clock.now()))
    )
    assert runner.tick().started == ()


def test_the_tick_starts_a_routine_an_app_owns_by_the_schedule_its_user_gave_it(
    runner: Runner, paths: RoutinesPaths, states: FileStateStore, clock: FakeClock
) -> None:
    write_app_definition(
        paths, "news_sync", SYNC, 'title = "Nightly sync"\nwhat = "Syncs."\nevery = "1h"\ncommand = ["true"]\n'
    )
    states.update(
        SYNC,
        lambda state: state.model_copy_update(
            to_update(state.field_ref().last_succeeded_at, clock.now() - timedelta(hours=2)),
            to_update(state.field_ref().schedule_override, ScheduleOverride(every=Duration("1d"))),
        ),
    )
    # Due an hour ago by the app's file; not for another 22 hours by the user's schedule.
    assert runner.tick().started == ()

    states.update(
        SYNC,
        lambda state: state.model_copy_update(
            to_update(state.field_ref().schedule_override, ScheduleOverride(every=Duration("30m")))
        ),
    )
    assert runner.tick().started == (SYNC,)
    # The run it spawned is waited for so nothing leaks.
    wait_for_last_run(states, SYNC, 30)


def _recorded_next_due(runner: Runner) -> datetime:
    return datetime.fromisoformat(json.loads(runner.paths.next_due_path.read_text())["next_due"])


def test_the_tick_records_when_it_next_has_work(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    _command_routine(definitions, "true", every="1h", enabled=False)
    runner.tick()
    assert _recorded_next_due(runner) == clock.now() + NEXT_DUE_CEILING

    states.update(
        SYNC,
        lambda state: state.model_copy_update(
            to_update(state.field_ref().is_enabled, True),
            to_update(state.field_ref().last_started_at, clock.now() - timedelta(minutes=55)),
            to_update(state.field_ref().last_succeeded_at, clock.now() - timedelta(minutes=55)),
        ),
    )
    runner.tick()
    assert _recorded_next_due(runner) == clock.now() + timedelta(minutes=5)

    _record_current_run(states, RunId.generate(), os.getpid(), clock.now(), trigger=RunTrigger.MANUAL)
    runner.tick()
    assert _recorded_next_due(runner) == clock.now()


def test_the_tick_keeps_house_once_a_day(runner: Runner, definitions: FileDefinitionStore, clock: FakeClock) -> None:
    _command_routine(definitions, "true", enabled=False)
    runner.tick()
    stamp = json.loads(runner.paths.housekeeping_path.read_text())
    assert stamp == {"date": "2026-10-20"}
    old_run = runner.paths.run_dir(SYNC, RunId.generate())
    # A routine whose definition is gone keeps its state directory; its old runs go too.
    old_run_of_removed = runner.paths.run_dir(RoutineId("retired"), RunId.generate())
    # The ledger's directory sits beside the routines' own and is no routine's: nothing under it is pruned.
    old_ledger_dir = runner.paths.events_path.parent / "archive"
    ninety_one_days_ago = (clock.now() - timedelta(days=91)).timestamp()
    for run_dir in (old_run, old_run_of_removed, old_ledger_dir):
        run_dir.mkdir(parents=True)
        os.utime(run_dir, (ninety_one_days_ago, ninety_one_days_ago))

    runner.tick()
    assert old_run.exists(), "housekeeping ran today already"

    clock.advance(timedelta(days=1))
    runner.tick()
    assert not old_run.exists()
    assert not old_run_of_removed.exists()
    assert old_ledger_dir.exists()


@pytest.mark.parametrize("stamp", ["not json", "[1, 2]", '{"day": "2026-10-20"}'])
def test_a_housekeeping_stamp_that_cannot_be_read_means_the_house_is_kept_again(
    runner: Runner, definitions: FileDefinitionStore, stamp: str
) -> None:
    _command_routine(definitions, "true", enabled=False)
    runner.paths.housekeeping_path.parent.mkdir(parents=True, exist_ok=True)
    runner.paths.housekeeping_path.write_text(stamp)

    runner.tick()

    assert json.loads(runner.paths.housekeeping_path.read_text()) == {"date": "2026-10-20"}


def test_a_result_file_that_does_not_validate_or_parse_reads_as_an_empty_result(tmp_path: Path) -> None:
    """A run's result.json is the command's to write; a bad one costs the summary, not the run's books."""
    path = tmp_path / "result.json"
    path.write_text('{"summary": 5}')
    assert read_result(path) == RunResult()
    path.write_text("not json")
    assert read_result(path) == RunResult()
    assert read_result(tmp_path / "missing.json") == RunResult()


def test_a_wake_inside_a_command_run_records_the_waiting_agent_on_that_run(
    runner: Runner,
    definitions: FileDefinitionStore,
    chat_app: ScriptedChatApp,
    notifier: RecordingNotifier,
    ledger: FileLedger,
    states: FileStateStore,
) -> None:
    """What ``routines wake`` does from inside a command routine's run: the same books as a skill run's."""
    _command_routine(definitions, "true")
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.ATTENTION, ChatStatusWord.IDLE), "Answered.")
    run_id = RunId.generate()
    ledger.append(
        RunStartedEvent(
            timestamp="2026-10-20T15:00:00.000000000+00:00",
            type=RUN_STARTED_EVENT,
            event_id="e1",
            source=RUN_EVENTS_SOURCE,
            routine_id=SYNC,
            run_id=run_id,
            trigger=RunTrigger.MANUAL,
            kind=RunKind.COMMAND,
            command="true",
        )
    )
    _record_current_run(states, run_id, os.getpid(), runner.clock.now(), trigger=RunTrigger.MANUAL)

    outcome = runner.wake(SYNC, REQUEST_ID, run_id, SYNC, "Weekly check-up", "caretaker", timedelta(hours=1), None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert notifier.sent == [(SYNC, "Weekly check-up", "Weekly check-up needs you.")]
    assert [type(e).__name__ for e in ledger.events_of_run(SYNC, run_id)] == ["RunStartedEvent", "RunBlockedEvent"]
    state = states.read(SYNC)
    assert state.chat_id == "agent-created"
    assert state.current_run is not None and state.current_run.is_blocked


def test_a_wake_of_another_routines_chat_inside_a_run_records_the_block_on_the_run(
    runner: Runner,
    definitions: FileDefinitionStore,
    chat_app: ScriptedChatApp,
    notifier: RecordingNotifier,
    ledger: FileLedger,
    states: FileStateStore,
) -> None:
    """``routines wake caretaker --routine weekly-check`` from a command run of nightly-sync: the block is the
    run's, the chat is weekly-check's."""
    _command_routine(definitions, "true")
    weekly_check = RoutineId("weekly-check")
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.ATTENTION, ChatStatusWord.IDLE), "Answered.")
    run_id = RunId.generate()
    _record_current_run(states, run_id, os.getpid(), runner.clock.now(), trigger=RunTrigger.MANUAL)

    outcome = runner.wake(
        weekly_check, REQUEST_ID, run_id, SYNC, "Weekly check", "caretaker", timedelta(hours=1), None
    )

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert notifier.sent == [(SYNC, "Weekly check", "Weekly check needs you.")]
    assert [type(e).__name__ for e in ledger.events_of_run(SYNC, run_id)] == ["RunBlockedEvent"]
    assert ledger.recent_events(weekly_check, 5) == []
    state = states.read(SYNC)
    assert state.current_run is not None and state.current_run.is_blocked
    assert state.chat_id is None
    assert states.read(weekly_check).chat_id == "agent-created"


def test_a_wake_outside_any_run_only_keeps_the_chat(
    runner: Runner, chat_app: ScriptedChatApp, notifier: RecordingNotifier, ledger: FileLedger, states: FileStateStore
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.ATTENTION, ChatStatusWord.IDLE), "Answered.")

    outcome = runner.wake(SYNC, REQUEST_ID, None, None, "Weekly check-up", "caretaker", timedelta(hours=1), None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert notifier.sent == []
    assert ledger.recent_events(SYNC, 5) == []
    assert states.read(SYNC).chat_id == "agent-created"


def test_a_notification_the_feed_did_not_take_is_tried_again_after_the_next_run(
    runner: Runner, definitions: FileDefinitionStore, notifier: RecordingNotifier, states: FileStateStore
) -> None:
    _command_routine(definitions, "false", notify_after_failures=1)
    notifier.is_accepting = False

    first = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert states.read(SYNC).is_failure_notified is False
    assert "did not go out" in runner.paths.run_log_path(SYNC, first.run_id).read_text()

    notifier.is_accepting = True
    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert states.read(SYNC).is_failure_notified is True
    assert [message for _, _, message in notifier.sent] == [
        "Nightly sync has failed once.",
        "Nightly sync has failed 2 times in a row.",
    ]


def test_a_new_streak_after_an_unsent_recovery_post_is_still_announced(
    runner: Runner, definitions: FileDefinitionStore, notifier: RecordingNotifier, states: FileStateStore
) -> None:
    marker = runner.paths.repo_root / "succeed-once"
    _command_routine(
        definitions,
        "sh",
        "-c",
        f'if [ -e "{marker}" ]; then rm "{marker}"; exit 0; fi; exit 1',
        notify_after_failures=1,
    )
    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert states.read(SYNC).is_failure_notified is True

    # The recovery post does not go out, so the flag stays up for a retry...
    notifier.is_accepting = False
    marker.write_text("")
    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert states.read(SYNC).is_failure_notified is True

    # ...but a new streak starts over: the feed hears about it at the threshold.
    notifier.is_accepting = True
    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)
    assert [message for _, _, message in notifier.sent] == [
        "Nightly sync has failed once.",
        "Nightly sync is working again.",
        "Nightly sync has failed once.",
    ]
    assert states.read(SYNC).is_failure_notified is True


def test_the_tick_leaves_a_run_that_finished_while_it_was_looking_alone(
    runner: Runner, paths: RoutinesPaths, definitions: FileDefinitionStore, ledger: FileLedger, clock: FakeClock
) -> None:
    _command_routine(definitions, "true", enabled=False)
    run_id = RunId.generate()
    finished = LastRun(
        run_id=run_id,
        trigger=RunTrigger.SCHEDULED,
        kind=RunKind.COMMAND,
        outcome=RunOutcome.SUCCEEDED,
        summary="all done",
        started_at=clock.now(),
        finished_at=clock.now(),
    )
    states = StaleReadStateStore(paths=paths)
    states.update(SYNC, lambda state: state.model_copy_update(to_update(state.field_ref().last_run, finished)))
    states.stale = RoutineState(
        current_run=CurrentRun(run_id=run_id, pid=_dead_pid(), trigger=RunTrigger.SCHEDULED, started_at=clock.now())
    )
    runner = runner.model_copy_update(to_update(runner.field_ref().states, states))

    report = runner.tick()

    assert report.reaped == ()
    assert states.read(SYNC).last_run == finished
    assert ledger.events_of_run(SYNC, run_id) == []


def test_the_tick_closes_off_a_run_whose_pid_now_belongs_to_another_process(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    """This process is alive, but the run recorded a start time that is not its own: a recycled pid."""
    _command_routine(definitions, "true", enabled=False)
    run_id = RunId.generate()
    _record_current_run(states, run_id, os.getpid(), clock.now(), pid_start="1")

    assert runner.tick().reaped == (SYNC,)
    assert states.read(SYNC).current_run is None


def test_a_run_in_flight_in_this_very_process_is_left_alone(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    _command_routine(definitions, "true", enabled=False)
    _record_current_run(states, RunId.generate(), os.getpid(), clock.now(), pid_start=process_start_time(os.getpid()))

    assert runner.tick().reaped == ()
    assert states.read(SYNC).current_run is not None


def test_the_state_names_a_run_before_the_ledger_does(
    paths: RoutinesPaths,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    chat_app: ScriptedChatApp,
    notifier: RecordingNotifier,
    clock: FakeClock,
) -> None:
    """A runner that dies between the two writes then leaves a run the tick can close off, not a start nothing finishes."""
    _command_routine(definitions, "true")
    ledger = StateWatchingLedger(paths=paths, states=states)
    runner = Runner(
        paths=paths,
        definitions=definitions,
        states=states,
        ledger=ledger,
        chat_app=chat_app,
        notifier=notifier,
        clock=clock,
        update_watch=update_watch_of(paths),
    )

    event = runner.run(SYNC, RunTrigger.MANUAL, None, None)

    assert ledger.run_in_flight_at_start == [event.run_id]


def test_a_reaped_run_counts_toward_the_streak_and_tells_the_feed(
    runner: Runner,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    notifier: RecordingNotifier,
    clock: FakeClock,
) -> None:
    """A runner that keeps dying is as broken as a command that keeps failing."""
    _command_routine(definitions, "true", enabled=False, notify_after_failures=2)
    _record_current_run(states, RunId.generate(), _dead_pid(), clock.now())
    runner.tick()
    assert states.read(SYNC).consecutive_failures == 1
    assert notifier.sent == []

    _record_current_run(states, RunId.generate(), _dead_pid(), clock.now())
    runner.tick()

    state = states.read(SYNC)
    assert state.consecutive_failures == 2
    assert state.is_failure_notified
    assert notifier.sent == [(SYNC, "Nightly sync", "Nightly sync has failed 2 times in a row.")]


def test_the_reaper_stops_the_command_a_dead_runner_left_running(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    _command_routine(definitions, "true", enabled=False)
    orphan = subprocess.Popen(["sleep", "73842"], start_new_session=True)
    # In the workspace the orphan's parent is the dead runner, so init reaps it; here this process is its parent.
    reap_in_background(orphan)
    try:
        run_id = RunId.generate()
        _record_current_run(states, run_id, _dead_pid(), clock.now())
        states.update(SYNC, _with_command_group(run_id, orphan.pid))

        report = runner.tick()

        assert report.reaped == (SYNC,)
        assert orphan.wait(timeout=10) != 0, "the orphaned command was not stopped"
    finally:
        if orphan.poll() is None:
            orphan.kill()
            orphan.wait()


def test_a_command_run_records_its_process_group_while_it_runs(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore
) -> None:
    seen = runner.paths.repo_root / "seen.json"
    state_path = runner.paths.state_path(SYNC)
    # The runner records the group after the command has started, so the command waits (bounded) for it.
    _command_routine(
        definitions,
        "sh",
        "-c",
        f'for i in $(seq 1 250); do grep -q \'"command_pgid": *[1-9]\' "{state_path}" && break; sleep 0.02; done; '
        f'cat "{state_path}" > "{seen}"',
    )

    runner.run(SYNC, RunTrigger.MANUAL, None, None)

    recorded = json.loads(seen.read_text())["current_run"]
    assert recorded["command_pgid"] > 0
    assert states.read(SYNC).current_run is None


def _start_update_run(paths: RoutinesPaths) -> float:
    """An update run under way, as its lead records it; answers when it started."""
    started_at = time.time()
    write_update_run_record(paths, UPDATE_LEAD, started_at, verdict=None)
    return started_at


def _wait_for_command_group(states: FileStateStore, timeout_seconds: float) -> CurrentRun:
    """The run in flight once its command has started, polled, since the spawning side never waits on a run."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        current = states.read(SYNC).current_run
        if current is not None and current.command_pgid:
            return current
        threading.Event().wait(0.05)
    raise AssertionError(f"the spawned run of {SYNC} never started its command within {timeout_seconds} seconds")


def _pause_a_skill_run_whose_turn_reported_a_failure(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock, why: str
) -> None:
    """A skill run that a pause for an update stopped while it waited on a turn of the chat ``agent-digest``, the
    pause lifted since, and the turn's agent having reported that its work failed."""
    _skill_routine(definitions)
    waited_on = WakeInFlight(routine_id=SYNC, chat_id="agent-digest", opening_event_id="agent-digest:switch:3")
    _record_current_run(states, RunId.generate(), _dead_pid(), clock.now(), wake=waited_on)
    _start_update_run(runner.paths)
    runner.pause_for_update()
    runner.resume_after_update()
    report_chat_failure(runner.paths, SYNC, why)


def test_a_pause_for_an_update_stops_a_command_run_in_flight_and_keeps_it_for_the_next_run(
    runner: Runner,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    ledger: FileLedger,
    notifier: RecordingNotifier,
) -> None:
    _command_routine(definitions, "sleep", "36284")
    run_id = RunId.generate()
    spawn_run_process(runner.paths, SYNC, RunTrigger.SCHEDULED, run_id, None)
    current = _wait_for_command_group(states, 30)
    _start_update_run(runner.paths)

    report = runner.pause_for_update()

    assert [paused.run_id for paused in report.paused] == [run_id]
    assert report.unstopped == ()
    assert not is_process_live(current.pid, current.pid_start), "the runner was not stopped"
    # The command leads the session it was started in, so its pid is the group's.
    assert not is_pid_alive(current.command_pgid), "the command was not stopped"
    state = states.read(SYNC)
    assert state.current_run is None
    assert state.last_run is not None and state.last_run.outcome is RunOutcome.PAUSED
    assert state.consecutive_failures == 0
    assert state.paused_run == PausedRun(run_id=run_id, wake=None)
    assert notifier.sent == []
    finished = [event for event in ledger.events_of_run(SYNC, run_id) if isinstance(event, RunFinishedEvent)]
    assert [event.outcome for event in finished] == [RunOutcome.PAUSED]


def test_a_pause_stops_the_command_a_run_started_after_the_pause_read_it(
    runner: Runner, definitions: FileDefinitionStore, clock: FakeClock
) -> None:
    _command_routine(definitions, "true", enabled=False)
    command = subprocess.Popen(["sleep", "73843"], start_new_session=True)
    # In the workspace the command's parent is the stopped runner, so init reaps it; here this process is its parent.
    reap_in_background(command)
    try:
        states = StaleReadStateStore(paths=runner.paths)
        run_id = RunId.generate()
        _record_current_run(states, run_id, _dead_pid(), clock.now())
        # The pause reads the run before its runner records the command it has just started.
        states.stale = states.read(SYNC)
        states.update(SYNC, _with_command_group(run_id, command.pid))
        runner = runner.model_copy_update(to_update(runner.field_ref().states, states))
        _start_update_run(runner.paths)

        report = runner.pause_for_update()

        assert [paused.run_id for paused in report.paused] == [run_id]
        assert command.wait(timeout=10) != 0, "the command the runner started was not stopped"
    finally:
        if command.poll() is None:
            command.kill()
            command.wait()


def test_a_tick_while_the_pause_stops_a_run_leaves_the_run_to_the_pause(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore
) -> None:
    # The command lingers for a while after it is told to stop, so its runner is gone well before the pause has
    # stopped the whole run: the window a tick would reap the run in.
    _command_routine(definitions, "sh", "-c", "trap 'sleep 2; exit 0' TERM; sleep 36285 & wait")
    run_id = RunId.generate()
    spawn_run_process(runner.paths, SYNC, RunTrigger.SCHEDULED, run_id, None)
    current = _wait_for_command_group(states, 30)
    _start_update_run(runner.paths)
    reports: list[UpdatePauseReport] = []
    pausing = threading.Thread(target=lambda: reports.append(runner.pause_for_update()))
    pausing.start()
    deadline = time.monotonic() + 30
    while is_process_live(current.pid, current.pid_start):
        assert time.monotonic() < deadline, "the pause never stopped the runner"
        threading.Event().wait(0.02)

    tick = runner.tick()
    pausing.join(60)

    assert tick.reaped == ()
    assert [paused.run_id for paused in reports[0].paused] == [run_id]
    state = states.read(SYNC)
    assert state.last_run is not None and state.last_run.outcome is RunOutcome.PAUSED
    assert state.consecutive_failures == 0
    assert state.paused_run == PausedRun(run_id=run_id, wake=None)


def test_no_run_starts_while_routines_are_paused_and_a_paused_run_goes_as_soon_as_they_resume(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    _command_routine(definitions, "true")
    # By its schedule the routine is not due until tomorrow, and an attempt that started just now would hold a
    # retry back for two minutes; the run the pause stopped is what makes it due.
    states.update(
        SYNC,
        lambda state: state.model_copy_update(
            to_update(state.field_ref().last_succeeded_at, clock.now() - timedelta(hours=1)),
            to_update(state.field_ref().last_started_at, clock.now()),
            to_update(state.field_ref().paused_run, PausedRun(run_id=RunId.generate())),
        ),
    )
    _start_update_run(runner.paths)
    runner.pause_for_update()

    held = runner.tick()

    assert held.started == ()
    assert held.is_paused
    assert runner.resume_after_update()
    resumed = runner.tick()
    assert resumed.started == (SYNC,)
    assert not resumed.is_paused
    assert wait_for_last_run(states, SYNC, 30).outcome is RunOutcome.SUCCEEDED
    assert states.read(SYNC).paused_run is None


def test_a_pause_that_outlived_its_update_run_is_lifted_by_the_next_tick(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore
) -> None:
    _command_routine(definitions, "true")
    started_at = _start_update_run(runner.paths)
    runner.pause_for_update()
    write_update_run_record(runner.paths, UPDATE_LEAD, started_at, verdict="UPDATED")

    report = runner.tick()

    assert not report.is_paused
    assert report.started == (SYNC,)
    assert states.read_update_pause() is None
    wait_for_last_run(states, SYNC, 30)


def test_a_pause_is_not_obeyed_once_the_run_record_names_another_update_run(runner: Runner) -> None:
    _start_update_run(runner.paths)
    runner.pause_for_update()
    write_update_run_record(runner.paths, "another-update-lead", time.time() + 60, verdict=None)

    assert not runner.is_paused_for_update()


def test_pausing_with_no_update_under_way_is_refused_and_pauses_nothing(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore
) -> None:
    _command_routine(definitions, "true")

    with pytest.raises(UpdateNotInFlightError):
        runner.pause_for_update()

    assert states.read_update_pause() is None


def test_a_run_by_hand_is_refused_while_routines_are_paused(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore
) -> None:
    _command_routine(definitions, "true")
    _start_update_run(runner.paths)
    runner.pause_for_update()

    with pytest.raises(RoutinesPausedError):
        runner.run(SYNC, RunTrigger.MANUAL, None, None)

    assert states.read(SYNC).last_started_at is None


def test_the_run_that_takes_over_a_paused_run_is_told_which_run_it_replaces(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, ledger: FileLedger
) -> None:
    told = runner.paths.repo_root / "resumes.txt"
    _command_routine(definitions, "sh", "-c", f'printf %s "${RESUMES_RUN_ID_ENV}" > "{told}"')
    paused_id = RunId.generate()
    states.update(
        SYNC,
        lambda state: state.model_copy_update(to_update(state.field_ref().paused_run, PausedRun(run_id=paused_id))),
    )

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert told.read_text() == str(paused_id)
    assert states.read(SYNC).paused_run is None
    started = [entry for entry in ledger.events_of_run(SYNC, event.run_id) if isinstance(entry, RunStartedEvent)]
    assert [entry.resumes_run_id for entry in started] == [paused_id]


def test_a_run_that_takes_over_no_paused_run_is_told_none_whatever_its_runner_was_told(
    runner: Runner, definitions: FileDefinitionStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    told = runner.paths.repo_root / "resumes.txt"
    _command_routine(definitions, "sh", "-c", f'printf %s "${{{RESUMES_RUN_ID_ENV}:-none}}" > "{told}"')
    monkeypatch.setenv(RESUMES_RUN_ID_ENV, str(RunId.generate()))

    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert told.read_text() == "none"


def test_a_skill_run_taking_over_a_paused_one_waits_on_the_turn_it_left_instead_of_starting_another(
    runner: Runner,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    chat_app: ScriptedChatApp,
    clock: FakeClock,
) -> None:
    _skill_routine(definitions)
    run_id = RunId.generate()
    waited_on = WakeInFlight(routine_id=SYNC, chat_id="agent-digest", opening_event_id="agent-digest:switch:3")
    _record_current_run(states, run_id, _dead_pid(), clock.now(), wake=waited_on)
    _start_update_run(runner.paths)
    runner.pause_for_update()
    assert states.read(SYNC).paused_run == PausedRun(run_id=run_id, wake=waited_on)
    runner.resume_after_update()
    chat_app.script("agent-digest", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Digest done after the update.")

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert event.outcome is RunOutcome.SUCCEEDED
    assert event.summary == "Digest done after the update."
    assert chat_app.calls == []


def test_a_skill_run_taking_over_a_paused_turn_keeps_the_failure_that_turn_reported(
    runner: Runner,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    chat_app: ScriptedChatApp,
    clock: FakeClock,
) -> None:
    _pause_a_skill_run_whose_turn_reported_a_failure(
        runner, definitions, states, clock, "The Gmail sign-in has expired."
    )
    chat_app.script("agent-digest", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "I could not read the inbox.")

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert (event.outcome, event.summary) == (RunOutcome.FAILED, "The Gmail sign-in has expired.")
    assert chat_app.calls == []
    assert not runner.paths.failure_report_path(SYNC).exists()


def test_a_skill_run_starting_afresh_after_a_pause_drops_the_failure_the_paused_turn_reported(
    runner: Runner,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    chat_app: ScriptedChatApp,
    clock: FakeClock,
) -> None:
    _pause_a_skill_run_whose_turn_reported_a_failure(
        runner, definitions, states, clock, "The Gmail sign-in has expired."
    )
    chat_app.recurrence_answers = [started_answer("agent-digest", is_chat_created=False)]
    chat_app.script(
        "agent-digest", (ChatStatusWord.STOPPED, ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Digest done."
    )

    event = runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert (event.outcome, event.summary) == (RunOutcome.SUCCEEDED, "Digest done.")
    assert len(chat_app.calls) == 1


def test_a_run_the_pause_stops_keeps_the_chat_that_started_it(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    _command_routine(definitions, "true")
    _record_current_run(
        states, RunId.generate(), _dead_pid(), clock.now(), trigger=RunTrigger.MANUAL, requesting_chat_id="fix-chat"
    )
    _start_update_run(runner.paths)

    runner.pause_for_update()

    last_run = states.read(SYNC).last_run
    assert last_run is not None
    assert (last_run.outcome, last_run.requesting_chat_id) == (RunOutcome.PAUSED, "fix-chat")


def test_a_run_paused_before_it_started_its_work_hands_on_the_run_it_took_over(
    runner: Runner, definitions: FileDefinitionStore, states: FileStateStore, clock: FakeClock
) -> None:
    _skill_routine(definitions)
    left = PausedRun(
        run_id=RunId.generate(),
        wake=WakeInFlight(routine_id=SYNC, chat_id="agent-digest", opening_event_id="agent-digest:switch:3"),
    )
    taking_over = RunId.generate()
    _record_current_run(states, taking_over, _dead_pid(), clock.now(), resumes=left)
    _start_update_run(runner.paths)

    report = runner.pause_for_update()

    assert [paused.run_id for paused in report.paused] == [taking_over]
    assert states.read(SYNC).paused_run == left


def test_a_skill_run_records_the_turn_it_waits_on_for_a_pause_to_hand_over(
    paths: RoutinesPaths,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    ledger: FileLedger,
    notifier: RecordingNotifier,
    clock: FakeClock,
) -> None:
    _skill_routine(definitions)
    chat_app = RunWatchingChatApp(states=states, watched_routine_id=SYNC)
    chat_app.recurrence_answers = [started_answer("agent-digest", is_chat_created=False)]
    chat_app.script("agent-digest", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")
    runner = Runner(
        paths=paths,
        definitions=definitions,
        states=states,
        ledger=ledger,
        chat_app=chat_app,
        notifier=notifier,
        clock=clock,
        update_watch=update_watch_of(paths),
    )

    runner.run(SYNC, RunTrigger.SCHEDULED, None, None)

    assert chat_app.waits_seen[0] == WakeInFlight(
        routine_id=SYNC, chat_id="agent-digest", opening_event_id="agent-digest:switch:1"
    )


def test_a_run_takes_over_the_paused_turn_of_a_chat_only_until_it_has_waited_on_that_chat(
    runner: Runner,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    chat_app: ScriptedChatApp,
    clock: FakeClock,
) -> None:
    """A command run that took over a paused one and wakes the paused chat, another chat, then the paused chat
    again: only the first wake of the paused chat takes over its turn."""
    _command_routine(definitions, "true")
    weekly_check = RoutineId("weekly-check")
    left = WakeInFlight(routine_id=SYNC, chat_id="agent-sync", opening_event_id="agent-sync:switch:3")
    run_id = RunId.generate()
    _record_current_run(
        states, run_id, os.getpid(), clock.now(), resumes=PausedRun(run_id=RunId.generate(), wake=left)
    )
    chat_app.recurrence_answers = [started_answer("agent-weekly", is_chat_created=False)]
    chat_app.script("agent-weekly", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Weekly check done.")
    chat_app.script("agent-sync", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Sync done after the update.")

    def taken_over() -> WakeInFlight | None:
        return resumed_wake_of(states.read(SYNC).current_run, run_id)

    def wake(routine_id: RoutineId) -> None:
        outcome = runner.wake(
            routine_id, REQUEST_ID, run_id, SYNC, "Check", "caretaker", timedelta(hours=1), taken_over()
        )
        assert outcome.outcome is RunOutcome.SUCCEEDED

    assert resumed_wake_of(states.read(SYNC).current_run, RunId.generate()) is None
    wake(weekly_check)
    assert taken_over() == left
    wake(SYNC)
    assert taken_over() is None
    wake(weekly_check)
    assert taken_over() is None
    assert [call.routine_id for call in chat_app.calls] == [weekly_check, weekly_check]

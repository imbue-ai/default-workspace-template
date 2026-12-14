import time
from collections.abc import Iterator
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from itertools import chain
from itertools import repeat
from typing import Any

import pytest

from caretaker.errors import UpdateNotWantedError
from caretaker.state import UpdateWait
from caretaker.updates import DISPATCH_GRACE
from caretaker.updates import LONGEST_UPDATE_WAIT
from caretaker.updates import UPDATE_POLL_SECONDS
from caretaker.updates import UpdateReading
from caretaker.updates import UpdateStanding
from caretaker.updates import read_workspace_update
from caretaker.updates import start_workspace_update
from caretaker.updates import update_wait_to_go_on_with
from caretaker.updates import wait_out_update
from imbue.imbue_common.primitives import NonEmptyStr
from routines.mock_clock_test import FakeClock
from workspace_update_control.protocol import OUTCOME_CREATED
from workspace_update_control.protocol import OUTCOME_STARTING
from workspace_update_control.testing import StagedUpdateWorkspace
from workspace_update_control.testing import armed_schedule
from workspace_update_control.testing import full_state_line
from workspace_update_control.testing import observed_agent
from workspace_update_control.testing import observed_services_agent
from workspace_update_control.testing import write_event_lines

_LEAD = "update-to-minds-v0-9-0"
_LEAD_ID = "agent-0000000000000000000000000000000a"
_MINUTES_PER_DAY = 24 * 60


def _minute_of_day(moment: float) -> int:
    return int(moment // 60) % _MINUTES_PER_DAY


def _schedule_with_window_open(now: float, **fields: Any) -> dict[str, Any]:
    """A schedule armed an hour ago whose window opened half an hour before ``now``."""
    return armed_schedule(now - 3600, window_start_minute_utc=(_minute_of_day(now) - 30) % _MINUTES_PER_DAY, **fields)


def _schedule_with_window_shut(now: float) -> dict[str, Any]:
    """A schedule armed an hour ago whose window opens an hour after ``now``."""
    return armed_schedule(now - 3600, window_start_minute_utc=(_minute_of_day(now) + 60) % _MINUTES_PER_DAY)


def _observe(staged: StagedUpdateWorkspace, now: float, *agents: dict[str, object]) -> None:
    """What the observer last saw: the services agent and ``agents``, a moment ago."""
    write_event_lines(staged.events_path, [full_state_line([observed_services_agent(), *agents], now - 5)])


def _read(staged: StagedUpdateWorkspace, now: float, is_updating_itself: bool = False) -> UpdateReading:
    return read_workspace_update(
        staged.root,
        str(staged.live_cron_dir),
        str(staged.proc_root),
        True,
        is_updating_itself,
        datetime.fromtimestamp(now, tz=timezone.utc),
    )


def _problems(reading: UpdateReading) -> list[tuple[str, str]]:
    return [(problem.key, problem.fingerprint.split(":")[0]) for problem in reading.problems]


def test_an_armed_update_is_waited_for_only_while_its_window_is_open_and_untried(
    staged_update: StagedUpdateWorkspace,
) -> None:
    now = time.time()
    _observe(staged_update, now)

    staged_update.write_state("schedule.json", _schedule_with_window_shut(now))
    assert _read(staged_update, now).standing is UpdateStanding.NONE

    # Last night's update, which went through, is still on record.
    staged_update.write_state(
        "last-dispatch.json",
        {"chat_agent_name": _LEAD, "chat_id": "chat-0", "target_ref": "minds-v0.8.0", "dispatched_at": now - 86405},
    )
    staged_update.write_state(
        "run.json",
        {"chat_agent_name": _LEAD, "started_at": now - 86400, "verdict": "UPDATED", "resulting_ref": "minds-v0.8.0"},
    )
    staged_update.write_state("schedule.json", _schedule_with_window_open(now))
    due = _read(staged_update, now)
    # The due update is the armed one, whose chat is not made yet, not last night's.
    assert (due.standing, due.problems, due.target_ref, due.chat_id) == (UpdateStanding.DUE, (), "minds-v0.9.0", "")

    # The dispatcher tried and was held back: that is a problem now, not something to wait on all window.
    staged_update.write_state("schedule.json", _schedule_with_window_open(now, pending_skip_reason="LEASE_HELD"))
    held = _read(staged_update, now)
    assert held.standing is UpdateStanding.NONE
    assert _problems(held) == [("update:schedule", "LEASE_HELD")]

    # Another update ran in the window and has just ended: the dispatcher's next minute starts the armed one.
    staged_update.write_state("schedule.json", _schedule_with_window_open(now, pending_skip_reason="UPDATE_IN_FLIGHT"))
    after_another = _read(staged_update, now)
    assert (after_another.standing, after_another.problems) == (UpdateStanding.DUE, ())


def test_a_running_update_is_waited_on_and_one_waiting_on_the_user_holds_passes_and_is_reported(
    staged_update: StagedUpdateWorkspace,
) -> None:
    now = time.time()
    run = {"chat_agent_name": _LEAD, "started_at": now - 600}
    _observe(staged_update, now, observed_agent(_LEAD_ID, _LEAD, "RUNNING", chat_id="chat-1"))

    staged_update.write_state("run.json", run)
    running = _read(staged_update, now)
    assert (running.standing, running.is_holding_passes, running.problems) == (UpdateStanding.UNDER_WAY, True, ())

    staged_update.write_state("run.json", {**run, "is_holding": True, "hold_detail": "Your widget has no place."})
    waiting = _read(staged_update, now)
    assert (waiting.standing, waiting.is_holding_passes) == (UpdateStanding.WAITING_ON_USER, True)
    assert _problems(waiting) == [("update:run", "WAITING")]
    assert "Your widget has no place." in waiting.problems[0].summary

    # An update armed after that run began lost its last window to it: the waiting run is the one problem.
    staged_update.write_state(
        "schedule.json",
        armed_schedule(
            now - 300,
            window_start_minute_utc=(_minute_of_day(now) + 60) % _MINUTES_PER_DAY,
            last_skip_reason="UPDATE_IN_FLIGHT",
        ),
    )
    assert _problems(_read(staged_update, now)) == [("update:run", "WAITING")]


@pytest.mark.parametrize(
    ("verdict", "problems"),
    [
        ("UPDATED", []),
        ("ALREADY_CURRENT", []),
        ("STUCK", [("update:run", "STUCK")]),
        ("NEEDS_DECISION", [("update:run", "NEEDS_DECISION")]),
    ],
)
def test_a_finished_run_is_a_problem_only_when_it_did_not_update_the_workspace(
    staged_update: StagedUpdateWorkspace, verdict: str, problems: list[tuple[str, str]]
) -> None:
    now = time.time()
    _observe(staged_update, now)
    staged_update.write_state(
        "run.json", {"chat_agent_name": _LEAD, "started_at": now - 600, "verdict": verdict, "detail": "Why."}
    )

    reading = _read(staged_update, now)

    assert (reading.standing, reading.is_holding_passes) == (UpdateStanding.NONE, False)
    assert _problems(reading) == problems


def test_a_run_whose_chat_is_gone_is_reported_as_stalled(staged_update: StagedUpdateWorkspace) -> None:
    now = time.time()
    _observe(staged_update, now)
    staged_update.write_state("run.json", {"chat_agent_name": _LEAD, "started_at": now - 600})

    reading = _read(staged_update, now)

    assert reading.standing is UpdateStanding.NONE
    assert _problems(reading) == [("update:run", "STALLED")]


def test_the_dispatcher_line_is_a_problem_only_in_a_workspace_that_updates_itself(
    staged_update: StagedUpdateWorkspace,
) -> None:
    now = time.time()
    _observe(staged_update, now)

    assert _read(staged_update, now, is_updating_itself=False).problems == ()
    assert _problems(_read(staged_update, now, is_updating_itself=True)) == [("update:dispatcher", "NO_CRON_LINE")]


def _readings(*standings: UpdateStanding, run_started_at: float = 1765332000.0) -> Iterator[UpdateReading]:
    """One reading per standing, in order, and the last one from then on, all of a run in the Updates chat that
    started at ``run_started_at``."""
    readings = [
        UpdateReading(
            standing=standing,
            target_ref="minds-v0.9.0",
            chat_id="chat-1",
            run_started_at=run_started_at,
            problems=(),
        )
        for standing in standings
    ]
    return chain(readings, repeat(readings[-1]))


def _clock() -> FakeClock:
    return FakeClock(current=datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc), zone=timezone.utc)


def test_the_check_waits_for_the_update_to_start_and_finish_and_gets_that_time_back_after_quiet_hours() -> None:
    clock = _clock()
    readings = _readings(
        UpdateStanding.DUE, UpdateStanding.DUE, UpdateStanding.UNDER_WAY, UpdateStanding.UNDER_WAY, UpdateStanding.NONE
    )
    close = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)

    night = wait_out_update(lambda: next(readings), clock, close, clock.now(), False)

    assert clock.pauses == [UPDATE_POLL_SECONDS] * 4
    assert (night.reading.standing, night.problems, night.is_holding_passes) == (UpdateStanding.NONE, (), False)
    assert night.harden_until == close + timedelta(seconds=4 * UPDATE_POLL_SECONDS)


def test_a_check_that_takes_over_one_the_update_paused_counts_the_update_from_when_the_night_began_waiting() -> None:
    clock = _clock()
    # The check that began waiting at 02:00 was stopped when the update applied; the one taking over starts at 04:30,
    # after quiet hours would have left too little time, and finds the update done.
    began_waiting_at = clock.now()
    clock.advance(timedelta(hours=2, minutes=30))
    close = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)
    readings = _readings(UpdateStanding.NONE)

    night = wait_out_update(lambda: next(readings), clock, close, began_waiting_at, True)

    assert clock.pauses == []
    assert night.harden_until == close + timedelta(hours=2, minutes=30)


def test_only_the_check_that_takes_over_the_one_that_recorded_a_wait_goes_on_with_it() -> None:
    recorded = UpdateWait(
        run_id=NonEmptyStr("run-0123456789abcdef0123456789abcdef"),
        started_at=datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc),
        quiet_hours_close=datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc),
    )

    assert update_wait_to_go_on_with(recorded, "run-0123456789abcdef0123456789abcdef") == recorded
    assert update_wait_to_go_on_with(recorded, "") is None
    assert update_wait_to_go_on_with(recorded, "run-fedcba9876543210fedcba9876543210") is None
    assert update_wait_to_go_on_with(None, "run-0123456789abcdef0123456789abcdef") is None


def test_a_check_that_did_not_wait_or_began_outside_quiet_hours_keeps_quiet_hours_as_they_are() -> None:
    close = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)
    clock = _clock()
    nothing = _readings(UpdateStanding.NONE)

    def read_taking_a_second() -> UpdateReading:
        clock.advance(timedelta(seconds=1))
        return next(nothing)

    assert wait_out_update(read_taking_a_second, clock, close, clock.now(), False).harden_until is None
    readings = _readings(UpdateStanding.UNDER_WAY, UpdateStanding.NONE)
    assert wait_out_update(lambda: next(readings), _clock(), None, _clock().now(), False).harden_until is None


def test_an_update_that_never_starts_is_waited_for_only_the_dispatchers_grace_and_then_reported() -> None:
    clock = _clock()
    readings = _readings(UpdateStanding.DUE)

    night = wait_out_update(lambda: next(readings), clock, None, clock.now(), False)

    assert sum(clock.pauses) == DISPATCH_GRACE.total_seconds()
    assert night.is_holding_passes is False
    assert [(problem.key, problem.fingerprint) for problem in night.problems] == [("update:schedule", "NOT_STARTED")]


def test_an_update_that_missed_an_earlier_window_and_never_starts_tonight_is_one_problem(
    staged_update: StagedUpdateWorkspace,
) -> None:
    now = time.time()
    _observe(staged_update, now)
    staged_update.write_state("schedule.json", _schedule_with_window_open(now, last_skip_reason="LEASE_HELD"))
    clock = _clock()

    night = wait_out_update(lambda: _read(staged_update, now), clock, None, clock.now(), False)

    assert night.reading.standing is UpdateStanding.DUE
    assert [(problem.key, problem.fingerprint) for problem in night.problems] == [("update:schedule", "NOT_STARTED")]


def test_an_update_that_runs_past_the_longest_wait_is_reported_and_still_holds_passes() -> None:
    clock = _clock()
    readings = _readings(UpdateStanding.UNDER_WAY)

    night = wait_out_update(lambda: next(readings), clock, None, clock.now(), False)

    assert sum(clock.pauses) == LONGEST_UPDATE_WAIT.total_seconds()
    assert night.is_holding_passes is True
    assert [problem.key for problem in night.problems] == ["update:run"]

    # Every update runs in the one Updates chat: a later run that also overruns is a problem of its own.
    later_readings = _readings(UpdateStanding.UNDER_WAY, run_started_at=1765332000.0 + 86400)
    later = wait_out_update(lambda: next(later_readings), _clock(), None, _clock().now(), False)
    assert later.problems[0].fingerprint != night.problems[0].fingerprint


def test_the_caretaker_starts_an_update_only_where_the_user_asked_for_updates(
    staged_update: StagedUpdateWorkspace,
) -> None:
    with pytest.raises(UpdateNotWantedError):
        start_workspace_update(str(staged_update.live_cron_dir), str(staged_update.proc_root))

    # A schedule the user armed for a version they named is started to that version, through the update's own start.
    staged_update.write_state(
        "schedule.json", _schedule_with_window_shut(time.time()) | {"override_ref": "minds-v0.9.1"}
    )

    started = start_workspace_update(str(staged_update.live_cron_dir), str(staged_update.proc_root))

    assert started.outcome == OUTCOME_STARTING
    assert started.attempt is not None
    assert (started.attempt["outcome"], started.attempt["target_ref"]) == (OUTCOME_CREATED, "minds-v0.9.1")

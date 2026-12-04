"""The dispatcher: its window, its dispatch decisions, its watchdog, and whole cron ticks."""

import ast
import json
import shutil
import subprocess
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from workspace_update_control import control, dispatcher
from workspace_update_control.dispatcher import (
    AgentEnvironment,
    ScheduleAction,
    WatchdogAction,
    _is_agent_busy,
)
from workspace_update_control.testing import (
    STAGED_CREATED_CHAT,
    STAGED_UPDATE_RECURRENCE,
    STAGED_UPDATE_RECURRENCE_ID,
    UPDATES_CHAT_IS_A_ROOM,
    RecordingFeed,
    ScriptedToolAnswer,
    StagedUpdateWorkspace,
    armed_schedule,
    epoch_at,
    labels_of,
    listed_agent,
    recurrence_answer,
    run_in_place,
    stage_update_workspace,
)

_LEAD = STAGED_CREATED_CHAT["name"]
_LEAD_ID = f"agent-{uuid4().hex}"
_WORKER = "update-self"
_WORKER_ID = f"agent-{uuid4().hex}"


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M")


@pytest.mark.parametrize(
    ("now", "start_minute_utc", "length_minutes", "opened_at_utc"),
    [
        ("2026-10-20T10:30:00+00:00", 9 * 60, 3 * 60, "2026-10-20T09:00"),
        # A start off the hour, as a half-hour zone's window has.
        ("2026-10-20T21:00:00+00:00", 20 * 60 + 30, 3 * 60, "2026-10-20T20:30"),
        # A window that runs past UTC midnight, read after midnight, opened the day before.
        ("2026-10-21T01:00:00+00:00", 22 * 60, 4 * 60, "2026-10-20T22:00"),
    ],
)
def test_the_window_opens_daily_at_its_utc_start(
    now: str, start_minute_utc: int, length_minutes: int, opened_at_utc: str
) -> None:
    bounds = dispatcher.current_window(epoch_at(now), start_minute_utc, length_minutes)

    assert bounds is not None
    assert _utc(bounds[0]) == opened_at_utc
    assert bounds[1] - bounds[0] == length_minutes * 60


@pytest.mark.parametrize(
    ("now", "start_minute_utc", "length_minutes"),
    [
        ("2026-10-20T12:00:00+00:00", 9 * 60, 3 * 60),
        ("2026-10-20T08:59:00+00:00", 9 * 60, 3 * 60),
        ("2026-10-20T12:00:00+00:00", 22 * 60, 4 * 60),
        ("2026-10-20T09:00:00+00:00", 9 * 60, 0),
    ],
)
def test_outside_the_window_there_is_no_window(
    now: str, start_minute_utc: int, length_minutes: int
) -> None:
    assert (
        dispatcher.current_window(epoch_at(now), start_minute_utc, length_minutes)
        is None
    )


_IN_WINDOW = epoch_at("2026-10-20T03:00:00-07:00")
_WINDOW_OPENED = epoch_at("2026-10-20T02:00:00-07:00")
_AFTER_WINDOW = epoch_at("2026-10-20T06:00:00-07:00")


def _schedule(**fields: Any) -> dict[str, Any]:
    """A schedule armed the day before the window the tests tick in."""
    return {**armed_schedule(_WINDOW_OPENED - 86400), **fields}


def _never_gone() -> bool:
    raise AssertionError(
        "the decision should not have asked whether the marked lead is gone"
    )


@pytest.mark.parametrize(
    ("schedule", "run", "now", "is_gone", "action"),
    [
        # No run yet this window: start one.
        (_schedule(), None, _IN_WINDOW, _never_gone, ScheduleAction.DISPATCH),
        # A run that started before this window opened does not count against it.
        (
            _schedule(),
            {"chat_agent_name": "old", "started_at": _WINDOW_OPENED - 3600},
            _IN_WINDOW,
            _never_gone,
            ScheduleAction.DISPATCH,
        ),
        # A run started since the window opened is this window's run.
        (
            _schedule(),
            {"chat_agent_name": "x", "started_at": _WINDOW_OPENED + 60},
            _IN_WINDOW,
            _never_gone,
            ScheduleAction.NOTE_WINDOW,
        ),
        # A chat dispatched this window whose lead never recorded a start, and is gone: start again.
        (
            _schedule(marked_chat=_LEAD, marked_at=_WINDOW_OPENED + 60),
            None,
            _IN_WINDOW,
            lambda: True,
            ScheduleAction.DISPATCH,
        ),
        # The same, with its lead still there: leave it be.
        (
            _schedule(marked_chat=_LEAD, marked_at=_WINDOW_OPENED + 60),
            None,
            _IN_WINDOW,
            lambda: False,
            ScheduleAction.NOTE_WINDOW,
        ),
        # Gone, but dispatched too recently to replace yet.
        (
            _schedule(
                marked_chat=_LEAD,
                marked_at=_WINDOW_OPENED + 60,
                next_attempt_at=_IN_WINDOW + 60,
            ),
            None,
            _IN_WINDOW,
            lambda: True,
            ScheduleAction.WAIT,
        ),
        # The run the file dispatched has a verdict, though the file was re-armed after it started: retire it.
        (
            _schedule(
                armed_at=_WINDOW_OPENED + 120,
                marked_chat=_LEAD,
                marked_at=_WINDOW_OPENED + 60,
            ),
            {
                "chat_agent_name": _LEAD,
                "started_at": _WINDOW_OPENED + 90,
                "verdict": "UPDATED",
            },
            _IN_WINDOW,
            _never_gone,
            ScheduleAction.REMOVE,
        ),
        # A verdict under the marked name from a run that started before the mark is an earlier chat's.
        (
            _schedule(marked_chat=_LEAD, marked_at=_WINDOW_OPENED + 60),
            {
                "chat_agent_name": _LEAD,
                "started_at": _WINDOW_OPENED - 99999,
                "verdict": "UPDATED",
            },
            _IN_WINDOW,
            lambda: False,
            ScheduleAction.NOTE_WINDOW,
        ),
        # A verdict from a run that predates the arm says nothing about this schedule.
        (
            _schedule(),
            {
                "chat_agent_name": "old",
                "started_at": _WINDOW_OPENED - 99999 * 2,
                "verdict": "UPDATED",
            },
            _IN_WINDOW,
            _never_gone,
            ScheduleAction.DISPATCH,
        ),
        # A window that closed after being seen open, with nothing started in it: record why.
        (
            _schedule(window_seen_open_at=_WINDOW_OPENED),
            None,
            _AFTER_WINDOW,
            _never_gone,
            ScheduleAction.RECORD_SKIP,
        ),
        # One that closed with this window's run started in it: nothing to record.
        (
            _schedule(window_seen_open_at=_WINDOW_OPENED),
            {"chat_agent_name": "x", "started_at": _WINDOW_OPENED + 60},
            _AFTER_WINDOW,
            _never_gone,
            ScheduleAction.NOTE_WINDOW,
        ),
        # A workspace stopped through the whole window never saw it open, so nothing is recorded.
        (_schedule(), None, _AFTER_WINDOW, _never_gone, ScheduleAction.NOTHING),
    ],
)
def test_one_tick_decides_from_the_window_and_the_run_record(
    schedule: dict[str, Any],
    run: dict[str, Any] | None,
    now: float,
    is_gone: Callable[[], bool],
    action: ScheduleAction,
) -> None:
    assert dispatcher.decide_schedule_action(schedule, run, now, is_gone) is action


def test_a_schedule_file_without_its_window_is_left_alone() -> None:
    schedule = _schedule()
    del schedule["window_length_minutes"]

    action = dispatcher.decide_schedule_action(schedule, None, _IN_WINDOW, _never_gone)

    assert action is ScheduleAction.NOTHING


_NOTHING_BUSY: tuple[set[str], set[str], set[str]] = (set(), set(), set())
_OPEN_RUN = {
    "chat_agent_name": _LEAD,
    "started_at": _IN_WINDOW,
    "worker_agent_name": _WORKER,
}


@pytest.mark.parametrize(
    ("run", "agents", "busy", "state", "action"),
    [
        # The lead's chat was deleted with no verdict: close the run out.
        (_OPEN_RUN, [], _NOTHING_BUSY, {}, WatchdogAction.CLOSE_OUT),
        # The lead stopped or exited with no verdict (a workspace restart, a crash, a stop): bring it back.
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "DONE")],
            _NOTHING_BUSY,
            {},
            WatchdogAction.REVIVE,
        ),
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "STOPPED")],
            _NOTHING_BUSY,
            {},
            WatchdogAction.REVIVE,
        ),
        # A listing that could not be read is no evidence of anything.
        (_OPEN_RUN, None, _NOTHING_BUSY, {}, WatchdogAction.NOTHING),
        # The worker is moving: nothing is owed yet.
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "WAITING"), listed_agent(_WORKER, "RUNNING")],
            _NOTHING_BUSY,
            {},
            WatchdogAction.RESET,
        ),
        # The lead waits on a background task the workspace reports busy.
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "WAITING"), listed_agent(_WORKER, "WAITING")],
            ({_LEAD}, set(), set()),
            {},
            WatchdogAction.RESET,
        ),
        # Both idle, briefly: count it.
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "WAITING"), listed_agent(_WORKER, "WAITING")],
            _NOTHING_BUSY,
            {},
            WatchdogAction.COUNT_IDLE,
        ),
        # Both idle for long enough, and not reminded lately: remind.
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "WAITING")],
            _NOTHING_BUSY,
            {"idle_ticks": 2, "last_reminded_at": 0.0},
            WatchdogAction.REMIND,
        ),
        # A lead or worker whose state could not be read may be mid-turn: neither count nor remind.
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "UNKNOWN")],
            _NOTHING_BUSY,
            {"idle_ticks": 2, "last_reminded_at": 0.0},
            WatchdogAction.NOTHING,
        ),
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "WAITING"), listed_agent(_WORKER, "UNKNOWN")],
            _NOTHING_BUSY,
            {"idle_ticks": 2, "last_reminded_at": 0.0},
            WatchdogAction.NOTHING,
        ),
        # Reminded a minute ago: wait out the interval.
        (
            _OPEN_RUN,
            [listed_agent(_LEAD, "WAITING")],
            _NOTHING_BUSY,
            {"idle_ticks": 9, "last_reminded_at": _IN_WINDOW - 60},
            WatchdogAction.COUNT_IDLE,
        ),
        # A run that is landing belongs to the apply's own recovery.
        (
            {**_OPEN_RUN, "apply_phase": "merged"},
            [],
            _NOTHING_BUSY,
            {},
            WatchdogAction.RESET,
        ),
        # A record holding for the user (an older template's hold) is waiting on purpose.
        (
            {**_OPEN_RUN, "is_holding": True},
            [listed_agent(_LEAD, "WAITING")],
            _NOTHING_BUSY,
            {"idle_ticks": 9},
            WatchdogAction.RESET,
        ),
        # A run with a verdict owes nothing.
        (
            {**_OPEN_RUN, "verdict": "UPDATED"},
            [],
            _NOTHING_BUSY,
            {},
            WatchdogAction.NOTHING,
        ),
    ],
)
def test_the_watchdog_decides_from_the_lead_and_worker_states(
    run: dict[str, Any],
    agents: list[dict[str, str]] | None,
    busy: tuple[set[str], set[str], set[str]],
    state: dict[str, Any],
    action: WatchdogAction,
) -> None:
    assert (
        dispatcher.decide_watchdog_action(run, agents, busy, state, _IN_WINDOW)
        is action
    )


def test_a_working_agent_is_busy_whatever_its_type() -> None:
    """A chat working past its turn, or one whose type mngr's config does not name while its process
    runs, must hold the update watchdog off; nothing else about it needs to be busy."""
    no_busy_chats = (frozenset[str](), frozenset[str](), frozenset[str]())
    for state in ("RUNNING", "RUNNING_BACKGROUND", "RUNNING_UNKNOWN_AGENT_TYPE"):
        assert _is_agent_busy({"name": "chat", "state": state}, no_busy_chats), state
    for state in ("WAITING", "UNKNOWN", "REPLACED", "DONE", "STOPPED"):
        assert not _is_agent_busy({"name": "chat", "state": state}, no_busy_chats), (
            state
        )


def test_a_tick_inside_the_window_starts_the_run_once_and_marks_the_file(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    staged.tick(_IN_WINDOW)
    staged.set_agents(
        [
            {
                **listed_agent("Updates", "RUNNING"),
                "recurrence_id": STAGED_UPDATE_RECURRENCE_ID,
            }
        ]
    )
    staged.tick(_IN_WINDOW + 60)

    calls = staged.recurrence_calls()
    assert len(calls) == 1
    # A scheduled run surfaces no window of its own.
    assert not any(
        label.startswith(("assist=", "auto_open=")) for label in labels_of(calls[0])
    )
    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["marked_chat"], schedule["marked_at"]) == (
        "Updates",
        _IN_WINDOW,
    )
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None and dispatch["started_by"] == "scheduled"


def test_a_tick_that_cannot_start_the_run_keeps_trying_and_records_why_at_window_close(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    staged.write_lease("w-1")

    staged.tick(_IN_WINDOW)
    in_window = staged.read_state("schedule.json")
    staged.tick(_AFTER_WINDOW)

    assert in_window is not None and in_window["pending_skip_reason"] == "LEASE_HELD"
    closed = staged.read_state("schedule.json")
    assert closed is not None
    assert (closed["last_skip_reason"], closed["pending_skip_reason"]) == (
        "LEASE_HELD",
        "",
    )
    assert closed["last_skip_at"] == _AFTER_WINDOW


def test_a_tick_held_back_logs_why_once_until_the_reason_changes(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    lease = staged.write_lease("w-1")
    skill = staged.root / ".agents" / "skills" / "update-self" / "SKILL.md"
    skill_text = skill.read_text()

    staged.tick(_IN_WINDOW)
    staged.tick(_IN_WINDOW + 60)
    lease.unlink()
    skill.unlink()
    staged.tick(_IN_WINDOW + 120)
    staged.tick(_IN_WINDOW + 180)
    skill.write_text(skill_text)
    staged.tick(_IN_WINDOW + 240)

    held = [
        line.rsplit(": ", 1)[-1]
        for line in staged.dispatcher_log_lines()
        if "held the scheduled update back" in line
    ]
    assert held == ["LEASE_HELD", "DISPATCH_FAILED"]
    assert len(staged.update_starts()) == 1


@pytest.mark.parametrize(
    ("holder_state", "is_dispatched"),
    [("RUNNING", False), (None, True), ("STOPPED", True)],
)
def test_a_lease_counts_as_held_only_while_its_holder_is_there(
    staged: StagedUpdateWorkspace, holder_state: str | None, is_dispatched: bool
) -> None:
    """A lease whose holder is gone is abandoned: the update's lead takes it over, so it must not stop the start."""
    staged.write_state("schedule.json", _schedule())
    staged.set_agents(
        [listed_agent("old-lead", holder_state)] if holder_state is not None else []
    )
    staged.write_lease("w-1", "\nHeld by old-lead across the update-self pass.\n")

    staged.tick(_IN_WINDOW)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert len(staged.update_starts()) == (1 if is_dispatched else 0)
    assert schedule["pending_skip_reason"] == ("" if is_dispatched else "LEASE_HELD")


def test_a_sign_in_refusal_at_dispatch_time_is_the_windows_skip_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = stage_update_workspace(tmp_path, monkeypatch, is_signed_in=False)
    staged.write_state("schedule.json", _schedule())

    staged.tick(_IN_WINDOW)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None and schedule["pending_skip_reason"] == "NEEDS_SIGN_IN"
    assert staged.update_starts() == []


def test_a_tick_retires_the_schedule_once_its_run_has_a_verdict(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state(
        "schedule.json", _schedule(marked_chat=_LEAD, marked_at=_IN_WINDOW)
    )
    staged.write_state(
        "run.json",
        {
            "chat_agent_name": _LEAD,
            "started_at": _IN_WINDOW + 30,
            "verdict": "UPDATED",
        },
    )

    staged.tick(_IN_WINDOW + 3600)

    assert staged.read_state("schedule.json") is None


def test_a_schedule_armed_again_between_a_ticks_read_and_its_retiring_stays_armed(
    staged: StagedUpdateWorkspace,
) -> None:
    read_by_the_tick = _schedule()
    armed_again = _schedule(armed_at=_IN_WINDOW)
    staged.write_state("schedule.json", armed_again)

    assert dispatcher._retire_schedule(read_by_the_tick) is False

    assert staged.read_state("schedule.json") == armed_again


def _messenger_that_first(
    staged: StagedUpdateWorkspace, change_to_schedule: str, exit_code: int
) -> None:
    """A chat messenger whose call for the update's recurrence first changes the schedule file, as a request served
    meanwhile would, and then prints the chat app's ``started`` answer, or its ``failed`` one for a non-zero
    ``exit_code``."""
    answer = (
        STAGED_UPDATE_RECURRENCE
        if exit_code == 0
        else {"outcome": "failed", "detail": "The next agent could not be created."}
    )
    (staged.root / "system" / "scripts" / "message_chat.py").write_text(
        "import json, os, sys\n"
        "path = 'data/.state/update-apply/schedule.json'\n"
        f"{change_to_schedule}\n"
        f"print(json.dumps({answer!r}))\n"
        f"sys.exit({exit_code})\n"
    )


def test_a_cancel_that_lands_while_a_tick_creates_the_chat_stays_cancelled(
    staged: StagedUpdateWorkspace,
) -> None:
    """A failed create would otherwise put the cancelled schedule back, and retry it later in the window."""
    staged.write_state("schedule.json", _schedule())
    _messenger_that_first(staged, "os.remove(path)", exit_code=1)

    staged.tick(_IN_WINDOW)

    assert staged.read_state("schedule.json") is None


def test_a_refresh_that_lands_while_a_tick_creates_the_chat_keeps_the_clients_fields(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    refresh = "s = json.load(open(path)); s['ceiling'] = 'minds-v0.9.1'; json.dump(s, open(path, 'w'))"
    _messenger_that_first(staged, refresh, exit_code=0)

    staged.tick(_IN_WINDOW)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["ceiling"], schedule["marked_chat"]) == ("minds-v0.9.1", "Updates")


def test_a_re_arm_that_lands_while_a_tick_creates_the_chat_keeps_only_the_marks(
    staged: StagedUpdateWorkspace,
) -> None:
    """The arm started the dispatcher's record over; the chat the tick made still has to be marked."""
    staged.write_state("schedule.json", _schedule())
    re_arm = (
        "s = json.load(open(path)); s['armed_at'] = %r; s['next_attempt_at'] = None; "
        "json.dump(s, open(path, 'w'))" % (_IN_WINDOW - 1)
    )
    _messenger_that_first(staged, re_arm, exit_code=0)

    staged.tick(_IN_WINDOW)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["marked_chat"], schedule["marked_at"]) == ("Updates", _IN_WINDOW)
    assert schedule["armed_at"] == _IN_WINDOW - 1
    assert schedule["next_attempt_at"] is None


def test_the_watchdog_closes_out_a_run_whose_lead_is_gone(
    staged: StagedUpdateWorkspace,
) -> None:
    """Recorded STUCK, the worker stopped (its branch kept), and only the gone lead's leases released."""
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.set_agents([listed_agent(_WORKER, "RUNNING")])
    staged.write_lease("w-1", f"\nHeld by {_LEAD} across the update-self pass.\n")
    (staged.root / "data" / ".tickets" / "w-2.md").write_text(
        "---\nid: w-2\nstatus: in_progress\nagent: someone-else\n---\n# updating workspace\n"
    )

    staged.tick(_IN_WINDOW)

    assert [call[:6] for call in staged.tool_calls("update_self.py")] == [
        ["run-status", "verdict", "STUCK", "--chat", _LEAD, "--detail"]
    ]
    calls = staged.recorded_calls()
    assert ["stop", _WORKER] in calls
    closes = [call for call in calls if call[:1] == ["close"]]
    assert [call[1] for call in closes] == ["w-1"]


def test_a_run_whose_chat_was_renamed_is_neither_closed_out_nor_counted_as_over(
    staged: StagedUpdateWorkspace,
) -> None:
    """Renaming a chat renames its agent; the chat id the last dispatch recorded still names it."""
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.write_state(
        "last-dispatch.json",
        {
            "chat_agent_name": _LEAD,
            "chat_id": _LEAD_ID,
            "started_by": "scheduled",
            "dispatched_at": _IN_WINDOW - 7200,
        },
    )
    staged.set_agents(
        [
            listed_agent("my-update", "WAITING", _LEAD_ID),
            listed_agent(_WORKER, "RUNNING"),
        ]
    )

    staged.tick(_IN_WINDOW)
    answer = control.start_update(
        ceiling="minds-v0.9.0",
        override_ref="",
        is_backup_configured=True,
        now=_IN_WINDOW,
        live_cron_dir=str(staged.live_cron_dir),
        proc_root=str(staged.proc_root),
        agent_environment=AgentEnvironment(),
        read_agents=staged.read_listed_agents,
        run_in_background=run_in_place,
        clock=lambda: _IN_WINDOW,
        fetch_channel_file=RecordingFeed(None),
    )

    assert staged.tool_calls("update_self.py") == []
    assert ["stop", _WORKER] not in staged.recorded_calls()
    assert (answer["outcome"], answer["chat_id"]) == ("ALREADY_RUNNING", _LEAD_ID)
    assert staged.update_starts() == []


def test_a_close_out_leaves_alone_a_record_a_new_lead_wrote_meanwhile(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state(
        "run.json",
        {"chat_agent_name": "Update-to-v090-2", "started_at": _IN_WINDOW + 30},
    )

    dispatcher.close_out_run(
        {**_OPEN_RUN, "verdict": None},
        [listed_agent(_WORKER, "RUNNING")],
        AgentEnvironment(),
    )

    assert staged.tool_calls("update_self.py") == []
    assert ["stop", _WORKER] not in staged.recorded_calls()


def test_the_watchdog_reminds_an_idle_lead_through_its_chat_and_then_waits(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("run.json", {"chat_agent_name": _LEAD, "started_at": _IN_WINDOW})
    staged.set_agents([listed_agent(_LEAD, "WAITING", _LEAD_ID)])

    for minute in range(5):
        staged.tick(_IN_WINDOW + 60 * minute)

    messages = staged.tool_calls("message_chat.py")
    assert len(messages) == 1
    assert messages[0][:2] == [_LEAD_ID, "-m"]
    assert "no recorded result yet" in messages[0][2]


def test_the_watchdog_revives_a_stopped_lead_every_tick_saying_how_many_times_it_has(
    staged: StagedUpdateWorkspace,
) -> None:
    """A workspace restart stops every chat, and the user wants the update to carry on; only the lead judges a loop."""
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.set_agents(
        [
            listed_agent(_LEAD, "STOPPED", _LEAD_ID),
            listed_agent(_WORKER, "STOPPED"),
        ]
    )

    for minute in range(3):
        staged.tick(_IN_WINDOW + 60 * minute)

    messages = staged.tool_calls("message_chat.py")
    assert [message[:2] for message in messages] == [[_LEAD_ID, "-m"]] * 3
    assert [
        f"Restarts so far: {count}." in message[2]
        for count, message in enumerate(messages, 1)
    ] == [True] * 3
    assert staged.tool_calls("update_self.py") == []
    assert ["stop", _WORKER] not in staged.recorded_calls()


def test_without_the_chat_messenger_a_revive_starts_the_stopped_lead_through_mngr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mngr message`` only delivers to a running agent unless told to start it."""
    staged = stage_update_workspace(tmp_path, monkeypatch, has_message_chat=False)
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.set_agents([listed_agent(_LEAD, "STOPPED", _LEAD_ID)])

    staged.tick(_IN_WINDOW)

    messages = [call for call in staged.recorded_calls() if call[:1] == ["message"]]
    assert [message[:4] for message in messages] == [
        ["message", _LEAD, "--start", "-m"]
    ]
    assert "Restarts so far: 1." in messages[0][4]


def test_a_revive_leaves_alone_a_lead_that_recorded_its_verdict_meanwhile(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": "UPDATED"})

    dispatcher.revive_stopped_lead(
        {**_OPEN_RUN, "verdict": None},
        [listed_agent(_LEAD, "STOPPED", _LEAD_ID)],
        {},
        AgentEnvironment(),
    )

    assert staged.tool_calls("message_chat.py") == []


@pytest.mark.parametrize(
    "wrapper_dir", ["system/libs/routines", "system/libs/automations"]
)
def test_under_cron_the_agent_environment_is_restored_through_the_templates_wrapper_wherever_it_lives(
    staged: StagedUpdateWorkspace, monkeypatch: pytest.MonkeyPatch, wrapper_dir: str
) -> None:
    """The routines rework moved the wrapper; a template from before it keeps it where it was."""
    monkeypatch.delenv("MNGR_HOST_DIR")
    wrapper = staged.root / wrapper_dir / "with_agent_env.sh"
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    agent_id = f"agent-{uuid4().hex}"
    wrapper.write_text(f'export MNGR_AGENT_ID={agent_id}\nexec "$@"\n')

    assert AgentEnvironment().variables()["MNGR_AGENT_ID"] == agent_id


def test_a_failed_create_that_made_no_chat_is_tried_again_at_the_next_tick(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([UPDATES_CHAT_IS_A_ROOM])
    staged.script_tool(
        "system/scripts/message_chat.py",
        [
            ScriptedToolAnswer(
                exit_code=1,
                stderr="The chat app did not create the chat: mngr create exited 1\n",
            ),
            ScriptedToolAnswer(stdout=json.dumps(STAGED_CREATED_CHAT) + "\n"),
        ],
    )

    staged.tick(_IN_WINDOW)
    staged.tick(_IN_WINDOW + 60)

    assert len(staged.chat_creates()) == 2
    schedule = staged.read_state("schedule.json")
    assert schedule is not None and schedule["marked_chat"] == _LEAD


def test_a_chat_a_failed_create_left_behind_is_adopted_rather_than_made_again(
    staged: StagedUpdateWorkspace,
) -> None:
    """A create can fail or time out after its chat exists; the chat carries the attempt's label."""
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([UPDATES_CHAT_IS_A_ROOM])
    staged.script_tool(
        "system/scripts/message_chat.py",
        [
            ScriptedToolAnswer(
                exit_code=1, stderr="The chat app did not create the chat: timed out\n"
            )
        ],
    )
    staged.tick(_IN_WINDOW)
    attempt = staged.read_state("dispatch-attempt.json")
    assert attempt is not None
    left_behind = {
        **listed_agent(_LEAD, "RUNNING", _LEAD_ID),
        "update_dispatch_attempt": attempt["attempt_id"],
    }
    staged.set_agents([left_behind])

    staged.tick(_IN_WINDOW + 60)

    assert len(staged.chat_creates()) == 1
    assert f"update_dispatch_attempt={attempt['attempt_id']}" in labels_of(
        staged.chat_creates()[0]
    )
    schedule = staged.read_state("schedule.json")
    assert schedule is not None and schedule["marked_chat"] == _LEAD
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None
    assert (dispatch["chat_agent_name"], dispatch["chat_id"]) == (_LEAD, _LEAD_ID)
    log_lines = staged.dispatcher_log_lines()
    assert any(
        line.endswith(f"adopted update chat {_LEAD} (scheduled, target minds-v0.9.0)")
        for line in log_lines
    )
    assert not any("created update chat" in line for line in log_lines)


def test_a_failed_create_is_not_made_again_while_the_chats_cannot_be_listed_to_find_its_chat(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([UPDATES_CHAT_IS_A_ROOM])
    staged.script_tool(
        "system/scripts/message_chat.py",
        [
            ScriptedToolAnswer(
                exit_code=1, stderr="The chat app did not create the chat: timed out\n"
            )
        ],
    )
    staged.tick(_IN_WINDOW)
    staged.set_agents([], is_services_agent_listed=False)

    staged.tick(_IN_WINDOW + 60)

    assert len(staged.chat_creates()) == 1
    schedule = staged.read_state("schedule.json")
    assert schedule is not None and schedule["pending_skip_reason"] == "DISPATCH_FAILED"


@pytest.mark.parametrize(
    ("attempt_target", "attempt_age_seconds", "leftover_state"),
    [
        ("minds-v0.8.0", 60, "RUNNING"),
        ("minds-v0.9.0", 16 * 60, "RUNNING"),
        ("minds-v0.9.0", 60, "STOPPED"),
    ],
    ids=("another-target", "too-old", "ended"),
)
def test_a_left_behind_chat_from_another_target_an_old_attempt_or_ended_is_not_adopted(
    staged: StagedUpdateWorkspace,
    attempt_target: str,
    attempt_age_seconds: int,
    leftover_state: str,
) -> None:
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([UPDATES_CHAT_IS_A_ROOM])
    old_attempt_id = uuid4().hex
    staged.write_state(
        "dispatch-attempt.json",
        {
            "schema": 1,
            "attempt_id": old_attempt_id,
            "target_ref": attempt_target,
            "attempted_at": _IN_WINDOW - attempt_age_seconds,
        },
    )
    left_behind = {
        **listed_agent("update-to-old", leftover_state),
        "update_dispatch_attempt": old_attempt_id,
    }
    staged.set_agents([left_behind])

    staged.tick(_IN_WINDOW)

    creates = staged.chat_creates()
    assert len(creates) == 1
    assert f"update_dispatch_attempt={old_attempt_id}" not in labels_of(creates[0])
    schedule = staged.read_state("schedule.json")
    assert schedule is not None and schedule["marked_chat"] == _LEAD


def test_a_tick_leaves_alone_a_chat_an_immediate_start_made_moments_ago(
    staged: StagedUpdateWorkspace,
) -> None:
    """Starting an update now keeps the schedule armed, and the started chat records no run for minutes."""
    staged.write_state("schedule.json", _schedule())
    staged.write_state(
        "run.json",
        {
            "chat_agent_name": "old",
            "started_at": _WINDOW_OPENED - 2 * 86400,
            "verdict": "UPDATED",
        },
    )
    staged.write_state(
        "last-dispatch.json",
        {
            "chat_agent_name": _LEAD,
            "chat_id": _LEAD_ID,
            "started_by": "immediate",
            "dispatched_at": _IN_WINDOW - 60,
        },
    )
    staged.set_agents([listed_agent(_LEAD, "RUNNING", _LEAD_ID)])

    staged.tick(_IN_WINDOW)

    assert staged.update_starts() == []
    schedule = staged.read_state("schedule.json")
    assert (
        schedule is not None and schedule["pending_skip_reason"] == "UPDATE_IN_FLIGHT"
    )


def test_a_lead_that_ends_before_recording_a_start_is_not_replaced_every_minute(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    staged.tick(_IN_WINDOW)
    staged.set_agents(
        [
            {
                **listed_agent("Updates", "DONE"),
                "recurrence_id": STAGED_UPDATE_RECURRENCE_ID,
            }
        ]
    )

    for minute in range(1, 6):
        staged.tick(_IN_WINDOW + 60 * minute)
    assert len(staged.recurrence_calls()) == 1

    staged.tick(_IN_WINDOW + 16 * 60)
    assert len(staged.recurrence_calls()) == 2


def test_a_chat_the_chat_app_is_still_creating_is_not_dispatched_again_before_it_is_listed(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([UPDATES_CHAT_IS_A_ROOM])
    staged.script_tool(
        "system/scripts/message_chat.py",
        [
            ScriptedToolAnswer(
                exit_code=1,
                stderr=f"The chat app did not create the chat: Chat '{_LEAD}' is still being created; "
                "its window will show how that ends\n",
            ),
            ScriptedToolAnswer(stdout=json.dumps(STAGED_CREATED_CHAT) + "\n"),
        ],
    )
    staged.tick(_IN_WINDOW)
    staged.tick(_IN_WINDOW + 60)
    assert len(staged.chat_creates()) == 1

    # Never listed long after its create was answered: that create came to nothing.
    staged.tick(_IN_WINDOW + 16 * 60)
    assert len(staged.chat_creates()) == 2


def test_a_listing_without_the_services_agent_never_closes_a_run_out(
    staged: StagedUpdateWorkspace,
) -> None:
    """Such a listing read the wrong host dir; it is no evidence that the run's agent is gone."""
    staged.write_state("run.json", {"chat_agent_name": _LEAD, "started_at": _IN_WINDOW})
    staged.set_agents([], is_services_agent_listed=False)

    staged.tick(_IN_WINDOW)

    assert staged.tool_calls("update_self.py") == []


def test_a_listing_that_exited_non_zero_still_counts_when_it_lists_the_services_agent(
    staged: StagedUpdateWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--on-error continue`` exits non-zero for one provider's failure while still listing every agent it could."""
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.set_agents([listed_agent(_WORKER, "RUNNING")])
    monkeypatch.setenv("STUB_EXIT_LIST", "1")

    staged.tick(_IN_WINDOW)

    assert [call[:3] for call in staged.tool_calls("update_self.py")] == [
        ["run-status", "verdict", "STUCK"]
    ]


def test_the_watchdog_closes_nothing_out_until_the_verdict_is_recorded(
    staged: StagedUpdateWorkspace,
) -> None:
    """The template's recorder is the run record's one writer; while it fails, the worker and leases are left be."""
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.set_agents([listed_agent(_WORKER, "RUNNING")])
    staged.script_tool(
        ".agents/skills/update-self/scripts/update_self.py",
        [ScriptedToolAnswer(exit_code=1, stderr="broken\n")],
    )

    staged.tick(_IN_WINDOW)

    assert len(staged.tool_calls("update_self.py")) == 1
    assert ["stop", _WORKER] not in staged.recorded_calls()


def test_a_tick_keeps_the_log_bounded_even_when_it_logs_nothing(
    staged: StagedUpdateWorkspace,
) -> None:
    """Cron appends each tick's stderr to the log, so a quiet tick has to keep the file bounded too."""
    log_path = staged.state_path("dispatcher.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        "mngr list failed: something long\n"
        * (dispatcher.DISPATCHER_LOG_MAX_BYTES // 20)
    )

    staged.tick(_IN_WINDOW)

    assert log_path.stat().st_size <= dispatcher.DISPATCHER_LOG_MAX_BYTES
    assert log_path.read_text().endswith("mngr list failed: something long\n")


def _busy_row(chat_id: str, agent_id: str, agent_name: str, is_busy: bool) -> str:
    """One line of the background-task CLI's ``list --format tsv``, with one pending task."""
    return f"{chat_id}\t{agent_id}\t{agent_name}\t{'true' if is_busy else 'false'}\t1\n"


def test_a_lead_waiting_on_a_background_task_is_not_reminded(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("run.json", {"chat_agent_name": _LEAD, "started_at": _IN_WINDOW})
    staged.set_agents([listed_agent(_LEAD, "WAITING", _LEAD_ID)])
    staged.script_tool(
        "system/scripts/background_tasks.py",
        [ScriptedToolAnswer(stdout=_busy_row(_LEAD_ID, _LEAD_ID, _LEAD, True))],
    )

    for minute in range(5):
        staged.tick(_IN_WINDOW + 60 * minute)

    assert staged.tool_calls("message_chat.py") == []
    assert staged.tool_calls("background_tasks.py")[0] == ["list", "--format", "tsv"]


def test_the_busy_chats_are_the_clis_rows_whether_busy_or_not(
    staged: StagedUpdateWorkspace,
) -> None:
    other_chat_id = f"agent-{uuid4().hex}"
    staged.script_tool(
        "system/scripts/background_tasks.py",
        [
            ScriptedToolAnswer(
                stdout=_busy_row(_LEAD_ID, _WORKER_ID, _LEAD, True)
                + _busy_row(other_chat_id, other_chat_id, "", False)
                # A line short of the four columns is no row.
                + f"{other_chat_id}\t{other_chat_id}\n"
            )
        ],
    )

    rows = dispatcher.busy_chat_rows(AgentEnvironment())

    assert rows == [
        {
            "chat_id": _LEAD_ID,
            "agent_id": _WORKER_ID,
            "agent_name": _LEAD,
            "is_busy": True,
        },
        {
            "chat_id": other_chat_id,
            "agent_id": other_chat_id,
            "agent_name": "",
            "is_busy": False,
        },
    ]


def test_the_busy_agents_are_named_by_name_or_else_by_id_and_always_by_chat(
    staged: StagedUpdateWorkspace,
) -> None:
    nameless_chat_id = f"agent-{uuid4().hex}"
    idle_chat_id = f"agent-{uuid4().hex}"
    staged.script_tool(
        "system/scripts/background_tasks.py",
        [
            ScriptedToolAnswer(
                stdout=_busy_row(_LEAD_ID, _WORKER_ID, _LEAD, True)
                + _busy_row(nameless_chat_id, nameless_chat_id, "", True)
                + _busy_row(idle_chat_id, idle_chat_id, "idle-chat", False)
            )
        ],
    )

    names, agent_ids, chat_ids = dispatcher.busy_agents(AgentEnvironment())

    assert (names, agent_ids, chat_ids) == (
        {_LEAD},
        {nameless_chat_id},
        {_LEAD_ID, nameless_chat_id},
    )


@pytest.mark.parametrize("has_cli", [False, True], ids=["no-cli", "failing-cli"])
def test_no_chat_is_busy_without_the_background_task_cli_or_when_it_fails(
    staged: StagedUpdateWorkspace, has_cli: bool
) -> None:
    if has_cli:
        staged.script_tool(
            "system/scripts/background_tasks.py",
            [
                ScriptedToolAnswer(
                    exit_code=1, stdout=_busy_row(_LEAD_ID, _LEAD_ID, _LEAD, True)
                )
            ],
        )

    assert dispatcher.busy_chat_rows(AgentEnvironment()) == []
    assert dispatcher.busy_agents(AgentEnvironment()) == (set(), set(), set())


_LEAD_PID = 4100
_WORKER_PID = 4200
_HELD_AGENT_ID_KEY = "agent_id_held_by_update_dispatcher"


def _stage_running_update(staged: StagedUpdateWorkspace) -> None:
    """A run with no verdict whose lead and worker are both working, each registered at its launch band."""
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.set_agents(
        [
            listed_agent(_LEAD, "RUNNING", _LEAD_ID),
            listed_agent(_WORKER, "RUNNING", _WORKER_ID),
        ]
    )
    staged.register_agent_process(
        _LEAD_PID, _LEAD, is_worker=False, agent_id=_LEAD_ID, oom_score_adj=560
    )
    staged.register_agent_process(
        _WORKER_PID, _WORKER, is_worker=True, agent_id=_WORKER_ID, oom_score_adj=600
    )


def test_an_in_flight_runs_lead_and_worker_are_held_and_the_lead_is_hidden_from_the_chat_prioritizer(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_running_update(staged)
    other_chat_id = f"agent-{uuid4().hex}"
    staged.register_agent_process(
        4300, "my-chat", is_worker=False, agent_id=other_chat_id, oom_score_adj=560
    )

    for minute in range(2):
        staged.tick(_IN_WINDOW + 60 * minute)

    assert (staged.oom_score_adj(_LEAD_PID), staged.oom_score_adj(_WORKER_PID)) == (
        90,
        90,
    )
    assert staged.registry_entry(_LEAD_PID) == {
        "agent_name": _LEAD,
        "is_worker": False,
        _HELD_AGENT_ID_KEY: _LEAD_ID,
    }
    assert staged.registry_entry(_WORKER_PID) == {
        "agent_name": _WORKER,
        "is_worker": True,
        "agent_id": _WORKER_ID,
    }
    assert staged.oom_score_adj(4300) == 560
    assert staged.registry_entry(4300)["agent_id"] == other_chat_id
    # Logged when the hold began, not again on the tick that found it in place.
    assert (
        len(
            [
                line
                for line in staged.dispatcher_log_lines()
                if "holding update agent" in line
            ]
        )
        == 2
    )


@pytest.mark.parametrize(
    ("environ_agent_name", "tgid"),
    [
        # A stale entry whose pid a different agent now has.
        ("my-chat", None),
        # A stale entry whose pid is now a thread of another process.
        (None, 77),
    ],
)
def test_an_entry_whose_process_is_not_that_agent_is_left_alone(
    staged: StagedUpdateWorkspace, environ_agent_name: str | None, tgid: int | None
) -> None:
    _stage_running_update(staged)
    staged.register_agent_process(
        4101,
        _LEAD,
        is_worker=False,
        agent_id=_LEAD_ID,
        oom_score_adj=300,
        environ_agent_name=environ_agent_name,
        tgid=tgid,
    )

    staged.tick(_IN_WINDOW)

    assert staged.oom_score_adj(4101) == 300
    assert staged.registry_entry(4101) == {
        "agent_name": _LEAD,
        "is_worker": False,
        "agent_id": _LEAD_ID,
    }
    assert staged.oom_score_adj(_LEAD_PID) == 90


def test_a_process_whose_identity_cannot_be_read_is_left_alone_and_the_failure_logged(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_running_update(staged)
    environ_path = staged.proc_root / str(_LEAD_PID) / "environ"
    environ_path.unlink()
    environ_path.mkdir()

    staged.tick(_IN_WINDOW)

    assert staged.oom_score_adj(_LEAD_PID) == 560
    assert staged.registry_entry(_LEAD_PID)["agent_id"] == _LEAD_ID
    assert any(
        f"could not read {environ_path}" in line
        for line in staged.dispatcher_log_lines()
    )


def test_once_the_run_has_a_verdict_its_agents_are_handed_back_to_the_template(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_running_update(staged)
    staged.tick(_IN_WINDOW)

    staged.write_state("run.json", {**_OPEN_RUN, "verdict": "UPDATED"})
    for minute in range(1, 3):
        staged.tick(_IN_WINDOW + 60 * minute)

    assert staged.registry_entry(_LEAD_PID) == {
        "agent_name": _LEAD,
        "is_worker": False,
        "agent_id": _LEAD_ID,
    }
    assert (staged.oom_score_adj(_LEAD_PID), staged.oom_score_adj(_WORKER_PID)) == (
        560,
        600,
    )
    assert (
        len(
            [
                line
                for line in staged.dispatcher_log_lines()
                if "released update" in line
            ]
        )
        == 2
    )


def test_a_lead_registered_without_an_agent_id_is_released_once_the_run_has_a_verdict(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_running_update(staged)
    staged.register_agent_process(
        _LEAD_PID, _LEAD, is_worker=False, agent_id=None, oom_score_adj=560
    )
    staged.tick(_IN_WINDOW)
    assert staged.oom_score_adj(_LEAD_PID) == 90

    staged.write_state("run.json", {**_OPEN_RUN, "verdict": "UPDATED"})
    staged.tick(_IN_WINDOW + 60)

    assert staged.oom_score_adj(_LEAD_PID) == 560
    assert staged.registry_entry(_LEAD_PID) == {"agent_name": _LEAD, "is_worker": False}


def test_a_lead_restarted_mid_run_is_held_again_and_both_its_entries_released_after(
    staged: StagedUpdateWorkspace,
) -> None:
    """A restart registers the lead afresh under its new pid; the old pid's entry stays until the template prunes it."""
    _stage_running_update(staged)
    staged.tick(_IN_WINDOW)
    shutil.rmtree(staged.proc_root / str(_LEAD_PID))
    staged.register_agent_process(
        4101, _LEAD, is_worker=False, agent_id=_LEAD_ID, oom_score_adj=560
    )

    staged.tick(_IN_WINDOW + 60)

    assert staged.oom_score_adj(4101) == 90
    assert staged.registry_entry(4101) == {
        "agent_name": _LEAD,
        "is_worker": False,
        _HELD_AGENT_ID_KEY: _LEAD_ID,
    }

    staged.write_state("run.json", {**_OPEN_RUN, "verdict": "UPDATED"})
    staged.tick(_IN_WINDOW + 120)

    assert staged.oom_score_adj(4101) == 560
    for pid in (_LEAD_PID, 4101):
        assert staged.registry_entry(pid) == {
            "agent_name": _LEAD,
            "is_worker": False,
            "agent_id": _LEAD_ID,
        }


def test_every_process_of_a_lead_that_registers_two_is_held(
    staged: StagedUpdateWorkspace,
) -> None:
    """codex registers its TUI and its app-server under one agent."""
    _stage_running_update(staged)
    staged.register_agent_process(
        4101, _LEAD, is_worker=False, agent_id=_LEAD_ID, oom_score_adj=560
    )

    staged.tick(_IN_WINDOW)

    for pid in (_LEAD_PID, 4101):
        assert staged.oom_score_adj(pid) == 90
        assert staged.registry_entry(pid) == {
            "agent_name": _LEAD,
            "is_worker": False,
            _HELD_AGENT_ID_KEY: _LEAD_ID,
        }


def test_the_state_lock_admits_its_holder_again_and_keeps_another_thread_waiting(
    staged: StagedUpdateWorkspace,
) -> None:
    is_taken_by_the_other = threading.Event()

    def take_it() -> None:
        with dispatcher.state_lock():
            is_taken_by_the_other.set()

    other = threading.Thread(target=take_it)
    with dispatcher.state_lock():
        with dispatcher.state_lock():
            pass
        other.start()

        # The hold taken again has ended, and the first one still stands.
        assert is_taken_by_the_other.wait(0.3) is False

    other.join(10)
    assert is_taken_by_the_other.is_set()


_RUN_RECURRENCE_ID = "recurrence-agent-" + "7" * 32


def test_the_listing_carries_each_agents_recurrence_id_and_archive_mark(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.set_agents(
        [
            {
                **listed_agent("Updates-archived", "STOPPED", _LEAD_ID),
                "recurrence_id": _RUN_RECURRENCE_ID,
                "archived_at": "1",
            }
        ]
    )

    agents = staged.read_listed_agents()

    assert agents is not None
    archived = [agent for agent in agents if agent["id"] == _LEAD_ID]
    assert [
        (agent["labels.recurrence_id"], agent["labels.archived_at"])
        for agent in archived
    ] == [(_RUN_RECURRENCE_ID, "1")]


_UPDATES_CHAT_ID = f"agent-{uuid4().hex}"


def _listed(
    name: str, state: str, recurrence_id: str = "", *, is_archived: bool = False
) -> dict[str, str]:
    """An agent of the Updates chat as the dispatcher's listing gives it, with its recurrence label and archive
    mark."""
    return {
        **listed_agent(name, state),
        "labels.chat_id": _UPDATES_CHAT_ID,
        "labels.recurrence_id": recurrence_id,
        "labels.archived_at": "2026-10-20T10:00:00Z" if is_archived else "",
    }


@pytest.mark.parametrize(
    ("agents", "is_between"),
    [
        # Every agent of it is archived and its chat runs no other recurrence: its successor is not there yet.
        (
            [
                _listed(
                    "Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True
                ),
                _listed("my-chat", "WAITING"),
            ],
            True,
        ),
        # Its chat runs the next update's recurrence.
        (
            [
                _listed(
                    "Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True
                ),
                _listed("Updates", "RUNNING", "recurrence-agent-next"),
            ],
            False,
        ),
        # No agent of it is listed.
        ([_listed("Updates", "RUNNING", "recurrence-agent-next")], False),
    ],
    ids=("all_archived", "another_recurrence_in_its_chat", "none_listed"),
)
def test_a_recurrence_is_between_agents_only_while_every_agent_of_it_is_archived_and_its_chat_runs_no_other(
    agents: list[dict[str, str]], is_between: bool
) -> None:
    assert (
        dispatcher.is_recurrence_between_agents(agents, _RUN_RECURRENCE_ID)
        is is_between
    )


_RUN_WITH_ID = {
    "chat_agent_name": "Updates",
    "started_at": _IN_WINDOW,
    "recurrence_id": _RUN_RECURRENCE_ID,
}


@pytest.mark.parametrize(
    ("agents", "action"),
    [
        # The run's agent was archived, and the chat now runs the next update's recurrence under the same name.
        (
            [
                _listed(
                    "Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True
                ),
                _listed("Updates", "RUNNING", "recurrence-agent-next"),
            ],
            WatchdogAction.CLOSE_OUT,
        ),
        # The user switched the chat's account mid-run; the successor carries the run's id under another name.
        (
            [
                _listed(
                    "Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True
                ),
                _listed("my-updates", "RUNNING", _RUN_RECURRENCE_ID),
            ],
            WatchdogAction.RESET,
        ),
        # A stopped lead that carries the run's id and was not archived is brought back.
        ([_listed("Updates", "STOPPED", _RUN_RECURRENCE_ID)], WatchdogAction.REVIVE),
    ],
    ids=("archived_and_another_recurrence", "switched_under_another_name", "stopped"),
)
def test_a_run_with_a_recurrence_id_is_led_by_the_unarchived_agent_that_carries_it(
    agents: list[dict[str, str]], action: WatchdogAction
) -> None:
    assert (
        dispatcher.decide_watchdog_action(
            _RUN_WITH_ID, agents, _NOTHING_BUSY, {}, _IN_WINDOW
        )
        is action
    )


def test_a_runs_live_agent_with_no_recurrence_id_leads_it_when_only_archived_agents_carry_its_id() -> (
    None
):
    """An older build's switch after a rollback makes an agent with no id in the run's chat, which belongs to the
    recurrence before it."""
    agents = [
        _listed("Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True),
        _listed("Updates", "RUNNING"),
    ]

    assert dispatcher.find_run_lead(agents, _RUN_WITH_ID) is agents[1]


def _held_by(holder: str) -> str:
    """A lease's text after its title, naming ``holder`` as the update-self skill does."""
    return f"\nHeld by {holder} across the update-self pass.\n"


@pytest.mark.parametrize(
    "retiring_state",
    ["WAITING", "STOPPED"],
    ids=("successor_not_listed_yet", "failed_handoff_waiting_for_the_user"),
)
def test_a_run_whose_only_agent_was_archived_for_a_successor_not_yet_there_is_left_alone(
    staged: StagedUpdateWorkspace, retiring_state: str
) -> None:
    """While the chat switches agents, the retiring agent is archived before its successor is listed, and a failed
    handoff leaves it archived until the user answers. The run is still the chat's current recurrence: in flight,
    with no verdict recorded, no worker stopped, no lease released, and no archived agent started again."""
    staged.write_state("run.json", {**_RUN_WITH_ID, "worker_agent_name": _WORKER})
    retiring = {
        **listed_agent("Updates", retiring_state),
        "chat_id": _UPDATES_CHAT_ID,
        "recurrence_id": _RUN_RECURRENCE_ID,
        "archived_at": "2026-10-20T10:00:00Z",
    }
    staged.set_agents([retiring, listed_agent(_WORKER, "RUNNING")])
    staged.write_lease("w-1", _held_by("Updates"), recurrence_id=_RUN_RECURRENCE_ID)

    staged.tick(_IN_WINDOW)

    assert staged.tool_calls("update_self.py") == []
    assert ["stop", _WORKER] not in staged.recorded_calls()
    assert [call for call in staged.recorded_calls() if call[:1] == ["close"]] == []
    assert staged.tool_calls("message_chat.py") == []
    assert (
        dispatcher.is_run_in_flight(
            _RUN_WITH_ID, staged.read_listed_agents(), is_stopped_lead_revived=False
        )
        is True
    )


def test_an_agent_with_no_recurrence_id_under_the_records_name_is_not_held_beside_its_recurrences_own(
    staged: StagedUpdateWorkspace,
) -> None:
    """The lead is the agent carrying the record's id, and only failing one is an agent with no id taken for it."""
    staged.write_state("run.json", _RUN_WITH_ID)
    staged.register_agent_process(
        _LEAD_PID,
        "my-updates",
        is_worker=False,
        agent_id=_LEAD_ID,
        oom_score_adj=560,
        recurrence_id=_RUN_RECURRENCE_ID,
    )
    staged.register_agent_process(
        _LEAD_PID + 1, "Updates", is_worker=False, agent_id=None, oom_score_adj=560
    )

    staged.tick(_IN_WINDOW)

    assert (staged.oom_score_adj(_LEAD_PID), staged.oom_score_adj(_LEAD_PID + 1)) == (
        90,
        560,
    )


def test_a_run_none_of_whose_agents_is_listed_is_closed_out(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("run.json", {**_RUN_WITH_ID, "worker_agent_name": _WORKER})
    staged.set_agents([listed_agent(_WORKER, "RUNNING")])

    staged.tick(_IN_WINDOW)

    assert len(staged.tool_calls("update_self.py")) == 1


def test_closing_out_a_run_with_a_recurrence_id_closes_only_its_own_leases_and_names_its_record(
    staged: StagedUpdateWorkspace,
) -> None:
    """The next update's lease says ``Held by Updates`` too, and stays open, as does one with no recurrence id."""
    staged.write_state("run.json", {**_RUN_WITH_ID, "worker_agent_name": _WORKER})
    staged.set_agents(
        [
            {
                **listed_agent("Updates-archived", "STOPPED"),
                "chat_id": _UPDATES_CHAT_ID,
                "recurrence_id": _RUN_RECURRENCE_ID,
                "archived_at": "1",
            },
            {
                **listed_agent("Updates", "RUNNING"),
                "chat_id": _UPDATES_CHAT_ID,
                "recurrence_id": "recurrence-agent-next",
            },
        ]
    )
    staged.write_lease("w-1", _held_by("Updates"), recurrence_id=_RUN_RECURRENCE_ID)
    staged.write_lease(
        "w-2", _held_by("Updates"), recurrence_id="recurrence-agent-next"
    )
    staged.write_lease("w-3", _held_by("Updates"))

    staged.tick(_IN_WINDOW)

    recorded = staged.tool_calls("update_self.py")
    assert [call[:5] for call in recorded] == [
        ["run-status", "verdict", "STUCK", "--chat", "Updates"]
    ]
    assert recorded[0][recorded[0].index("--recurrence-id") + 1] == _RUN_RECURRENCE_ID
    closes = [call[1] for call in staged.recorded_calls() if call[:1] == ["close"]]
    assert closes == ["w-1"]


def test_closing_out_a_run_with_no_recurrence_id_releases_by_its_lead_and_leaves_a_recurrences_lease_open(
    staged: StagedUpdateWorkspace,
) -> None:
    """A record with no recurrence id (a chat of its own's, a hand-run update's, or an older update skill's) is
    matched by name, and the match by name never reaches a lease that carries an id."""
    staged.write_state("run.json", {**_OPEN_RUN, "verdict": None})
    staged.set_agents([listed_agent(_WORKER, "RUNNING")])
    staged.write_lease("w-1", _held_by(_LEAD))
    staged.write_lease("w-2", _held_by(_LEAD), recurrence_id=_RUN_RECURRENCE_ID)

    staged.tick(_IN_WINDOW)

    recorded = staged.tool_calls("update_self.py")
    assert len(recorded) == 1 and "--recurrence-id" not in recorded[0]
    assert ["stop", _WORKER] in staged.recorded_calls()
    closes = [call[1] for call in staged.recorded_calls() if call[:1] == ["close"]]
    assert closes == ["w-1"]


@pytest.mark.parametrize(
    ("lease_recurrence_id", "agents", "is_held"),
    [
        # Its recurrence's agent is live and not archived.
        (
            _RUN_RECURRENCE_ID,
            [_listed("my-updates", "WAITING", _RUN_RECURRENCE_ID)],
            True,
        ),
        # Only an archived agent carries it, though the live Updates agent has the name the lease says.
        (
            _RUN_RECURRENCE_ID,
            [
                _listed(
                    "Updates-archived", "WAITING", _RUN_RECURRENCE_ID, is_archived=True
                ),
                _listed("Updates", "RUNNING", "recurrence-agent-next"),
            ],
            False,
        ),
        # Its recurrence's agent has stopped.
        (
            _RUN_RECURRENCE_ID,
            [_listed("Updates", "STOPPED", _RUN_RECURRENCE_ID)],
            False,
        ),
        # A lease with no id is held by name.
        ("", [_listed("Updates", "RUNNING", "recurrence-agent-next")], True),
    ],
    ids=("live_carrier", "only_archived_carrier", "ended_carrier", "no_id_by_name"),
)
def test_a_lease_with_a_recurrence_id_is_held_only_while_an_unarchived_agent_of_it_is_there(
    staged: StagedUpdateWorkspace,
    lease_recurrence_id: str,
    agents: list[dict[str, str]],
    is_held: bool,
) -> None:
    staged.write_lease("w-1", _held_by("Updates"), recurrence_id=lease_recurrence_id)

    assert dispatcher.is_update_lease_held(agents, AgentEnvironment()) is is_held


def test_a_lease_of_a_recurrence_between_two_of_its_agents_counts_as_held(
    staged: StagedUpdateWorkspace,
) -> None:
    """Its chat is switching agents, as a run between agents is in flight: the next agent carries the lease on."""
    staged.write_lease("w-1", _held_by("Updates"), recurrence_id=_RUN_RECURRENCE_ID)
    retiring = _listed(
        "Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True
    )

    assert dispatcher.is_update_lease_held([retiring], AgentEnvironment()) is True


@pytest.mark.parametrize(
    ("record", "is_closed_out"),
    [
        # Another recurrence's record, under the same name and start.
        ({**_RUN_WITH_ID, "recurrence_id": "recurrence-agent-other"}, False),
        # The run's own record, rewritten under the chat's new name and a later start.
        (
            {
                **_RUN_WITH_ID,
                "chat_agent_name": "my-updates",
                "started_at": _IN_WINDOW + 60,
            },
            True,
        ),
    ],
    ids=("another_recurrence", "the_same_recurrence_renamed"),
)
def test_a_close_out_goes_ahead_only_while_the_record_carries_its_runs_recurrence_id(
    staged: StagedUpdateWorkspace, record: dict[str, Any], is_closed_out: bool
) -> None:
    staged.write_state("run.json", record)

    dispatcher.close_out_run(_RUN_WITH_ID, [], AgentEnvironment())

    assert len(staged.tool_calls("update_self.py")) == (1 if is_closed_out else 0)


@pytest.mark.parametrize(
    ("later_name", "later_recurrence_id", "reminder_count"),
    [
        # The run's own record, rewritten under the chat's new name: its idle ticks carry on.
        ("my-updates", _RUN_RECURRENCE_ID, 1),
        # Another recurrence's record, under the same name and start: its idle ticks start over.
        ("Updates", "recurrence-agent-other", 0),
    ],
    ids=("the_same_recurrence_renamed", "another_recurrence"),
)
def test_the_watchdog_counts_a_runs_idle_ticks_by_its_recurrence_id(
    staged: StagedUpdateWorkspace,
    later_name: str,
    later_recurrence_id: str,
    reminder_count: int,
) -> None:
    staged.write_state("run.json", _RUN_WITH_ID)
    staged.set_agents(
        [
            {
                **listed_agent("Updates", "WAITING", _LEAD_ID),
                "recurrence_id": _RUN_RECURRENCE_ID,
            }
        ]
    )
    staged.tick(_IN_WINDOW)
    staged.tick(_IN_WINDOW + 60)
    staged.write_state(
        "run.json",
        {
            **_RUN_WITH_ID,
            "chat_agent_name": later_name,
            "recurrence_id": later_recurrence_id,
        },
    )
    staged.set_agents(
        [
            {
                **listed_agent(later_name, "WAITING", _LEAD_ID),
                "recurrence_id": later_recurrence_id,
            }
        ]
    )

    staged.tick(_IN_WINDOW + 120)

    reminders = [
        call for call in staged.tool_calls("message_chat.py") if call[1:2] == ["-m"]
    ]
    assert len(reminders) == reminder_count


@pytest.mark.parametrize(
    ("process_agent_name", "process_recurrence_id", "is_held"),
    [
        # The run's lead, which a switch inside the run created under another name.
        ("my-updates", _RUN_RECURRENCE_ID, True),
        # Another recurrence's agent, under the name the run's record holds.
        ("Updates", "recurrence-agent-other", False),
        # An agent with no recurrence id under the record's name, which no process of the run's recurrence is beside:
        # the run's lead, as an older build's switch after a rollback leaves it.
        ("Updates", None, True),
    ],
    ids=(
        "its_lead_under_another_name",
        "another_recurrences_agent_under_its_name",
        "an_agent_with_no_id_under_its_name",
    ),
)
def test_a_run_with_a_recurrence_id_holds_the_processes_of_its_recurrence_and_no_others(
    staged: StagedUpdateWorkspace,
    process_agent_name: str,
    process_recurrence_id: str | None,
    is_held: bool,
) -> None:
    staged.write_state("run.json", _RUN_WITH_ID)
    staged.register_agent_process(
        _LEAD_PID,
        process_agent_name,
        is_worker=False,
        agent_id=_LEAD_ID,
        oom_score_adj=560,
        recurrence_id=process_recurrence_id,
    )

    staged.tick(_IN_WINDOW)

    assert staged.oom_score_adj(_LEAD_PID) == (90 if is_held else 560)
    assert (_HELD_AGENT_ID_KEY in staged.registry_entry(_LEAD_PID)) is is_held


def test_a_stuck_write_the_recorder_refuses_is_not_made_again_without_the_recurrence_id(
    staged: StagedUpdateWorkspace,
) -> None:
    """The recorder ships with the dispatcher and takes the argument, so no exit status, argparse's 2 included,
    makes the dispatcher write again without it: the close-out is left for the next tick, which names the record
    again."""
    staged.write_state("run.json", {**_RUN_WITH_ID, "worker_agent_name": _WORKER})
    staged.set_agents([listed_agent(_WORKER, "RUNNING")])
    staged.script_tool(
        ".agents/skills/update-self/scripts/update_self.py",
        [
            ScriptedToolAnswer(exit_code=2, stderr="no such record\n"),
            ScriptedToolAnswer(exit_code=1, stderr="broken\n"),
        ],
    )

    staged.tick(_IN_WINDOW)
    after_first_tick = staged.tool_calls("update_self.py")
    staged.tick(_IN_WINDOW + 60)

    recorded = staged.tool_calls("update_self.py")
    assert len(after_first_tick) == 1 and len(recorded) == 2
    assert [call[call.index("--recurrence-id") + 1] for call in recorded] == [
        _RUN_RECURRENCE_ID
    ] * 2
    assert ["stop", _WORKER] not in staged.recorded_calls()


_MARK = {
    "marked_chat": "Updates",
    "marked_recurrence_id": _RUN_RECURRENCE_ID,
    "marked_at": _WINDOW_OPENED + 60,
}


@pytest.mark.parametrize(
    ("schedule", "run", "is_gone", "action"),
    [
        # The marked recurrence's verdict retires the file, though its record started before the mark.
        (
            _schedule(**_MARK),
            {
                **_RUN_WITH_ID,
                "started_at": _WINDOW_OPENED - 99999,
                "verdict": "UPDATED",
            },
            _never_gone,
            ScheduleAction.REMOVE,
        ),
        # Another recurrence's verdict under the same name is not the marked run's, though it started after the mark.
        (
            _schedule(armed_at=_WINDOW_OPENED + 120, **_MARK),
            {
                **_RUN_WITH_ID,
                "recurrence_id": "recurrence-agent-other",
                "started_at": _WINDOW_OPENED + 90,
                "verdict": "UPDATED",
            },
            lambda: False,
            ScheduleAction.NOTE_WINDOW,
        ),
        # The marked recurrence recorded its start, whenever its record says that was: nothing to ask of its lead.
        (
            _schedule(**_MARK),
            {**_RUN_WITH_ID, "started_at": _WINDOW_OPENED - 30},
            _never_gone,
            ScheduleAction.NOTE_WINDOW,
        ),
        # Another recurrence's start is no start of the marked run's: its lead is asked after.
        (
            _schedule(**_MARK),
            {
                **_RUN_WITH_ID,
                "recurrence_id": "recurrence-agent-other",
                "started_at": _WINDOW_OPENED - 30,
            },
            lambda: True,
            ScheduleAction.DISPATCH,
        ),
    ],
    ids=(
        "marked_verdict_before_the_mark",
        "other_verdict_after_the_mark",
        "marked_start",
        "other_start",
    ),
)
def test_a_marked_recurrences_run_is_told_by_its_id_and_never_by_its_times(
    schedule: dict[str, Any],
    run: dict[str, Any],
    is_gone: Callable[[], bool],
    action: ScheduleAction,
) -> None:
    assert (
        dispatcher.decide_schedule_action(schedule, run, _IN_WINDOW, is_gone) is action
    )


def _write_recurrence_dispatch(staged: StagedUpdateWorkspace, chat_id: str) -> None:
    """The last dispatch as one that started the run's recurrence in the Updates chat two minutes ago."""
    staged.write_state(
        "last-dispatch.json",
        {
            "chat_agent_name": "Updates",
            "chat_id": chat_id,
            "recurrence_id": _RUN_RECURRENCE_ID,
            "started_by": "scheduled",
            "dispatched_at": _IN_WINDOW - 120,
        },
    )


@pytest.mark.parametrize(
    ("one", "other", "expected"),
    [
        ("recurrence-agent-a", "recurrence-agent-a", True),
        ("recurrence-agent-a", "recurrence-agent-b", False),
        ("recurrence-agent-a", "", None),
        ("", "recurrence-agent-b", None),
        ("", "", None),
    ],
    ids=(
        "the_same_id",
        "two_ids",
        "an_id_on_one_side",
        "an_id_on_the_other_side",
        "no_id",
    ),
)
def test_two_records_are_of_one_recurrence_by_their_ids_only_when_both_carry_one(
    one: str, other: str, expected: bool | None
) -> None:
    """Spec section 12.2: ids decide by equality when both sides carry one; a pair of which one side carries none
    is left to the caller's match by the chat's name."""
    assert dispatcher.is_same_recurrence(one, other) is expected


@pytest.mark.parametrize(
    ("run_recurrence_id", "run_started_at", "is_pending"),
    [
        (_RUN_RECURRENCE_ID, _IN_WINDOW - 600, False),
        ("recurrence-agent-other", _IN_WINDOW - 30, True),
    ],
    ids=(
        "its_own_record_from_before_the_dispatch",
        "another_recurrences_record_from_after_it",
    ),
)
def test_a_dispatched_recurrence_is_recorded_by_a_record_of_its_id_whatever_its_times(
    staged: StagedUpdateWorkspace,
    run_recurrence_id: str,
    run_started_at: float,
    is_pending: bool,
) -> None:
    _write_recurrence_dispatch(staged, _LEAD_ID)
    run = {
        "chat_agent_name": "Updates",
        "recurrence_id": run_recurrence_id,
        "started_at": run_started_at,
    }

    pending = dispatcher.pending_dispatched_chat(
        run, [_listed("Updates", "RUNNING", _RUN_RECURRENCE_ID)], _IN_WINDOW
    )

    assert (pending is not None) is is_pending


@pytest.mark.parametrize(
    ("agents", "is_pending"),
    [
        # The user switched the chat's provider right after the dispatch: its first agent is archived, stopped under
        # another name, and its successor is not listed yet.
        (
            [
                _listed(
                    "Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True
                )
            ],
            True,
        ),
        # The chat has moved on to another recurrence, whose agent has the chat's name.
        (
            [
                _listed(
                    "Updates-archived", "STOPPED", _RUN_RECURRENCE_ID, is_archived=True
                ),
                _listed("Updates", "RUNNING", "recurrence-agent-other"),
            ],
            False,
        ),
    ],
    ids=("successor_not_listed_yet", "chat_moved_on"),
)
def test_a_dispatched_recurrences_lead_is_found_by_its_id_and_never_by_the_chats_name_or_id(
    staged: StagedUpdateWorkspace, agents: list[dict[str, str]], is_pending: bool
) -> None:
    _write_recurrence_dispatch(staged, _UPDATES_CHAT_ID)

    pending = dispatcher.pending_dispatched_chat(None, agents, _IN_WINDOW)

    assert (pending is not None) is is_pending


@pytest.mark.parametrize(
    ("agents", "is_dispatched_again"),
    [
        # The marked recurrence's agent was archived, and the chat's live agent is another recurrence's.
        (
            [
                {
                    **listed_agent("Updates-archived", "STOPPED"),
                    "chat_id": _UPDATES_CHAT_ID,
                    "recurrence_id": _RUN_RECURRENCE_ID,
                    "archived_at": "1",
                },
                {
                    **listed_agent("Updates", "RUNNING"),
                    "chat_id": _UPDATES_CHAT_ID,
                    "recurrence_id": "recurrence-agent-other",
                },
            ],
            True,
        ),
        # The marked recurrence's agent is live under another name.
        (
            [
                {
                    **listed_agent("my-updates", "RUNNING"),
                    "recurrence_id": _RUN_RECURRENCE_ID,
                }
            ],
            False,
        ),
    ],
    ids=("archived", "renamed"),
)
def test_a_marked_recurrences_lead_is_the_agent_that_carries_its_id(
    staged: StagedUpdateWorkspace,
    agents: list[dict[str, str]],
    is_dispatched_again: bool,
) -> None:
    staged.write_state("schedule.json", _schedule(**_MARK))
    staged.set_agents(agents)

    staged.tick(_IN_WINDOW)

    assert (len(staged.recurrence_calls()) == 1) is is_dispatched_again


def test_a_marked_recurrence_whose_only_agent_is_archived_while_its_chat_switches_is_not_dispatched_again(
    staged: StagedUpdateWorkspace,
) -> None:
    """Its lead is not gone while the chat switches agents, however long ago the mark was made."""
    staged.write_state("schedule.json", _schedule(**_MARK))
    staged.set_agents(
        [
            {
                **listed_agent("Updates", "WAITING"),
                "chat_id": _UPDATES_CHAT_ID,
                "recurrence_id": _RUN_RECURRENCE_ID,
                "archived_at": "2026-10-20T10:00:00Z",
            }
        ]
    )

    staged.tick(_IN_WINDOW)

    assert staged.update_starts() == []


def test_a_marked_recurrence_its_chat_has_moved_on_from_is_gone_however_recent_the_mark(
    staged: StagedUpdateWorkspace,
) -> None:
    """A re-arm keeps the mark and lifts the wait before the next attempt, so the minute after it starts the run
    once the marked one is over: its chat runs another recurrence."""
    staged.write_state(
        "schedule.json",
        _schedule(**{**_MARK, "marked_at": _IN_WINDOW - 120}, next_attempt_at=None),
    )
    staged.set_agents(
        [
            {
                **listed_agent("Updates-archived", "STOPPED"),
                "chat_id": _UPDATES_CHAT_ID,
                "recurrence_id": _RUN_RECURRENCE_ID,
                "archived_at": "2026-10-20T10:00:00Z",
            },
            {
                **listed_agent("Updates", "WAITING"),
                "chat_id": _UPDATES_CHAT_ID,
                "recurrence_id": "recurrence-agent-other",
            },
        ]
    )

    staged.tick(_IN_WINDOW)

    assert len(staged.recurrence_calls()) == 1


def test_a_re_arm_that_lands_while_a_tick_works_keeps_the_recurrence_the_tick_marked(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule(armed_at=_IN_WINDOW - 1))

    dispatcher._save_schedule_marks(
        _schedule(**_MARK, window_seen_open_at=_WINDOW_OPENED)
    )

    saved = staged.read_state("schedule.json")
    assert saved is not None
    assert (saved["marked_chat"], saved["marked_recurrence_id"]) == (
        "Updates",
        _RUN_RECURRENCE_ID,
    )
    assert saved["armed_at"] == _IN_WINDOW - 1


def _request_ids(staged: StagedUpdateWorkspace) -> list[str]:
    return [call[call.index("--request-id") + 1] for call in staged.recurrence_calls()]


def test_a_scheduled_tick_starts_the_update_as_the_next_recurrence_of_the_updates_chat(
    staged: StagedUpdateWorkspace,
) -> None:
    """No interrupt, no account, and none of the labels that ask for a new chat's window: the chat app shows the
    chat at every recurrence, and a busy chat refuses rather than being interrupted."""
    staged.write_state("schedule.json", _schedule())

    staged.tick(_IN_WINDOW)

    calls = staged.recurrence_calls()
    assert len(calls) == 1
    attempt_id = _request_ids(staged)[0]
    assert calls[0][:-2] == [
        "--recurrence-key",
        "update",
        "--name",
        "Updates",
        "--template",
        "chat",
        "--label",
        f"update_dispatch_attempt={attempt_id}",
        "--request-id",
        attempt_id,
        "--message-file",
    ]
    assert attempt_id
    assert "- Target: minds-v0.9.0" in calls[0][-1]
    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert (schedule["marked_chat"], schedule["marked_recurrence_id"]) == (
        "Updates",
        STAGED_UPDATE_RECURRENCE_ID,
    )
    assert staged.chat_creates() == []


def test_a_started_recurrence_is_the_runs_dispatch_by_its_chat_and_recurrence_ids(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule())

    staged.tick(_IN_WINDOW)

    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None
    assert {
        key: dispatch[key]
        for key in (
            "chat_agent_name",
            "chat_id",
            "recurrence_id",
            "attempt_id",
        )
    } == {
        "chat_agent_name": "Updates",
        "chat_id": STAGED_UPDATE_RECURRENCE["chat_id"],
        "recurrence_id": STAGED_UPDATE_RECURRENCE_ID,
        "attempt_id": _request_ids(staged)[0],
    }
    # The attempt got its answer: the next dispatch mints a new one.
    assert staged.read_state("dispatch-attempt.json") is None


def test_a_busy_updates_chat_skips_the_window_under_its_own_reason_and_creates_nothing(
    staged: StagedUpdateWorkspace,
) -> None:
    """The user is talking in the Updates chat, and no update is in flight, so the skip has a reason of its own."""
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence(
        [recurrence_answer(reason="busy", detail="The chat is working.")]
    )

    staged.tick(_IN_WINDOW)

    schedule = staged.read_state("schedule.json")
    assert schedule is not None and schedule["pending_skip_reason"] == "CHAT_BUSY"
    assert len(staged.recurrence_calls()) == 1
    assert staged.chat_creates() == []


def test_a_converging_updates_chat_reads_as_an_update_in_flight(
    staged: StagedUpdateWorkspace,
) -> None:
    """A call or a switch is under way in the Updates chat, most likely the tick racing "Update now": the update is
    already on its way."""
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence(
        [recurrence_answer(reason="converging", detail="A call is in flight.")]
    )

    staged.tick(_IN_WINDOW)

    schedule = staged.read_state("schedule.json")
    assert (
        schedule is not None and schedule["pending_skip_reason"] == "UPDATE_IN_FLIGHT"
    )
    assert staged.chat_creates() == []


_TEMPLATE_ROOT = Path(__file__).resolve().parents[5]
# The chat app's own bounds on answering a recurrence call, each as (its file, its name): the messenger's retries while
# the chat app is not ready, the previous agent's stop, the next agent's create, and the wait for it to take the
# opening message.
_CHAT_APP_RECURRENCE_ANSWER_BOUNDS = (
    (
        "system/scripts/workspace_bare_scripts/message_chat.py",
        "NOT_READY_RETRY_WINDOW_SECONDS",
    ),
    ("system/apps/chat/imbue/chat/agent_manager.py", "DESTROY_TIMEOUT_SECONDS"),
    ("system/apps/chat/imbue/chat/chat_handoffs.py", "_CREATE_TIMEOUT_SECONDS"),
    ("system/apps/chat/imbue/chat/chat_recurrences.py", "OPENING_ACCEPTANCE_SECONDS"),
)


def _top_level_number(relative_path: str, name: str) -> float:
    """The number a file of the template assigns to ``name`` at its top level, read from its source.

    Read, not imported: this library is stdlib-only and its tests import nothing of the chat app. A name that is
    gone, or no longer a plain number, fails the test that reads it rather than letting it pass.
    """
    module = ast.parse((_TEMPLATE_ROOT / relative_path).read_text())
    for statement in module.body:
        if isinstance(statement, ast.Assign):
            targets, value = statement.targets, statement.value
        elif isinstance(statement, ast.AnnAssign):
            targets, value = [statement.target], statement.value
        else:
            continue
        if any(
            isinstance(target, ast.Name) and target.id == name for target in targets
        ):
            assert isinstance(value, ast.Constant) and isinstance(
                value.value, int | float
            ), f"{relative_path}: {name} is not a plain number"
            return float(value.value)
    raise AssertionError(f"{relative_path} assigns no {name} at its top level")


def test_a_recurrence_call_waits_longer_than_the_chat_app_can_take_to_answer_it(
    staged: StagedUpdateWorkspace, tmp_path: Path
) -> None:
    """A call cut off while the chat app is still on its way to ``started`` reads as an update that did not start."""
    bounds: list[float] = []

    def answer_started(
        argv: Sequence[str], timeout_seconds: float
    ) -> subprocess.CompletedProcess[str]:
        bounds.append(timeout_seconds)
        return subprocess.CompletedProcess(
            list(argv), 0, stdout=json.dumps(STAGED_UPDATE_RECURRENCE) + "\n", stderr=""
        )

    call = dispatcher.call_for_update_recurrence(
        uuid4().hex, str(tmp_path / "opening.md"), answer_started
    )

    assert call["answer"] == STAGED_UPDATE_RECURRENCE
    assert len(bounds) == 1
    assert bounds[0] > sum(
        _top_level_number(relative_path, name)
        for relative_path, name in _CHAT_APP_RECURRENCE_ANSWER_BOUNDS
    )


_NO_ANSWER = ScriptedToolAnswer(
    exit_code=1, stderr="The chat app gave the recurrence no answer: 503\n"
)
_CHAT_APP_GONE = ScriptedToolAnswer(
    exit_code=2, stderr="The chat app cannot take the recurrence: gone\n"
)
_BUSY = recurrence_answer(reason="busy", detail="The chat is working.")


def test_a_recurrence_that_got_no_answer_is_asked_again_under_the_same_id_and_one_that_got_an_answer_is_not(
    staged: StagedUpdateWorkspace,
) -> None:
    """A call that got no answer may have started the recurrence, and the same request id gets its answer."""
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([_NO_ANSWER, _BUSY, _BUSY])

    staged.tick(_IN_WINDOW)
    unanswered = staged.read_state("schedule.json")
    staged.tick(_IN_WINDOW + 60)
    staged.tick(_IN_WINDOW + 120)

    assert (
        unanswered is not None
        and unanswered["pending_skip_reason"] == "DISPATCH_FAILED"
    )
    first, repeat, after_answer = _request_ids(staged)
    assert repeat == first
    assert after_answer != repeat
    assert staged.chat_creates() == []


def test_an_unanswered_recurrence_is_never_adopted_by_its_label_nor_moved_to_a_chat_of_its_own_while_recent(
    staged: StagedUpdateWorkspace,
) -> None:
    """Its chat app may settle the call at its restart, so the agent carrying its label may be undone, and a chat of
    its own would double it."""
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([_NO_ANSWER, _CHAT_APP_GONE])
    staged.tick(_IN_WINDOW)
    attempt_id = _request_ids(staged)[0]
    staged.set_agents(
        [
            {
                **listed_agent("Updates", "RUNNING", _LEAD_ID),
                "update_dispatch_attempt": attempt_id,
            }
        ]
    )

    staged.tick(_IN_WINDOW + 60)
    staged.tick(_IN_WINDOW + 14 * 60)

    assert _request_ids(staged) == [attempt_id] * 3
    assert staged.chat_creates() == []
    assert staged.read_state("last-dispatch.json") is None


def _refresh_schedule_ceiling(staged: StagedUpdateWorkspace, ceiling: str) -> None:
    """A client's refresh of the armed schedule to a newer release, which keeps its arm."""
    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    staged.write_state("schedule.json", {**schedule, "ceiling": ceiling})


def test_an_unanswered_recurrence_is_repeated_as_it_was_whatever_the_target_has_become_until_it_is_too_old(
    staged: StagedUpdateWorkspace,
) -> None:
    """The chat app may still settle the unanswered call when it comes back, so it is asked again under its own id
    with its own message, and no update starts beside it in a chat of its own, until that attempt is too old to
    repeat."""
    staged.write_state("schedule.json", _schedule(ceiling="minds-v0.8.0"))
    staged.script_update_recurrence([_NO_ANSWER, _CHAT_APP_GONE])
    staged.tick(_IN_WINDOW)
    _refresh_schedule_ceiling(staged, "minds-v0.9.0")

    staged.tick(_IN_WINDOW + 60)
    staged.tick(_IN_WINDOW + 5 * 60)

    first_id = _request_ids(staged)[0]
    first_message = staged.recurrence_calls()[0][-1]
    assert "- Target: minds-v0.8.0" in first_message
    assert _request_ids(staged) == [first_id] * 3
    assert [call[-1] for call in staged.recurrence_calls()] == [first_message] * 3
    assert staged.chat_creates() == []
    schedule = staged.read_state("schedule.json")
    assert schedule is not None and schedule["pending_skip_reason"] == "DISPATCH_FAILED"

    staged.tick(_IN_WINDOW + 16 * 60)

    assert _request_ids(staged)[3] != first_id
    creates = staged.chat_creates()
    assert len(creates) == 1 and "- Target: minds-v0.9.0" in creates[0][-1]


def test_a_repeated_recurrence_that_starts_is_recorded_as_the_dispatch_of_its_own_target(
    staged: StagedUpdateWorkspace,
) -> None:
    """The run it started installs the release its message names, not the one the schedule names now."""
    staged.write_state("schedule.json", _schedule(ceiling="minds-v0.8.0"))
    staged.script_update_recurrence(
        [_NO_ANSWER, recurrence_answer(**STAGED_UPDATE_RECURRENCE)]
    )
    staged.tick(_IN_WINDOW)
    _refresh_schedule_ceiling(staged, "minds-v0.9.0")

    staged.tick(_IN_WINDOW + 60)

    first, repeat = _request_ids(staged)
    assert repeat == first
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None
    assert (dispatch["target_ref"], dispatch["ceiling"]) == (
        "minds-v0.8.0",
        "minds-v0.8.0",
    )


def test_once_a_repeated_recurrence_is_answered_the_next_dispatch_is_for_the_new_target(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", _schedule(ceiling="minds-v0.8.0"))
    staged.script_update_recurrence(
        [_NO_ANSWER, _BUSY, recurrence_answer(**STAGED_UPDATE_RECURRENCE)]
    )
    staged.tick(_IN_WINDOW)
    _refresh_schedule_ceiling(staged, "minds-v0.9.0")

    staged.tick(_IN_WINDOW + 60)
    staged.tick(_IN_WINDOW + 120)

    first, repeat, after_answer = _request_ids(staged)
    assert repeat == first and after_answer != first
    targets = [
        call[-1].split("- Target: ")[1].split("\n")[0]
        for call in staged.recurrence_calls()
    ]
    assert targets == ["minds-v0.8.0", "minds-v0.8.0", "minds-v0.9.0"]
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None and dispatch["target_ref"] == "minds-v0.9.0"


def test_a_repeated_attempt_is_recorded_as_started_by_whoever_started_it_with_the_version_they_named(
    staged: StagedUpdateWorkspace,
) -> None:
    """A start's target and how it was started travel in its attempt and its dispatch, so no start is told from
    another by a time: a tick that repeats an unanswered "Update now" records that start, not a scheduled one."""
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence(
        [_NO_ANSWER, recurrence_answer(**STAGED_UPDATE_RECURRENCE)]
    )
    control.start_update(
        ceiling="minds-v0.9.0",
        override_ref="minds-v0.8.7",
        is_backup_configured=True,
        now=_IN_WINDOW,
        live_cron_dir=str(staged.live_cron_dir),
        proc_root=str(staged.proc_root),
        agent_environment=AgentEnvironment(),
        read_agents=staged.read_listed_agents,
        run_in_background=run_in_place,
        clock=lambda: _IN_WINDOW,
        fetch_channel_file=RecordingFeed(None),
    )

    staged.tick(_IN_WINDOW + 60)

    first, repeat = _request_ids(staged)
    assert repeat == first
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None
    assert (
        dispatch["started_by"],
        dispatch["target_ref"],
        dispatch["override_ref"],
    ) == ("immediate", "minds-v0.8.7", "minds-v0.8.7")


def test_a_repeat_refused_as_a_room_gives_the_update_a_chat_of_its_own_for_the_current_target(
    staged: StagedUpdateWorkspace,
) -> None:
    """A refusal is an answer, and nothing started: the update is today's, in a chat of its own."""
    staged.write_state("schedule.json", _schedule(ceiling="minds-v0.8.0"))
    staged.script_update_recurrence([_NO_ANSWER, UPDATES_CHAT_IS_A_ROOM])
    staged.tick(_IN_WINDOW)
    _refresh_schedule_ceiling(staged, "minds-v0.9.0")

    staged.tick(_IN_WINDOW + 60)

    first, repeat = _request_ids(staged)
    assert repeat == first
    creates = staged.chat_creates()
    assert len(creates) == 1 and "- Target: minds-v0.9.0" in creates[0][-1]
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None and dispatch["target_ref"] == "minds-v0.9.0"


_CONVERGING = recurrence_answer(reason="converging", detail="A call is in flight.")


def test_a_repeat_refused_as_converging_stays_unanswered_and_is_repeated_until_it_is_answered(
    staged: StagedUpdateWorkspace,
) -> None:
    """The refusal does not say whether the attempt itself started the update, so the attempt keeps its standing, as
    after a repeat that got no answer, and an update it starts is recorded under the release it aimed at."""
    staged.write_state("schedule.json", _schedule(ceiling="minds-v0.8.0"))
    staged.script_update_recurrence(
        [_NO_ANSWER, _CONVERGING, recurrence_answer(**STAGED_UPDATE_RECURRENCE)]
    )
    staged.tick(_IN_WINDOW)
    _refresh_schedule_ceiling(staged, "minds-v0.9.0")

    staged.tick(_IN_WINDOW + 60)
    refused = staged.read_state("schedule.json")
    staged.tick(_IN_WINDOW + 120)

    assert _request_ids(staged) == [_request_ids(staged)[0]] * 3
    assert refused is not None and refused["pending_skip_reason"] == "DISPATCH_FAILED"
    dispatch = staged.read_state("last-dispatch.json")
    assert dispatch is not None and dispatch["target_ref"] == "minds-v0.8.0"
    assert staged.chat_creates() == []


def test_a_first_send_refused_as_converging_is_an_update_already_starting_and_its_attempt_ends(
    staged: StagedUpdateWorkspace,
) -> None:
    """Nothing this dispatcher sent before can have started the update that is on its way, so the next dispatch
    mints a new attempt."""
    staged.write_state("schedule.json", _schedule())
    staged.script_update_recurrence([_CONVERGING, _BUSY])

    staged.tick(_IN_WINDOW)
    refused = staged.read_state("schedule.json")
    staged.tick(_IN_WINDOW + 60)

    assert refused is not None and refused["pending_skip_reason"] == "UPDATE_IN_FLIGHT"
    first, after_refusal = _request_ids(staged)
    assert after_refusal != first

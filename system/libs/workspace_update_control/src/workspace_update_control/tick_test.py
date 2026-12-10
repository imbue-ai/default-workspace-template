"""The dispatcher's minute as a program: run in this process, by its entry file, and as the cron line runs it."""

import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from workspace_update_control import control, tick
from workspace_update_control.protocol import TICK_GATE_STAMP_PATH
from workspace_update_control.testing import (
    STAGED_CREATED_CHAT,
    StagedUpdateWorkspace,
    armed_schedule,
    listed_agent,
    update_settings_document,
)
from workspace_update_control.tick_gate import TickGateStamp

_LIBRARY_SOURCE = Path(__file__).resolve().parents[1]
_ENTRY_FILE = (
    Path(__file__).resolve().parents[5]
    / "system"
    / "scripts"
    / "update_dispatcher_tick.py"
)
_CRON_ENTRY_FILE = _ENTRY_FILE.with_name("install_update_dispatcher_cron.py")
_GATE_ENTRY_FILE = _ENTRY_FILE.with_name("update_dispatcher_tick_gate.py")
_LEAD = STAGED_CREATED_CHAT["name"]
_ALL_DAY = {"window_start_minute_utc": 0, "window_length_minutes": 24 * 60}


def _stage_a_run_whose_lead_stopped(staged: StagedUpdateWorkspace) -> str:
    """A run with no verdict whose lead the watchdog brings back at any time of day; the lead's id."""
    lead_id = f"agent-{uuid4().hex}"
    staged.write_state("run.json", {"chat_agent_name": _LEAD, "started_at": 1.0})
    staged.set_agents([listed_agent(_LEAD, "STOPPED", lead_id)])
    return lead_id


def _revivals(staged: StagedUpdateWorkspace) -> list[list[str]]:
    return [
        call
        for call in staged.tool_calls("message_chat.py")
        if call[:1] != ["--create"]
    ]


def test_the_tick_runs_one_minute_of_the_dispatcher_at_the_time_it_is_run(
    staged: StagedUpdateWorkspace,
) -> None:
    """A window that is open all day is open whenever the test runs, so the minute dispatches."""
    staged.write_state("schedule.json", {**armed_schedule(1.0), **_ALL_DAY})
    before = time.time()

    tick.main()

    assert len(staged.chat_creates()) == 1
    schedule = staged.read_state("schedule.json")
    assert schedule is not None
    assert schedule["marked_chat"] == _LEAD
    assert before <= schedule["marked_at"] <= time.time()


def test_the_tick_runs_the_workspaces_own_arming_which_reads_its_channel_off_the_feed(
    staged: StagedUpdateWorkspace, local_feed: str
) -> None:
    # Arming off, so the minute reads the channel and writes no cron line of this machine's.
    staged.write_state(
        "settings.json",
        update_settings_document(
            feed_base_url=local_feed, is_auto_update_enabled=False
        ),
    )

    tick.main()

    channel_version = staged.read_state("channel-version.json")
    assert channel_version is not None
    assert channel_version["template_ref"] == "minds-v0.10.5"
    assert staged.read_state("schedule.json") is None


def test_the_tick_starts_no_update_a_schedule_armed_for_a_channel_the_workspace_left_stands_for(
    staged: StagedUpdateWorkspace, local_feed: str
) -> None:
    """The window is open all day, so the dispatcher's minute would start the schedule if it still stood."""
    left = {"channel": "stable", "feed_base_url": local_feed}
    staged.write_state(
        "channel-version.json",
        {
            **left,
            "template_ref": "minds-v0.10.5",
            "read_at": 1.0,
            "checked_at": 1.0,
            "error": "",
        },
    )
    staged.write_state(
        "schedule.json",
        {
            **armed_schedule(1.0, ceiling="minds-v0.10.5", is_auto_armed=True),
            **_ALL_DAY,
        },
    )
    staged.write_state(
        "schedule-origin.json", {"armed_at": 1.0, "is_ceiling_followed": True}
    )
    # The owner moves the workspace to a channel the feed publishes no file for.
    staged.write_state(
        "settings.json",
        update_settings_document(channel="beta", feed_base_url=local_feed),
    )

    tick.main()

    assert staged.chat_creates() == []
    assert staged.read_state("schedule.json") is None
    assert staged.read_state("schedule-origin.json") is None


def test_the_entry_file_runs_the_tick_with_no_venv_in_the_workspace_it_is_run_from(
    staged: StagedUpdateWorkspace,
) -> None:
    lead_id = _stage_a_run_whose_lead_stopped(staged)

    completed = subprocess.run(
        [sys.executable, "-S", "-s", str(_ENTRY_FILE)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=staged.root,
    )

    assert completed.returncode == 0, completed.stderr
    revivals = _revivals(staged)
    assert [revival[:2] for revival in revivals] == [[lead_id, "-m"]]
    assert "Restarts so far: 1." in revivals[0][2]


def _cron_command(staged: StagedUpdateWorkspace) -> str:
    """The command of the dispatcher's cron line, for a workspace that holds the gate, the tick and its library."""
    for entry_file in (_ENTRY_FILE, _GATE_ENTRY_FILE):
        shutil.copy(entry_file, staged.root / "system" / "scripts" / entry_file.name)
    library = staged.root / "system" / "libs" / "workspace_update_control"
    library.mkdir(parents=True)
    (library / "src").symlink_to(_LIBRARY_SOURCE, target_is_directory=True)
    assert control.install_cron_entry(str(staged.live_cron_dir)) is True
    schedule_line = (
        (staged.live_cron_dir / "update-self-dispatch").read_text().splitlines()[1]
    )
    fields = schedule_line.split(maxsplit=6)
    assert fields[:6] == [*["*"] * 5, "root"]
    return fields[6]


def _run_as_cron(command: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    # cron hands the command to /bin/sh, from a working directory of its own.
    return subprocess.run(
        ["sh", "-c", command],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=cwd,
    )


def test_the_cron_line_runs_the_tick_from_the_workspace_root_and_keeps_its_output_in_the_log(
    staged: StagedUpdateWorkspace, tmp_path: Path
) -> None:
    """Cron runs the line's command with no working directory of the workspace's: the line changes to its root."""
    command = _cron_command(staged)
    lead_id = _stage_a_run_whose_lead_stopped(staged)

    completed = _run_as_cron(command, tmp_path)

    log_lines = staged.dispatcher_log_lines()
    assert completed.returncode == 0, log_lines
    assert [revival[:2] for revival in _revivals(staged)] == [[lead_id, "-m"]]
    assert any(
        line.endswith(f"restarted stopped lead {_LEAD} (restart 1)")
        for line in log_lines
    )


def test_the_cron_line_skips_the_tick_the_gate_finds_nothing_for_and_runs_it_once_a_client_writes(
    staged: StagedUpdateWorkspace, tmp_path: Path
) -> None:
    """The stamp claims a quiet workspace although a run's lead has stopped, so only the tick's starting would
    bring the lead back."""
    command = _cron_command(staged)
    lead_id = _stage_a_run_whose_lead_stopped(staged)
    # Made by the first tick's output; the line's appends to it change nothing the gate reads.
    staged.state_path("dispatcher.log").touch()
    now = time.time()
    staged.stamp_tick_gate(ticked_at=now, due_at=now + 60 * 60)

    assert _run_as_cron(command, tmp_path).returncode == 0
    assert _revivals(staged) == []

    staged.write_state("dismissals.json", {"note_run_started_at": 1.0})
    assert _run_as_cron(command, tmp_path).returncode == 0

    assert [revival[:2] for revival in _revivals(staged)] == [[lead_id, "-m"]]


def _stamp_of_a_tick(staged: StagedUpdateWorkspace) -> TickGateStamp:
    """Run one tick in this process; the stamp it leaves."""
    tick.main()
    stamp = staged.read_tick_gate_stamp()
    assert stamp is not None
    return stamp


def test_the_tick_stamps_the_next_minute_for_a_run_it_watches(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_a_run_whose_lead_stopped(staged)
    before = time.time()

    ticked_at, due_at, _ = _stamp_of_a_tick(staged)

    assert before <= ticked_at == due_at <= time.time()


def test_a_tick_in_a_workspace_with_no_update_state_stamps_the_gates_longest_hold(
    staged: StagedUpdateWorkspace,
) -> None:
    before = time.time()

    ticked_at, due_at, snapshot_lines = _stamp_of_a_tick(staged)

    assert snapshot_lines == ""
    assert due_at == ticked_at + tick.MAX_GATED_SECONDS
    assert before <= ticked_at <= time.time()


def test_a_tick_that_finds_update_state_written_moments_before_stamps_the_next_minute(
    staged: StagedUpdateWorkspace,
) -> None:
    """File times may not show a write in the same few milliseconds as the snapshot, so the next minute looks."""
    staged.write_state("dismissals.json", {})

    ticked_at, due_at, _ = _stamp_of_a_tick(staged)

    assert due_at == ticked_at


def test_a_tick_that_cannot_read_what_the_gate_watches_still_works_and_leaves_no_stamp(
    staged: StagedUpdateWorkspace,
) -> None:
    lead_id = _stage_a_run_whose_lead_stopped(staged)
    staged.agent_pids_dir.parent.mkdir(parents=True, exist_ok=True)
    staged.agent_pids_dir.write_text("not a directory")

    tick.main()

    assert [revival[:2] for revival in _revivals(staged)] == [[lead_id, "-m"]]
    assert staged.read_tick_gate_stamp() is None
    assert any(
        "could not read what the tick gate watches" in line
        for line in staged.dispatcher_log_lines()
    )


def test_a_tick_that_cannot_remove_the_gates_stamp_still_works_and_writes_no_stamp(
    staged: StagedUpdateWorkspace,
) -> None:
    lead_id = _stage_a_run_whose_lead_stopped(staged)
    stamp_path = staged.root / TICK_GATE_STAMP_PATH
    stamp_path.mkdir(parents=True)

    tick.main()

    assert [revival[:2] for revival in _revivals(staged)] == [[lead_id, "-m"]]
    assert stamp_path.is_dir()
    assert any(
        "could not remove the tick gate's stamp" in line
        for line in staged.dispatcher_log_lines()
    )


def test_the_boots_entry_file_writes_the_one_cron_line_the_update_routes_write(
    staged: StagedUpdateWorkspace,
) -> None:
    """A workspace no client has asked anything of gets the dispatcher's line at boot, with no venv."""
    completed = subprocess.run(
        [sys.executable, "-S", "-s", str(_CRON_ENTRY_FILE), str(staged.live_cron_dir)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=staged.root,
    )

    assert completed.returncode == 0, completed.stderr
    line = control.cron_line(str(staged.root.resolve()))
    assert [path.name for path in staged.live_cron_dir.iterdir()] == [
        "update-self-dispatch"
    ]
    assert (staged.live_cron_dir / "update-self-dispatch").read_text() == line
    durable = staged.root / "data" / ".state" / "cron.d" / "update-self-dispatch"
    assert durable.read_text() == line

    # A client that arms afterwards writes the same line under the same name: there is still one.
    assert control.install_cron_entry(str(staged.live_cron_dir)) is True
    assert [path.name for path in staged.live_cron_dir.iterdir()] == [
        "update-self-dispatch"
    ]
    assert (staged.live_cron_dir / "update-self-dispatch").read_text() == line


def test_writing_the_cron_line_in_a_workspace_with_no_cron_says_so_by_its_exit_status(
    staged: StagedUpdateWorkspace,
) -> None:
    assert tick.install_cron_line(str(staged.root / "no-such-cron-directory")) == 1
    assert not (staged.root / "data").exists()

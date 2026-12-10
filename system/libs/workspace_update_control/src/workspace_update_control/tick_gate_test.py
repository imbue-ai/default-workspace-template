"""The gate cron runs ahead of the dispatcher's minute, run as cron runs it: its entry file, from the workspace root."""

import os
import subprocess
import sys
import time
from pathlib import Path

from workspace_update_control.protocol import TICK_GATE_STAMP_PATH
from workspace_update_control.testing import (
    StagedUpdateWorkspace,
    armed_schedule,
    update_settings_document,
)
from workspace_update_control.tick_gate import (
    NOTHING_TO_DO_EXIT_CODE,
    is_settled,
    snapshot_watched,
)

_GATE_ENTRY_FILE = (
    Path(__file__).resolve().parents[5]
    / "system"
    / "scripts"
    / "update_dispatcher_tick_gate.py"
)
_HOUR = 60 * 60


def _gate(staged: StagedUpdateWorkspace) -> int:
    # Cron runs it with the workspace's system python3; -I keeps this interpreter to the standard library too.
    return subprocess.run(
        [sys.executable, "-I", str(_GATE_ENTRY_FILE)],
        capture_output=True,
        check=False,
        timeout=60,
        cwd=staged.root,
    ).returncode


def _stage_a_quiet_workspace(staged: StagedUpdateWorkspace) -> None:
    """Update settings, a channel read, and an agent in the registry, with a stamp that puts the next minute an
    hour away."""
    staged.write_state("settings.json", update_settings_document())
    staged.write_state("channel-version.json", {"template_ref": "minds-v0.10.0"})
    staged.register_agent_process(
        4242, "chat-agent", is_worker=False, agent_id=None, oom_score_adj=560
    )
    now = time.time()
    staged.stamp_tick_gate(ticked_at=now, due_at=now + _HOUR)


def test_a_workspace_no_tick_has_stamped_runs_the_tick(
    staged: StagedUpdateWorkspace,
) -> None:
    assert _gate(staged) == 0


def test_a_workspace_that_stands_as_the_stamp_found_it_has_nothing_to_tick(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_a_quiet_workspace(staged)

    assert _gate(staged) == NOTHING_TO_DO_EXIT_CODE


def test_a_workspace_with_no_update_state_at_all_has_nothing_to_tick_until_some_appears(
    staged: StagedUpdateWorkspace,
) -> None:
    now = time.time()
    staged.stamp_tick_gate(ticked_at=now, due_at=now + _HOUR)
    assert _gate(staged) == NOTHING_TO_DO_EXIT_CODE

    staged.write_state("settings.json", update_settings_document())

    assert _gate(staged) == 0


def test_the_tick_runs_in_the_minute_that_holds_its_due_time(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_a_quiet_workspace(staged)
    now = time.time()

    staged.stamp_tick_gate(ticked_at=now, due_at=now + 30)
    assert _gate(staged) == 0

    staged.stamp_tick_gate(ticked_at=now - _HOUR, due_at=now - 1)
    assert _gate(staged) == 0


def test_a_clock_that_went_back_runs_the_tick(staged: StagedUpdateWorkspace) -> None:
    _stage_a_quiet_workspace(staged)
    now = time.time()

    staged.stamp_tick_gate(ticked_at=now + _HOUR, due_at=now + 2 * _HOUR)

    assert _gate(staged) == 0


def test_a_schedule_a_client_arms_is_seen_in_the_next_minute(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_a_quiet_workspace(staged)

    staged.write_state("schedule.json", armed_schedule(time.time()))

    assert _gate(staged) == 0


def test_a_cancelled_schedule_is_seen_in_the_next_minute(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("schedule.json", armed_schedule(1.0))
    _stage_a_quiet_workspace(staged)

    staged.state_path("schedule.json").unlink()

    assert _gate(staged) == 0


def test_settings_a_client_rewrites_are_seen_in_the_next_minute(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_a_quiet_workspace(staged)

    staged.write_state(
        "settings.json", update_settings_document(is_auto_update_enabled=False)
    )

    assert _gate(staged) == 0


def test_a_line_in_the_dispatchers_log_runs_the_tick_again(
    staged: StagedUpdateWorkspace,
) -> None:
    """What the last tick logged, a failure among it, is followed by another minute."""
    _stage_a_quiet_workspace(staged)

    with staged.state_path("dispatcher.log").open("a") as log:
        log.write("could not set pid 4242's oom_score_adj to 560: Permission denied\n")

    assert _gate(staged) == 0


def test_an_agent_that_registers_runs_the_tick(staged: StagedUpdateWorkspace) -> None:
    _stage_a_quiet_workspace(staged)

    staged.register_agent_process(
        4343, "update-lead", is_worker=False, agent_id=None, oom_score_adj=560
    )

    assert _gate(staged) == 0


def test_an_agent_whose_entry_is_removed_runs_the_tick(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_a_quiet_workspace(staged)

    (staged.agent_pids_dir / "4242.json").unlink()

    assert _gate(staged) == 0


def test_a_stamp_the_gate_cannot_read_runs_the_tick(
    staged: StagedUpdateWorkspace,
) -> None:
    _stage_a_quiet_workspace(staged)

    (staged.root / TICK_GATE_STAMP_PATH).write_text("later\n")
    assert _gate(staged) == 0

    (staged.root / TICK_GATE_STAMP_PATH).write_bytes(b"\xff\xfe\n")
    assert _gate(staged) != NOTHING_TO_DO_EXIT_CODE


def test_a_snapshot_with_a_change_too_recent_for_file_times_to_show_is_not_settled(
    staged: StagedUpdateWorkspace,
) -> None:
    staged.write_state("settings.json", update_settings_document())
    written_at = os.stat(staged.state_path("settings.json")).st_ctime
    snapshot = snapshot_watched()

    assert is_settled(snapshot, written_at) is False
    assert is_settled(snapshot, written_at + 1) is False
    assert is_settled(snapshot, written_at + 3) is True

import json
import os
import subprocess
import sys
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from imbue.imbue_common.model_update import to_update
from routines.data_types import CurrentRun
from routines.data_types import LoadedRoutine
from routines.data_types import UpdatePause
from routines.data_types import UpdateRunIdentity
from routines.definitions import FileDefinitionStore
from routines.mock_clock_test import FakeClock
from routines.mock_repository_test import RecordingRepository
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.primitives import RunId
from routines.primitives import RunTrigger
from routines.runner import NEXT_DUE_CEILING
from routines.runner import Runner
from routines.state import FileStateStore
from routines.testing import make_user_app
from routines.testing import write_app_definition
from tick_gate import NEXT_DUE_CEILING as GATE_NEXT_DUE_CEILING
from tick_gate import NOTHING_TO_DO_EXIT_CODE
from tick_gate import is_tick_needed

_GATE = Path(__file__).parent / "tick_gate.py"
_DIGEST = RoutineId("digest")


@pytest.fixture
def zone_file(tmp_path: Path) -> Path:
    path = tmp_path / "localtime"
    path.write_text("UTC\n")
    _set_back(path)
    return path


def _set_back(path: Path) -> None:
    """Date the file a minute back, as if it was written before the last tick."""
    written_ns = path.stat().st_mtime_ns - 60 * 1_000_000_000
    os.utime(path, ns=(written_ns, written_ns))


def _changed_after_the_tick(paths: RoutinesPaths, path: Path) -> None:
    """Date a file the test just changed a second after the tick's record, so it reads as later on any filesystem."""
    changed_ns = paths.next_due_path.stat().st_mtime_ns + 1_000_000_000
    os.utime(path, ns=(changed_ns, changed_ns), follow_symlinks=False)


def _is_needed(paths: RoutinesPaths, clock: FakeClock, zone_file: Path) -> bool:
    return is_tick_needed(str(paths.repo_root), clock.now(), zone_paths=(str(zone_file),))


def _definition_text(enabled_line: str, every: str = "1d") -> str:
    return f'title = "Digest"\nwhat = "Sends the digest."\nevery = "{every}"\ncommand = ["true"]\n{enabled_line}\n'


def _define(paths: RoutinesPaths, enabled_line: str, every: str = "1d") -> None:
    paths.definitions_dir.mkdir(parents=True, exist_ok=True)
    (paths.definitions_dir / f"{_DIGEST}.toml").write_text(_definition_text(enabled_line, every))


def _succeeded(states: FileStateStore, at: datetime) -> None:
    states.update(
        _DIGEST,
        lambda state: state.model_copy_update(
            to_update(state.field_ref().last_started_at, at), to_update(state.field_ref().last_succeeded_at, at)
        ),
    )


def test_the_tick_runs_until_a_tick_has_recorded_when_it_next_has_work(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    assert _is_needed(paths, clock, zone_file)

    runner.tick()

    assert not _is_needed(paths, clock, zone_file)


def test_with_no_routine_on_the_tick_runs_again_after_the_ceiling(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    _define(paths, "enabled = false")
    runner.tick()

    clock.advance(NEXT_DUE_CEILING - timedelta(seconds=1))
    assert not _is_needed(paths, clock, zone_file)
    clock.advance(timedelta(seconds=1))
    assert _is_needed(paths, clock, zone_file)


def test_a_clock_set_back_past_the_ceiling_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    runner.tick()

    clock.advance(-timedelta(minutes=1))

    assert _is_needed(paths, clock, zone_file)


def test_a_routine_on_needs_the_tick_from_its_due_moment(
    runner: Runner, paths: RoutinesPaths, states: FileStateStore, clock: FakeClock, zone_file: Path
) -> None:
    _define(paths, "", every="1h")
    _succeeded(states, clock.now() - timedelta(minutes=55))
    runner.tick()
    _set_back(paths.state_path(_DIGEST))

    clock.advance(timedelta(minutes=4))
    assert not _is_needed(paths, clock, zone_file)
    clock.advance(timedelta(minutes=1))
    assert _is_needed(paths, clock, zone_file)


def test_a_definition_changed_after_the_tick_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    _define(paths, "enabled = false")
    runner.tick()
    assert not _is_needed(paths, clock, zone_file)

    _define(paths, "")
    _changed_after_the_tick(paths, paths.definitions_dir / f"{_DIGEST}.toml")

    assert _is_needed(paths, clock, zone_file)


class _DefinitionStoreChangedOnceListed(FileDefinitionStore):
    """Writes a definition as soon as the tick has listed them, as a user adding a routine mid-tick does."""

    def list_routines(self) -> list[LoadedRoutine]:
        listed = super().list_routines()
        _define(self.paths, "")
        path = self.paths.definitions_dir / f"{_DIGEST}.toml"
        # A filesystem may date the write the same as the tick's start.
        changed_ns = path.stat().st_mtime_ns + 1_000
        os.utime(path, ns=(changed_ns, changed_ns))
        return listed


def test_a_definition_changed_during_the_tick_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, repository: RecordingRepository, clock: FakeClock, zone_file: Path
) -> None:
    definitions = _DefinitionStoreChangedOnceListed(paths=paths, repository=repository)

    runner.model_copy_update(to_update(runner.field_ref().definitions, definitions)).tick()

    assert _is_needed(paths, clock, zone_file)


def test_a_switch_changed_after_the_tick_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, states: FileStateStore, clock: FakeClock, zone_file: Path
) -> None:
    _define(paths, "enabled = false")
    runner.tick()

    states.update(_DIGEST, lambda state: state.model_copy_update(to_update(state.field_ref().is_enabled, True)))
    _changed_after_the_tick(paths, paths.state_path(_DIGEST))

    assert _is_needed(paths, clock, zone_file)


def test_a_routine_an_app_brings_after_the_tick_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    app_package = make_user_app(paths, "inbox")
    runner.tick()
    assert not _is_needed(paths, clock, zone_file)

    written = write_app_definition(paths, app_package, _DIGEST, _definition_text(""))
    _changed_after_the_tick(paths, written)

    assert _is_needed(paths, clock, zone_file)


def test_a_definition_deleted_after_the_tick_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    _define(paths, "")
    runner.tick()

    (paths.definitions_dir / f"{_DIGEST}.toml").unlink()
    _changed_after_the_tick(paths, paths.definitions_dir)

    assert _is_needed(paths, clock, zone_file)


def test_a_zone_changed_after_the_tick_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    runner.tick()

    zone_file.write_text("America/New_York\n")
    _changed_after_the_tick(paths, zone_file)

    assert _is_needed(paths, clock, zone_file)


def test_a_run_in_flight_needs_the_tick_every_minute_even_for_a_routine_that_is_off(
    runner: Runner, paths: RoutinesPaths, states: FileStateStore, clock: FakeClock, zone_file: Path
) -> None:
    # The tick closes off a run whose process died, manual runs of switched-off routines included.
    _define(paths, "enabled = false")
    current = CurrentRun(run_id=RunId.generate(), pid=os.getpid(), trigger=RunTrigger.MANUAL, started_at=clock.now())
    states.update(_DIGEST, lambda state: state.model_copy_update(to_update(state.field_ref().current_run, current)))
    runner.tick()
    _set_back(paths.state_path(_DIGEST))

    assert _is_needed(paths, clock, zone_file)


def test_the_tick_runs_until_the_house_has_been_kept_today(
    runner: Runner, paths: RoutinesPaths, clock: FakeClock, zone_file: Path
) -> None:
    runner.tick()
    assert not _is_needed(paths, clock, zone_file)

    paths.housekeeping_path.write_text(json.dumps({"date": "2000-01-01"}) + "\n")
    _set_back(paths.housekeeping_path)

    assert _is_needed(paths, clock, zone_file)


def test_an_update_pause_on_file_needs_the_tick(
    runner: Runner, paths: RoutinesPaths, states: FileStateStore, clock: FakeClock, zone_file: Path
) -> None:
    # The tick lifts a pause whose update run is no longer under way.
    runner.tick()
    update_run = UpdateRunIdentity(chat_agent_name="update-lead", started_at=clock.now().timestamp())
    states.write_update_pause(UpdatePause(paused_at=clock.now(), update_run=update_run))

    assert _is_needed(paths, clock, zone_file)


def _write_house_and_record(paths: RoutinesPaths, next_due: str) -> None:
    today = datetime.now(timezone.utc)
    paths.state_dir.mkdir(parents=True, exist_ok=True)
    paths.housekeeping_path.write_text(json.dumps({"date": today.strftime("%Y-%m-%d")}) + "\n")
    _set_back(paths.housekeeping_path)
    paths.next_due_path.write_text(json.dumps({"next_due": next_due}) + "\n")


def _run_gate(paths: RoutinesPaths) -> subprocess.CompletedProcess[str]:
    # -S drops the venv's site-packages, so only the standard library imports, as under cron's system python3.
    return subprocess.run(
        [sys.executable, "-I", "-S", str(_GATE), str(paths.repo_root)], capture_output=True, text=True
    )


def test_the_gate_exits_with_nothing_to_do_on_the_standard_library_alone(paths: RoutinesPaths) -> None:
    _write_house_and_record(paths, (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())

    assert _run_gate(paths).returncode == NOTHING_TO_DO_EXIT_CODE


@pytest.mark.parametrize("next_due", ["not a moment", "2026-12-16T10:00:00"])
def test_a_record_the_gate_cannot_read_runs_the_tick(paths: RoutinesPaths, next_due: str) -> None:
    _write_house_and_record(paths, next_due)

    result = _run_gate(paths)

    assert result.returncode == 0
    assert "could not be read" in result.stderr
    assert "Traceback" not in result.stderr


def test_the_gate_trusts_a_record_as_far_ahead_as_the_runner_writes_one() -> None:
    assert GATE_NEXT_DUE_CEILING == NEXT_DUE_CEILING

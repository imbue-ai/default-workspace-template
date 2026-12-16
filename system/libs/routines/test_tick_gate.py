import json
import subprocess
import sys
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

from routines.data_types import CurrentRun
from routines.data_types import UpdatePause
from routines.data_types import UpdateRunIdentity
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.primitives import RunId
from routines.primitives import RunTrigger
from routines.state import FileStateStore
from routines.testing import make_user_app
from routines.testing import write_app_definition
from tick_gate import NOTHING_TO_DO_EXIT_CODE

_GATE = Path(__file__).parent / "tick_gate.py"


def _run_gate(paths: RoutinesPaths) -> subprocess.CompletedProcess[str]:
    # -S drops the venv's site-packages, so only the standard library imports, as under cron's system python3.
    return subprocess.run(
        [sys.executable, "-I", "-S", str(_GATE), str(paths.repo_root)], capture_output=True, text=True
    )


def _gate(paths: RoutinesPaths) -> int:
    return _run_gate(paths).returncode


def _keep_house_on(paths: RoutinesPaths, day: datetime) -> None:
    paths.housekeeping_path.parent.mkdir(parents=True, exist_ok=True)
    paths.housekeeping_path.write_text(json.dumps({"date": day.strftime("%Y-%m-%d")}) + "\n")


def _definition_text(enabled_line: str) -> str:
    return f'title = "Digest"\nwhat = "Sends the digest."\nevery = "1d"\ncommand = ["true"]\n{enabled_line}\n'


def _define(paths: RoutinesPaths, routine_id: str, enabled_line: str) -> None:
    paths.definitions_dir.mkdir(parents=True, exist_ok=True)
    (paths.definitions_dir / f"{routine_id}.toml").write_text(_definition_text(enabled_line))


def _today() -> datetime:
    return datetime.now(timezone.utc)


def test_a_workspace_with_no_routines_and_the_house_kept_today_has_nothing_to_tick(paths: RoutinesPaths) -> None:
    _keep_house_on(paths, _today())

    assert _gate(paths) == NOTHING_TO_DO_EXIT_CODE


def test_the_tick_runs_until_the_house_has_been_kept_today(paths: RoutinesPaths) -> None:
    assert _gate(paths) == 0

    _keep_house_on(paths, _today() - timedelta(days=1))
    assert _gate(paths) == 0


def test_a_routine_left_on_by_its_definition_needs_the_tick(paths: RoutinesPaths) -> None:
    _keep_house_on(paths, _today())
    _define(paths, "digest", "")

    assert _gate(paths) == 0


def test_a_routine_off_by_its_definition_needs_no_tick(paths: RoutinesPaths) -> None:
    _keep_house_on(paths, _today())
    _define(paths, "digest", "enabled = false")

    assert _gate(paths) == NOTHING_TO_DO_EXIT_CODE


def test_a_routine_an_app_owns_is_read_like_one_under_system_routines(paths: RoutinesPaths) -> None:
    _keep_house_on(paths, _today())
    app_package = make_user_app(paths, "inbox")
    write_app_definition(paths, app_package, RoutineId("digest"), _definition_text(""))
    assert _gate(paths) == 0

    write_app_definition(paths, app_package, RoutineId("digest"), _definition_text("enabled = false"))
    assert _gate(paths) == NOTHING_TO_DO_EXIT_CODE


def test_a_routine_under_a_dot_named_app_directory_needs_the_tick(paths: RoutinesPaths) -> None:
    # The tick's listing matches dot-named directories, so the gate has to see them too.
    _keep_house_on(paths, _today())
    definitions_dir = paths.app_definitions_dir(".inbox")
    definitions_dir.mkdir(parents=True)
    (definitions_dir / "digest.toml").write_text(_definition_text(""))

    assert _gate(paths) == 0


def test_the_users_switch_overrides_the_definition(paths: RoutinesPaths, states: FileStateStore) -> None:
    _keep_house_on(paths, _today())
    _define(paths, "digest", "enabled = false")
    states.update(RoutineId("digest"), lambda state: state.model_copy(update={"is_enabled": True}))
    assert _gate(paths) == 0

    states.update(RoutineId("digest"), lambda state: state.model_copy(update={"is_enabled": False}))
    _define(paths, "digest", "enabled = true")
    assert _gate(paths) == NOTHING_TO_DO_EXIT_CODE


def test_a_run_in_flight_needs_the_tick_even_for_a_routine_that_is_off(
    paths: RoutinesPaths, states: FileStateStore
) -> None:
    # The tick closes off a run whose process died, manual runs of switched-off routines included.
    _keep_house_on(paths, _today())
    _define(paths, "digest", "enabled = false")
    current = CurrentRun(run_id=RunId.generate(), pid=1, trigger=RunTrigger.MANUAL, started_at=_today())
    states.update(RoutineId("digest"), lambda state: state.model_copy(update={"current_run": current}))

    assert _gate(paths) == 0


def test_an_update_pause_on_file_needs_the_tick_even_with_every_routine_off(
    paths: RoutinesPaths, states: FileStateStore
) -> None:
    # The tick lifts a pause whose update run is no longer under way.
    _keep_house_on(paths, _today())
    _define(paths, "digest", "enabled = false")
    update_run = UpdateRunIdentity(chat_agent_name="update-lead", started_at=_today().timestamp())
    states.write_update_pause(UpdatePause(paused_at=_today(), update_run=update_run))
    assert _gate(paths) == 0

    states.clear_update_pause()
    assert _gate(paths) == NOTHING_TO_DO_EXIT_CODE


def test_a_run_left_in_the_state_of_a_routine_with_no_definition_needs_no_tick(
    paths: RoutinesPaths, states: FileStateStore
) -> None:
    # The tick reaps only the runs of routines it lists from definition files, so such a run would keep the gate
    # from ever skipping while the tick did nothing about it.
    _keep_house_on(paths, _today())
    current = CurrentRun(run_id=RunId.generate(), pid=1, trigger=RunTrigger.MANUAL, started_at=_today())
    states.update(RoutineId("digest"), lambda state: state.model_copy(update={"current_run": current}))

    assert _gate(paths) == NOTHING_TO_DO_EXIT_CODE


def test_a_switch_the_gate_does_not_understand_runs_the_tick(paths: RoutinesPaths) -> None:
    _keep_house_on(paths, _today())
    _define(paths, "digest", "enabled = false")
    state_path = paths.state_path(RoutineId("digest"))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"is_enabled": "yes"}) + "\n")

    assert _gate(paths) == 0


def test_a_definition_the_gate_cannot_parse_runs_the_tick(paths: RoutinesPaths) -> None:
    _keep_house_on(paths, _today())
    paths.definitions_dir.mkdir(parents=True, exist_ok=True)
    (paths.definitions_dir / "broken.toml").write_text("this is = = not toml\n")

    result = _run_gate(paths)

    assert result.returncode == 0
    assert "could not be read" in result.stderr
    assert "Traceback" not in result.stderr

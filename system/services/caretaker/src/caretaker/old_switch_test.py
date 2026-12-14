from pathlib import Path

from click.testing import CliRunner
from click.testing import Result

from caretaker.cli import CARETAKER_ROUTINE_ID
from caretaker.cli import caretaker
from caretaker.state import CaretakerState
from caretaker.state import CaretakerStateStore
from routines.paths import RoutinesPaths
from routines.service import RoutinesService
from routines.service import build_service


def _reset_old_switch() -> Result:
    result = CliRunner().invoke(caretaker, ["reset-old-switch"])
    assert result.exit_code == 0, result.output
    return result


def _service(root: Path) -> RoutinesService:
    return build_service(RoutinesPaths(repo_root=root), {})


def test_an_off_from_the_weekly_check_up_goes_back_to_the_definitions_default(caretaker_workspace: Path) -> None:
    service = _service(caretaker_workspace)
    service.set_enabled(CARETAKER_ROUTINE_ID, False)

    result = _reset_old_switch()

    assert "turned the caretaker back on" in result.output
    assert service.row(CARETAKER_ROUTINE_ID).is_enabled
    assert service.states.read(CARETAKER_ROUTINE_ID).is_enabled is None


def test_an_off_from_the_nightly_caretakers_time_is_kept(caretaker_workspace: Path) -> None:
    service = _service(caretaker_workspace)
    CaretakerStateStore(repo_root=caretaker_workspace).write(CaretakerState(consent=False))
    service.set_enabled(CARETAKER_ROUTINE_ID, False)

    result = _reset_old_switch()

    assert result.output == ""
    assert not service.row(CARETAKER_ROUTINE_ID).is_enabled


def test_a_workspace_that_passed_once_keeps_an_off_flipped_after_it(caretaker_workspace: Path) -> None:
    service = _service(caretaker_workspace)
    _reset_old_switch()
    service.set_enabled(CARETAKER_ROUTINE_ID, False)

    result = _reset_old_switch()

    assert result.output == ""
    assert not service.row(CARETAKER_ROUTINE_ID).is_enabled

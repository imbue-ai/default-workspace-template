"""What a run leaves beside its exit code: its result file, and a report that its work failed although its
command exited 0 or its agent answered.

A command run merges such a failure into its run's result file. An agent woken by a routine has no run directory of
its own, so its report waits in the routine's state directory for the wake that woke it, which clears any older
report before it starts the agent's turn and takes this one once the agent has answered.
"""

from pathlib import Path

from loguru import logger
from pydantic import Field

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from routines.data_types import RunResult
from routines.errors import InvalidRoutineIdError
from routines.errors import NoRunToReportOnError
from routines.interfaces import StateStoreInterface
from routines.paths import RESULT_FILENAME
from routines.paths import RoutinesPaths
from routines.paths import STATE_FILENAME
from routines.primitives import RoutineId
from routines.primitives import RunOutcome
from routines.wake import summary_of_message


class FailureReport(FrozenModel):
    """What an agent woken by a routine reported about the work it could not do."""

    summary: str = Field(description="One line saying why the work failed")


def read_result(path: Path) -> RunResult:
    """What the run left in its ``result.json``; an empty result when there is none or it does not parse."""
    if not path.is_file():
        return RunResult()
    try:
        return RunResult.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning("Ignoring the run's result file: {}", e)
        return RunResult()


def _write_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def report_run_failure(run_dir: Path, summary: str) -> str:
    """Record in the run's result file that its work failed, keeping what else the file says (its summary too,
    when ``summary`` is empty); the summary the run is left with."""
    earlier = read_result(run_dir / RESULT_FILENAME)
    reported = earlier.model_copy_update(
        to_update(earlier.field_ref().outcome, RunOutcome.FAILED),
        to_update(earlier.field_ref().summary, summary or earlier.summary),
    )
    _write_atomically(run_dir / RESULT_FILENAME, reported.model_dump_json())
    return reported.summary or ""


def routine_of_chat(paths: RoutinesPaths, states: StateStoreInterface, chat_id: str) -> RoutineId | None:
    """The routine whose state names the chat as its own; None when no routine's does."""
    if not paths.state_dir.is_dir():
        return None
    for directory in sorted(paths.state_dir.iterdir()):
        if not (directory / STATE_FILENAME).is_file():
            continue
        try:
            routine_id = RoutineId(directory.name)
        except InvalidRoutineIdError:
            continue
        if states.read(routine_id).chat_id == chat_id:
            return routine_id
    return None


def report_chat_failure(paths: RoutinesPaths, routine_id: RoutineId, summary: str) -> None:
    """Leave the report for the wake of the routine's chat."""
    _write_atomically(paths.failure_report_path(routine_id), FailureReport(summary=summary).model_dump_json())


def clear_failure_report(paths: RoutinesPaths, routine_id: RoutineId) -> None:
    paths.failure_report_path(routine_id).unlink(missing_ok=True)


def take_failure_report(paths: RoutinesPaths, routine_id: RoutineId) -> FailureReport | None:
    """The report left since the wake cleared the last one, removed as it is read; None when there is none or it
    does not parse."""
    path = paths.failure_report_path(routine_id)
    if not path.is_file():
        return None
    try:
        report = FailureReport.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning("Ignoring the failure report of {}: {}", routine_id, e)
        report = None
    path.unlink(missing_ok=True)
    return report


def report_failure(paths: RoutinesPaths, states: StateStoreInterface, summary: str, run_dir: str, chat_id: str) -> str:
    """Report the failure where the run it belongs to will read it, and say where: the result file of the command
    run in ``run_dir``, else the report of the routine whose chat is ``chat_id``, cut to a summary's one line.
    Raises NoRunToReportOnError outside both (each empty when the caller is not in one)."""
    summary = summary_of_message(summary)
    if run_dir:
        kept = report_run_failure(Path(run_dir), summary)
        return f"This run will be recorded as failed: {kept}" if kept else "This run will be recorded as failed."
    routine_id = routine_of_chat(paths, states, chat_id) if chat_id else None
    if routine_id is None:
        raise NoRunToReportOnError(
            "There is no routine run to report on: this is neither a routine's command nor a routine's chat."
        )
    report_chat_failure(paths, routine_id, summary)
    if not summary:
        return (
            f"The run of {routine_id} will be recorded as failed when this turn ends, with your last message as its "
            "summary."
        )
    return f"The run of {routine_id} will be recorded as failed when this turn ends: {summary}"

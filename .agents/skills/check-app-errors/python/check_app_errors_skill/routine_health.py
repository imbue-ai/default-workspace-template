"""The routines that need attention, read through the routines library (the data `routines list` prints)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from check_app_errors_skill.data_types import RoutineProblem, RoutineSurvey
from check_app_errors_skill.errors import SurveyPartError
from routines.data_types import RoutineState
from routines.errors import RoutinesError
from routines.paths import REPO_ROOT_ENV, RoutinesPaths
from routines.presentation import ATTENTION_HEALTHS
from routines.primitives import RoutineId
from routines.service import RoutinesService, build_service

RUN_LOG_LINE_COUNT: Final[int] = 10


def workspace_routines_service(
    environ: Mapping[str, str], repo_root: Path
) -> RoutinesService:
    """The service over the workspace's routines: under the repo root the environment names, as the `routines`
    command finds them, else under ``repo_root``."""
    named_root = environ.get(REPO_ROOT_ENV)
    paths = RoutinesPaths(repo_root=Path(named_root) if named_root else repo_root)
    return build_service(paths, dict(environ))


def _latest_run_log_lines(
    service: RoutinesService, routine_id: RoutineId, state: RoutineState
) -> tuple[str | None, bool, tuple[str, ...]]:
    """The run to show, whether it has finished, and the end of its log. That is the run in flight when it waits
    on the user, whose log says what it asks, or when none has finished; else the last finished run, since a
    retry going now says nothing yet about why the last one failed."""
    current, finished = state.current_run, state.last_run
    if current is not None and (current.is_blocked or finished is None):
        run_id, is_finished = current.run_id, False
    elif finished is not None:
        run_id, is_finished = finished.run_id, True
    else:
        return None, False, ()
    log, _is_truncated = service.log_tail(routine_id, run_id)
    return str(run_id), is_finished, tuple(log.splitlines()[-RUN_LOG_LINE_COUNT:])


def _read_survey(service: RoutinesService) -> RoutineSurvey:
    listing = service.listing()
    problems: list[RoutineProblem] = []
    for row in listing.routines:
        if row.health not in ATTENTION_HEALTHS:
            continue
        state = service.states.read(row.routine_id)
        run_id, is_run_finished, log_lines = _latest_run_log_lines(
            service, row.routine_id, state
        )
        problems.append(
            RoutineProblem(
                routine_id=str(row.routine_id),
                title=row.title,
                health_text=row.health_text,
                health_detail=row.health_detail,
                last_run_text=row.last_run_text,
                is_never_worked=state.last_run is not None
                and state.last_succeeded_at is None,
                latest_run_id=run_id,
                is_latest_run_finished=is_run_finished,
                latest_run_log_lines=log_lines,
            )
        )
    return RoutineSurvey(routine_count=len(listing.routines), problems=tuple(problems))


def survey_routines(service: RoutinesService) -> RoutineSurvey:
    """Every routine that is Failing, Overdue, Broken or waiting on the user, with its latest run's last log lines;
    raises SurveyPartError when the routines cannot be read."""
    try:
        return _read_survey(service)
    except (OSError, RoutinesError) as error:
        raise SurveyPartError(f"cannot read the routines: {error}") from error

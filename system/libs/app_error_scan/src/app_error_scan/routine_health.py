"""The routines that need attention, read through the routines library (the data `routines list` prints), and
the routines that report success while their logs report failures."""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from app_error_scan.data_types import LogErrors, RoutineProblem, RoutineSurvey, RunTally
from app_error_scan.errors import SurveyPartError
from app_error_scan.log_scan import scan_log_for_errors
from routines.data_types import RoutineRow, RoutineState
from routines.errors import RoutinesError
from routines.paths import REPO_ROOT_ENV, RoutinesPaths
from routines.presentation import ATTENTION_HEALTHS
from routines.primitives import RoutineHealth, RoutineId, RunId, RunKind, RunOutcome
from routines.service import RoutinesService, build_service

RUN_LOG_LINE_COUNT: Final[int] = 10
# Routines that will not run again on their own: switched off, or a one-time routine whose run succeeded.
_SETTLED_HEALTHS: Final[frozenset[RoutineHealth]] = frozenset(
    (RoutineHealth.OFF, RoutineHealth.DONE)
)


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


def _kept_run_log(
    service: RoutinesService, routine_id: RoutineId, run_id: RunId
) -> Path | None:
    """The run's log; None when there is none, such as for a run old enough that the runner pruned it."""
    path = service.paths.run_log_path(routine_id, run_id)
    return path if path.is_file() else None


def _latest_success_failures(
    service: RoutinesService, routine_id: RoutineId, state: RoutineState
) -> LogErrors | None:
    finished = state.last_run
    if (
        finished is None
        or finished.outcome is not RunOutcome.SUCCEEDED
        or finished.kind is not RunKind.COMMAND
    ):
        return None
    path = _kept_run_log(service, routine_id, finished.run_id)
    return None if path is None else scan_log_for_errors(path)


def _tally_recent_runs(service: RoutinesService, routine_id: RoutineId) -> RunTally:
    finished = [run for run in service.runs(routine_id) if run.outcome is not None]
    succeeded = [run for run in finished if run.outcome is RunOutcome.SUCCEEDED]
    read_logs = [
        path
        for run in succeeded
        if run.kind is RunKind.COMMAND
        and (path := _kept_run_log(service, routine_id, run.run_id)) is not None
    ]
    return RunTally(
        finished_count=len(finished),
        succeeded_count=len(succeeded),
        read_success_count=len(read_logs),
        succeeded_with_failures_count=sum(
            1 for path in read_logs if scan_log_for_errors(path) is not None
        ),
    )


def _repeated_success_failures(
    service: RoutinesService, row: RoutineRow, state: RoutineState
) -> tuple[LogErrors, RunTally] | None:
    """The failure lines of the routine's latest command run and its recent runs' tally, when it is still
    scheduled and that run succeeded while its log reports failures as most of its recent successes did."""
    if row.health in _SETTLED_HEALTHS:
        return None
    failures = _latest_success_failures(service, row.routine_id, state)
    if failures is None:
        return None
    tally = _tally_recent_runs(service, row.routine_id)
    return (failures, tally) if tally.is_logging_failures_in_most_successes else None


def read_repeated_success_failures(
    service: RoutinesService, row: RoutineRow
) -> LogErrors | None:
    """The failure lines of the routine's latest command run, when it is still scheduled and that run succeeded
    while its log reports failures as most of its recent successes did: a routine that keeps reporting success
    without doing its work. None otherwise."""
    repeated = _repeated_success_failures(
        service, row, service.states.read(row.routine_id)
    )
    return None if repeated is None else repeated[0]


def _read_survey(service: RoutinesService) -> RoutineSurvey:
    listing = service.listing()
    problems: list[RoutineProblem] = []
    for row in listing.routines:
        state = service.states.read(row.routine_id)
        if row.health in ATTENTION_HEALTHS:
            success_failures = _latest_success_failures(
                service, row.routine_id, state
            )
            recent_runs = _tally_recent_runs(service, row.routine_id)
        else:
            repeated = _repeated_success_failures(service, row, state)
            if repeated is None:
                continue
            success_failures, recent_runs = repeated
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
                recent_runs=recent_runs,
                latest_success_failures=success_failures,
            )
        )
    return RoutineSurvey(routine_count=len(listing.routines), problems=tuple(problems))


def survey_routines(service: RoutinesService) -> RoutineSurvey:
    """Every routine that is Failing, Overdue, Broken or waiting on the user, and every one still scheduled whose
    latest command run succeeded while its log reports failures, as most of its recent successes did, with its
    latest run's last log lines and how its recent runs ended; raises SurveyPartError when the routines cannot
    be read."""
    try:
        return _read_survey(service)
    except (OSError, RoutinesError) as error:
        raise SurveyPartError(f"cannot read the routines: {error}") from error

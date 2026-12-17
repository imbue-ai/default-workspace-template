"""The whole survey: the services, the logs and the routines, each part run on its own so one that cannot
run leaves the others' results standing."""

from collections.abc import Callable
from pathlib import Path

from app_error_scan.data_types import (
    LogSurvey,
    ProgramSurvey,
    RoutineSurvey,
    Survey,
    SurveyFailure,
    SurveyPart,
)
from app_error_scan.errors import SurveyPartError
from app_error_scan.log_scan import survey_logs
from app_error_scan.program_states import read_expected_exit_codes, survey_programs


def run_survey(
    socket_path: Path,
    supervisor_conf_dir: Path,
    log_dir: Path,
    read_routines: Callable[[], RoutineSurvey],
    now_epoch: float,
    is_rotated_included: bool,
    program_name: str | None,
) -> Survey:
    """Survey the programs supervisord reports over ``socket_path`` (judged against the program files in
    ``supervisor_conf_dir``), the logs in ``log_dir`` (only ``program_name``'s when given), and the routines
    ``read_routines`` reads (``routine_health.survey_routines``)."""
    failures: list[SurveyFailure] = []
    programs: ProgramSurvey | None = None
    logs: LogSurvey | None = None
    routines: RoutineSurvey | None = None
    expected_exit_codes: dict[str, frozenset[int]] = {}
    try:
        expected_exit_codes = read_expected_exit_codes(supervisor_conf_dir)
    except SurveyPartError as error:
        # The programs are still listed, each held to supervisord's default exit code.
        failures.append(SurveyFailure(part=SurveyPart.SERVICES, reason=str(error)))
    try:
        programs = survey_programs(socket_path, expected_exit_codes)
    except SurveyPartError as error:
        failures.append(SurveyFailure(part=SurveyPart.SERVICES, reason=str(error)))
    try:
        logs = survey_logs(log_dir, is_rotated_included, program_name, now_epoch)
    except SurveyPartError as error:
        failures.append(SurveyFailure(part=SurveyPart.LOGS, reason=str(error)))
    if logs is not None:
        failures.extend(
            SurveyFailure(part=SurveyPart.LOGS, reason=f"cannot read {reason}")
            for reason in logs.unreadable
        )
    try:
        routines = read_routines()
    except SurveyPartError as error:
        failures.append(SurveyFailure(part=SurveyPart.ROUTINES, reason=str(error)))
    return Survey(
        programs=programs, logs=logs, routines=routines, failures=tuple(failures)
    )


def has_findings(survey: Survey) -> bool:
    """Whether any part found something: a program not RUNNING and not expected to be, an error or soft-failure
    line, or a routine needing attention or succeeding while its log reports failures."""
    return bool(
        (survey.programs is not None and survey.programs.unexpected_problems)
        or (survey.logs is not None and survey.logs.errors)
        or (survey.routines is not None and survey.routines.problems)
    )

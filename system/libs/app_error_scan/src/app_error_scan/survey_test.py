"""The whole survey: a part that cannot run is a typed failure, and the other parts' results still stand."""

import time
from pathlib import Path

from supervisord_client.data_types import ProcessState
from supervisord_client.testing import fake_supervisord

from app_error_scan.data_types import (
    LineKind,
    ProgramProblem,
    RoutineSurvey,
    Survey,
    SurveyFailure,
    SurveyPart,
)
from app_error_scan.program_states import SUPERVISOR_CONF_DIR
from app_error_scan.survey import has_findings, run_survey
from app_error_scan.testing import (
    SUPERVISOR_NOW,
    TRACEBACK_LINES,
    process_info,
    write_log,
)


def _survey_with_no_routines(
    socket_path: Path, conf_dir: Path, log_dir: Path
) -> Survey:
    return run_survey(
        socket_path=socket_path,
        supervisor_conf_dir=conf_dir,
        log_dir=log_dir,
        read_routines=lambda: RoutineSurvey(routine_count=0, problems=()),
        now_epoch=time.time(),
        is_rotated_included=False,
        program_name=None,
    )


def test_an_unreachable_supervisord_fails_the_services_part_and_the_logs_are_still_scanned(
    refused_supervisor_socket: Path, log_dir: Path, workspace_root: Path
) -> None:
    write_log(log_dir, "budget-stderr.log", TRACEBACK_LINES, age_seconds=60)

    survey = _survey_with_no_routines(
        refused_supervisor_socket, workspace_root / SUPERVISOR_CONF_DIR, log_dir
    )

    (failure,) = survey.failures
    assert failure.part is SurveyPart.SERVICES
    assert failure.reason.startswith(
        f"cannot reach supervisord at {refused_supervisor_socket}"
    )
    assert survey.programs is None
    assert survey.logs is not None
    (budget,) = survey.logs.errors
    assert [(group.kind, group.text) for group in budget.groups] == [
        (LineKind.ERROR, "Traceback ending in: KeyError: 'BUDGET_TOKEN'")
    ]
    assert has_findings(survey)


def test_a_program_file_it_cannot_understand_is_a_failure_and_the_programs_still_listed(
    log_dir: Path, workspace_root: Path
) -> None:
    conf_dir = workspace_root / SUPERVISOR_CONF_DIR
    (conf_dir / "news.conf").write_text(
        "[program:news]\ncommand=news\nexitcodes=zero\n"
    )
    programs = [
        process_info(
            "env-converge",
            "EXITED",
            start=SUPERVISOR_NOW - 70,
            stop=SUPERVISOR_NOW - 60,
            exitstatus=3,
        ),
    ]

    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        survey = _survey_with_no_routines(sock, conf_dir, log_dir)

    assert survey.failures == (
        SurveyFailure(
            part=SurveyPart.SERVICES,
            reason=f"{conf_dir / 'news.conf'} [program:news] names exitcodes='zero', not a list of integers",
        ),
    )
    # Held to supervisord's default, env-converge's exit 3 is a finding the failure above explains.
    assert survey.programs is not None
    assert survey.programs.unexpected_problems == (
        ProgramProblem(
            name="env-converge",
            state=ProcessState.EXITED,
            exit_status=3,
            seconds_in_state=60,
            spawn_error="",
            expected_reason=None,
        ),
    )


def test_a_missing_program_file_directory_is_a_failure_not_read_as_no_exitcodes(
    log_dir: Path, tmp_path: Path
) -> None:
    missing_conf_dir = tmp_path / "missing" / SUPERVISOR_CONF_DIR
    programs = [process_info("chat", "RUNNING", start=1)]

    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        survey = _survey_with_no_routines(sock, missing_conf_dir, log_dir)

    assert survey.failures == (
        SurveyFailure(
            part=SurveyPart.SERVICES,
            reason=f"cannot read the program files: {missing_conf_dir} is not a directory",
        ),
    )
    assert survey.programs is not None
    assert not has_findings(survey)

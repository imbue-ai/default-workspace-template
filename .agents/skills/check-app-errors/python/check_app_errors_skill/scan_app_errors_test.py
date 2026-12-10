"""The services part of the survey, against a stand-in for supervisord's control socket, and how a part that
cannot run shapes the result."""

import time
from pathlib import Path

from oom_priority.testing import fake_supervisord

from check_app_errors_skill.data_types import (
    ErrorLineGroup,
    ExpectedReason,
    LineKind,
    LogErrors,
    LogSurvey,
    ProcessState,
    ProgramProblem,
    RoutineSurvey,
)
from check_app_errors_skill.scan_app_errors import (
    EXIT_INCOMPLETE,
    SUPERVISOR_CONF_DIR,
    Survey,
    exit_code_of,
    format_report,
    read_expected_exit_codes,
    run_survey,
    survey_programs,
)
from check_app_errors_skill.testing import (
    SUPERVISOR_NOW,
    TRACEBACK_LINES,
    process_info,
    write_log,
)


def test_programs_not_running_are_listed_and_only_unexpected_states_are_findings(
    workspace_root: Path,
) -> None:
    programs = [
        process_info("chat", "RUNNING", start=SUPERVISOR_NOW - 9000),
        process_info(
            "env-converge",
            "EXITED",
            start=SUPERVISOR_NOW - 7300,
            stop=SUPERVISOR_NOW - 7200,
            exitstatus=3,
        ),
        process_info("screen-xorg", "STOPPED", group="screen-stack"),
        process_info(
            "budget",
            "FATAL",
            stop=SUPERVISOR_NOW - 300,
            exitstatus=1,
            spawnerr="Exited too quickly",
        ),
        process_info("indexer", "STARTING", start=SUPERVISOR_NOW - 720),
        process_info(
            "notes",
            "EXITED",
            start=SUPERVISOR_NOW - 100,
            stop=SUPERVISOR_NOW - 60,
            exitstatus=0,
        ),
        process_info(
            "budget-sync",
            "EXITED",
            start=SUPERVISOR_NOW - 100,
            stop=SUPERVISOR_NOW - 60,
            exitstatus=2,
        ),
        process_info(
            "budget-worker",
            "STOPPED",
            start=SUPERVISOR_NOW - 500,
            stop=SUPERVISOR_NOW - 400,
        ),
        # Stopping for the first time: supervisord's stop field is still 0.
        process_info("files", "STOPPING", start=SUPERVISOR_NOW - 900),
    ]
    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        survey = survey_programs(
            sock, read_expected_exit_codes(workspace_root / SUPERVISOR_CONF_DIR)
        )

    assert survey.program_count == 9
    assert survey.problems == (
        ProgramProblem(
            "env-converge",
            ProcessState.EXITED,
            3,
            7200,
            "",
            ExpectedReason.EXPECTED_EXIT,
        ),
        ProgramProblem(
            "screen-stack:screen-xorg",
            ProcessState.STOPPED,
            0,
            None,
            "",
            ExpectedReason.NEVER_STARTED,
        ),
        ProgramProblem(
            "budget", ProcessState.FATAL, 1, 300, "Exited too quickly", None
        ),
        ProgramProblem("indexer", ProcessState.STARTING, 0, 720, "", None),
        # A program with no exitcodes in any file is held to supervisord's default, 0.
        ProgramProblem(
            "notes",
            ProcessState.EXITED,
            0,
            60,
            "",
            ExpectedReason.EXPECTED_EXIT,
        ),
        ProgramProblem("budget-sync", ProcessState.EXITED, 2, 60, "", None),
        ProgramProblem(
            "budget-worker",
            ProcessState.STOPPED,
            0,
            400,
            "",
            ExpectedReason.STOPPED_ON_REQUEST,
        ),
        ProgramProblem("files", ProcessState.STOPPING, 0, None, "", None),
    )


def test_an_unreachable_supervisord_leaves_the_survey_incomplete_and_the_rest_still_reported(
    refused_supervisor_socket: Path, log_dir: Path, workspace_root: Path
) -> None:
    write_log(log_dir, "budget-stderr.log", TRACEBACK_LINES, age_seconds=60)

    survey = run_survey(
        socket_path=refused_supervisor_socket,
        supervisor_conf_dir=workspace_root / SUPERVISOR_CONF_DIR,
        log_dir=log_dir,
        read_routines=lambda: RoutineSurvey(routine_count=0, problems=()),
        now_epoch=time.time(),
        is_rotated_included=False,
        program_name=None,
    )
    report = format_report(survey, log_dir, is_rotated_included=False)

    assert exit_code_of(survey) == EXIT_INCOMPLETE
    (failure,) = survey.failures
    assert failure.startswith(
        f"services: cannot reach supervisord at {refused_supervisor_socket}"
    )
    assert survey.programs is None
    assert survey.logs is not None and len(survey.logs.errors) == 1
    assert "== Services: not checked" in report
    assert "Traceback ending in: KeyError: 'BUDGET_TOKEN'" in report
    assert report.endswith(f"part of the survey could not run (exit 3) ==\n  {failure}")


def test_a_program_file_it_cannot_understand_is_reported_and_the_programs_still_listed(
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
        survey = run_survey(
            socket_path=sock,
            supervisor_conf_dir=conf_dir,
            log_dir=log_dir,
            read_routines=lambda: RoutineSurvey(routine_count=0, problems=()),
            now_epoch=time.time(),
            is_rotated_included=False,
            program_name=None,
        )

    assert exit_code_of(survey) == EXIT_INCOMPLETE
    assert survey.failures == (
        f"services: {conf_dir / 'news.conf'} [program:news] names exitcodes='zero', not a list of integers",
    )
    # Held to supervisord's default, env-converge's exit 3 is a finding the failure above explains.
    assert survey.programs is not None
    assert survey.programs.problems == (
        ProgramProblem("env-converge", ProcessState.EXITED, 3, 60, "", None),
    )


def test_line_numbers_print_bare_so_they_paste_into_sed_as_addresses(
    log_dir: Path,
) -> None:
    log = log_dir / "news-stderr.log"
    survey = Survey(
        programs=None,
        logs=LogSurvey(
            scanned_log_count=1,
            errors=(
                LogErrors(
                    path=log,
                    total_lines=25_000,
                    groups=(
                        ErrorLineGroup(
                            LineKind.SOFT, "fetch failed", 12_000, 2, 24_001
                        ),
                        ErrorLineGroup(LineKind.ERROR, "Traceback", 1, 24_500, 24_500),
                    ),
                    hidden_group_count=0,
                ),
            ),
            tails=(),
            unreadable=(),
        ),
        routines=None,
        failures=(),
    )

    report = format_report(survey, log_dir, is_rotated_included=False)

    assert f"  {log} (25,000 lines)" in report
    assert "    soft   x12,000  lines 2-24001  fetch failed" in report
    assert "    error  x1  line 24500  Traceback" in report

"""The services part of the survey, against a stand-in for supervisord's control socket, and how a part that
cannot run shapes the result."""

import time
from pathlib import Path

from oom_priority.testing import fake_supervisord

from check_app_errors_skill.data_types import ProgramProblem, RoutineSurvey
from check_app_errors_skill.scan_app_errors import (
    EXIT_INCOMPLETE,
    SUPERVISOR_CONF_DIR,
    exit_code_of,
    format_report,
    read_expected_exit_codes,
    run_survey,
    survey_programs,
)
from check_app_errors_skill.testing import TRACEBACK_LINES, write_log

_NOW = 1_800_000_000


def _program(name: str, statename: str, **fields: object) -> dict[str, object]:
    return {
        "name": name,
        "group": name,
        "statename": statename,
        "start": 0,
        "stop": 0,
        "now": _NOW,
        "exitstatus": 0,
        "spawnerr": "",
        **fields,
    }


def test_programs_not_running_are_listed_and_only_unexpected_states_are_findings(
    workspace_root: Path,
) -> None:
    programs = [
        _program("chat", "RUNNING", start=_NOW - 9000),
        _program(
            "env-converge", "EXITED", start=_NOW - 7300, stop=_NOW - 7200, exitstatus=3
        ),
        _program("screen-xorg", "STOPPED", group="screen-stack"),
        _program(
            "budget",
            "FATAL",
            stop=_NOW - 300,
            exitstatus=1,
            spawnerr="Exited too quickly",
        ),
        _program("indexer", "STARTING", start=_NOW - 720),
        _program("notes", "EXITED", start=_NOW - 100, stop=_NOW - 60, exitstatus=0),
        _program(
            "budget-sync", "EXITED", start=_NOW - 100, stop=_NOW - 60, exitstatus=2
        ),
        _program("budget-worker", "STOPPED", start=_NOW - 500, stop=_NOW - 400),
    ]
    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        survey = survey_programs(
            sock, read_expected_exit_codes(workspace_root / SUPERVISOR_CONF_DIR)
        )

    assert survey.program_count == 8
    assert survey.problems == (
        ProgramProblem(
            "env-converge",
            "EXITED",
            3,
            7200,
            "",
            "exited with a status its conf expects",
        ),
        ProgramProblem(
            "screen-stack:screen-xorg", "STOPPED", 0, None, "", "never started"
        ),
        ProgramProblem("budget", "FATAL", 1, 300, "Exited too quickly", None),
        ProgramProblem("indexer", "STARTING", 0, 720, "", None),
        # A program with no exitcodes in any file is held to supervisord's default, 0.
        ProgramProblem(
            "notes", "EXITED", 0, 60, "", "exited with a status its conf expects"
        ),
        ProgramProblem("budget-sync", "EXITED", 2, 60, "", None),
        ProgramProblem("budget-worker", "STOPPED", 0, 400, "", "stopped on request"),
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

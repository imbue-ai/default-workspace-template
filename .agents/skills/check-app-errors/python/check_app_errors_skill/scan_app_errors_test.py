"""The services part of the survey, against a stand-in for supervisord's control socket, and how a part that
cannot run shapes the result."""

import time
from pathlib import Path

from oom_priority.testing import fake_supervisord

from check_app_errors_skill.data_types import ProgramProblem, RoutineSurvey
from check_app_errors_skill.scan_app_errors import (
    EXIT_INCOMPLETE,
    exit_code_of,
    format_report,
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


def test_programs_not_running_are_listed_with_their_state_exit_status_and_time_in_it() -> (
    None
):
    programs = [
        _program("chat", "RUNNING", start=_NOW - 9000),
        _program("deferred-install", "EXITED", start=_NOW - 7300, stop=_NOW - 7200),
        _program(
            "budget",
            "FATAL",
            stop=_NOW - 300,
            exitstatus=1,
            spawnerr="Exited too quickly",
        ),
        _program("indexer", "STARTING", start=_NOW - 720),
        _program("worker_01", "STOPPED", group="workers"),
    ]
    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        survey = survey_programs(sock)

    assert survey.program_count == 5
    assert survey.problems == (
        ProgramProblem("deferred-install", "EXITED", 0, 7200, ""),
        ProgramProblem("budget", "FATAL", 1, 300, "Exited too quickly"),
        ProgramProblem("indexer", "STARTING", 0, 720, ""),
        ProgramProblem("workers:worker_01", "STOPPED", 0, None, ""),
    )


def test_an_unreachable_supervisord_leaves_the_survey_incomplete_and_the_rest_still_reported(
    refused_supervisor_socket: Path, log_dir: Path
) -> None:
    write_log(log_dir, "budget-stderr.log", TRACEBACK_LINES, age_seconds=60)

    survey = run_survey(
        socket_path=refused_supervisor_socket,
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
    assert "Traceback (most recent call last):" in report
    assert report.endswith(f"part of the survey could not run (exit 3) ==\n  {failure}")

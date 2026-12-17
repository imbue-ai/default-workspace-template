"""The scan's report: how each part prints, and how a part that cannot run shapes the result."""

import subprocess
import time
from datetime import datetime
from pathlib import Path

from app_error_scan.data_types import (
    ErrorLineGroup,
    LineKind,
    LogErrors,
    LogSurvey,
    RoutineProblem,
    RoutineSurvey,
    RunTally,
    Survey,
)
from app_error_scan.log_scan import MAX_GROUPS_PER_KIND
from app_error_scan.program_states import SUPERVISOR_CONF_DIR
from app_error_scan.survey import run_survey
from app_error_scan.testing import TRACEBACK_LINES, survey_live_logs, write_log

from check_app_errors_skill.report import EXIT_INCOMPLETE, exit_code_of, format_report


def test_an_unreachable_supervisord_is_reported_at_the_end_with_exit_3_and_the_rest_still_printed(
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
    assert "== Services: not checked" in report
    assert "Traceback ending in: KeyError: 'BUDGET_TOKEN'" in report
    *_, result, failure = report.splitlines()
    assert result == "== Result: part of the survey could not run (exit 3) =="
    assert failure.startswith(
        f"  services: cannot reach supervisord at {refused_supervisor_socket}: "
    )


def test_line_numbers_print_bare_so_they_paste_into_sed_as_addresses_and_a_repeat_says_when_it_began(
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
                            kind=LineKind.SOFT,
                            text="fetch failed",
                            count=12_000,
                            first_line_number=2,
                            last_line_number=24_001,
                            first_written_at=datetime(2026, 11, 1, 9, 30, 5),
                            newest_written_at=None,
                        ),
                        ErrorLineGroup(
                            kind=LineKind.ERROR,
                            text="Traceback",
                            count=1,
                            first_line_number=24_500,
                            last_line_number=24_500,
                            first_written_at=datetime(2026, 11, 30, 8, 0, 0),
                            newest_written_at=None,
                        ),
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
    assert (
        "    soft   x12,000  lines 2-24001 (first 2026-11-01 09:30)  fetch failed"
        in report
    )
    assert "    error  x1  line 24500  Traceback" in report


def test_a_log_with_lines_not_shown_prints_grep_commands_that_list_every_matching_line(
    log_dir: Path,
) -> None:
    # Every form of the error word the scan counts, and lines merely naming it, which neither command lists.
    forms = (
        "ERROR: job {index} aborted",
        "error: job {index} aborted",
        "Error: job {index} aborted",
        "2026-12-05T10:00:00.000Z\terror\tjob {index} aborted",
    )
    errors = [
        forms[index % len(forms)].format(index=index)
        for index in range(MAX_GROUPS_PER_KIND + 2)
    ]
    write_log(
        log_dir,
        "importer-stdout.log",
        [
            "item 7 skipped",
            'imported 3 items, 0 skipped, errors=0 {"error": null, "failed": 0}',
            "terror at the gates",
            "error=None retries=0",
            "Warnings: 0, Errors: 0",
            "AT-SPI: Error retrieving accessibility bus address: org.freedesktop.DBus.Error.ServiceUnknown",
            *errors,
        ],
        age_seconds=60,
    )
    logs = survey_live_logs(log_dir)

    report = format_report(
        Survey(programs=None, logs=logs, routines=None, failures=()),
        log_dir,
        is_rotated_included=False,
    )

    report_lines = report.splitlines()
    notice_index = next(
        index
        for index, line in enumerate(report_lines)
        if "2 more distinct matching lines not shown; every matching line:" in line
    )
    error_command, soft_command = (
        line.strip() for line in report_lines[notice_index + 1 : notice_index + 3]
    )
    error_lines = subprocess.run(
        ["sh", "-c", error_command], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    soft_lines = subprocess.run(
        ["sh", "-c", soft_command], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    assert error_lines == [f"{index + 7}:{line}" for index, line in enumerate(errors)]
    assert soft_lines == ["1:item 7 skipped"]


def test_a_routine_whose_older_runs_were_pruned_counts_its_failures_out_of_the_runs_with_a_log(
    log_dir: Path,
) -> None:
    problem = RoutineProblem(
        routine_id="weekly-digest",
        title="Weekly digest",
        health_text="Working",
        health_detail="",
        last_run_text="2 days ago",
        is_never_worked=False,
        latest_run_id=None,
        is_latest_run_finished=False,
        latest_run_log_lines=(),
        recent_runs=RunTally(
            finished_count=25,
            succeeded_count=25,
            read_success_count=12,
            succeeded_with_failures_count=12,
        ),
        latest_success_failures=None,
    )

    report = format_report(
        Survey(
            programs=None,
            logs=None,
            routines=RoutineSurvey(routine_count=1, problems=(problem,)),
            failures=(),
        ),
        log_dir,
        is_rotated_included=False,
    )

    assert (
        "Recent finished runs: 25 of 25 succeeded; 12 of the 12 whose logs were read logged failures."
        in report
    )

"""The scan's report: each part of the survey as a section, and the exit code it ends with."""

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from app_error_scan.data_types import (
    LogErrors,
    LogSurvey,
    ProgramProblem,
    ProgramSurvey,
    RoutineSurvey,
    RunTally,
    Survey,
)
from app_error_scan.log_scan import TAIL_LINE_COUNT, TAIL_WINDOW_SECONDS, grep_commands
from app_error_scan.program_states import SUPERVISOR_CONF_DIR
from app_error_scan.routine_health import survey_routines, workspace_routines_service
from app_error_scan.survey import has_findings, run_survey
from supervisord_client.rpc import supervisor_socket_path

EXIT_NOTHING_FOUND: Final[int] = 0
EXIT_FINDINGS: Final[int] = 1
EXIT_INCOMPLETE: Final[int] = 3


def exit_code_of(survey: Survey) -> int:
    if survey.failures:
        return EXIT_INCOMPLETE
    return EXIT_FINDINGS if has_findings(survey) else EXIT_NOTHING_FOUND


def describe_duration(seconds: int) -> str:
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds_left = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m" if minutes else f"{seconds_left}s"


def _format_program(problem: ProgramProblem) -> str:
    since = (
        ""
        if problem.seconds_in_state is None
        else f", for {describe_duration(problem.seconds_in_state)}"
    )
    spawn_error = f"; spawn error: {problem.spawn_error}" if problem.spawn_error else ""
    expected = (
        f"  (expected: {problem.expected_reason})" if problem.expected_reason else ""
    )
    return f"  {problem.name}  {problem.state}  exit status {problem.exit_status}{since}{spawn_error}{expected}"


def _format_programs(programs: ProgramSurvey | None) -> list[str]:
    if programs is None:
        return ["== Services: not checked (see the end of the report) =="]
    if not programs.problems:
        return [
            f"== Services: all {programs.program_count} supervisord programs are RUNNING =="
        ]
    expected_count = len(programs.problems) - len(programs.unexpected_problems)
    lines = [
        f"== Services: {len(programs.problems)} of {programs.program_count} supervisord programs are not RUNNING, "
        f"{expected_count} of them as expected =="
    ]
    # The findings first, then the programs whose state is normal for them.
    ordered = sorted(
        programs.problems, key=lambda problem: problem.expected_reason is not None
    )
    lines.extend(_format_program(problem) for problem in ordered)
    return lines


def _format_groups(log_errors: LogErrors, indent: str) -> list[str]:
    lines: list[str] = []
    for group in log_errors.groups:
        where = (
            f"line {group.first_line_number}"
            if group.count == 1
            else f"lines {group.first_line_number}-{group.last_line_number}"
        )
        if group.count > 1 and group.first_written_at is not None:
            where = f"{where} (first {group.first_written_at:%Y-%m-%d %H:%M})"
        lines.append(
            f"{indent}{group.kind:<5}  x{group.count:,}  {where}  {group.text}"
        )
    if log_errors.hidden_group_count:
        lines.append(
            f"{indent}... {log_errors.hidden_group_count} more distinct matching lines not shown; every matching line:"
        )
        lines.extend(
            f"{indent}  {command}" for command in grep_commands(log_errors.path)
        )
    return lines


def _format_error_lines(
    logs: LogSurvey, log_dir: Path, is_rotated_included: bool
) -> list[str]:
    scope = (
        "live logs and rotated backups"
        if is_rotated_included
        else "live logs; --rotated adds the .log.N backups"
    )
    if not logs.errors:
        return [
            f"== Error lines: none in {logs.scanned_log_count} logs in {log_dir} ({scope}) =="
        ]
    lines = [
        f"== Error lines: in {len(logs.errors)} of {logs.scanned_log_count} logs in {log_dir} ({scope}) =="
    ]
    for log_errors in logs.errors:
        lines.append(f"  {log_errors.path} ({log_errors.total_lines:,} lines)")
        lines.extend(_format_groups(log_errors, "    "))
    return lines


def _format_tails(logs: LogSurvey) -> list[str]:
    window_hours = TAIL_WINDOW_SECONDS // 3600
    if not logs.tails:
        return [f"== Recent tails: no log changed in the last {window_hours} h =="]
    lines = [
        f"== Recent tails: last {TAIL_LINE_COUNT} lines of the {len(logs.tails)} logs changed in the last {window_hours} h, "
        "newest first =="
    ]
    for tail in logs.tails:
        lines.append(
            f"  {tail.path} (changed {describe_duration(tail.seconds_since_change)} ago)"
        )
        lines.extend(f"    | {line}" for line in tail.lines)
    return lines


def _format_tally(tally: RunTally) -> str:
    if not tally.finished_count:
        return ""
    out_of = (
        "those"
        if tally.read_success_count == tally.succeeded_count
        else f"the {tally.read_success_count} whose logs were read"
    )
    with_failures = (
        f"; {tally.succeeded_with_failures_count} of {out_of} logged failures"
        if tally.succeeded_with_failures_count
        else ""
    )
    return (
        f" Recent finished runs: {tally.succeeded_count} of {tally.finished_count} succeeded"
        f"{with_failures}."
    )


def _format_routines(routines: RoutineSurvey | None) -> list[str]:
    if routines is None:
        return ["== Routines: not checked (see the end of the report) =="]
    if not routines.routine_count:
        return ["== Routines: there are none =="]
    if not routines.problems:
        return [f"== Routines: none of {routines.routine_count} needs attention =="]
    lines = [
        f"== Routines: {len(routines.problems)} of {routines.routine_count} need attention =="
    ]
    for problem in routines.problems:
        detail = f" {problem.health_detail}" if problem.health_detail else ""
        never_worked = " It has never worked." if problem.is_never_worked else ""
        lines.append(
            f"  {problem.routine_id} ({problem.title}): {problem.health_text}.{detail} "
            f"Last run: {problem.last_run_text}.{never_worked}{_format_tally(problem.recent_runs)}"
        )
        if problem.latest_success_failures is not None:
            failures = problem.latest_success_failures
            lines.append(
                f"    its latest finished run succeeded, but its log reports failures "
                f"({failures.path}, {failures.total_lines:,} lines):"
            )
            lines.extend(_format_groups(failures, "      "))
        if problem.latest_run_id is not None:
            which_run = (
                f"latest finished run {problem.latest_run_id}"
                if problem.is_latest_run_finished
                else f"run {problem.latest_run_id}, still going"
            )
            lines.append(
                f"    {which_run}, the end of its log "
                f"(more: uv run --no-sync routines log {problem.routine_id} {problem.latest_run_id}):"
            )
            lines.extend(f"    | {line}" for line in problem.latest_run_log_lines)
    return lines


def format_report(survey: Survey, log_dir: Path, is_rotated_included: bool) -> str:
    lines = _format_programs(survey.programs)
    if survey.logs is None:
        lines.append(
            "== Error lines and recent tails: not checked (see the end of the report) =="
        )
    else:
        lines.extend(_format_error_lines(survey.logs, log_dir, is_rotated_included))
        lines.extend(_format_tails(survey.logs))
    lines.extend(_format_routines(survey.routines))
    exit_code = exit_code_of(survey)
    if survey.failures:
        lines.append(
            f"== Result: part of the survey could not run (exit {exit_code}) =="
        )
        lines.extend(
            f"  {failure.part}: {failure.reason}" for failure in survey.failures
        )
    elif exit_code == EXIT_FINDINGS:
        lines.append(f"== Result: findings above (exit {exit_code}) ==")
    else:
        lines.append(f"== Result: nothing found (exit {exit_code}) ==")
    return "\n".join(lines)


def _read_workspace_routines(
    environ: Mapping[str, str], repo_root: Path
) -> RoutineSurvey:
    return survey_routines(workspace_routines_service(environ, repo_root))


def run_scan(
    environ: Mapping[str, str],
    log_dir: Path,
    repo_root: Path,
    is_rotated_included: bool,
    program_name: str | None,
) -> int:
    """Survey the workspace, print the report, and return the exit code."""
    survey = run_survey(
        socket_path=supervisor_socket_path(environ),
        supervisor_conf_dir=repo_root / SUPERVISOR_CONF_DIR,
        log_dir=log_dir,
        read_routines=lambda: _read_workspace_routines(environ, repo_root),
        now_epoch=time.time(),
        is_rotated_included=is_rotated_included,
        program_name=program_name,
    )
    print(format_report(survey, log_dir, is_rotated_included))
    return exit_code_of(survey)

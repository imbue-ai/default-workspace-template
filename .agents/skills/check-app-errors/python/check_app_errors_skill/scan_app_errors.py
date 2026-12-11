"""Survey the supervised programs, their logs and the routines for errors, in one call.

Four parts, each printed as a section of one report:

1. Services: every supervisord program that is not RUNNING, with its state, exit
   status and how long it has been in that state, asked over supervisord's control
   socket (``/var/run/supervisor.sock``; ``MINDS_SUPERVISOR_SOCKET`` names another).
   A program that never started (``autostart=false``), that was stopped on request,
   or that exited with a status its ``[program:]`` section's ``exitcodes`` allows
   (read from ``system/supervisord.conf.d/``; 0 when it names none), is marked as
   expected and is not a finding.
2. Error lines: every ``/var/log/supervisor/*.log`` scanned for hard errors
   (``Traceback|ERROR|Exception|CRITICAL|Fatal``, case-sensitive) and soft failures
   (case-insensitive ``failed``, ``refused``, ``timed out``, ``keeping last``,
   ``skipped``, ...). Identical lines, ignoring a leading timestamp, are one entry
   with their count and their first and last line numbers out of the log's total,
   showing the newest occurrence. A Python traceback is one entry at its header's
   line, named by the exception line that ends it. Each kind is capped per log.
3. Recent tails: the last lines of every log changed in the last day, newest first,
   for the failures no word list catches.
4. Routines: each Failing, Overdue, Broken or Needs-you routine, through the routines
   library (the data ``routines list`` prints), with its health detail and the end of
   its last finished run's log (the run in flight's when it waits on the user or none
   has finished); one that has run and never succeeded is flagged.

Usage:

    uv run --no-sync .agents/skills/check-app-errors/python/check_app_errors_skill/scan_app_errors.py [--rotated] [--service <name>]

``--rotated`` also scans the rotated backups (``<name>-stderr.log.1``, ...).
``--service <name>`` narrows the error lines and tails to that program's logs
(``<group>:<name>`` works too); the services and routines are still surveyed whole.
The routines are this checkout's, unless ``ROUTINES_REPO_ROOT`` names another.

Exit codes:
    0  nothing found
    1  findings: a program not RUNNING and not expected to be, an error line, or a
       routine needing attention
    2  usage error
    3  part of the survey could not run (supervisord unreachable, a program file
       unreadable, the log directory or one log unreadable, no log of the program
       asked for, the routines unreadable); it wins over 1, and the report says
       which part and still prints what the other parts found
"""

from __future__ import annotations

import argparse
import configparser
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from oom_priority.supervisor_rpc import (
    SUPERVISOR_SOCKET,
    SupervisorUnreachableError,
    all_process_info,
)

from check_app_errors_skill.data_types import (
    ExpectedReason,
    LogSurvey,
    ProcessState,
    ProgramProblem,
    ProgramSurvey,
    RoutineSurvey,
)
from check_app_errors_skill.errors import SurveyPartError
from check_app_errors_skill.log_scan import (
    TAIL_LINE_COUNT,
    TAIL_WINDOW_SECONDS,
    grep_commands,
    survey_logs,
)

SUPERVISOR_SOCKET_ENV: Final[str] = "MINDS_SUPERVISOR_SOCKET"
SUPERVISOR_LOG_DIR: Final[Path] = Path("/var/log/supervisor")
# The program files supervisord's [include] reads, under the repo root.
SUPERVISOR_CONF_DIR: Final[Path] = Path("system/supervisord.conf.d")
# This module sits five directories below the repo root
# (.agents/skills/check-app-errors/python/check_app_errors_skill/).
_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[5]
# supervisord's own default for a program that names no exitcodes.
_DEFAULT_EXIT_CODES: Final[frozenset[int]] = frozenset({0})
EXIT_NOTHING_FOUND: Final[int] = 0
EXIT_FINDINGS: Final[int] = 1
EXIT_INCOMPLETE: Final[int] = 3
# The states whose time is counted from the last start. STOPPING has no time: supervisord's `stop` is the last
# exit, and nothing records when a stop began. Every other state counts from the last stop.
_STATES_SINCE_START: Final[frozenset[ProcessState]] = frozenset(
    {ProcessState.STARTING, ProcessState.RUNNING, ProcessState.BACKOFF}
)


@dataclass(frozen=True)
class Survey:
    """What each part found; a part that could not run is None, and its reason is in ``failures``."""

    programs: ProgramSurvey | None
    logs: LogSurvey | None
    routines: RoutineSurvey | None
    failures: tuple[str, ...]


def _seconds_in_state(info: Mapping[str, Any], state: ProcessState) -> int | None:
    if state is ProcessState.STOPPING:
        return None
    since = info.get("start") if state in _STATES_SINCE_START else info.get("stop")
    now = info.get("now")
    if not isinstance(since, int) or not isinstance(now, int) or since <= 0:
        return None
    return max(0, now - since)


def _program_name(info: Mapping[str, Any]) -> str:
    name, group = str(info.get("name", "")), str(info.get("group", ""))
    return name if group in ("", name) else f"{group}:{name}"


def read_expected_exit_codes(conf_dir: Path) -> dict[str, frozenset[int]]:
    """The ``exitcodes`` of each ``[program:<name>]`` section that names them; raises SurveyPartError when a
    program file cannot be read or parsed, names exit codes that are not integers, or the directory is missing."""
    if not conf_dir.is_dir():
        raise SurveyPartError(
            f"cannot read the program files: {conf_dir} is not a directory"
        )
    codes_by_program: dict[str, frozenset[int]] = {}
    for path in sorted(conf_dir.glob("*.conf")):
        # The inline comments supervisord's own parser strips (supervisor.options.UnhosedConfigParser).
        parser = configparser.ConfigParser(
            interpolation=None, strict=False, inline_comment_prefixes=(";", "#")
        )
        try:
            with path.open(encoding="utf-8") as conf:
                parser.read_file(conf)
        except (OSError, UnicodeDecodeError, configparser.Error) as error:
            raise SurveyPartError(
                f"cannot read the program file {path}: {error}"
            ) from error
        for section in parser.sections():
            value = parser[section].get("exitcodes")
            if not section.startswith("program:") or value is None:
                continue
            words = value.replace(",", " ").split()
            if not all(word.isdigit() for word in words):
                raise SurveyPartError(
                    f"{path} [{section}] names exitcodes={value!r}, not a list of integers"
                )
            codes_by_program[section.removeprefix("program:")] = frozenset(
                int(word) for word in words
            )
    return codes_by_program


def _expected_reason(
    info: Mapping[str, Any],
    state: ProcessState,
    expected_exit_codes: Mapping[str, frozenset[int]],
) -> ExpectedReason | None:
    match state:
        # Only a stop request leads to STOPPED: the shell parking an app with no window, the screen ending, or
        # supervisorctl stop.
        case ProcessState.STOPPED:
            return (
                ExpectedReason.STOPPED_ON_REQUEST
                if info.get("start")
                else ExpectedReason.NEVER_STARTED
            )
        case ProcessState.EXITED:
            codes = expected_exit_codes.get(
                str(info.get("name", "")), _DEFAULT_EXIT_CODES
            )
            if info.get("exitstatus") in codes:
                return ExpectedReason.EXPECTED_EXIT
            return None
        case _:
            return None


def survey_programs(
    socket_path: Path, expected_exit_codes: Mapping[str, frozenset[int]]
) -> ProgramSurvey:
    """Every program that is not RUNNING; raises SurveyPartError when supervisord cannot be asked."""
    try:
        infos = all_process_info(socket_path)
    except SupervisorUnreachableError as error:
        raise SurveyPartError(str(error)) from error
    problems = tuple(
        ProgramProblem(
            name=_program_name(info),
            state=state,
            exit_status=int(info.get("exitstatus", 0)),
            seconds_in_state=_seconds_in_state(info, state),
            spawn_error=str(info.get("spawnerr", "")),
            expected_reason=_expected_reason(info, state, expected_exit_codes),
        )
        for info, state in (
            (info, ProcessState(info.get("statename"))) for info in infos
        )
        if state is not ProcessState.RUNNING
    )
    return ProgramSurvey(program_count=len(infos), problems=problems)


def run_survey(
    socket_path: Path,
    supervisor_conf_dir: Path,
    log_dir: Path,
    read_routines: Callable[[], RoutineSurvey],
    now_epoch: float,
    is_rotated_included: bool,
    program_name: str | None,
) -> Survey:
    failures: list[str] = []
    programs: ProgramSurvey | None = None
    logs: LogSurvey | None = None
    routines: RoutineSurvey | None = None
    expected_exit_codes: dict[str, frozenset[int]] = {}
    try:
        expected_exit_codes = read_expected_exit_codes(supervisor_conf_dir)
    except SurveyPartError as error:
        # The programs are still listed, each held to supervisord's default exit code.
        failures.append(f"services: {error}")
    try:
        programs = survey_programs(socket_path, expected_exit_codes)
    except SurveyPartError as error:
        failures.append(f"services: {error}")
    try:
        logs = survey_logs(log_dir, is_rotated_included, program_name, now_epoch)
    except SurveyPartError as error:
        failures.append(f"logs: {error}")
    if logs is not None:
        failures.extend(f"logs: cannot read {reason}" for reason in logs.unreadable)
    try:
        routines = read_routines()
    except SurveyPartError as error:
        failures.append(f"routines: {error}")
    return Survey(
        programs=programs, logs=logs, routines=routines, failures=tuple(failures)
    )


def has_findings(survey: Survey) -> bool:
    return bool(
        (
            survey.programs is not None
            and any(
                problem.expected_reason is None for problem in survey.programs.problems
            )
        )
        or (survey.logs is not None and survey.logs.errors)
        or (survey.routines is not None and survey.routines.problems)
    )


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
    expected_count = sum(1 for problem in programs.problems if problem.expected_reason)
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
        for group in log_errors.groups:
            where = (
                f"line {group.first_line_number}"
                if group.count == 1
                else f"lines {group.first_line_number}-{group.last_line_number}"
            )
            lines.append(
                f"    {group.kind:<5}  x{group.count:,}  {where}  {group.text}"
            )
        if log_errors.hidden_group_count:
            lines.append(
                f"    ... {log_errors.hidden_group_count} more distinct matching lines not shown; every matching line:"
            )
            lines.extend(
                f"      {command}" for command in grep_commands(log_errors.path)
            )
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
            f"Last run: {problem.last_run_text}.{never_worked}"
        )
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
        lines.extend(f"  {failure}" for failure in survey.failures)
    elif exit_code == EXIT_FINDINGS:
        lines.append(f"== Result: findings above (exit {exit_code}) ==")
    else:
        lines.append(f"== Result: nothing found (exit {exit_code}) ==")
    return "\n".join(lines)


def _read_workspace_routines(
    environ: Mapping[str, str], repo_root: Path
) -> RoutineSurvey:
    # The routines library loads pydantic and loguru, which an entry point imports only where they are used.
    from check_app_errors_skill import routine_health

    return routine_health.survey_routines(
        routine_health.workspace_routines_service(environ, repo_root)
    )


def main(
    argv: Sequence[str], environ: Mapping[str, str], log_dir: Path, repo_root: Path
) -> int:
    parser = argparse.ArgumentParser(
        description="Survey the supervised programs, their logs and the routines for errors."
    )
    parser.add_argument(
        "--rotated", action="store_true", help="also scan the rotated .log.N backups"
    )
    parser.add_argument(
        "--service",
        metavar="NAME",
        help="narrow the error lines and tails to this program's logs",
    )
    args = parser.parse_args(argv)
    survey = run_survey(
        socket_path=Path(environ.get(SUPERVISOR_SOCKET_ENV) or SUPERVISOR_SOCKET),
        supervisor_conf_dir=repo_root / SUPERVISOR_CONF_DIR,
        log_dir=log_dir,
        read_routines=lambda: _read_workspace_routines(environ, repo_root),
        now_epoch=time.time(),
        is_rotated_included=args.rotated,
        program_name=args.service,
    )
    print(format_report(survey, log_dir, args.rotated))
    return exit_code_of(survey)


def run() -> int:
    # The log sink is set here, in the process entry point, and never in main(): a test that calls main() would
    # otherwise leave the sink on the stream pytest captures for that test alone and closes after it.
    from imbue.imbue_common.logging import setup_logging

    # At the `routines` command's level, so the library's debug lines stay out of the report.
    setup_logging(level="INFO")
    return main(sys.argv[1:], os.environ, SUPERVISOR_LOG_DIR, _REPO_ROOT)


if __name__ == "__main__":
    sys.exit(run())

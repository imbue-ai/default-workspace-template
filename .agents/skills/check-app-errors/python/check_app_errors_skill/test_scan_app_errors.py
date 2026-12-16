"""The scan end to end: main() over a stand-in supervisord, a directory of logs and a workspace's routines."""

import contextlib
from pathlib import Path

import pytest
from app_error_scan.testing import (
    TRACEBACK_LINES,
    add_command_routine,
    process_info,
    run_routine,
    write_log,
)
from loguru import logger
from supervisord_client.testing import fake_supervisord

from check_app_errors_skill.scan_app_errors import main
from routines.paths import RoutinesPaths
from routines.service import RoutinesService


def test_a_workspace_with_problems_in_every_part_reports_each_and_exits_1(
    log_dir: Path,
    workspace_root: Path,
    routines_paths: RoutinesPaths,
    routines_service: RoutinesService,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_log(
        log_dir,
        "budget-stderr.log",
        ["Serving on port 8090", *TRACEBACK_LINES],
        age_seconds=60,
    )
    write_log(log_dir, "chat-stdout.log", ["ready"], age_seconds=600)
    add_command_routine(
        routines_service,
        "inbox-digest",
        "sh",
        "-c",
        'echo "gws: command not found" >&2; exit 127',
    )
    run_routine(routines_service, "inbox-digest")
    add_command_routine(
        routines_service,
        "receipts-sync",
        "sh",
        "-c",
        'echo "fatal: could not read the receipts folder"',
    )
    run_routine(routines_service, "receipts-sync")
    run_routine(routines_service, "receipts-sync")
    programs = [
        process_info("chat", "RUNNING", start=1),
        process_info("budget", "BACKOFF", start=100, now=160, exitstatus=1),
    ]

    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        exit_code = main(
            [],
            {
                "MINDS_SUPERVISOR_SOCKET": str(sock),
                "ROUTINES_REPO_ROOT": str(routines_paths.repo_root),
            },
            log_dir,
            workspace_root,
        )

    report = capsys.readouterr().out
    assert exit_code == 1
    assert (
        "== Services: 1 of 2 supervisord programs are not RUNNING, 0 of them as expected ==\n"
        "  budget  BACKOFF  exit status 1, for 1m" in report
    )
    assert (
        f"  {log_dir / 'budget-stderr.log'} (5 lines)\n    error  x1  line 2  Traceback ending in: KeyError: 'BUDGET_TOKEN'"
        in report
    )
    assert f"  {log_dir / 'chat-stdout.log'} (changed 10m ago)\n    | ready" in report
    assert (
        "inbox-digest (Inbox digest): Failing. Never worked yet; 1 failed try."
        in report
    )
    assert "It has never worked. Recent finished runs: 0 of 1 succeeded." in report
    report_lines = report.splitlines()
    receipts_index = next(
        index
        for index, line in enumerate(report_lines)
        if line.startswith("  receipts-sync (Receipts sync): ")
    )
    assert report_lines[receipts_index].endswith(
        " Recent finished runs: 2 of 2 succeeded; 2 of those logged failures."
    )
    assert report_lines[receipts_index + 1].startswith(
        "    its latest finished run succeeded, but its log reports failures ("
    )
    assert (
        report_lines[receipts_index + 2]
        == "      error  x1  line 1  fatal: could not read the receipts folder"
    )
    assert "(more: uv run --no-sync routines log inbox-digest " in report
    assert "    | gws: command not found" in report
    assert report.rstrip().endswith("== Result: findings above (exit 1) ==")


def test_a_healthy_workspace_exits_0_with_its_expected_stopped_and_exited_programs_listed(
    log_dir: Path, workspace_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_log(log_dir, "chat-stdout.log", ["ready"], age_seconds=60)
    programs = [
        process_info("chat", "RUNNING", start=1),
        process_info("env-converge", "EXITED", start=1, stop=2, exitstatus=3),
        process_info("screen-xorg", "STOPPED"),
    ]

    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        # The routines are the repo root's own, as no environment variable names another.
        exit_code = main(
            ["--service", "chat"],
            {"MINDS_SUPERVISOR_SOCKET": str(sock)},
            log_dir,
            workspace_root,
        )

    report = capsys.readouterr().out
    assert exit_code == 0
    assert (
        "2 of 3 supervisord programs are not RUNNING, 2 of them as expected" in report
    )
    assert "  screen-xorg  STOPPED  exit status 0  (expected: never started)" in report
    assert "== Routines: there are none ==" in report
    assert report.rstrip().endswith("== Result: nothing found (exit 0) ==")


def test_the_scan_leaves_the_log_sinks_as_it_found_them(
    log_dir: Path, workspace_root: Path
) -> None:
    """A sink set inside main() would stay on the stream pytest captures for this test and closes after it,
    and a warning logged by any later test would then fail on that stream."""
    seen: list[str] = []
    sink_id = logger.add(
        lambda message: seen.append(message.record["message"]), level="WARNING"
    )
    try:
        with fake_supervisord(getAllProcessInfo=lambda: []) as sock:
            main([], {"MINDS_SUPERVISOR_SOCKET": str(sock)}, log_dir, workspace_root)
        logger.warning("logged after the scan")
    finally:
        # Already gone when the scan replaced the sinks, which is what the assertion reports.
        with contextlib.suppress(ValueError):
            logger.remove(sink_id)

    assert "logged after the scan" in seen

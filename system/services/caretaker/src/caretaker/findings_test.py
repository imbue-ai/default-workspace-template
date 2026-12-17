import json
import os
import shutil
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from app_error_scan.log_scan import survey_logs
from app_error_scan.program_states import survey_programs
from app_error_scan.testing import add_command_routine
from app_error_scan.testing import process_info
from app_error_scan.testing import run_routine
from app_error_scan.testing import survey_live_logs
from app_error_scan.testing import write_log
from caretaker.findings import SUCCEEDS_WITH_FAILURES_FINGERPRINT
from caretaker.findings import find_disk_findings
from caretaker.findings import find_log_findings
from caretaker.findings import find_memory_findings
from caretaker.findings import find_process_findings
from caretaker.findings import find_quiet_routine_findings
from caretaker.findings import find_routine_findings
from caretaker.findings import find_service_findings
from caretaker.findings import gather_findings
from caretaker.state import FindingKind
from caretaker.testing import TEST_NOW
from disk_headroom.space import DiskSpace
from disk_headroom.warning_level import DEFAULT_DISK_WARNING_FREE_GB
from disk_headroom.warning_level import GIB
from disk_headroom.warning_level import MAX_DISK_WARNING_FREE_GB
from disk_headroom.warning_level import RESOURCE_GAUGE_SETTINGS_PATH
from oom_priority.leftovers import read_process_facts
from oom_priority.testing import write_fake_process
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.service import build_service
from supervisord_client.testing import fake_supervisord


def _disk(free_gb: float, quota_free_gb: float | None = None) -> DiskSpace:
    free = int(free_gb * GIB)
    quota_free = None if quota_free_gb is None else int(quota_free_gb * GIB)
    workspace_free = free if quota_free is None else min(free, quota_free)
    return DiskSpace(
        total=20 * GIB + workspace_free,
        used=20 * GIB,
        free=workspace_free,
        filesystem_free=free,
        quota_free=quota_free,
    )


def _write_at(path: Path, text: str, age: timedelta) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    written_at = (TEST_NOW - age).timestamp()
    os.utime(path, (written_at, written_at))


def test_only_programs_down_when_they_should_be_running_are_findings() -> None:
    programs = [
        process_info("chat", "RUNNING", start=1),
        process_info("notes", "FATAL", start=1, spawnerr="Exited too quickly"),
        process_info("news-fetcher", "BACKOFF", start=1),
        process_info("weather", "EXITED", start=1, stop=2, exitstatus=1),
        process_info("env-converge", "EXITED", start=1, stop=2, exitstatus=3),
        process_info("screen-xorg", "STOPPED"),
        process_info("files", "STOPPED", start=1, stop=2),
        process_info("budget", "STARTING", start=1),
    ]
    with fake_supervisord(getAllProcessInfo=lambda: programs) as socket_path:
        survey = survey_programs(socket_path, {"env-converge": frozenset((0, 3))})

    findings = find_service_findings(survey)

    # Never started, stopped on request, an exit its section allows, or on its way up: none is a problem.
    assert [(finding.key, finding.fingerprint) for finding in findings] == [
        ("service:notes", "FATAL"),
        ("service:news-fetcher", "BACKOFF"),
        ("service:weather", "EXITED"),
    ]


def test_a_service_supervisord_gave_up_on_is_a_finding_even_when_the_program_files_cannot_be_read(
    tmp_path: Path,
) -> None:
    programs = [process_info("notes", "FATAL", start=1), process_info("weather", "EXITED", start=1, exitstatus=1)]
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    with fake_supervisord(getAllProcessInfo=lambda: programs) as socket_path:
        findings = gather_findings(
            tmp_path,
            socket_path,
            log_dir,
            build_service(RoutinesPaths(repo_root=tmp_path), {}),
            (),
            RoutineId("caretaker"),
            TEST_NOW - timedelta(days=7),
            (),
        ).findings

    # With no program files, each program is held to supervisord's default exit code of 0.
    assert [finding.key for finding in findings if finding.kind is FindingKind.SERVICE] == [
        "service:notes",
        "service:weather",
    ]


def test_a_broken_routine_is_a_finding_and_the_caretakers_own_never_is(caretaker_workspace: Path) -> None:
    routines_directory = caretaker_workspace / "system" / "routines"
    (routines_directory / "inbox-digest.toml").write_text('title = "Inbox digest"\nwhat = "Sums up the inbox."\n')
    (routines_directory / "caretaker.toml").write_text("not a definition\n")
    rows = build_service(RoutinesPaths(repo_root=caretaker_workspace), {}).listing().routines
    assert {row.routine_id for row in rows} == {"inbox-digest", "caretaker"}

    findings = find_routine_findings(rows, RoutineId("caretaker"))

    assert [(finding.key, finding.fingerprint) for finding in findings] == [("routine:inbox-digest", "BROKEN")]


def test_a_routine_that_keeps_succeeding_while_its_log_reports_failures_is_a_routine_finding(
    caretaker_workspace: Path,
) -> None:
    service = build_service(RoutinesPaths(repo_root=caretaker_workspace), {})
    add_command_routine(service, "receipts-sync", "sh", "-c", 'echo "error: gmail token expired"')
    add_command_routine(service, "daily-backup", "sh", "-c", 'echo "backed up 3 files"')
    # The check's own routine, whose log can quote what it found, is never a finding of its own.
    add_command_routine(service, "nightly-check", "sh", "-c", 'echo "succeeded: the sync failed"')
    for _ in range(2):
        run_routine(service, "receipts-sync")
        run_routine(service, "nightly-check")
    run_routine(service, "daily-backup")

    findings = find_quiet_routine_findings(service, service.listing().routines, RoutineId("nightly-check"))

    (finding,) = findings
    assert (finding.key, finding.kind, finding.fingerprint) == (
        "routine:receipts-sync",
        FindingKind.ROUTINE,
        SUCCEEDS_WITH_FAILURES_FINGERPRINT,
    )
    assert finding.summary.endswith(": error: gmail token expired")


def test_a_roomy_disk_the_workspace_shares_with_its_machine_is_no_finding_however_full_it_reads() -> None:
    # A docker workspace on its machine's disk: 256 of 295 GB used, nearly all of it by what else the machine holds.
    shared = DiskSpace(total=295 * GIB, used=256 * GIB, free=39 * GIB, filesystem_free=39 * GIB, quota_free=None)

    assert find_disk_findings(shared, DEFAULT_DISK_WARNING_FREE_GB) == ()


def test_the_disk_is_a_finding_at_the_gauges_level_naming_the_space_left_and_the_level() -> None:
    assert find_disk_findings(_disk(free_gb=5.1), 5.0) == ()

    (low,) = find_disk_findings(_disk(free_gb=3.2), 5.0)
    (critical,) = find_disk_findings(_disk(free_gb=0.8), 5.0)
    (quota_bound,) = find_disk_findings(_disk(free_gb=40, quota_free_gb=2.5), 5.0)

    assert low.summary == "Only 3.2 GB of disk space is left, at or below the 5 GB the resource gauge warns at"
    assert (low.fingerprint, critical.fingerprint) == ("LOW", "CRITICAL")
    assert quota_bound.summary == (
        "Only 2.5 GB of disk space is left (the cloud machine's disk quota is what runs out first), "
        "at or below the 5 GB the resource gauge warns at"
    )


def test_the_disk_is_no_finding_while_the_user_has_the_gauges_disk_warning_off() -> None:
    assert find_disk_findings(_disk(free_gb=0.1), None) == ()


def test_the_check_judges_the_disk_by_the_level_the_gauges_settings_hold(tmp_path: Path) -> None:
    if shutil.disk_usage(tmp_path).free / GIB >= MAX_DISK_WARNING_FREE_GB:
        pytest.skip("this machine's disk has more room than any level the gauge takes")
    settings = tmp_path / RESOURCE_GAUGE_SETTINGS_PATH
    settings.parent.mkdir(parents=True)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()

    def disk_keys() -> list[str]:
        with fake_supervisord(getAllProcessInfo=lambda: []) as socket_path:
            findings = gather_findings(
                tmp_path,
                socket_path,
                log_dir,
                build_service(RoutinesPaths(repo_root=tmp_path), {}),
                (),
                RoutineId("caretaker"),
                TEST_NOW,
                (),
            ).findings
        return [finding.key for finding in findings if finding.kind is FindingKind.DISK]

    settings.write_text(json.dumps({"version": 1, "disk_warning_free_gb": MAX_DISK_WARNING_FREE_GB}))
    assert disk_keys() == ["disk"]
    settings.write_text(json.dumps({"version": 1, "disk_warning_free_gb": None}))
    assert disk_keys() == []


def test_only_hard_errors_written_since_the_last_note_are_gathered(tmp_path: Path) -> None:
    since = datetime.now(tz=timezone.utc) - timedelta(days=7)
    fresh = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    stale = (datetime.now() - timedelta(days=9)).strftime("%Y-%m-%d %H:%M:%S")
    week = timedelta(days=7).total_seconds()
    write_log(tmp_path, "notes-stderr.log", [f"{fresh} ERROR could not open the notes store"], 60)
    write_log(tmp_path, "old-stderr.log", [f"{stale} ERROR disk"], 60)
    write_log(tmp_path, "chat-stderr.log", [f"{fresh} INFO fetch failed: timed out, keeping last copy"], 60)
    # A line with no date counts by when its log was written.
    write_log(tmp_path, "undated-stderr.log", ["Traceback (most recent call last):", "KeyError: 'x'"], 60)
    write_log(tmp_path, "undated-old-stderr.log", ["ERROR long ago"], week * 2)

    (finding,) = find_log_findings(survey_live_logs(tmp_path), since)

    assert finding.fingerprint == "notes-stderr.log undated-stderr.log"
    assert finding.is_for_weekly_note
    (tmp_path / "quiet").mkdir()
    assert find_log_findings(survey_live_logs(tmp_path / "quiet"), since) == ()


def _ledger_line(record_type: str, age: timedelta) -> str:
    return json.dumps({"timestamp": (TEST_NOW - age).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "type": record_type}) + "\n"


def test_the_memory_guards_ledger_is_gathered_only_when_the_guard_stopped_something_since_the_last_note(
    tmp_path: Path,
) -> None:
    ledger = tmp_path / "shed.jsonl"
    since = TEST_NOW - timedelta(days=7)
    assert find_memory_findings(ledger, since) == ()

    old_shed = _ledger_line("process_shed", timedelta(days=9))
    _write_at(ledger, old_shed, timedelta(days=9))
    assert find_memory_findings(ledger, since) == ()

    # A chat stopped on purpose, and the cleanup after it, are not the guard's stops.
    deliberate = _ledger_line("memory_stop", timedelta(hours=3)) + _ledger_line(
        "memory_stop_cleaned", timedelta(hours=2)
    )
    _write_at(ledger, old_shed + deliberate, timedelta(hours=2))
    assert find_memory_findings(ledger, since) == ()

    _write_at(ledger, old_shed + deliberate + _ledger_line("process_shed", timedelta(hours=1)), timedelta(hours=1))
    (finding,) = find_memory_findings(ledger, since)
    assert finding.is_for_weekly_note


def test_an_old_traceback_in_a_log_still_written_to_is_told_once(tmp_path: Path) -> None:
    """A traceback carries no date, so only where the last note's scan stopped keeps it from being told again."""
    since = datetime.now(tz=timezone.utc) - timedelta(days=7)
    log = write_log(tmp_path, "news-stderr.log", ["Traceback (most recent call last):", "KeyError: 'x'"], 60)
    first = survey_logs(tmp_path, False, None, datetime.now().timestamp(), ())
    assert [finding.key for finding in find_log_findings(first, since)] == ["log-errors"]

    with log.open("a") as handle:
        handle.write("GET /feed 200\n")
    after_the_note = survey_logs(tmp_path, False, None, datetime.now().timestamp(), first.positions)
    assert find_log_findings(after_the_note, since) == ()

    with log.open("a") as handle:
        handle.write("ERROR could not reach the feed\n")
    later = survey_logs(tmp_path, False, None, datetime.now().timestamp(), first.positions)
    (finding,) = find_log_findings(later, since)
    assert "could not reach the feed" in finding.summary


def test_processes_left_behind_and_zombies_are_each_one_finding_fingerprinted_by_their_pids(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    write_fake_process(proc, 1, 1, comm="sh", argv=["sh", "-c", "tail -f /dev/null & wait"])
    write_fake_process(proc, 27, 27, comm="sshd", ppid=1, argv=["sshd: /usr/sbin/sshd -D"])
    write_fake_process(proc, 401, 401, comm="mngr", ppid=1, argv=["mngr", "observe"])
    write_fake_process(proc, 500, 500, comm="python3", ppid=1, argv=["python3", "-m", "browser.service"])
    write_fake_process(proc, 501, 501, comm="pulseaudio", ppid=500, state="Z", argv=[])

    findings = find_process_findings(read_process_facts(proc), frozenset(), frozenset())

    assert [(finding.key, finding.kind, finding.fingerprint) for finding in findings] == [
        ("processes:leftover", FindingKind.LEFTOVER_PROCESSES, "401 500"),
        ("processes:zombies", FindingKind.ZOMBIE_PROCESSES, "500:501"),
    ]
    assert findings[1].summary == (
        "1 finished processes were never collected by their parent: 501 pulseaudio (parent 500: python3 -m "
        "browser.service)"
    )
    assert not find_process_findings(read_process_facts(tmp_path / "no-proc"), frozenset(), frozenset())

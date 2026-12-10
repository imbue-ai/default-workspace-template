import os
from datetime import timedelta
from pathlib import Path

from caretaker.findings import find_disk_findings
from caretaker.findings import find_log_findings
from caretaker.findings import find_memory_findings
from caretaker.findings import find_routine_findings
from caretaker.findings import find_service_findings
from caretaker.testing import TEST_NOW
from disk_headroom.space import DiskSpace
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.service import build_service

_SUPERVISOR_STATUS = """\
chat                             RUNNING   pid 812, uptime 3 days, 4:10:22
notes                            FATAL     Exited too quickly (process log may have details)
news-fetcher                     BACKOFF   Exited too quickly (process log may have details)
screen-stack:screen-xorg         STOPPED   Not started
weather                          EXITED    Dec 09 11:02 PM
"""


def _disk(used: int, free: int) -> DiskSpace:
    return DiskSpace(total=used + free, used=used, free=free, filesystem_free=free, quota_free=None)


def _write_at(path: Path, text: str, age: timedelta) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    written_at = (TEST_NOW - age).timestamp()
    os.utime(path, (written_at, written_at))


def test_only_programs_supervisord_gave_up_on_or_keeps_restarting_are_findings() -> None:
    findings = find_service_findings(_SUPERVISOR_STATUS)

    # A program that is stopped or that exited was not left crashing, so neither is a problem.
    assert [(finding.key, finding.fingerprint) for finding in findings] == [
        ("service:notes", "FATAL"),
        ("service:news-fetcher", "BACKOFF"),
    ]
    assert find_service_findings("unix:///var/run/supervisor.sock no such file\n") == ()


def test_a_broken_routine_is_a_finding_and_the_caretakers_own_never_is(caretaker_workspace: Path) -> None:
    routines_directory = caretaker_workspace / "system" / "routines"
    (routines_directory / "inbox-digest.toml").write_text('title = "Inbox digest"\nwhat = "Sums up the inbox."\n')
    (routines_directory / "caretaker.toml").write_text("not a definition\n")
    rows = build_service(RoutinesPaths(repo_root=caretaker_workspace), {}).listing().routines
    assert {row.routine_id for row in rows} == {"inbox-digest", "caretaker"}

    findings = find_routine_findings(rows, RoutineId("caretaker"))

    assert [(finding.key, finding.fingerprint) for finding in findings] == [("routine:inbox-digest", "BROKEN")]


def test_the_disk_is_a_finding_from_the_threshold_up_and_a_worse_one_past_each_band() -> None:
    assert find_disk_findings(_disk(used=84, free=16), 85) == ()

    (at_threshold,) = find_disk_findings(_disk(used=85, free=15), 85)
    (same_band,) = find_disk_findings(_disk(used=89, free=11), 85)
    (next_band,) = find_disk_findings(_disk(used=91, free=9), 85)

    assert at_threshold.fingerprint == same_band.fingerprint
    assert next_band.fingerprint != same_band.fingerprint
    assert find_disk_findings(_disk(used=0, free=0), 85) == ()


def test_only_error_logs_written_since_the_last_note_with_error_output_are_gathered(tmp_path: Path) -> None:
    since = TEST_NOW - timedelta(days=7)
    _write_at(tmp_path / "notes-stderr.log", "Traceback (most recent call last):\n", timedelta(days=1))
    _write_at(tmp_path / "chat-stderr.log", "listening on 8000\n", timedelta(days=1))
    _write_at(tmp_path / "old-stderr.log", "ERROR: disk\n", timedelta(days=9))
    _write_at(tmp_path / "notes-stdout.log", "error in the output log\n", timedelta(days=1))

    (finding,) = find_log_findings(tmp_path, since)

    assert finding.fingerprint == "notes-stderr.log"
    assert finding.is_for_weekly_note
    assert find_log_findings(tmp_path / "missing", since) == ()


def test_the_memory_guards_ledger_is_gathered_only_when_it_grew_since_the_last_note(tmp_path: Path) -> None:
    ledger = tmp_path / "shed.jsonl"
    since = TEST_NOW - timedelta(days=7)
    assert find_memory_findings(ledger, since) == ()

    _write_at(ledger, '{"name": "chromium"}\n', timedelta(days=9))
    assert find_memory_findings(ledger, since) == ()

    _write_at(ledger, '{"name": "chromium"}\n{"name": "node"}\n', timedelta(hours=2))
    (finding,) = find_memory_findings(ledger, since)
    assert finding.is_for_weekly_note

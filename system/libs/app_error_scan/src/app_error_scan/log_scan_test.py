"""The error-line scan and the recent tails, over a directory of real log files."""

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app_error_scan.data_types import LineKind, LogPosition, LogSurvey
from app_error_scan.errors import SurveyPartError
from app_error_scan.log_scan import (
    _TAIL_READ_BYTES,
    MAX_GROUPS_PER_KIND,
    MAX_LINE_CHARS,
    TAIL_LINE_COUNT,
    survey_logs,
)
from app_error_scan.testing import (
    TRACEBACK_LINES,
    survey_live_logs,
    write_log,
)

_HOUR = 3600.0


def test_a_traceback_and_soft_failure_prose_are_found_and_told_apart(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "budget-stderr.log",
        ["Serving on port 8090", *TRACEBACK_LINES],
        age_seconds=60,
    )
    write_log(
        log_dir,
        "inbox-sync-stdout.log",
        [
            "synced 3 messages",
            "fetch failed: connection refused; keeping last copy",
            "synced 0 messages",
        ],
        age_seconds=120,
    )
    write_log(log_dir, "notes-stdout.log", ["all good"], age_seconds=180)

    survey = survey_live_logs(log_dir)

    assert survey.scanned_log_count == 3
    budget, inbox = survey.errors
    assert budget.path == log_dir / "budget-stderr.log"
    # The exception's own line matches no pattern; it names the traceback's entry, at the header's line.
    assert [
        (group.kind, group.text, group.first_line_number) for group in budget.groups
    ] == [
        (LineKind.ERROR, "Traceback ending in: KeyError: 'BUDGET_TOKEN'", 2),
    ]
    (group,) = inbox.groups
    assert (group.kind, group.first_line_number, inbox.total_lines) == (
        LineKind.SOFT,
        2,
        3,
    )
    assert survey.unreadable == ()


def test_a_homemade_scripts_lowercase_error_levels_are_hard_errors_but_fields_and_prose_naming_error_are_not(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "receipts-sync-stdout.log",
        [
            "error: could not open the receipts folder",
            "fatal: not a git repository",
            "2026-12-05 10:00:00 [error] upload rejected",
            'ts=2026-12-05T10:00:00Z level=error msg="quota exceeded"',
            "2026-12-05 10:00:00 error could not reach the mail server",
            "2026-12-05T10:00:00.000Z\terror\tupload rejected",
            "run finished: errors=0 error_rate=0.0 on_error=retry",
            "Warnings: 0, Errors: 0",
            "Response(status=200, error=None, Error=None)",
            "error=None retries=0",
            '{"ok": true, "error": null}',
            "sync complete, no error",
            "registered exception handler",
            "cache unreadable (permission denied)",
            "gmail token expired, falling back to the cached inbox",
            "synced 12 receipts",
        ],
        age_seconds=60,
    )

    (receipts,) = survey_live_logs(log_dir).errors

    assert [(group.kind, group.first_line_number) for group in receipts.groups] == [
        (LineKind.ERROR, 6),
        (LineKind.ERROR, 5),
        (LineKind.ERROR, 4),
        (LineKind.ERROR, 3),
        (LineKind.ERROR, 2),
        (LineKind.ERROR, 1),
        (LineKind.SOFT, 15),
        (LineKind.SOFT, 14),
    ]


def test_a_failure_word_naming_a_field_that_counts_zero_is_not_a_soft_failure(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "instagram-dm-alerts-stdout.log",
        [
            'sent=3 failed=2 {"failed": 0}',
            "synced 12 emails, 10 failed",
            "fetch failed ",
            "Failed to connect to the mail server",
            '{"status": "failed" , "failures": 3}',
            "failed_uploads=0.5",
            "item 7 skipped",
            "upload failed: 0x80004005",
            'new-message check: {"new_messages": 0, "alerts": 0, "sent": 0, "failed": 0, "removed": 0}',
            "sent=3 failed=0 skipped=0",
            "{'failed': 0, 'refused': 0}",
            "failures: 0, failed_uploads = 0, failedLogins=0",
            "synced 12 emails, 0 failed, 0 skipped",
            "sent 3 failed 0",
        ],
        age_seconds=60,
    )

    (alerts,) = survey_live_logs(log_dir).errors

    assert [(group.kind, group.first_line_number) for group in alerts.groups] == [
        (LineKind.SOFT, line_number) for line_number in range(8, 0, -1)
    ]


def test_a_zero_before_a_failure_word_does_not_hide_the_count_a_separator_gives_it(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "sender-stdout.log",
        ["sent=0 failed=3", "0 failed: connection reset", "sent=0 failed=0"],
        age_seconds=60,
    )

    (sender,) = survey_live_logs(log_dir).errors

    assert [(group.kind, group.first_line_number) for group in sender.groups] == [
        (LineKind.SOFT, 2),
        (LineKind.SOFT, 1),
    ]


def test_a_capitalized_error_is_a_hard_error_only_with_a_colon_after_it(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "screen-session-stderr.log",
        [
            "mngr create: Error: Pre-command script(s) failed for 'create':",
            "TypeError: Cannot read properties of undefined (reading 'id')",
            "(xfwm4:53058): dbind-WARNING **: 14:47:05.726: AT-SPI: Error retrieving accessibility bus address: "
            "org.freedesktop.DBus.Error.ServiceUnknown: The name org.a11y.Bus was not provided by any .service files",
            "[  8956.051] (EE) dbus-core: error connecting to system bus: org.freedesktop.DBus.Error.FileNotFound",
            "(xfdesktop:37484): libxfce4ui-WARNING **: 14:37:29.978: ICE I/O Error",
        ],
        age_seconds=60,
    )

    (session,) = survey_live_logs(log_dir).errors

    assert [(group.kind, group.first_line_number) for group in session.groups] == [
        (LineKind.ERROR, 2),
        (LineKind.ERROR, 1),
    ]


def test_ten_thousand_repeats_collapse_to_one_group_with_their_count_and_line_numbers(
    log_dir: Path,
) -> None:
    repeats = [
        f"2026-11-{1 + index // 1000:02d} 10:00:{index % 60:02d},123 WARNING fetch failed, keeping last"
        for index in range(10_000)
    ]
    write_log(
        log_dir, "news-stderr.log", ["starting", *repeats, "idle"], age_seconds=60
    )

    survey = survey_live_logs(log_dir)

    (news,) = survey.errors
    (group,) = news.groups
    assert (
        group.count,
        group.first_line_number,
        group.last_line_number,
        news.total_lines,
    ) == (10_000, 2, 10_001, 10_002)
    # The entry shows the newest occurrence, timestamp and all, so a stale repeat is told from a fresh one.
    assert group.text == repeats[-1]
    assert (
        group.first_written_at == datetime(2026, 11, 1, 10, 0, 0, 123000).astimezone()
    )
    # A timestamp naming no offset is the machine's local time, as the program that wrote it saw it.
    assert (
        group.newest_written_at
        == datetime(2026, 11, 10, 10, 0, 39, 123000).astimezone()
    )


def test_each_entry_is_dated_by_its_newest_occurrence_and_a_traceback_by_its_header(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "sync-stderr.log",
        [
            "2026-12-05T10:00:00Z ERROR sync aborted",
            "2026-12-05T12:00:00.5+01:00 ERROR sync aborted",
            "[2026-12-05 09:30:00,250] Traceback (most recent call last):",
            '  File "/home/user/workspace/sync.py", line 3, in <module>',
            "ValueError: bad cursor",
            "2026-13-01 10:00:00 ERROR a month that does not exist",
            "ERROR no time at all",
        ],
        age_seconds=60,
    )

    (sync,) = survey_live_logs(log_dir).errors

    assert [(group.count, group.newest_written_at) for group in sync.groups] == [
        (1, None),
        (1, None),
        (1, datetime(2026, 12, 5, 9, 30, 0, 250000).astimezone()),
        (2, datetime(2026, 12, 5, 12, 0, 0, 500000, timezone(timedelta(hours=1)))),
    ]
    assert sync.groups[2].text == "Traceback ending in: ValueError: bad cursor"


def test_rotated_backups_are_scanned_only_when_asked(log_dir: Path) -> None:
    write_log(log_dir, "budget-stderr.log", ["Serving on port 8090"], age_seconds=60)
    write_log(
        log_dir, "budget-stderr.log.1", TRACEBACK_LINES, age_seconds=3 * 24 * _HOUR
    )

    live_only = survey_live_logs(log_dir)
    with_rotated = survey_logs(
        log_dir, is_rotated_included=True, program_name=None, now_epoch=time.time()
    )

    assert (live_only.scanned_log_count, live_only.errors) == (1, ())
    assert with_rotated.scanned_log_count == 2
    assert [errors.path.name for errors in with_rotated.errors] == [
        "budget-stderr.log.1"
    ]


def test_only_logs_changed_in_the_last_day_have_their_tails_read_newest_first(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "older-stdout.log",
        [f"line {index}" for index in range(20)],
        age_seconds=2 * _HOUR,
    )
    write_log(
        log_dir, "newer-stdout.log", ["started", "fetched 0 items"], age_seconds=60
    )
    write_log(log_dir, "stale-stdout.log", ["last words"], age_seconds=25 * _HOUR)
    write_log(log_dir, "empty-stderr.log", [], age_seconds=30)

    survey = survey_live_logs(log_dir)

    assert [(tail.path.name, tail.lines) for tail in survey.tails] == [
        ("newer-stdout.log", ("started", "fetched 0 items")),
        ("older-stdout.log", ("line 15", "line 16", "line 17", "line 18", "line 19")),
    ]
    assert 2 * _HOUR - 5 <= survey.tails[1].seconds_since_change <= 2 * _HOUR + 5


@pytest.mark.parametrize(
    ("line_bytes", "whole_line_count"),
    [
        # The read from the end holds three and a half lines: it starts inside one, which is left out.
        (_TAIL_READ_BYTES * 2 // 7, 3),
        # The read holds exactly four lines: it starts where one starts, which is whole and shown.
        (_TAIL_READ_BYTES // 4, 4),
    ],
)
def test_a_log_of_huge_lines_tails_only_whole_lines_never_one_cut_by_the_read(
    log_dir: Path, line_bytes: int, whole_line_count: int
) -> None:
    # Each line is "entry NN " plus padding and its newline, line_bytes in all.
    lines = [f"entry {index:02d} {'x' * (line_bytes - 10)}" for index in range(20)]
    write_log(log_dir, "importer-stdout.log", lines, age_seconds=60)

    survey = survey_live_logs(log_dir)

    (tail,) = survey.tails
    assert whole_line_count < TAIL_LINE_COUNT
    assert tail.lines == tuple(
        f"{line[:MAX_LINE_CHARS]}..." for line in lines[-whole_line_count:]
    )


def test_a_program_filter_keeps_only_that_programs_logs(log_dir: Path) -> None:
    write_log(log_dir, "chat-stderr.log", TRACEBACK_LINES, age_seconds=60)
    write_log(log_dir, "chat-stderr.log.2", TRACEBACK_LINES, age_seconds=60)
    write_log(log_dir, "chat-indexer-stderr.log", TRACEBACK_LINES, age_seconds=60)
    write_log(log_dir, "budget-stderr.log", TRACEBACK_LINES, age_seconds=60)

    survey = survey_logs(
        log_dir, is_rotated_included=True, program_name="chat", now_epoch=time.time()
    )
    in_group = survey_logs(
        log_dir,
        is_rotated_included=False,
        program_name="apps:chat",
        now_epoch=time.time(),
    )

    assert sorted(errors.path.name for errors in survey.errors) == [
        "chat-stderr.log",
        "chat-stderr.log.2",
    ]
    # The name supervisorctl prints for a program in a group finds the same logs.
    assert [errors.path.name for errors in in_group.errors] == ["chat-stderr.log"]
    with pytest.raises(SurveyPartError, match="no log of a program named 'ghost'"):
        survey_logs(
            log_dir,
            is_rotated_included=False,
            program_name="ghost",
            now_epoch=time.time(),
        )


def test_each_kind_is_capped_on_its_own_so_errors_cannot_hide_soft_failures(
    log_dir: Path,
) -> None:
    errors = [f"ERROR: job {index} aborted" for index in range(MAX_GROUPS_PER_KIND + 2)]
    write_log(
        log_dir, "importer-stdout.log", ["item 7 skipped", *errors], age_seconds=60
    )

    survey = survey_live_logs(log_dir)

    (importer,) = survey.errors
    shown_errors = [group for group in importer.groups if group.kind is LineKind.ERROR]
    assert len(shown_errors) == MAX_GROUPS_PER_KIND
    assert shown_errors[0].text == f"ERROR: job {MAX_GROUPS_PER_KIND + 1} aborted"
    assert importer.groups[-1].text == "item 7 skipped"
    assert importer.hidden_group_count == 2


def test_each_traceback_is_named_by_its_exception_and_its_frames_are_not_scanned(
    log_dir: Path,
) -> None:
    other_traceback = [
        "Traceback (most recent call last):",
        '  File "/home/user/workspace/system/apps/budget/sync.py", line 40, in fetch',
        '    raise SyncFailed("the bank refused the token")',
        "budget.sync.SyncFailed: the bank refused the token",
    ]
    write_log(
        log_dir,
        "budget-stderr.log",
        [*TRACEBACK_LINES, "retrying", *other_traceback, *TRACEBACK_LINES],
        age_seconds=60,
    )

    survey = survey_live_logs(log_dir)

    (budget,) = survey.errors
    assert [
        (group.text, group.count, group.first_line_number, group.last_line_number)
        for group in budget.groups
    ] == [
        ("Traceback ending in: KeyError: 'BUDGET_TOKEN'", 2, 1, 10),
        (
            "Traceback ending in: budget.sync.SyncFailed: the bank refused the token",
            1,
            6,
            6,
        ),
    ]


def test_a_loguru_traceback_is_named_by_its_exception_like_a_plain_one(
    log_dir: Path,
) -> None:
    loguru_traceback = [
        "ERROR    | budget.sync:run:9 - the sync stopped",
        "Traceback (most recent call last):",
        "",
        '> File "/home/user/workspace/system/apps/budget/sync.py", line 7, in run',
        "    share(total, 0)",
        "    └ <function share at 0x102d994e0>",
        "",
        '  File "/home/user/workspace/system/apps/budget/sync.py", line 5, in share',
        "    return total / people",
        "           │       └ 0",
        "           └ 120",
        "",
        "ZeroDivisionError: division by zero",
    ]
    write_log(
        log_dir,
        "budget-stderr.log",
        [*loguru_traceback, *TRACEBACK_LINES],
        age_seconds=60,
    )

    survey = survey_live_logs(log_dir)

    (budget,) = survey.errors
    assert [(group.text, group.first_line_number) for group in budget.groups] == [
        ("Traceback ending in: KeyError: 'BUDGET_TOKEN'", 14),
        ("Traceback ending in: ZeroDivisionError: division by zero", 2),
        ("ERROR    | budget.sync:run:9 - the sync stopped", 1),
    ]


def test_an_exception_group_is_named_by_its_own_exception_and_the_next_line_still_scanned(
    log_dir: Path,
) -> None:
    # As Python prints an ExceptionGroup: boxed and indented throughout, sub-exceptions included.
    exception_group_traceback = [
        "  + Exception Group Traceback (most recent call last):",
        '  |   File "/home/user/workspace/system/apps/budget/server.py", line 30, in serve',
        "  |     async with anyio.create_task_group() as group:",
        "  | ExceptionGroup: unhandled errors in a TaskGroup (2 sub-exceptions)",
        "  +-+---------------- 1 ----------------",
        "    | Traceback (most recent call last):",
        '    |   File "/home/user/workspace/system/apps/budget/sync.py", line 2, in fetch',
        "    |     raise ValueError('bad value')",
        "    | ValueError: bad value",
        "    +---------------- 2 ----------------",
        "    | KeyError: 'k'",
        "    +------------------------------------",
    ]
    write_log(
        log_dir,
        "budget-stderr.log",
        [*exception_group_traceback, "ERROR: database is locked"],
        age_seconds=60,
    )

    survey = survey_live_logs(log_dir)

    (budget,) = survey.errors
    assert [(group.text, group.first_line_number) for group in budget.groups] == [
        ("ERROR: database is locked", 13),
        (
            "Traceback ending in: ExceptionGroup: unhandled errors in a TaskGroup (2 sub-exceptions)",
            1,
        ),
    ]


def test_an_indented_traceback_ends_at_its_own_exception_and_the_next_line_still_scanned(
    log_dir: Path,
) -> None:
    write_log(
        log_dir,
        "budget-stderr.log",
        [
            *(f"  {line}" for line in TRACEBACK_LINES),
            "ERROR: database is locked",
        ],
        age_seconds=60,
    )

    survey = survey_live_logs(log_dir)

    (budget,) = survey.errors
    assert [(group.text, group.first_line_number) for group in budget.groups] == [
        ("ERROR: database is locked", 5),
        ("Traceback ending in: KeyError: 'BUDGET_TOKEN'", 1),
    ]


def test_a_log_directory_that_cannot_be_listed_is_a_part_that_could_not_run(
    tmp_path: Path,
) -> None:
    with pytest.raises(SurveyPartError, match="cannot list"):
        survey_logs(
            tmp_path / "missing",
            is_rotated_included=False,
            program_name=None,
            now_epoch=time.time(),
        )


def _survey_resuming(log_dir: Path, earlier: tuple[LogPosition, ...]) -> LogSurvey:
    return survey_logs(log_dir, False, None, time.time(), earlier)


def _error_texts(survey: LogSurvey) -> list[str]:
    return [
        group.text
        for errors in survey.errors
        for group in errors.groups
        if group.kind is LineKind.ERROR
    ]


def test_a_survey_resumed_from_an_earlier_one_reads_only_what_was_written_since(
    log_dir: Path,
) -> None:
    log = write_log(
        log_dir, "news-stderr.log", [*TRACEBACK_LINES, "listening"], age_seconds=60
    )
    first = _survey_resuming(log_dir, ())
    assert _error_texts(first) == ["Traceback ending in: KeyError: 'BUDGET_TOKEN'"]

    # Nothing new: the old traceback is not read again.
    assert _survey_resuming(log_dir, first.positions).errors == ()

    with log.open("a") as handle:
        handle.write("ERROR could not reach the feed\n")
    resumed = _survey_resuming(log_dir, first.positions)

    assert _error_texts(resumed) == ["ERROR could not reach the feed"]
    (errors,) = resumed.errors
    assert (errors.is_resumed, errors.total_lines) == (True, 1)


def test_a_rotated_or_truncated_log_is_read_from_its_start_again(log_dir: Path) -> None:
    log = write_log(log_dir, "news-stderr.log", ["ERROR the first one"], age_seconds=60)
    earlier = _survey_resuming(log_dir, ()).positions

    # supervisord's rotation renames the file and opens a new one at the same path.
    log.rename(log_dir / "news-stderr.log.1")
    write_log(log_dir, "news-stderr.log", ["ERROR after rotation"], age_seconds=60)
    assert _error_texts(_survey_resuming(log_dir, earlier)) == ["ERROR after rotation"]

    rotated_positions = _survey_resuming(log_dir, ()).positions
    log_dir.joinpath("news-stderr.log").write_text("ERROR\n")
    assert _error_texts(_survey_resuming(log_dir, rotated_positions)) == ["ERROR"]


def test_a_line_still_being_written_is_read_whole_by_the_next_survey(
    log_dir: Path,
) -> None:
    log = write_log(log_dir, "news-stderr.log", ["ok"], age_seconds=60)
    with log.open("a") as handle:
        handle.write("ERROR could not")
    first = _survey_resuming(log_dir, ())
    (position,) = first.positions
    assert position.offset == len("ok\n")
    # Not counted half-written, so it is not told twice.
    assert first.errors == ()

    with log.open("a") as handle:
        handle.write(" reach the feed\n")

    assert _error_texts(_survey_resuming(log_dir, first.positions)) == [
        "ERROR could not reach the feed"
    ]

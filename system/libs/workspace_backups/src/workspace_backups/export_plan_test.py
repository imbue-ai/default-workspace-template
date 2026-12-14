import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from workspace_backups.errors import ExportPlanError
from workspace_backups.export_plan import (
    ENTRY_DIRECTORY,
    ENTRY_FILE,
    ENTRY_OTHER,
    ENTRY_SYMLINK,
    FileDump,
    ListingEntry,
    RestoreBatch,
    directory_totals,
    pattern_matching_only,
    plan_export,
    read_compact_listing,
    write_compact_listing,
)

_MIB = 1024 * 1024
_BATCH_BYTES = 256 * _MIB
_BIG_FILE_BYTES = 64 * _MIB
_MAX_PATTERNS = 2000


def _directory(path: str) -> ListingEntry:
    return ListingEntry(ENTRY_DIRECTORY, 0, path, 0, "")


def _file(path: str, size_bytes: int) -> ListingEntry:
    return ListingEntry(
        ENTRY_FILE, size_bytes, path, 0o640, "2026-11-28T14:07:26.645579266-08:00"
    )


def _plan(
    entries: list[ListingEntry],
    batch_bytes: int = _BATCH_BYTES,
    big_file_bytes: int = _BIG_FILE_BYTES,
    max_patterns: int = _MAX_PATTERNS,
) -> list[RestoreBatch | FileDump]:
    return list(
        plan_export(lambda: iter(entries), batch_bytes, big_file_bytes, max_patterns)
    )


def test_a_tree_that_fits_one_batch_is_one_batch_of_its_top_entries() -> None:
    plan = _plan(
        [
            _directory("/workspace"),
            _file("/workspace/README.md", 2000),
            _directory("/workspace/src"),
            _file("/workspace/src/main.py", 5000),
            _directory("/.mngr"),
            _file("/.mngr/env", 300),
            _file("/notes.txt", 40),
            ListingEntry(ENTRY_SYMLINK, 0, "/link", 0, ""),
        ]
    )

    assert plan == [RestoreBatch(("/workspace", "/.mngr", "/notes.txt", "/link"), 7340)]


def test_a_directory_larger_than_a_batch_is_split_into_its_subdirectories_and_its_own_entries() -> (
    None
):
    plan = _plan(
        [
            _directory("/data"),
            _directory("/data/a"),
            _file("/data/a/one.bin", 60),
            _directory("/data/b"),
            _file("/data/b/two.bin", 70),
            _file("/data/own.txt", 10),
            _directory("/small"),
            _file("/small/s.txt", 5),
        ],
        batch_bytes=100,
        big_file_bytes=80,
    )

    assert plan == [
        RestoreBatch(("/data/a",), 60),
        RestoreBatch(("/data/b", "/data/own.txt", "/small"), 85),
    ]


def test_no_batch_holds_more_than_a_batch_of_files() -> None:
    entries = [_directory("/logs")]
    entries.extend(_file(f"/logs/day-{day:03d}.log", 30) for day in range(10))

    plan = _plan(entries, batch_bytes=100, big_file_bytes=80)

    assert [step.size_bytes for step in plan] == [90, 90, 90, 30]
    assert [len(step.patterns) for step in plan if isinstance(step, RestoreBatch)] == [
        3,
        3,
        3,
        1,
    ]
    named = [
        pattern
        for step in plan
        if isinstance(step, RestoreBatch)
        for pattern in step.patterns
    ]
    assert named == [f"/logs/day-{day:03d}.log" for day in range(10)]


def test_a_large_file_of_a_split_directory_is_set_aside_with_its_mode_and_time() -> (
    None
):
    plan = _plan(
        [
            _directory("/media"),
            _file("/media/film.mkv", 500),
            _file("/media/cover.jpg", 20),
            _directory("/media/clips"),
            _file("/media/clips/a.mp4", 90),
        ],
        batch_bytes=100,
        big_file_bytes=80,
    )

    assert plan == [
        FileDump("/media/film.mkv", 500, 0o640, "2026-11-28T14:07:26.645579266-08:00"),
        RestoreBatch(("/media/cover.jpg",), 20),
        RestoreBatch(("/media/clips",), 90),
    ]


def test_a_large_file_inside_a_directory_that_fits_is_restored_with_it() -> None:
    plan = _plan(
        [_directory("/repo"), _file("/repo/pack.bin", 90), _file("/repo/index", 5)],
        batch_bytes=100,
        big_file_bytes=80,
    )

    assert plan == [RestoreBatch(("/repo",), 95)]


def test_a_directory_with_more_own_files_than_a_batch_may_name_is_cut_at_the_pattern_limit() -> (
    None
):
    entries = [
        _directory("/mail"),
        _directory("/mail/attachments"),
        _file("/mail/attachments/big.iso", 500),
    ]
    entries.extend(_file(f"/mail/message-{number:04d}", 1) for number in range(25))

    plan = _plan(entries, batch_bytes=100, big_file_bytes=80, max_patterns=10)

    batches = [step for step in plan if isinstance(step, RestoreBatch)]
    assert [len(batch.patterns) for batch in batches] == [10, 10, 5]
    assert [step for step in plan if isinstance(step, FileDump)] == [
        FileDump(
            "/mail/attachments/big.iso",
            500,
            0o640,
            "2026-11-28T14:07:26.645579266-08:00",
        )
    ]


def test_an_empty_directory_is_a_unit_of_its_own_and_other_kinds_of_entry_are_left_out() -> (
    None
):
    plan = _plan(
        [
            _directory("/big"),
            _file("/big/blob", 500),
            _directory("/big/empty"),
            ListingEntry(ENTRY_OTHER, 0, "/big/socket", 0, ""),
            ListingEntry(ENTRY_SYMLINK, 0, "/big/link", 0, ""),
        ],
        batch_bytes=100,
        big_file_bytes=80,
    )

    assert plan == [
        FileDump("/big/blob", 500, 0o640, "2026-11-28T14:07:26.645579266-08:00"),
        RestoreBatch(("/big/empty", "/big/link"), 0),
    ]


@pytest.mark.parametrize(
    ("path", "pattern"),
    [
        ("/plain/name.txt", "/plain/name.txt"),
        ("/we[i]rd dir*/a?b.txt", "/we\\[i]rd dir\\*/a\\?b.txt"),
        ("/back\\slash", "/back\\\\slash"),
        ("/#hash and $HOME", "/#hash and $HOME"),
        ("/ lead and trail ", "/ lead and trail "),
        ("/!bang", "/!bang"),
    ],
)
def test_a_pattern_names_a_path_with_every_special_character_escaped(
    path: str, pattern: str
) -> None:
    assert pattern_matching_only(path) == pattern


def test_a_pattern_takes_any_one_character_for_a_byte_the_listing_could_not_print() -> (
    None
):
    assert (
        pattern_matching_only("/caf\ufffd menu*/r\ufffdsum\ufffd.txt")
        == "/caf? menu\\*/r?sum?.txt"
    )


def test_a_large_file_whose_name_the_listing_could_not_print_is_restored_and_not_streamed() -> (
    None
):
    plan = _plan(
        [
            _directory("/media"),
            _file("/media/cover.jpg", 20),
            _file("/media/film-\ufffd.mkv", 500),
            _file("/media/notes.txt", 30),
            _file("/media/trailer.mkv", 90),
        ],
        batch_bytes=100,
        big_file_bytes=80,
    )

    assert plan == [
        RestoreBatch(("/media/cover.jpg",), 20),
        RestoreBatch(("/media/film-?.mkv",), 500),
        FileDump(
            "/media/trailer.mkv", 90, 0o640, "2026-11-28T14:07:26.645579266-08:00"
        ),
        RestoreBatch(("/media/notes.txt",), 30),
    ]


def test_the_totals_hold_every_directory_s_whole_tree_and_the_root_s() -> None:
    totals = directory_totals(
        [
            _directory("/a"),
            _directory("/a/b"),
            _file("/a/b/one", 7),
            _file("/a/two", 5),
            _directory("/empty"),
            _file("/top", 1),
        ]
    )

    assert totals == {"/": 13, "/a": 12, "/a/b": 7, "/empty": 0}


def test_a_listing_is_written_compactly_and_read_back() -> None:
    restic_lines = [
        json.dumps({"struct_type": "snapshot", "paths": ["/home/user"]}),
        json.dumps(
            {"struct_type": "node", "type": "dir", "path": "/a", "mode": 2147484157}
        ),
        json.dumps(
            {
                "struct_type": "node",
                "type": "file",
                "path": "/a/small",
                "size": 12,
                "mode": 420,
            }
        ),
        json.dumps(
            {
                "struct_type": "node",
                "type": "file",
                "path": "/a/big é",
                "size": 200,
                "mode": 0o100755,
                "mtime": "1975-01-01T00:00:00Z",
            }
        ),
        json.dumps({"struct_type": "node", "type": "symlink", "path": "/a/link"}),
        json.dumps({"struct_type": "node", "type": "socket", "path": "/a/sock"}),
        "{ not json",
        json.dumps(
            {"struct_type": "node", "type": "file", "path": "relative", "size": 1}
        ),
    ]
    out = io.StringIO()

    written = write_compact_listing(restic_lines, out, big_file_bytes=100)

    assert written == 5
    assert list(read_compact_listing(out.getvalue().splitlines())) == [
        ListingEntry(ENTRY_DIRECTORY, 0, "/a", 0, ""),
        ListingEntry(ENTRY_FILE, 12, "/a/small", 0, ""),
        ListingEntry(ENTRY_FILE, 200, "/a/big é", 0o755, "1975-01-01T00:00:00Z"),
        ListingEntry(ENTRY_SYMLINK, 0, "/a/link", 0, ""),
        ListingEntry(ENTRY_OTHER, 0, "/a/sock", 0, ""),
    ]


@pytest.mark.parametrize(
    "line", ["{ not json", '{"a": 1}', '["f", "12", "/a"]', '["f", 12]']
)
def test_a_line_the_listing_s_writer_did_not_write_cannot_be_planned_from(
    line: str,
) -> None:
    with pytest.raises(ExportPlanError):
        list(read_compact_listing([line]))


_PLAN_A_MILLION_ENTRIES: Final[str] = """
import json
import sys
import tracemalloc
from pathlib import Path

from workspace_backups.export_plan import ENTRY_DIRECTORY
from workspace_backups.export_plan import ENTRY_FILE
from workspace_backups.export_plan import ListingEntry
from workspace_backups.export_plan import RestoreBatch
from workspace_backups.export_plan import plan_export


def entries():
    # A thousand projects of a thousand small files each, made as they are read and never held.
    yield ListingEntry(ENTRY_DIRECTORY, 0, "/data", 0, "")
    for project in range(1000):
        base = f"/data/project-{project:04d}"
        for part in ("", "/node", "/node/package", "/node/package/contents"):
            yield ListingEntry(ENTRY_DIRECTORY, 0, base + part, 0, "")
        for number in range(1000):
            yield ListingEntry(ENTRY_FILE, 4096, f"{base}/node/package/contents/file-{number:04d}.dat", 0, "")


batches = 0
patterns = 0
largest = 0
# The interpreter's own count of what it holds: a child process starts with its parent's peak resident set as
# its own, so that peak would be the test run's.
tracemalloc.start()
for step in plan_export(entries, 256 * 1024 * 1024, 64 * 1024 * 1024, 2000):
    assert isinstance(step, RestoreBatch)
    batches += 1
    patterns += len(step.patterns)
    largest = max(largest, step.size_bytes)
_now_bytes, peak_bytes = tracemalloc.get_traced_memory()
Path(sys.argv[1]).write_text(json.dumps({
    "batches": batches,
    "patterns": patterns,
    "largest": largest,
    "peak_bytes": peak_bytes,
}))
"""


@pytest.mark.timeout(240)
def test_a_listing_of_a_million_entries_is_planned_within_a_fixed_memory_bound(
    tmp_path: Path,
) -> None:
    result_path = tmp_path / "result.json"
    # In an interpreter of its own: every allocation there is counted, which slows it and must count nothing of
    # this test run.
    subprocess.run(
        [sys.executable, "-c", _PLAN_A_MILLION_ENTRIES, str(result_path)],
        capture_output=True,
        text=True,
        check=True,
        timeout=230,
    )
    result = json.loads(result_path.read_text())

    # A thousand projects of 4,096,000 bytes each: one pattern apiece, 65 to a batch of 256 MiB.
    assert result["patterns"] == 1000
    assert result["batches"] == 16
    assert result["largest"] <= _BATCH_BYTES
    # The totals of five thousand directories and one batch's patterns come to under a mebibyte; a planner that
    # kept each of the million entries would hold over a hundred.
    assert result["peak_bytes"] < 8 * _MIB

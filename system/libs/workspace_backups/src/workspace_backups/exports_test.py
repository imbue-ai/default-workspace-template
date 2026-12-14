import os
import sys
from pathlib import Path

import pytest

from workspace_backups.errors import (
    ExportRunningError,
    NoRoomToExportError,
    UnknownExportError,
)
from workspace_backups.exports import (
    RESERVATION_SECONDS,
    BackupExportFailedError,
    BackupExports,
)
from workspace_backups.snapshots import BackupSnapshot

_SNAPSHOT = BackupSnapshot(
    snapshot_id="8d696d91c0ffee",
    time="2026-11-28T16:58:09.123456789-08:00",
    tags=(),
    total_size_bytes=351_244_073,
)
_OTHER_SNAPSHOT = BackupSnapshot(
    snapshot_id="5eb056ac0ddba11",
    time="2026-11-28T15:57:55Z",
    tags=(),
    total_size_bytes=None,
)

# A stand-in for the export program: it stages a file in its scratch space, writes what it was told to, and
# ends as it was told to. ``WAIT`` has it write its first bytes and then wait to be stopped.
_STAND_IN_PROGRAM = """
import os
import signal
import sys
import time
from pathlib import Path

arguments = sys.argv[1:]
scratch = Path(arguments[arguments.index("--scratch") + 1])
scratch.mkdir(parents=True)
(scratch / "staged").write_text(arguments[arguments.index("--snapshot") + 1])
sys.stdout.buffer.write(os.environ.get("STAND_IN_OUTPUT", "").encode())
sys.stdout.buffer.flush()
if os.environ.get("STAND_IN_MODE") == "WAIT":
    signal.pause()
sys.exit(int(os.environ.get("STAND_IN_EXIT", "0")))
"""


def _exports(tmp_path: Path) -> BackupExports:
    program = tmp_path / "stand_in_export.py"
    program.write_text(_STAND_IN_PROGRAM)
    # pytest's tmp_path is under a workspace's /tmp, which has less free space than an export needs.
    return BackupExports(
        scratch_root=tmp_path / "backup-export",
        program=(sys.executable, str(program)),
        needed_free_bytes=1,
    )


def test_a_reserved_export_is_taken_once(tmp_path: Path) -> None:
    exports = _exports(tmp_path)

    reservation = exports.reserve(_SNAPSHOT, 1000.0)
    taken = exports.take(reservation.export_id, 1030.0)
    taken_stream = exports.stream(taken, {})

    assert taken.snapshot == _SNAPSHOT
    with pytest.raises(UnknownExportError):
        exports.take(reservation.export_id, 1031.0)
    taken_stream.close()


def test_an_export_that_was_never_reserved_or_was_reserved_too_long_ago_cannot_be_taken(
    tmp_path: Path,
) -> None:
    exports = _exports(tmp_path)

    with pytest.raises(UnknownExportError):
        exports.take("never-reserved", 1000.0)

    reservation = exports.reserve(_SNAPSHOT, 1000.0)
    with pytest.raises(UnknownExportError):
        exports.take("an id no workspace makes: \u00e9", 1001.0)
    with pytest.raises(UnknownExportError):
        exports.take(reservation.export_id, 1000.0 + RESERVATION_SECONDS + 1)


def test_a_second_export_is_refused_while_one_is_reserved_and_while_one_runs(
    tmp_path: Path,
) -> None:
    exports = _exports(tmp_path)
    reservation = exports.reserve(_SNAPSHOT, 1000.0)

    with pytest.raises(ExportRunningError):
        exports.reserve(_OTHER_SNAPSHOT, 1010.0)

    running = exports.stream(exports.take(reservation.export_id, 1020.0), {})
    with pytest.raises(ExportRunningError):
        exports.reserve(_OTHER_SNAPSHOT, 2000.0)

    running.close()
    assert exports.reserve(_OTHER_SNAPSHOT, 2001.0).snapshot == _OTHER_SNAPSHOT


def test_a_reservation_nobody_fetched_gives_way_to_the_next(tmp_path: Path) -> None:
    exports = _exports(tmp_path)
    abandoned = exports.reserve(_SNAPSHOT, 1000.0)

    reservation = exports.reserve(_OTHER_SNAPSHOT, 1000.0 + RESERVATION_SECONDS + 1)

    assert reservation.export_id != abandoned.export_id
    with pytest.raises(UnknownExportError):
        exports.take(abandoned.export_id, 1000.0 + RESERVATION_SECONDS + 2)


def test_an_export_is_refused_when_the_scratch_space_has_too_little_room(
    tmp_path: Path,
) -> None:
    exports = BackupExports(
        scratch_root=tmp_path / "backup-export", needed_free_bytes=2**62
    )

    with pytest.raises(NoRoomToExportError, match="of free disk to prepare a download"):
        exports.reserve(_SNAPSHOT, 1000.0)

    # The refusal reserved nothing, so a workspace with room is not held by it.
    roomy = BackupExports(scratch_root=tmp_path / "backup-export", needed_free_bytes=1)
    assert roomy.reserve(_SNAPSHOT, 1000.0).snapshot == _SNAPSHOT


def test_reserving_removes_what_an_earlier_export_left_behind(tmp_path: Path) -> None:
    exports = _exports(tmp_path)
    leftover = tmp_path / "backup-export" / "an-old-export" / "stage" / "file"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("left by a shell that was restarted")

    exports.reserve(_SNAPSHOT, 1000.0)

    assert not leftover.exists()


def test_leftovers_are_removed_at_start_but_not_from_under_a_running_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAND_IN_OUTPUT", "PK-first-bytes")
    monkeypatch.setenv("STAND_IN_MODE", "WAIT")
    exports = _exports(tmp_path)
    leftover = tmp_path / "backup-export" / "an-old-export" / "stage" / "file"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("left by a shell that was restarted")

    exports.remove_leftovers()

    assert not leftover.exists()

    reservation = exports.reserve(_SNAPSHOT, 1000.0)
    stream = exports.stream(exports.take(reservation.export_id, 1001.0), {})
    assert next(stream) == b"PK-first-bytes"
    staged = tmp_path / "backup-export" / reservation.export_id / "staged"

    exports.remove_leftovers()

    assert staged.exists()
    stream.close()


def test_the_stream_is_the_program_s_output_and_its_scratch_space_is_gone_when_it_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAND_IN_OUTPUT", "PK-the-bytes-of-a-zip")
    exports = _exports(tmp_path)
    reservation = exports.reserve(_SNAPSHOT, 1000.0)

    stream = exports.stream(
        exports.take(reservation.export_id, 1001.0), {"RESTIC_PASSWORD": "pw-51c0"}
    )
    body = b"".join(stream)

    assert body == b"PK-the-bytes-of-a-zip"
    assert os.listdir(tmp_path / "backup-export") == []
    assert exports.reserve(_OTHER_SNAPSHOT, 1002.0).snapshot == _OTHER_SNAPSHOT


def test_a_program_that_fails_leaves_the_stream_unfinished_after_what_it_wrote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAND_IN_OUTPUT", "PK-half-a-zip")
    monkeypatch.setenv("STAND_IN_EXIT", "1")
    exports = _exports(tmp_path)
    reservation = exports.reserve(_SNAPSHOT, 1000.0)
    stream = exports.stream(
        exports.take(reservation.export_id, 1001.0), {"RESTIC_PASSWORD": "pw-51c0"}
    )

    assert next(stream) == b"PK-half-a-zip"
    with pytest.raises(BackupExportFailedError, match="8d696d91c0ffee did not finish"):
        next(stream)

    assert os.listdir(tmp_path / "backup-export") == []
    assert exports.reserve(_OTHER_SNAPSHOT, 1002.0).snapshot == _OTHER_SNAPSHOT


def test_closing_a_stream_ends_the_program_and_removes_its_scratch_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAND_IN_OUTPUT", "PK-first-bytes")
    monkeypatch.setenv("STAND_IN_MODE", "WAIT")
    exports = _exports(tmp_path)
    reservation = exports.reserve(_SNAPSHOT, 1000.0)
    stream = exports.stream(exports.take(reservation.export_id, 1001.0), {})

    assert next(stream) == b"PK-first-bytes"
    assert (
        tmp_path / "backup-export" / reservation.export_id / "staged"
    ).read_text() == "8d696d91c0ffee"

    stream.close()
    stream.close()

    assert os.listdir(tmp_path / "backup-export") == []
    assert list(stream) == []
    assert exports.reserve(_OTHER_SNAPSHOT, 1002.0).snapshot == _OTHER_SNAPSHOT


def test_closing_a_stream_that_never_started_frees_the_workspace_for_the_next_export(
    tmp_path: Path,
) -> None:
    exports = _exports(tmp_path)
    reservation = exports.reserve(_SNAPSHOT, 1000.0)
    stream = exports.stream(exports.take(reservation.export_id, 1001.0), {})

    stream.close()

    assert exports.reserve(_OTHER_SNAPSHOT, 1002.0).snapshot == _OTHER_SNAPSHOT

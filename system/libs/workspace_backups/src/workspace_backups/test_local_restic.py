"""The export and the listing against a local restic repository, with the real ``restic``.

Skipped where the ``restic`` binary is not installed (it ships in the workspace's image; a CI runner may not
have it).
"""

import io
import os
import stat
import subprocess
import sys
import threading
import zipfile
import zlib
from collections.abc import Buffer
from pathlib import Path

import pytest

from workspace_backups.errors import SnapshotsUnavailableError, UnknownSnapshotError
from workspace_backups.export import EXIT_FAILED, ExportFailedError, export_backup
from workspace_backups.snapshots import BackupSnapshotLister, list_backup_snapshots
from workspace_backups.testing import (
    LOCAL_REPOSITORY_PASSWORD,
    back_up_tree,
    fail_next_restores,
    init_local_repository,
    restic_wrapper_calls,
    write_restic_env,
)

pytestmark = pytest.mark.timeout(180)

_KIB = 1024
_BATCH_BYTES = 64 * _KIB
_BIG_FILE_BYTES = 32 * _KIB
_MAX_PATTERNS = 2000
# 1975-06-01: before the earliest time a zip holds.
_BEFORE_ZIP_TIME = 170_000_000
# The record a finished zip ends on, which a reader takes as the sign of a whole one.
_END_OF_ZIP_DIRECTORY = b"PK\x05\x06"


def _write(path: Path, size_bytes: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(size_bytes))


def _build_source_tree(source: Path) -> None:
    """A home tree in small: a directory that fits one batch, one that does not (with a file large enough to be
    streamed by itself, and more files of its own than fit one batch), names restic's patterns give a meaning
    to, an empty directory, a symbolic link, and a file dated before 1980."""
    _write(source / "docs" / "a.txt", 300)
    _write(source / "docs" / "nested" / "b.txt", 700)
    os.chmod(source / "docs" / "a.txt", 0o640)
    _write(source / "bin" / "tool", 200)
    os.chmod(source / "bin" / "tool", 0o755)
    for name in (
        "a?b.txt",
        "star*.txt",
        "back\\slash.txt",
        " lead.txt",
        "#hash.txt",
        "$HOME.txt",
        "!bang.txt",
    ):
        _write(source / "we[i]rd dir*" / name, 100)
    (source / "empty" / "inside").mkdir(parents=True)
    os.symlink("docs/a.txt", source / "link-to-a")
    _write(source / "old.txt", 50)
    os.utime(source / "old.txt", (_BEFORE_ZIP_TIME, _BEFORE_ZIP_TIME))
    _write(source / "big" / "blob.bin", 100 * _KIB)
    os.chmod(source / "big" / "blob.bin", 0o600)
    for number in range(4):
        _write(source / "big" / "part-a" / f"a{number}.bin", 10 * _KIB)
        _write(source / "big" / "part-b" / f"b{number}.bin", 12 * _KIB)
    for number in range(20):
        _write(source / "big" / f"own-{number:02d}.dat", 5 * _KIB)


def _unzip(archive_path: Path, target: Path) -> None:
    """Unpack a zip as the export wrote it: links as links, and each entry's mode."""
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.testzip() is None
        for info in archive.infolist():
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                destination = target / info.filename
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(archive.read(info).decode(), destination)
                continue
            extracted = Path(archive.extract(info, target))
            if not info.is_dir():
                os.chmod(extracted, mode & 0o777)


def _describe_tree(root: Path) -> dict[str, tuple[str, object]]:
    """Every entry under ``root``: what kind it is, with a file's bytes and mode, or a link's target."""
    described: dict[str, tuple[str, object]] = {}
    for directory, directory_names, file_names in os.walk(root):
        for name in directory_names + file_names:
            path = Path(directory) / name
            relative = str(path.relative_to(root))
            if path.is_symlink():
                described[relative] = ("link", os.readlink(path))
            elif path.is_dir():
                described[relative] = ("directory", None)
            else:
                described[relative] = (
                    "file",
                    (path.read_bytes(), path.stat().st_mode & 0o777),
                )
    return described


def _export_to(
    archive_path: Path, snapshot_id: str, scratch: Path, retry_wait_seconds: float = 0.0
) -> None:
    with zipfile.ZipFile(
        archive_path, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False
    ) as archive:
        export_backup(
            snapshot_id,
            scratch,
            archive,
            _BATCH_BYTES,
            _BIG_FILE_BYTES,
            _MAX_PATTERNS,
            threading.Event(),
            retry_wait_seconds,
        )


@pytest.fixture
def backed_up_source(
    tmp_path: Path, restic_wrapper_control: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, str]:
    """A source tree backed up into a local repository this process's restic reaches; the tree and the backup's
    id."""
    source = tmp_path / "source"
    _build_source_tree(source)
    env_values = init_local_repository(tmp_path / "repository")
    for key, value in env_values.items():
        monkeypatch.setenv(key, value)
    return source, back_up_tree(source, env_values, ())


def test_an_exported_backup_holds_what_the_backup_held(
    tmp_path: Path, backed_up_source: tuple[Path, str]
) -> None:
    source, snapshot_id = backed_up_source

    _export_to(tmp_path / "backup.zip", snapshot_id, tmp_path / "scratch")
    _unzip(tmp_path / "backup.zip", tmp_path / "unzipped")

    assert _describe_tree(tmp_path / "unzipped") == _describe_tree(source)
    with zipfile.ZipFile(tmp_path / "backup.zip") as archive:
        assert archive.getinfo("old.txt").date_time == (1980, 1, 1, 0, 0, 0)
        assert archive.getinfo("big/blob.bin").file_size == 100 * _KIB
        names = archive.namelist()
    assert len(names) == len(set(names))
    assert "empty/inside/" in names


def test_the_large_file_is_streamed_by_itself_and_the_rest_is_restored_in_batches(
    tmp_path: Path, backed_up_source: tuple[Path, str], restic_wrapper_control: Path
) -> None:
    _source, snapshot_id = backed_up_source

    _export_to(tmp_path / "backup.zip", snapshot_id, tmp_path / "scratch")

    calls = restic_wrapper_calls(restic_wrapper_control)
    dumps = [call for call in calls if " dump " in f" {call} "]
    restores = [call for call in calls if " restore " in f" {call} "]
    assert dumps == [f"--no-lock dump {snapshot_id} /big/blob.bin"]
    # The twenty files of the big directory's own hold 100 KiB, so they alone need two batches of 64 KiB.
    assert len(restores) >= 4
    assert all(
        call.startswith(f"--no-lock restore {snapshot_id} --target ")
        for call in restores
    )
    assert not any("blob.bin" in call for call in restores)
    assert any("--include /we\\[i]rd dir\\*" in call for call in restores)


def test_an_entry_whose_name_is_not_valid_utf_8_is_exported_from_a_directory_too_large_for_one_batch(
    tmp_path: Path, restic_wrapper_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    big = source / "big"
    big.mkdir(parents=True)
    # Latin-1 names, as an old archive unpacks them: restic lists the byte that is no UTF-8 as U+FFFD.
    small_name = os.fsencode(big) + b"/caf\xe9.txt"
    large_name = os.fsencode(big) + b"/r\xe9sum\xe9.bin"
    small_bytes = os.urandom(300)
    large_bytes = os.urandom(40 * _KIB)
    try:
        Path(os.fsdecode(small_name)).write_bytes(small_bytes)
        Path(os.fsdecode(large_name)).write_bytes(large_bytes)
    except OSError:
        pytest.skip("this filesystem takes no name that is not valid UTF-8")
    # A link to such a name has a target that is no valid UTF-8 either.
    os.symlink(b"caf\xe9.txt", os.fsencode(big) + b"/link-to-cafe")
    for number in range(4):
        _write(big / f"filler-{number}.bin", 10 * _KIB)
    env_values = init_local_repository(tmp_path / "repository")
    for key, value in env_values.items():
        monkeypatch.setenv(key, value)
    snapshot_id = back_up_tree(source, env_values, ())

    _export_to(tmp_path / "backup.zip", snapshot_id, tmp_path / "scratch")

    with zipfile.ZipFile(tmp_path / "backup.zip") as archive:
        assert archive.read("big/caf\ufffd.txt") == small_bytes
        assert archive.read("big/r\ufffdsum\ufffd.bin") == large_bytes
        link = archive.getinfo("big/link-to-cafe")
        assert stat.S_ISLNK(link.external_attr >> 16)
        assert archive.read(link) == b"caf\xe9.txt"
        assert len(archive.namelist()) == len(set(archive.namelist()))
    calls = restic_wrapper_calls(restic_wrapper_control)
    assert not any(" dump " in f" {call} " for call in calls)


class _MeasuringSink(io.RawIOBase):
    """A zip's destination that discards what it is given, and notes how much the scratch space holds each time
    it is written to."""

    def __init__(self, scratch: Path) -> None:
        super().__init__()
        self.scratch = scratch
        self.most_staged_bytes = 0

    def writable(self) -> bool:
        return True

    def write(self, data: Buffer) -> int:
        staged = sum(
            path.stat().st_size
            for path in self.scratch.rglob("*")
            if path.is_file() and not path.is_symlink() and path.name != "listing.jsonl"
        )
        self.most_staged_bytes = max(self.most_staged_bytes, staged)
        return memoryview(data).nbytes


def _deflated_size(data: bytes, level: int) -> int:
    """How many bytes ``data`` comes to as a zip entry deflated at ``level``."""
    deflating = zlib.compressobj(level, zlib.DEFLATED, -zlib.MAX_WBITS)
    return len(deflating.compress(data) + deflating.flush())


@pytest.mark.skipif(
    sys.version_info < (3, 13),
    reason="only from Python 3.13 can the level of an entry written as a stream be set",
)
def test_a_file_streamed_by_itself_is_deflated_at_the_level_of_the_rest_of_the_zip(
    tmp_path: Path, restic_wrapper_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = b"".join(
        b"line %d of notes that compress better the harder a zip tries\n" % number
        for number in range(3000)
    )
    source = tmp_path / "source"
    (source / "big").mkdir(parents=True)
    (source / "big" / "notes.txt").write_bytes(text)
    env_values = init_local_repository(tmp_path / "repository")
    for key, value in env_values.items():
        monkeypatch.setenv(key, value)
    snapshot_id = back_up_tree(source, env_values, ())

    _export_to(tmp_path / "backup.zip", snapshot_id, tmp_path / "scratch")

    assert f"--no-lock dump {snapshot_id} /big/notes.txt" in restic_wrapper_calls(
        restic_wrapper_control
    )
    with zipfile.ZipFile(tmp_path / "backup.zip") as archive:
        entry = archive.getinfo("big/notes.txt")
        assert archive.read(entry) == text
    assert _deflated_size(text, 1) != _deflated_size(text, 6)
    assert entry.compress_size == _deflated_size(text, 1)


def test_the_scratch_space_never_holds_more_than_one_batch_and_is_empty_of_batches_afterwards(
    tmp_path: Path, backed_up_source: tuple[Path, str]
) -> None:
    _source, snapshot_id = backed_up_source
    scratch = tmp_path / "scratch"
    sink = _MeasuringSink(scratch)

    with zipfile.ZipFile(
        sink, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False
    ) as archive:
        export_backup(
            snapshot_id,
            scratch,
            archive,
            _BATCH_BYTES,
            _BIG_FILE_BYTES,
            _MAX_PATTERNS,
            threading.Event(),
            0.0,
        )

    assert 0 < sink.most_staged_bytes <= _BATCH_BYTES
    assert not (scratch / "stage").exists()


def test_a_restic_that_fails_once_is_tried_again(
    tmp_path: Path, backed_up_source: tuple[Path, str], restic_wrapper_control: Path
) -> None:
    source, snapshot_id = backed_up_source
    fail_next_restores(restic_wrapper_control, 1)

    _export_to(tmp_path / "backup.zip", snapshot_id, tmp_path / "scratch")
    _unzip(tmp_path / "backup.zip", tmp_path / "unzipped")

    assert _describe_tree(tmp_path / "unzipped") == _describe_tree(source)
    restores = [
        call
        for call in restic_wrapper_calls(restic_wrapper_control)
        if " restore " in f" {call} "
    ]
    assert restores[0] == restores[1]


def test_a_restic_that_keeps_failing_ends_the_export(
    tmp_path: Path, backed_up_source: tuple[Path, str], restic_wrapper_control: Path
) -> None:
    _source, snapshot_id = backed_up_source
    fail_next_restores(restic_wrapper_control, 100)

    with pytest.raises(ExportFailedError, match="could not restore a batch"):
        _export_to(tmp_path / "backup.zip", snapshot_id, tmp_path / "scratch")

    restores = [
        call
        for call in restic_wrapper_calls(restic_wrapper_control)
        if " restore " in f" {call} "
    ]
    assert len(restores) == 4


def test_a_backup_the_repository_does_not_hold_ends_the_export(
    tmp_path: Path, backed_up_source: tuple[Path, str]
) -> None:
    with pytest.raises(ExportFailedError, match="could not list backup 0123abcd"):
        _export_to(tmp_path / "backup.zip", "0123abcd", tmp_path / "scratch")


def _export_program(snapshot_id: str, scratch: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "workspace_backups.export",
        "--snapshot",
        snapshot_id,
        "--scratch",
        str(scratch),
        "--batch-bytes",
        str(_BATCH_BYTES),
        "--big-file-bytes",
        str(_BIG_FILE_BYTES),
        "--retry-wait-seconds",
        "0",
    ]


def test_the_program_writes_the_zip_to_its_output_and_leaves_no_scratch_space(
    tmp_path: Path, backed_up_source: tuple[Path, str]
) -> None:
    source, snapshot_id = backed_up_source
    scratch = tmp_path / "scratch"

    with (tmp_path / "backup.zip").open("wb") as out:
        exported = subprocess.run(
            _export_program(snapshot_id, scratch), stdout=out, stderr=subprocess.PIPE
        )
    _unzip(tmp_path / "backup.zip", tmp_path / "unzipped")

    assert exported.returncode == 0, exported.stderr
    assert _describe_tree(tmp_path / "unzipped") == _describe_tree(source)
    assert not scratch.exists()


def test_the_program_ends_and_leaves_nothing_when_its_reader_goes_away(
    tmp_path: Path, backed_up_source: tuple[Path, str]
) -> None:
    _source, snapshot_id = backed_up_source
    scratch = tmp_path / "scratch"

    exporting = subprocess.Popen(
        _export_program(snapshot_id, scratch), stdout=subprocess.PIPE
    )
    assert exporting.stdout is not None
    first_bytes = exporting.stdout.read(4)
    exporting.stdout.close()
    exit_code = exporting.wait(timeout=120)

    assert first_bytes == b"PK\x03\x04"
    assert exit_code == EXIT_FAILED
    assert not scratch.exists()


def test_the_program_fails_and_leaves_nothing_when_restic_keeps_failing(
    tmp_path: Path, backed_up_source: tuple[Path, str], restic_wrapper_control: Path
) -> None:
    _source, snapshot_id = backed_up_source
    scratch = tmp_path / "scratch"
    fail_next_restores(restic_wrapper_control, 100)

    exported = subprocess.run(
        _export_program(snapshot_id, scratch), capture_output=True
    )

    assert exported.returncode == EXIT_FAILED
    assert b"could not restore a batch" in exported.stderr
    assert _END_OF_ZIP_DIRECTORY not in exported.stdout
    assert not scratch.exists()


def test_the_program_ends_its_zip_on_no_directory_when_it_fails_in_a_way_it_does_not_expect(
    tmp_path: Path,
) -> None:
    in_the_way = tmp_path / "a-file"
    in_the_way.write_text("where the scratch space's parent should be")

    exported = subprocess.run(
        _export_program("0123abcd", in_the_way / "scratch"), capture_output=True
    )

    assert exported.returncode != 0
    assert b"NotADirectoryError" in exported.stderr
    assert exported.stdout == b""


def test_the_backups_are_listed_newest_first_with_their_tags_and_sizes(
    tmp_path: Path, workspace_root: Path, restic_wrapper_control: Path
) -> None:
    source = tmp_path / "source"
    _write(source / "a.txt", 1000)
    env_values = init_local_repository(tmp_path / "repository")
    write_restic_env(workspace_root, env_values)
    first = back_up_tree(source, env_values, ("2026-11-28T10:00:00Z",))
    _write(source / "b.txt", 500)
    second = back_up_tree(
        source, env_values, ("pre-restore", "restored-from:2026-11-28T10:00:00Z")
    )

    snapshots = list_backup_snapshots(workspace_root)

    assert [snapshot.snapshot_id for snapshot in snapshots] == [second, first]
    assert snapshots[0].tags == ("pre-restore", "restored-from:2026-11-28T10:00:00Z")
    assert snapshots[1].tags == ("2026-11-28T10:00:00Z",)
    assert [snapshot.total_size_bytes for snapshot in snapshots] == [1500, 1000]
    assert snapshots[0].time > snapshots[1].time


def test_a_repository_the_credentials_do_not_open_cannot_be_listed_and_the_refusal_names_no_credential(
    tmp_path: Path, workspace_root: Path, restic_wrapper_control: Path
) -> None:
    env_values = init_local_repository(tmp_path / "repository")
    write_restic_env(
        workspace_root, {**env_values, "RESTIC_PASSWORD": "a-wrong-password-9d2b"}
    )

    with pytest.raises(SnapshotsUnavailableError) as refusal:
        list_backup_snapshots(workspace_root)

    assert "restic could not list the backups (exit " in str(refusal.value)
    assert "a-wrong-password-9d2b" not in str(refusal.value)
    assert LOCAL_REPOSITORY_PASSWORD not in str(refusal.value)
    assert str(tmp_path / "repository") not in str(refusal.value)


def _listings(control_directory: Path) -> int:
    return sum(
        1
        for call in restic_wrapper_calls(control_directory)
        if call == "--no-lock snapshots --json"
    )


def test_a_listing_is_kept_until_the_credentials_change_or_it_grows_old(
    tmp_path: Path, workspace_root: Path, restic_wrapper_control: Path
) -> None:
    source = tmp_path / "source"
    _write(source / "a.txt", 1000)
    env_values = init_local_repository(tmp_path / "repository")
    write_restic_env(workspace_root, env_values)
    snapshot_id = back_up_tree(source, env_values, ())
    lister = BackupSnapshotLister()

    listed = lister.list_snapshots(workspace_root, None, 1000.0)
    again = lister.list_snapshots(workspace_root, None, 1300.0)

    assert [snapshot.snapshot_id for snapshot in listed] == [snapshot_id]
    assert again == listed
    assert _listings(restic_wrapper_control) == 1

    lister.list_snapshots(workspace_root, None, 1601.0)
    assert _listings(restic_wrapper_control) == 2

    write_restic_env(workspace_root, {**env_values, "AN_UNUSED_VARIABLE": "1"})
    lister.list_snapshots(workspace_root, None, 1602.0)
    assert _listings(restic_wrapper_control) == 3


def test_a_listing_is_made_again_once_a_backup_ends(
    tmp_path: Path, workspace_root: Path, restic_wrapper_control: Path
) -> None:
    source = tmp_path / "source"
    _write(source / "a.txt", 1000)
    env_values = init_local_repository(tmp_path / "repository")
    write_restic_env(workspace_root, env_values)
    first = back_up_tree(source, env_values, ())
    events_directory = tmp_path / "events" / "backup"
    events_directory.mkdir(parents=True)
    events_path = events_directory / "events.jsonl"
    events_path.write_text(
        '{"timestamp": "2026-11-28T10:00:00Z", "type": "RESTIC_BACKUP_SUCCEEDED", "tick_id": "t1"}\n'
    )
    lister = BackupSnapshotLister()

    assert [
        s.snapshot_id
        for s in lister.list_snapshots(workspace_root, events_directory, 1000.0)
    ] == [first]
    second = back_up_tree(source, env_values, ())
    assert [
        s.snapshot_id
        for s in lister.list_snapshots(workspace_root, events_directory, 1001.0)
    ] == [first]

    with events_path.open("a") as events:
        events.write(
            '{"timestamp": "2026-11-28T11:00:00Z", "type": "RESTIC_BACKUP_SUCCEEDED", "tick_id": "t2"}\n'
        )

    assert [
        s.snapshot_id
        for s in lister.list_snapshots(workspace_root, events_directory, 1002.0)
    ] == [second, first]
    assert _listings(restic_wrapper_control) == 2


def test_a_backup_is_found_by_its_id_and_one_the_repository_does_not_hold_is_not(
    tmp_path: Path, workspace_root: Path, restic_wrapper_control: Path
) -> None:
    source = tmp_path / "source"
    _write(source / "a.txt", 1000)
    env_values = init_local_repository(tmp_path / "repository")
    write_restic_env(workspace_root, env_values)
    snapshot_id = back_up_tree(source, env_values, ())
    lister = BackupSnapshotLister()

    assert (
        lister.find_snapshot(workspace_root, None, 1000.0, snapshot_id).snapshot_id
        == snapshot_id
    )
    with pytest.raises(UnknownSnapshotError):
        lister.find_snapshot(workspace_root, None, 1000.0, "0" * 64)

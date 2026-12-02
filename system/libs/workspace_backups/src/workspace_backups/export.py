"""``backup-export``: one backup of the workspace, written to standard output as a zip while it is built.

``restic dump`` writes one file at a time and fetches each blob with a request of its own, which costs a round
trip to the storage for every small file. A restore fetches pack by pack and in parallel, so this program
restores the backup in batches of bounded size into scratch space (``export_plan``), adds each batch to the zip,
and deletes it before the next: the scratch space never holds more than the backup's listing and one batch.
``restic dump`` is kept for a single large file, whose blobs it does fetch in parallel.

The credentials come from the environment, as restic reads them. Every restic is run with ``--no-lock``, so it
never stands in the way of the backup service's forget and prune, and on one core, as the service runs its own.
The program uses the standard library and the restic binary alone.
"""

import argparse
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator, Sequence
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import Final

from workspace_backups.errors import ExportPlanError
from workspace_backups.export_plan import (
    FileDump,
    ListingEntry,
    RestoreBatch,
    plan_export,
    read_compact_listing,
    write_compact_listing,
)

DEFAULT_BATCH_BYTES: Final[int] = 256 * 1024 * 1024
DEFAULT_BIG_FILE_BYTES: Final[int] = 64 * 1024 * 1024
# Keeps one command's arguments well inside what the system allows.
DEFAULT_MAX_PATTERNS: Final[int] = 2000

EXIT_OK: Final[int] = 0
EXIT_FAILED: Final[int] = 1
EXIT_USAGE: Final[int] = 2

_LISTING_FILENAME: Final[str] = "listing.jsonl"
_STAGE_DIRNAME: Final[str] = "stage"
_RESTIC_ERRORS_FILENAME: Final[str] = "restic-errors.log"
# One core and one file read at a time, as the backup service runs its own restic.
_RESOURCE_LIMIT_ENV: Final[dict[str, str]] = {
    "GOMAXPROCS": "1",
    "RESTIC_READ_CONCURRENCY": "1",
}
_RESTORE_TIMEOUT_SECONDS: Final[float] = 1800.0
# A prune that ran meanwhile can move a pack an attempt had looked up; a new restic reads the index again.
_RESTORE_RETRIES: Final[int] = 3
DEFAULT_RETRY_WAIT_SECONDS: Final[float] = 15.0
_COPY_CHUNK_BYTES: Final[int] = 1024 * 1024
_ZIP_COMPRESS_LEVEL: Final[int] = 1
# Where a zip's entry keeps its own level: Python 3.13 gave the member a public name, and it has no other before.
_ENTRY_LEVEL_ATTRIBUTE: Final[str] = (
    "compress_level" if sys.version_info >= (3, 13) else "_compresslevel"
)
# The zip format holds no time before 1980.
_EARLIEST_ZIP_TIME: Final[tuple[int, int, int, int, int, int]] = (1980, 1, 1, 0, 0, 0)
_EXCESS_SUBSECOND_DIGITS: Final[re.Pattern[str]] = re.compile(r"(\.\d{6})\d+")
_ERROR_TAIL_CHARS: Final[int] = 2000
_LOGGER: Final[logging.Logger] = logging.getLogger("backup-export")


class ExportFailedError(Exception):
    """The backup could not be exported: restic failed, or the program was told to stop."""


def _restic_environment() -> dict[str, str]:
    return {**os.environ, **_RESOURCE_LIMIT_ENV}


def _tail_of(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[
            -_ERROR_TAIL_CHARS:
        ].strip()
    except OSError:
        return ""


def _list_backup(snapshot_id: str, scratch: Path, big_file_bytes: int) -> Path:
    """Write the backup's listing into the scratch space, in the planner's compact form."""
    listing_path = scratch / _LISTING_FILENAME
    errors_path = scratch / _RESTIC_ERRORS_FILENAME
    with (
        errors_path.open("wb") as errors,
        listing_path.open("w", encoding="utf-8") as out,
    ):
        listing = subprocess.Popen(
            ["restic", "--no-lock", "ls", snapshot_id, "--json"],
            stdout=subprocess.PIPE,
            stderr=errors,
            env=_restic_environment(),
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert listing.stdout is not None
        with listing.stdout:
            write_compact_listing(listing.stdout, out, big_file_bytes)
        exit_code = listing.wait()
    if exit_code != 0:
        raise ExportFailedError(
            f"restic could not list backup {snapshot_id} (exit {exit_code}): {_tail_of(errors_path)}"
        )
    return listing_path


def _entries_of(listing_path: Path) -> Iterator[ListingEntry]:
    with listing_path.open("r", encoding="utf-8") as lines:
        yield from read_compact_listing(lines)


def _restore_batch(
    snapshot_id: str,
    batch: RestoreBatch,
    stage: Path,
    errors_path: Path,
    stopping: threading.Event,
    retry_wait_seconds: float,
) -> None:
    """Restore one batch into ``stage``, trying a failed restic again a few times."""
    command = ["restic", "--no-lock", "restore", snapshot_id, "--target", str(stage)]
    for pattern in batch.patterns:
        command.extend(["--include", pattern])
    last_words = ""
    for attempt in range(_RESTORE_RETRIES + 1):
        if attempt > 0 and stopping.wait(retry_wait_seconds):
            break
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True)
        with errors_path.open("wb") as errors:
            try:
                restored = subprocess.run(
                    command,
                    stdout=subprocess.DEVNULL,
                    stderr=errors,
                    env=_restic_environment(),
                    timeout=_RESTORE_TIMEOUT_SECONDS,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                last_words = f"restic did not finish within {_RESTORE_TIMEOUT_SECONDS:.0f} seconds"
                continue
        if restored.returncode == 0:
            return
        last_words = f"exit {restored.returncode}: {_tail_of(errors_path)}"
        if stopping.is_set():
            break
    raise ExportFailedError(
        f"restic could not restore a batch of backup {snapshot_id} ({last_words})"
    )


def _archive_name(name: str) -> str:
    """A staged entry's name as a zip can hold it: each byte of a name that is not valid UTF-8 becomes U+FFFD."""
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _add_symlink(archive: zipfile.ZipFile, full_path: str, name: str) -> None:
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    # Read as bytes: a target need not be valid UTF-8, and the zip holds it as the backup does.
    archive.writestr(info, os.readlink(os.fsencode(full_path)))


def _add_staged_tree(
    archive: zipfile.ZipFile, stage: Path, written_directories: set[str]
) -> None:
    """Add what a batch restored to the zip: files, directories and symbolic links, and nothing a zip cannot
    hold. A directory is written once, however many batches restored into it."""
    for root, directory_names, file_names in os.walk(stage):
        relative_root = os.path.relpath(root, stage)
        for name in sorted(directory_names):
            full_path = os.path.join(root, name)
            archive_name = _archive_name(
                os.path.normpath(os.path.join(relative_root, name))
            )
            if os.path.islink(full_path):
                _add_symlink(archive, full_path, archive_name)
            elif archive_name not in written_directories:
                written_directories.add(archive_name)
                archive.write(full_path, archive_name + "/")
        for name in sorted(file_names):
            full_path = os.path.join(root, name)
            archive_name = _archive_name(
                os.path.normpath(os.path.join(relative_root, name))
            )
            if os.path.islink(full_path):
                _add_symlink(archive, full_path, archive_name)
            elif os.path.isfile(full_path):
                archive.write(full_path, archive_name)


def _zip_time_of(modified_at: str) -> tuple[int, int, int, int, int, int]:
    """A file's modification time as a zip holds one; the earliest a zip holds for one that does not parse or is
    before it."""
    try:
        parsed = datetime.fromisoformat(
            _EXCESS_SUBSECOND_DIGITS.sub(r"\1", modified_at)
        )
    except ValueError:
        return _EARLIEST_ZIP_TIME
    zip_time = (
        parsed.year,
        parsed.month,
        parsed.day,
        parsed.hour,
        parsed.minute,
        parsed.second,
    )
    return max(zip_time, _EARLIEST_ZIP_TIME)


def _dump_file(
    archive: zipfile.ZipFile, snapshot_id: str, dump: FileDump, errors_path: Path
) -> None:
    """Stream one large file from the repository into the zip."""
    info = zipfile.ZipInfo(
        dump.path.lstrip("/"), date_time=_zip_time_of(dump.modified_at)
    )
    info.compress_type = zipfile.ZIP_DEFLATED
    # An entry written through ``open`` is deflated at its own level and not the zip's.
    setattr(info, _ENTRY_LEVEL_ATTRIBUTE, _ZIP_COMPRESS_LEVEL)
    info.external_attr = (stat.S_IFREG | dump.permissions) << 16
    with errors_path.open("wb") as errors:
        dumping = subprocess.Popen(
            ["restic", "--no-lock", "dump", snapshot_id, dump.path],
            stdout=subprocess.PIPE,
            stderr=errors,
            env=_restic_environment(),
        )
        assert dumping.stdout is not None
        with dumping.stdout, archive.open(info, "w", force_zip64=True) as entry:
            shutil.copyfileobj(dumping.stdout, entry, _COPY_CHUNK_BYTES)
        exit_code = dumping.wait()
    if exit_code != 0:
        raise ExportFailedError(
            f"restic could not read {dump.path} of backup {snapshot_id} (exit {exit_code}): {_tail_of(errors_path)}"
        )


def export_backup(
    snapshot_id: str,
    scratch: Path,
    out: zipfile.ZipFile,
    batch_bytes: int,
    big_file_bytes: int,
    max_patterns: int,
    stopping: threading.Event,
    retry_wait_seconds: float,
) -> None:
    """Write the backup into ``out``, staging at most one batch at a time under ``scratch``.

    Raises ExportFailedError when restic fails for good or ``stopping`` is set, and ExportPlanError for a listing
    that cannot be planned from.
    """
    scratch.mkdir(parents=True, exist_ok=True)
    listing_path = _list_backup(snapshot_id, scratch, big_file_bytes)
    stage = scratch / _STAGE_DIRNAME
    errors_path = scratch / _RESTIC_ERRORS_FILENAME
    written_directories: set[str] = set()
    steps = plan_export(
        lambda: _entries_of(listing_path), batch_bytes, big_file_bytes, max_patterns
    )
    for step in steps:
        if stopping.is_set():
            raise ExportFailedError("The export was told to stop.")
        if isinstance(step, RestoreBatch):
            _restore_batch(
                snapshot_id, step, stage, errors_path, stopping, retry_wait_seconds
            )
            _add_staged_tree(out, stage, written_directories)
            shutil.rmtree(stage, ignore_errors=True)
        else:
            _dump_file(out, snapshot_id, step, errors_path)


def _discard_standard_output() -> None:
    """Point standard output nowhere, so that what is still to be flushed to it, at the latest as the
    interpreter exits, reaches no reader."""
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def _parse_arguments(arguments: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="backup-export",
        description="Write one backup of this workspace to standard output as a zip.",
    )
    parser.add_argument(
        "--snapshot", required=True, help="The id of the backup to export"
    )
    parser.add_argument(
        "--scratch", required=True, type=Path, help="The directory to stage batches in"
    )
    parser.add_argument(
        "--batch-bytes",
        type=int,
        default=DEFAULT_BATCH_BYTES,
        help="The most a batch holds",
    )
    parser.add_argument(
        "--big-file-bytes",
        type=int,
        default=DEFAULT_BIG_FILE_BYTES,
        help="The size from which a file of a directory too large for one batch is streamed by itself",
    )
    parser.add_argument(
        "--max-patterns",
        type=int,
        default=DEFAULT_MAX_PATTERNS,
        help="The most patterns one restic run is given",
    )
    parser.add_argument(
        "--retry-wait-seconds",
        type=float,
        default=DEFAULT_RETRY_WAIT_SECONDS,
        help="How long to wait before a batch whose restic failed is tried again",
    )
    return parser.parse_args(arguments)


def main(arguments: Sequence[str] | None = None) -> int:
    parsed = _parse_arguments(sys.argv[1:] if arguments is None else arguments)
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    if not 0 < parsed.big_file_bytes <= parsed.batch_bytes or parsed.max_patterns < 1:
        _LOGGER.error(
            "a big file is at most a batch, and a batch names at least one pattern"
        )
        return EXIT_USAGE
    stopping = threading.Event()

    def stop(_signal_number: int, _frame: FrameType | None) -> None:
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    scratch: Path = parsed.scratch
    try:
        with zipfile.ZipFile(
            sys.stdout.buffer,
            "w",
            zipfile.ZIP_DEFLATED,
            compresslevel=_ZIP_COMPRESS_LEVEL,
            allowZip64=True,
            strict_timestamps=False,
        ) as archive:
            is_exported = False
            try:
                export_backup(
                    parsed.snapshot,
                    scratch,
                    archive,
                    parsed.batch_bytes,
                    parsed.big_file_bytes,
                    parsed.max_patterns,
                    stopping,
                    parsed.retry_wait_seconds,
                )
                is_exported = True
            finally:
                # Closing the zip writes its directory, and a zip that ends on one reads as a whole backup.
                if not is_exported:
                    _discard_standard_output()
        sys.stdout.buffer.flush()
    except (ExportFailedError, ExportPlanError) as e:
        _LOGGER.error("%s", e)
        return EXIT_FAILED
    except BrokenPipeError:
        # Nothing reads the zip any more: the download was given up, or the shell that started it is gone.
        _discard_standard_output()
        return EXIT_FAILED
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

"""The exports a workspace's shell hands out: one reserved, then fetched once, and one at a time.

A download is a navigation, and a page cannot read why a navigation was refused. So a client first reserves an
export with a request of its own, which is refused in words it can show, and then fetches it: the fetch starts
the export program (``export``) as a process group of its own and passes its output on as it arrives.
"""

import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from loguru import logger
from pydantic import Field, PrivateAttr

from workspace_backups.errors import (
    ExportRunningError,
    NoRoomToExportError,
    UnknownExportError,
    WorkspaceBackupsError,
)
from workspace_backups.snapshots import BackupSnapshot

# Outside /home/user, so in no backup, and on disk, where /tmp is memory.
DEFAULT_EXPORT_SCRATCH_ROOT: Final[Path] = Path("/var/tmp/backup-export")
# How long an export stays reserved for a fetch that has not come.
RESERVATION_SECONDS: Final[float] = 60.0
# The listing and one batch fit well inside this.
NEEDED_FREE_BYTES: Final[int] = 1024 * 1024 * 1024
_CHUNK_BYTES: Final[int] = 256 * 1024
_EXPORT_LOG_FILENAME: Final[str] = "export-errors.log"
_LOG_TAIL_CHARS: Final[int] = 2000
_STOP_WAIT_SECONDS: Final[float] = 10.0


class BackupExportFailedError(WorkspaceBackupsError):
    """The export program ended without finishing the zip, so the response is left unfinished."""


class ExportReservation(FrozenModel):
    """An export a client reserved and has yet to fetch."""

    export_id: str = Field(description="Names the export to the fetch that takes it")
    snapshot: BackupSnapshot = Field(description="The backup to export")
    reserved_at: float = Field(
        description="When it was reserved, seconds since the epoch"
    )


def _free_bytes_at(path: Path) -> int:
    """The free disk where ``path`` is, or will be once it is made."""
    existing = path
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    return shutil.disk_usage(existing).free


class BackupExports(MutableModel):
    """Reserves and runs the exports of one workspace, one at a time."""

    scratch_root: Path = Field(
        frozen=True, description="The directory each export stages its batches under"
    )
    # own-process: deadline -- the export is ended, with every restic it started, the moment its reader goes away; a thread of the shell deep in a restore could not be stopped, and compressing a backup there would hold the shell's interpreter for the length of a download
    program: tuple[str, ...] = Field(
        default=(sys.executable, "-m", "workspace_backups.export"),
        frozen=True,
        description="The command of the export program, before its arguments",
    )

    needed_free_bytes: int = Field(
        default=NEEDED_FREE_BYTES,
        frozen=True,
        description="How much free disk the scratch space must have for an export to be reserved",
    )

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _reservation: ExportReservation | None = PrivateAttr(default=None)
    _is_running: bool = PrivateAttr(default=False)

    def remove_leftovers(self) -> None:
        """Remove what earlier exports left in the scratch space; nothing while one runs."""
        with self._lock:
            if not self._is_running:
                shutil.rmtree(self.scratch_root, ignore_errors=True)

    def reserve(self, snapshot: BackupSnapshot, now: float) -> ExportReservation:
        """Reserve the export of ``snapshot``.

        Raises ExportRunningError while another export is reserved or running, and NoRoomToExportError when the
        scratch space has too little room.
        """
        with self._lock:
            reserved = self._reservation
            if (
                reserved is not None
                and now - reserved.reserved_at > RESERVATION_SECONDS
            ):
                reserved = None
            if reserved is not None or self._is_running:
                raise ExportRunningError()
            shutil.rmtree(self.scratch_root, ignore_errors=True)
            free_bytes = _free_bytes_at(self.scratch_root)
            if free_bytes < self.needed_free_bytes:
                self._reservation = None
                raise NoRoomToExportError(free_bytes, self.needed_free_bytes)
            reservation = ExportReservation(
                export_id=secrets.token_urlsafe(18), snapshot=snapshot, reserved_at=now
            )
            self._reservation = reservation
            return reservation

    def take(self, export_id: str, now: float) -> ExportReservation:
        """The reserved export of that id, which from now on is running and cannot be taken again.

        Raises UnknownExportError for an id that was never reserved, was already taken, or ran out.
        """
        with self._lock:
            reserved = self._reservation
            if (
                reserved is None
                or not secrets.compare_digest(
                    reserved.export_id.encode("utf-8"),
                    export_id.encode("utf-8", "replace"),
                )
                or now - reserved.reserved_at > RESERVATION_SECONDS
            ):
                raise UnknownExportError()
            self._reservation = None
            self._is_running = True
            return reserved

    def stream(
        self, reservation: ExportReservation, restic_env: Mapping[str, str]
    ) -> "ExportStream":
        """The zip of a taken export, as the export program writes it; closing it ends the export."""
        return ExportStream(
            command=(
                *self.program,
                "--snapshot",
                reservation.snapshot.snapshot_id,
                "--scratch",
                str(self.scratch_root / reservation.export_id),
            ),
            snapshot_id=reservation.snapshot.snapshot_id,
            scratch=self.scratch_root / reservation.export_id,
            log_path=self.scratch_root
            / f"{reservation.export_id}.{_EXPORT_LOG_FILENAME}",
            restic_env=dict(restic_env),
            on_closed=self._finish_running,
        )

    def _finish_running(self) -> None:
        with self._lock:
            self._is_running = False


class ExportStream:
    """The output of one run of the export program, read a chunk at a time.

    The program starts at the first read. ``close`` ends it and every restic it started, removes its scratch
    space, and frees the workspace for the next export; it is safe to call more than once, and is what a server
    calls when the reader goes away. A read raises BackupExportFailedError, after whatever was passed on, when
    the program ends without finishing the zip.
    """

    def __init__(
        self,
        command: tuple[str, ...],
        snapshot_id: str,
        scratch: Path,
        log_path: Path,
        restic_env: Mapping[str, str],
        on_closed: Callable[[], None],
    ) -> None:
        self._command = command
        self._snapshot_id = snapshot_id
        self._scratch = scratch
        self._log_path = log_path
        self._restic_env = dict(restic_env)
        self._on_closed = on_closed
        self._process: subprocess.Popen[bytes] | None = None
        self._is_closed = False

    def __iter__(self) -> Iterator[bytes]:
        return self

    def __next__(self) -> bytes:
        if self._is_closed:
            raise StopIteration
        if self._process is None:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("wb") as log:
                # Unbuffered, so a read answers whatever has arrived: a read for a whole chunk would hold back
                # a slow export's bytes.
                self._process = subprocess.Popen(
                    list(self._command),
                    stdout=subprocess.PIPE,
                    stderr=log,
                    env={**os.environ, **self._restic_env},
                    start_new_session=True,
                    bufsize=0,
                )
        process = self._process
        assert process.stdout is not None
        chunk = process.stdout.read(_CHUNK_BYTES)
        if chunk:
            return chunk
        exit_code = process.wait()
        words = _without_values(_tail_of(self._log_path), self._restic_env)
        self.close()
        if exit_code != 0:
            logger.error(
                "The export of backup {} ended with exit {}: {}",
                self._snapshot_id,
                exit_code,
                words,
            )
            raise BackupExportFailedError(
                f"The export of backup {self._snapshot_id} did not finish."
            )
        raise StopIteration

    def close(self) -> None:
        if self._is_closed:
            return
        self._is_closed = True
        if self._process is not None:
            _stop_process_group(self._process)
        shutil.rmtree(self._scratch, ignore_errors=True)
        self._log_path.unlink(missing_ok=True)
        self._on_closed()


def _without_values(text: str, env_values: Mapping[str, str]) -> str:
    redacted = text
    for value in sorted(
        {value for value in env_values.values() if value}, key=len, reverse=True
    ):
        redacted = redacted.replace(value, "[redacted]")
    return redacted


def _tail_of(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[
            -_LOG_TAIL_CHARS:
        ].strip()
    except OSError:
        return ""


def _stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """End the export program and every restic it started, if any of them still runs."""
    if process.stdout is not None:
        process.stdout.close()
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=_STOP_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()

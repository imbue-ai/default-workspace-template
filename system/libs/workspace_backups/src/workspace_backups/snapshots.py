"""The backups a workspace's repository holds, listed by restic with the workspace's own credentials.

Retention keeps a repository to about ninety backups, so a listing is the whole of them. It is run with
``--no-lock``, so it never stands in the way of the backup service's forget and prune, which need the repository
to themselves. A listing is kept and served again until the credentials change, a tick of the backup service
ends, or it grows old.
"""

import json
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

from host_backup.restic import run_restic
from imbue.imbue_common.event_envelope import parse_iso_timestamp
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from pydantic import Field, PrivateAttr

from workspace_backups.credentials import read_restic_credentials, without_credentials
from workspace_backups.errors import SnapshotsUnavailableError, UnknownSnapshotError
from workspace_backups.runs import scan_recent_backup_ticks

# Inside the minute a client gives a request to a workspace.
LISTING_TIMEOUT_SECONDS: Final[float] = 45.0
LISTING_MAX_AGE_SECONDS: Final[float] = 600.0
_UNREADABLE_LISTING: Final[str] = (
    "restic listed the backups in a form this workspace cannot read."
)
_EARLIEST_INSTANT: Final[datetime] = datetime.min.replace(tzinfo=timezone.utc)


class BackupSnapshot(FrozenModel):
    """One backup of the workspace, as a client lists it."""

    snapshot_id: str = Field(description="The backup's id in the repository")
    time: str = Field(description="When the backup was taken, as restic prints it")
    tags: tuple[str, ...] = Field(description="The tags the backup carries")
    total_size_bytes: int | None = Field(
        description="How many bytes of files the backup holds; null where the backup does not say"
    )


def _snapshot_of(raw: object) -> BackupSnapshot | None:
    if not isinstance(raw, dict):
        return None
    snapshot_id = raw.get("id")
    time = raw.get("time")
    if not isinstance(snapshot_id, str) or not isinstance(time, str):
        return None
    tags = raw.get("tags")
    summary = raw.get("summary")
    size = summary.get("total_bytes_processed") if isinstance(summary, dict) else None
    return BackupSnapshot(
        snapshot_id=snapshot_id,
        time=time,
        tags=tuple(tag for tag in tags if isinstance(tag, str))
        if isinstance(tags, list)
        else (),
        total_size_bytes=size
        if isinstance(size, int) and not isinstance(size, bool)
        else None,
    )


def _instant_of(snapshot: BackupSnapshot) -> datetime:
    """When the backup was taken; the earliest instant there is for a time that does not parse."""
    return parse_iso_timestamp(snapshot.time) or _EARLIEST_INSTANT


def parse_restic_snapshots(listed_json: str) -> tuple[BackupSnapshot, ...]:
    """The backups ``restic snapshots --json`` printed, newest first.

    restic prints each time with the offset of the zone the workspace was in when the backup was taken, so the
    order is that of the instants the times name and not of their text. Raises SnapshotsUnavailableError for
    output that is no list.
    """
    try:
        raw_snapshots = json.loads(listed_json)
    except ValueError as e:
        raise SnapshotsUnavailableError(_UNREADABLE_LISTING) from e
    if not isinstance(raw_snapshots, list):
        raise SnapshotsUnavailableError(_UNREADABLE_LISTING)
    snapshots = [
        snapshot
        for snapshot in (_snapshot_of(raw) for raw in raw_snapshots)
        if snapshot is not None
    ]
    return tuple(sorted(snapshots, key=_instant_of, reverse=True))


def list_backup_snapshots(workspace_root: Path) -> tuple[BackupSnapshot, ...]:
    """The backups at the destination in use, newest first.

    Raises BackupsNotConfiguredError when no ``restic.env`` is in place, and SnapshotsUnavailableError when
    restic fails or does not answer in time.
    """
    credentials = read_restic_credentials(workspace_root)
    try:
        listed = run_restic(
            ("--no-lock", "snapshots", "--json"),
            env_overrides=credentials.env_values,
            timeout_seconds=LISTING_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise SnapshotsUnavailableError(
            f"restic did not list the backups within {LISTING_TIMEOUT_SECONDS:.0f} seconds."
        ) from None
    except OSError as e:
        raise SnapshotsUnavailableError(f"restic could not be run: {e}") from e
    if listed.returncode != 0:
        words = without_credentials(listed.stderr, credentials.env_values)
        raise SnapshotsUnavailableError(
            f"restic could not list the backups (exit {listed.returncode}): {words}"
        )
    return parse_restic_snapshots(listed.stdout)


class _KeptListing(FrozenModel):
    """A listing, and what it was true of."""

    snapshots: tuple[BackupSnapshot, ...]
    credentials_digest: str
    newest_tick_end: str
    listed_at: float


class BackupSnapshotLister(MutableModel):
    """Lists a workspace's backups, keeping the last listing for as long as nothing has changed it."""

    _kept: _KeptListing | None = PrivateAttr(default=None)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    def list_snapshots(
        self, workspace_root: Path, events_directory: Path | None, now: float
    ) -> tuple[BackupSnapshot, ...]:
        """The backups at the destination in use, newest first; raises as ``list_backup_snapshots`` does."""
        credentials = read_restic_credentials(workspace_root)
        newest_tick_end = _newest_tick_end(events_directory)
        with self._lock:
            kept = self._kept
            if (
                kept is not None
                and kept.credentials_digest == credentials.digest
                and kept.newest_tick_end == newest_tick_end
                and 0 <= now - kept.listed_at <= LISTING_MAX_AGE_SECONDS
            ):
                return kept.snapshots
            snapshots = list_backup_snapshots(workspace_root)
            self._kept = _KeptListing(
                snapshots=snapshots,
                credentials_digest=credentials.digest,
                newest_tick_end=newest_tick_end,
                listed_at=now,
            )
            return snapshots

    def find_snapshot(
        self,
        workspace_root: Path,
        events_directory: Path | None,
        now: float,
        snapshot_id: str,
    ) -> BackupSnapshot:
        """The backup of that id. Raises UnknownSnapshotError when the repository holds none, and as
        ``list_snapshots`` does."""
        for snapshot in self.list_snapshots(workspace_root, events_directory, now):
            if snapshot.snapshot_id == snapshot_id:
                return snapshot
        raise UnknownSnapshotError(snapshot_id)


def _newest_tick_end(events_directory: Path | None) -> str:
    """What names the newest tick that ended, which a listing is kept until it moves; '' when none is known."""
    if events_directory is None:
        return ""
    terminal = scan_recent_backup_ticks(events_directory).newest_terminal_event
    if terminal is None:
        return ""
    return (
        f"{terminal.get('tick_id')}|{terminal.get('type')}|{terminal.get('timestamp')}"
    )

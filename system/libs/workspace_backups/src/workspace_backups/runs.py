"""How a workspace's backup runs stand, read from the backup service's event log, and the request for one now.

The backup service (``host-backup``) records each tick in an append-only log, ``events.jsonl``, in a directory
it names in a file every process of the workspace can find. This module reads that log itself, with a reader
that skips a line it cannot read, and uses nothing else of the service: the desktop app can replace the service
with an older or a newer version, and the log's shape is what the service's README promises across them.
"""

import json
import os
from collections.abc import Mapping
from datetime import datetime
from enum import auto
from pathlib import Path
from typing import Final

from host_backup.config import RESTIC_ENV_PATH, parse_restic_env_file
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.event_envelope import parse_iso_timestamp
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import ROTATED_JSONL_PATTERN
from loguru import logger
from pydantic import Field

from workspace_backups.credentials import without_credentials
from workspace_backups.errors import BackupsNotConfiguredError
from workspace_backups.settings import BACKUP_TOML_RELATIVE_PATH

HOST_DIRECTORY_ENV: Final[str] = "MNGR_HOST_DIR"
AGENT_STATE_DIRECTORY_ENV: Final[str] = "MNGR_AGENT_STATE_DIR"
# Where the backup service names the directory it writes its events in, under the host directory.
EVENTS_DIRECTORY_POINTER_RELATIVE_PATH: Final[Path] = Path(
    "host_backup/service_events_dir"
)
EVENTS_FILENAME: Final[str] = "events.jsonl"

# The service writes this once as it starts, with no tick.
EVENT_SERVICE_STARTED: Final[str] = "CAPABILITIES_DETECTED"
EVENT_BACKUP_STARTED: Final[str] = "BACKUP_STARTED"
EVENT_BACKUP_SUCCEEDED: Final[str] = "RESTIC_BACKUP_SUCCEEDED"
EVENT_BACKUP_FAILED: Final[str] = "RESTIC_BACKUP_FAILED"
EVENT_BACKUP_SKIPPED_OVER_QUOTA: Final[str] = "BACKUP_SKIPPED_OVER_QUOTA"
EVENT_SNAPSHOT_FAILED: Final[str] = "SNAPSHOT_FAILED"
EVENT_TICK_SKIPPED_FOR_MISSING_SECRETS: Final[str] = (
    "TICK_SKIPPED_DUE_TO_MISSING_SECRETS"
)
EVENT_TICK_ERROR: Final[str] = "TICK_ERROR"
EVENT_TICK_ABANDONED: Final[str] = "TICK_ABANDONED"
# Every event that ends a tick, as the service's README lists them.
TICK_TERMINAL_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        EVENT_BACKUP_SUCCEEDED,
        EVENT_BACKUP_FAILED,
        EVENT_BACKUP_SKIPPED_OVER_QUOTA,
        EVENT_SNAPSHOT_FAILED,
        EVENT_TICK_SKIPPED_FOR_MISSING_SECRETS,
        EVENT_TICK_ERROR,
        EVENT_TICK_ABANDONED,
    }
)
# The endings that are a tick that failed.
TICK_FAILURE_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {EVENT_BACKUP_FAILED, EVENT_SNAPSHOT_FAILED, EVENT_TICK_ERROR}
)
BACKUP_FAILURE_REASON_QUOTA_EXCEEDED: Final[str] = "quota_exceeded"

# How much of the end of a log one scan reads, and how many of its last lines. One event runs to tens of
# kilobytes (restic's captured output), and a tick is a handful of events.
_SCAN_MAX_BYTES: Final[int] = 8 * 1024 * 1024
_SCAN_MAX_LINES: Final[int] = 200
# A backup older than this many intervals is stale, unless the service started within as many: a workspace that
# was stopped has missed no backup of the time it was stopped for.
STALE_INTERVALS: Final[float] = 2.0


class BackupRunState(UpperCaseStrEnum):
    """How the backup runs of a workspace stand."""

    RUNNING = auto()
    OUT_OF_STORAGE = auto()
    FAILING = auto()
    NONE_YET = auto()
    UP_TO_DATE = auto()
    STALE = auto()


class BackupRuns(FrozenModel):
    """What a client reads of a workspace's backup runs."""

    state: BackupRunState = Field(
        description="RUNNING while a backup is in flight; OUT_OF_STORAGE when the newest one was skipped or "
        "refused because the account is over its backup storage; FAILING when the newest one failed; NONE_YET "
        "when none has ended and the credentials were installed, or the backup service last started, at most two "
        "intervals ago; UP_TO_DATE when one has succeeded and that success, or the service's last start, is at "
        "most two intervals old; STALE otherwise"
    )
    last_success_at: float | None = Field(
        description="When a backup last succeeded, seconds since the epoch; null when none has"
    )
    last_failure_at: float | None = Field(
        description="When a backup last failed or was skipped for lack of storage, seconds since the epoch; "
        "null when none has"
    )
    failure_detail: str = Field(
        description="What the newest failure said, with no credential in it; '' unless the state is FAILING or "
        "OUT_OF_STORAGE"
    )


class RecentBackupTicks(FrozenModel):
    """What the end of the service's log says of its ticks."""

    inflight_tick_id: str | None = Field(
        description="The tick in flight; None when none is"
    )
    newest_terminal_event: dict[str, object] | None = Field(
        description="The newest event that ended a tick"
    )
    newest_success_event: dict[str, object] | None = Field(
        description="The newest backup that succeeded"
    )
    newest_failure_event: dict[str, object] | None = Field(
        description="The newest tick that failed, or was skipped for lack of storage"
    )
    newest_service_start_event: dict[str, object] | None = Field(
        description="The newest start of the service"
    )


def backup_events_directory(environ: Mapping[str, str]) -> Path | None:
    """Where the backup service writes its events, as it published it; the directory this process's own agent
    would write them in when it published none; None when neither is known."""
    host_directory = environ.get(HOST_DIRECTORY_ENV, "")
    if host_directory:
        pointer = Path(host_directory) / EVENTS_DIRECTORY_POINTER_RELATIVE_PATH
        try:
            recorded = pointer.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            recorded = ""
        except OSError as e:
            logger.warning(
                "Could not read where the backup service writes its events from {}: {}",
                pointer,
                e,
            )
            recorded = ""
        if recorded:
            return Path(recorded)
    state_directory = environ.get(AGENT_STATE_DIRECTORY_ENV, "")
    if not state_directory:
        return None
    return Path(state_directory) / "events" / "backup"


def _tail_lines(path: Path, max_bytes: int) -> list[str]:
    """The lines in the last ``max_bytes`` of ``path``, a line cut in two at the start dropped; none for a file
    that cannot be read."""
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            start = max(0, size - max_bytes)
            handle.seek(start)
            blob = handle.read()
    except FileNotFoundError:
        return []
    except OSError as e:
        logger.warning("Could not read the backup events log {}: {}", path, e)
        return []
    lines = blob.decode(errors="replace").splitlines()
    return lines[1:] if start > 0 else lines


def _record_of(line: str) -> dict[str, object] | None:
    """A line of the log as the event it holds; None for anything else."""
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def _event_of(line: str) -> dict[str, object] | None:
    """A line of the log as an event of a tick; None for anything else."""
    event = _record_of(line)
    if event is None or not isinstance(event.get("tick_id"), str):
        return None
    return event


def is_out_of_storage_event(event: Mapping[str, object] | None) -> bool:
    """Whether the event is a tick that ended on the account's backup storage: one skipped to free space, or
    one whose upload the store refused."""
    if event is None:
        return False
    event_type = event.get("type")
    if event_type == EVENT_BACKUP_SKIPPED_OVER_QUOTA:
        return True
    return (
        event_type == EVENT_BACKUP_FAILED
        and event.get("reason") == BACKUP_FAILURE_REASON_QUOTA_EXCEEDED
    )


def _scan_one_log(events_path: Path) -> RecentBackupTicks:
    newest_started: str | None = None
    newest_terminal: dict[str, object] | None = None
    newest_success: dict[str, object] | None = None
    newest_failure: dict[str, object] | None = None
    newest_service_start: dict[str, object] | None = None
    finished: set[str] = set()
    for line in _tail_lines(events_path, _SCAN_MAX_BYTES)[-_SCAN_MAX_LINES:]:
        event = _record_of(line)
        if event is None:
            continue
        event_type = event.get("type")
        if event_type == EVENT_SERVICE_STARTED:
            newest_service_start = event
        elif not isinstance(event.get("tick_id"), str):
            continue
        elif event_type == EVENT_BACKUP_STARTED:
            newest_started = str(event["tick_id"])
        elif event_type in TICK_TERMINAL_EVENT_TYPES:
            finished.add(str(event["tick_id"]))
            newest_terminal = event
            if event_type == EVENT_BACKUP_SUCCEEDED:
                newest_success = event
            elif event_type in TICK_FAILURE_EVENT_TYPES or is_out_of_storage_event(
                event
            ):
                newest_failure = event
    return RecentBackupTicks(
        inflight_tick_id=None if newest_started in finished else newest_started,
        newest_terminal_event=newest_terminal,
        newest_success_event=newest_success,
        newest_failure_event=newest_failure,
        newest_service_start_event=newest_service_start,
    )


def _newest_rotated_log(events_directory: Path) -> Path | None:
    try:
        rotated = [
            child
            for child in events_directory.iterdir()
            if ROTATED_JSONL_PATTERN.match(child.name)
        ]
    except FileNotFoundError:
        return None
    except OSError as e:
        logger.warning(
            "Could not list the rotated backup event logs in {}: {}",
            events_directory,
            e,
        )
        return None
    return max(rotated, key=lambda child: child.name) if rotated else None


def scan_recent_backup_ticks(events_directory: Path) -> RecentBackupTicks:
    """The ticks the end of the service's log tells of, with the outcomes of the log it last moved aside where
    the current one holds no success yet.

    The service moves the log aside as a tick starts, so until that tick succeeds the newest success is in the
    file it moved away. The tick in flight is always the current log's.
    """
    current = _scan_one_log(events_directory / EVENTS_FILENAME)
    if current.newest_success_event is not None:
        return current
    rotated = _newest_rotated_log(events_directory)
    if rotated is None:
        return current
    previous = _scan_one_log(rotated)
    return RecentBackupTicks(
        inflight_tick_id=current.inflight_tick_id,
        newest_terminal_event=current.newest_terminal_event
        or previous.newest_terminal_event,
        newest_success_event=previous.newest_success_event,
        newest_failure_event=current.newest_failure_event
        or previous.newest_failure_event,
        newest_service_start_event=current.newest_service_start_event
        or previous.newest_service_start_event,
    )


def event_time(event: Mapping[str, object] | None) -> datetime | None:
    """When the event was written; None for no event, and for one whose time does not parse."""
    if event is None:
        return None
    return parse_iso_timestamp(str(event.get("timestamp", "")))


def count_tick_failures_since(
    events_directory: Path, since: datetime, max_bytes: int
) -> int:
    """How many ticks in the last ``max_bytes`` of the current log failed at or after ``since``."""
    count = 0
    for line in _tail_lines(events_directory / EVENTS_FILENAME, max_bytes):
        event = _event_of(line)
        if event is None or event.get("type") not in TICK_FAILURE_EVENT_TYPES:
            continue
        at = event_time(event)
        if at is not None and at >= since:
            count += 1
    return count


def _epoch_seconds(event: Mapping[str, object] | None) -> float | None:
    at = event_time(event)
    return at.timestamp() if at is not None else None


def _is_within_stale_intervals(
    at: float | None, interval_seconds: float, now: float
) -> bool:
    return at is not None and now - at <= interval_seconds * STALE_INTERVALS


def is_service_recently_started(
    ticks: RecentBackupTicks, interval_seconds: float, now: float
) -> bool:
    """Whether the service's last start is at most ``STALE_INTERVALS`` intervals before ``now``."""
    return _is_within_stale_intervals(
        _epoch_seconds(ticks.newest_service_start_event), interval_seconds, now
    )


def is_last_success_current(
    ticks: RecentBackupTicks, interval_seconds: float, now: float
) -> bool:
    """Whether a backup has succeeded and none is overdue at ``now``: the success, or the service's start after
    it, is at most ``STALE_INTERVALS`` intervals old."""
    last_success_at = _epoch_seconds(ticks.newest_success_event)
    if last_success_at is None:
        return False
    return _is_within_stale_intervals(
        last_success_at, interval_seconds, now
    ) or is_service_recently_started(ticks, interval_seconds, now)


def _failure_detail(event: Mapping[str, object], env_values: Mapping[str, str]) -> str:
    """What a failed tick said: the service's own message where it gave one, else restic's last words."""
    if event.get("type") == EVENT_BACKUP_SKIPPED_OVER_QUOTA:
        return "The account is over its backup storage, so no backup was taken."
    for member in ("error_message", "stderr"):
        words = event.get(member)
        if isinstance(words, str) and words.strip():
            return without_credentials(words, env_values)
    return ""


def read_backup_runs(
    workspace_root: Path,
    events_directory: Path | None,
    interval_seconds: float,
    now: float,
) -> BackupRuns | None:
    """How the backup runs stand at ``now``; None for a workspace with no ``restic.env`` in place, for one whose
    backup service wrote no log this process can find, and for one whose service read the file as incomplete
    at its newest tick."""
    env_path = workspace_root / RESTIC_ENV_PATH
    try:
        env_text = env_path.read_text(encoding="utf-8", errors="replace")
        installed_at = env_path.stat().st_mtime
    except FileNotFoundError:
        return None
    except OSError as e:
        logger.warning(
            "Could not read the backup credentials in {}: {}; answering no backup runs",
            env_path,
            e,
        )
        return None
    if events_directory is None:
        return None
    ticks = scan_recent_backup_ticks(events_directory)
    terminal = ticks.newest_terminal_event
    terminal_type = terminal.get("type") if terminal is not None else None
    # The service skips a tick the moment it starts it, so a tick in flight is one that read the file as
    # complete: the skipped tick before it, which a workspace's log holds from before its backups were set up,
    # says nothing of it.
    if (
        ticks.inflight_tick_id is None
        and terminal_type == EVENT_TICK_SKIPPED_FOR_MISSING_SECRETS
    ):
        return None
    last_success_at = _epoch_seconds(ticks.newest_success_event)
    if ticks.inflight_tick_id is not None:
        state = BackupRunState.RUNNING
    elif is_out_of_storage_event(terminal):
        state = BackupRunState.OUT_OF_STORAGE
    elif terminal_type in TICK_FAILURE_EVENT_TYPES:
        state = BackupRunState.FAILING
    elif terminal is None and (
        _is_within_stale_intervals(installed_at, interval_seconds, now)
        or is_service_recently_started(ticks, interval_seconds, now)
    ):
        state = BackupRunState.NONE_YET
    elif is_last_success_current(ticks, interval_seconds, now):
        state = BackupRunState.UP_TO_DATE
    else:
        state = BackupRunState.STALE
    is_failure_told = state in (BackupRunState.FAILING, BackupRunState.OUT_OF_STORAGE)
    return BackupRuns(
        state=state,
        last_success_at=last_success_at,
        last_failure_at=_epoch_seconds(ticks.newest_failure_event),
        failure_detail=_failure_detail(terminal, parse_restic_env_file(env_text))
        if is_failure_told and terminal is not None
        else "",
    )


def ask_for_backup_run(workspace_root: Path, now: float) -> None:
    """Ask the backup service for a backup now, by moving ``backup.toml``'s modification time, which the service
    takes as a changed configuration; the file is made when there is none. Raises BackupsNotConfiguredError for
    a workspace with no ``restic.env`` in place."""
    if not (workspace_root / RESTIC_ENV_PATH).exists():
        raise BackupsNotConfiguredError()
    path = workspace_root / BACKUP_TOML_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True)
    os.utime(path, (now, now))

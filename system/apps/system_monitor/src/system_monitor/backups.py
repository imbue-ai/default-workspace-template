"""The backup service's state in a few words, read from its events and settings; it never runs restic
(``docs/system/specs/system-monitor.md`` section 4.5)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Final

from host_backup.config import RESTIC_ENV_PATH
from workspace_backups.runs import (
    EVENT_TICK_SKIPPED_FOR_MISSING_SECRETS,
    TICK_FAILURE_EVENT_TYPES,
    count_tick_failures_since,
    event_time,
    is_last_success_current,
    is_out_of_storage_event,
    scan_recent_backup_ticks,
)
from workspace_backups.settings import (
    BACKUP_TOML_RELATIVE_PATH,
    read_interval_seconds,
)

README_PATH: Final[str] = "/home/user/workspace/system/services/host_backup/README.md"
FAILURES_WINDOW: Final[timedelta] = timedelta(hours=24)
# How much of the end of the events log the count of the day's failures reads.
_TAIL_BYTES: Final[int] = 1024 * 1024


def summarize(
    events_dir: Path | None,
    restic_env_path: Path = RESTIC_ENV_PATH,
    backup_toml_path: Path = BACKUP_TOML_RELATIVE_PATH,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The summary the disk view shows: the state, the last success and failure, the cadence, and recent failures."""
    moment = now or datetime.now(timezone.utc)
    interval = read_interval_seconds(backup_toml_path)
    summary: dict[str, Any] = {
        "state": "not_configured",
        "last_success_at": None,
        "last_failure_at": None,
        "interval_seconds": interval,
        "failures_last_day": 0,
        "readme_path": README_PATH,
    }
    if events_dir is None or not restic_env_path.exists():
        return summary
    ticks = scan_recent_backup_ticks(events_dir)
    success_at = event_time(ticks.newest_success_event)
    terminal = ticks.newest_terminal_event
    terminal_type = terminal.get("type") if terminal else None
    summary["last_success_at"] = success_at.isoformat() if success_at else None
    summary["failures_last_day"] = count_tick_failures_since(
        events_dir, moment - FAILURES_WINDOW, _TAIL_BYTES
    )
    if terminal_type in TICK_FAILURE_EVENT_TYPES:
        failed_at = event_time(terminal)
        summary["last_failure_at"] = failed_at.isoformat() if failed_at else None
    if terminal_type == EVENT_TICK_SKIPPED_FOR_MISSING_SECRETS:
        return summary
    if ticks.inflight_tick_id is not None:
        summary["state"] = "running"
    elif is_out_of_storage_event(terminal):
        summary["state"] = "out_of_storage"
    elif terminal_type in TICK_FAILURE_EVENT_TYPES:
        summary["state"] = "failing"
    elif is_last_success_current(ticks, interval, moment.timestamp()):
        summary["state"] = "up_to_date"
    else:
        summary["state"] = "stale"
    return summary

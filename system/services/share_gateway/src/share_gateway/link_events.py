"""The link-sharing events: one JSONL line per link admission, and per link opened or closed by ``link-sharing``.

They land at ``$MNGR_AGENT_STATE_DIR/events/link_sharing/events.jsonl`` under the standard event envelope
(``timestamp``, ``type``, ``event_id``, ``source``), beside the gateway's other event streams (``agent_audit.py``,
``request_counts.py``). The gateway writes ``link_admitted`` the first time an app's link-only setting alone lets a
person in during that gateway run (beside its human ``Admitted ... by its link-only setting`` log line);
the ``link-sharing`` CLI writes ``link_enabled`` and ``link_disabled`` under the state dir of whoever ran it, and its
``monitor`` reads the admissions back from every agent's state dir on the host, since the gateway runs as the
services agent and the monitor may be run from a chat.
"""

import fcntl
import json
import os
import re
import time
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Final
from uuid import uuid4

from share_grants.grants import write_text_atomic
from share_grants.json_values import is_json_object

from share_gateway import agent_events
from share_gateway.agent_events import EVENTS_FILENAME
from share_gateway.link_safety import LinkAdmission
from share_gateway.log import log

EVENT_SOURCE: Final[str] = "link_sharing"
LINK_ADMITTED: Final[str] = "link_admitted"
LINK_ENABLED: Final[str] = "link_enabled"
LINK_DISABLED: Final[str] = "link_disabled"
EVENT_RETENTION: Final[timedelta] = timedelta(days=90)

# ``2026-12-11T23:59:00.123456789Z``: the envelope's nanosecond timestamp, cut to what datetime holds.
_TIMESTAMP: Final[re.Pattern[str]] = re.compile(
    r"^(?P<base>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(?P<frac>\d+))?Z$"
)


def events_dir_from_environ(environ: Mapping[str, str]) -> Path | None:
    return agent_events.events_dir_from_environ(environ, EVENT_SOURCE)


def _nanosecond_timestamp() -> str:
    nanoseconds = time.time_ns()
    seconds, remainder = divmod(nanoseconds, 1_000_000_000)
    base = datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{base}.{remainder:09d}Z"


def parse_event_timestamp(value: str) -> datetime | None:
    """The envelope's ``timestamp`` as an aware datetime (to the microsecond), or None when it is not one."""
    match = _TIMESTAMP.match(value)
    if match is None:
        return None
    fraction = (match.group("frac") or "")[:6].ljust(6, "0")
    return datetime.fromisoformat(f"{match.group('base')}.{fraction}+00:00")


def _retained_event_lines(path: Path, cutoff: datetime) -> list[str]:
    """Valid event lines at or after ``cutoff``; missing, malformed and expired lines are discarded."""
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return []
    retained: list[str] = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        raw_timestamp = event.get("timestamp") if is_json_object(event) else None
        at = parse_event_timestamp(raw_timestamp) if isinstance(raw_timestamp, str) else None
        if at is not None and at >= cutoff:
            retained.append(line + "\n")
    return retained


def write_link_event(events_dir: Path | None, event_type: str, fields: Mapping[str, object]) -> None:
    """Record one event and retain 90 days; an unset state dir or failed write never fails the caller."""
    if events_dir is None:
        log(f"MNGR_AGENT_STATE_DIR unset; not recording link-sharing event {event_type}")
        return
    timestamp = _nanosecond_timestamp()
    event: dict[str, object] = {
        "timestamp": timestamp,
        "type": event_type,
        "event_id": f"evt-{uuid4().hex}",
        "source": EVENT_SOURCE,
        **fields,
    }
    try:
        events_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        events_dir.chmod(0o700)
        events_path = events_dir / EVENTS_FILENAME
        lock_path = events_path.with_name(events_path.name + ".lock")
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(lock_fd, "a+") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            at = parse_event_timestamp(timestamp)
            assert at is not None
            retained = _retained_event_lines(events_path, at - EVENT_RETENTION)
            retained.append(json.dumps(event, default=str) + "\n")
            write_text_atomic(events_path, "".join(retained), 0o600)
    except OSError as exc:
        log(f"Could not record link-sharing event {event_type}: {exc}")


def admission_event_paths(environ: Mapping[str, str]) -> list[Path]:
    """Every link-sharing event stream on the host: the caller's own and every agent's under ``MNGR_HOST_DIR``.

    The gateway writes admissions under the services agent's state dir, which is not the caller's when the monitor
    runs from a chat, so every agent's stream is read (the events are deduplicated by id).
    """
    candidates: list[Path] = []
    own_dir = events_dir_from_environ(environ)
    if own_dir is not None:
        candidates.append(own_dir / EVENTS_FILENAME)
    host_dir = environ.get("MNGR_HOST_DIR", "")
    if host_dir:
        candidates.extend(sorted((Path(host_dir) / "agents").glob(f"*/events/{EVENT_SOURCE}/{EVENTS_FILENAME}")))
    return list(dict.fromkeys(path.resolve() for path in candidates if path.is_file()))


def read_link_admissions(paths: list[Path], now: datetime | None = None) -> list[LinkAdmission]:
    """The last 90 days of ``link_admitted`` events, oldest first; unreadable lines are skipped."""
    cutoff = (now or datetime.now(timezone.utc)) - EVENT_RETENTION
    seen_ids: set[str] = set()
    admissions: list[LinkAdmission] = []
    for path in paths:
        try:
            lines = path.read_text().splitlines()
        except OSError as exc:
            log(f"Could not read link-sharing events at {path}: {exc}")
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not is_json_object(event) or event.get("type") != LINK_ADMITTED:
                continue
            event_id, app, user_id, email = (event.get(key) for key in ("event_id", "app", "user_id", "email"))
            raw_timestamp = event.get("timestamp")
            at = parse_event_timestamp(raw_timestamp) if isinstance(raw_timestamp, str) else None
            if not isinstance(app, str) or not isinstance(user_id, str) or at is None:
                continue
            if at < cutoff:
                continue
            if isinstance(event_id, str):
                if event_id in seen_ids:
                    continue
                seen_ids.add(event_id)
            admissions.append(LinkAdmission(app, user_id, email if isinstance(email, str) else "", at))
    return sorted(admissions, key=lambda admission: admission.at)

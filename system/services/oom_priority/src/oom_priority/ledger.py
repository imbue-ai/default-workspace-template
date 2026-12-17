"""The shed ledger: an append-only JSON-lines record of earlyoom kills, the
revival notices delivered for them, and the agents stopped on purpose to free memory.

Five record types share the file:

- ``process_shed`` -- one per earlyoom kill, written by the kill hook. Carries
  ``agent_name`` only when an agent's *own* main process was shed (looked up in
  the pid registry); that is what marks an agent as needing a revival notice. A
  shed subprocess has ``agent_name`` null. Also carries why the victim was
  picked -- its ``oom_score_adj``, ``badness_kib``, ``vm_rss_kib`` and the
  ``ordering`` earlyoom used -- each null when earlyoom did not report it (the
  stock earlyoom a not-yet-updated workspace may still run reports none).
- ``notice_delivered`` -- written by the revival-notice hook when it has told a
  revived agent it was paused, recording the latest shed timestamp covered so
  the same notice is not injected twice.
- ``memory_stop`` -- written by ``stopping`` when a chat or worker is stopped to
  free memory: its process tree and its background commands are killed at once
  (the record names what each of those commands was for), and the stop its owner
  records (the chat app's, or a worker's archive) is left for later, when it
  no longer competes for the memory just freed. The revival-notice hook also
  tells the agent of it on its next start.
- ``memory_stop_cleaned`` -- written when that later stop is done, naming the
  ``memory_stop`` it finishes by its agent and timestamp.
- ``ended_agent_stopped`` -- written when that cleanup stops an agent whose
  process ended by itself. The chat app's listing can keep calling such an
  agent ``DONE`` after it is stopped, so this record, not the listing, is what
  says it was already stopped.

"Pending" for an agent means: a ``process_shed`` (or, for the notice, a
``memory_stop``) for that agent newer than the latest ``notice_delivered`` for it. The revival hook uses this to decide whether
to inject a notice; the launch-task report poll uses it to detect that a worker
was paused and will not report until revived.

Stdlib-only (see ``paths``): imported by Claude hooks under a plain ``python3``, and by the
launch-task script from the root venv.
"""

import json
from collections.abc import Set
from datetime import datetime, timezone
from pathlib import Path
from typing import Final, NamedTuple

from oom_priority.paths import shed_ledger_path

RECORD_TYPE_PROCESS_SHED: Final[str] = "process_shed"
RECORD_TYPE_NOTICE_DELIVERED: Final[str] = "notice_delivered"
RECORD_TYPE_MEMORY_STOP: Final[str] = "memory_stop"
RECORD_TYPE_MEMORY_STOP_CLEANED: Final[str] = "memory_stop_cleaned"
RECORD_TYPE_ENDED_AGENT_STOPPED: Final[str] = "ended_agent_stopped"


class MemoryStop(NamedTuple):
    """A chat or worker whose processes were killed to free memory, as its ``memory_stop`` record says."""

    timestamp: str
    kind: str
    agent_id: str
    agent_name: str
    chat_id: str


_TIMESTAMP_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%S.%fZ"


def now_timestamp() -> str:
    """Current UTC time as a sortable ISO 8601 string (microsecond precision)."""
    return datetime.now(timezone.utc).strftime(_TIMESTAMP_FORMAT)


def _append(record: dict) -> None:
    path = shed_ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as ledger_file:
        ledger_file.write(json.dumps(record) + "\n")


def append_shed_record(
    pid: int,
    comm: str,
    agent_name: str | None,
    is_worker: bool | None,
    oom_score_adj: int | None = None,
    badness_kib: int | None = None,
    vm_rss_kib: int | None = None,
    ordering: str | None = None,
) -> None:
    """Append one ``process_shed`` line for an earlyoom kill.

    ``agent_name``/``is_worker`` are set only when the killed pid was an agent's
    own main process (per the registry); for a shed subprocess they are None.
    ``oom_score_adj``/``badness_kib``/``vm_rss_kib``/``ordering`` are what
    earlyoom reported about the victim, None where it reported nothing.
    """
    _append(
        {
            "timestamp": now_timestamp(),
            "type": RECORD_TYPE_PROCESS_SHED,
            "pid": pid,
            "comm": comm,
            "agent_name": agent_name,
            "is_worker": is_worker,
            "oom_score_adj": oom_score_adj,
            "badness_kib": badness_kib,
            "vm_rss_kib": vm_rss_kib,
            "ordering": ordering,
        }
    )


def append_notice_delivered(agent_name: str, up_to_timestamp: str) -> None:
    """Mark that ``agent_name`` has been told about shed events through
    ``up_to_timestamp``, so the notice is not repeated."""
    _append(
        {
            "timestamp": now_timestamp(),
            "type": RECORD_TYPE_NOTICE_DELIVERED,
            "agent_name": agent_name,
            "up_to_timestamp": up_to_timestamp,
        }
    )


def append_memory_stop(
    kind: str,
    agent_id: str,
    agent_name: str,
    chat_id: str,
    pids: list[int],
    background_tasks: list[str],
) -> str:
    """Record that ``agent_id``'s processes (``pids``) were killed to free memory, with what each background
    command the kill ended was for; answers the record's timestamp, which its ``memory_stop_cleaned`` names."""
    timestamp = now_timestamp()
    _append(
        {
            "timestamp": timestamp,
            "type": RECORD_TYPE_MEMORY_STOP,
            "kind": kind,
            "agent_id": agent_id,
            "agent_name": agent_name,
            "chat_id": chat_id,
            "pids": pids,
            "background_tasks": background_tasks,
        }
    )
    return timestamp


def append_memory_stop_cleaned(stop: MemoryStop, outcome: str) -> None:
    """Record that ``stop`` is finished, and how."""
    _append(
        {
            "timestamp": now_timestamp(),
            "type": RECORD_TYPE_MEMORY_STOP_CLEANED,
            "agent_id": stop.agent_id,
            "stop_timestamp": stop.timestamp,
            "outcome": outcome,
        }
    )


def append_ended_agent_stopped(agent_id: str, agent_name: str) -> None:
    """Record that the cleanup stopped ``agent_id``, whose process had ended by itself."""
    _append(
        {
            "timestamp": now_timestamp(),
            "type": RECORD_TYPE_ENDED_AGENT_STOPPED,
            "agent_id": agent_id,
            "agent_name": agent_name,
        }
    )


def parse_timestamp(timestamp: str) -> datetime:
    """A ledger timestamp (``now_timestamp``'s format) as an aware datetime."""
    return datetime.strptime(timestamp, _TIMESTAMP_FORMAT).replace(tzinfo=timezone.utc)


def last_stop_by_agent(
    records: list[dict], stopped_outcomes: Set[str]
) -> dict[str, datetime]:
    """When the cleanup last stopped each agent, by agent id: an ``ended_agent_stopped``, or a
    ``memory_stop_cleaned`` whose outcome is one of ``stopped_outcomes`` (one that found the agent
    running again, or gone, stopped nothing). A line whose timestamp does not parse is left out."""
    last: dict[str, datetime] = {}
    for record in records:
        record_type = record.get("type")
        is_stop = record_type == RECORD_TYPE_ENDED_AGENT_STOPPED or (
            record_type == RECORD_TYPE_MEMORY_STOP_CLEANED
            and record.get("outcome") in stopped_outcomes
        )
        if not is_stop:
            continue
        agent_id = record.get("agent_id")
        timestamp = record.get("timestamp")
        if not isinstance(agent_id, str) or not isinstance(timestamp, str):
            continue
        try:
            moment = parse_timestamp(timestamp)
        except ValueError:
            continue
        last[agent_id] = max(moment, last.get(agent_id, moment))
    return last


def pending_memory_stops(records: list[dict]) -> list[MemoryStop]:
    """The ``memory_stop`` records no ``memory_stop_cleaned`` finishes, oldest first. A record missing a field
    is left out: a reader never fails on a line it cannot use."""
    cleaned = {
        (record.get("agent_id"), record.get("stop_timestamp"))
        for record in records
        if record.get("type") == RECORD_TYPE_MEMORY_STOP_CLEANED
    }
    pending: list[MemoryStop] = []
    for record in records:
        if record.get("type") != RECORD_TYPE_MEMORY_STOP:
            continue
        timestamp, kind, agent_id, agent_name, chat_id = (
            record.get(key)
            for key in ("timestamp", "kind", "agent_id", "agent_name", "chat_id")
        )
        if not (
            isinstance(timestamp, str)
            and isinstance(kind, str)
            and isinstance(agent_id, str)
            and isinstance(agent_name, str)
            and isinstance(chat_id, str)
        ):
            continue
        stop = MemoryStop(timestamp, kind, agent_id, agent_name, chat_id)
        if (stop.agent_id, stop.timestamp) not in cleaned:
            pending.append(stop)
    return pending


def read_records(path: Path | None = None) -> list[dict]:
    """Parse the ledger into a list of records (empty if it does not exist).

    Malformed lines are skipped rather than raising, so a partially-written line
    (the writer appends without locking) never breaks a reader.
    """
    ledger_path = path if path is not None else shed_ledger_path()
    if not ledger_path.exists():
        return []
    records: list[dict] = []
    try:
        text = ledger_path.read_text()
    except OSError:
        return []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def latest_delivered_timestamp(records: list[dict], agent_name: str) -> str:
    """Highest ``up_to_timestamp`` already delivered to ``agent_name`` (or "")."""
    delivered = [
        str(record.get("up_to_timestamp", ""))
        for record in records
        if record.get("type") == RECORD_TYPE_NOTICE_DELIVERED
        and record.get("agent_name") == agent_name
    ]
    return max(delivered) if delivered else ""


def pending_shed_timestamps(records: list[dict], agent_name: str) -> list[str]:
    """Timestamps of ``agent_name``'s own shed records not yet covered by a
    delivered notice."""
    after = latest_delivered_timestamp(records, agent_name)
    pending: list[str] = []
    for record in records:
        if record.get("type") != RECORD_TYPE_PROCESS_SHED:
            continue
        if record.get("agent_name") != agent_name:
            continue
        timestamp = str(record.get("timestamp", ""))
        if timestamp and timestamp > after:
            pending.append(timestamp)
    return pending


class NoticedMemoryStop(NamedTuple):
    """A stop of an agent to free memory that its revival notice tells it of: when, and what each background
    command it ended was for."""

    timestamp: str
    background_tasks: tuple[str, ...]


def pending_memory_stop_notices(
    records: list[dict], agent_name: str
) -> list[NoticedMemoryStop]:
    """``agent_name``'s ``memory_stop`` records not yet covered by a delivered notice, oldest first."""
    after = latest_delivered_timestamp(records, agent_name)
    pending: list[NoticedMemoryStop] = []
    for record in records:
        if record.get("type") != RECORD_TYPE_MEMORY_STOP:
            continue
        if record.get("agent_name") != agent_name:
            continue
        timestamp = record.get("timestamp")
        if not isinstance(timestamp, str) or timestamp <= after:
            continue
        tasks = record.get("background_tasks")
        pending.append(
            NoticedMemoryStop(
                timestamp,
                tuple(task for task in tasks if isinstance(task, str))
                if isinstance(tasks, list)
                else (),
            )
        )
    return pending


def has_pending_shed(agent_name: str) -> bool:
    """Whether ``agent_name``'s main process was shed and not yet revived."""
    return len(pending_shed_timestamps(read_records(), agent_name)) > 0

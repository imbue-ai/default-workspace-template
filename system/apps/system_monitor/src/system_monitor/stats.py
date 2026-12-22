"""Everything the overview shows, gathered into one snapshot that every open window shares.

The readers live beside this module: ``memory`` (memory in use, disk), ``programs`` (the running
programs and who they belong to), ``usage`` (the breakdown's rows), ``stops`` (what the memory
guard stopped), and ``cpu`` (the resource sampler's readings, the graphs' history, and the busy
stretches). What the rows' Stop buttons do is ``oom_priority.stopping``.
"""

import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

from oom_priority import owners
from oom_priority.app_registry import stoppable_programs
from oom_priority.meminfo import is_tmpfs, read_meminfo
from oom_priority.paths import shed_ledger_path
from oom_priority.processes import has_breakdown, read_processes
from oom_priority.registry import agent_ids_by_pid
from oom_priority.stopping import StopAllowance, agent_verdict
from supervisord_client.rpc import supervised_pids

from system_monitor import cpu, memory, programs, stops, usage

WORKSPACE_DIR = Path("/home/user/workspace")
# Every window's poll waits on the snapshot, so a chat app slow to answer must not hold it for oom_priority's full
# timeout: past this, no agent is taken for never stopped.
CHAT_APP_READ_TIMEOUT_SECONDS: Final[float] = 2.0


def _get_json_briefly(url: str, timeout_seconds: float) -> Any:
    return owners.get_json(url, min(timeout_seconds, CHAT_APP_READ_TIMEOUT_SECONDS))


def never_stopped_agents(
    repo_root: Path,
    chat_ids: Mapping[str, str],
    fetch_json: owners.FetchJson = _get_json_briefly,
) -> frozenset[str]:
    """The agents the stop rule never stops (the main chat, the services agent, a room's reader), by id, from
    the chat app's listing; none when it cannot be read, since each Stop asks it again when pressed. The earlier
    agents of such a chat (``chat_ids``: agent id -> chat id) are included: a background command one of them
    started is that agent's, and its Stop would be the chat's."""
    try:
        agents = owners.read_agents(owners.resolve_chat_app_url(repo_root), fetch_json)
    except owners.OwnerUnreadableError:
        return frozenset()
    never = [
        agent
        for agent in agents
        if agent_verdict(agent).allowance is StopAllowance.NEVER
    ]
    never_chats = {agent.chat_id for agent in never}
    return frozenset(agent.agent_id for agent in never) | frozenset(
        agent_id for agent_id, chat_id in chat_ids.items() if chat_id in never_chats
    )


def snapshot(
    recent_path: Path = cpu.RECENT_PATH,
    stretches_path: Path = cpu.STRETCHES_PATH,
    now: datetime | None = None,
) -> dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    procs = read_processes()
    chats = programs.chats()
    names = {agent_id: chat.name for agent_id, chat in chats.items()}
    chat_ids = {agent_id: chat.chat_id for agent_id, chat in chats.items()}
    worker_names = {
        agent_id: chat.worker_name
        for agent_id, chat in chats.items()
        if chat.worker_name is not None
    }
    meminfo = read_meminfo()
    apps, supervised = programs.user_apps(), supervised_pids()
    agents = agent_ids_by_pid()
    program_names = programs.program_names(supervised)
    scratch = memory.disk(usage.SCRATCH_DIR)
    # Scratch space is memory only where /tmp is a tmpfs; elsewhere its files are on disk.
    scratch_memory = scratch if is_tmpfs(usage.SCRATCH_DIR) else None
    breakdown = usage.exact_usage if has_breakdown(procs) else usage.scaled_usage
    reading = cpu.read_recent(recent_path, moment.timestamp())
    stop_records = stops.recent_stops(shed_ledger_path(), now=moment, names=names)
    events = [
        {
            "at": stop["at"],
            "kind": "stop",
            "what": f"Stopped {stop['what']} to free memory",
            "duration_seconds": None,
            "top": [],
        }
        for stop in stop_records
    ] + cpu.recent_stretches(stretches_path, moment, chat_names=names, app_names=apps)
    events.sort(key=lambda event: event["at"], reverse=True)
    return {
        "cpu": {
            "usage": reading.usage if reading else 0.0,
            "cores": reading.cores if reading else 1,
            "processes": len(procs),
            "sampled_at": reading.sampled_at if reading else None,
        },
        "memory": meminfo,
        "disk": memory.disk(WORKSPACE_DIR),
        "usage": breakdown(
            procs,
            names,
            apps,
            supervised,
            meminfo["used"],
            scratch_memory,
            agents,
            reading.by_pid if reading else None,
            chat_ids=chat_ids,
            program_names=program_names,
            cpu_usage=reading.usage if reading else None,
            worker_names=worker_names,
            stoppable_programs=stoppable_programs(programs.registry_rows()),
            # supervisord runs the app from the repo root, the main checkout whose app registry is the live one.
            never_stopped_agents=never_stopped_agents(Path.cwd(), chat_ids),
        ),
        # "exact": rows are anonymous memory plus Shared and System; "scaled": rows are resident
        # sizes shrunk by one factor, then System for the rest (no process's own memory is readable).
        # The page words its note by it.
        "usage_mode": "exact" if breakdown is usage.exact_usage else "scaled",
        "stops": stop_records,
        "events": events,
        "history": reading.samples if reading else [],
    }


class SharedSnapshot:
    """One snapshot shared by every window: computed at most once per ``max_age`` seconds.

    Each open window polls every five seconds; without this, every window would read every
    process's memory on its own. A request inside ``max_age`` of the last computation gets that
    result, and requests that arrive while one is being computed wait for it.
    """

    def __init__(
        self,
        compute: Callable[[], dict[str, Any]],
        max_age: float = 4.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._compute = compute
        self._max_age = max_age
        self._clock = clock
        self._lock = threading.Lock()
        self._value: dict[str, Any] | None = None
        self._taken = 0.0

    def get(self) -> dict[str, Any]:
        with self._lock:
            if self._value is None or self._clock() - self._taken >= self._max_age:
                self._value = self._compute()
                self._taken = self._clock()
            return self._value

"""What the Stop buttons do (``docs/system/specs/system-monitor.md`` section 4.6). A chat, a worker, an app or a
browser is stopped through ``oom_priority.stopping``, the one way the workspace stops each (the memory command's
``stop`` shares it): a chat through the chat app (its next message brings it back), a worker with the workers
under it, archived so its lead does not take it for a crash, an app by quitting it, which closes its windows
(opening it starts it again), and a browser with its tabs kept. A chat's code checkers are stopped here, by signal
(the chat's agent starts them again when it needs them).

The workspace's own programs cannot be stopped from here: the breakdown gives them no target.
"""

import os
import signal
from collections.abc import Mapping
from pathlib import Path

from oom_priority import stopping
from oom_priority.processes import Process, read_processes
from oom_priority.stopping import StopEndpoints, StopKind, StopRefusedError

from system_monitor import programs, usage


def _endpoints() -> StopEndpoints:
    # supervisord runs the app from the repo root, which the app registry's path is relative to.
    return stopping.resolve_endpoints(Path.cwd())


def stop_checkers(
    agent_id: str,
    procs: Mapping[int, Process] | None = None,
    agents: Mapping[int, str] | None = None,
) -> int:
    """Stop the code checkers a chat's agent started; how many were told to stop.

    Raises StopRefusedError when the chat has none running, or one is not ours to stop.
    """
    live = procs if procs is not None else read_processes()
    registered = agents if agents is not None else programs.agents_by_pid()
    pids = usage.checker_pids_of_chat(live, registered, agent_id)
    if not pids:
        raise StopRefusedError(404, "That chat has no code checkers running")
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue  # gone on its own between the walk and now
        except PermissionError as error:
            raise StopRefusedError(403, f"Process {pid} is not ours to stop") from error
    return len(pids)


def stop_app(
    program: str,
    apps: Mapping[str, str] | None = None,
    registry: Path = programs.APPS_REGISTRY,
    endpoints: StopEndpoints | None = None,
) -> None:
    """Quit the apps the user built that ``program`` runs, which closes their windows and stops it. Raises
    StopRefusedError for any other program."""
    user_apps = apps if apps is not None else programs.user_apps(registry)
    if program not in user_apps:
        raise StopRefusedError(403, "Only the apps you built can be quit from here")
    names = [
        str(row["name"])
        for row in programs.registry_rows(registry)
        if row.get("program") == program and row.get("name")
    ]
    if not names:
        raise StopRefusedError(
            404, f"{user_apps[program]} is not registered, so it cannot be quit"
        )
    resolved = endpoints or _endpoints()
    for name in names:
        stopping.quit_app(name, resolved)


def stop(kind: str, target_id: str, endpoints: StopEndpoints | None = None) -> None:
    """Carry out one Stop button's request. Raises StopRefusedError when it cannot be."""
    match kind:
        case "checkers":
            stop_checkers(target_id)
        case "app":
            stop_app(target_id, endpoints=endpoints)
        case "chat" | "worker" | "browser":
            stopping.stop(StopKind(kind), target_id, endpoints or _endpoints())
        case _:
            raise StopRefusedError(400, f"Nothing of kind {kind!r} can be stopped")

"""Whether something holding the workspace's memory may be stopped, and stopping it through the one owner that
stops it the way the rest of the workspace expects.

The rule, the same for every caller (``bin/workspace_memory.py``'s listing and ``stop``, and the System Monitor's
Stop buttons), decided here from the facts its owner reports (``owners``):

- stopped as asked: an idle chat or worker, an agent's code helpers (its language servers), an app, a browser, and
  the Screen while no agent drives it;
- stopped only when forced, since stopping interrupts work in progress: a chat or worker the chat app reports busy
  (mid-turn, or waiting on a background task), a test run or code check, and the Screen or a browser on it while an
  agent drives the Screen. So is anything whose owner cannot be asked, since then nothing says it is idle;
- never: the workspace's main chat (the chat app starts it again as soon as it stops), the services agent, and a
  room's reader.

A chat or a worker is stopped in two parts, because the stop its owner records costs memory of its own: the chat
app's stop runs ``mngr stop`` and ``mngr observe`` (about 200 MiB), and a worker's archive runs ``uv``, Python,
``mngr list`` and ``mngr stop`` (about 230 MiB). Run while memory is short, either can push the workspace past the
memory guard's line and have it stop something else. So:

- ``stop`` kills the agent's process tree at once (its main processes from the agent-pid registry, and everything
  under them), and the process group of each command it started with ``run_in_background.py``, whose detached
  runner sits outside that tree (``background_runners``). That frees its memory and costs almost none. It writes a
  ``memory_stop`` line to the shed ledger naming the background commands it ended. A killed chat starts again with
  its next message, and the chat app then tells it which of those commands will never report;
- ``clean_up`` finishes each recorded stop later, once the memory is free, one at a time: a chat through the chat
  app's ``POST /api/chats/<chat id>/stop``, the reversible ``mngr stop`` the chat's own Stop runs; a worker with
  ``create_worker.py stop``, whose archive label tells its lead the worker was stopped on purpose (a plain ``mngr
  stop`` reads as a crash, and the lead restarts it). Until then the ``memory_stop`` line says the same to a lead
  (``dead-worker-recovery.md``). An agent that is running again by then (a message started the chat) is left
  alone. ``clean_up`` also stops each chat or worker whose process ended by itself (a crash, or the memory guard)
  and that nothing stopped since, so its terminal and the helper processes waiting on it go too.

The other kinds are stopped through their owners at once:

- an agent's code helpers, or its test runs and code checks: SIGTERM to every process of them
  (``processes.role_pids_of_agent``). A language server is started again when the agent needs it; a stopped test
  run fails, and the agent sees it fail;
- an app, by its program: the shell's ``POST /api/apps/<app name>/quit`` for every app the program runs, which
  closes the app's windows and stops its program. An app stopped with its windows open starts again on the first
  request one of them makes, so stopping it without closing them frees nothing for long. Opening the app again
  starts it. Only a program ``app_registry.is_stoppable_app`` allows is quit. Quitting the Screen ends its stack and
  every program on it, the browser included, whose tabs are kept;
- a browser: the Screen service's ``POST /browsers/<name>/stop``, which ends its Chromium and keeps its tabs for
  the next time it starts.

Each stop looks up its owner's address when it runs (``owners``). Stdlib-only (see ``paths``): the memory command
imports it under a plain ``python3``.
"""

import enum
import http.client
import json
import os
import signal
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final, NamedTuple
from urllib.parse import quote

from oom_priority import app_registry, ledger, owners
from oom_priority.background_runners import BackgroundRunner, runners_by_pid
from oom_priority.owners import (
    AgentFacts,
    AgentKind,
    FetchJson,
    OwnerUnreadableError,
    ScreenControl,
)
from oom_priority.processes import (
    Process,
    ProcessRole,
    chat_agent_id,
    read_processes,
    role_pids_of_agent,
)
from oom_priority.proctree import list_descendant_pids
from oom_priority.registry import agent_ids_by_pid, lookup_pids_by_agent_id

# Run from the repo root, with the worker's name appended.
# own-process: other-tier -- this module is stdlib-only so workspace_memory.py can import it under a plain python3, and the worker stop is launch_task_skill's, which runs in the root venv
WORKER_STOP_ARGV: Final[tuple[str, ...]] = (
    "uv",
    "run",
    "--no-sync",
    ".agents/skills/launch-task/scripts/create_worker.py",
    "stop",
    "--no-recursive",
    "--name",
)
# Archiving a worker runs mngr, which can take a while; the shell and the Screen answer at once.
_AGENT_STOP_TIMEOUT_SECONDS: Final[float] = 120.0
# The chat app runs its mngr stop under a 120 s bound of its own; waiting past it relays the chat app's answer.
_CHAT_STOP_TIMEOUT_SECONDS: Final[float] = 150.0
_HTTP_TIMEOUT_SECONDS: Final[float] = 30.0
_FORBIDDEN: Final[int] = 403
_NOT_FOUND: Final[int] = 404
_CONFLICT: Final[int] = 409
_BAD_GATEWAY: Final[int] = 502
_SERVICE_UNAVAILABLE: Final[int] = 503
# How much of a failed worker stop's output a refusal carries.
_OUTPUT_TAIL_CHARACTERS: Final[int] = 2000
_PROC_DIR: Final[Path] = Path("/proc")
# An agent's main process found by its command line when the registry holds none for it.
_CLAUDE_PROGRAM: Final[str] = "claude"


class StopKind(enum.Enum):
    CHAT = "chat"
    WORKER = "worker"
    CODE_HELPERS = "code-helpers"
    CHECKS = "checks"
    APP = "app"
    BROWSER = "browser"


ROLE_OF_KIND: Final[Mapping[StopKind, ProcessRole]] = {
    StopKind.CODE_HELPERS: ProcessRole.LANGUAGE_SERVER,
    StopKind.CHECKS: ProcessRole.CHECK,
}


class StopAllowance(enum.Enum):
    """Whether something may be stopped: as asked, only when forced, or never."""

    YES = "yes"
    IN_USE = "in use"
    NEVER = "never"


class StopVerdict(NamedTuple):
    """Whether something may be stopped, and why not when it may not be as asked."""

    allowance: StopAllowance
    reason: str | None


STOPPABLE: Final[StopVerdict] = StopVerdict(StopAllowance.YES, None)
CHECKS_VERDICT: Final[StopVerdict] = StopVerdict(
    StopAllowance.IN_USE,
    "a test or check in progress: the agent sees it fail",
)
UNREAD_AGENTS_VERDICT: Final[StopVerdict] = StopVerdict(
    StopAllowance.IN_USE,
    "the chat app did not answer, so it may be mid-turn",
)
UNREAD_SCREEN_VERDICT: Final[StopVerdict] = StopVerdict(
    StopAllowance.IN_USE,
    "the Screen did not answer, so an agent may be using it",
)


class StopRefusedError(Exception):
    """A stop that could not be carried out: the HTTP status a route answers it with, and why, in words a user
    can read."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class StopNeedsForceError(StopRefusedError):
    """A stop of something in use, refused unless the caller forces it."""

    def __init__(self, detail: str) -> None:
        super().__init__(_CONFLICT, detail)


def agent_verdict(agent: AgentFacts) -> StopVerdict:
    """Whether an agent may be stopped, from what the chat app reports about it."""
    if agent.kind is AgentKind.PRIMARY:
        return StopVerdict(StopAllowance.NEVER, "the workspace's own services agent")
    if agent.kind is AgentKind.ROOM:
        return StopVerdict(StopAllowance.NEVER, "a room's reader, not an agent's chat")
    if agent.is_main_chat:
        return StopVerdict(
            StopAllowance.NEVER,
            "the main chat: the chat app starts it again as soon as it stops",
        )
    if agent.is_busy:
        return StopVerdict(
            StopAllowance.IN_USE,
            "mid-turn or waiting on a background task",
        )
    return STOPPABLE


def screen_verdict(control: ScreenControl) -> StopVerdict:
    """Whether the Screen, or a browser on it, may be stopped, from who drives it."""
    if control.is_agent_driving:
        who = f"agent {control.agent_name}" if control.agent_name else "an agent"
        return StopVerdict(StopAllowance.IN_USE, f"{who} is using the Screen")
    return STOPPABLE


def strictest(verdicts: Iterable[StopVerdict]) -> StopVerdict:
    """The most binding of several verdicts (several agents of one chat), or STOPPABLE for none."""
    order = (StopAllowance.NEVER, StopAllowance.IN_USE, StopAllowance.YES)
    return min(
        verdicts, key=lambda verdict: order.index(verdict.allowance), default=STOPPABLE
    )


def _enforce(verdict: StopVerdict, is_forced: bool) -> None:
    if verdict.allowance is StopAllowance.NEVER:
        raise StopRefusedError(_FORBIDDEN, f"Cannot be stopped: {verdict.reason}")
    if verdict.allowance is StopAllowance.IN_USE and not is_forced:
        raise StopNeedsForceError(f"In use: {verdict.reason}")


def _detail_of(body: bytes) -> str:
    """The reason under ``detail`` in a refusal's JSON body, else its text."""
    text = body.decode("utf-8", errors="replace").strip()
    try:
        document = json.loads(text)
    except ValueError:
        return text
    return str(document.get("detail", "")) if isinstance(document, dict) else text


def _post(url: str, what: str, timeout_seconds: float = _HTTP_TIMEOUT_SECONDS) -> None:
    """POST to ``url`` with no body. Raises StopRefusedError with ``what``'s own refusal (a 5xx as 502), or 502
    when it cannot be reached."""
    request = urllib.request.Request(url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds):
            return
    except urllib.error.HTTPError as error:
        detail = _detail_of(error.read())
        raise StopRefusedError(
            error.code if error.code < 500 else _BAD_GATEWAY,
            detail or f"{what} answered {error.code}",
        ) from error
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        reason = error.reason if isinstance(error, urllib.error.URLError) else error
        raise StopRefusedError(
            _BAD_GATEWAY, f"Could not reach {what}: {reason}"
        ) from error


def _running_agents(
    repo_root: Path, fetch_json: FetchJson, matches: Callable[[AgentFacts], bool]
) -> list[AgentFacts] | None:
    """The agents ``matches`` picks that may hold memory; None when the chat app cannot be asked. A chat's earlier
    agents, stopped when it handed off, run nothing and decide nothing."""
    try:
        agents = owners.read_agents(owners.resolve_chat_app_url(repo_root), fetch_json)
    except OwnerUnreadableError:
        return None
    return [agent for agent in agents if matches(agent) and agent.may_hold_memory]


def _agents_verdict(agents: list[AgentFacts] | None) -> StopVerdict:
    if agents is None:
        return UNREAD_AGENTS_VERDICT
    return strictest(agent_verdict(agent) for agent in agents)


def _matcher(kind: StopKind, target: str) -> Callable[[AgentFacts], bool]:
    """Which agents a stop of ``kind`` names: a chat's by its chat id, a worker by its name."""
    if kind is StopKind.CHAT:
        return lambda agent: agent.chat_id == target
    return lambda agent: agent.name == target


def _screen_verdict(repo_root: Path, fetch_json: FetchJson) -> StopVerdict:
    try:
        control = owners.read_screen_control(
            owners.resolve_screen_service_url(repo_root, os.environ), fetch_json
        )
    except OwnerUnreadableError:
        return UNREAD_SCREEN_VERDICT
    return screen_verdict(control)


def stop_chat(chat_id: str, repo_root: Path) -> None:
    chat_url = owners.resolve_chat_app_url(repo_root)
    if chat_url is None:
        raise StopRefusedError(
            _SERVICE_UNAVAILABLE,
            "The chat app is not registered, so the chat cannot be stopped",
        )
    _post(
        f"{chat_url}/api/chats/{quote(chat_id, safe='')}/stop",
        "the chat app",
        _CHAT_STOP_TIMEOUT_SECONDS,
    )


def stop_worker(
    name: str,
    repo_root: Path,
    argv_prefix: Sequence[str] = WORKER_STOP_ARGV,
) -> None:
    try:
        finished = subprocess.run(
            [*argv_prefix, name],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=_AGENT_STOP_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StopRefusedError(
            _BAD_GATEWAY, f"Could not stop the worker {name}: {error}"
        ) from error
    if finished.returncode != 0:
        output = (finished.stderr.strip() or finished.stdout.strip())[
            -_OUTPUT_TAIL_CHARACTERS:
        ]
        raise StopRefusedError(
            _BAD_GATEWAY,
            f"Could not stop the worker {name}"
            + (f": {output}" if output else f" (exit {finished.returncode})"),
        )


def stop_agent_role(
    agent_id: str,
    role: ProcessRole,
    procs: Mapping[int, Process] | None = None,
    agents: Mapping[int, str] | None = None,
) -> int:
    """Stop every process of an agent's language servers, or of its test runs and code checks; how many were
    told to stop.

    Raises StopRefusedError when the agent has none running, or one is not ours to stop.
    """
    live = procs if procs is not None else read_processes()
    registered = agents if agents is not None else agent_ids_by_pid()
    pids = role_pids_of_agent(live, registered, agent_id, role)
    if not pids:
        raise StopRefusedError(_NOT_FOUND, f"That agent has no {role.value}s running")
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue  # gone on its own between the walk and now
        except PermissionError as error:
            raise StopRefusedError(
                _FORBIDDEN, f"Process {pid} is not ours to stop"
            ) from error
    return len(pids)


def apps_on_program(program: str, repo_root: Path) -> tuple[list[dict], list[dict]]:
    """The registry's apps that ``program`` runs, and every app in it."""
    apps = app_registry.read_app_rows(owners.registry_file(repo_root))
    return [
        app for app in apps if app.get("program") == program and app.get("name")
    ], apps


def quit_program(program: str, repo_root: Path) -> None:
    """Quit every app ``program`` runs, which closes their windows and stops it. Raises StopRefusedError for a
    program no app may be stopped on, and when one of its apps will not quit, naming those already quit."""
    on_program, apps = apps_on_program(program, repo_root)
    if not on_program:
        raise StopRefusedError(_NOT_FOUND, f"No app runs as {program}")
    titles = ", ".join(app_registry.app_title(app) for app in on_program)
    if not any(app_registry.is_stoppable_app(app, apps) for app in on_program):
        raise StopRefusedError(_FORBIDDEN, f"{titles} cannot be quit to free memory")
    shell_url = owners.resolve_shell_url(os.environ)
    quit_so_far: list[str] = []
    for app in on_program:
        try:
            _post(
                f"{shell_url}/api/apps/{quote(str(app['name']), safe='')}/quit",
                "the workspace",
            )
        except StopRefusedError as refused:
            if not quit_so_far:
                raise
            raise StopRefusedError(
                refused.status,
                f"{refused.detail} ({', '.join(quit_so_far)} already quit)",
            ) from refused
        quit_so_far.append(app_registry.app_title(app))


def stop_browser(name: str, repo_root: Path) -> None:
    screen_url = owners.resolve_screen_service_url(repo_root, os.environ)
    _post(f"{screen_url}/browsers/{quote(name, safe='')}/stop", "the Screen")


def _command_lines(proc_dir: Path) -> dict[int, list[str]]:
    """Every process's command line, by pid; a process that is gone or not ours to read is left out."""
    lines: dict[int, list[str]] = {}
    try:
        entries = list(proc_dir.iterdir())
    except OSError:
        return lines
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            argv = [a for a in (entry / "cmdline").read_bytes().split(b"\0") if a]
        except OSError:
            continue
        lines[int(entry.name)] = [a.decode(errors="replace") for a in argv]
    return lines


def _claude_pids_of(agent_id: str, proc_dir: Path) -> list[int]:
    """The claude processes whose command line names ``agent_id``'s state dir: an agent the registry has no live
    entry for, as ``processes.agent_pids`` finds one. Reads only command lines."""
    return [
        pid
        for pid, words in _command_lines(proc_dir).items()
        if words
        and Path(words[0]).name == _CLAUDE_PROGRAM
        and chat_agent_id(" ".join(words)) == agent_id
    ]


def agent_runners(agent_id: str, proc_dir: Path = _PROC_DIR) -> dict[int, BackgroundRunner]:
    """The detached runners of the commands ``agent_id`` started with ``run_in_background.py``, by pid."""
    return {
        pid: runner
        for pid, runner in runners_by_pid(_command_lines(proc_dir)).items()
        if runner.agent_id == agent_id
    }


def agent_main_pids(agent_id: str, proc_dir: Path = _PROC_DIR) -> list[int]:
    """``agent_id``'s live main processes: the registry's entries, else its claude found by command line."""
    return lookup_pids_by_agent_id(agent_id, proc_dir) or _claude_pids_of(
        agent_id, proc_dir
    )


class KilledAgent(NamedTuple):
    """What a kill of one agent ended: the pids told to go, and what each background command it ended was for."""

    pids: list[int]
    background_tasks: list[str]


def _sigkill(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return  # gone on its own between the walk and now
    except PermissionError as error:
        raise StopRefusedError(
            _FORBIDDEN, f"Process {pid} is not ours to stop"
        ) from error


def _sigkill_group(leader: int) -> None:
    """SIGKILL the process group ``leader`` leads, so a command's processes that left its tree go with it; a runner
    leads the group of the session it starts. Nothing when ``leader`` leads no group of its own."""
    try:
        if os.getpgid(leader) != leader:
            return
        os.killpg(leader, signal.SIGKILL)
    except ProcessLookupError:
        return
    except PermissionError as error:
        raise StopRefusedError(
            _FORBIDDEN, f"Process group {leader} is not ours to stop"
        ) from error


def kill_agent_processes(agent_id: str, proc_dir: Path = _PROC_DIR) -> KilledAgent:
    """SIGKILL ``agent_id``'s main processes and everything under them, then each of its background commands with
    its runner; what was killed, empty when it runs none. A main process goes first, so it starts nothing new
    while the rest are killed. Raises StopRefusedError for a process that is not ours to kill."""
    roots = agent_main_pids(agent_id, proc_dir)
    pids = [
        pid for root in roots for pid in (root, *list_descendant_pids(root, proc_dir))
    ]
    for pid in pids:
        _sigkill(pid)
    runners = agent_runners(agent_id, proc_dir)
    for runner_pid in runners:
        runner_tree = [runner_pid, *list_descendant_pids(runner_pid, proc_dir)]
        _sigkill_group(runner_pid)
        for pid in runner_tree:
            _sigkill(pid)
        pids.extend(runner_tree)
    return KilledAgent(pids, [runner.description for runner in runners.values()])


def _kill_agents(kind: StopKind, agents: list[AgentFacts], proc_dir: Path) -> None:
    """Kill each agent's processes and record each kill in the shed ledger for ``clean_up`` to finish. Raises
    StopRefusedError when none of them runs a process."""
    is_any_killed = False
    for agent in agents:
        killed = kill_agent_processes(agent.agent_id, proc_dir)
        if killed.pids:
            is_any_killed = True
            ledger.append_memory_stop(
                kind.value,
                agent.agent_id,
                agent.name,
                agent.chat_id,
                killed.pids,
                killed.background_tasks,
            )
    if not is_any_killed:
        raise StopRefusedError(_NOT_FOUND, f"That {kind.value} is not running")


class CleanupAction(enum.Enum):
    """What ``clean_up`` did about one agent."""

    STOPPED = "stopped"
    ARCHIVED = "archived"
    RUNNING_AGAIN = "running again"
    GONE = "gone"
    FAILED = "failed"


# The outcomes of a finished stop that stopped the agent, as against finding it running again or gone.
_STOPPED_OUTCOMES: Final[frozenset[str]] = frozenset(
    {CleanupAction.STOPPED.value, CleanupAction.ARCHIVED.value}
)


class CleanupOutcome(NamedTuple):
    """One agent ``clean_up`` looked at: what it is, what was done, why, and the refusal when it failed."""

    kind: str
    name: str
    action: CleanupAction
    is_memory_stop: bool
    detail: str | None


def _finish_memory_stop(
    stop: ledger.MemoryStop,
    agent: AgentFacts | None,
    repo_root: Path,
    proc_dir: Path,
    worker_stop_argv: Sequence[str],
) -> CleanupAction:
    """Finish one recorded stop; raises StopRefusedError when its owner will not."""
    if agent is None:
        return CleanupAction.GONE
    if agent_main_pids(agent.agent_id, proc_dir):
        return CleanupAction.RUNNING_AGAIN
    if stop.kind == StopKind.WORKER.value:
        if not agent.is_archived:
            stop_worker(agent.name, repo_root, worker_stop_argv)
        return CleanupAction.ARCHIVED
    if agent.state != owners.STOPPED_STATE:
        stop_chat(agent.chat_id, repo_root)
    return CleanupAction.STOPPED


def clean_up(
    repo_root: Path,
    fetch_json: FetchJson = owners.get_json,
    proc_dir: Path = _PROC_DIR,
    worker_stop_argv: Sequence[str] = WORKER_STOP_ARGV,
) -> list[CleanupOutcome]:
    """Finish every stop ``stop`` recorded and has not finished, then stop each chat or worker whose process ended
    without a stop; one at a time, each a line of the answer. Raises OwnerUnreadableError when the chat app
    cannot say which agents there are."""
    agents = owners.read_agents(owners.resolve_chat_app_url(repo_root), fetch_json)
    by_id = {agent.agent_id: agent for agent in agents}
    outcomes: list[CleanupOutcome] = []
    pending = ledger.pending_memory_stops(ledger.read_records())
    # An agent stopped more than once before a cleanup is finished once; its later stops share that outcome.
    finished: dict[str, CleanupAction] = {}
    for stop in pending:
        if stop.agent_id in finished:
            ledger.append_memory_stop_cleaned(stop, finished[stop.agent_id].value)
            continue
        agent = by_id.get(stop.agent_id)
        try:
            action = _finish_memory_stop(
                stop, agent, repo_root, proc_dir, worker_stop_argv
            )
        except StopRefusedError as refused:
            outcomes.append(
                CleanupOutcome(
                    stop.kind,
                    stop.agent_name,
                    CleanupAction.FAILED,
                    True,
                    refused.detail,
                )
            )
            continue
        ledger.append_memory_stop_cleaned(stop, action.value)
        finished[stop.agent_id] = action
        outcomes.append(CleanupOutcome(stop.kind, stop.agent_name, action, True, None))
    recorded = {stop.agent_id for stop in pending}
    last_stop = ledger.last_stop_by_agent(ledger.read_records(), _STOPPED_OUTCOMES)
    for agent in agents:
        if (
            not agent.has_ended
            or agent.agent_id in recorded
            or agent.kind not in (AgentKind.CHAT, AgentKind.WORKER)
            or agent.is_main_chat
            or _is_stopped_since_last_use(agent, last_stop)
            or agent_main_pids(agent.agent_id, proc_dir)
        ):
            continue
        try:
            stop_chat(agent.chat_id, repo_root)
        except StopRefusedError as refused:
            outcomes.append(
                CleanupOutcome(
                    agent.kind.value,
                    agent.name,
                    CleanupAction.FAILED,
                    False,
                    refused.detail,
                )
            )
            continue
        ledger.append_ended_agent_stopped(agent.agent_id, agent.name)
        outcomes.append(
            CleanupOutcome(
                agent.kind.value, agent.name, CleanupAction.STOPPED, False, None
            )
        )
    return outcomes


def _is_stopped_since_last_use(
    agent: AgentFacts, last_stop: Mapping[str, datetime]
) -> bool:
    """Whether the cleanup already stopped ``agent`` and nothing has engaged it since. The chat app can keep listing
    a stopped agent ``DONE`` (its listing learns of the stop only when it next rereads the agents), so the ledger
    says whether it was stopped; an agent a message ran again has been engaged since, and is judged afresh."""
    stopped_at = last_stop.get(agent.agent_id)
    if stopped_at is None:
        return False
    return agent.last_engaged_at is None or agent.last_engaged_at <= stopped_at


def verdict_for(
    kind: StopKind,
    target: str,
    repo_root: Path,
    fetch_json: FetchJson = owners.get_json,
) -> StopVerdict:
    """Whether the thing of ``kind`` that ``target`` names may be stopped now, from its owner's facts."""
    match kind:
        case StopKind.CHAT | StopKind.WORKER:
            return _agents_verdict(
                _running_agents(repo_root, fetch_json, _matcher(kind, target))
            )
        case StopKind.CODE_HELPERS:
            return STOPPABLE
        case StopKind.CHECKS:
            return CHECKS_VERDICT
        case StopKind.APP:
            on_program, _ = apps_on_program(target, repo_root)
            is_screen = any(
                app.get("name") == app_registry.SCREEN_APP_NAME for app in on_program
            )
            return _screen_verdict(repo_root, fetch_json) if is_screen else STOPPABLE
        case StopKind.BROWSER:
            return _screen_verdict(repo_root, fetch_json)


def stop(
    kind: StopKind,
    target: str,
    repo_root: Path,
    is_forced: bool = False,
    fetch_json: FetchJson = owners.get_json,
    proc_dir: Path = _PROC_DIR,
) -> None:
    """Stop one thing of ``kind``: a chat by its chat id, a worker by its agent name, an agent's code helpers or
    its test runs and code checks by its agent id, an app by its program, a browser by its name. ``repo_root`` is
    the main checkout, whose app registry is the live one. A chat or worker is killed and recorded for
    ``clean_up``. Raises StopNeedsForceError for something in use unless ``is_forced``, and StopRefusedError when
    it cannot be stopped."""
    match kind:
        case StopKind.CHAT | StopKind.WORKER:
            _stop_agents(kind, target, repo_root, is_forced, fetch_json, proc_dir)
        case StopKind.CODE_HELPERS | StopKind.CHECKS:
            _enforce(verdict_for(kind, target, repo_root, fetch_json), is_forced)
            stop_agent_role(target, ROLE_OF_KIND[kind])
        case StopKind.APP:
            _enforce(verdict_for(kind, target, repo_root, fetch_json), is_forced)
            quit_program(target, repo_root)
        case StopKind.BROWSER:
            _enforce(verdict_for(kind, target, repo_root, fetch_json), is_forced)
            stop_browser(target, repo_root)


def _stop_agents(
    kind: StopKind,
    target: str,
    repo_root: Path,
    is_forced: bool,
    fetch_json: FetchJson,
    proc_dir: Path,
) -> None:
    agents = _running_agents(repo_root, fetch_json, _matcher(kind, target))
    _enforce(_agents_verdict(agents), is_forced)
    if agents is None:
        raise StopRefusedError(
            _SERVICE_UNAVAILABLE,
            f"The chat app did not answer, so which processes are the {kind.value}'s is unknown",
        )
    _kill_agents(kind, agents, proc_dir)

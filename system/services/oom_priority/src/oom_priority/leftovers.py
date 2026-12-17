"""Processes left behind: ones still running after whatever started them is gone, and finished ones nothing
collected.

A process whose parent exits is handed to the container's first process (pid 1), so a process whose parent is
pid 1 either is one of the container's own (its SSH daemon, the tail that keeps it up, mngr's activity watcher,
an SSH agent, the tmux server every agent's session runs in) or outlived what started it. The tmux server's
command line names the agent whose start forked it, so a container's own process is never judged by the agent it
names. Any other one that names an agent, by the agent's state dir on its command line
(mngr's per-agent activity loop) or by ``MNGR_AGENT_ID`` in its environment, belongs to that agent while the agent
runs, and is left behind once the agent has stopped or is gone. An agent whose process ended by itself (``DONE``)
still has its terminal, and what waits on it is cleaned up with the agent (``stopping.clean_up``), so it is not
counted here. A ``run_in_background.py`` runner names its agent and its chat on its command line
(``background_runners``), and drops the agent's id from its environment: it outlives a stop of its agent on purpose,
to report how its command ended to the chat's next agent, and may retry that delivery for hours, so it is left
behind only once the chat app no longer lists its chat.

A zombie has exited but its parent never collected its exit status. Nothing can kill it: only its parent can
collect it, or its parent's exit hands it to pid 1, which does. Under gVisor the memory guard can also keep
picking a zombie, freeing nothing each time.

Stdlib-only (see ``paths``): reads ``stat``, ``cmdline`` and ``environ`` of each process and nothing else.
"""

from collections.abc import Mapping, Set
from pathlib import Path
from typing import Final, NamedTuple

from oom_priority.background_runners import read_runner
from oom_priority.processes import chat_agent_id

INIT_PID: Final[int] = 1
_ZOMBIE_STATE: Final[str] = "Z"
_AGENT_ID_ENV_VAR: Final[str] = "MNGR_AGENT_ID"
# The container's own processes under pid 1, by command (``command_name``).
CONTAINER_OWN_COMMANDS: Final[frozenset[str]] = frozenset(
    {"sshd", "tail", "ssh-agent", "activity_watcher.sh", "supervisord", "tini", "tmux"}
)
_INTERPRETERS: Final[frozenset[str]] = frozenset({"bash", "sh", "python3", "python"})


class ProcessFacts(NamedTuple):
    """One process, as far as whether it was left behind goes: the agent it names, and for a background
    command's runner, the chat it reports to."""

    pid: int
    ppid: int
    state: str
    comm: str
    argv: tuple[str, ...]
    agent_id: str | None
    runner_chat_id: str | None = None


class Leftover(NamedTuple):
    """A process still running after what started it is gone; the agent it names, if any."""

    pid: int
    command: str
    agent_id: str | None


class Zombie(NamedTuple):
    """A finished process its parent never collected, and that parent."""

    pid: int
    comm: str
    parent_pid: int
    parent_command: str


def _read_facts(entry: Path) -> ProcessFacts | None:
    try:
        stat = (entry / "stat").read_text()
        argv = tuple(
            a.decode(errors="replace")
            for a in (entry / "cmdline").read_bytes().split(b"\0")
            if a
        )
    except OSError:
        return None  # gone mid-walk, or not ours to read
    comm = stat[stat.find("(") + 1 : stat.rfind(")")]
    fields = stat[stat.rfind(")") + 1 :].split()
    if len(fields) < 2 or not fields[1].isdigit():
        return None
    try:
        environ = (entry / "environ").read_bytes().split(b"\0")
    except OSError:
        environ = []
    prefix = f"{_AGENT_ID_ENV_VAR}=".encode()
    env_agent = next(
        (
            item[len(prefix) :].decode(errors="replace")
            for item in environ
            if item.startswith(prefix)
        ),
        None,
    )
    runner = read_runner(argv)
    return ProcessFacts(
        pid=int(entry.name),
        ppid=int(fields[1]),
        state=fields[0],
        comm=comm,
        argv=argv,
        agent_id=chat_agent_id(" ".join(argv))
        or env_agent
        or (runner.agent_id if runner is not None else None),
        runner_chat_id=runner.chat_id if runner is not None else None,
    )


def read_process_facts(proc_dir: Path = Path("/proc")) -> dict[int, ProcessFacts]:
    """Every process ``proc_dir`` lists, by pid; none on a host without one (macOS)."""
    try:
        entries = [entry for entry in proc_dir.iterdir() if entry.name.isdigit()]
    except OSError:
        return {}
    facts = (_read_facts(entry) for entry in entries)
    return {fact.pid: fact for fact in facts if fact is not None}


def command_name(argv: tuple[str, ...], comm: str) -> str:
    """What a process runs: its program's name, or the script an interpreter runs, else its ``comm``."""
    if not argv:
        return comm
    program = Path(argv[0].split()[0]).name.rstrip(":") if argv[0].split() else comm
    if program in _INTERPRETERS and len(argv) > 1 and not argv[1].startswith("-"):
        return Path(argv[1]).name
    return program


def describe(fact: ProcessFacts, width: int = 100) -> str:
    """A process's command line on one line, cut to ``width``, or its ``comm`` when it has none."""
    text = " ".join(" ".join(fact.argv).split()) or fact.comm
    return text if len(text) <= width else text[: width - 3] + "..."


def find_leftovers(
    facts: Mapping[int, ProcessFacts],
    running_agent_ids: Set[str] | None,
    ended_agent_ids: Set[str],
    listed_chat_ids: Set[str],
) -> list[Leftover]:
    """The processes whose parent is pid 1 and that neither the container nor a running agent accounts for, by
    pid. ``running_agent_ids`` is None when nothing could say which agents run, and then a process that names an
    agent is not judged; one naming an agent in ``ended_agent_ids`` is that agent's, cleaned up with it. A
    background command's runner is its chat's while the chat app lists the chat (``listed_chat_ids``), in any
    state."""
    leftovers: list[Leftover] = []
    for fact in sorted(facts.values(), key=lambda fact: fact.pid):
        if fact.ppid != INIT_PID or fact.state == _ZOMBIE_STATE:
            continue
        if command_name(fact.argv, fact.comm) in CONTAINER_OWN_COMMANDS:
            continue
        if fact.runner_chat_id is not None and (
            running_agent_ids is None or fact.runner_chat_id in listed_chat_ids
        ):
            continue
        if fact.agent_id is not None and (
            running_agent_ids is None
            or fact.agent_id in running_agent_ids
            or fact.agent_id in ended_agent_ids
        ):
            continue
        leftovers.append(Leftover(fact.pid, describe(fact), fact.agent_id))
    return leftovers


def find_zombies(facts: Mapping[int, ProcessFacts]) -> list[Zombie]:
    """The finished processes their parent has not collected, by pid."""
    zombies: list[Zombie] = []
    for fact in sorted(facts.values(), key=lambda fact: fact.pid):
        if fact.state != _ZOMBIE_STATE:
            continue
        parent = facts.get(fact.ppid)
        zombies.append(
            Zombie(
                fact.pid,
                fact.comm,
                fact.ppid,
                describe(parent) if parent is not None else "(gone)",
            )
        )
    return zombies

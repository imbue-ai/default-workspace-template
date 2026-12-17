#!/usr/bin/env python3
"""What holds this workspace's memory, measured the way the memory guard measures it, what could be
stopped to free some, and stopping it.

    workspace_memory.py free                  the free memory the guard acts on
    workspace_memory.py list                  everything holding memory, largest first
    workspace_memory.py list --stoppable      only what could be stopped
    workspace_memory.py list --json           the whole report as JSON
    workspace_memory.py show <pid or name>    one process, or one chat, app, service or browser
    workspace_memory.py guard-order           the processes in the order the guard would stop them
    workspace_memory.py stop <kind> <name>    stop one row ``list`` says could be stopped
    workspace_memory.py stop --force ...      stop one that is in use, interrupting it
    workspace_memory.py cleanup               finish the chat and worker stops, once memory is free

The ``free-workspace-memory`` skill is the flow around it: a lead runs ``list --stoppable`` after one of
its agents reports a shed, shows the user the list next to the free memory, and stops only what the
user approves (an update is the one flow that stops some of them on its own judgment, without asking,
and a scheduled update goes furthest; see the ``update-self`` skill). Only ``stop`` changes anything,
and only for a row the listing offers, through ``oom_priority.stopping``, whose rule decides what may
be stopped as asked, what only with ``--force`` because stopping it interrupts work in progress, and
what never; the System Monitor's Stop buttons go through the same rule. A chat or worker ``stop`` kills
its processes and frees their memory at once; ``cleanup`` later runs the stop its owner records, which
costs memory of its own, so it waits until the stops have freed some (``oom_priority.stopping``).

Every figure is anonymous memory, what a process made for itself and roughly what stopping it
frees, summed over the processes that belong to a chat, an app, a service or a browser. Which
processes those are is ``oom_priority.processes``' answer, the one the System Monitor app's
breakdown uses, so the two agree: an agent's code helpers (its language servers), and its test runs and code checks,
are rows of their own, and the Screen's row holds the stack its Quit ends. The rest of the report
joins what the workspace's owners say about what they run, each read independently so one failing
leaves the others intact:

- free memory, read where the memory guard reads it (``oom_priority.meminfo``): the headroom file
  earlyoom runs with while it is fresh, else ``/proc/meminfo``. The output names both the file and
  the field (``MemAvailable``, else ``MemFree``), because under a memory cap the two files disagree
  and only the guard's own figure says when the next heavy command will be shed. It also says how
  much of that is left before the guard acts, at the share of ``MemTotal`` its program line passes
  as ``-m``: the guard stops processes well before free memory reaches zero;
- agents, from the chat app's listing (``oom_priority.owners.read_agents``): what each is, whether
  it is busy, whether it is the main chat's, and when its chat was last engaged with, which each
  row shows so the oldest can be offered first;
- apps, from the shell's ``GET /api/inventory`` joined to the programs supervisord is running: an
  app the workspace is allowed to stop (with a program of its own that no critical app shares, and
  neither critical nor internal itself), with how many windows show it, since that is what decides
  whether stopping it takes something off the user's screen;
- browsers, from the Screen service's ``GET /browsers``, and who drives the Screen they run on, from
  its ``GET /api/state``;
- what the memory guard stopped in the last hour, from the shed ledger's ``process_shed`` lines
  (``oom_priority.ledger``), named on the line under the free memory.

Whatever cannot be stopped is listed with why, down to the processes nothing above started, and
the shared memory, the files in ``/tmp`` and the rest of what is in use close the list. A source
that cannot be read leaves what it would have decided unknown (``null`` candidates plus a note),
never "nothing to stop".

``free`` reads nothing but the meminfo files and the memory guard's program file, so it is cheap
enough to poll while memory is short.

Self-contained beyond the stdlib-only ``oom_priority``, ``chat_background_tasks`` and
``supervisord_client`` packages (imported via ``sys.path`` inserts), so it runs under a plain
``python3``.
"""

import argparse
import configparser
import enum
import http.client
import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Final, NamedTuple

# import-path: no-venv -- its only imports beyond the standard library are the stdlib-only `oom_priority`, `chat_background_tasks` and `supervisord_client`
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
# import-path: no-venv -- its only imports beyond the standard library are the stdlib-only `oom_priority`, `chat_background_tasks` and `supervisord_client`
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[3] / "libs" / "chat_background_tasks" / "src"),
)
# import-path: no-venv -- its only imports beyond the standard library are the stdlib-only `oom_priority`, `chat_background_tasks` and `supervisord_client`
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[3] / "libs" / "supervisord_client" / "src"),
)

from chat_background_tasks import markers
from oom_priority import ledger
from oom_priority.app_registry import SCREEN_APP_NAME, app_title, is_stoppable_app
from oom_priority.meminfo import (
    HOST_MEMINFO_PATH,
    KIB,
    is_host_meminfo_fresh,
    is_tmpfs,
)
from oom_priority.owners import (
    AgentFacts,
    AgentKind,
    FetchJson,
    OwnerUnreadableError,
    get_json,
    read_agents,
    read_screen_control,
    resolve_chat_app_url,
    resolve_screen_service_url,
    resolve_shell_url,
)
from oom_priority.paths import shed_ledger_path
from oom_priority.processes import (
    Owner,
    OwnerKind,
    Process,
    ProcessRole,
    anonymous_bytes,
    has_breakdown,
    owner_roots,
    owning_program,
    place,
    read_processes,
    unowned_item,
)
from oom_priority.registry import agent_ids_by_pid
from oom_priority.stopping import (
    CHECKS_VERDICT,
    STOPPABLE,
    UNREAD_SCREEN_VERDICT,
    CleanupAction,
    CleanupOutcome,
    StopAllowance,
    StopKind,
    StopNeedsForceError,
    StopRefusedError,
    StopVerdict,
    agent_verdict,
    clean_up,
    screen_verdict,
)
from oom_priority.stopping import stop as stop_one
from supervisord_client.rpc import supervised_pids

# The KIND of a row no stop takes: an agent neither a chat nor a worker, a service, a process nothing started.
SERVICES_AGENT_KIND: Final[str] = "services agent"
ROOM_KIND: Final[str] = "room"
AGENT_KIND: Final[str] = "agent"
SERVICE_KIND: Final[str] = "service"
UNOWNED_KIND: Final[str] = "unowned"
ROW_KIND_OF_AGENT: Final[Mapping[AgentKind, str]] = {
    AgentKind.CHAT: StopKind.CHAT.value,
    AgentKind.WORKER: StopKind.WORKER.value,
    AgentKind.ROOM: ROOM_KIND,
    AgentKind.PRIMARY: SERVICES_AGENT_KIND,
}
# The rows an agent's processes split into by their role, and what each says about stopping it.
ROLE_ROWS: Final[Mapping[ProcessRole, tuple[StopKind, StopVerdict, str]]] = {
    ProcessRole.LANGUAGE_SERVER: (
        StopKind.CODE_HELPERS,
        STOPPABLE,
        "code helpers (language servers) it started; it starts them again when it needs them",
    ),
    ProcessRole.CHECK: (
        StopKind.CHECKS,
        CHECKS_VERDICT,
        "test runs and code checks it started",
    ),
}

HTTP_TIMEOUT_SECONDS: Final[float] = 10.0

BROWSER_RUNNING_LIFECYCLE: Final[str] = "running"

# The shell's inventory document, as workspace_layout's INVENTORY_ROUTE reads it. The one document carries both
# every app and every desktop's windows, so one read answers both sections.
INVENTORY_ROUTE: Final[str] = "/api/inventory"

MEMINFO_PREFERRED_FIELD: Final[str] = "MemAvailable"
MEMINFO_FALLBACK_FIELD: Final[str] = "MemFree"
MEMINFO_TOTAL_FIELD: Final[str] = "MemTotal"
# The memory guard's supervisord program, whose ``-m <term>[,<kill>]`` is the share of MemTotal, in
# percent, at or below which it starts stopping processes.
EARLYOOM_PROGRAM_CONF: Final[Path] = (
    Path(__file__).resolve().parents[3] / "supervisord.conf.d" / "earlyoom.conf"
)
EARLYOOM_PROGRAM_SECTION: Final[str] = "program:earlyoom"
EARLYOOM_THRESHOLD_FLAG: Final[str] = "-m"
# The names earlyoom's ``--avoid <regex>`` shields, and how many band points lower it scores them
# (OOM_SCORE_AVOID in the fork's kill.c).
EARLYOOM_AVOID_FLAG: Final[str] = "--avoid"
EARLYOOM_AVOID_BAND_POINTS: Final[int] = -300
# earlyoom never picks a process with this ``oom_score_adj``, nor the container's init.
NEVER_KILLED_OOM_SCORE_ADJ: Final[int] = -1000
INIT_PID: Final[int] = 1
GUARD_ORDER_DEFAULT_ROWS: Final[int] = 15
COMMAND_COLUMN_WIDTH: Final[int] = 100
SCRATCH_DIR: Final[Path] = Path("/tmp")
KIB_PER_MIB: Final[int] = 1024
# How far back ``list`` names what the memory guard stopped, and how many of the largest rows it cannot offer
# ``list --stoppable`` names after what it can.
RECENT_SHEDS_WINDOW: Final[timedelta] = timedelta(hours=1)
NOT_OFFERED_ROWS: Final[int] = 3
README_SECTION: Final[str] = (
    'system/services/oom_priority/README.md, "Workspace memory"'
)

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[4]
_PROC_DIR: Final[Path] = Path("/proc")

ReadSupervisedPids = Callable[[], Mapping[str, int]]


ReadScratchKib = Callable[[], "int | None"]


class ListFormat(enum.Enum):
    """What ``list`` prints: everything holding memory, only what could be stopped, or the whole
    report as JSON."""

    EVERYTHING = "everything"
    STOPPABLE = "stoppable"
    JSON = "json"


class CanStop(enum.Enum):
    """Whether a row could be stopped to free memory, as ``list`` prints it. ``ON_SCREEN`` is an
    app or a browser a window shows: stopping it takes something off the user's screen, so it is
    offered after the rest. ``IN_USE`` stops only with ``stop --force``: stopping it interrupts work
    in progress, so it is offered last."""

    YES = "yes"
    ON_SCREEN = "on screen"
    IN_USE = "with --force"
    NO = "no"
    UNKNOWN = "unknown"


def _can_stop(verdict: StopVerdict, is_on_screen: bool) -> CanStop:
    if verdict.allowance is StopAllowance.IN_USE:
        return CanStop.IN_USE
    return CanStop.ON_SCREEN if is_on_screen else CanStop.YES


class FreeMemory(NamedTuple):
    """Free memory as the memory guard reads it, naming the file and the field it came from."""

    source: str
    field: str
    free_kib: int
    total_kib: int | None
    # Where the guard starts stopping processes, in percent of MemTotal; None when its program could not be read.
    shed_percent: float | None

    @property
    def shed_line_kib(self) -> int | None:
        if self.shed_percent is None or self.total_kib is None:
            return None
        return int(self.total_kib * self.shed_percent / 100)

    @property
    def room_kib(self) -> int | None:
        """Free memory above the guard's line: what a command can take before the guard stops something."""
        shed_line_kib = self.shed_line_kib
        return None if shed_line_kib is None else max(self.free_kib - shed_line_kib, 0)


class Holding(NamedTuple):
    """The processes that belong to one owner and the memory they made for themselves."""

    # The processes the owner's tree starts at: an agent's main processes, a program's own, a
    # browser's processes that carry its profile.
    root_pids: tuple[int, ...]
    process_pids: tuple[int, ...]
    # None when none of its processes could be read.
    anonymous_kib: int | None


_NOTHING_HELD: Final[Holding] = Holding((), (), None)


class ProcessTable(NamedTuple):
    """One reading of every process and what each owner holds.

    ``holdings`` is each owner's own processes; ``role_holdings`` an agent's language servers and its
    test runs and code checks, apart from them. ``unowned`` is what no agent, program or browser
    started, by the item ``oom_priority.processes.unowned_item`` counts it under."""

    processes: Mapping[int, Process]
    holdings: Mapping[Owner, Holding]
    role_holdings: Mapping[tuple[Owner, ProcessRole], Holding]
    unowned: Mapping[str, Holding]

    def held_by(self, kind: OwnerKind, key: str) -> Holding:
        return self.holdings.get(Owner(kind, key), _NOTHING_HELD)


class AgentCandidate(NamedTuple):
    """A chat or worker that stopping would take out of memory: ``verdict`` says whether only with
    ``--force``."""

    name: str
    agent_id: str
    chat_id: str
    title: str | None
    kind: str
    last_engaged_at: datetime | None
    verdict: StopVerdict
    pids: tuple[int, ...]
    process_pids: tuple[int, ...]
    anonymous_kib: int | None


class RoleCandidate(NamedTuple):
    """An agent's language servers, or its test runs and code checks, stopped apart from the agent."""

    kind: StopKind
    agent_id: str
    # The agent's name and title where the chat app named it, else its id.
    name: str
    title: str | None
    verdict: StopVerdict
    detail: str
    process_pids: tuple[int, ...]
    anonymous_kib: int | None


class WindowIndex(NamedTuple):
    """What the inventory's desktops say: how many windows show each app, and whether one shows the Screen
    (the browser's windows are on it)."""

    count_by_app: Mapping[str, int]
    is_screen_shown: bool


class ShellAnswer(NamedTuple):
    """The shell's inventory document, read and indexed once for every section that needs it, or
    why it could not be. ``windows`` is None when there was no document or it is not shaped as one."""

    url: str
    document: Any | None
    windows: WindowIndex | None
    error: str | None


class AppCandidate(NamedTuple):
    """A running app the workspace is allowed to stop, and how many windows show it.

    ``window_count`` is what a caller weighs: stopping an app no window shows takes nothing off the
    user's screen, while quitting one with windows closes them. ``verdict`` is the Screen's while an
    agent drives it, else stoppable.
    """

    name: str
    display_name: str
    program: str
    window_count: int
    stops_when_no_windows: bool
    verdict: StopVerdict
    pids: tuple[int, ...]
    process_pids: tuple[int, ...]
    anonymous_kib: int | None


class BrowserCandidate(NamedTuple):
    """A running browser, whether a window shows the Screen it runs on, and the Screen's verdict."""

    name: str
    is_on_screen: bool
    verdict: StopVerdict
    tab_count: int
    active_url: str | None
    pids: tuple[int, ...]
    process_pids: tuple[int, ...]
    anonymous_kib: int | None


class HeldEntry(NamedTuple):
    """Something holding memory that is not a candidate, and why: the rest of the answer to "what is
    using the memory"."""

    kind: str
    name: str
    title: str | None
    why: str
    pids: tuple[int, ...]
    process_pids: tuple[int, ...]
    anonymous_kib: int | None
    # Whatever else names it: an agent's id and chat id.
    aliases: tuple[str, ...] = ()


class NotRunning(NamedTuple):
    """A chat, worker or browser its owner lists that runs no process here, so holds no memory: a stop of it is
    refused with its state rather than as unknown. ``state`` is None while the owner still lists it as running
    (its processes were killed before the owner noticed)."""

    kind: StopKind
    name: str
    aliases: tuple[str, ...]
    state: str | None


class AgentSection(NamedTuple):
    """The chats and workers that could be stopped, or None when the chat app could not be read,
    plus what went wrong. ``others`` is the other agents holding memory, each with why it is not a
    candidate; ``roles`` the language servers and the test runs and code checks agents started;
    ``not_running`` the chats and workers the chat app lists that run nothing here."""

    candidates: tuple[AgentCandidate, ...] | None
    notes: tuple[str, ...]
    others: tuple[HeldEntry, ...]
    roles: tuple[RoleCandidate, ...]
    not_running: tuple[NotRunning, ...] = ()


class AppSection(NamedTuple):
    """The stoppable running apps, or None when they could not be determined, plus what went wrong.
    ``others`` is the other running programs, each with why it is not a candidate."""

    candidates: tuple[AppCandidate, ...] | None
    notes: tuple[str, ...]
    others: tuple[HeldEntry, ...]


class BrowserSection(NamedTuple):
    """The running browsers, or None when they could not be determined, plus what went wrong.
    ``others`` is the other browsers holding memory, each with why it is not a candidate;
    ``not_running`` the browsers the Screen service lists that are not running."""

    candidates: tuple[BrowserCandidate, ...] | None
    notes: tuple[str, ...]
    others: tuple[HeldEntry, ...]
    not_running: tuple[NotRunning, ...] = ()


class Totals(NamedTuple):
    """What closes the list so it adds up to the memory in use; each None where it cannot be read.

    ``system_kib`` is what no row holds: the kernel, and the processes this command cannot read."""

    in_use_kib: int | None
    shared_kib: int | None
    temporary_files_kib: int | None
    system_kib: int | None


class RecentShed(NamedTuple):
    """One process the memory guard stopped lately: when, and what it was (an agent by name, else its program)."""

    at: datetime
    what: str


class Report(NamedTuple):
    """Everything the command found."""

    generated_at: datetime
    free_memory: FreeMemory | None
    agents: AgentSection
    apps: AppSection
    browsers: BrowserSection
    # Why who drives the Screen is unknown, when it is.
    screen_notes: tuple[str, ...]
    # The processes no agent, program or browser started.
    unowned: tuple[HeldEntry, ...]
    totals: Totals
    processes: Mapping[int, Process]
    # What the memory guard stopped in the last ``RECENT_SHEDS_WINDOW``, oldest first.
    recent_sheds: tuple[RecentShed, ...]


class Sources(NamedTuple):
    """Where the command reads from; injectable so tests run against a fake ``/proc`` and fake services."""

    proc_dir: Path
    host_meminfo: Path
    earlyoom_program_conf: Path
    fetch_json: FetchJson
    read_supervised_pids: ReadSupervisedPids
    read_scratch_kib: ReadScratchKib
    chat_app_url: str | None
    screen_service_url: str
    shell_url: str
    shed_ledger: Path
    now: datetime


# Free memory


def _parse_meminfo(path: Path) -> dict[str, int]:
    """The ``Key: <n> kB`` lines of a meminfo file, or empty when it cannot be read."""
    try:
        text = path.read_text()
    except OSError:
        return {}
    values_kib: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        fields = rest.split()
        if fields and fields[0].isdigit():
            values_kib[key.strip()] = int(fields[0])
    return values_kib


def _earlyoom_words(program_conf: Path) -> list[str] | None:
    """The words of earlyoom's program line, or None when its program file cannot be read."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(program_conf)
        command = parser.get(EARLYOOM_PROGRAM_SECTION, "command")
    except (configparser.Error, OSError):
        return None
    try:
        return shlex.split(command)
    except ValueError:
        return None


def read_shed_percent(program_conf: Path) -> float | None:
    """The share of MemTotal, in percent, at which earlyoom's program line has it start stopping processes."""
    words = _earlyoom_words(program_conf)
    if words is None or EARLYOOM_THRESHOLD_FLAG not in words[:-1]:
        return None
    threshold = words[words.index(EARLYOOM_THRESHOLD_FLAG) + 1]
    try:
        return float(threshold.split(",")[0])
    except ValueError:
        return None


def read_free_memory(
    proc_meminfo: Path, host_meminfo: Path, now: datetime, shed_percent: float | None
) -> FreeMemory | None:
    """``MemAvailable`` (else ``MemFree``) and ``MemTotal`` from the file the memory guard acts on.

    The same preference ``oom_priority.meminfo.read_meminfo`` applies, and for the same reason:
    under a memory cap the container's ``/proc/meminfo`` describes the whole machine or misses what
    the runtime is charged, so earlyoom reads the headroom file instead while it is fresh. A reader
    who takes ``/proc/meminfo`` for the guard's figure can be several gigabytes out, and will keep
    rerunning a command the guard goes on shedding.
    """
    sources = (
        (host_meminfo, proc_meminfo)
        if is_host_meminfo_fresh(host_meminfo, now.timestamp())
        else (proc_meminfo,)
    )
    for source in sources:
        values_kib = _parse_meminfo(source)
        for field in (MEMINFO_PREFERRED_FIELD, MEMINFO_FALLBACK_FIELD):
            if field in values_kib:
                return FreeMemory(
                    source=str(source),
                    field=field,
                    free_kib=values_kib[field],
                    total_kib=values_kib.get(MEMINFO_TOTAL_FIELD),
                    shed_percent=shed_percent,
                )
    return None


# Process memory


def read_process_table(
    proc_dir: Path, registered_agents: Mapping[int, str], supervised: Mapping[str, int]
) -> ProcessTable:
    """Read every process once and give each to its owner (``oom_priority.processes``)."""
    procs = read_processes(proc_dir)
    roots = owner_roots(procs, registered_agents, supervised)
    root_pids: dict[Owner, list[int]] = {}
    for pid, owner in roots.items():
        if pid in procs:
            root_pids.setdefault(owner, []).append(pid)
    owned: dict[Owner, list[int]] = {}
    in_role: dict[tuple[Owner, ProcessRole], list[int]] = {}
    unowned: dict[str, list[int]] = {}
    for pid in procs:
        placement = place(pid, procs, roots)
        if placement.owner is None:
            if procs[pid].rss:
                unowned.setdefault(unowned_item(procs[pid]), []).append(pid)
        elif placement.role is ProcessRole.OWN:
            owned.setdefault(placement.owner, []).append(pid)
        else:
            in_role.setdefault((placement.owner, placement.role), []).append(pid)
    return ProcessTable(
        processes=procs,
        holdings={
            owner: _holding(root_pids.get(owner, ()), pids, procs)
            for owner, pids in owned.items()
        },
        role_holdings={key: _holding((), pids, procs) for key, pids in in_role.items()},
        unowned={item: _holding((), pids, procs) for item, pids in unowned.items()},
    )


def _holding(
    root_pids: Sequence[int], pids: Sequence[int], procs: Mapping[int, Process]
) -> Holding:
    readings = [
        anonymous
        for anonymous in (anonymous_bytes(procs[pid]) for pid in pids)
        if anonymous is not None
    ]
    return Holding(
        root_pids=tuple(sorted(root_pids)),
        process_pids=tuple(sorted(pids)),
        anonymous_kib=sum(readings) // KIB if readings else None,
    )


# Agents


def _agent_title(agent: AgentFacts) -> str | None:
    return agent.title if agent.title != agent.name else None


def _row_kind(agent: AgentFacts) -> str:
    return ROW_KIND_OF_AGENT[agent.kind]


def classify_agents(
    agents: Sequence[AgentFacts], table: ProcessTable
) -> tuple[list[AgentCandidate], list[HeldEntry]]:
    """The chats and workers whose processes run here, largest memory first, each with whether it
    stops as asked or only when forced (``oom_priority.stopping.agent_verdict``), and every other
    agent holding memory with why it is not a candidate: the main chat, the services agent, a room's
    reader, an agent the chat app reports stopped, and one it does not list at all."""
    candidates: list[AgentCandidate] = []
    others: list[HeldEntry] = []
    listed_ids: set[str] = set()
    for agent in agents:
        listed_ids.add(agent.agent_id)
        holding = table.held_by(OwnerKind.AGENT, agent.agent_id)
        if not holding.process_pids:
            continue
        verdict = (
            agent_verdict(agent)
            if agent.may_hold_memory
            else StopVerdict(
                StopAllowance.NEVER,
                f"the chat app reports it {agent.state}, yet its processes are running",
            )
        )
        if verdict.allowance is StopAllowance.NEVER:
            others.append(
                HeldEntry(
                    kind=_row_kind(agent),
                    name=agent.name,
                    title=_agent_title(agent),
                    why=verdict.reason or "",
                    pids=holding.root_pids,
                    process_pids=holding.process_pids,
                    anonymous_kib=holding.anonymous_kib,
                    aliases=(agent.agent_id, agent.chat_id),
                )
            )
            continue
        candidates.append(
            AgentCandidate(
                name=agent.name,
                agent_id=agent.agent_id,
                chat_id=agent.chat_id,
                title=_agent_title(agent),
                kind=_row_kind(agent),
                last_engaged_at=agent.last_engaged_at,
                verdict=verdict,
                pids=holding.root_pids,
                process_pids=holding.process_pids,
                anonymous_kib=holding.anonymous_kib,
            )
        )
    others += unlisted_agents(
        table, listed_ids, "not in the chat app's list of this workspace's agents"
    )
    return (
        sorted(candidates, key=lambda c: _memory_order(c.anonymous_kib)),
        _largest_first(others),
    )


def unlisted_agents(
    table: ProcessTable, listed_ids: set[str], why: str
) -> list[HeldEntry]:
    """The agents whose processes hold memory although the chat app's listing does not name them."""
    return [
        HeldEntry(
            kind=AGENT_KIND,
            name=owner.key,
            title=None,
            why=why,
            pids=holding.root_pids,
            process_pids=holding.process_pids,
            anonymous_kib=holding.anonymous_kib,
        )
        for owner, holding in table.holdings.items()
        if owner.kind is OwnerKind.AGENT and owner.key not in listed_ids
    ]


def role_candidates(
    table: ProcessTable, agents: Sequence[AgentFacts] | None
) -> list[RoleCandidate]:
    """Every agent's language servers, and its test runs and code checks, largest memory first, named
    by the agent they belong to (its id where the chat app could not name it)."""
    by_id = {agent.agent_id: agent for agent in agents or ()}
    candidates: list[RoleCandidate] = []
    for (owner, role), holding in table.role_holdings.items():
        if owner.kind is not OwnerKind.AGENT:
            continue
        kind, verdict, detail = ROLE_ROWS[role]
        agent = by_id.get(owner.key)
        candidates.append(
            RoleCandidate(
                kind=kind,
                agent_id=owner.key,
                name=owner.key if agent is None else agent.name,
                title=None if agent is None else agent.title,
                verdict=verdict,
                detail=detail,
                process_pids=holding.process_pids,
                anonymous_kib=holding.anonymous_kib,
            )
        )
    return sorted(candidates, key=lambda c: _memory_order(c.anonymous_kib))


def _largest_first(entries: Iterable[HeldEntry]) -> list[HeldEntry]:
    return sorted(entries, key=lambda e: _memory_order(e.anonymous_kib))


def _memory_order(anonymous_kib: int | None) -> tuple[bool, int]:
    """A sort key putting the largest memory first and unknown memory last."""
    return anonymous_kib is None, -(anonymous_kib or 0)


def read_chat_app_agents(sources: Sources) -> tuple[list[AgentFacts] | None, list[str]]:
    """The chat app's agents, or None with a note when it could not be read."""
    try:
        return read_agents(sources.chat_app_url, sources.fetch_json), []
    except OwnerUnreadableError as error:
        return None, [str(error)]


def collect_agent_section(
    agents: Sequence[AgentFacts] | None,
    notes: Sequence[str],
    table: ProcessTable,
) -> AgentSection:
    roles = tuple(role_candidates(table, agents))
    if agents is None:
        return AgentSection(
            candidates=None,
            notes=tuple(notes),
            others=tuple(
                _largest_first(
                    unlisted_agents(
                        table,
                        set(),
                        "the chat app could not be read, so whether it may be stopped is unknown",
                    )
                )
            ),
            roles=roles,
        )
    candidates, others = classify_agents(agents, table)
    return AgentSection(
        candidates=tuple(candidates),
        notes=tuple(notes),
        others=tuple(others),
        roles=roles,
        not_running=tuple(
            NotRunning(
                StopKind.WORKER if agent.kind is AgentKind.WORKER else StopKind.CHAT,
                agent.name,
                (agent.agent_id, agent.chat_id, agent.title),
                None if agent.may_hold_memory else agent.state,
            )
            for agent in agents
            if agent.kind in (AgentKind.CHAT, AgentKind.WORKER)
            and not table.held_by(OwnerKind.AGENT, agent.agent_id).process_pids
        ),
    )


# Browsers


def read_window_index(inventory: Any) -> WindowIndex | None:
    """What the inventory's desktops say about windows, or None when it is not shaped as one
    (which, like an unreachable shell, means "unknown", never "none").
    """
    if not isinstance(inventory, dict) or not isinstance(
        inventory.get("desktops"), list
    ):
        return None
    count_by_app: dict[str, int] = {}
    for desktop in inventory["desktops"]:
        if not isinstance(desktop, dict) or not isinstance(
            desktop.get("windows"), list
        ):
            return None
        for window in desktop["windows"]:
            if not isinstance(window, dict) or not isinstance(window.get("app"), str):
                return None
            app = window["app"]
            count_by_app[app] = count_by_app.get(app, 0) + 1
    return WindowIndex(
        count_by_app=count_by_app,
        is_screen_shown=count_by_app.get(SCREEN_APP_NAME, 0) > 0,
    )


def running_browsers(
    browsers: Sequence[Mapping[str, Any]],
    table: ProcessTable,
    is_on_screen: bool,
    verdict: StopVerdict,
) -> list[BrowserCandidate]:
    """The running browsers, largest memory first."""
    candidates: list[BrowserCandidate] = []
    for browser in browsers:
        name = browser.get("id")
        if (
            not isinstance(name, str)
            or browser.get("lifecycle") != BROWSER_RUNNING_LIFECYCLE
        ):
            continue
        raw_tabs = browser.get("tabs")
        tabs = (
            [tab for tab in raw_tabs if isinstance(tab, dict)]
            if isinstance(raw_tabs, list)
            else []
        )
        active = next((tab for tab in tabs if tab.get("active")), None)
        active_url = active.get("url") if active is not None else None
        holding = table.held_by(OwnerKind.BROWSER, name)
        candidates.append(
            BrowserCandidate(
                name=name,
                is_on_screen=is_on_screen,
                verdict=verdict,
                tab_count=len(tabs),
                active_url=active_url
                if isinstance(active_url, str) and active_url
                else None,
                pids=holding.root_pids,
                process_pids=holding.process_pids,
                anonymous_kib=holding.anonymous_kib,
            )
        )
    return sorted(candidates, key=lambda c: _memory_order(c.anonymous_kib))


def held_browsers(
    table: ProcessTable, why: str, except_names: Iterable[str] = ()
) -> list[HeldEntry]:
    """Every browser whose processes hold memory, bar ``except_names``, as not a candidate."""
    skipped = set(except_names)
    return _largest_first(
        HeldEntry(
            kind=StopKind.BROWSER.value,
            name=owner.key,
            title=None,
            why=why,
            pids=holding.root_pids,
            process_pids=holding.process_pids,
            anonymous_kib=holding.anonymous_kib,
        )
        for owner, holding in table.holdings.items()
        if owner.kind is OwnerKind.BROWSER and owner.key not in skipped
    )


def read_screen_verdict(sources: Sources) -> tuple[StopVerdict, list[str]]:
    """Whether the Screen, and a browser on it, may be stopped as asked, from who drives it; in use, with
    a note, when the Screen service cannot say."""
    try:
        control = read_screen_control(sources.screen_service_url, sources.fetch_json)
    except OwnerUnreadableError as error:
        return UNREAD_SCREEN_VERDICT, [str(error)]
    return screen_verdict(control), []


def _fetch(fetch_json: FetchJson, url: str) -> tuple[Any, str | None]:
    try:
        return fetch_json(url, HTTP_TIMEOUT_SECONDS), None
    except (OSError, http.client.HTTPException, ValueError) as error:
        return None, str(error)


def read_shell_inventory(sources: Sources) -> ShellAnswer:
    """The shell's inventory document, read and indexed once for the app and browser sections both."""
    url = f"{sources.shell_url}{INVENTORY_ROUTE}"
    document, error = _fetch(sources.fetch_json, url)
    return ShellAnswer(
        url=url,
        document=document,
        windows=None if error is not None else read_window_index(document),
        error=error,
    )


def collect_browser_section(
    sources: Sources, shell: ShellAnswer, table: ProcessTable, screen: StopVerdict
) -> BrowserSection:
    fleet_url = f"{sources.screen_service_url}/browsers"
    fleet, fleet_error = _fetch(sources.fetch_json, fleet_url)
    browsers = fleet.get("browsers") if isinstance(fleet, dict) else None
    if fleet_error is not None or not isinstance(browsers, list):
        return BrowserSection(
            None,
            (
                f"could not reach the Screen service at {fleet_url}: {fleet_error}"
                if fleet_error is not None
                else f"the Screen service at {fleet_url} answered without a browsers list",
            ),
            tuple(
                held_browsers(
                    table,
                    "the Screen service could not be read, so whether it may be stopped is unknown",
                )
            ),
        )
    records = [browser for browser in browsers if isinstance(browser, dict)]
    # A browser the service does not list as running is not its to stop, whatever its processes hold.
    running_names = {
        browser.get("id")
        for browser in records
        if browser.get("lifecycle") == BROWSER_RUNNING_LIFECYCLE
    }
    not_running = tuple(
        NotRunning(
            StopKind.BROWSER, name, (), str(browser.get("lifecycle") or "not running")
        )
        for browser in records
        if isinstance(name := browser.get("id"), str) and name not in running_names
    )
    unlisted = held_browsers(
        table,
        "the Screen service does not list it as running",
        except_names=[name for name in running_names if isinstance(name, str)],
    )
    if not running_names:
        return BrowserSection((), (), tuple(unlisted), not_running)

    # Only the shell knows whether a window shows the Screen, which decides the group it is offered in.
    windows = shell.windows
    if windows is None:
        reason = shell.error or "not an inventory document"
        return BrowserSection(
            None,
            (
                f"could not read the shell's windows at {shell.url} ({reason}), so whether a window shows the Screen is unknown",
            ),
            tuple(
                _largest_first(
                    [
                        *unlisted,
                        *held_browsers(
                            table,
                            "whether a window shows the Screen it runs on is unknown",
                            except_names=[browser.name for browser in unlisted],
                        ),
                    ]
                )
            ),
            not_running,
        )
    running = running_browsers(records, table, windows.is_screen_shown, screen)
    return BrowserSection(tuple(running), (), tuple(unlisted), not_running)


# Apps


def stoppable_app_candidates(
    apps: Sequence[Mapping[str, Any]],
    windows: WindowIndex,
    pids_by_program: Mapping[str, int],
    table: ProcessTable,
    screen: StopVerdict,
) -> list[AppCandidate]:
    """The running apps the workspace is allowed to stop (``app_registry.is_stoppable_app``, the rule the
    System Monitor's Quit and ``stop`` share), largest memory first. Only a program supervisord reports
    running is listed: a stopped one frees nothing, and a registry row naming a program supervisord does
    not have at all (a stale row outlives the drop-in that ran it) could not be started again. The Screen
    carries ``screen``, whether an agent drives it.
    """
    candidates: list[AppCandidate] = []
    for app in apps:
        name = app.get("name")
        program = app.get("program")
        if not isinstance(name, str) or not isinstance(program, str):
            continue
        if not is_stoppable_app(app, apps):
            continue
        pid = pids_by_program.get(program)
        if pid is None:
            continue
        holding = table.held_by(OwnerKind.PROGRAM, program)
        candidates.append(
            AppCandidate(
                name=name,
                display_name=app_title(app),
                program=program,
                window_count=windows.count_by_app.get(name, 0),
                stops_when_no_windows=bool(app.get("stop_when_no_windows")),
                verdict=screen if name == SCREEN_APP_NAME else STOPPABLE,
                pids=(pid,),
                process_pids=holding.process_pids,
                anonymous_kib=holding.anonymous_kib,
            )
        )
    return sorted(candidates, key=lambda c: _memory_order(c.anonymous_kib))


def _critical_programs(apps: Sequence[Mapping[str, Any]]) -> set[str]:
    return {
        app["program"]
        for app in apps
        if app.get("critical")
        and isinstance(app.get("program"), str)
        and app["program"]
    }


def held_programs(
    apps: Sequence[Mapping[str, Any]],
    candidates: Sequence[AppCandidate],
    pids_by_program: Mapping[str, int],
    table: ProcessTable,
) -> list[HeldEntry]:
    """Every running program that is not a candidate's, largest memory first, whether an app the
    workspace may not stop (one row per program, since apps can share one) or one of the
    workspace's own services. A program whose processes count under another's (the Screen's stack) is
    that one's row."""
    critical_programs = _critical_programs(apps)
    candidate_programs = {candidate.program for candidate in candidates}
    titles_by_program: dict[str, list[str]] = {}
    for app in apps:
        name = app.get("name")
        program = app.get("program")
        if not isinstance(name, str) or not isinstance(program, str) or not program:
            continue
        if program in candidate_programs:
            continue
        titles_by_program.setdefault(program, []).append(app_title(app))
    entries: list[HeldEntry] = []
    for program, pid in pids_by_program.items():
        if program in candidate_programs or owning_program(program) != program:
            continue
        titles = titles_by_program.get(program)
        holding = table.held_by(OwnerKind.PROGRAM, program)
        entries.append(
            HeldEntry(
                kind=SERVICE_KIND if titles is None else StopKind.APP.value,
                name=program,
                title=None if titles is None else ", ".join(titles),
                why=_why_program_is_held(
                    program, titles is not None, critical_programs
                ),
                pids=(pid,),
                process_pids=holding.process_pids,
                anonymous_kib=holding.anonymous_kib,
            )
        )
    return _largest_first(entries)


def unclassified_programs(
    pids_by_program: Mapping[str, int], table: ProcessTable, why: str
) -> list[HeldEntry]:
    """Every running program, as not a candidate: what is listed when the shell cannot say which
    of them are apps the workspace may stop."""
    return _largest_first(
        HeldEntry(
            kind=SERVICE_KIND,
            name=program,
            title=None,
            why=why,
            pids=(pid,),
            process_pids=table.held_by(OwnerKind.PROGRAM, program).process_pids,
            anonymous_kib=table.held_by(OwnerKind.PROGRAM, program).anonymous_kib,
        )
        for program, pid in pids_by_program.items()
        if owning_program(program) == program
    )


def _why_program_is_held(
    program: str,
    is_app: bool,
    critical_programs: set[str],
) -> str:
    """Why a running program is not a candidate: the most binding reason any app on it carries."""
    if program in critical_programs:
        return "a critical app: the workspace is reached and talked to through it"
    if is_app:
        return "an internal app"
    return "a workspace service, not the user's to stop"


def collect_app_section(
    shell: ShellAnswer,
    pids_by_program: Mapping[str, int],
    table: ProcessTable,
    screen: StopVerdict,
) -> AppSection:
    windows = shell.windows
    apps = shell.document.get("apps") if isinstance(shell.document, dict) else None
    if windows is None or not isinstance(apps, list):
        reason = shell.error or "not an inventory document"
        return AppSection(
            None,
            (
                f"could not read the shell's apps at {shell.url} ({reason}), so which apps run and which windows show them is unknown"
                if windows is None
                else f"the shell at {shell.url} answered without an apps list",
            ),
            tuple(
                unclassified_programs(
                    pids_by_program,
                    table,
                    "the shell could not be read, so whether it is an app the workspace may stop is unknown",
                )
            ),
        )
    if not pids_by_program:
        return AppSection(
            None,
            (
                "could not ask supervisord which programs are running, so which apps hold memory is unknown",
            ),
            (),
        )
    app_records = [app for app in apps if isinstance(app, dict)]
    candidates = stoppable_app_candidates(
        app_records, windows, pids_by_program, table, screen
    )
    return AppSection(
        tuple(candidates),
        (),
        tuple(held_programs(app_records, candidates, pids_by_program, table)),
    )


# The report


def read_recent_sheds(
    records: Sequence[Mapping[str, Any]], now: datetime
) -> tuple[RecentShed, ...]:
    """The memory guard's ``process_shed`` records of the last ``RECENT_SHEDS_WINDOW``, oldest first; a record
    whose time does not parse is left out."""
    sheds: list[RecentShed] = []
    for record in records:
        if record.get("type") != ledger.RECORD_TYPE_PROCESS_SHED:
            continue
        try:
            at = ledger.parse_timestamp(str(record.get("timestamp", "")))
        except ValueError:
            continue
        if now - at > RECENT_SHEDS_WINDOW:
            continue
        agent_name = record.get("agent_name")
        what = (
            f"the {agent_name} agent"
            if isinstance(agent_name, str) and agent_name
            else str(record.get("comm") or "a process")
        )
        sheds.append(RecentShed(at, what))
    return tuple(sorted(sheds, key=lambda shed: shed.at))


def collect_report(sources: Sources) -> Report:
    agents, agent_notes = read_chat_app_agents(sources)
    pids_by_program = sources.read_supervised_pids()
    table = read_process_table(
        sources.proc_dir, agent_ids_by_pid(sources.proc_dir), pids_by_program
    )
    shell = read_shell_inventory(sources)
    screen, screen_notes = read_screen_verdict(sources)
    free_memory = read_free_memory(
        sources.proc_dir / "meminfo",
        sources.host_meminfo,
        sources.now,
        read_shed_percent(sources.earlyoom_program_conf),
    )
    return Report(
        generated_at=sources.now,
        free_memory=free_memory,
        agents=collect_agent_section(agents, agent_notes, table),
        apps=collect_app_section(shell, pids_by_program, table, screen),
        browsers=collect_browser_section(sources, shell, table, screen),
        screen_notes=tuple(screen_notes),
        unowned=tuple(
            _largest_first(
                HeldEntry(
                    kind=UNOWNED_KIND,
                    name=item,
                    title=None,
                    why="not started by a chat, an app, a service or a browser",
                    pids=(),
                    process_pids=holding.process_pids,
                    anonymous_kib=holding.anonymous_kib,
                )
                for item, holding in table.unowned.items()
            )
        ),
        totals=read_totals(free_memory, table, sources.read_scratch_kib()),
        processes=table.processes,
        recent_sheds=read_recent_sheds(
            ledger.read_records(sources.shed_ledger), sources.now
        ),
    )


def read_totals(
    free_memory: FreeMemory | None, table: ProcessTable, scratch_kib: int | None
) -> Totals:
    """The memory in use and the parts of it no process's own memory accounts for.

    The shared memory segments are counted once (``oom_priority.processes.read_smaps``); what is
    left after every process, those and the files in ``/tmp`` is the system's: the kernel and the
    processes that cannot be read. Without a process whose own memory can be read there is nothing
    to take that remainder from, so it is unknown."""
    in_use_kib = (
        None
        if free_memory is None or free_memory.total_kib is None
        else max(free_memory.total_kib - free_memory.free_kib, 0)
    )
    if not has_breakdown(table.processes):
        return Totals(in_use_kib, None, scratch_kib, None)
    shared_kib = sum(p.shmem or 0 for p in table.processes.values()) // KIB
    held_kib = sum(
        holding.anonymous_kib or 0
        for holding in (
            *table.holdings.values(),
            *table.role_holdings.values(),
            *table.unowned.values(),
        )
    )
    return Totals(
        in_use_kib=in_use_kib,
        shared_kib=shared_kib,
        temporary_files_kib=scratch_kib,
        system_kib=None
        if in_use_kib is None
        else max(in_use_kib - held_kib - shared_kib - (scratch_kib or 0), 0),
    )


def read_scratch_kib(path: Path = SCRATCH_DIR) -> int | None:
    """What the files in ``/tmp`` hold of the memory: its used space where it is a tmpfs, None
    where it is on disk or cannot be read."""
    if not is_tmpfs(path):
        return None
    try:
        return shutil.disk_usage(path).used // KIB
    except OSError:
        return None


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _held_to_json(entries: Sequence[HeldEntry]) -> list[dict[str, object]]:
    return [
        {
            "kind": entry.kind,
            "name": entry.name,
            "title": entry.title,
            "why": entry.why,
            "pids": list(entry.pids),
            "anonymous_kib": entry.anonymous_kib,
        }
        for entry in entries
    ]


def _verdict_to_json(verdict: StopVerdict) -> dict[str, object]:
    return {"allowance": verdict.allowance.value, "reason": verdict.reason}


def report_to_json(report: Report) -> dict[str, object]:
    """The report as JSON."""
    free = report.free_memory
    agents = report.agents.candidates
    apps = report.apps.candidates
    browsers = report.browsers.candidates
    return {
        "generated_at": _iso(report.generated_at),
        "free_memory": None
        if free is None
        else {
            "field": free.field,
            "free_kib": free.free_kib,
            "total_kib": free.total_kib,
            "source": free.source,
            "shed_line_kib": free.shed_line_kib,
            "room_kib": free.room_kib,
        },
        "agents": {
            "candidates": None
            if agents is None
            else [
                {
                    "name": agent.name,
                    "id": agent.agent_id,
                    "chat_id": agent.chat_id,
                    "title": agent.title,
                    "kind": agent.kind,
                    "last_engaged_at": None
                    if agent.last_engaged_at is None
                    else _iso(agent.last_engaged_at),
                    "stop": _verdict_to_json(agent.verdict),
                    "pids": list(agent.pids),
                    "anonymous_kib": agent.anonymous_kib,
                }
                for agent in agents
            ],
            "roles": [
                {
                    "kind": role.kind.value,
                    "agent_id": role.agent_id,
                    "name": role.name,
                    "title": role.title,
                    "stop": _verdict_to_json(role.verdict),
                    "pids": list(role.process_pids),
                    "anonymous_kib": role.anonymous_kib,
                }
                for role in report.agents.roles
            ],
            "notes": list(report.agents.notes),
            "others": _held_to_json(report.agents.others),
        },
        "apps": {
            "candidates": None
            if apps is None
            else [
                {
                    "name": app.name,
                    "display_name": app.display_name,
                    "program": app.program,
                    "window_count": app.window_count,
                    "stop_when_no_windows": app.stops_when_no_windows,
                    "stop": _verdict_to_json(app.verdict),
                    "pids": list(app.pids),
                    "anonymous_kib": app.anonymous_kib,
                }
                for app in apps
            ],
            "notes": list(report.apps.notes),
            "others": _held_to_json(report.apps.others),
        },
        "browsers": {
            "candidates": None
            if browsers is None
            else [
                {
                    "name": browser.name,
                    "is_on_screen": browser.is_on_screen,
                    "tab_count": browser.tab_count,
                    "active_url": browser.active_url,
                    "stop": _verdict_to_json(browser.verdict),
                    "pids": list(browser.pids),
                    "anonymous_kib": browser.anonymous_kib,
                }
                for browser in browsers
            ],
            "notes": [*report.browsers.notes, *report.screen_notes],
            "others": _held_to_json(report.browsers.others),
        },
        "unowned": _held_to_json(report.unowned),
        "recent_sheds": [
            {"at": _iso(shed.at), "what": shed.what} for shed in report.recent_sheds
        ],
        "totals": {
            "in_use_kib": report.totals.in_use_kib,
            "shared_kib": report.totals.shared_kib,
            "temporary_files_kib": report.totals.temporary_files_kib,
            "system_kib": report.totals.system_kib,
        },
    }


# Rows


class Row(NamedTuple):
    """One thing holding memory as ``list`` and ``show`` print it, whichever section it came from."""

    kind: str
    name: str
    title: str | None
    anonymous_kib: int | None
    can_stop: CanStop
    detail: str
    process_pids: tuple[int, ...]
    # Whatever else names it: an agent's id and chat id, an app's name.
    aliases: tuple[str, ...]
    # When a chat's or worker's chat was last engaged with; None for every other row, and for one never engaged.
    last_engaged_at: datetime | None = None


def _engaged(agent: AgentCandidate, now: datetime) -> str:
    if agent.last_engaged_at is None:
        return "never engaged with"
    return (
        f"last engaged {_duration((now - agent.last_engaged_at).total_seconds())} ago"
    )


def _with_reason(verdict: StopVerdict, detail: str) -> str:
    """A row's detail, led by why stopping it needs ``--force`` when it does."""
    return detail if verdict.reason is None else f"{verdict.reason}; {detail}"


def report_rows(report: Report) -> list[Row]:
    """Every row of the report, largest memory first."""
    rows: list[Row] = []
    for agent in report.agents.candidates or ():
        rows.append(
            Row(
                kind=agent.kind,
                name=agent.name,
                title=agent.title,
                anonymous_kib=agent.anonymous_kib,
                can_stop=_can_stop(agent.verdict, is_on_screen=False),
                detail=_with_reason(
                    agent.verdict, _engaged(agent, report.generated_at)
                ),
                process_pids=agent.process_pids,
                aliases=(agent.agent_id, agent.chat_id),
                last_engaged_at=agent.last_engaged_at,
            )
        )
    for role in report.agents.roles:
        rows.append(
            Row(
                kind=role.kind.value,
                name=role.name,
                title=role.title,
                anonymous_kib=role.anonymous_kib,
                can_stop=_can_stop(role.verdict, is_on_screen=False),
                detail=_with_reason(role.verdict, role.detail),
                process_pids=role.process_pids,
                aliases=(role.agent_id,),
            )
        )
    for app in report.apps.candidates or ():
        detail = f"{_windows_show(app.window_count)}; " + (
            "stops by itself once none does"
            if app.stops_when_no_windows
            else "keeps running when none does"
        )
        if app.name == SCREEN_APP_NAME:
            detail += "; quitting it ends the browser and every program on the Screen"
        rows.append(
            Row(
                kind=StopKind.APP.value,
                name=app.program,
                title=app.display_name,
                anonymous_kib=app.anonymous_kib,
                can_stop=_can_stop(app.verdict, is_on_screen=app.window_count > 0),
                detail=_with_reason(app.verdict, detail),
                process_pids=app.process_pids,
                aliases=(app.name,),
            )
        )
    for browser in report.browsers.candidates or ():
        shown = (
            "a window shows the Screen"
            if browser.is_on_screen
            else "no window shows it"
        )
        rows.append(
            Row(
                kind=StopKind.BROWSER.value,
                name=browser.name,
                title=browser.active_url,
                anonymous_kib=browser.anonymous_kib,
                can_stop=_can_stop(browser.verdict, browser.is_on_screen),
                detail=_with_reason(
                    browser.verdict,
                    f"{shown}; {_count(browser.tab_count, 'tab')}, kept when it stops",
                ),
                process_pids=browser.process_pids,
                aliases=(),
            )
        )
    sections = (
        (report.agents.others, report.agents.candidates is None),
        (report.apps.others, report.apps.candidates is None),
        (report.browsers.others, report.browsers.candidates is None),
        (report.unowned, False),
    )
    for entries, is_unknown in sections:
        for entry in entries:
            rows.append(
                Row(
                    kind=entry.kind,
                    name=entry.name,
                    title=entry.title,
                    anonymous_kib=entry.anonymous_kib,
                    can_stop=CanStop.UNKNOWN if is_unknown else CanStop.NO,
                    detail=entry.why,
                    process_pids=entry.process_pids,
                    aliases=entry.aliases,
                )
            )
    return sorted(rows, key=lambda row: _memory_order(row.anonymous_kib))


def _windows_show(window_count: int) -> str:
    if window_count == 0:
        return "no window shows it"
    return (
        "1 window shows it" if window_count == 1 else f"{window_count} windows show it"
    )


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _mib(kib: int | None) -> str:
    return "?" if kib is None else f"{kib // KIB_PER_MIB} MiB"


def _duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(len(cell) for cell in column) for column in zip(header, *rows)]
    return [
        "  " + "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()
        for row in (header, *rows)
    ]


def render_free_memory(free: FreeMemory | None) -> str:
    if free is None:
        return "Free memory: unknown (no readable meminfo)"
    total = (
        ""
        if free.total_kib is None
        else f"; {MEMINFO_TOTAL_FIELD} {_mib(free.total_kib)}"
    )
    room = (
        ""
        if free.room_kib is None
        else f"; {_mib(free.room_kib)} of it before the memory guard starts stopping processes "
        f"at {free.shed_percent:g}% of {MEMINFO_TOTAL_FIELD}"
    )
    return f"Free memory: {_mib(free.free_kib)} ({free.field} from {free.source}{total}){room}"


def _offer_order(row: Row) -> tuple[bool, datetime, bool, int]:
    """The order ``list --stoppable`` offers a group's rows in: chats and workers first, the one unused the longest
    first (never engaged with before any), then the rest, largest first."""
    is_agent = row.kind in (AgentKind.CHAT.value, AgentKind.WORKER.value)
    engaged = row.last_engaged_at or datetime.min.replace(tzinfo=timezone.utc)
    return (not is_agent, engaged, *_memory_order(row.anonymous_kib))


def render_recent_sheds(report: Report) -> list[str]:
    """What the memory guard stopped lately, on one line, or nothing when it stopped nothing."""
    sheds = report.recent_sheds
    if not sheds:
        return []
    counts: dict[str, int] = {}
    for shed in sheds:
        counts[shed.what] = counts.get(shed.what, 0) + 1
    named = ", ".join(
        f"{what} ({'once' if count == 1 else f'{count} times'})"
        for what, count in sorted(counts.items(), key=lambda item: -item[1])
    )
    ago = _duration((report.generated_at - sheds[-1].at).total_seconds())
    return [
        f"The memory guard stopped {'1 process' if len(sheds) == 1 else f'{len(sheds)} processes'} in the last "
        f"hour, the last {ago} ago: {named}"
    ]


def _row_cells(row: Row) -> tuple[str, ...]:
    return (row.kind, row.name, row.title or "-", _mib(row.anonymous_kib))


def _notes(report: Report) -> list[str]:
    notes = [
        note
        for section in (report.agents, report.apps, report.browsers)
        for note in section.notes
    ]
    return [f"note: {note}" for note in (*notes, *report.screen_notes)]


def render_everything(report: Report) -> str:
    """Everything holding memory in one table, largest first, closed by what no process holds."""
    lines = [
        render_free_memory(report.free_memory),
        *render_recent_sheds(report),
        "",
        "Holding memory, largest first:",
    ]
    rows = report_rows(report)
    totals = report.totals
    closing = [
        ("-", name, "-", _mib(kib), "-", detail)
        for name, kib, detail in (
            ("Shared", totals.shared_kib, "memory programs share, counted once"),
            ("Temporary files", totals.temporary_files_kib, "the files in /tmp"),
            (
                "System",
                totals.system_kib,
                "the rest of what is in use: the kernel, and what cannot be read",
            ),
        )
        if kib is not None
    ]
    lines += _table(
        ("KIND", "NAME", "TITLE", "MEMORY", "CAN STOP", "DETAIL"),
        [(*_row_cells(row), row.can_stop.value, row.detail) for row in rows] + closing,
    )
    if totals.in_use_kib is not None:
        lines.append(f"  In use: {_mib(totals.in_use_kib)}")
    lines += _notes(report)
    lines += [
        "",
        "Memory is each process's own anonymous memory, summed: roughly what stopping it frees.",
        "`list --stoppable` prints only what could be stopped; `show <NAME>` one row's processes.",
        f"Nothing was stopped. Stopping what the user approves: {README_SECTION}.",
    ]
    return "\n".join(lines) + "\n"


def render_stoppable(report: Report) -> str:
    """Only what could be stopped: first what interrupts nothing and takes nothing off the user's
    screen, then the apps and browsers a window shows, then what is in use, which stops only with
    ``stop --force``. Each group lists its chats and workers first, unused the longest first, then
    the rest largest first (``_offer_order``). The free memory heads it, with what the guard stopped
    in the last hour under it, and the ``NOT_OFFERED_ROWS`` largest rows it cannot offer close it,
    in a table of their own that no ``stop`` takes.

    ``update-self``'s prose, which comes from a later release, runs ``list --stoppable`` from the
    workspace's own copy of this command and reads what that copy prints. So the arguments keep
    working, and a row keeps its KIND and the NAME a stop takes
    (``.agents/skills/update-self/references/handoff-contract.md``)."""
    lines = [render_free_memory(report.free_memory), *render_recent_sheds(report)]
    rows = report_rows(report)
    groups = (
        (
            "Can be stopped (idle chats and workers, code helpers, apps and browsers no window shows):",
            CanStop.YES,
        ),
        (
            "On screen now (apps and browsers a window shows; offer these only when the list above is not enough):",
            CanStop.ON_SCREEN,
        ),
        (
            "In use (stopping one interrupts it, so `stop --force` only; offer these last):",
            CanStop.IN_USE,
        ),
    )
    for heading, can_stop in groups:
        group = sorted(
            (row for row in rows if row.can_stop is can_stop), key=_offer_order
        )
        lines += ["", heading]
        lines += (
            _table(
                ("KIND", "NAME", "TITLE", "MEMORY", "DETAIL"),
                [(*_row_cells(row), row.detail) for row in group],
            )
            if group
            else ["  none"]
        )
    unknown = [
        label
        for label, candidates in (
            ("chats and workers", report.agents.candidates),
            ("apps", report.apps.candidates),
            ("browsers", report.browsers.candidates),
        )
        if candidates is None
    ]
    not_offered = [
        row
        for row in rows
        if row.can_stop in (CanStop.NO, CanStop.UNKNOWN) and row.anonymous_kib
    ][:NOT_OFFERED_ROWS]
    if not_offered:
        lines += [
            "",
            "Also holding memory, not offered above (largest first; `list` has every row):",
        ]
        lines += _table(
            ("KIND", "NAME", "TITLE", "MEMORY", "DETAIL"),
            [(*_row_cells(row), row.detail) for row in not_offered],
        )
    lines.append("")
    lines += [
        f"unknown: which {label} could be stopped (see the note below); unknown is not none"
        for label in unknown
    ]
    lines += _notes(report)
    lines += [
        "Memory is each process's own anonymous memory, summed: roughly what stopping it frees.",
        f"Nothing was stopped. Stopping what the user approves: {README_SECTION}.",
    ]
    return "\n".join(lines) + "\n"


# One row, or one process


def _command(process: Process) -> str:
    """A process's command on one line, cut short: an agent's carries its whole prompt."""
    command = " ".join(" ".join(process.argv).split()) or "?"
    if len(command) <= COMMAND_COLUMN_WIDTH:
        return command
    return command[: COMMAND_COLUMN_WIDTH - 3] + "..."


def _process_kib(process: Process) -> int | None:
    anonymous = anonymous_bytes(process)
    return None if anonymous is None else anonymous // KIB


def exact_rows(rows: Sequence[Row], target: str) -> list[Row]:
    """The rows ``target`` names exactly: by name, title or alias, case aside."""
    wanted = target.casefold()
    return [
        row
        for row in rows
        if wanted
        in {text.casefold() for text in (row.name, row.title, *row.aliases) if text}
    ]


def find_rows(rows: Sequence[Row], target: str) -> list[Row]:
    """The rows ``target`` names: by name, title or alias exactly (case aside), else by a title or
    name that contains it."""
    exact = exact_rows(rows, target)
    if exact:
        return exact
    wanted = target.casefold()
    return [
        row
        for row in rows
        if wanted in row.name.casefold() or wanted in (row.title or "").casefold()
    ]


def render_row(row: Row, processes: Mapping[int, Process]) -> str:
    """One row and each of its processes, largest first."""
    lines = [
        f"{row.kind} {row.name}" + (f" ({row.title})" if row.title else ""),
        f"  Memory: {_mib(row.anonymous_kib)}",
        f"  Can stop: {row.can_stop.value} ({row.detail})",
        "  Processes:",
    ]
    own = sorted(
        (processes[pid] for pid in row.process_pids if pid in processes),
        key=lambda process: _memory_order(_process_kib(process)),
    )
    lines += [
        "  " + line
        for line in _table(
            ("PID", "MEMORY", "COMMAND"),
            [
                (str(process.pid), _mib(_process_kib(process)), _command(process))
                for process in own
            ],
        )
    ]
    return "\n".join(lines) + "\n"


def render_process(process: Process, row: Row | None, oom_score_adj: int | None) -> str:
    """One process: its own memory, the band the guard scores it in, and what it belongs to."""
    belongs = (
        "nothing this command lists"
        if row is None
        else f"{row.kind} {row.name}"
        + (f" ({row.title})" if row.title else "")
        + f"; can stop: {row.can_stop.value} ({row.detail})"
    )
    return (
        "\n".join(
            [
                f"Process {process.pid}: {_command(process)}",
                f"  Memory: {_mib(_process_kib(process))} (its own anonymous memory; resident size {_mib(process.rss // KIB)})",
                f"  Band: {'?' if oom_score_adj is None else oom_score_adj} (oom_score_adj; a higher band is stopped sooner)",
                f"  Belongs to: {belongs}",
            ]
        )
        + "\n"
    )


def render_show(report: Report, target: str, proc_dir: Path) -> tuple[str, bool]:
    """What ``show <target>`` prints, and whether the target was found (and was only one thing, or one
    agent's rows)."""
    rows = report_rows(report)
    if target.isdigit():
        pid = int(target)
        process = report.processes.get(pid)
        if process is None:
            return f"No process {pid}.\n", False
        owner = next((row for row in rows if pid in row.process_pids), None)
        return render_process(process, owner, read_oom_score_adj(pid, proc_dir)), True
    matches = find_rows(rows, target)
    if not matches:
        return (
            f"Nothing holding memory is named {target!r}. `list` prints every name.\n",
            False,
        )
    if len({row.name for row in matches}) == 1:
        # One agent's rows: its own, its code helpers' and its test runs', each printed.
        return "".join(render_row(row, report.processes) for row in matches), True
    if len(matches) > 1:
        lines = [f"{target!r} names more than one row; ask for one by its NAME:"]
        lines += _table(
            ("KIND", "NAME", "TITLE", "MEMORY"), [_row_cells(row) for row in matches]
        )
        return "\n".join(lines) + "\n", False
    return render_row(matches[0], report.processes), True


# The memory guard's order


class GuardScore(NamedTuple):
    """One process as the memory guard scores it, in KiB."""

    pid: int
    name: str
    oom_score_adj: int
    is_avoided: bool
    counted_kib: int
    score_kib: int


class GuardOrder(NamedTuple):
    """The processes in the order the guard would stop them, or why that cannot be told."""

    scores: tuple[GuardScore, ...]
    # What one band point is worth: (MemTotal + SwapTotal) / 1000.
    band_point_kib: int
    counts_anonymous: bool
    error: str | None


def read_avoid_pattern(program_conf: Path) -> re.Pattern[str] | None:
    """The process names earlyoom's program line shields with ``--avoid``, or None when it has none."""
    words = _earlyoom_words(program_conf)
    if words is None or EARLYOOM_AVOID_FLAG not in words[:-1]:
        return None
    try:
        return re.compile(words[words.index(EARLYOOM_AVOID_FLAG) + 1])
    except re.error:
        return None


def read_oom_score_adj(pid: int, proc_dir: Path) -> int | None:
    try:
        return int((proc_dir / str(pid) / "oom_score_adj").read_text().strip())
    except (OSError, ValueError):
        return None


def _status_kib(status: str) -> dict[str, int]:
    """The ``Key: <n> kB`` lines of a process's status, in KiB by key."""
    values: dict[str, int] = {}
    for line in status.splitlines():
        key, _, rest = line.partition(":")
        fields = rest.split()
        if len(fields) == 2 and fields[0].isdigit() and fields[1] == "kB":
            values[key] = int(fields[0])
    return values


def _truncating_div(numerator: int, denominator: int) -> int:
    """Integer division as C does it, toward zero: the guard's arithmetic."""
    quotient = abs(numerator) // denominator
    return quotient if numerator >= 0 else -quotient


def read_guard_order(
    proc_dir: Path,
    processes: Mapping[int, Process],
    avoid: re.Pattern[str] | None,
) -> GuardOrder:
    """Score every process as the imbue-ai earlyoom fork does (``kill.c``, ``is_larger_badness``):

        memory + VmSwap + VmPTE + oom_score_adj * (MemTotal + SwapTotal) / 1000

    with ``MemTotal`` and ``SwapTotal`` from ``/proc/meminfo``, 300 band points off for a name
    ``--avoid`` matches, and never pid 1 or a process at -1000. The memory is ``VmRSS`` on a Linux
    kernel, which prints ``RssAnon`` in every process's status, and the smaps ``Anonymous`` total
    under gVisor, which prints none. Ties go to the larger memory. A process whose main thread has
    exited while others run is scored by the guard from those threads, which this does not follow.
    """
    meminfo_kib = _parse_meminfo(proc_dir / "meminfo")
    total_kib = meminfo_kib.get(MEMINFO_TOTAL_FIELD)
    if total_kib is None:
        return GuardOrder(
            (),
            0,
            False,
            f"could not read {MEMINFO_TOTAL_FIELD} from {proc_dir / 'meminfo'}",
        )
    band_base_kib = total_kib + meminfo_kib.get("SwapTotal", 0)
    statuses: dict[int, dict[str, int]] = {}
    for pid in processes:
        try:
            status = (proc_dir / str(pid) / "status").read_text(errors="replace")
        except OSError:
            continue
        values = _status_kib(status)
        # A task with no memory of its own (a kernel thread, a zombie) is never the guard's pick.
        if "VmRSS" in values:
            statuses[pid] = values
    counts_anonymous = not any("RssAnon" in values for values in statuses.values())
    scores: list[GuardScore] = []
    for pid, values in statuses.items():
        if pid == INIT_PID:
            continue
        oom_score_adj = read_oom_score_adj(pid, proc_dir)
        if oom_score_adj is None or oom_score_adj == NEVER_KILLED_OOM_SCORE_ADJ:
            continue
        try:
            name = (proc_dir / str(pid) / "comm").read_text(errors="replace").strip()
        except OSError:
            continue
        counted_kib = values["VmRSS"]
        if counts_anonymous and counted_kib > 0:
            anonymous = processes[pid].anonymous
            if anonymous is None:
                continue
            counted_kib = anonymous // KIB
        is_avoided = avoid is not None and avoid.search(name) is not None
        band = oom_score_adj + (EARLYOOM_AVOID_BAND_POINTS if is_avoided else 0)
        scores.append(
            GuardScore(
                pid=pid,
                name=name,
                oom_score_adj=oom_score_adj,
                is_avoided=is_avoided,
                counted_kib=counted_kib,
                score_kib=counted_kib
                + values.get("VmSwap", 0)
                + values.get("VmPTE", 0)
                + _truncating_div(band * band_base_kib, 1000),
            )
        )
    scores.sort(key=lambda score: (-score.score_kib, -score.counted_kib))
    return GuardOrder(
        tuple(scores), _truncating_div(band_base_kib, 1000), counts_anonymous, None
    )


def render_guard_order(
    order: GuardOrder, rows: Sequence[Row], limit: int | None
) -> str:
    if order.error is not None:
        return f"The memory guard's order is unknown: {order.error}\n"
    row_by_pid = {pid: row for row in rows for pid in row.process_pids}
    shown = order.scores if limit is None else order.scores[:limit]
    lines = [
        "The memory guard stops one process at a time, the highest score first:",
    ]
    lines += _table(
        ("PID", "PROCESS", "BELONGS TO", "BAND", "MEMORY", "SCORE"),
        [
            (
                str(score.pid),
                score.name,
                _belongs_to(row_by_pid.get(score.pid)),
                f"{score.oom_score_adj}" + (" (avoided)" if score.is_avoided else ""),
                _mib(score.counted_kib),
                _mib(score.score_kib),
            )
            for score in shown
        ],
    )
    if len(shown) < len(order.scores):
        lines.append(
            f"  ... and {len(order.scores) - len(shown)} more; `guard-order --all` prints every one."
        )
    lines += [
        "",
        "A score is the process's memory, swap and page tables plus its band (oom_score_adj) times",
        f"{order.band_point_kib / KIB_PER_MIB:.1f} MiB, a thousandth of the workspace's memory and swap. MEMORY is "
        + (
            "its own anonymous memory, as the guard counts it here."
            if order.counts_anonymous
            else "its resident size, as the guard counts it here."
        ),
        "The guard scores a name its --avoid shields 300 band points lower. It acts on one process,",
        "not a whole chat or app: the chat it belongs to may go on running without it.",
    ]
    return "\n".join(lines) + "\n"


def _belongs_to(row: Row | None) -> str:
    if row is None:
        return "-"
    return f"{row.kind} {row.title or row.name}"


# Entry point


class StopPlan(NamedTuple):
    """What stopping one row takes: the row, and the target ``oom_priority.stopping`` stops for it (a chat by its
    chat id, a worker by its name, an agent's code helpers or its test runs by its agent id, an app by its
    program, a browser by its name)."""

    row: Row
    kind: StopKind
    target: str


class StopNotOfferedError(Exception):
    """Why a stop names no row ``list`` says could be stopped."""


_OFFERED: Final[frozenset[CanStop]] = frozenset(
    {CanStop.YES, CanStop.ON_SCREEN, CanStop.IN_USE}
)


def plan_stop(report: Report, kind: StopKind, target: str) -> StopPlan:
    """What stopping the row of ``kind`` that ``target`` names exactly (its NAME, TITLE or an alias, case
    aside) takes. Raises StopNotOfferedError, with why, unless ``list`` offers the row. Whether one in use
    is stopped is ``oom_priority.stopping``'s to decide when it runs."""
    rows = exact_rows(
        [row for row in report_rows(report) if row.kind == kind.value], target
    )
    if not rows:
        stopped = next(
            (
                entry
                for entry in (*report.agents.not_running, *report.browsers.not_running)
                if entry.kind is kind
                and target.casefold()
                in {name.casefold() for name in (entry.name, *entry.aliases)}
            ),
            None,
        )
        if stopped is not None:
            how = (
                "runs no process here"
                if stopped.state is None
                else f"is not running ({stopped.state})"
            )
            raise StopNotOfferedError(
                f"{stopped.name} {how}, so it holds no memory to free"
            )
        raise StopNotOfferedError(f"no {kind.value} is called {target!r}")
    names = sorted({row.name for row in rows})
    if len(names) > 1:
        raise StopNotOfferedError(
            f"{target!r} names {len(names)} of them ({', '.join(names)}); give its NAME"
        )
    # Rows sharing a NAME are one stop: each app on a program is its own row, NAMEd by the program.
    row = next((row for row in rows if row.can_stop in _OFFERED), rows[0])
    if row.can_stop is CanStop.NO:
        raise StopNotOfferedError(f"{row.name} cannot be stopped: {row.detail}")
    if row.can_stop is CanStop.UNKNOWN:
        raise StopNotOfferedError(
            f"whether {row.name} can be stopped is unknown: {row.detail}"
        )
    match kind:
        case StopKind.CHAT:
            (chat_id,) = {
                agent.chat_id
                for agent in report.agents.candidates or ()
                if agent.name == row.name
            }
            return StopPlan(row, kind, chat_id)
        case StopKind.CODE_HELPERS | StopKind.CHECKS:
            (agent_id,) = {
                role.agent_id
                for role in report.agents.roles
                if role.kind is kind and role.name == row.name
            }
            return StopPlan(row, kind, agent_id)
        case StopKind.WORKER | StopKind.APP | StopKind.BROWSER:
            return StopPlan(row, kind, row.name)


StopOne = Callable[[StopKind, str, Path, bool], None]


def run_stop(
    report: Report,
    kind: StopKind,
    target: str,
    repo_root: Path,
    is_forced: bool,
    stop: StopOne = stop_one,
) -> tuple[str, bool]:
    """Stop the row ``target`` names, if ``list`` offers it and, when it is in use, only if forced; what to
    print, and whether it was stopped. ``repo_root`` is the main checkout, whose app registry is the live one."""
    try:
        plan = plan_stop(report, kind, target)
    except StopNotOfferedError as refusal:
        return f"Not stopped: {refusal}.\n", False
    try:
        stop(plan.kind, plan.target, repo_root, is_forced)
    except StopNeedsForceError as in_use:
        return (
            f"Not stopped: {in_use.detail}. `stop --force` stops it anyway, once the user has "
            "approved interrupting it.\n",
            False,
        )
    except StopRefusedError as refused:
        return f"Not stopped: {refused.detail}\n", False
    title = f" ({plan.row.title})" if plan.row.title else ""
    stopped = f"Stopped {kind.value} {plan.row.name}{title}.\n"
    if plan.kind in (StopKind.CHAT, StopKind.WORKER):
        stopped += (
            "Its processes are ended and their memory is free. Once you have stopped what the user approved, "
            "run `cleanup` to finish its stop.\n"
        )
    return stopped, True


def render_cleanup(outcomes: Sequence[CleanupOutcome]) -> tuple[str, bool]:
    """What ``cleanup`` prints, one line per agent, and whether every one was finished."""
    if not outcomes:
        return "Nothing to clean up.\n", True
    lines: list[str] = []
    for outcome in outcomes:
        what = f"{outcome.kind} {outcome.name}"
        why = (
            "stopped to free memory"
            if outcome.is_memory_stop
            else "its process had ended"
        )
        match outcome.action:
            case CleanupAction.STOPPED:
                lines.append(f"Stopped {what} ({why}).")
            case CleanupAction.ARCHIVED:
                lines.append(
                    f"Archived {what} ({why}), so its lead does not restart it."
                )
            case CleanupAction.RUNNING_AGAIN:
                lines.append(f"Left {what} alone: it is running again.")
            case CleanupAction.GONE:
                lines.append(f"Nothing left of {what} to stop.")
            case CleanupAction.FAILED:
                lines.append(f"Could not clean up {what} ({why}): {outcome.detail}")
    is_done = all(outcome.action is not CleanupAction.FAILED for outcome in outcomes)
    return "\n".join(lines) + "\n", is_done


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="What holds this workspace's memory, measured the way the memory guard "
        "measures it, what could be stopped to free some, and stopping it. Only `stop` stops anything."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "free",
        help="Print only the free memory the memory guard acts on, reading nothing but the "
        "meminfo files and the guard's program file.",
    )
    list_parser = commands.add_parser(
        "list",
        help="Print everything holding memory, largest first, with whether each could be "
        "stopped and why not.",
    )
    list_parser.set_defaults(list_format=ListFormat.EVERYTHING)
    list_format = list_parser.add_mutually_exclusive_group()
    list_format.add_argument(
        "--stoppable",
        action="store_const",
        dest="list_format",
        const=ListFormat.STOPPABLE,
        help="Print only what could be stopped: first what takes nothing off the user's "
        "screen, then the apps and browsers a window shows, then what is in use, which stops "
        "only with `stop --force`.",
    )
    list_format.add_argument(
        "--json",
        action="store_const",
        dest="list_format",
        const=ListFormat.JSON,
        help="Print the whole report as JSON.",
    )
    show_parser = commands.add_parser(
        "show",
        help="Print one process, or one chat, app, service or browser with its processes.",
    )
    show_parser.add_argument(
        "target",
        help="A pid, or the NAME or TITLE `list` prints (a chat's title, an app's program).",
    )
    stop_parser = commands.add_parser(
        "stop",
        help="Stop one row `list` says could be stopped: a chat or a worker by ending its processes (`cleanup` "
        "finishes the stop), an agent's code helpers or its test runs, an app by quitting it (which "
        "closes its windows), or a browser (which keeps its tabs). Only after the user has approved it.",
    )
    stop_parser.add_argument(
        "kind",
        choices=[kind.value for kind in StopKind],
        help="The row's KIND.",
    )
    stop_parser.add_argument(
        "target", help="The row's NAME, or its TITLE (a chat's title, an app's name)."
    )
    stop_parser.add_argument(
        "--force",
        action="store_true",
        help="Stop it even while it is in use (a busy chat or worker, a test run, the Screen while an "
        "agent drives it), interrupting that work. Only once the user has approved interrupting it.",
    )
    commands.add_parser(
        "cleanup",
        help="Finish the stops `stop` started for chats and workers (the chat app's stop, a worker's archive), "
        "and stop each chat or worker whose process ended by itself. Run it once the stops have freed memory.",
    )
    guard_parser = commands.add_parser(
        "guard-order",
        help="Print the processes in the order the memory guard would stop them.",
    )
    guard_parser.add_argument(
        "--all",
        action="store_true",
        help=f"Print every process, not only the first {GUARD_ORDER_DEFAULT_ROWS}.",
    )
    return parser


def run(args: argparse.Namespace, now: datetime) -> tuple[str, bool]:
    """What the command prints, and whether it found what it was asked for."""
    if args.command == "free":
        free = read_free_memory(
            _PROC_DIR / "meminfo",
            HOST_MEMINFO_PATH,
            now,
            read_shed_percent(EARLYOOM_PROGRAM_CONF),
        )
        return render_free_memory(free) + "\n", True
    if args.command == "cleanup":
        try:
            return render_cleanup(clean_up(markers.main_checkout(_REPO_ROOT)))
        except OwnerUnreadableError as error:
            return f"Nothing cleaned up: {error}.\n", False
    report = _collect_live_report(now)
    if args.command == "stop":
        # A worker runs this from its own worktree, which has no app registry: the main checkout's is the live one.
        return run_stop(
            report,
            StopKind(args.kind),
            args.target,
            markers.main_checkout(_REPO_ROOT),
            args.force,
        )
    if args.command == "show":
        return render_show(report, args.target, _PROC_DIR)
    if args.command == "guard-order":
        order = read_guard_order(
            _PROC_DIR, report.processes, read_avoid_pattern(EARLYOOM_PROGRAM_CONF)
        )
        limit = None if args.all else GUARD_ORDER_DEFAULT_ROWS
        return render_guard_order(order, report_rows(report), limit), True
    match args.list_format:
        case ListFormat.JSON:
            return json.dumps(report_to_json(report), indent=2) + "\n", True
        case ListFormat.STOPPABLE:
            return render_stoppable(report), True
        case ListFormat.EVERYTHING:
            return render_everything(report), True
    raise AssertionError(f"unhandled list format {args.list_format!r}")


def main() -> None:
    text, is_found = run(build_parser().parse_args(), datetime.now(timezone.utc))
    sys.stdout.write(text)
    sys.exit(0 if is_found else 1)


def _collect_live_report(now: datetime) -> Report:
    main_checkout = markers.main_checkout(_REPO_ROOT)
    return collect_report(
        Sources(
            proc_dir=_PROC_DIR,
            host_meminfo=HOST_MEMINFO_PATH,
            earlyoom_program_conf=EARLYOOM_PROGRAM_CONF,
            fetch_json=get_json,
            read_supervised_pids=supervised_pids,
            read_scratch_kib=read_scratch_kib,
            chat_app_url=resolve_chat_app_url(main_checkout),
            screen_service_url=resolve_screen_service_url(main_checkout, os.environ),
            shell_url=resolve_shell_url(os.environ),
            shed_ledger=shed_ledger_path(),
            now=now,
        )
    )


if __name__ == "__main__":
    main()

"""The update dispatcher: what starts a scheduled update and watches over a running one, with no client present.

The workspace's cron runs it every minute, flock-serialized, from the workspace root. Each tick:

- **dispatches** an armed schedule inside its window (a UTC start minute and a length a client
  wrote, from the user's local hours) when no run has started since the window opened: it checks that no
  run is in flight and no ``updating workspace`` lease is held, starts the update as the next recurrence of
  the Updates chat through the chat app's recurring-chat route, and marks the file with the chat and its
  recurrence. An Updates chat that cannot take the update (it became a room, or the chat app cannot use its
  pointer file) and a chat app that cannot be reached give it a chat of its own instead, through the chat
  app's create route or a bare ``mngr create``. A call that got no answer is repeated as it was sent, under
  the same request id, until it is answered or too old to repeat. A window that closes without a start
  records why in the file. A run with a verdict retires the file;
- **watches** any run whose record has no verdict: a lead that is gone is closed out (``STUCK``,
  its worker stopped with its branch kept, its leases released), and a lead that sits idle with an
  idle worker is reminded that it owes a verdict;
- **holds** the run's lead and worker out of the memory guard's way while the run has no verdict,
  and hands them back to the template's own banding once it has one.

Every update in the Updates chat has the same name, so a run is told from the next by its recurrence id: a
run's dispatch, record, lead, leases, hold and schedule mark match by the id when both sides carry one, and by
the chat's name for a run outside a recurring chat.

This module also holds what the workspace's update routes (``control``) share with the tick: the
state files, the agents listing, the account check, and the start of an update (``create_update_chat``). What
arms a schedule with no client present is the tick's other half, ``arming``.

The Imbue Studio desktop app ships an update program of its own into a workspace
(``workspace_programs/update_dispatcher.py`` in the mngr repository). A desktop from before the workspace's
update routes points the cron line at that program's dispatcher, which reads and writes the same files and
creates a chat for each update: the recurrence client is this library's alone. The formats under
``data/.state/update-apply/`` keep ``UPDATE_PROGRAM_SCHEMA``, and the fields this library adds to them are
additive, which that program ignores.

Everything here is standard library only and runs with no venv: the tick is the watchdog of a
running update, which may have broken the venv.
"""

import fcntl
import functools
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from datetime import datetime, timezone
from enum import StrEnum, auto
from pathlib import Path
from typing import Final, NamedTuple, TypedDict, assert_never

from workspace_update_control.protocol import (
    ARCHIVED_AT_LABEL,
    DISPATCH_RECURRENCE_ID_FIELD,
    LAST_DISPATCH_FILE_PATH,
    LEASE_RECURRENCE_ID_KEY,
    NO_BACKUP_NOTE,
    OLD_STEP_ONE_INSTRUCTION,
    OLD_STEP_TWO_INSTRUCTION_TEMPLATE,
    OUTCOME_ALREADY_RUNNING,
    OUTCOME_CHAT_APP_UNREACHABLE,
    OUTCOME_CHAT_BUSY,
    OUTCOME_CREATE_FAILED,
    OUTCOME_CREATED,
    OUTCOME_NEEDS_SIGN_IN,
    OUTCOME_NO_ANSWER,
    OVERRIDE_NOTE_TEMPLATE,
    PINNED_NOTE_TEMPLATE,
    RECURRENCE_ID_ANSWER_FIELD,
    RECURRENCE_ID_ARGUMENT,
    RECURRENCE_ID_ENV_VAR,
    RECURRENCE_ID_LABEL,
    RUN_RECORD_PATH,
    RUN_RECORD_RECURRENCE_ID_FIELD,
    SCHEDULE_FILE_PATH,
    SCHEDULE_MARKED_RECURRENCE_ID_FIELD,
    SKIP_CHAT_BUSY,
    SKIP_DISPATCH_FAILED,
    SKIP_LEASE_HELD,
    SKIP_NEEDS_SIGN_IN,
    SKIP_UPDATE_IN_FLIGHT,
    SKIP_WINDOW_CLOSED,
    STARTED_BY_SCHEDULED,
    UPDATE_COMMAND,
    UPDATE_STATE_DIR,
    WATCHDOG_GONE_LEAD_DETAIL,
    WATCHDOG_REMINDER_MESSAGE,
    WATCHDOG_REVIVE_MESSAGE_TEMPLATE,
)
from workspace_update_control.support import (
    BACKGROUND_TASKS_CLI_PATH,
    as_json_object,
    run_command,
)

DISPATCHER_LOG_PATH: Final[str] = f"{UPDATE_STATE_DIR}/dispatcher.log"
_STATE_LOCK_PATH: Final[str] = f"{UPDATE_STATE_DIR}/state.lock"
# How many holds of the state lock the running thread has, so that only its outermost one locks and unlocks.
_state_lock_holds = threading.local()
_WATCHDOG_STATE_PATH: Final[str] = f"{UPDATE_STATE_DIR}/watchdog.json"
# The id the last create of an update chat labelled it with, written before the create runs.
_DISPATCH_ATTEMPT_PATH: Final[str] = f"{UPDATE_STATE_DIR}/dispatch-attempt.json"
_DISPATCH_ATTEMPT_LABEL: Final[str] = "update_dispatch_attempt"
_SKILL_PATH: Final[str] = ".agents/skills/update-self/SKILL.md"
# own-process: other-tree -- the watchdog runs while an update replaces the tree, and the verdict is recorded by the update-self the tree holds then, where an import would run the copy the tick started with
_UPDATE_SELF_SCRIPT: Final[str] = ".agents/skills/update-self/scripts/update_self.py"
# own-process: other-tree -- the shell imported its code when it started, so an import would create and message chats with the messenger from before an update the shell did not restart for
_MESSAGE_CHAT_SCRIPT: Final[str] = "system/scripts/message_chat.py"
# What every update asks the chat app for: the next recurrence of the one recurring chat under this key.
_UPDATE_RECURRENCE_KEY: Final[str] = "update"
_UPDATE_CHAT_TITLE: Final[str] = "Updates"
_UPDATE_CHAT_TEMPLATE: Final[str] = "chat"
# The template's env wrapper, the first that exists.
# CLEANUP: drop the automations path once update-self's floor, the oldest release the app updates from,
# keeps the wrapper under system/libs/routines.
_AGENT_ENV_WRAPPERS: Final[tuple[str, ...]] = (
    "system/libs/routines/with_agent_env.sh",
    "system/libs/automations/with_agent_env.sh",
)
_HOST_ENV_FILE: Final[str] = "/home/user/.mngr/env"
_LOCAL_SETTINGS_PATH: Final[str] = ".mngr/settings.local.toml"
_ACCOUNT_RESOLVER_SCRIPT: Final[str] = "system/scripts/default_account_args.py"
# The label under which the chat app names the workspace's default account in the local settings' create labels.
_ACCOUNT_LABEL: Final[str] = "account"
_TICKETS_DIR_DEFAULT: Final[str] = "data/.tickets"
_MNGR_LIST_FIELD_SEPARATOR: Final[str] = "|"
_MNGR_LIST_FIELDS: Final[tuple[str, ...]] = (
    "id",
    "name",
    "state",
    "labels.is_primary",
    "labels.chat_id",
    "labels." + _DISPATCH_ATTEMPT_LABEL,
    "labels." + RECURRENCE_ID_LABEL,
    "labels." + ARCHIVED_AT_LABEL,
)
_MNGR_LIST_ARGV: Final[tuple[str, ...]] = (
    "mngr",
    "list",
    "--provider",
    "local",
    "--on-error",
    "continue",
    "--format",
    _MNGR_LIST_FIELD_SEPARATOR.join("{%s}" % field for field in _MNGR_LIST_FIELDS),
)
UPDATE_PROGRAM_SCHEMA: Final[int] = 1

_ENDED_AGENT_STATES: Final[tuple[str, ...]] = ("DONE", "STOPPED")
_UPDATE_LEASE_TITLE: Final[str] = "updating workspace"
_CRITICAL_APP_LEASE_PREFIX: Final[str] = "editing critical app "
_AUTO_OPEN_LABELS: Final[tuple[str, ...]] = ("assist", "auto_open")
# CLEANUP: remove this setting (and its use in _create_through_mngr) once no supported workspace is
# on a template from before version_mismatch = "WARN".
_SKIP_CLAUDE_INSTALLATION_CHECK_SETTING: Final[str] = (
    "agent_types.claude.check_installation=false"
)

# A chat dispatched this window is not replaced sooner than this, however soon its lead ends: a
# lead that dies at launch would otherwise be replaced every minute.
_REDISPATCH_AFTER_SECONDS: Final[float] = 15 * 60
# The watchdog reminds an idle lead after this many consecutive idle ticks, and then no more
# often than every _REMINDER_INTERVAL_SECONDS.
_IDLE_TICKS_BEFORE_REMINDER: Final[int] = 3
_REMINDER_INTERVAL_SECONDS: Final[float] = 20 * 60
# A marked chat missing from the listing counts as gone only this long after it was marked.
_UNLISTED_MARKED_LEAD_GRACE_SECONDS: Final[float] = 15 * 60
_MAX_NAME_SUFFIX: Final[int] = 20
DISPATCHER_LOG_MAX_BYTES: Final[int] = 256 * 1024
# The chat app's create waits up to 300s for mngr, after up to 30s of not-ready retries.
_CHAT_CREATE_TIMEOUT_SECONDS: Final[float] = 360
# The longest the chat app takes to answer a recurrence call: the sum of its own bounds, each named below with its
# file, plus a margin for the steps that take seconds.
_RECURRENCE_CALL_TIMEOUT_SECONDS: Final[float] = (
    # The messenger's not-ready retries: NOT_READY_RETRY_WINDOW_SECONDS in
    # system/scripts/workspace_bare_scripts/message_chat.py
    30
    # The previous agent's stop: DESTROY_TIMEOUT_SECONDS in system/apps/chat/imbue/chat/agent_manager.py
    + 120
    # The next agent's create: _CREATE_TIMEOUT_SECONDS in system/apps/chat/imbue/chat/chat_handoffs.py
    + 300
    # The next agent taking the opening message: OPENING_ACCEPTANCE_SECONDS in
    # system/apps/chat/imbue/chat/chat_recurrences.py
    + 120
    + 60
)
_MNGR_LIST_TIMEOUT_SECONDS: Final[float] = 180
_MNGR_CREATE_TIMEOUT_SECONDS: Final[float] = 300
_SHORT_COMMAND_TIMEOUT_SECONDS: Final[float] = 60
_RESOLVER_TIMEOUT_SECONDS: Final[float] = 90
_DETAIL_MAX_CHARS: Final[int] = 1000
_SECONDS_PER_DAY: Final[int] = 24 * 60 * 60

PROC_ROOT: Final[str] = "/proc"
# The template's agent-pid registry: one ``<pid>.json`` per agent main process, naming its agent.
AGENT_PIDS_DIR: Final[str] = "data/.state/oom_priority/agent_pids"
# A run's lead and worker are held above every band the template gives its own services and below user
# services and terminals, so the memory guard sheds them only after everything a user can lose and rebuild.
_UPDATE_AGENT_OOM_SCORE_ADJ: Final[int] = 90
# Where the template launches a chat and a worker.
_CHAT_LAUNCH_OOM_SCORE_ADJ: Final[int] = 560
_WORKER_OOM_SCORE_ADJ: Final[int] = 600
# The key a held lead's registry entry keeps its agent id under, where the template's chat prioritizer
# does not look, so it leaves the held value alone.
_HELD_AGENT_ID_KEY: Final[str] = "agent_id_held_by_update_dispatcher"

# Exit statuses of the template's chat messenger: delivered, refused, and no verdict at all
# (python's own status for a missing script, argparse's for an argument the script lacks). With
# ``--recurrence-key``, a refusal is its own status, and no verdict means the chat app cannot be
# connected to or has no route for recurrences: nothing started.
_MESSAGE_CHAT_DELIVERED: Final[int] = 0
_MESSAGE_CHAT_FAILED: Final[int] = 1
_MESSAGE_CHAT_NO_VERDICT: Final[int] = 2
_MESSAGE_CHAT_RECURRENCE_REFUSED: Final[int] = 9
# In argparse's last stderr line when it rejects an argument, which sets that apart from python's
# own "can't open file" at the same status.
_ARGPARSE_USAGE_ERROR_MARKER: Final[str] = ": error: "
# ``mngr message`` delivered the message, but the agent is left on a dialog it could not resolve.
_MNGR_MESSAGE_DELIVERED_BUT_BLOCKED: Final[int] = 7
_SIGN_IN_REFUSALS: Final[tuple[str, ...]] = (
    "no provider accounts exist",
    "Connect an AI provider",
)
_NAME_TAKEN_REFUSAL: Final[str] = "already exists; pick another name"
_STILL_CREATING_REFUSAL: Final[str] = "is still being created"
_FALLING_BACK_TO_BARE_CREATE: Final[str] = "Falling back to `mngr create`"
# The chat app's refusals of a recurrence for want of a signed-in account to run it on.
_SIGN_IN_RECURRENCE_REFUSALS: Final[tuple[str, ...]] = (
    "account_unavailable",
    "no_account",
    "signed_out",
)
_OWN_CHAT_RECURRENCE_REFUSALS: Final[tuple[str, ...]] = ("room", "unavailable")
# Why an update was not started because another is on its way, though it has not recorded its run yet.
ALREADY_STARTING_DETAIL: Final[str] = "An update is already starting in this workspace."

# The schedule fields the dispatcher writes; the rest are the app's. An arm keeps the marks from the
# file it replaces and starts the others over.
_SCHEDULE_MARK_FIELDS: Final[tuple[str, ...]] = (
    "marked_chat",
    SCHEDULE_MARKED_RECURRENCE_ID_FIELD,
    "marked_at",
    "window_seen_open_at",
)
_DISPATCHER_SCHEDULE_FIELDS: Final[tuple[str, ...]] = _SCHEDULE_MARK_FIELDS + (
    "pending_skip_reason",
    "next_attempt_at",
    "last_skip_reason",
    "last_skip_at",
)

# Who the background-task CLI reports busy: agent names, agent ids, and chat ids.
BusyAgents = tuple[AbstractSet[str], AbstractSet[str], AbstractSet[str]]


class ScheduleAction(StrEnum):
    """What one tick does about an armed schedule."""

    REMOVE = auto()
    DISPATCH = auto()
    RECORD_SKIP = auto()
    NOTE_WINDOW = auto()
    # The hold after a fresh dispatch has not passed.
    WAIT = auto()
    NOTHING = auto()


class WatchdogAction(StrEnum):
    """What one tick's watchdog does about a run with no verdict."""

    CLOSE_OUT = auto()
    REVIVE = auto()
    REMIND = auto()
    COUNT_IDLE = auto()
    RESET = auto()
    NOTHING = auto()


class AgentEnvironment:
    """The environment ``mngr`` and ``tk`` need, read on first use and kept for the rest of the run."""

    _variables: dict[str, str] | None = None

    def variables(self) -> dict[str, str]:
        if self._variables is None:
            self._variables = _read_agent_environment()
        return dict(self._variables)


class CreateResult(TypedDict):
    """How one attempt at the update chat went, in the fields an answer carries."""

    outcome: str
    detail: str
    chat_agent_name: str
    chat_id: str
    # The recurrence the chat app started the update in; '' for a chat of its own.
    recurrence_id: str


class DispatchedChat(NamedTuple):
    """The last dispatch's chat while its run is not on the record yet."""

    chat_agent_name: str
    chat_id: str
    dispatched_at: float
    # '' for a dispatch that started no recurrence: a chat of its own.
    recurrence_id: str


class RecurrenceReach(StrEnum):
    """How far one call for the update's recurrence got."""

    ANSWERED = auto()
    # The chat app could not be reached or has no route for recurrences: nothing started.
    NOT_TAKEN = auto()
    # The messenger ended with no answer to print (the chat app's own error): the call may have started a recurrence.
    NO_ANSWER = auto()
    # The messenger did not end by itself (cut off at the call's bound): the call may have started a recurrence.
    CUT_OFF = auto()


# Runs a command to completion, within the given seconds, in the environment it is bound to.
CommandRunner = Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]


class RecurrenceCall(TypedDict):
    """One call for the update's recurrence: how far it got, the chat app's answer, and what the messenger said."""

    reach: RecurrenceReach
    # The answer's object when ANSWERED; {} otherwise.
    answer: dict[str, object]
    detail: str


class UpdateLease(TypedDict):
    """One open update lease: a tk ticket titled ``updating workspace`` or ``editing critical app ...``."""

    lease_id: str
    title: str
    frontmatter: dict[str, str]
    body: str


def epoch_or_none(value: object) -> float | None:
    """``value`` as seconds since the epoch, or None when it is not a JSON number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _count_or_zero(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value)


def read_json_object(path: str) -> dict[str, object] | None:
    """The JSON object at ``path``, or None when it is absent, unreadable, or not an object."""
    try:
        with open(path, encoding="utf-8") as handle:
            raw: object = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        write_log_line("could not read %s (%s); treating it as absent" % (path, exc))
        return None
    return as_json_object(raw)


def write_json_atomically(path: str, data: Mapping[str, object]) -> None:
    """Write ``data`` to ``path`` atomically, newline-terminated."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    handle, scratch = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(json.dumps(data, indent=2) + "\n")
    os.replace(scratch, path)


@contextmanager
def state_lock() -> Generator[None, None, None]:
    """Hold the lock that orders every read-then-write of the schedule, the update settings and the skipped
    version, among the tick, the shell and the boot.

    It is held around reads and writes of those files alone, never while a chat is created or the feed is read,
    so a tick waits behind it for a file write and not for minutes. It is a file of its own, not the one cron's
    line tests before it runs a tick. A thread that holds it may take it again, so a function that takes it may
    call another that does. The update program an Imbue Studio desktop from before the update routes ships takes
    no such lock.
    """
    depth = getattr(_state_lock_holds, "depth", 0)
    if depth:
        _state_lock_holds.depth = depth + 1
        try:
            yield
        finally:
            _state_lock_holds.depth = depth
        return
    os.makedirs(UPDATE_STATE_DIR, exist_ok=True)
    with open(_STATE_LOCK_PATH, "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        _state_lock_holds.depth = 1
        try:
            yield
        finally:
            _state_lock_holds.depth = 0
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def write_file_if_changed(path: str, content: bytes, mode: int | None) -> bool:
    """Write ``content`` to ``path`` unless it already holds exactly that; return whether it wrote."""
    try:
        with open(path, "rb") as handle:
            if handle.read() == content:
                return False
    except OSError:
        pass
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    handle, scratch = tempfile.mkstemp(dir=directory, prefix=".tmp-")
    with os.fdopen(handle, "wb") as out:
        out.write(content)
    if mode is not None:
        os.chmod(scratch, mode)
    os.replace(scratch, path)
    return True


def _bound_dispatcher_log() -> None:
    """Cut the dispatcher's log back to its newer half once it outgrows DISPATCHER_LOG_MAX_BYTES.

    Called on every tick as well as every line: cron appends each tick's stderr to the
    same file, and a tick that only writes stderr never logs a line.
    """
    try:
        if os.path.getsize(DISPATCHER_LOG_PATH) <= DISPATCHER_LOG_MAX_BYTES:
            return
        with open(DISPATCHER_LOG_PATH, "rb") as handle:
            handle.seek(-DISPATCHER_LOG_MAX_BYTES // 2, os.SEEK_END)
            tail = handle.read()
        with open(DISPATCHER_LOG_PATH, "wb") as handle:
            handle.write(tail[tail.find(b"\n") + 1 :])
    except FileNotFoundError:
        return
    except OSError as exc:
        sys.stderr.write("could not trim the dispatcher log: %s\n" % exc)


def write_log_line(message: str) -> None:
    """Append one timestamped line to the dispatcher's log, keeping the log bounded."""
    try:
        os.makedirs(UPDATE_STATE_DIR, exist_ok=True)
    except OSError as exc:
        sys.stderr.write("could not create %s: %s\n" % (UPDATE_STATE_DIR, exc))
    _bound_dispatcher_log()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with open(DISPATCHER_LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write("%s %s\n" % (stamp, message))
    except OSError as exc:
        sys.stderr.write("could not write the dispatcher log: %s\n" % exc)


def _bounded_detail(text: str | None) -> str:
    return (text or "").strip()[-_DETAIL_MAX_CHARS:]


def _restored_agent_variables() -> dict[str, str]:
    """The agent's environment as mngr keeps it on disk, through the template's own wrapper where it has one."""
    wrapper = next((path for path in _AGENT_ENV_WRAPPERS if os.path.isfile(path)), None)
    if wrapper is not None:
        argv = ["bash", wrapper, "env", "-0"]
    else:
        argv = [
            "bash",
            "-c",
            'set -a; [ -f "$1" ] && . "$1"; set +a; env -0',
            "_",
            _HOST_ENV_FILE,
        ]
    listed = run_command(argv, _SHORT_COMMAND_TIMEOUT_SECONDS)
    if listed.returncode != 0:
        write_log_line(
            "could not restore the agent environment: %s"
            % _bounded_detail(listed.stderr)
        )
        return {}
    variables: dict[str, str] = {}
    for entry in listed.stdout.split("\0"):
        key, separator, value = entry.partition("=")
        if separator and key:
            variables[key] = value
    return variables


def _read_agent_environment() -> dict[str, str]:
    """This process's own environment where it carries the agent's (the shell); the agent's, restored, under cron.

    cron hands a job a bare environment, so the agent's is restored from the files mngr keeps.
    """
    env = dict(os.environ)
    if "MNGR_HOST_DIR" not in env:
        env.update(_restored_agent_variables())
    env["MNGR_ALLOW_UNKNOWN_CONFIG"] = "1"
    env.setdefault("TICKETS_DIR", os.path.abspath(_TICKETS_DIR_DEFAULT))
    return env


def list_agents(
    agent_environment: AgentEnvironment,
    timeout_seconds: float = _MNGR_LIST_TIMEOUT_SECONDS,
) -> list[dict[str, str]] | None:
    """Every agent the workspace's mngr lists, as dicts; None when it could not list them.

    A ``--format`` template scoped to the local provider: it answers from local state where
    ``--format json`` can fail.
    """
    listed = run_command(
        list(_MNGR_LIST_ARGV), timeout_seconds, env=agent_environment.variables()
    )
    if listed.returncode != 0:
        # ``--on-error continue`` still lists every agent it could; the services-agent check below decides.
        write_log_line(
            "mngr list exited %d: %s"
            % (listed.returncode, _bounded_detail(listed.stderr))
        )
    agents: list[dict[str, str]] = []
    for line in listed.stdout.splitlines():
        fields = line.split(_MNGR_LIST_FIELD_SEPARATOR)
        if len(fields) != len(_MNGR_LIST_FIELDS) or not fields[1].strip():
            continue
        agents.append(
            {
                field: value.strip()
                for field, value in zip(_MNGR_LIST_FIELDS, fields, strict=True)
            }
        )
    # A listing without the workspace's own services agent read the wrong host dir (a cron
    # environment that did not restore), and would make every agent read as gone.
    if not any(agent.get("labels.is_primary") == "true" for agent in agents):
        write_log_line(
            "mngr list did not list this workspace's services agent; ignoring it"
        )
        return None
    return agents


def _find_agent(
    agents: Sequence[Mapping[str, str]], name: str
) -> Mapping[str, str] | None:
    for agent in agents:
        if agent.get("name") == name:
            return agent
    return None


def is_agent_ended(agent: Mapping[str, str] | None) -> bool:
    return agent is None or agent.get("state") in _ENDED_AGENT_STATES


def chat_id_of(agent: Mapping[str, str]) -> str:
    """The chat an agent takes messages for: its ``chat_id`` label, else its own id."""
    return str(agent.get("labels.chat_id") or agent.get("id") or "")


def find_chat(
    agents: Sequence[Mapping[str, str]], name: str, chat_id: str
) -> Mapping[str, str] | None:
    """A chat's agent: by ``name``, else by ``chat_id`` ('' for none); None when neither is listed.

    Renaming a chat renames its agent, so a name can go stale under a live chat; its chat id
    does not. A chat that moved to a new agent lists its ended predecessor beside it.
    """
    agent = _find_agent(agents, name)
    if agent is not None or not chat_id:
        return agent
    members = [
        member for member in agents if chat_id in (member.get("id"), chat_id_of(member))
    ]
    live_members = [member for member in members if not is_agent_ended(member)]
    candidates = live_members or members
    return candidates[0] if candidates else None


def recurrence_id_of(agent: Mapping[str, str]) -> str:
    """The recurrence an agent belongs to, by its label; '' for an agent with none (an ordinary chat's, a chat of
    its own's, or an older build's)."""
    return str(agent.get("labels." + RECURRENCE_ID_LABEL) or "")


def is_same_recurrence(one: str, other: str) -> bool | None:
    """Whether two records of a run (a run record, a dispatch, a schedule's mark) are of one recurrence, by the
    recurrence ids they carry ('' for none); None when the ids do not decide it, because one of them carries none,
    and the caller's own match by the chat's name does."""
    # CLEANUP: answer ``one == other`` whenever either carries an id, and None only when neither does, once
    # ``OLDEST_IN_PLACE_UPDATABLE_VERSION`` ships this template's update client and the update skill that stamps
    # the id; a pair of which only one carries a recurrence id is then two runs, and the match by name stays for
    # a run outside a recurring chat alone.
    return one == other if one and other else None


def _is_agent_archived(agent: Mapping[str, str]) -> bool:
    return bool(agent.get("labels." + ARCHIVED_AT_LABEL))


def _find_recurrence_agent(
    agents: Sequence[Mapping[str, str]], recurrence_id: str
) -> Mapping[str, str] | None:
    """The recurrence's agent the chat has not moved on from, a live one first; None when none is listed, and
    for ''."""
    members = [
        agent
        for agent in recurrence_agents(agents, recurrence_id)
        if not _is_agent_archived(agent)
    ]
    live_members = [agent for agent in members if not is_agent_ended(agent)]
    candidates = live_members or members
    return candidates[0] if candidates else None


def recurrence_agents(
    agents: Sequence[Mapping[str, str]], recurrence_id: str
) -> list[Mapping[str, str]]:
    """Every listed agent of the recurrence, archived or not; none for ''."""
    return [
        agent
        for agent in agents
        if recurrence_id and recurrence_id_of(agent) == recurrence_id
    ]


def listed_run_chat_id(
    agents: Sequence[Mapping[str, str]],
    lead: Mapping[str, str] | None,
    recurrence_id: str,
) -> str:
    """The chat a run is in, by the listing: its lead's, else that of any listed agent of its recurrence, archived
    or not; '' when neither is listed.

    A recurrence whose agents are all archived still has its chat, whether it is between two of its agents or its
    chat has moved on to another recurrence.
    """
    if lead is not None:
        return chat_id_of(lead)
    return next(
        (chat_id_of(agent) for agent in recurrence_agents(agents, recurrence_id)), ""
    )


def is_recurrence_between_agents(
    agents: Sequence[Mapping[str, str]], recurrence_id: str
) -> bool:
    """Whether the recurrence is still its chat's current one though no agent of it is unarchived.

    A switch archives the retiring agent before its successor is created, and a handoff that failed leaves it
    archived while the chat waits for the user: every listed agent of the recurrence is archived, and no
    unarchived agent of their chat carries another recurrence. Its run is in flight, and its lead is not gone,
    though there is no lead to act on. It has ended once its chat runs another recurrence, or once no agent of
    it is listed.
    """
    members = recurrence_agents(agents, recurrence_id)
    if not members or not all(_is_agent_archived(agent) for agent in members):
        return False
    chat_ids = {chat_id_of(agent) for agent in members}
    return not any(
        chat_id_of(agent) in chat_ids
        and not _is_agent_archived(agent)
        and recurrence_id_of(agent) not in ("", recurrence_id)
        for agent in agents
    )


def _is_recurrence_current(
    agents: Sequence[Mapping[str, str]], recurrence_id: str
) -> bool:
    """Whether the recurrence still runs its chat: an agent of it the chat has not moved on from is live, or it is
    between two of its agents. While it does, a lease it stamped is held and the chat dispatched for it is not
    over."""
    lead = _find_recurrence_agent(agents, recurrence_id)
    return not is_agent_ended(lead) or is_recurrence_between_agents(
        agents, recurrence_id
    )


def _dispatched_chat_id(name: str) -> str:
    """The chat id the last dispatch gave the chat it made as ``name``; '' when it made none under that name."""
    dispatch = read_json_object(LAST_DISPATCH_FILE_PATH) or {}
    return (
        str(dispatch.get("chat_id") or "")
        if dispatch.get("chat_agent_name") == name
        else ""
    )


def find_run_lead(
    agents: Sequence[Mapping[str, str]], run: Mapping[str, object]
) -> Mapping[str, str] | None:
    """The run's lead: the agent of the run's recurrence, when its record names one; else by the name its record
    holds, or the chat id the last dispatch gave that name.

    An agent of another recurrence is never the lead: in the Updates chat every run has the same name. A record
    and an agent that both carry no recurrence id are a run outside a recurring chat, whose names are unique.
    """
    name = str(run.get("chat_agent_name") or "")
    recurrence_id = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    lead = _find_recurrence_agent(agents, recurrence_id)
    if lead is None:
        lead = _find_lead_by_name(
            agents, recurrence_id, name, _dispatched_chat_id(name)
        )
    return lead


def _find_lead_by_name(
    agents: Sequence[Mapping[str, str]], recurrence_id: str, name: str, chat_id: str
) -> Mapping[str, str] | None:
    """The lead of a record or a mark whose recurrence ('' for none) no unarchived agent carries: the chat by
    ``name``, else by ``chat_id`` ('' for none), and never an agent of another recurrence."""
    # CLEANUP: drop the lookup by name between a record or a mark and an agent of which only one carries a
    # recurrence id (for one with an id, an older build's switch in its chat after a rollback), so that one with
    # an id is looked up by its id alone and one with none among agents with none, once
    # ``OLDEST_IN_PLACE_UPDATABLE_VERSION`` ships the chat app's recurring chats and the update skill that stamps
    # the id; then such a pair is two runs.
    candidates = (
        [agent for agent in agents if not recurrence_id_of(agent)]
        if recurrence_id
        else agents
    )
    return find_chat(candidates, name, chat_id)


def busy_chat_rows(agent_environment: AgentEnvironment) -> list[dict[str, object]]:
    """Each chat the template's background-task CLI lists as waiting on tasks: its id, its active agent's id and
    name, and whether it is busy; none without the CLI, or when it does not answer."""
    if not os.path.isfile(BACKGROUND_TASKS_CLI_PATH):
        return []
    listed = run_command(
        [
            sys.executable or "python3",
            BACKGROUND_TASKS_CLI_PATH,
            "list",
            "--format",
            "tsv",
        ],
        _SHORT_COMMAND_TIMEOUT_SECONDS,
        env=agent_environment.variables(),
    )
    rows: list[dict[str, object]] = []
    for line in listed.stdout.splitlines() if listed.returncode == 0 else []:
        fields = [field.strip() for field in line.split("\t")]
        if len(fields) < 4:
            continue
        rows.append(
            {
                "chat_id": fields[0],
                "agent_id": fields[1],
                "agent_name": fields[2],
                "is_busy": fields[3] == "true",
            }
        )
    return rows


def busy_agents(agent_environment: AgentEnvironment) -> BusyAgents:
    """The names, ids and chat ids the template's background-task CLI reports busy; none without it.

    An agent the CLI does not report reads by its own state: RUNNING is a turn in flight.
    """
    names: set[str] = set()
    agent_ids: set[str] = set()
    chat_ids: set[str] = set()
    for row in busy_chat_rows(agent_environment):
        if not row["is_busy"]:
            continue
        if row["agent_name"]:
            names.add(str(row["agent_name"]))
        elif row["agent_id"]:
            agent_ids.add(str(row["agent_id"]))
        else:
            pass
        if row["chat_id"]:
            chat_ids.add(str(row["chat_id"]))
    return names, agent_ids, chat_ids


def _is_agent_busy(agent: Mapping[str, str] | None, busy: BusyAgents) -> bool:
    """Running, or waiting on a background task that will resume it."""
    if agent is None or is_agent_ended(agent):
        return False
    if agent.get("state") in (
        "RUNNING",
        "RUNNING_BACKGROUND",
        "RUNNING_UNKNOWN_AGENT_TYPE",
    ):
        return True
    names, agent_ids, chat_ids = busy
    return (
        agent.get("name") in names
        or agent.get("id") in agent_ids
        or chat_id_of(agent) in chat_ids
    )


def is_update_skill_present() -> bool:
    return os.path.isfile(_SKILL_PATH)


def is_cron_available(live_cron_dir: str) -> bool:
    """Whether the workspace has a cron daemon and the drop-in directory it reads."""
    return (
        shutil.which("cron") is not None or os.path.exists("/usr/sbin/cron")
    ) and os.path.isdir(live_cron_dir)


def _local_create_settings() -> dict[str, object]:
    """The ``[commands.create]`` table of the workspace's local settings, which the chat app writes; {} for none."""
    try:
        with open(_LOCAL_SETTINGS_PATH, "rb") as handle:
            settings = tomllib.load(handle)
    except (OSError, ValueError):
        return {}
    create = settings.get("commands", {}).get("create", {})
    return as_json_object(create) or {}


def _do_local_settings_name_a_create_type() -> bool:
    agent_type = _local_create_settings().get("type")
    return isinstance(agent_type, str) and bool(agent_type)


def _local_settings_default_account_id() -> str:
    """The workspace's default account, as the chat app names it in the create's ``account=`` label; '' for none."""
    labels = _local_create_settings().get("label__extend")
    for label in labels if isinstance(labels, list) else []:
        key, separator, value = str(label).partition("=")
        if separator and key == _ACCOUNT_LABEL:
            return value
    return ""


def _is_create_gated_on_an_account() -> bool:
    """Whether this template refuses a create while no account is signed in, which it does where it has the gate."""
    return Path("system/scripts/require_create_account.py").is_file()


def resolve_account(agent_environment: AgentEnvironment) -> tuple[bool, list[str]]:
    """``(is_signed_in, bare-create account args)`` for this workspace's default account.

    The local settings file is the answer on every template that writes one; a template that
    gates creates on it but has none has nothing signed in. A template from before that file
    asks its own resolver; one from before the account store has a single shared config dir,
    which is signed in by construction.
    """
    if os.path.isfile(_LOCAL_SETTINGS_PATH):
        return _do_local_settings_name_a_create_type(), []
    if _is_create_gated_on_an_account():
        return False, []
    if not os.path.isfile(_ACCOUNT_RESOLVER_SCRIPT):
        return True, []
    # CLEANUP: drop the resolver and shared-config-dir paths once update-self's floor, the oldest
    # release the app updates from, reaches minds-v0.6.0, the first to write the local settings
    # file. On older templates a bare create launches claude, so the resolver is asked for a
    # claude account; a default account on another harness reads as no account.
    resolved = run_command(
        ["uv", "run", "--no-sync", "python", _ACCOUNT_RESOLVER_SCRIPT, "claude"],
        _RESOLVER_TIMEOUT_SECONDS,
        env=agent_environment.variables(),
    )
    if resolved.returncode != 0:
        # A resolver that fell over says nothing about the account; the create decides.
        write_log_line(
            "the account resolver failed: %s" % _bounded_detail(resolved.stderr)
        )
        return True, []
    args = [line.strip() for line in resolved.stdout.splitlines() if line.strip()]
    return bool(args), args


def _read_ticket(path: str) -> tuple[dict[str, str], str, str] | None:
    """``(frontmatter, title, body)`` of one tk ticket file; None when unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    frontmatter: dict[str, str] = {}
    index = 1
    while index < len(lines) and lines[index].strip() != "---":
        key, separator, value = lines[index].partition(":")
        if separator:
            frontmatter[key.strip()] = value.strip()
        index += 1
    rest = lines[index + 1 :]
    title = next((line[2:].strip() for line in rest if line.startswith("# ")), "")
    return frontmatter, title, "\n".join(rest)


def _open_update_leases(agent_environment: AgentEnvironment) -> list[UpdateLease]:
    """Every update lease not closed yet."""
    tickets_dir = (
        agent_environment.variables().get("TICKETS_DIR") or _TICKETS_DIR_DEFAULT
    )
    try:
        names = sorted(os.listdir(tickets_dir))
    except OSError:
        return []
    leases: list[UpdateLease] = []
    for name in names:
        if not name.endswith(".md"):
            continue
        ticket = _read_ticket(os.path.join(tickets_dir, name))
        if ticket is None:
            continue
        frontmatter, title, body = ticket
        if frontmatter.get("status") == "closed":
            continue
        if title == _UPDATE_LEASE_TITLE or title.startswith(_CRITICAL_APP_LEASE_PREFIX):
            leases.append(
                {
                    "lease_id": frontmatter.get("id") or name[:-3],
                    "title": title,
                    "frontmatter": frontmatter,
                    "body": body,
                }
            )
    return leases


def _agent_identities(agent: Mapping[str, str]) -> set[str]:
    """Every handle a lease can name its holder by: the agent's name, its id, and its chat's id."""
    return {
        str(agent.get("name") or ""),
        str(agent.get("id") or ""),
        chat_id_of(agent),
    } - {""}


def _lease_holders(lease: UpdateLease) -> set[str]:
    """Who a lease names as its holder: the creator tk stamped, and the lease's own ``Held by`` words."""
    holders = set(re.findall(r"Held by (\S+) ", lease["body"]))
    creator = lease["frontmatter"].get("agent")
    if creator:
        holders.add(creator)
    return holders


def _lease_recurrence_id(lease: UpdateLease) -> str:
    """The recurrence tk stamped on the lease, from its creator's environment; '' for a lease with none."""
    return lease["frontmatter"].get(LEASE_RECURRENCE_ID_KEY) or ""


def _is_lease_holder_there(
    lease: UpdateLease, agents: Sequence[Mapping[str, str]]
) -> bool:
    """Whether the agent that took the lease is still there: an agent of the lease's recurrence the chat has not
    moved on from, when tk stamped one, or that recurrence while it is between two of its agents; else an agent the
    lease names. One that names no holder counts as there."""
    recurrence_id = _lease_recurrence_id(lease)
    if recurrence_id:
        return _is_recurrence_current(agents, recurrence_id)
    holders = _lease_holders(lease)
    # CLEANUP: match a lease with no recurrence id only to agents with none, as it is then another run's, once
    # ``OLDEST_IN_PLACE_UPDATABLE_VERSION`` ships tk that stamps leases.
    return not holders or any(
        not is_agent_ended(agent) and _agent_identities(agent) & holders
        for agent in agents
    )


def is_update_lease_held(
    agents: Sequence[Mapping[str, str]] | None, agent_environment: AgentEnvironment
) -> bool:
    """Whether an ``updating workspace`` lease is held by an agent that is still there.

    A lease whose holder has ended is abandoned, and the update's lead takes it over by the
    skill's own rule. A listing that could not be read counts as held.
    """
    for lease in _open_update_leases(agent_environment):
        if lease["title"] != _UPDATE_LEASE_TITLE:
            continue
        if agents is None or _is_lease_holder_there(lease, agents):
            return True
    return False


def _run_verdict(run: Mapping[str, object] | None) -> object:
    return run.get("verdict") if run is not None else None


def run_started_at(run: Mapping[str, object] | None) -> float | None:
    return epoch_or_none(run.get("started_at")) if run is not None else None


def is_run_in_flight(
    run: Mapping[str, object] | None,
    agents: Sequence[Mapping[str, str]] | None,
    is_stopped_lead_revived: bool,
) -> bool:
    """Whether the record names a run with no verdict whose lead is still there; unknown agents count as there.

    A stopped lead counts while ``is_stopped_lead_revived``: the watchdog brings it back. A lead whose
    chat was deleted never does.
    """
    if run is None or _run_verdict(run) is not None or not run.get("chat_agent_name"):
        return False
    if agents is None:
        return True
    lead = find_run_lead(agents, run)
    if lead is None:
        return is_recurrence_between_agents(
            agents, str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
        )
    return is_stopped_lead_revived or not is_agent_ended(lead)


def _is_dispatched_run_recorded(
    run: Mapping[str, object] | None,
    dispatch: Mapping[str, object],
    name: str,
    dispatched_at: float,
) -> bool:
    """Whether the run record is the dispatch's run: by their recurrence ids when both have one, else by the
    dispatched name and a start no earlier than the dispatch."""
    if run is None:
        return False
    run_recurrence_id = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    dispatch_recurrence_id = str(dispatch.get(DISPATCH_RECURRENCE_ID_FIELD) or "")
    is_same = is_same_recurrence(run_recurrence_id, dispatch_recurrence_id)
    if is_same is not None:
        return is_same
    started_at = run_started_at(run)
    return (
        run.get("chat_agent_name") == name
        and started_at is not None
        and started_at >= dispatched_at
    )


def unrecorded_dispatch(
    run: Mapping[str, object] | None, now: float
) -> DispatchedChat | None:
    """The last dispatch's chat while it has not put its run on the record and the dispatch is recent; None
    otherwise.

    A new lead records its start and takes the update lease only minutes after its chat is made,
    so until then the last dispatch is the one sign of it. Only for a short while after the
    dispatch, so a lead that never records a start cannot hold updates back for good.
    """
    dispatch = read_json_object(LAST_DISPATCH_FILE_PATH)
    if dispatch is None or not dispatch.get("chat_agent_name"):
        return None
    dispatched_at = epoch_or_none(dispatch.get("dispatched_at"))
    if (
        dispatched_at is None
        or now - dispatched_at >= _UNLISTED_MARKED_LEAD_GRACE_SECONDS
    ):
        return None
    name = str(dispatch["chat_agent_name"])
    if _is_dispatched_run_recorded(run, dispatch, name, dispatched_at):
        return None
    return DispatchedChat(
        chat_agent_name=name,
        chat_id=str(dispatch.get("chat_id") or ""),
        dispatched_at=dispatched_at,
        recurrence_id=str(dispatch.get(DISPATCH_RECURRENCE_ID_FIELD) or ""),
    )


def pending_dispatched_chat(
    run: Mapping[str, object] | None,
    agents: Sequence[Mapping[str, str]] | None,
    now: float,
) -> DispatchedChat | None:
    """The last dispatch's chat while its lead may still be on its way to recording its run; None otherwise.

    An unlisted chat counts only while the chat app may still be creating it, which it answered
    without a chat id; one the create gave an id to was there, so unlisted it was deleted.
    """
    unrecorded = unrecorded_dispatch(run, now)
    if unrecorded is None:
        return None
    if agents is not None and _is_dispatched_chat_over(agents, unrecorded):
        return None
    return unrecorded


def dispatched_chat_lead(
    agents: Sequence[Mapping[str, str]], dispatched: DispatchedChat
) -> Mapping[str, str] | None:
    """The dispatched chat's lead: the agent of the dispatch's recurrence when it has one, and an agent of another
    recurrence never; else the chat by its name or its id. None when none is listed."""
    if dispatched.recurrence_id:
        return _find_recurrence_agent(agents, dispatched.recurrence_id)
    # CLEANUP: look up a dispatch with no recurrence id only among agents with none, as an agent with one is then
    # another run's, once ``OLDEST_IN_PLACE_UPDATABLE_VERSION`` ships the chat app's recurring chats.
    return find_chat(agents, dispatched.chat_agent_name, dispatched.chat_id)


def _is_dispatched_chat_over(
    agents: Sequence[Mapping[str, str]], dispatched: DispatchedChat
) -> bool:
    """Whether the dispatched chat's lead has ended, or its chat is gone."""
    if dispatched.recurrence_id:
        return not _is_recurrence_current(agents, dispatched.recurrence_id)
    lead = dispatched_chat_lead(agents, dispatched)
    is_deleted = lead is None and bool(dispatched.chat_id)
    return is_deleted or (lead is not None and is_agent_ended(lead))


def _display_version(ref: str) -> str:
    return re.sub(r"^minds-(?=v\d)", "", ref)


def _update_chat_title(target_ref: str) -> str:
    """The name the update chat for ``target_ref`` is shown under."""
    return "Update to " + _display_version(target_ref)


def _chat_app_agent_name(title: str) -> str:
    """The agent name the chat app gives a chat it is asked to create as ``title`` (its canonical form)."""
    stripped = re.sub(r"[^a-zA-Z0-9 _-]+", "", title.strip())
    return re.sub(r"\s+", "-", stripped).strip("-_")


def _mngr_agent_name(title: str) -> str:
    """The agent name a bare ``mngr create`` gives the chat shown as ``title``, which mngr names cannot hold."""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", title).strip("-_") or "update"


def _first_free_title(
    title: str, taken_names: Sequence[str], agent_name_of: Callable[[str], str]
) -> str:
    """``title``, or the first numbered one after it, whose agent name is not one of ``taken_names``."""
    taken = {name.casefold() for name in taken_names}
    for candidate in [title] + [
        "%s %d" % (title, suffix) for suffix in range(2, _MAX_NAME_SUFFIX + 1)
    ]:
        if agent_name_of(candidate).casefold() not in taken:
            return candidate
    return "%s %d" % (title, int(time.time()))


def _render_update_message(
    target_ref: str, ceiling_ref: str, is_override: bool, is_backup_configured: bool
) -> str:
    """The update chat's first message: one shape whether the run was scheduled or pressed."""
    pinned = PINNED_NOTE_TEMPLATE.format(target=target_ref, ceiling=ceiling_ref)
    old_step_two = OLD_STEP_TWO_INSTRUCTION_TEMPLATE.format(ceiling=ceiling_ref)
    parts = [
        UPDATE_COMMAND,
        "\n".join((pinned, OLD_STEP_ONE_INSTRUCTION, old_step_two)),
    ]
    if is_override:
        parts.append(OVERRIDE_NOTE_TEMPLATE.format(target=target_ref))
    if not is_backup_configured:
        parts.append(NO_BACKUP_NOTE)
    return "\n\n".join(parts)


def create_result(
    outcome: str,
    detail: str = "",
    chat_agent_name: str = "",
    chat_id: str = "",
    recurrence_id: str = "",
) -> CreateResult:
    return {
        "outcome": outcome,
        "detail": detail,
        "chat_agent_name": chat_agent_name,
        "chat_id": chat_id,
        "recurrence_id": recurrence_id,
    }


def _write_message_file(message: str) -> str:
    """The path of a new scratch file holding ``message``; the caller removes it."""
    handle, message_path = tempfile.mkstemp(suffix=".md")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(message)
    return message_path


def _created_chat_line(stdout: str) -> dict[str, object]:
    """The ``{"chat_id", "name", "display_name"}`` line the messenger prints for a created chat; {} for none."""
    for line in reversed(stdout.splitlines()):
        try:
            created: object = json.loads(line)
        except ValueError:
            continue
        created_object = as_json_object(created)
        if created_object is not None and "chat_id" in created_object:
            return created_object
    return {}


def _ask_messenger_to_create(
    name: str,
    labels: Mapping[str, str],
    message_path: str,
    agent_environment: AgentEnvironment,
) -> subprocess.CompletedProcess[str]:
    argv = [
        sys.executable or "python3",
        _MESSAGE_CHAT_SCRIPT,
        "--create",
        "--name",
        name,
    ]
    for key, value in labels.items():
        argv += ["--label", "%s=%s" % (key, value)]
    argv += ["--message-file", message_path]
    return run_command(
        argv, _CHAT_CREATE_TIMEOUT_SECONDS, env=agent_environment.variables()
    )


def _is_sign_in_refusal(stderr: str) -> bool:
    return any(refusal in stderr for refusal in _SIGN_IN_REFUSALS)


def _is_name_taken_refusal(created: subprocess.CompletedProcess[str]) -> bool:
    stderr = created.stderr or ""
    return (
        created.returncode not in (_MESSAGE_CHAT_DELIVERED, _MESSAGE_CHAT_NO_VERDICT)
        and not _is_sign_in_refusal(stderr)
        and _NAME_TAKEN_REFUSAL in stderr
    )


def _messenger_create_result(
    created: subprocess.CompletedProcess[str], name: str
) -> CreateResult | None:
    """What the messenger's create of the chat asked for as ``name`` came to; None for the bare create to take over."""
    stderr = created.stderr or ""
    detail = _bounded_detail(stderr)
    if created.returncode == _MESSAGE_CHAT_DELIVERED:
        line = _created_chat_line(created.stdout)
        agent_name = str(line.get("name") or _chat_app_agent_name(name))
        return create_result(
            OUTCOME_CREATED, "", agent_name, str(line.get("chat_id") or "")
        )
    if created.returncode == _MESSAGE_CHAT_NO_VERDICT:
        last_stderr_line = detail.rpartition("\n")[2]
        if _ARGPARSE_USAGE_ERROR_MARKER in last_stderr_line:
            write_log_line(
                "%s rejected the update chat's create arguments, so the bare create runs; "
                "the script was edited or predates them: %s"
                % (_MESSAGE_CHAT_SCRIPT, last_stderr_line)
            )
        return None
    if _is_sign_in_refusal(stderr):
        return create_result(OUTCOME_NEEDS_SIGN_IN, detail)
    if _STILL_CREATING_REFUSAL in stderr:
        # The create runs on past the chat app's own wait; the chat is on its way.
        return create_result(OUTCOME_CREATED, detail, _chat_app_agent_name(name), "")
    if _FALLING_BACK_TO_BARE_CREATE in stderr:
        write_log_line("the chat app could not create the update chat: %s" % detail)
        return None
    return create_result(OUTCOME_CREATE_FAILED, detail)


def _create_through_message_chat(
    title: str,
    taken_names: Sequence[str],
    message: str,
    labels: Mapping[str, str],
    agent_environment: AgentEnvironment,
) -> CreateResult | None:
    """Ask the workspace's chat app for the chat through the template's own messenger.

    The chat is asked for by ``title``, which the chat app shows and names its agent for. A
    result, or None when no messenger here can create a chat (a template from before the
    script or its create mode) or the messenger's own ``mngr create`` behind an unreachable chat
    app refused the title as an agent name, for the bare create to take over. A taken name is
    asked again under the next free title.
    """
    if not os.path.isfile(_MESSAGE_CHAT_SCRIPT):
        return None
    taken = list(taken_names)
    name = _first_free_title(title, taken, _chat_app_agent_name)
    message_path = _write_message_file(message)
    try:
        created = _ask_messenger_to_create(
            name, labels, message_path, agent_environment
        )
        for _ in range(_MAX_NAME_SUFFIX):
            if not _is_name_taken_refusal(created):
                break
            taken.append(_chat_app_agent_name(name))
            name = _first_free_title(title, taken, _chat_app_agent_name)
            created = _ask_messenger_to_create(
                name, labels, message_path, agent_environment
            )
        return _messenger_create_result(created, name)
    finally:
        os.unlink(message_path)


def _created_agent_id(create_stdout: str) -> str:
    for line in create_stdout.splitlines():
        try:
            parsed: object = json.loads(line)
        except ValueError:
            continue
        event = as_json_object(parsed)
        if event is None or event.get("event") != "created":
            continue
        agent_id = event.get("agent_id")
        if isinstance(agent_id, str):
            return agent_id
    return ""


def _create_through_mngr(
    title: str,
    message: str,
    labels: Mapping[str, str],
    account_args: Sequence[str],
    agent_environment: AgentEnvironment,
) -> CreateResult:
    """The fallback for a template whose messenger cannot create a chat: a bare ``mngr create`` from the chat
    template, which sources the workspace's environment itself when cron runs it."""
    name = _mngr_agent_name(title)
    argv = [
        "mngr",
        "create",
        name,
        "--template",
        "chat",
        "--transfer",
        "none",
        "--no-connect",
    ]
    argv += ["--label", "user_created=true", "--label", "display_name=" + title]
    for key, value in labels.items():
        argv += ["--label", "%s=%s" % (key, value)]
    argv += ["-S", _SKIP_CLAUDE_INSTALLATION_CHECK_SETTING]
    argv += list(account_args)
    message_path = _write_message_file(message)
    try:
        created = run_command(
            argv + ["--message-file", message_path, "--format", "jsonl"],
            _MNGR_CREATE_TIMEOUT_SECONDS,
            env=agent_environment.variables(),
        )
    finally:
        os.unlink(message_path)
    if created.returncode != 0:
        return create_result(
            OUTCOME_CHAT_APP_UNREACHABLE,
            _bounded_detail(created.stderr)
            or "mngr create exited %d" % created.returncode,
        )
    return create_result(OUTCOME_CREATED, "", name, _created_agent_id(created.stdout))


def _recurrence_answer_line(stdout: str) -> dict[str, object] | None:
    """The last line of the messenger's stdout that is an object with an ``outcome``; None for none."""
    for line in reversed(stdout.splitlines()):
        try:
            parsed: object = json.loads(line)
        except ValueError:
            continue
        answer = as_json_object(parsed)
        if answer is not None and "outcome" in answer:
            return answer
    return None


def _run_recurrence_call(
    argv: Sequence[str], run_in_agent_environment: CommandRunner
) -> RecurrenceCall:
    called = run_in_agent_environment(argv, _RECURRENCE_CALL_TIMEOUT_SECONDS)
    detail = (
        _bounded_detail(called.stderr)
        or "the chat messenger exited %d" % called.returncode
    )
    if called.returncode == _MESSAGE_CHAT_NO_VERDICT:
        return {"reach": RecurrenceReach.NOT_TAKEN, "answer": {}, "detail": detail}
    is_answer_status = called.returncode in (
        _MESSAGE_CHAT_DELIVERED,
        _MESSAGE_CHAT_RECURRENCE_REFUSED,
        _MESSAGE_CHAT_FAILED,
    )
    if not is_answer_status:
        return {"reach": RecurrenceReach.CUT_OFF, "answer": {}, "detail": detail}
    answer = _recurrence_answer_line(called.stdout)
    if answer is None:
        return {"reach": RecurrenceReach.NO_ANSWER, "answer": {}, "detail": detail}
    return {"reach": RecurrenceReach.ANSWERED, "answer": answer, "detail": detail}


def call_for_update_recurrence(
    attempt_id: str, message_path: str, run_in_agent_environment: CommandRunner
) -> RecurrenceCall:
    """Ask the chat app, through the template's messenger, to start the update as the next recurrence of its chat.

    The attempt's id is both the request's id, so a repeat gets the first call's answer, and the label a chat of its
    own is created with. No account is named, so a move the user made of the Updates chat to another account is
    kept; only when that account was signed out is the call made once more on the workspace's default account,
    which moves the chat to it. A refusal is not kept, so the same request id makes that a new call, and its answer
    is final.
    """
    argv = [
        sys.executable or "python3",
        _MESSAGE_CHAT_SCRIPT,
        "--recurrence-key",
        _UPDATE_RECURRENCE_KEY,
        "--name",
        _UPDATE_CHAT_TITLE,
        "--template",
        _UPDATE_CHAT_TEMPLATE,
        "--label",
        "%s=%s" % (_DISPATCH_ATTEMPT_LABEL, attempt_id),
        "--request-id",
        attempt_id,
    ]
    call = _run_recurrence_call(
        argv + ["--message-file", message_path], run_in_agent_environment
    )
    is_signed_out = (
        call["answer"].get("outcome") == "refused"
        and call["answer"].get("reason") == "signed_out"
    )
    account_id = _local_settings_default_account_id() if is_signed_out else ""
    if not account_id:
        return call
    return _run_recurrence_call(
        argv + ["--account", account_id, "--message-file", message_path],
        run_in_agent_environment,
    )


class _DispatchedRelease(NamedTuple):
    """What an attempt aims at and who started it, as its dispatch records them."""

    target_ref: str
    ceiling_ref: str
    # The version the user named; '' for the ceiling.
    override_ref: str
    started_by: str


def _write_dispatch_attempt(
    attempt_id: str,
    release: _DispatchedRelease,
    message: str,
    now: float,
    is_sent_as_recurrence: bool,
) -> None:
    """Record the attempt before it is sent, with the release it aims at, who started it, and the message it
    carries, for an unanswered call to be repeated as it was."""
    write_json_atomically(
        _DISPATCH_ATTEMPT_PATH,
        {
            "schema": UPDATE_PROGRAM_SCHEMA,
            "attempt_id": attempt_id,
            "target_ref": release.target_ref,
            "ceiling": release.ceiling_ref,
            "override_ref": release.override_ref,
            "started_by": release.started_by,
            "message": message,
            "attempted_at": now,
            "is_sent_as_recurrence": is_sent_as_recurrence,
        },
    )


def _start_update_recurrence(
    attempt: Mapping[str, object] | None,
    release: _DispatchedRelease,
    message: str,
    now: float,
    agent_environment: AgentEnvironment,
) -> tuple[str, CreateResult | None]:
    """``(attempt id, result)``: the update started as the next recurrence of the Updates chat, or None to give it a
    chat of its own.

    ``attempt`` is a recent attempt sent this way that got no answer. It is repeated as it was sent, under its own
    id and with its own message, whatever target this dispatch has, as the call may have started; otherwise a new
    attempt for ``release`` is minted. An attempt ends with an answer, and a call that got none, or a repeat refused
    ``converging``, keeps it for the next dispatch to repeat. While an unanswered attempt is recent, no update gets a
    chat of its own when the chat app cannot be reached: that create could double a recurrence the chat app settles
    at its restart. The update waits instead.
    """
    if attempt is not None:
        attempt_id = str(attempt["attempt_id"])
        message = str(attempt["message"])
    else:
        attempt_id = uuid.uuid4().hex
        _write_dispatch_attempt(
            attempt_id, release, message, now, is_sent_as_recurrence=True
        )
    message_path = _write_message_file(message)
    try:
        call = call_for_update_recurrence(
            attempt_id,
            message_path,
            lambda argv, timeout_seconds: run_command(
                argv, timeout_seconds, env=agent_environment.variables()
            ),
        )
    finally:
        os.unlink(message_path)
    match call["reach"]:
        case RecurrenceReach.ANSWERED if attempt is not None and _is_refused_converging(
            call["answer"]
        ):
            # The refusal does not say whether this attempt started the update, so it is kept as one with no answer.
            return attempt_id, create_result(
                OUTCOME_CREATE_FAILED,
                _bounded_detail(str(call["answer"].get("detail") or "")),
            )
        case RecurrenceReach.ANSWERED:
            _end_dispatch_attempt()
            return attempt_id, _result_of_recurrence_answer(call["answer"])
        case RecurrenceReach.NOT_TAKEN:
            if attempt is None:
                return attempt_id, None
            return attempt_id, create_result(OUTCOME_CREATE_FAILED, call["detail"])
        # The call may have started the recurrence: its attempt is kept for the next dispatch to repeat.
        case RecurrenceReach.NO_ANSWER:
            return attempt_id, create_result(OUTCOME_CREATE_FAILED, call["detail"])
        case RecurrenceReach.CUT_OFF:
            return attempt_id, create_result(OUTCOME_NO_ANSWER, call["detail"])
        case _ as unreachable:
            assert_never(unreachable)


def _is_refused_converging(answer: Mapping[str, object]) -> bool:
    return answer.get("outcome") == "refused" and answer.get("reason") == "converging"


def _result_of_recurrence_answer(answer: Mapping[str, object]) -> CreateResult | None:
    """What the chat app's answer to the update's recurrence means for the update; None to give it a chat of its own.

    An Updates chat that became a room, and a chat app that cannot use its pointer file, leave this update to a chat
    of its own.
    """
    if answer.get("outcome") == "started":
        return create_result(
            OUTCOME_CREATED,
            chat_agent_name=str(answer.get("name") or ""),
            chat_id=str(answer.get("chat_id") or ""),
            recurrence_id=str(answer.get(RECURRENCE_ID_ANSWER_FIELD) or ""),
        )
    detail = _bounded_detail(str(answer.get("detail") or ""))
    reason = answer.get("reason") if answer.get("outcome") == "refused" else None
    if reason == "busy":
        return create_result(OUTCOME_CHAT_BUSY, detail)
    if reason == "converging":
        # The dispatcher calls only once no run is in flight, so this is another call, or a switch, on its way.
        return create_result(OUTCOME_ALREADY_RUNNING, ALREADY_STARTING_DETAIL)
    if reason in _SIGN_IN_RECURRENCE_REFUSALS:
        return create_result(OUTCOME_NEEDS_SIGN_IN, detail)
    if reason in _OWN_CHAT_RECURRENCE_REFUSALS:
        write_log_line(
            "the Updates chat cannot take this update (%s): %s" % (reason, detail)
        )
        return None
    return create_result(OUTCOME_CREATE_FAILED, detail)


def _end_dispatch_attempt() -> None:
    """Forget the attempt, which got its answer: the next dispatch mints a new one."""
    try:
        os.remove(_DISPATCH_ATTEMPT_PATH)
    except FileNotFoundError:
        pass


def _recent_unreported_attempt(now: float) -> dict[str, object] | None:
    """The last attempt at the update chat when it is recent and was not reported as made (it failed, timed out, or
    got no answer, perhaps after its chat existed); None otherwise.

    Every attempt labels its chat with a fresh attempt id, written down before it runs, and an agent is listed with
    its labels from the start of its create. Only a recent attempt counts: an older one's chat may have run its
    update already, and is replaced as a reported chat would be.
    """
    attempt = read_json_object(_DISPATCH_ATTEMPT_PATH) or {}
    attempt_id = str(attempt.get("attempt_id") or "")
    attempted_at = epoch_or_none(attempt.get("attempted_at"))
    if (
        not attempt_id
        or attempted_at is None
        or now - attempted_at >= _REDISPATCH_AFTER_SECONDS
        or (read_json_object(LAST_DISPATCH_FILE_PATH) or {}).get("attempt_id")
        == attempt_id
    ):
        return None
    return attempt


def _find_attempt_chat(
    agents: Sequence[Mapping[str, str]], attempt_id: str
) -> Mapping[str, str] | None:
    """The live chat a create labelled with ``attempt_id``; None when none is listed."""
    for agent in agents:
        if agent.get(
            "labels." + _DISPATCH_ATTEMPT_LABEL
        ) == attempt_id and not is_agent_ended(agent):
            return agent
    return None


def create_update_chat(
    schedule_like: Mapping[str, object],
    started_by: str,
    is_auto_open: bool,
    agents: Sequence[Mapping[str, str]] | None,
    now: float,
    account: tuple[bool, Sequence[str]],
    agent_environment: AgentEnvironment,
) -> CreateResult:
    """Start the update for a pinned target as the next recurrence of the Updates chat, or in a chat of its own,
    record the dispatch, and say how it went.

    ``schedule_like`` carries ``ceiling``, ``override_ref`` and ``is_backup_configured``;
    ``account`` is what ``resolve_account`` answered. A recent call for the update's recurrence that got no answer
    is repeated first, as it was sent, and an update it starts is recorded under the release it aimed at.
    """
    ceiling_ref = str(schedule_like.get("ceiling") or "")
    override_ref = str(schedule_like.get("override_ref") or "")
    target_ref = override_ref or ceiling_ref
    is_signed_in, account_args = account
    if not is_signed_in:
        return create_result(
            OUTCOME_NEEDS_SIGN_IN, "No AI account is signed in to this workspace."
        )
    title = _update_chat_title(target_ref)
    taken_names = [str(agent.get("name") or "") for agent in agents or []]
    message = _render_update_message(
        target_ref,
        ceiling_ref,
        bool(override_ref),
        bool(schedule_like.get("is_backup_configured", True)),
    )
    attempt = _recent_unreported_attempt(now)
    unanswered_recurrence = (
        attempt
        if attempt is not None and attempt.get("is_sent_as_recurrence") is True
        else None
    )
    # A chat of its own a failed create for this target left behind is found by its attempt's label; a recurrence
    # never is.
    is_created_attempt = (
        attempt is not None
        and unanswered_recurrence is None
        and attempt.get("target_ref") == target_ref
    )
    attempt_id = str(attempt["attempt_id"]) if attempt and is_created_attempt else ""
    leftover = _find_attempt_chat(agents or [], attempt_id) if attempt_id else None
    result: CreateResult | None
    release = _DispatchedRelease(target_ref, ceiling_ref, override_ref, started_by)
    dispatched = release
    if leftover is not None:
        result = create_result(
            OUTCOME_CREATED, "", str(leftover.get("name") or ""), chat_id_of(leftover)
        )
    elif attempt_id and agents is None:
        # Another create could double a chat the last one left behind, which only a listing would show.
        detail = "Could not list this workspace's chats to look for one the last attempt may have made."
        result = create_result(OUTCOME_CREATE_FAILED, detail)
    else:
        attempt_id, result = _start_update_recurrence(
            unanswered_recurrence, release, message, now, agent_environment
        )
        if unanswered_recurrence is not None and result is not None:
            # A repeat carried the attempt's own message, so what it started is the update of the attempt's release,
            # as whoever made the attempt started it.
            dispatched = _DispatchedRelease(
                target_ref=str(unanswered_recurrence["target_ref"]),
                ceiling_ref=str(unanswered_recurrence["ceiling"]),
                override_ref=str(unanswered_recurrence["override_ref"]),
                started_by=str(unanswered_recurrence["started_by"]),
            )
    # An Updates chat that became a room or cannot use its pointer file, and a chat app that cannot be reached, leave
    # the update to a chat of its own, which is not a recurrence.
    if result is None:
        attempt_id = uuid.uuid4().hex
        _write_dispatch_attempt(
            attempt_id, release, message, now, is_sent_as_recurrence=False
        )
        labels = {label: "true" for label in _AUTO_OPEN_LABELS} if is_auto_open else {}
        labels[_DISPATCH_ATTEMPT_LABEL] = attempt_id
        through_messenger = _create_through_message_chat(
            title, taken_names, message, labels, agent_environment
        )
        result = through_messenger or _create_through_mngr(
            _first_free_title(title, taken_names, _mngr_agent_name),
            message,
            labels,
            account_args,
            agent_environment,
        )
    if result["outcome"] == OUTCOME_CREATED:
        write_json_atomically(
            LAST_DISPATCH_FILE_PATH,
            {
                "schema": UPDATE_PROGRAM_SCHEMA,
                "chat_agent_name": result["chat_agent_name"],
                "chat_id": result["chat_id"],
                DISPATCH_RECURRENCE_ID_FIELD: result["recurrence_id"],
                "started_by": dispatched.started_by,
                "ceiling": dispatched.ceiling_ref,
                "target_ref": dispatched.target_ref,
                "override_ref": dispatched.override_ref,
                "dispatched_at": now,
                "attempt_id": attempt_id,
            },
        )
        how = "adopted" if leftover is not None else "created"
        write_log_line(
            "%s update chat %s (%s, target %s)"
            % (
                how,
                result["chat_agent_name"],
                dispatched.started_by,
                dispatched.target_ref,
            )
        )
    else:
        write_log_line(
            "did not create an update chat (%s, %s): %s"
            % (started_by, result["outcome"], result["detail"])
        )
    return result


def current_window(
    now: float, start_minute_utc: int, length_minutes: int
) -> tuple[float, float] | None:
    """``(opened_at, closes_at)`` of the window ``now`` is inside, or None outside every window.

    The window opens daily at ``start_minute_utc`` minutes past UTC midnight and lasts
    ``length_minutes``, so it may run past midnight into the next UTC day.
    """
    utc_midnight = now - now % _SECONDS_PER_DAY
    for opened_at in (
        utc_midnight + start_minute_utc * 60 - _SECONDS_PER_DAY,
        utc_midnight + start_minute_utc * 60,
    ):
        closes_at = opened_at + length_minutes * 60
        if opened_at <= now < closes_at:
            return opened_at, closes_at
    return None


def next_window(
    now: float, start_minute_utc: int, length_minutes: int
) -> tuple[float, float]:
    """``(opens_at, closes_at)`` of the window ``now`` is inside, or of the next one to open."""
    window = current_window(now, start_minute_utc, length_minutes)
    if window is not None:
        return window
    opens_at = now - now % _SECONDS_PER_DAY + start_minute_utc * 60
    if opens_at <= now:
        opens_at += _SECONDS_PER_DAY
    return opens_at, opens_at + length_minutes * 60


def schedule_window(schedule: Mapping[str, object]) -> tuple[int, int] | None:
    """The schedule's ``(UTC start minute, length in minutes)``, or None when the file does not hold both."""
    start_minute_utc = schedule.get("window_start_minute_utc")
    length_minutes = schedule.get("window_length_minutes")
    if not isinstance(start_minute_utc, int) or not isinstance(length_minutes, int):
        return None
    return start_minute_utc, length_minutes


def _marked_run_facts(
    schedule: Mapping[str, object], run: Mapping[str, object] | None
) -> tuple[bool, bool]:
    """``(is the record the marked run's, has the marked run recorded its start)``: by the mark's recurrence id
    against the record's when both have one, else by the marked name and the times."""
    if run is None:
        return False, False
    marked_recurrence_id = str(schedule.get(SCHEDULE_MARKED_RECURRENCE_ID_FIELD) or "")
    run_recurrence_id = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    is_same = is_same_recurrence(marked_recurrence_id, run_recurrence_id)
    if is_same is not None:
        return is_same, is_same
    marked_chat = str(schedule.get("marked_chat") or "")
    marked_at = epoch_or_none(schedule.get("marked_at"))
    started_at = run_started_at(run)
    # A record under the marked name that started before the mark is an earlier chat's that had the name.
    is_marked_run = (
        bool(marked_chat)
        and run.get("chat_agent_name") == marked_chat
        and (started_at is None or marked_at is None or started_at >= marked_at)
    )
    is_start_recorded = (
        is_marked_run
        and started_at is not None
        and marked_at is not None
        and started_at >= marked_at
    )
    return is_marked_run, is_start_recorded


def decide_schedule_action(
    schedule: Mapping[str, object],
    run: Mapping[str, object] | None,
    now: float,
    # Asked only when the answer turns on it, as it may list the workspace's agents.
    is_marked_lead_gone: Callable[[], bool],
) -> ScheduleAction:
    """What one tick does about an armed schedule."""
    window_bounds = schedule_window(schedule)
    if window_bounds is None:
        return ScheduleAction.NOTHING
    armed_at = epoch_or_none(schedule.get("armed_at")) or 0.0
    started_at = run_started_at(run)
    marked_at = epoch_or_none(schedule.get("marked_at"))
    is_marked_run, is_start_recorded = _marked_run_facts(schedule, run)
    if _run_verdict(run) is not None and (
        (started_at is not None and started_at >= armed_at) or is_marked_run
    ):
        return ScheduleAction.REMOVE
    window = current_window(now, *window_bounds)
    if window is None:
        seen = epoch_or_none(schedule.get("window_seen_open_at"))
        if seen is None:
            return ScheduleAction.NOTHING
        is_started_in_seen_window = (started_at is not None and started_at >= seen) or (
            marked_at is not None and marked_at >= seen
        )
        return (
            ScheduleAction.NOTE_WINDOW
            if is_started_in_seen_window
            else ScheduleAction.RECORD_SKIP
        )
    opened_at = window[0]
    if started_at is not None and started_at >= opened_at and started_at >= armed_at:
        return ScheduleAction.NOTE_WINDOW
    next_attempt_at = epoch_or_none(schedule.get("next_attempt_at"))
    is_held_back = next_attempt_at is not None and now < next_attempt_at
    if marked_at is not None and marked_at >= opened_at:
        if not is_start_recorded and is_marked_lead_gone():
            return ScheduleAction.WAIT if is_held_back else ScheduleAction.DISPATCH
        return ScheduleAction.NOTE_WINDOW
    return ScheduleAction.WAIT if is_held_back else ScheduleAction.DISPATCH


def _save_schedule_marks(schedule: Mapping[str, object]) -> None:
    """Write the dispatcher's fields of ``schedule`` onto the schedule file as it stands now.

    A tick can work for minutes. A cancel that removed the file meanwhile stays cancelled, an arm
    or refresh that rewrote the app's fields keeps them, and a re-arm keeps only the marks.
    """
    with state_lock():
        current = read_json_object(SCHEDULE_FILE_PATH)
        if current is None:
            write_log_line(
                "the schedule was cancelled while this tick worked; leaving it cancelled"
            )
            return
        is_rearmed = current.get("armed_at") != schedule.get("armed_at")
        fields = _SCHEDULE_MARK_FIELDS if is_rearmed else _DISPATCHER_SCHEDULE_FIELDS
        current.update({key: schedule.get(key) for key in fields})
        write_json_atomically(SCHEDULE_FILE_PATH, current)


def _retire_schedule(schedule: Mapping[str, object]) -> bool:
    """Remove the schedule file while it is the one ``schedule`` was read from; whether it was removed.

    A schedule armed again since that read is not the one the tick decided to retire, and stays.
    """
    with state_lock():
        current = read_json_object(SCHEDULE_FILE_PATH)
        if current is None or current.get("armed_at") != schedule.get("armed_at"):
            return False
        try:
            os.remove(SCHEDULE_FILE_PATH)
        except FileNotFoundError:
            return False
        return True


def _is_marked_lead_gone(
    schedule: Mapping[str, object],
    agents: Sequence[Mapping[str, str]] | None,
    now: float,
) -> bool:
    if agents is None:
        return False
    marked_recurrence_id = str(schedule.get(SCHEDULE_MARKED_RECURRENCE_ID_FIELD) or "")
    lead = _find_recurrence_agent(agents, marked_recurrence_id)
    if lead is None:
        lead = _find_lead_by_name(
            agents, marked_recurrence_id, str(schedule.get("marked_chat") or ""), ""
        )
    if lead is not None:
        return is_agent_ended(lead)
    if recurrence_agents(agents, marked_recurrence_id):
        return not is_recurrence_between_agents(agents, marked_recurrence_id)
    # A create the chat app answered as still running is not listed until it lands.
    marked_at = epoch_or_none(schedule.get("marked_at"))
    if marked_at is None:
        return True
    return now - marked_at >= _UNLISTED_MARKED_LEAD_GRACE_SECONDS


def _tick_schedule(now: float, agent_environment: AgentEnvironment) -> None:
    """One minute of an armed schedule: dispatch inside the window, record a skipped window, or retire the file."""
    schedule = read_json_object(SCHEDULE_FILE_PATH)
    window_bounds = schedule_window(schedule) if schedule is not None else None
    if schedule is None or window_bounds is None:
        return
    run = read_json_object(RUN_RECORD_PATH)
    # Listed at most once, and only when the tick needs the agents.
    agents = functools.cache(lambda: list_agents(agent_environment))
    action = decide_schedule_action(
        schedule, run, now, lambda: _is_marked_lead_gone(schedule, agents(), now)
    )
    window = current_window(now, *window_bounds)
    match action:
        case ScheduleAction.REMOVE:
            if _retire_schedule(schedule):
                write_log_line(
                    "retired the schedule: the run it covers has a verdict (%s)"
                    % _run_verdict(run)
                )
        case ScheduleAction.RECORD_SKIP:
            reason = str(schedule.get("pending_skip_reason") or SKIP_WINDOW_CLOSED)
            schedule.update(
                {
                    "last_skip_reason": reason,
                    "last_skip_at": now,
                    "pending_skip_reason": "",
                    "next_attempt_at": None,
                    "window_seen_open_at": None,
                }
            )
            _save_schedule_marks(schedule)
            write_log_line("the update window closed without a start: %s" % reason)
        case ScheduleAction.NOTE_WINDOW:
            seen = window[0] if window is not None else None
            if schedule.get("window_seen_open_at") != seen or schedule.get(
                "pending_skip_reason"
            ):
                schedule.update(
                    {"window_seen_open_at": seen, "pending_skip_reason": ""}
                )
                _save_schedule_marks(schedule)
        case ScheduleAction.NOTHING | ScheduleAction.WAIT:
            pass
        case ScheduleAction.DISPATCH:
            schedule["window_seen_open_at"] = window[0] if window is not None else None
            reason = _dispatch_scheduled(
                schedule, run, agents(), now, agent_environment
            )
            if reason is None:
                schedule.update(
                    {
                        "marked_at": now,
                        "pending_skip_reason": "",
                        "next_attempt_at": now + _REDISPATCH_AFTER_SECONDS,
                    }
                )
            else:
                # Once per reason, not every minute the window stays open.
                if reason != schedule.get("pending_skip_reason"):
                    write_log_line("held the scheduled update back: %s" % reason)
                # A chat a failed create left behind is adopted by the next attempt, so it can come at once.
                schedule.update(
                    {"pending_skip_reason": reason, "next_attempt_at": None}
                )
            _save_schedule_marks(schedule)
        case _ as unreachable:
            assert_never(unreachable)


def _dispatch_scheduled(
    schedule: dict[str, object],
    run: Mapping[str, object] | None,
    agents: Sequence[Mapping[str, str]] | None,
    now: float,
    agent_environment: AgentEnvironment,
) -> str | None:
    """Start the scheduled run, marking ``schedule`` with its chat; the skip reason when it could not start."""
    # This runs under cron, so the watchdog is here to bring a stopped lead back.
    if (
        is_run_in_flight(run, agents, is_stopped_lead_revived=True)
        or pending_dispatched_chat(run, agents, now) is not None
    ):
        return SKIP_UPDATE_IN_FLIGHT
    if is_update_lease_held(agents, agent_environment):
        return SKIP_LEASE_HELD
    if not is_update_skill_present():
        return SKIP_DISPATCH_FAILED
    result = create_update_chat(
        schedule,
        STARTED_BY_SCHEDULED,
        is_auto_open=False,
        agents=agents,
        now=now,
        account=resolve_account(agent_environment),
        agent_environment=agent_environment,
    )
    if result["outcome"] == OUTCOME_CREATED:
        schedule["marked_chat"] = result["chat_agent_name"]
        schedule[SCHEDULE_MARKED_RECURRENCE_ID_FIELD] = result["recurrence_id"]
        return None
    if result["outcome"] == OUTCOME_NEEDS_SIGN_IN:
        return SKIP_NEEDS_SIGN_IN
    if result["outcome"] == OUTCOME_CHAT_BUSY:
        return SKIP_CHAT_BUSY
    if result["outcome"] == OUTCOME_ALREADY_RUNNING:
        return SKIP_UPDATE_IN_FLIGHT
    return SKIP_DISPATCH_FAILED


def decide_watchdog_action(
    run: Mapping[str, object] | None,
    agents: Sequence[Mapping[str, str]] | None,
    busy: BusyAgents,
    watchdog_state: Mapping[str, object],
    now: float,
) -> WatchdogAction:
    """What the watchdog does about a run with no verdict.

    A stopped lead is revived however often it stops: a workspace restart stops every chat, and
    the run should carry on. Only the lead can tell a loop from bad luck, so the revival message
    leaves that judgment to it.
    """
    if (
        run is None
        or _run_verdict(run) is not None
        or not run.get("chat_agent_name")
        or agents is None
    ):
        return WatchdogAction.NOTHING
    if run.get("apply_phase"):
        # The apply's own recovery owns a run that is landing.
        return WatchdogAction.RESET
    lead = find_run_lead(agents, run)
    if lead is None:
        is_between_agents = is_recurrence_between_agents(
            agents, str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
        )
        return WatchdogAction.NOTHING if is_between_agents else WatchdogAction.CLOSE_OUT
    if is_agent_ended(lead):
        return WatchdogAction.REVIVE
    if run.get("is_holding"):
        return WatchdogAction.RESET
    worker_name = str(run.get("worker_agent_name") or "")
    worker = _find_agent(agents, worker_name) if worker_name else None
    if _is_agent_busy(lead, busy) or _is_agent_busy(worker, busy):
        return WatchdogAction.RESET
    if any(
        agent is not None and agent.get("state") == "UNKNOWN"
        for agent in (lead, worker)
    ):
        # An unreadable state (a loaded host) is no evidence the run is idle, and mngr refuses to message it.
        return WatchdogAction.NOTHING
    idle_ticks = _count_or_zero(watchdog_state.get("idle_ticks")) + 1
    last_reminded_at = epoch_or_none(watchdog_state.get("last_reminded_at")) or 0.0
    if (
        idle_ticks >= _IDLE_TICKS_BEFORE_REMINDER
        and now - last_reminded_at >= _REMINDER_INTERVAL_SECONDS
    ):
        return WatchdogAction.REMIND
    return WatchdogAction.COUNT_IDLE


def _watchdog_state_for(run: Mapping[str, object]) -> dict[str, object]:
    """The watchdog's bookkeeping for this run, kept under its recurrence id when its record has one, else under
    its name and start; a fresh one once a different run is on the record."""
    state = read_json_object(_WATCHDOG_STATE_PATH) or {}
    key = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "") or "%s@%s" % (
        run.get("chat_agent_name"),
        run_started_at(run),
    )
    if state.get("run") != key:
        return {"run": key, "idle_ticks": 0, "last_reminded_at": 0.0}
    return state


def watchdog_idle_ticks(run: Mapping[str, object]) -> int:
    """How many of the watchdog's last minutes in a row found this run's lead and worker idle."""
    return _count_or_zero(_watchdog_state_for(run).get("idle_ticks"))


def _send_to_chat(
    agent: Mapping[str, str], text: str, agent_environment: AgentEnvironment
) -> bool:
    """Message an agent's chat through the workspace's chat messenger, starting it if it stopped; whether it was
    delivered."""
    if os.path.isfile(_MESSAGE_CHAT_SCRIPT):
        argv = [
            sys.executable or "python3",
            _MESSAGE_CHAT_SCRIPT,
            chat_id_of(agent),
            "-m",
            text,
        ]
    else:
        argv = ["mngr", "message", str(agent.get("name")), "--start", "-m", text]
    sent = run_command(
        argv, _MNGR_CREATE_TIMEOUT_SECONDS, env=agent_environment.variables()
    )
    if sent.returncode not in (0, _MNGR_MESSAGE_DELIVERED_BUT_BLOCKED):
        write_log_line(
            "could not message %s: %s"
            % (agent.get("name"), _bounded_detail(sent.stderr))
        )
        return False
    return True


def _record_stuck_verdict(
    run: Mapping[str, object], detail: str, agent_environment: AgentEnvironment
) -> bool:
    """Record STUCK on the run through the template's own recorder, the record's one writer; whether it landed.

    A record with a recurrence id is named by it, so the recorder writes nothing over a newer run's record.
    """
    recurrence_id = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    recorded = run_command(
        [
            sys.executable or "python3",
            _UPDATE_SELF_SCRIPT,
            "run-status",
            "verdict",
            "STUCK",
            "--chat",
            str(run.get("chat_agent_name")),
            "--detail",
            detail,
        ]
        + ([RECURRENCE_ID_ARGUMENT, recurrence_id] if recurrence_id else []),
        _SHORT_COMMAND_TIMEOUT_SECONDS,
        env=agent_environment.variables(),
    )
    if recorded.returncode != 0:
        write_log_line(
            "could not record the gone lead's verdict; trying again next tick: %s"
            % _bounded_detail(recorded.stderr)
        )
    return recorded.returncode == 0


def _is_lease_of_run(
    lease: UpdateLease, run: Mapping[str, object], lead: Mapping[str, str]
) -> bool:
    """Whether the gone run took the lease: by its recurrence id when its record has one, else by its lead, through
    the creator tk stamped or the lease's own words.

    In the Updates chat every lease says ``Held by Updates``, so the match by holders never reaches a lease of
    a recurrence.
    """
    recurrence_id = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    if recurrence_id:
        return _lease_recurrence_id(lease) == recurrence_id
    return not _lease_recurrence_id(lease) and bool(
        _lease_holders(lease) & _agent_identities(lead)
    )


def _release_leases_of(
    run: Mapping[str, object],
    lead: Mapping[str, str],
    agent_environment: AgentEnvironment,
) -> None:
    """Close the update leases the gone run took."""
    tk = (
        shutil.which("tk", path=agent_environment.variables().get("PATH"))
        or "system/vendor/tk/ticket"
    )
    for lease in _open_update_leases(agent_environment):
        if not _is_lease_of_run(lease, run, lead):
            continue
        closed = run_command(
            [
                tk,
                "close",
                lease["lease_id"],
                "Released: the update agent that held it is gone.",
            ],
            _SHORT_COMMAND_TIMEOUT_SECONDS,
            env=agent_environment.variables(),
        )
        write_log_line(
            "released lease %s (%s): exit %d"
            % (lease["lease_id"], lease["title"], closed.returncode)
        )


def _is_run_still_open(run: Mapping[str, object]) -> bool:
    """Whether the run record still names ``run`` with no verdict: by their recurrence ids when both have one,
    else by name and start.

    The agents listing can take minutes, so a tick re-reads the record before it acts on what the
    listing said: a lead may have recorded its verdict, or a new run, meanwhile.
    """
    current = read_json_object(RUN_RECORD_PATH)
    if current is None or _run_verdict(current) is not None:
        return False
    current_recurrence_id = str(current.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    run_recurrence_id = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    is_same = is_same_recurrence(current_recurrence_id, run_recurrence_id)
    if is_same is not None:
        return is_same
    is_same_name = current.get("chat_agent_name") == run.get("chat_agent_name")
    return is_same_name and run_started_at(current) == run_started_at(run)


def close_out_run(
    run: Mapping[str, object],
    agents: Sequence[Mapping[str, str]],
    agent_environment: AgentEnvironment,
) -> None:
    """End a run whose lead is gone: record STUCK, stop its worker keeping its branch, release its leases."""
    lead_name = str(run.get("chat_agent_name"))
    if not _is_run_still_open(run):
        write_log_line(
            "the run record changed while this tick listed the agents; leaving %s's close-out"
            % lead_name
        )
        return
    lead = find_run_lead(agents, run) or {"name": lead_name}
    if not _record_stuck_verdict(run, WATCHDOG_GONE_LEAD_DETAIL, agent_environment):
        return
    worker_name = str(run.get("worker_agent_name") or "")
    worker = _find_agent(agents, worker_name) if worker_name else None
    if worker is not None and not is_agent_ended(worker):
        stopped = run_command(
            ["mngr", "stop", worker_name],
            _MNGR_CREATE_TIMEOUT_SECONDS,
            env=agent_environment.variables(),
        )
        write_log_line(
            "stopped worker %s, keeping its branch: exit %d"
            % (worker_name, stopped.returncode)
        )
    _release_leases_of(run, lead, agent_environment)
    write_log_line("closed out run %s: its lead is gone" % lead_name)


def revive_stopped_lead(
    run: Mapping[str, object],
    agents: Sequence[Mapping[str, str]],
    state: dict[str, object],
    agent_environment: AgentEnvironment,
) -> None:
    """Message a stopped lead, which starts it again, counting the restarts in the watchdog's ``state``."""
    lead_name = str(run.get("chat_agent_name"))
    if not _is_run_still_open(run):
        write_log_line(
            "the run record changed while this tick listed the agents; leaving %s stopped"
            % lead_name
        )
        return
    lead = find_run_lead(agents, run)
    if lead is None:
        write_log_line(
            "lead %s is no longer listed; leaving its restart to the next tick"
            % lead_name
        )
        return
    revivals = _count_or_zero(state.get("revivals")) + 1
    if _send_to_chat(
        lead, WATCHDOG_REVIVE_MESSAGE_TEMPLATE.format(count=revivals), agent_environment
    ):
        state.update({"revivals": revivals, "idle_ticks": 0})
        write_json_atomically(_WATCHDOG_STATE_PATH, state)
        write_log_line("restarted stopped lead %s (restart %d)" % (lead_name, revivals))


def _tick_watchdog(now: float, agent_environment: AgentEnvironment) -> None:
    run = read_json_object(RUN_RECORD_PATH)
    if run is None or _run_verdict(run) is not None or not run.get("chat_agent_name"):
        return
    agents = list_agents(agent_environment)
    if agents is None:
        return
    state = _watchdog_state_for(run)
    action = decide_watchdog_action(
        run, agents, busy_agents(agent_environment), state, now
    )
    match action:
        case WatchdogAction.NOTHING:
            pass
        case WatchdogAction.CLOSE_OUT:
            close_out_run(run, agents, agent_environment)
        case WatchdogAction.REVIVE:
            revive_stopped_lead(run, agents, state, agent_environment)
        case WatchdogAction.RESET:
            if state.get("idle_ticks"):
                state["idle_ticks"] = 0
                write_json_atomically(_WATCHDOG_STATE_PATH, state)
        case WatchdogAction.COUNT_IDLE | WatchdogAction.REMIND:
            state["idle_ticks"] = _count_or_zero(state.get("idle_ticks")) + 1
            lead = (
                find_run_lead(agents, run) if action is WatchdogAction.REMIND else None
            )
            if lead is not None and _send_to_chat(
                lead, WATCHDOG_REMINDER_MESSAGE, agent_environment
            ):
                state["last_reminded_at"] = now
                write_log_line("reminded idle lead %s" % run["chat_agent_name"])
            write_json_atomically(_WATCHDOG_STATE_PATH, state)
        case _ as unreachable:
            assert_never(unreachable)


def _read_proc_file(proc_root: str, pid: int, name: str) -> str | None:
    """The file's text, or None when it cannot be read; None without a log line only when the process is gone."""
    path = os.path.join(proc_root, str(pid), name)
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError as exc:
        write_log_line("could not read %s: %s" % (path, exc))
        return None


def _is_agent_process(proc_root: str, pid: int, agent_name: str) -> bool:
    """Whether ``pid`` is a live process, not a thread of another, that mngr launched as ``agent_name``.

    A registry entry outlives its process, and a later process or thread can take its pid.
    """
    status = _read_proc_file(proc_root, pid, "status")
    environ = _read_proc_file(proc_root, pid, "environ")
    if status is None or environ is None:
        return False
    tgid = next(
        (
            line.partition(":")[2].strip()
            for line in status.splitlines()
            if line.startswith("Tgid:")
        ),
        "",
    )
    return tgid == str(pid) and "MNGR_AGENT_NAME=" + agent_name in environ.split("\0")


def _process_recurrence_id(proc_root: str, pid: int) -> str:
    """The recurrence the chat app started ``pid``'s agent in, from its environment; '' for none, or for a process
    whose environment cannot be read."""
    prefix = RECURRENCE_ID_ENV_VAR + "="
    environ = _read_proc_file(proc_root, pid, "environ") or ""
    return next(
        (
            item[len(prefix) :]
            for item in environ.split("\0")
            if item.startswith(prefix)
        ),
        "",
    )


def _is_run_lead_process(
    proc_root: str,
    pid: int,
    agent_name: str,
    run: Mapping[str, object],
    is_recurrence_process_registered: bool,
) -> bool:
    """Whether ``pid``, registered as ``agent_name``, belongs to the run's lead, by the lead's own rule
    (``find_run_lead``). For a record with a recurrence id: a process of that recurrence, which a switch inside the
    run may have made under another name, or, while none is registered, an agent with no id under the record's
    name. For a record with none: the agent of the record's name."""
    recurrence_id = str(run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
    process_recurrence_id = _process_recurrence_id(proc_root, pid)
    if recurrence_id and process_recurrence_id:
        return process_recurrence_id == recurrence_id
    if recurrence_id and is_recurrence_process_registered:
        return False
    # CLEANUP: drop the match by name between a record and a process of which only one carries a recurrence id (for
    # a record with an id, an older build's switch in the run's chat after a rollback), so that a record with an id
    # holds only its recurrence's processes and one with none only processes with none, once
    # ``OLDEST_IN_PLACE_UPDATABLE_VERSION`` ships the chat app's recurring chats and the update skill that stamps
    # the id.
    return bool(agent_name) and agent_name == run.get("chat_agent_name")


def _oom_score_adj_of(proc_root: str, pid: int) -> int | None:
    text = _read_proc_file(proc_root, pid, "oom_score_adj")
    try:
        return int(text) if text is not None else None
    except ValueError:
        write_log_line("could not parse pid %d's oom_score_adj %r" % (pid, text))
        return None


def _set_oom_score_adj(proc_root: str, pid: int, value: int) -> bool:
    try:
        with open(
            os.path.join(proc_root, str(pid), "oom_score_adj"), "w", encoding="utf-8"
        ) as handle:
            handle.write(str(value))
    except OSError as exc:
        write_log_line(
            "could not set pid %d's oom_score_adj to %d: %s" % (pid, value, exc)
        )
        return False
    return True


def _rewrite_registry_entry(path: str, entry: Mapping[str, object]) -> bool:
    """Replace a registry entry atomically, keeping the owner and mode of the file it replaces; whether it did.

    The template's own registry writers run as the workspace's user, and this runs as root.
    """
    try:
        existing = os.stat(path)
        handle, scratch = tempfile.mkstemp(
            dir=os.path.dirname(path), prefix=".", suffix=".tmp"
        )
    except OSError as exc:
        write_log_line("could not rewrite %s: %s" % (path, exc))
        return False
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(json.dumps(dict(entry)))
        os.chmod(scratch, stat.S_IMODE(existing.st_mode))
        if (existing.st_uid, existing.st_gid) != (os.geteuid(), os.getegid()):
            os.chown(scratch, existing.st_uid, existing.st_gid)
        os.replace(scratch, path)
    except OSError as exc:
        write_log_line("could not rewrite %s: %s" % (path, exc))
        if os.path.exists(scratch):
            os.unlink(scratch)
        return False
    return True


def _reset_held_process(proc_root: str, pid: int, agent_name: str, value: int) -> bool:
    """Put a live agent process the dispatcher held back at ``value``; whether it did."""
    return (
        _oom_score_adj_of(proc_root, pid) == _UPDATE_AGENT_OOM_SCORE_ADJ
        and _is_agent_process(proc_root, pid, agent_name)
        and _set_oom_score_adj(proc_root, pid, value)
    )


def _hold_update_agent(
    proc_root: str,
    pid: int,
    path: str,
    agent_name: str,
    entry: Mapping[str, object],
    is_lead: bool,
) -> None:
    if not _is_agent_process(proc_root, pid, agent_name):
        return
    changes: list[str] = []
    # CLEANUP: drop setting the lead's agent id aside, and releasing it, once the oldest release the app
    # updates in place (``OLDEST_IN_PLACE_UPDATABLE_VERSION``) protects an update's agents from the memory
    # guard itself: until then the template's chat prioritizer, which finds a chat's process by this id,
    # would put the lead back in a chat's band within seconds.
    if is_lead and "agent_id" in entry:
        held_entry = {key: value for key, value in entry.items() if key != "agent_id"}
        held_entry[_HELD_AGENT_ID_KEY] = entry["agent_id"]
        if _rewrite_registry_entry(path, held_entry):
            changes.append("agent id set aside")
    if _oom_score_adj_of(
        proc_root, pid
    ) != _UPDATE_AGENT_OOM_SCORE_ADJ and _set_oom_score_adj(
        proc_root, pid, _UPDATE_AGENT_OOM_SCORE_ADJ
    ):
        changes.append("oom_score_adj %d" % _UPDATE_AGENT_OOM_SCORE_ADJ)
    if changes:
        write_log_line(
            "holding update agent %s (pid %d): %s"
            % (agent_name, pid, ", ".join(changes))
        )


def _release_held_lead(
    proc_root: str, pid: int, path: str, agent_name: str, entry: Mapping[str, object]
) -> None:
    restored_entry = {
        key: value for key, value in entry.items() if key != _HELD_AGENT_ID_KEY
    }
    restored_entry["agent_id"] = entry[_HELD_AGENT_ID_KEY]
    if not _rewrite_registry_entry(path, restored_entry):
        return
    is_reset = _reset_held_process(
        proc_root, pid, agent_name, _CHAT_LAUNCH_OOM_SCORE_ADJ
    )
    reset_note = ", oom_score_adj %d" % _CHAT_LAUNCH_OOM_SCORE_ADJ if is_reset else ""
    write_log_line(
        "released update lead %s (pid %d): agent id restored%s"
        % (agent_name, pid, reset_note)
    )


def _release_held_process(
    proc_root: str, pid: int, agent_name: str, entry: Mapping[str, object]
) -> None:
    """Return an agent process still at the hold's value, which no template band uses, to its launch band.

    Covers every held process with no agent id set aside: a worker, and a lead registered without an id.
    """
    value = (
        _WORKER_OOM_SCORE_ADJ
        if entry.get("is_worker") is True
        else _CHAT_LAUNCH_OOM_SCORE_ADJ
    )
    if _reset_held_process(proc_root, pid, agent_name, value):
        write_log_line(
            "released update agent %s (pid %d): oom_score_adj %d"
            % (agent_name, pid, value)
        )


def _tick_update_agent_hold(proc_root: str, agent_pids_dir: str) -> None:
    """Hold the in-flight run's lead and worker at ``_UPDATE_AGENT_OOM_SCORE_ADJ``, and release them once it is over.

    A template older than the agents' own protection bands them as any chat and worker, so the memory guard
    can shed the update ahead of what it would shed for any other work. Every process of either agent the
    template's agent-pid registry names is held (codex registers two). A held lead goes back to a chat's launch
    band and a held worker to a worker's, for the template to band them again; an agent restarted mid-run
    registers afresh, and is held at the next tick.
    """
    run = read_json_object(RUN_RECORD_PATH)
    open_run = (
        run
        if run is not None and _run_verdict(run) is None and run.get("chat_agent_name")
        else None
    )
    worker_name = (
        str(open_run.get("worker_agent_name") or "") if open_run is not None else ""
    )
    try:
        file_names = sorted(os.listdir(agent_pids_dir))
    except FileNotFoundError:
        return
    except OSError as exc:
        write_log_line(
            "could not list the agent-pid registry %s: %s" % (agent_pids_dir, exc)
        )
        return
    registered: list[tuple[int, str, dict[str, object]]] = []
    for file_name in file_names:
        pid_text, _, extension = file_name.partition(".")
        if extension != "json" or not pid_text.isdecimal():
            continue
        path = os.path.join(agent_pids_dir, file_name)
        entry = read_json_object(path)
        if entry is not None:
            registered.append((int(pid_text), path, entry))
    run_recurrence_id = (
        str(open_run.get(RUN_RECORD_RECURRENCE_ID_FIELD) or "")
        if open_run is not None
        else ""
    )
    is_recurrence_process_registered = bool(run_recurrence_id) and any(
        _process_recurrence_id(proc_root, pid) == run_recurrence_id
        for pid, _, _ in registered
    )
    for pid, path, entry in registered:
        agent_name = str(entry.get("agent_name") or "")
        is_worker = bool(agent_name) and agent_name == worker_name
        is_lead = (
            not is_worker
            and open_run is not None
            and _is_run_lead_process(
                proc_root, pid, agent_name, open_run, is_recurrence_process_registered
            )
        )
        if is_worker or is_lead:
            _hold_update_agent(proc_root, pid, path, agent_name, entry, is_lead=is_lead)
        elif _HELD_AGENT_ID_KEY in entry:
            _release_held_lead(proc_root, pid, path, agent_name, entry)
        else:
            _release_held_process(proc_root, pid, agent_name, entry)


def run_tick(
    now: float, proc_root: str, agent_pids_dir: str, agent_environment: AgentEnvironment
) -> None:
    """The dispatcher's minute, run by cron."""
    _bound_dispatcher_log()
    # Ahead of the agents listing, which can take minutes on a workspace short of memory.
    _tick_update_agent_hold(proc_root, agent_pids_dir)
    _tick_watchdog(now, agent_environment)
    _tick_schedule(now, agent_environment)

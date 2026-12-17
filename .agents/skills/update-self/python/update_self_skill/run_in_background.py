"""Run a command in the background and deliver how it ended to your own chat.

Usage, from the repo root (every skill's cwd)::

    python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Run the tests" -- <command> [args...]

The script returns at once: the command runs in a detached process of its own, so the
caller's tool call ends and the agent can end its turn. When the command exits, its exit
code and output are sent to the caller's chat as one message (through ``message_chat.py``),
and that message starts the agent's next turn. This is the way to be woken by a finished
command that works on every harness; most harnesses' own background tools do not start a
turn when their command finishes.

The message is a ``<background-task-report>`` whose ``<summary>`` line is all the chat
shows the user (the chat app renders it as a one-line notice; a test there pins its copy of
the tag to this one). The rest is for the agent: the command, its exit code, its output (cut in
the middle when long), and the file holding all of it.

A run leaves everything in ``data/.tasks/run-in-background/<task-id>/`` under the caller's
cwd: ``output.log`` (the command's stdout and stderr, interleaved), ``exit_code`` once the
command has exited, and ``runner.log``, the detached process's own record of the delivery.
A caller that needs the result mid-turn, before the message can reach it, reads the first
two.

While the command runs, the chat it reports to is busy: before this script returns, the detached
process has a marker in ``data/.apps/chat/background_tasks/<chat-id>/`` naming the run, which the
chat app reads to show the chat as waiting on a background task rather than done. The marker goes
once the report is delivered or given up on, and a marker whose runner has died is ignored.
``system/libs/chat_background_tasks`` reads them, and a test pins this script's copy of their
layout to its own. Each run's marker is named for its task directory and its runner's pid, so two runs
sharing a ``--task-dir`` each keep their own.

``--keep-host-awake`` touches the caller's agent activity file every minute while the command
runs, so mngr's idle mode does not stop the host under it. It matters only where idle mode is on,
and a command that is itself an mngr agent (a worker) needs no flag: its own activity counts.

The detached process starts a session of its own, so it outlives the caller's tool call and
its process group. It also drops the caller's ``MNGR_AGENT_ID`` from its own environment:
``mngr stop`` (and a handoff retiring the agent, or a restart after a shed) kills every
process whose environment carries the agent's id, and the runner must outlive that to
report (the chat app revives a stopped agent to take the message). The command gets the
id back, so it is still the agent's work and ends with a stop, which the report then says.
A send that fails is retried with backoff for hours, since the
chat may be mid-handoff or its agent shed for memory until its lead restarts it; only a
chat that no longer exists ends the retries at once. The report is held, not sent, while its
chat is stopped on purpose (a Stop, or a stop to free memory), since the chat app starts a
stopped chat to take a message: the stop would be undone within seconds. Held means no process
of the chat's agent runs (``is_chat_running``) and either a signal ended the command, as a stop
ends it, or the chat app lists every agent of the chat as stopped (``message_chat.py
--is-stopped``); a chat shed for memory keeps its agent's other processes, so its report is
delivered as before. The runner looks again every ``HELD_REPORT_POLL_SECONDS`` and delivers once
the chat runs again, within the same hours. The command keeps the caller's OOM
band, so a command shed for memory is reported like any other exit; the detached process
then moves itself down to the user-service band, below every agent but the workspace's
primary, because it holds next to no memory and shedding it would lose the report.

``--waiter`` is for a command that only waits -- on a worker's report, an approval, a sync --
and is safe to start over. It holds next to no memory, so it runs in the runner's band rather
than the caller's: shedding it frees nothing and loses the caller's only signal that what it
waits on is done. If a signal ends it anyway while the caller's agent is still running (a
shed, which a stop of the agent is not), it is started again, up to ``WAITER_MAX_REARMS``
times, and its output records each restart.

Standard library only, and kept byte-identical at two paths:

    system/scripts/workspace_bare_scripts/run_in_background.py
    .agents/skills/update-self/python/update_self_skill/run_in_background.py

``update-self`` stages its own skill directory from the release it updates to and runs that
staged copy in a workspace that may predate this script, so the second copy travels with the
skill. ``system/scripts/update_self_mirrors_sync_test.py`` fails if the two differ; edit one
and copy it over the other. The messenger is looked up in the tree the running copy sits in,
which for update-self's staged copy is the workspace being updated.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

# Cross-layer contract: the chat app's ``harnesses/message_display.py`` keeps a copy
# (``BACKGROUND_TASK_REPORT_TAG``) and its test pins the two equal.
BACKGROUND_TASK_REPORT_TAG = "background-task-report"

TASKS_DIR = Path("data") / ".tasks" / "run-in-background"
OUTPUT_FILE_NAME = "output.log"
EXIT_CODE_FILE_NAME = "exit_code"
MESSAGE_FILE_NAME = "message.md"
RUNNER_LOG_FILE_NAME = "runner.log"

# own-process: other-tree -- update-self's staged copy messages through the workspace tree's messenger
MESSAGE_CHAT_REL = Path("system") / "scripts" / "message_chat.py"

# The marker layout ``system/libs/chat_background_tasks`` reads, copied because update-self's
# staged copy runs in trees that may predate that library; a test pins the two together.
MARKER_ROOT_ENV = "CHAT_BACKGROUND_TASKS_DIR"
DEFAULT_MARKER_ROOT = Path("data") / ".apps" / "chat" / "background_tasks"
MARKER_SOURCE = "run_in_background"
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9_.-]")

ACTIVITY_FILE_REL = Path("activity") / "agent"
KEEP_HOST_AWAKE_INTERVAL_SECONDS = 60.0

# The variable mngr tags an agent's processes with and kills them by on a stop.
AGENT_ID_ENV = "MNGR_AGENT_ID"

# ``mngr message``'s exit codes, which ``message_chat.py`` passes through.
EXIT_DELIVERED = 0
EXIT_DELIVERED_BUT_BLOCKED = 7
# ``message_chat.py``'s code for a chat that no longer exists. An older tree's copy never
# returns it, so there every failed send is retried.
EXIT_CHAT_GONE = 8
# This script's own exit status when there is no chat to deliver the result to.
EXIT_USAGE = 2
# What a shell reports for a command it could not start.
EXIT_COMMAND_NOT_RUNNABLE = 127

# The command's result exists only in this message, so a failed send is retried for as long
# as a shed agent might plausibly wait for its lead to restart it.
DELIVERY_RETRY_INITIAL_SECONDS = 20.0
DELIVERY_RETRY_MAX_INTERVAL_SECONDS = 600.0
DELIVERY_GIVE_UP_AFTER_SECONDS = 4 * 3600.0

# How often a held report's chat is looked at again, to deliver the report once the chat runs.
HELD_REPORT_POLL_SECONDS = 15.0
# The flag that asks ``message_chat.py`` whether a chat is stopped on purpose; an older tree's copy refuses it,
# which reads as "not stopped".
IS_STOPPED_FLAG = "--is-stopped"
EXIT_CHAT_STOPPED = 0

# oom_priority's ``USER_SERVICE`` band, copied because this script is standard library only;
# a test pins it to ``bands.py``.
RUNNER_OOM_SCORE_ADJ = 200
OWN_OOM_SCORE_ADJ_PATH = Path("/proc/self/oom_score_adj")

# How often a waiter ended by a signal is started again, and how long the runner first waits
# for a stop of the caller's agent, which ends the waiter first and the agent moments later, to
# finish before reading whether the agent is still running.
WAITER_MAX_REARMS = 3
WAITER_REARM_SETTLE_SECONDS = 5.0
# Exit statuses of a command a signal ended: a negative one when the signal reached it
# directly, 128 plus the signal when it reached a wrapper (``uv run``) that passed it on.
SIGNAL_EXIT_STATUSES = frozenset({128 + 15, 128 + 9})
TMUX_SERVER_COMM = "tmux: server"

MAX_INLINE_OUTPUT_CHARS = 20_000
# How much of a long output's start is kept: enough for a report's frontmatter, which a
# reader parses before anything else.
MAX_INLINE_HEAD_CHARS = 2_000


class RepoRootNotFoundError(Exception):
    """No ancestor of this script holds ``system/scripts``, so there is no tree to find the messenger in."""


def own_chat_id(environ: Mapping[str, str]) -> str:
    """The caller's chat: ``MINDS_CHAT_ID`` from the chat app that created the agent, else the agent's
    own id (an agent that is its own chat), else empty outside an agent."""
    return environ.get("MINDS_CHAT_ID", "") or environ.get(AGENT_ID_ENV, "")


def script_repo_root() -> Path:
    """The repo this copy of the script belongs to: the nearest ancestor holding ``system/scripts``.

    Walked up rather than counted, because update-self runs a copy staged under ``data/``.
    """
    for ancestor in Path(__file__).resolve().parents:
        if (ancestor / "system" / "scripts").is_dir():
            return ancestor
    raise RepoRootNotFoundError(
        f"no ancestor of {Path(__file__).resolve()} holds system/scripts"
    )


def main_checkout(repo_root: Path) -> Path:
    """The checkout a git worktree belongs to, read from its ``.git`` file; ``repo_root`` itself
    when it is a main checkout or not a git checkout at all. A worker runs this script from its own
    worktree, but its chat's marker belongs in the main checkout's ``data/``, which the chat app reads."""
    try:
        git_file = (repo_root / ".git").read_text(encoding="utf-8")
    except OSError:
        return repo_root
    git_dir = (repo_root / git_file.strip().removeprefix("gitdir:").strip()).resolve()
    try:
        common_dir = (
            git_dir / (git_dir / "commondir").read_text(encoding="utf-8").strip()
        ).resolve()
    except OSError:
        return repo_root
    return common_dir.parent


def marker_path(environ: Mapping[str, str], chat_id: str, task_id: str) -> Path:
    """Where this run's busy marker lives: one file per run under its chat's directory."""
    override = environ.get(MARKER_ROOT_ENV, "")
    root = (
        Path(override)
        if override
        else main_checkout(script_repo_root()) / DEFAULT_MARKER_ROOT
    )
    return (
        root
        / _UNSAFE_NAME_CHARS.sub("_", chat_id)
        / f"{MARKER_SOURCE}-{_UNSAFE_NAME_CHARS.sub('_', task_id)}.json"
    )


def run_task_id(task_dir: Path, runner_pid: int) -> str:
    """The id of one run's marker: its task directory and its runner, so two runs sharing a
    ``--task-dir`` each keep a marker of their own."""
    return f"{task_dir.name}-{runner_pid}"


def process_start_time(pid: int) -> str:
    """When the process started (``/proc/<pid>/stat`` field 22), or '' where ``/proc`` lacks it."""
    try:
        # The command name is arbitrary bytes; the numeric fields after it are ASCII.
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    fields = stat.rpartition(")")[2].split()
    return fields[19] if len(fields) > 19 else ""


def _is_runner_alive(pid: int, pid_start: str) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OverflowError:
        return False
    return not pid_start or process_start_time(pid) in ("", pid_start)


def remove_dead_runner_markers(chat_dir: Path) -> None:
    """Remove the markers of this chat's earlier runs whose runner died without removing its own
    (killed for memory, or a restart); no reader counts them. The chat app takes out the ones it finds
    first, to tell the agent their commands will never report."""
    for path in chat_dir.glob(f"{MARKER_SOURCE}-*.json"):
        try:
            marker = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = marker.get("pid") if isinstance(marker, dict) else None
        if not isinstance(pid, int) or pid <= 0:
            continue
        pid_start = marker.get("pid_start", "")
        if not _is_runner_alive(pid, pid_start if isinstance(pid_start, str) else ""):
            path.unlink(missing_ok=True)


def write_marker(
    path: Path, task_id: str, description: str, command: Sequence[str], pid: int
) -> None:
    """Write the marker atomically, so the chat app never reads half of one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as temp_file:
            json.dump(
                {
                    "source": MARKER_SOURCE,
                    "id": task_id,
                    "description": " ".join(description.split()),
                    "command": shlex.join(command),
                    "started_at": datetime.datetime.now(
                        datetime.timezone.utc
                    ).isoformat(timespec="seconds"),
                    "pid": pid,
                    "pid_start": process_start_time(pid),
                },
                temp_file,
            )
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def keep_host_awake(
    environ: Mapping[str, str],
    stopped: threading.Event,
    interval_seconds: float = KEEP_HOST_AWAKE_INTERVAL_SECONDS,
) -> None:
    """Touch the caller's agent activity file every interval until ``stopped`` is set; nothing
    outside an agent, which has no activity file."""
    state_dir = environ.get("MNGR_AGENT_STATE_DIR", "")
    if not state_dir:
        return
    activity_path = Path(state_dir) / ACTIVITY_FILE_REL
    while not stopped.is_set():
        try:
            activity_path.parent.mkdir(parents=True, exist_ok=True)
            activity_path.write_text(
                json.dumps({"time": int(time.time() * 1000), "source": MARKER_SOURCE})
            )
        except OSError as exc:
            _log(f"Could not touch {activity_path}: {exc}")
        stopped.wait(interval_seconds)


def messenger_python() -> str:
    """This runner's own Python while it still exists, else the ``python3`` on PATH.

    An update apply deletes the workspace venv it replaces, which a runner started by that
    venv's ``python3`` is still running on. The messenger is standard library only, so any
    ``python3`` runs it.
    """
    if os.path.exists(sys.executable):
        return sys.executable
    return shutil.which("python3") or sys.executable


def messenger_argv(repo_root: Path, chat_id: str, message_file: Path) -> list[str]:
    """The command that sends ``message_file`` to the chat: the chat messenger, else ``mngr message``."""
    messenger = repo_root / MESSAGE_CHAT_REL
    if messenger.is_file():
        return [
            messenger_python(),
            str(messenger),
            chat_id,
            "--message-file",
            str(message_file),
        ]
    # CLEANUP: drop this fallback once update-self's floor, the oldest release the app updates
    # from, reaches minds-v0.6.1, the first to ship message_chat.py: only update-self's staged
    # copy, running in a workspace older than that, gets here.
    return ["mngr", "message", chat_id, "--start", "--message-file", str(message_file)]


def is_stopped_query_argv(repo_root: Path, chat_id: str) -> list[str] | None:
    """The command that asks the chat app whether the chat is stopped on purpose; None in a tree without the chat
    messenger, where nothing can be asked."""
    messenger = repo_root / MESSAGE_CHAT_REL
    if not messenger.is_file():
        return None
    return [messenger_python(), str(messenger), chat_id, IS_STOPPED_FLAG]


def _is_runner_session(leader: int, proc_dir: Path) -> bool:
    """Whether ``leader`` is a detached runner of this script, which leads the session its command runs in."""
    try:
        argv = (proc_dir / str(leader) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return (
        len(argv) > 2
        and Path(argv[1].decode(errors="replace")).name == Path(__file__).name
        and b"--foreground" in argv
    )


def is_chat_running(chat_id: str, proc_dir: Path = Path("/proc")) -> bool:
    """Whether a process of the chat's agent runs: one whose environment carries an ``MNGR_AGENT_ID`` and names
    the chat (its ``MINDS_CHAT_ID``, or, for an agent that is its own chat, its ``MNGR_AGENT_ID``), outside every
    runner's session (a command run here carries the same ids without being the agent), and not the shared tmux
    server. True where ``/proc`` is absent, since nothing then says the chat is not running."""
    if not proc_dir.is_dir():
        return True
    names = (f"MINDS_CHAT_ID={chat_id}".encode(), f"{AGENT_ID_ENV}={chat_id}".encode())
    agent_prefix = f"{AGENT_ID_ENV}=".encode()
    runner_sessions: dict[int, bool] = {}
    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            environ = (entry / "environ").read_bytes().split(b"\0")
            # The session (``stat`` field 6) follows the command name, which may hold anything but a ``)``.
            session = int(
                (entry / "stat").read_text(errors="replace").rpartition(")")[2].split()[3]
            )
        except (OSError, ValueError, IndexError):
            continue
        if not any(name in environ for name in names) or not any(
            variable.startswith(agent_prefix) and variable != agent_prefix
            for variable in environ
        ):
            continue
        if session not in runner_sessions:
            runner_sessions[session] = _is_runner_session(session, proc_dir)
        if runner_sessions[session]:
            continue
        try:
            comm = (entry / "comm").read_text(errors="replace").strip()
        except OSError:
            comm = ""
        if comm != TMUX_SERVER_COMM:
            return True
    return False


def hold_while_chat_is_stopped(
    is_held: Callable[[], bool],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> bool:
    """Wait while ``is_held`` says the report's chat is stopped, looking again every ``HELD_REPORT_POLL_SECONDS``;
    whether it ran again before the delivery budget was spent."""
    started_at = clock()
    is_logged = False
    while is_held():
        if not is_logged:
            _log(
                "Holding the report: its chat is stopped, and sending it would start the chat again"
            )
            is_logged = True
        if clock() - started_at + HELD_REPORT_POLL_SECONDS > DELIVERY_GIVE_UP_AFTER_SECONDS:
            return False
        sleep(HELD_REPORT_POLL_SECONDS)
    if is_logged:
        _log("The chat runs again; delivering the held report")
    return True


def describe_exit(returncode: int) -> str:
    if returncode == 0:
        return "finished"
    if returncode < 0:
        return f"killed by signal {-returncode}"
    return f"exit code {returncode}"


def wrap_background_task_report(summary: str, body: str) -> str:
    """The message the chat shows as a notice reading ``summary``; all of it reaches the agent."""
    return f"<{BACKGROUND_TASK_REPORT_TAG}>\n<summary>{summary}</summary>\n{body}\n</{BACKGROUND_TASK_REPORT_TAG}>"


def compose_report(
    description: str,
    command: Sequence[str],
    returncode: int,
    output: str,
    output_path: Path,
) -> str:
    """The message for one finished command; long output keeps its start and, mostly, its end,
    where a result usually is."""
    if len(output) > MAX_INLINE_OUTPUT_CHARS:
        tail_chars = MAX_INLINE_OUTPUT_CHARS - MAX_INLINE_HEAD_CHARS
        omitted_count = len(output) - MAX_INLINE_OUTPUT_CHARS
        shown_output = (
            output[:MAX_INLINE_HEAD_CHARS]
            + f"\n[{omitted_count} characters omitted; the whole output is in {output_path}]\n"
            + output[-tail_chars:]
        )
    else:
        shown_output = output
    body = "\n".join(
        [
            "A command you started with run_in_background.py has exited.",
            "If this arrived while you were in the middle of something else, act on it before you end your turn.",
            f"Command: {shlex.join(command)}",
            f"Exit code: {returncode}",
            f"Output file: {output_path}",
            "",
            "<output>",
            shown_output.rstrip("\n"),
            "</output>",
        ]
    )
    # The summary is one line of the chat's notice, whatever the caller typed.
    summary = f"{' '.join(description.split())} ({describe_exit(returncode)})"
    return wrap_background_task_report(summary, body)


def deliver_report(
    messenger: Callable[[], Sequence[str]],
    run: Callable[[list[str]], int],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> bool:
    """Send the report, retrying a failed send with backoff until it lands, the chat is gone, or
    the retry budget runs out; whether it was delivered. ``messenger`` gives each send's command."""
    started_at = clock()
    interval = DELIVERY_RETRY_INITIAL_SECONDS
    attempt = 0
    while True:
        attempt += 1
        returncode = run(list(messenger()))
        if returncode in (EXIT_DELIVERED, EXIT_DELIVERED_BUT_BLOCKED):
            return True
        if returncode == EXIT_CHAT_GONE:
            _log(f"Delivery attempt {attempt}: the chat no longer exists")
            return False
        if clock() - started_at + interval > DELIVERY_GIVE_UP_AFTER_SECONDS:
            _log(
                f"Delivery attempt {attempt} failed with exit code {returncode}, "
                f"and the {DELIVERY_GIVE_UP_AFTER_SECONDS:.0f}s retry budget is spent"
            )
            return False
        _log(
            f"Delivery attempt {attempt} failed with exit code {returncode}; retrying in {interval:.0f}s"
        )
        sleep(interval)
        interval = min(interval * 2, DELIVERY_RETRY_MAX_INTERVAL_SECONDS)


def move_to_runner_oom_band(oom_score_adj_path: Path) -> None:
    """Lower this process's ``oom_score_adj`` to the runner's band; never raises it.

    Best-effort: a host without the file (macOS) or a refused write leaves the inherited band,
    noted in ``runner.log``.
    """
    try:
        current = int(oom_score_adj_path.read_text())
        if current > RUNNER_OOM_SCORE_ADJ:
            oom_score_adj_path.write_text(f"{RUNNER_OOM_SCORE_ADJ}\n")
    except (OSError, ValueError) as exc:
        _log(f"Kept the inherited OOM band: {exc}")


def is_signal_exit(returncode: int) -> bool:
    return returncode < 0 or returncode in SIGNAL_EXIT_STATUSES


def is_agent_running(agent_id: str, proc_dir: Path = Path("/proc")) -> bool:
    """Whether a process outside this runner's own process group carries the agent's id: the
    test ``mngr stop`` kills by, so a stopped agent has none. The group holds this runner and the
    command it ran, which carries the id without being the agent. The shared tmux server, which
    ``mngr stop`` leaves running though it can carry the id of the agent that forked it, is not
    the agent either. False where ``/proc`` is absent."""
    needle = f"{AGENT_ID_ENV}={agent_id}".encode()
    if not proc_dir.is_dir():
        return False
    own_group = os.getpgrp()
    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if os.getpgid(int(entry.name)) == own_group:
                continue
            environ = (entry / "environ").read_bytes()
        except OSError:
            continue
        if needle not in environ.split(b"\0"):
            continue
        try:
            comm = (entry / "comm").read_text(errors="replace").strip()
        except OSError:
            comm = ""
        if comm != TMUX_SERVER_COMM:
            return True
    return False


def _log(message: str) -> None:
    """One line of ``runner.log`` (the detached process's stderr), stamped so a silent gap is visible."""
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    print(f"{stamp} {message}", file=sys.stderr, flush=True)


def _run_messenger(argv: list[str]) -> int:
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, check=False).returncode
    except FileNotFoundError as exc:
        _log(f"Could not run the messenger: {exc}")
        return 1


def _run_command(
    command: Sequence[str],
    output_path: Path,
    environ: Mapping[str, str],
    is_waiter: bool = False,
    is_appending: bool = False,
) -> int:
    # A waiter inherits the runner's band; any other command starts before the move, so it
    # keeps the caller's.
    if is_waiter:
        move_to_runner_oom_band(OWN_OOM_SCORE_ADJ_PATH)
    with output_path.open("ab" if is_appending else "wb") as output:
        try:
            process: subprocess.Popen[bytes] | None = subprocess.Popen(
                list(command),
                env=dict(environ),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            output.write(f"Could not start the command: {exc}\n".encode())
            process = None
        move_to_runner_oom_band(OWN_OOM_SCORE_ADJ_PATH)
        if process is None:
            return EXIT_COMMAND_NOT_RUNNABLE
        return process.wait()


def run_command_rearming_a_waiter(
    command: Sequence[str],
    output_path: Path,
    environ: Mapping[str, str],
    is_waiter: bool,
    run: Callable[..., int] = _run_command,
    is_caller_running: Callable[[str], bool] = is_agent_running,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run the command; a waiter a signal ended while the caller's agent still runs starts again."""
    returncode = run(command, output_path, environ, is_waiter=is_waiter)
    agent_id = environ.get(AGENT_ID_ENV, "")
    for rearm in range(1, WAITER_MAX_REARMS + 1):
        if not (is_waiter and agent_id and is_signal_exit(returncode)):
            break
        sleep(WAITER_REARM_SETTLE_SECONDS)
        if not is_caller_running(agent_id):
            _log(
                f"The waiter ended with {returncode} and its agent is stopped; not restarting it"
            )
            break
        note = (
            f"[run_in_background.py: a signal ended the command (exit {returncode}) while "
            f"your agent was still running; started it again ({rearm} of {WAITER_MAX_REARMS})]"
        )
        _log(note)
        with output_path.open("ab") as output:
            output.write(f"\n{note}\n".encode())
        returncode = run(
            command, output_path, environ, is_waiter=is_waiter, is_appending=True
        )
    return returncode


def run_and_deliver(
    task_dir: Path,
    description: str,
    chat_id: str,
    command: Sequence[str],
    command_environ: Mapping[str, str],
    is_keeping_host_awake: bool = False,
    is_waiter: bool = False,
) -> int:
    """Run the command to completion here, in ``command_environ``, then send its report to the
    chat; the chat's busy marker for this run goes once the report is delivered or given up on."""
    try:
        return _run_and_deliver(
            task_dir,
            description,
            chat_id,
            command,
            command_environ,
            is_keeping_host_awake,
            is_waiter,
        )
    finally:
        marker_path(
            command_environ, chat_id, run_task_id(task_dir, os.getpid())
        ).unlink(missing_ok=True)


def _run_and_deliver(
    task_dir: Path,
    description: str,
    chat_id: str,
    command: Sequence[str],
    command_environ: Mapping[str, str],
    is_keeping_host_awake: bool,
    is_waiter: bool,
) -> int:
    output_path = task_dir / OUTPUT_FILE_NAME
    _log(f"Running {shlex.join(command)}")
    started_at = time.monotonic()
    command_finished = threading.Event()
    if is_keeping_host_awake:
        threading.Thread(
            target=keep_host_awake,
            args=(command_environ, command_finished),
            daemon=True,
        ).start()
    try:
        returncode = run_command_rearming_a_waiter(
            command, output_path, command_environ, is_waiter
        )
    finally:
        command_finished.set()
    (task_dir / EXIT_CODE_FILE_NAME).write_text(f"{returncode}\n")
    _log(
        f"Command exited with code {returncode} after {time.monotonic() - started_at:.0f}s"
    )

    message_file = task_dir / MESSAGE_FILE_NAME
    message_file.write_text(
        compose_report(
            description=description,
            command=command,
            returncode=returncode,
            output=output_path.read_text(encoding="utf-8", errors="replace"),
            output_path=output_path,
        ),
        encoding="utf-8",
    )
    is_signal_ended = is_signal_exit(returncode)
    if is_signal_ended:
        # A stop ends the command first and the agent moments later: let it finish before reading whether the chat
        # runs.
        time.sleep(WAITER_REARM_SETTLE_SECONDS)
    query = is_stopped_query_argv(script_repo_root(), chat_id)

    def is_held() -> bool:
        if is_chat_running(chat_id):
            return False
        if is_signal_ended:
            return True
        return query is not None and _run_messenger(query) == EXIT_CHAT_STOPPED

    if not hold_while_chat_is_stopped(is_held, sleep=time.sleep, clock=time.monotonic):
        _log(
            f"Gave up delivering the report to chat {chat_id}, which stayed stopped; it is in {message_file}"
        )
        return 1
    if deliver_report(
        lambda: messenger_argv(script_repo_root(), chat_id, message_file),
        run=_run_messenger,
        sleep=time.sleep,
        clock=time.monotonic,
    ):
        _log(f"Delivered the report to chat {chat_id}")
        return 0
    _log(f"Gave up delivering the report to chat {chat_id}; it is in {message_file}")
    return 1


def detached_runner_argv(
    entry_script: Path,
    task_dir: Path,
    description: str,
    chat_id: str,
    agent_id: str,
    command: Sequence[str],
    is_keeping_host_awake: bool,
    is_waiter: bool,
) -> list[str]:
    """The detached runner's command line. oom_priority's ``background_runners`` reads the caller's agent, the
    chat and the description back from it, to count the command as the agent's; a test pins the two together."""
    return [
        sys.executable,
        str(entry_script),
        "--foreground",
        "--task-dir",
        str(task_dir),
        "--chat-id",
        chat_id,
        "--description",
        description,
        *(["--agent-id", agent_id] if agent_id else []),
        *(["--keep-host-awake"] if is_keeping_host_awake else []),
        *(["--waiter"] if is_waiter else []),
        "--",
        *command,
    ]


def _start_detached(
    entry_script: Path,
    task_dir: Path,
    description: str,
    chat_id: str,
    command: Sequence[str],
    environ: Mapping[str, str],
    is_keeping_host_awake: bool,
    is_waiter: bool,
) -> None:
    # A session of its own, and no stdio shared with the caller, so nothing the caller's harness
    # does to the tool call's processes reaches it and nothing waits on it; and no agent id in
    # its environment, so mngr's stop of the caller's agent passes it by.
    agent_id = environ.get(AGENT_ID_ENV, "")
    with (task_dir / RUNNER_LOG_FILE_NAME).open("ab") as runner_log:
        runner = subprocess.Popen(
            detached_runner_argv(
                entry_script,
                task_dir,
                description,
                chat_id,
                agent_id,
                command,
                is_keeping_host_awake,
                is_waiter,
            ),
            env={key: value for key, value in environ.items() if key != AGENT_ID_ENV},
            stdin=subprocess.DEVNULL,
            stdout=runner_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    # Before the caller's tool call returns, so the chat is busy before its agent can end the turn.
    task_id = run_task_id(task_dir, runner.pid)
    path = marker_path(environ, chat_id, task_id)
    try:
        remove_dead_runner_markers(path.parent)
        write_marker(
            path,
            task_id,
            description,
            command,
            runner.pid,
        )
    except OSError as exc:
        print(
            f"run_in_background.py: could not mark the chat as waiting on this run ({exc}); "
            "the report still arrives, but the chat may show as done until it does.",
            file=sys.stderr,
        )


def _new_task_dir() -> Path:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return TASKS_DIR / f"{stamp}-{secrets.token_hex(3)}"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        usage="run_in_background.py --description TEXT [options] -- COMMAND [ARGS...]",
        description="Run a command in the background; when it exits, its exit code and output "
        "arrive in your chat as a message, which starts your next turn.",
    )
    parser.add_argument(
        "--description",
        required=True,
        help="What the command is for, in a few plain words; the chat shows it to the user.",
    )
    parser.add_argument(
        "--chat-id",
        default=None,
        help="The chat to deliver the result to, and to show as waiting on it meanwhile (default: your "
        "own, $MINDS_CHAT_ID or $MNGR_AGENT_ID).",
    )
    parser.add_argument(
        "--task-dir",
        default=None,
        help="Keep the run's files here instead of a new directory under data/.tasks/run-in-background/.",
    )
    parser.add_argument(
        "--keep-host-awake",
        action="store_true",
        help="Touch your agent activity file every minute while the command runs, so mngr's idle "
        "mode does not stop the host under it. Matters only where idle mode is on; a command that "
        "is itself an mngr agent needs no flag.",
    )
    parser.add_argument(
        "--waiter",
        action="store_true",
        help="The command only waits (on a worker, an approval, a sync) and is safe to start over: "
        "run it in the runner's OOM band instead of yours, and start it again if a signal ends it "
        "while your agent is still running.",
    )
    parser.add_argument(
        "--foreground",
        action="store_true",
        help="Run the command in this process and deliver its result when it exits, instead of "
        "detaching (what the detached copy runs).",
    )
    parser.add_argument(
        "--agent-id",
        default=None,
        help="Give the command this $MNGR_AGENT_ID (what the detached copy is passed, having "
        "dropped the caller's from its own environment).",
    )
    return parser


def main(
    entry_script: Path,
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Run the CLI; ``entry_script`` is the script that started it, which the detached
    runner re-executes (it lives at a different place in each copy of this module)."""
    parser = _build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--" not in raw_argv:
        # Let --help, and a missing --description, answer for themselves first.
        parser.parse_known_args(raw_argv)
        parser.error("put the command after a `--`")
    separator_index = raw_argv.index("--")
    args = parser.parse_args(raw_argv[:separator_index])
    command = raw_argv[separator_index + 1 :]
    if not command:
        parser.error("no command after `--`")

    resolved_environ = os.environ if environ is None else environ
    chat_id = args.chat_id or own_chat_id(resolved_environ)
    if not chat_id:
        print(
            "run_in_background.py: neither MINDS_CHAT_ID nor MNGR_AGENT_ID is set, so there is no "
            "chat to deliver the result to. Run it as an agent, or name one with --chat-id.",
            file=sys.stderr,
        )
        return EXIT_USAGE

    task_dir = Path(args.task_dir) if args.task_dir else _new_task_dir()
    task_dir.mkdir(parents=True, exist_ok=True)
    # A reused directory's exit code belongs to the previous command, not this one.
    (task_dir / EXIT_CODE_FILE_NAME).unlink(missing_ok=True)
    if args.foreground:
        command_environ = dict(resolved_environ)
        if args.agent_id:
            command_environ[AGENT_ID_ENV] = args.agent_id
        return run_and_deliver(
            task_dir,
            args.description,
            chat_id,
            command,
            command_environ,
            args.keep_host_awake,
            args.waiter,
        )
    _start_detached(
        entry_script,
        task_dir,
        args.description,
        chat_id,
        command,
        resolved_environ,
        args.keep_host_awake,
        args.waiter,
    )
    print(
        f"Started in the background as task {task_dir.name}. When the command exits, its exit "
        "code and output arrive in this chat as a message, and that message starts your next "
        "turn: nothing needs to wait on it."
    )
    print(f"Output: {task_dir / OUTPUT_FILE_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(__file__).resolve()))

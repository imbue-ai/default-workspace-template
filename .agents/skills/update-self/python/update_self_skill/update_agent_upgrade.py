"""``mngr upgrade`` with the mngr on PATH: rewriting the stopped local agents' mngr-generated files, leaving them
stopped, and asking which agents' files it would rewrite."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from update_self_skill.update_chat_pause import (
    STATE_STOPPED,
    AgentListingError,
    CommandRunner,
    list_agents,
)
from update_self_skill.update_runtime import Runner

# The template's update settings, such as ``upgrade_agents = false``.
UPDATES_CONFIG_PATH = Path("system/config/updates.toml")
UPGRADE_AGENTS_KEY = "upgrade_agents"

# A run's deadline grows with the agents it covers, so a workspace with many stopped agents on
# a loaded host is not cut off partway through them.
MNGR_UPGRADE_TIMEOUT_SECONDS = 60.0
MNGR_UPGRADE_TIMEOUT_SECONDS_PER_AGENT = 15.0
# `mngr upgrade` skipped an agent and none failed.
_MNGR_UPGRADE_EXIT_SKIPPED = 9
_LEAVE_STOPPED_PLAN = "LEAVE_STOPPED"
# What `mngr upgrade` reads as the agent running it, which it then skips.
_CALLER_AGENT_ID_ENV = "MNGR_AGENT_ID"
# A command `mngr upgrade` suggests, such as ``; re-create it with `mngr create a --reuse --update` `` or `` (--force interrupts it)``.
_COMMAND_HINT_PATTERN = re.compile(
    r"; re-create it with `[^`]*`| \((?:--force|`mngr )[^)]*\)"
)
_LINE_PREFIX = "agent upgrade:"


def is_agent_upgrade_on(repo_root: Path) -> bool:
    """Whether ``repo_root``'s ``UPDATES_CONFIG_PATH`` leaves the agent upgrade on, as it is unless set to false."""
    path = repo_root / UPDATES_CONFIG_PATH
    try:
        settings = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        _say(
            f"warning: {_LINE_PREFIX} could not read {path} ({exc}); leaving the agent upgrade on"
        )
        return True
    is_on = settings.get(UPGRADE_AGENTS_KEY, True)
    if not isinstance(is_on, bool):
        _say(
            f"warning: {_LINE_PREFIX} {UPGRADE_AGENTS_KEY} in {path} is neither true nor false; "
            "leaving the agent upgrade on"
        )
        return True
    return is_on


def upgrade_stopped_agents(runner: Runner, repo_root: Path) -> None:
    """Run ``mngr upgrade`` on each local agent ``mngr list`` shows stopped, but a recurrence's archived agent,
    relaying one line per outcome on stderr. Never raises."""
    try:
        agents = list_agents(_command_runner(runner, repo_root))
    except AgentListingError as exc:
        _say(f"warning: {_LINE_PREFIX} could not list the agents: {exc}")
        return
    stopped_ids = [
        agent.id
        for agent in agents
        if agent.state == STATE_STOPPED and not agent.is_archived_recurrence_agent
    ]
    if not stopped_ids:
        _say(f"{_LINE_PREFIX} no stopped agents")
        return
    argv = [
        "mngr",
        "upgrade",
        *stopped_ids,
        "--on-error",
        "continue",
        "--format",
        "jsonl",
    ]
    _run_upgrade(runner, repo_root, argv, len(stopped_ids), None, _relay_outcomes)


def out_of_date_agent_ids(
    runner: Runner,
    repo_root: Path,
    agent_ids: Sequence[str],
    environ: Mapping[str, str],
) -> set[str]:
    """The ones of ``agent_ids``, busy or not, whose mngr-generated files ``mngr upgrade --dry-run`` would rewrite; never raises."""
    if not agent_ids:
        return set()
    argv = [
        "mngr",
        "upgrade",
        *agent_ids,
        "--dry-run",
        "--force",
        "--on-error",
        "continue",
        "--format",
        "jsonl",
    ]
    env = {key: value for key, value in environ.items() if key != _CALLER_AGENT_ID_ENV}
    out_of_date: set[str] = set()
    _run_upgrade(
        runner,
        repo_root,
        argv,
        len(agent_ids),
        env,
        lambda stdout: _read_dry_run(stdout, out_of_date),
    )
    return out_of_date


def _run_upgrade(
    runner: Runner,
    repo_root: Path,
    argv: Sequence[str],
    agent_count: int,
    env: Mapping[str, str] | None,
    relay: Callable[[str], bool],
) -> None:
    """Run ``argv`` (a ``mngr upgrade --format jsonl``) and ``relay`` its output, which says whether it warned;
    a run that failed with no warning of its own, or did not finish, gets one."""
    timeout = upgrade_timeout_seconds(agent_count)
    try:
        completed = _run(runner, repo_root, argv, timeout, env)
    except subprocess.TimeoutExpired as exc:
        relay(_decoded(exc.stdout))
        _say(
            f"warning: {_LINE_PREFIX} mngr upgrade did not finish within {timeout:g} s"
        )
        return
    except OSError as exc:
        _say(f"warning: {_LINE_PREFIX} mngr upgrade could not run ({exc})")
        return
    has_warned = relay(completed.stdout or "")
    if completed.returncode not in (0, _MNGR_UPGRADE_EXIT_SKIPPED) and not has_warned:
        stderr_tail = _without_hints((completed.stderr or "").strip()[-500:])
        _say(
            f"warning: {_LINE_PREFIX} mngr upgrade exited {completed.returncode}"
            + (f": {stderr_tail}" if stderr_tail else "")
        )


def upgrade_timeout_seconds(agent_count: int) -> float:
    """How long one ``mngr upgrade`` covering ``agent_count`` agents may run."""
    return (
        MNGR_UPGRADE_TIMEOUT_SECONDS
        + MNGR_UPGRADE_TIMEOUT_SECONDS_PER_AGENT * agent_count
    )


def _relay_outcomes(stdout: str) -> bool:
    """Relay each outcome ``mngr upgrade --format jsonl`` printed; whether any line was a warning."""
    events, has_warned = _events(stdout)
    for event in events:
        name = event.get("agent_name")
        match event.get("event"):
            case "agent_upgraded" if event.get("plan") == _LEAVE_STOPPED_PLAN:
                _say(f"{_LINE_PREFIX} upgraded {name} (stopped)")
            case "agent_upgraded":
                _say(
                    f"{_LINE_PREFIX} upgraded {name} (restarted: it started after the listing)"
                )
            case "agent_current":
                _say(f"{_LINE_PREFIX} current {name}")
            case "agent_skipped":
                _say(
                    f"{_LINE_PREFIX} skipped {name}: {_without_hints(str(event.get('detail')))}"
                )
            case "agent_failed":
                _say(
                    f"warning: {_LINE_PREFIX} failed {name}: {str(event.get('step')).lower()} "
                    f"({event.get('error_message')})"
                )
                has_warned = True
            case "error":
                _say(f"warning: {_LINE_PREFIX} {event.get('message')}")
                has_warned = True
            case _:
                pass
    return has_warned


def _read_dry_run(stdout: str, out_of_date: set[str]) -> bool:
    """Add to ``out_of_date`` each agent a ``mngr upgrade --dry-run`` would rewrite, relaying each it could not
    judge; whether any line was a warning."""
    events, has_warned = _events(stdout)
    for event in events:
        name = event.get("agent_name")
        match event.get("event"):
            case "agent_upgraded":
                out_of_date.add(str(event.get("agent_id")))
            case "agent_skipped":
                _say(
                    f"{_LINE_PREFIX} skipped {name}: {_without_hints(str(event.get('detail')))}"
                )
            case "agent_failed":
                _say(
                    f"warning: {_LINE_PREFIX} could not check {name}: {str(event.get('step')).lower()} "
                    f"({event.get('error_message')})"
                )
                has_warned = True
            case "error":
                _say(f"warning: {_LINE_PREFIX} {event.get('message')}")
                has_warned = True
            case _:
                pass
    return has_warned


def _events(stdout: str) -> tuple[list[dict[str, object]], bool]:
    """The JSON objects of a ``--format jsonl`` run's stdout, each other line relayed as a warning; whether
    there was one."""
    events: list[dict[str, object]] = []
    has_warned = False
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if isinstance(event, dict):
            events.append(event)
        else:
            _say(f"warning: {_LINE_PREFIX} {line}")
            has_warned = True
    return events, has_warned


def _command_runner(runner: Runner, repo_root: Path) -> CommandRunner:
    """``runner`` as a ``CommandRunner`` from ``repo_root``; a command that could not run or finish reads as exit 1."""

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            return _run(runner, repo_root, argv, timeout, None)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return subprocess.CompletedProcess(list(argv), 1, "", str(exc))

    return run


def _run(
    runner: Runner,
    repo_root: Path,
    argv: Sequence[str],
    timeout: float,
    env: Mapping[str, str] | None,
) -> subprocess.CompletedProcess[str]:
    """``argv`` run from ``repo_root`` with its output captured, in ``env`` when given, else this process's."""
    env_kwargs = {} if env is None else {"env": dict(env)}
    return runner.run(
        list(argv),
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        **env_kwargs,
    )


def _decoded(output: bytes | str | None) -> str:
    """Captured output as text; a timed-out run leaves it undecoded."""
    if isinstance(output, bytes):
        return output.decode(errors="replace")
    return output or ""


def _without_hints(text: str) -> str:
    return _COMMAND_HINT_PATTERN.sub("", text)


def _say(line: str) -> None:
    sys.stderr.write(f"{line}\n")

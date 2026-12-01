"""Rewriting the stopped local agents' mngr-generated files with the mngr on PATH (``mngr upgrade``), leaving them stopped."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Sequence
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

MNGR_UPGRADE_TIMEOUT_SECONDS = 60.0
# `mngr upgrade` skipped an agent and none failed.
_MNGR_UPGRADE_EXIT_SKIPPED = 9
_LEAVE_STOPPED_PLAN = "LEAVE_STOPPED"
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
            f"warning: {_LINE_PREFIX} could not read {path} ({exc}); upgrading the stopped agents"
        )
        return True
    is_on = settings.get(UPGRADE_AGENTS_KEY, True)
    if not isinstance(is_on, bool):
        _say(
            f"warning: {_LINE_PREFIX} {UPGRADE_AGENTS_KEY} in {path} is neither true nor false; "
            "upgrading the stopped agents"
        )
        return True
    return is_on


def upgrade_stopped_agents(runner: Runner, repo_root: Path) -> None:
    """Run ``mngr upgrade`` on each local agent ``mngr list`` shows stopped, relaying one line per outcome on stderr. Never raises."""
    try:
        agents = list_agents(_command_runner(runner, repo_root))
    except AgentListingError as exc:
        _say(f"warning: {_LINE_PREFIX} could not list the agents: {exc}")
        return
    stopped_ids = [agent.id for agent in agents if agent.state == STATE_STOPPED]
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
    try:
        completed = _run(runner, repo_root, argv, MNGR_UPGRADE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        _relay_outcomes(_decoded(exc.stdout))
        _say(
            f"warning: {_LINE_PREFIX} mngr upgrade did not finish within {MNGR_UPGRADE_TIMEOUT_SECONDS:g} s"
        )
        return
    except OSError as exc:
        _say(f"warning: {_LINE_PREFIX} mngr upgrade could not run ({exc})")
        return
    has_warned = _relay_outcomes(completed.stdout or "")
    if completed.returncode not in (0, _MNGR_UPGRADE_EXIT_SKIPPED) and not has_warned:
        stderr_tail = _without_hints((completed.stderr or "").strip()[-500:])
        _say(
            f"warning: {_LINE_PREFIX} mngr upgrade exited {completed.returncode}"
            + (f": {stderr_tail}" if stderr_tail else "")
        )


def _relay_outcomes(stdout: str) -> bool:
    """Relay each outcome ``mngr upgrade --format jsonl`` printed; whether any line was a warning."""
    has_warned = False
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if not isinstance(event, dict):
            _say(f"warning: {_LINE_PREFIX} {line}")
            has_warned = True
            continue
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


def _command_runner(runner: Runner, repo_root: Path) -> CommandRunner:
    """``runner`` as a ``CommandRunner`` from ``repo_root``; a command that could not run or finish reads as exit 1."""

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            return _run(runner, repo_root, argv, timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return subprocess.CompletedProcess(list(argv), 1, "", str(exc))

    return run


def _run(
    runner: Runner, repo_root: Path, argv: Sequence[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    return runner.run(
        list(argv),
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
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

import json
import os
import shutil
import signal
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Final
from uuid import uuid4

import pytest

from imbue.chat.agent_discovery import start_agent
from imbue.chat.agent_discovery import start_agent_for_send
from imbue.chat.testing import environment_without_own_agent_identity
from imbue.chat.testing import make_git_project
from imbue.chat.testing import prepare_isolated_mngr_host_dir
from imbue.chat.testing import private_tmux_server
from imbue.mngr.utils.polling import poll_until

_AGENT_COMMAND: Final[tuple[str, ...]] = ("sleep", "846213")
_LIVE_STATES: Final[frozenset[str]] = frozenset({"RUNNING", "WAITING"})


def _run_mngr(project_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["mngr", *args],
        cwd=project_dir,
        env=environment_without_own_agent_identity(),
        capture_output=True,
        text=True,
        timeout=180,
    )


def _agent_state(project_dir: Path, agent_name: str) -> str:
    listing = _run_mngr(project_dir, "list", "--provider", "local", "--format", "json")
    assert listing.returncode == 0, f"mngr list failed:\n{listing.stdout}\n{listing.stderr}"
    (agent,) = [agent for agent in json.loads(listing.stdout)["agents"] if agent["name"] == agent_name]
    return agent["state"]


def _wait_for_agent_state(project_dir: Path, agent_name: str, is_wanted: Callable[[str], bool]) -> str:
    """Poll the agent's published state until ``is_wanted`` accepts it; return the last state read either way."""
    states_read: list[str] = []

    def _is_wanted_state_read() -> bool:
        states_read.append(_agent_state(project_dir, agent_name))
        return is_wanted(states_read[-1])

    poll_until(_is_wanted_state_read, timeout=60)
    return states_read[-1]


def _kill_the_agent_command() -> None:
    """Send SIGTERM to the agent's own process, as a memory shed does, leaving its tmux session up."""
    listing = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    (pid,) = [int(line.split()[0]) for line in listing.splitlines() if line.strip().endswith(" ".join(_AGENT_COMMAND))]
    os.kill(pid, signal.SIGTERM)


@pytest.mark.timeout(300)
def test_a_send_relaunches_an_agent_whose_process_exited_where_the_terminal_start_leaves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent whose process exited in its session (DONE) comes back when a message is sent to it.

    The terminal's start is additive and leaves the exited agent as it is, so only the send's start
    revives it; before the send's own start existed, a codex chat in this state answered every send 503.
    """
    for binary in ("mngr", "tmux", "git"):
        if shutil.which(binary) is None:
            pytest.skip(f"{binary} not on PATH")
    prepare_isolated_mngr_host_dir(Path(os.environ["MNGR_HOST_DIR"]))
    project_dir = tmp_path / "project"
    make_git_project(project_dir)
    # The in-process starts load mngr's config from the cwd and act as no agent of their own.
    monkeypatch.chdir(project_dir)
    for name in [name for name in os.environ if name.startswith("MNGR_AGENT_")]:
        monkeypatch.delenv(name)
    agent_name = f"exited-{uuid4().hex[:8]}"

    with private_tmux_server(monkeypatch):
        created = _run_mngr(
            project_dir,
            "create",
            agent_name,
            "--type",
            "command",
            "--no-connect",
            "--transfer",
            "none",
            "--yes",
            "--",
            *_AGENT_COMMAND,
        )
        try:
            assert created.returncode == 0, f"mngr create failed:\n{created.stdout}\n{created.stderr}"
            state_after_create = _wait_for_agent_state(project_dir, agent_name, lambda state: state in _LIVE_STATES)
            assert state_after_create in _LIVE_STATES, state_after_create
            _kill_the_agent_command()
            state_after_kill = _wait_for_agent_state(project_dir, agent_name, lambda state: state == "DONE")
            assert state_after_kill == "DONE", state_after_kill

            start_agent(agent_name)
            state_after_terminal_start = _agent_state(project_dir, agent_name)
            start_agent_for_send(agent_name)
            state_after_send_start = _agent_state(project_dir, agent_name)
        finally:
            _run_mngr(project_dir, "destroy", agent_name, "--force")

    assert state_after_terminal_start == "DONE"
    assert state_after_send_start in _LIVE_STATES

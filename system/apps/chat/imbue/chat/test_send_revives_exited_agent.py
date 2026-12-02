import os
import signal
import subprocess
from pathlib import Path
from typing import Final
from uuid import uuid4

import pytest

from imbue.chat.agent_discovery import start_agent
from imbue.chat.agent_discovery import start_agent_for_send
from imbue.chat.testing import make_git_project
from imbue.chat.testing import prepare_isolated_mngr_host_dir
from imbue.chat.testing import published_agent_state
from imbue.chat.testing import run_mngr_in
from imbue.chat.testing import skip_unless_mngr_agent_can_start
from imbue.chat.testing import wait_for_published_agent_state

_AGENT_COMMAND: Final[tuple[str, ...]] = ("sleep", "846213")
_LIVE_STATES: Final[frozenset[str]] = frozenset({"RUNNING", "WAITING"})


def _kill_the_agent_command() -> None:
    """Send SIGTERM to the agent's own process, as a memory shed does, leaving its tmux session up."""
    listing = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    (pid,) = [int(line.split()[0]) for line in listing.splitlines() if line.strip().endswith(" ".join(_AGENT_COMMAND))]
    os.kill(pid, signal.SIGTERM)


@pytest.mark.timeout(300)
def test_a_send_relaunches_an_agent_whose_process_exited_where_the_terminal_start_leaves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_tmux: None
) -> None:
    """An agent whose process exited in its session (DONE) comes back when a message is sent to it.

    The terminal's start is additive and leaves the exited agent as it is, so only the send's start revives it.
    """
    skip_unless_mngr_agent_can_start()
    prepare_isolated_mngr_host_dir(Path(os.environ["MNGR_HOST_DIR"]))
    project_dir = tmp_path / "project"
    make_git_project(project_dir)
    # The in-process starts load mngr's config from the cwd and act as no agent of their own.
    monkeypatch.chdir(project_dir)
    for name in [name for name in os.environ if name.startswith("MNGR_AGENT_")]:
        monkeypatch.delenv(name)
    agent_name = f"exited-{uuid4().hex}"

    created = run_mngr_in(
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
        state_after_create = wait_for_published_agent_state(
            project_dir, agent_name, lambda state: state in _LIVE_STATES
        )
        assert state_after_create in _LIVE_STATES, state_after_create
        _kill_the_agent_command()
        state_after_kill = wait_for_published_agent_state(project_dir, agent_name, lambda state: state == "DONE")
        assert state_after_kill == "DONE", state_after_kill

        start_agent(agent_name)
        state_after_terminal_start = published_agent_state(project_dir, agent_name)
        start_agent_for_send(agent_name)
        state_after_send_start = wait_for_published_agent_state(
            project_dir, agent_name, lambda state: state in _LIVE_STATES
        )
    finally:
        run_mngr_in(project_dir, "destroy", agent_name, "--force")

    assert state_after_terminal_start == "DONE"
    assert state_after_send_start in _LIVE_STATES

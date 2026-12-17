"""A real codex chat whose daemon a memory shed killed gets the next message through the chat app.

``mngr create`` starts the pinned ``codex`` (its ``app-server`` daemon and its ``--remote`` TUI) in an isolated host
dir on a private tmux server. Killing the daemon the way earlyoom does leaves an agent mngr reads as DONE, whose
chat used to answer every send 503 because nothing relaunched it. Here the send goes through the chat app's own
message route, whose revive relaunches the agent and retries the codex send while the new daemon comes up. Only
the model is a stand-in: codex's model provider is a loopback ``StandInOpenAiResponsesApi``, so no credential or
network is needed.
"""

import os
import signal
import subprocess
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

import pytest

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_manager import AgentManager
from imbue.chat.server import create_application
from imbue.chat.testing import STAND_IN_CODEX_API_KEY_ENV_VAR
from imbue.chat.testing import build_test_state
from imbue.chat.testing import seed_agent_state
from imbue.chat.testing import stand_in_real_codex_agent
from imbue.chat.testing import wait_for_published_agent_state
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_codex.codex_config import get_codex_app_server_socket_path
from imbue.mngr_codex.codex_config import get_codex_home

pytestmark = [pytest.mark.real_codex]

_STAND_IN_API_KEY: Final[str] = "sk-stand-in-codex-revive"
_REPLY_TEXT: Final[str] = "pong"


def _codex_pids_whose_command_line_contains(*fragments: str) -> list[int]:
    """The pids of the ``codex`` processes whose command line contains every one of ``fragments``.

    Only processes whose executable is codex count: the agent's launch shells carry the daemon's command text in
    their own command lines, and an npm install runs codex's native binary under a node wrapper.
    """
    # -ww: pytest imports readline, which exports COLUMNS=80 when there is no terminal, and ps cuts each line to
    # that width -- before the daemon's --listen argument, behind its long native-binary path.
    listing = subprocess.run(["ps", "-ww", "-eo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    pids: list[int] = []
    for line in listing.splitlines():
        pid_text, _, command_line = line.strip().partition(" ")
        executable = command_line.split(" ", 1)[0]
        if Path(executable).name == "codex" and all(fragment in command_line for fragment in fragments):
            pids.append(int(pid_text))
    return pids


def _kill_the_daemon(agent: AgentInfo) -> None:
    """Send SIGTERM to the agent's ``codex app-server``, as a memory shed does."""
    socket_url = f"unix://{get_codex_app_server_socket_path(get_codex_home(agent.agent_state_dir))}"
    (daemon_pid,) = _codex_pids_whose_command_line_contains("app-server", f"--listen {socket_url}")
    os.kill(daemon_pid, signal.SIGTERM)


def _turns_carrying(requests: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    return [request for request in requests if text in str(request["body"].get("input"))]


@pytest.mark.timeout(600, func_only=False)
def test_a_message_sent_to_a_codex_chat_whose_daemon_was_shed_relaunches_it_and_reaches_the_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_dir = tmp_path / "project"
    message = f"revive-probe-{uuid4().hex}"
    with stand_in_real_codex_agent(
        project_dir,
        tmp_path / "mngr.log",
        f"codex-revive-{uuid4().hex}",
        lambda _body: _REPLY_TEXT,
        _STAND_IN_API_KEY,
        monkeypatch,
    ) as (api, agent):
        # The send's in-process start loads mngr's config from the cwd and acts as no agent of its own.
        monkeypatch.chdir(project_dir)
        for name in [name for name in os.environ if name.startswith("MNGR_AGENT_")]:
            monkeypatch.delenv(name)
        _kill_the_daemon(agent)
        state_after_shed = wait_for_published_agent_state(project_dir, agent.name, lambda state: state == "DONE")
        assert state_after_shed == "DONE", state_after_shed

        manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
        seed_agent_state(
            manager, agent.id, name=agent.name, state=state_after_shed, labels=agent.labels, harness=agent.harness
        )
        manager._ensure_activity_tracking(agent.id)
        manager.note_agent_list_known()
        state = build_test_state(agent_manager=manager)
        try:
            response = (
                create_application(state)
                .test_client()
                .post(f"/api/chats/{agent.id}/message", json={"message": message, "message_id": uuid4().hex})
            )
            assert response.status_code == 200, response.get_json()
            assert response.get_json()["status"] == "ok"
            wait_for(
                lambda: bool(_turns_carrying(api.response_requests(), message)),
                timeout=120.0,
                error_message=f"the relaunched codex never sent the stand-in a turn carrying {message!r}",
            )
        finally:
            state.shutdown()

    (turn, *_) = _turns_carrying(api.response_requests(), message)
    assert turn["authorization"] == f"Bearer {_STAND_IN_API_KEY}", (
        f"codex did not send the key {STAND_IN_CODEX_API_KEY_ENV_VAR} holds"
    )

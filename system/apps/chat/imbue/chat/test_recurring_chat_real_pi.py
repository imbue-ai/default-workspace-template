"""Two recurrences of a recurring chat in a row, each one's agent a real pi that mngr creates, the second opened by a
skill command as a routine's run is.

An account on the ``api-key`` lane runs on pi, so the chat app's own route creates and replaces pi agents through a
real ``mngr`` on a private tmux server, under an isolated host dir. Only the model is a stand-in: pi's Anthropic
provider is pointed at a ``StandInAnthropicApi`` by the ``models.json`` provisioning writes into the agent's pi
config dir, and the account's key is the stand-in's.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

import httpx
import pytest
import tomlkit
from pydantic import Field

from imbue.chat.accounts import commit_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.agent_discovery import discover_agents
from imbue.chat.agent_manager import AgentManager
from imbue.chat.create_defaults import LOCAL_SETTINGS_FILENAME
from imbue.chat.harnesses.pi_coding.model import PI_CONFIG_DIR_RELPATH
from imbue.chat.server import create_application
from imbue.chat.testing import MADE_UP_WORD_FIRST_ASK
from imbue.chat.testing import MADE_UP_WORD_SECOND_ASK
from imbue.chat.testing import MadeUpWordModel
from imbue.chat.testing import ServedApp
from imbue.chat.testing import StandInAnthropicApi
from imbue.chat.testing import StandInToolUse
from imbue.chat.testing import build_test_state
from imbue.chat.testing import destroy_every_listed_agent
from imbue.chat.testing import make_workspace_checkout
from imbue.chat.testing import prepare_isolated_mngr_host_dir
from imbue.chat.testing import private_tmux_server
from imbue.chat.testing import serve_app
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr.utils.polling import wait_for

pytestmark = [pytest.mark.real_pi]

_REPO_ROOT: Final[Path] = Path(__file__).parents[5]
_STAND_IN_API_KEY: Final[str] = "sk-ant-api03-stand-in-recurring-chat-on-pi"
_KEY: Final[str] = "routine:recurrence-probe-on-pi"
_CALL_TIMEOUT_SECONDS: Final[float] = 400.0
_TURN_TIMEOUT_SECONDS: Final[float] = 120.0
# The repo's pi agent settings a test's agent cannot take: the launch wrapper is a script of the workspace's checkout,
# and the shared npm dir is the image's.
_WORKSPACE_ONLY_PI_SETTINGS: Final[frozenset[str]] = frozenset({"command", "share_home_npm_dir"})


class _CommandFirstWordModel(FrozenModel):
    """``MadeUpWordModel``'s answers, each turn running a two-second command first. mngr reads a send to pi as taken
    once it sees pi's ``active`` marker, which it polls for, and the stand-in answers within milliseconds, so a turn
    of text alone could start and end between two polls."""

    word: str = Field(description="The made-up word the first recurrence is given")

    def __call__(self, body: dict[str, Any]) -> str | StandInToolUse:
        # For a model that takes its effort mid-conversation, pi ends the messages with a `system` one holding it.
        messages = [message for message in body.get("messages") or [] if message.get("role") != "system"] or [{}]
        last_content = messages[-1].get("content")
        if isinstance(last_content, list) and any(block.get("type") == "tool_result" for block in last_content):
            return MadeUpWordModel(self.word)(body)
        return StandInToolUse(tool_use_id=f"toolu_{uuid4().hex}", name="bash", arguments={"command": "sleep 2"})


def _skip_unless_real_pi_agent_can_start() -> None:
    """Skip unless mngr can start the ``pi`` on PATH, and it is the version ``.mngr/settings.toml`` pins: the chat app
    reads pi's model catalog from the layout of the pinned release (``harnesses/pi_coding/model.py``)."""
    for binary in ("pi", "node", "mngr", "tmux", "git"):
        if shutil.which(binary) is None:
            pytest.skip(f"{binary} not on PATH")
    installed = subprocess.run(["pi", "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    pinned = tomllib.loads((_REPO_ROOT / ".mngr" / "settings.toml").read_text())["agent_types"]["pi-coding"]["version"]
    if installed != pinned:
        pytest.skip(f"pi on PATH is {installed!r}, not the pinned {pinned!r}; this test asserts the pin")


def _write_pi_project_config(config_dir: Path, api: StandInAnthropicApi) -> None:
    """The project config a real mngr reads here: the repo's ``chat`` create template and its pi agent settings but
    for the ones only a workspace can take, with a provisioning step that points pi's Anthropic provider at ``api``.

    Both layers opt into pytest, the local one before the account store writes the workspace's create defaults to
    it: mngr refuses any config a test did not write for testing, and the writer keeps the key.
    """
    committed = tomllib.loads((_REPO_ROOT / ".mngr" / "settings.toml").read_text())
    pi_settings = {
        key: value
        for key, value in committed["agent_types"]["pi-coding"].items()
        if key not in _WORKSPACE_ONLY_PI_SETTINGS
    }
    models = json.dumps({"providers": {"anthropic": {"baseUrl": api.base_url}}})
    pi_config_dir = f'"$MNGR_AGENT_STATE_DIR/{PI_CONFIG_DIR_RELPATH}"'
    pi_settings["extra_provision_command__extend"] = [
        f"mkdir -p {pi_config_dir} && printf '%s' '{models}' > {pi_config_dir}/models.json"
    ]
    document = tomlkit.document()
    document["is_allowed_in_pytest"] = True
    document["agent_types"] = {"pi-coding": pi_settings}
    document["create_templates"] = {"chat": committed["create_templates"]["chat"]}
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "settings.toml").write_text(tomlkit.dumps(document))
    (config_dir / LOCAL_SETTINGS_FILENAME).write_text("is_allowed_in_pytest = true\n")


@contextmanager
def _chat_app_on_real_mngr_with_pi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: _CommandFirstWordModel
) -> Generator[ServedApp, None, None]:
    """The chat app over a real mngr whose pi agents talk to the stand-in, with one signed-in account, on the
    ``api-key`` lane with an Anthropic key, to create on.

    Every agent the chat app made is destroyed on the way out, and the private tmux server's sessions are killed.
    """
    _skip_unless_real_pi_agent_can_start()
    work_dir = tmp_path / "work"
    # pi reads the ``chat`` template's output style from the checkout's own ``.agents/output-styles``.
    output_style = ".agents/output-styles/engineering-subordinate.md"
    make_workspace_checkout(work_dir, ((output_style, (_REPO_ROOT / output_style).read_text()),))
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))
    with StandInAnthropicApi(reply_for=model) as api, private_tmux_server(monkeypatch):
        host_dir = Path(os.environ["MNGR_HOST_DIR"])
        prepare_isolated_mngr_host_dir(host_dir)
        _write_pi_project_config(Path(os.environ["MNGR_PROJECT_CONFIG_DIR"]), api)
        assert discover_agents() == [], "the isolated mngr host lists agents before the test created any"
        account_id, account_path = mint_account_dir()
        (account_path / "auth.json").write_text(
            json.dumps({"anthropic": {"type": "api_key", "key": _STAND_IN_API_KEY}}, indent=2) + "\n"
        )
        commit_account(account_id, "api-key", "Anthropic")
        manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
        state = build_test_state(agent_manager=manager)
        try:
            with serve_app(create_application(state)) as served:
                manager.start()
                yield served
        finally:
            state.shutdown()
            destroy_every_listed_agent()


def _new_recurrence(served: ServedApp, opening_message: str) -> dict[str, Any]:
    response = httpx.post(
        f"{served.http_url}/api/recurring-chats/{_KEY}/recurrences",
        json={
            "recipe": {"title": "Recurrence probe on pi", "template": "chat", "labels": {}},
            "opening_message": opening_message,
            "request_id": uuid4().hex,
        },
        timeout=_CALL_TIMEOUT_SECONDS,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _events(served: ServedApp, chat_id: str) -> list[dict[str, Any]]:
    response = httpx.get(f"{served.http_url}/api/chats/{chat_id}/events?limit=1000", timeout=30)
    assert response.status_code == 200, response.text
    return response.json()["events"]


def _chat_status(served: ServedApp, chat_id: str) -> str | None:
    chats = httpx.get(f"{served.http_url}/api/chats", timeout=30).json()["chats"]
    return next((chat["status"] for chat in chats if chat["chat_id"] == chat_id), None)


def _assistant_texts(events: list[dict[str, Any]], agent_id: str) -> list[str]:
    return [
        event["text"] for event in events if event["type"] == "assistant_message" and event.get("agent_id") == agent_id
    ]


def _wait_for_answer_and_idle(served: ServedApp, chat_id: str, agent_id: str) -> None:
    wait_for(
        lambda: bool(_assistant_texts(_events(served, chat_id), agent_id)),
        timeout=_TURN_TIMEOUT_SECONDS,
        poll_interval=1.0,
        error_message=f"agent {agent_id} never answered its opening message",
    )
    wait_for(
        lambda: _chat_status(served, chat_id) == "idle",
        timeout=_TURN_TIMEOUT_SECONDS,
        poll_interval=1.0,
        error_message=f"chat {chat_id} never read as idle after agent {agent_id}'s turn",
    )


@pytest.mark.timeout(1200, func_only=False)
def test_a_plain_opening_and_then_a_skill_command_opening_each_start_a_recurrence_on_pi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first call's opening rides mngr's create, the second's the chat app's send; pi records each as the
    person's turn holding the text as sent, a leading skill command and its blank line included, so each agent is
    read as having taken its opening, and the second recurrence begins at its opening turn."""
    word = f"zorblat{uuid4().hex}"
    skill_opening = (
        f"/word-probe\n\n{MADE_UP_WORD_SECOND_ASK}\nAnswer with the word alone, or say that you were given none."
    )
    with _chat_app_on_real_mngr_with_pi(tmp_path, monkeypatch, _CommandFirstWordModel(word=word)) as served:
        first = _new_recurrence(served, f"{MADE_UP_WORD_FIRST_ASK}: {word}. Answer with the word alone.")
        assert (first["outcome"], first["recurrence"], first["is_chat_created"]) == ("started", 1, True), first
        chat_id = first["chat_id"]
        _wait_for_answer_and_idle(served, chat_id, first["agent_id"])

        second = _new_recurrence(served, skill_opening)
        assert (second["outcome"], second["chat_id"], second["recurrence"]) == ("started", chat_id, 2), second
        events = _events(served, chat_id)

    transcript = json.dumps(events, indent=1)
    (switch,) = [event for event in events if event["type"] == "agent_switch"]
    (opening_turn,) = [
        event for event in events if event["type"] == "user_message" and event.get("agent_id") == second["agent_id"]
    ]
    assert opening_turn["content"] == skill_opening, transcript
    began_at = datetime.fromisoformat(switch["recurrence_start"]["started_at"])
    assert abs(began_at - datetime.fromisoformat(opening_turn["timestamp"])) < timedelta(milliseconds=1), transcript

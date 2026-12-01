"""Two recurrences of a recurring chat in a row, each one's agent a real Claude that mngr creates (spec 15.2).

The chat app's own route starts both: ``POST /api/recurring-chats/<key>/recurrences``, with the chat app creating
and replacing the agents through a real ``mngr`` on a private tmux server, under an isolated host dir. Only the model
is a stand-in (``StandInAnthropicApi``): it answers the question about the made-up word with the word when the
request it is sent carries the word anywhere, and with a fixed sentence when it does not. What a model knows is what
its request carries, so the second agent names the word if and only if something of the first recurrence reached it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

import httpx
import pytest
import tomlkit

from imbue.chat.accounts import commit_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.agent_discovery import discover_agents
from imbue.chat.agent_manager import AgentManager
from imbue.chat.create_defaults import create_defaults_path
from imbue.chat.server import create_application
from imbue.chat.testing import ServedApp
from imbue.chat.testing import StandInAnthropicApi
from imbue.chat.testing import build_test_state
from imbue.chat.testing import environment_without_own_agent_identity
from imbue.chat.testing import make_git_project
from imbue.chat.testing import prepare_stand_in_claude_profile
from imbue.chat.testing import private_tmux_server
from imbue.chat.testing import serve_app
from imbue.chat.testing import skip_unless_real_claude_agent_can_start
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.mngr.utils.polling import wait_for

pytestmark = [pytest.mark.real_claude]

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[5]

_STAND_IN_API_KEY: Final[str] = "sk-ant-api03-stand-in-recurring-chat"
_KEY: Final[str] = "routine:recurrence-probe"
_CALL_TIMEOUT_SECONDS: Final[float] = 400.0
_TURN_TIMEOUT_SECONDS: Final[float] = 120.0
_FIRST_ASK: Final[str] = "Remember this made-up word"
_SECOND_ASK: Final[str] = "What made-up word were you asked to remember?"
_NO_WORD_ANSWER: Final[str] = "Nobody has given me a word to remember."


def _last_user_message_text(body: dict[str, Any]) -> str:
    user_messages = [message for message in body.get("messages") or [] if message.get("role") == "user"]
    return json.dumps(user_messages[-1]) if user_messages else ""


class _WordModel:
    """The stand-in model: it knows the word exactly when the request it answers carries it."""

    def __init__(self, word: str) -> None:
        self._word = word

    def __call__(self, body: dict[str, Any]) -> str:
        # The agent's own turns carry its tools; the side requests Claude Code makes (titles, topics) do not.
        if not body.get("tools"):
            return "ok"
        last_user_message = _last_user_message_text(body)
        if _SECOND_ASK in last_user_message:
            return self._word if self._word in json.dumps(body) else _NO_WORD_ANSWER
        if _FIRST_ASK in last_user_message:
            return self._word
        return "ok"


def _write_project_config_with_the_create_templates() -> None:
    """The project config mngr reads, opted into pytest, with the repo's own ``chat`` and ``automation`` templates.

    The local layer is opted in too, before the account store writes its create defaults there: mngr refuses any
    config a test did not write for testing, and the writer keeps the key.
    """
    committed = tomllib.loads((_REPO_ROOT / ".mngr" / "settings.toml").read_text())
    document = tomlkit.document()
    document["is_allowed_in_pytest"] = True
    document["create_templates"] = {name: committed["create_templates"][name] for name in ("chat", "automation")}
    (Path(os.environ["MNGR_PROJECT_CONFIG_DIR"]) / "settings.toml").write_text(tomlkit.dumps(document))
    create_defaults_path().write_text("is_allowed_in_pytest = true\n")


def _keep_mngr_out_of_the_keychain(host_dir: Path) -> None:
    """On macOS mngr copies the user's Claude credentials from the login keychain into an entry of each agent's own;
    the stand-in needs none, so the test's agents get no copy and no hook that syncs one."""
    settings_path = host_dir / "profiles" / "isolated" / "settings.toml"
    settings = tomllib.loads(settings_path.read_text())
    settings["agent_types"]["claude"].update(convert_macos_credentials=False, sync_credentials_on_login=False)
    settings_path.write_text(tomlkit.dumps(settings))


def _make_work_dir_with_the_output_style(work_dir: Path) -> None:
    """A git project carrying the output style the ``chat`` template names, as the workspace's checkout does."""
    make_git_project(work_dir)
    styles = work_dir / ".claude" / "output-styles"
    styles.mkdir(parents=True)
    shutil.copy(_REPO_ROOT / ".agents" / "output-styles" / "engineering-subordinate.md", styles)
    git_env = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@test.com"}
    git_env.update({"GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@test.com"})
    subprocess.run(["git", "-C", str(work_dir), "add", "."], check=True, timeout=30)
    subprocess.run(["git", "-C", str(work_dir), "commit", "-q", "-m", "style"], check=True, env=git_env, timeout=30)


def _destroy_every_listed_agent() -> None:
    for agent in discover_agents():
        subprocess.run(
            ["mngr", "destroy", agent.id, "--force"],
            env=environment_without_own_agent_identity(),
            capture_output=True,
            timeout=120,
        )


@contextmanager
def _chat_app_on_real_mngr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: _WordModel
) -> Generator[ServedApp, None, None]:
    """The chat app over a real mngr whose Claude agents talk to the stand-in, with a signed-in account to create on.

    Every agent the chat app made is destroyed on the way out, and the private tmux server's sessions are killed.
    """
    skip_unless_real_claude_agent_can_start()
    work_dir = tmp_path / "work"
    _make_work_dir_with_the_output_style(work_dir)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))
    # mngr approves the key it finds in its own environment, so claude asks nothing about it.
    monkeypatch.setenv("ANTHROPIC_API_KEY", _STAND_IN_API_KEY)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    with StandInAnthropicApi(reply_for=model) as api, private_tmux_server(monkeypatch):
        host_dir = Path(os.environ["MNGR_HOST_DIR"])
        prepare_stand_in_claude_profile(host_dir, api, _STAND_IN_API_KEY)
        _keep_mngr_out_of_the_keychain(host_dir)
        _write_project_config_with_the_create_templates()
        assert discover_agents() == [], "the isolated mngr host lists agents before the test created any"
        account_id, _ = mint_account_dir()
        commit_account(account_id, "anthropic", "Anthropic")
        manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
        state = build_test_state(agent_manager=manager)
        try:
            with serve_app(create_application(state)) as served:
                # As the chat app's process starts it: the agent list read from mngr, the observer followed, and the
                # pollers that settle a chat's status (a turn reads closing until one re-reads its marker) running.
                manager.start()
                yield served
        finally:
            state.shutdown()
            _destroy_every_listed_agent()


def _new_recurrence(served: ServedApp, opening_message: str, request_id: str) -> dict[str, Any]:
    response = httpx.post(
        f"{served.http_url}/api/recurring-chats/{_KEY}/recurrences",
        json={
            "recipe": {"title": "Recurrence probe", "template": "chat", "labels": {}},
            "opening_message": opening_message,
            "request_id": request_id,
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
def test_the_second_recurrences_agent_answers_its_own_opening_message_knowing_nothing_of_the_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    word = f"zorblat{uuid4().hex[:10]}"
    first_message = f"{_FIRST_ASK}: {word}. Answer with the word alone."
    second_message = f"{_SECOND_ASK} Answer with the word alone, or say that you were given none."
    with _chat_app_on_real_mngr(tmp_path, monkeypatch, _WordModel(word)) as served:
        first = _new_recurrence(served, first_message, f"first-{uuid4().hex}")
        assert (first["outcome"], first["recurrence"], first["is_chat_created"]) == ("started", 1, True)
        chat_id = first["chat_id"]
        _wait_for_answer_and_idle(served, chat_id, first["agent_id"])

        second = _new_recurrence(served, second_message, f"second-{uuid4().hex}")
        assert (second["outcome"], second["chat_id"], second["recurrence"]) == ("started", chat_id, 2)
        assert second["agent_id"] != first["agent_id"]
        _wait_for_answer_and_idle(served, chat_id, second["agent_id"])

        events = _events(served, chat_id)
        transcript = json.dumps(events, indent=1)
        (switch,) = [event for event in events if event["type"] == "agent_switch"]
        assert (switch["from_agent_id"], switch["to_agent_id"]) == (first["agent_id"], second["agent_id"])
        assert switch["recurrence_start"]["recurrence"] == 2, transcript
        assert switch["event_id"] == second["opening_event_id"]
        assert {event.get("agent_id") for event in events} == {first["agent_id"], second["agent_id"]}, transcript
        assert _assistant_texts(events, first["agent_id"]) == [word], transcript
        assert _assistant_texts(events, second["agent_id"]) == [_NO_WORD_ANSWER], transcript
        after_switch = events[events.index(switch) + 1 :]
        assert word not in json.dumps(after_switch), transcript
        second_user_turns = [event["content"] for event in after_switch if event["type"] == "user_message"]
        assert second_user_turns == [second_message], transcript

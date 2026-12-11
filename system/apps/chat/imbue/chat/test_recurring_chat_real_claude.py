"""Two recurrences of a recurring chat in a row, each one's agent a real Claude that mngr creates.

The chat app's own route starts both: ``POST /api/recurring-chats/<key>/recurrences``, with the chat app creating
and replacing the agents through a real ``mngr`` on a private tmux server, under an isolated host dir. Only the model
is a stand-in (``MadeUpWordModel`` behind ``StandInAnthropicApi``), which names the made-up word exactly when the
request it answers carries it, so the second agent names the word if and only if something of the first recurrence
reached it.
"""

from __future__ import annotations

import json
import os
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

from imbue.chat.accounts import commit_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.agent_discovery import discover_agents
from imbue.chat.agent_manager import AgentManager
from imbue.chat.server import create_application
from imbue.chat.testing import MADE_UP_WORD_FIRST_ASK
from imbue.chat.testing import MADE_UP_WORD_SECOND_ASK
from imbue.chat.testing import MADE_UP_WORD_UNKNOWN_ANSWER
from imbue.chat.testing import MadeUpWordModel
from imbue.chat.testing import ServedApp
from imbue.chat.testing import StandInAnthropicApi
from imbue.chat.testing import build_test_state
from imbue.chat.testing import destroy_every_listed_agent
from imbue.chat.testing import keep_isolated_mngr_out_of_the_keychain
from imbue.chat.testing import make_workspace_checkout
from imbue.chat.testing import prepare_stand_in_claude_profile
from imbue.chat.testing import private_tmux_server
from imbue.chat.testing import serve_app
from imbue.chat.testing import skip_unless_real_claude_agent_can_start
from imbue.chat.testing import write_project_config_for_pytest
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.mngr.utils.polling import wait_for

pytestmark = [pytest.mark.real_claude]

_STAND_IN_API_KEY: Final[str] = "sk-ant-api03-stand-in-recurring-chat"
_KEY: Final[str] = "routine:recurrence-probe"
_CALL_TIMEOUT_SECONDS: Final[float] = 400.0
_TURN_TIMEOUT_SECONDS: Final[float] = 120.0
_SKILL: Final[str] = "word-probe"
_SKILL_FILE: Final[tuple[str, str]] = (
    f".claude/skills/{_SKILL}/SKILL.md",
    f"---\nname: {_SKILL}\ndescription: Answers about a made-up word.\n---\n\nDo what the text after the command says.\n",
)


@contextmanager
def _chat_app_on_real_mngr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: MadeUpWordModel, files: tuple[tuple[str, str], ...] = ()
) -> Generator[ServedApp, None, None]:
    """The chat app over a real mngr whose Claude agents talk to the stand-in, with a signed-in account to create on,
    and ``files`` committed in the checkout its agents work in.

    Every agent the chat app made is destroyed on the way out, and the private tmux server's sessions are killed.
    """
    skip_unless_real_claude_agent_can_start()
    work_dir = tmp_path / "work"
    make_workspace_checkout(work_dir, files)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))
    # mngr approves the key it finds in its own environment, so claude asks nothing about it.
    monkeypatch.setenv("ANTHROPIC_API_KEY", _STAND_IN_API_KEY)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    with StandInAnthropicApi(reply_for=model) as api, private_tmux_server(monkeypatch):
        host_dir = Path(os.environ["MNGR_HOST_DIR"])
        prepare_stand_in_claude_profile(host_dir, api, _STAND_IN_API_KEY)
        keep_isolated_mngr_out_of_the_keychain(host_dir)
        write_project_config_for_pytest(Path(os.environ["MNGR_PROJECT_CONFIG_DIR"]))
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
            destroy_every_listed_agent()


def _post_recurrence(served: ServedApp, opening_message: str, request_id: str) -> httpx.Response:
    return httpx.post(
        f"{served.http_url}/api/recurring-chats/{_KEY}/recurrences",
        json={
            "recipe": {"title": "Recurrence probe", "template": "chat", "labels": {}},
            "opening_message": opening_message,
            "request_id": request_id,
        },
        timeout=_CALL_TIMEOUT_SECONDS,
    )


def _new_recurrence(served: ServedApp, opening_message: str, request_id: str) -> dict[str, Any]:
    response = _post_recurrence(served, opening_message, request_id)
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
    word = f"zorblat{uuid4().hex}"
    first_message = f"{MADE_UP_WORD_FIRST_ASK}: {word}. Answer with the word alone."
    second_message = f"{MADE_UP_WORD_SECOND_ASK} Answer with the word alone, or say that you were given none."
    with _chat_app_on_real_mngr(tmp_path, monkeypatch, MadeUpWordModel(word)) as served:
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
        assert _assistant_texts(events, second["agent_id"]) == [MADE_UP_WORD_UNKNOWN_ANSWER], transcript
        after_switch = events[events.index(switch) + 1 :]
        assert word not in json.dumps(after_switch), transcript
        # The model the chat carries is applied first, by the harness's own commands.
        second_user_turns = [event["content"] for event in after_switch if event["type"] == "user_message"]
        assert second_user_turns[-1] == second_message, transcript


@pytest.mark.timeout(1200, func_only=False)
def test_an_opening_message_the_next_agent_rejects_fails_the_call_and_leaves_the_chat_on_its_previous_recurrence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slash command for a skill the agent does not have is typed in, and mngr reports it delivered, but Claude
    rejects it and writes no turn for it. The next agent has not accepted the opening message, so the call answers
    failed, the next agent is destroyed, and the chat stays on its first recurrence."""
    word = f"zorblat{uuid4().hex}"
    with _chat_app_on_real_mngr(tmp_path, monkeypatch, MadeUpWordModel(word)) as served:
        first = _new_recurrence(served, f"{MADE_UP_WORD_FIRST_ASK}: {word}. Answer with the word alone.", uuid4().hex)
        assert (first["outcome"], first["recurrence"]) == ("started", 1), first
        chat_id = first["chat_id"]
        _wait_for_answer_and_idle(served, chat_id, first["agent_id"])

        rejected = _post_recurrence(served, f"/no-such-skill-{uuid4().hex}", uuid4().hex)
        current = httpx.get(f"{served.http_url}/api/recurring-chats/{_KEY}", timeout=30).json()
        listed_agent_ids = {agent.id for agent in discover_agents()}
        events = _events(served, chat_id)

    assert (rejected.status_code, rejected.json()["outcome"]) == (502, "failed"), rejected.text
    assert rejected.json()["detail"].startswith("The chat's next agent did not accept the opening message: ")
    assert (current["chat_id"], current["recurrence"]) == (chat_id, 1), current
    assert listed_agent_ids == {first["agent_id"]}
    assert not [event for event in events if event["type"] == "agent_switch"], json.dumps(events, indent=1)


@pytest.mark.timeout(1200, func_only=False)
def test_a_skill_opening_message_with_lines_of_arguments_is_accepted_and_starts_the_recurrence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slash command for a skill the agent has, with arguments over several lines, as an update's opening message is,
    reaches the next agent's transcript as a user turn carrying it, which Claude records in its own form. The chat app
    reads that turn as the agent accepting the opening, and the recurrence starts, its divider timed at that turn."""
    word = f"zorblat{uuid4().hex}"
    with _chat_app_on_real_mngr(tmp_path, monkeypatch, MadeUpWordModel(word), (_SKILL_FILE,)) as served:
        first = _new_recurrence(served, f"{MADE_UP_WORD_FIRST_ASK}: {word}. Answer with the word alone.", uuid4().hex)
        chat_id = first["chat_id"]
        _wait_for_answer_and_idle(served, chat_id, first["agent_id"])

        second = _new_recurrence(
            served,
            f"/{_SKILL}\n\n{MADE_UP_WORD_SECOND_ASK}\nAnswer with the word alone, or say that you were given none.",
            uuid4().hex,
        )
        assert (second["outcome"], second["chat_id"], second["recurrence"]) == ("started", chat_id, 2), second
        _wait_for_answer_and_idle(served, chat_id, second["agent_id"])
        events = _events(served, chat_id)

    transcript = json.dumps(events, indent=1)
    assert _assistant_texts(events, second["agent_id"]) == [MADE_UP_WORD_UNKNOWN_ANSWER], transcript
    (switch,) = [event for event in events if event["type"] == "agent_switch"]
    opening_turn = next(
        event
        for event in events
        if event["type"] == "user_message"
        and event.get("agent_id") == second["agent_id"]
        and event["content"].startswith(f"/{_SKILL}")
    )
    began_at = datetime.fromisoformat(switch["recurrence_start"]["started_at"])
    assert abs(began_at - datetime.fromisoformat(opening_turn["timestamp"])) < timedelta(milliseconds=1), transcript


# Longer than the update's longest opening (1105 characters, for a version the user chose with no backup configured).
_PASTE_LONG_NOTES: Final[str] = "\n".join(
    f"Note {number}: carry on with the run as the skill says, and do not stop to ask about it." for number in range(14)
)


@pytest.mark.timeout(1200, func_only=False)
def test_a_skill_opening_long_enough_to_be_pasted_is_accepted_and_starts_the_recurrence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mngr delivers an opening of 1024 characters or more as a paste, which Claude Code records between a pair of
    ``<pasted_content>`` tags. The chat app reads the turn back as the opening sent, so the recurrence starts and the
    next agent answers it."""
    word = f"zorblat{uuid4().hex}"
    opening = (
        f"/{_SKILL}\n\n{MADE_UP_WORD_SECOND_ASK}\nAnswer with the word alone, or say that you were given none.\n"
        f"{_PASTE_LONG_NOTES}"
    )
    assert len(opening) >= 1105
    with _chat_app_on_real_mngr(tmp_path, monkeypatch, MadeUpWordModel(word), (_SKILL_FILE,)) as served:
        first = _new_recurrence(served, f"{MADE_UP_WORD_FIRST_ASK}: {word}. Answer with the word alone.", uuid4().hex)
        chat_id = first["chat_id"]
        _wait_for_answer_and_idle(served, chat_id, first["agent_id"])

        second = _new_recurrence(served, opening, uuid4().hex)
        assert (second["outcome"], second["chat_id"], second["recurrence"]) == ("started", chat_id, 2), second
        _wait_for_answer_and_idle(served, chat_id, second["agent_id"])
        events = _events(served, chat_id)

    transcript = json.dumps(events, indent=1)
    second_user_turns = [
        event["content"]
        for event in events
        if event["type"] == "user_message" and event.get("agent_id") == second["agent_id"]
    ]
    assert opening.split() in [str(content).split() for content in second_user_turns], transcript
    assert _assistant_texts(events, second["agent_id"]) == [MADE_UP_WORD_UNKNOWN_ANSWER], transcript

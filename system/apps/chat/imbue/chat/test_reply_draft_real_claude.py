"""A real Claude chat's reply draft, read off the pane the pinned binary draws.

``mngr create`` starts the pinned ``claude`` on a private tmux server, talking to a stand-in model
(``StandInAnthropicApi``). The first turn replies with a bare URL, which the terminal draws as a link. The second
turn makes one tool call, and the stand-in holds the request that follows it, so the turn stays in flight with the
first reply still on screen above the second message: the moment an old reply used to come back as the draft.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendDelivery
from imbue.chat.agent_manager import AgentManager
from imbue.chat.harnesses.claude.reply_draft import ClaudeReplyDraft
from imbue.chat.state import ChatAppState
from imbue.chat.testing import StandInToolUse
from imbue.chat.testing import build_test_state
from imbue.chat.testing import seed_agent_state
from imbue.chat.testing import stand_in_real_claude_agent
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.mngr.primitives import AgentId
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_claude.resources.stream_snapshot import strip_ansi

pytestmark = [pytest.mark.real_claude]

_STAND_IN_API_KEY = "sk-ant-api03-stand-in-reply-draft"
_HOLD_SECONDS = 120.0
_WAIT_SECONDS = 120.0
_TOOL_USE_ID = "toolu_reply_draft_read"
_FIRST_REPLY = (
    "The template is now public: https://github.com/example/app\n\n"
    "The page loads, and the button and the copy-paste line both point at the new repo."
)


def _last_user_message_text(body: dict[str, Any]) -> str:
    user_messages = [message for message in body.get("messages") or [] if message.get("role") == "user"]
    return json.dumps(user_messages[-1]) if user_messages else ""


@contextmanager
def _chat_state_over(agent: AgentInfo) -> Generator[tuple[ChatAppState, AgentManager], None, None]:
    manager = AgentManager.build(WebSocketBroadcaster())
    seed_agent_state(manager, agent.id, name=agent.name, labels=agent.labels, harness=agent.harness)
    state = build_test_state(agent_manager=manager)
    try:
        yield state, manager
    finally:
        state.shutdown()


def _send(manager: AgentManager, agent: AgentInfo, text: str) -> None:
    result = manager.send_message_to_agent(AgentId(agent.id), text)
    assert isinstance(result, SendDelivery), f"mngr could not deliver {text!r}: {result}"


def _pane_once(state: ChatAppState, agent: AgentInfo, condition: Callable[[str], bool], description: str) -> str:
    """The agent's pane, captured once it satisfies ``condition`` (on its text without colours)."""
    captured: list[str] = []

    def is_ready() -> bool:
        pane = state.capture_agent_pane(agent.id)
        if pane is None or not condition(strip_ansi(pane)):
            return False
        captured.append(pane)
        return True

    wait_for(is_ready, timeout=_WAIT_SECONDS, error_message=f"the pane never showed {description}")
    return captured[-1]


@pytest.mark.timeout(900, func_only=False)
def test_the_previous_reply_is_no_draft_while_the_next_turn_runs_a_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_dir = tmp_path / "project"
    first_message = f"reply-draft-first-{uuid4().hex}"
    second_message = f"reply-draft-second-{uuid4().hex}"
    is_follow_up_in_flight = threading.Event()
    is_test_over = threading.Event()

    def reply_for(body: dict[str, Any]) -> str | StandInToolUse:
        if not body.get("tools"):
            return "ok"
        last_user_message = _last_user_message_text(body)
        if f'"tool_use_id": "{_TOOL_USE_ID}"' in last_user_message:
            is_follow_up_in_flight.set()
            is_test_over.wait(_HOLD_SECONDS)
            return "done"
        if second_message in last_user_message:
            return StandInToolUse(
                tool_use_id=_TOOL_USE_ID, name="Read", arguments={"file_path": str(project_dir / "notes.txt")}
            )
        if first_message in last_user_message:
            return _FIRST_REPLY
        return "ok"

    try:
        with (
            stand_in_real_claude_agent(
                project_dir,
                tmp_path / "mngr.log",
                f"reply-draft-{uuid4().hex}",
                reply_for,
                _STAND_IN_API_KEY,
                monkeypatch,
            ) as (_api, agent),
            _chat_state_over(agent) as (state, manager),
        ):
            (project_dir / "notes.txt").write_text("notes\n")
            _send(manager, agent, first_message)
            first_turn_pane = _pane_once(
                state, agent, lambda text: "now public" in text.split(first_message)[-1], "the first reply"
            )

            # The reader sees the first reply while it is the reply below the latest message.
            assert (
                ClaudeReplyDraft()
                .read(first_turn_pane, [], queued_message_texts=[])
                .startswith("The template is now public:")
            )

            _send(manager, agent, second_message)
            wait_for(
                is_follow_up_in_flight.is_set,
                timeout=_WAIT_SECONDS,
                error_message="Claude never sent the request that follows its tool call",
            )
            second_turn_pane = _pane_once(
                state,
                agent,
                lambda text: second_message in text and "now public" in text.split(second_message)[0],
                "the second message below the first reply",
            )

            assert ClaudeReplyDraft().read(second_turn_pane, [], queued_message_texts=[]) == ""
    finally:
        is_test_over.set()

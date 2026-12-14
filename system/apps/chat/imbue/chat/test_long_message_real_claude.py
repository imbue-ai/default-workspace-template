"""A long message sent to a real Claude chat, read back off the session the pinned binary itself writes.

``mngr create`` starts the pinned ``claude`` on a private tmux server, talking to a stand-in model
(``StandInAnthropicApi``). mngr delivers a message of 1024 characters or more as a paste, which Claude Code records
inside a ``<pasted_content>`` pair. One message is sent while Claude is idle and one while its turn runs: the
stand-in holds that turn between two tool calls until the second message is queued, so Claude takes it into the
turn at the next tool result.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from imbue.chat.harnesses.session_watcher import AgentSessionWatcher
from imbue.chat.testing import StandInToolUse
from imbue.chat.testing import chat_state_over
from imbue.chat.testing import last_user_message_text
from imbue.chat.testing import send_to_real_agent
from imbue.chat.testing import stand_in_real_claude_agent
from imbue.mngr.utils.polling import wait_for

pytestmark = [pytest.mark.real_claude]

_STAND_IN_API_KEY = "sk-ant-api03-stand-in-long-message"
_HOLD_SECONDS = 120.0
_WAIT_SECONDS = 120.0
_FIRST_TOOL_USE_ID = "toolu_long_message_first"
_SECOND_TOOL_USE_ID = "toolu_long_message_second"


def _long_message(token: str) -> str:
    """Several lines carrying ``token``, long enough that mngr delivers them as a paste."""
    message = "\n".join(f"{token} line {number}: the quick brown fox jumps over the lazy dog" for number in range(30))
    assert len(message) >= 1024
    return message


def _user_messages_carrying(watcher: AgentSessionWatcher, token: str) -> list[dict[str, Any]]:
    return [
        event
        for event in watcher.get_all_events()
        if event["type"] == "user_message" and token in str(event.get("content"))
    ]


@pytest.mark.timeout(900, func_only=False)
def test_a_long_message_reads_back_as_it_was_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project_dir = tmp_path / "project"
    first_token = f"long-message-first-{uuid4().hex}"
    queued_token = f"long-message-queued-{uuid4().hex}"
    first_message = _long_message(first_token)
    queued_message = _long_message(queued_token)
    is_second_read_released = threading.Event()

    def reply_for(body: dict[str, Any]) -> str | StandInToolUse:
        if not body.get("tools"):
            return "ok"
        last_user_message = last_user_message_text(body)
        if f'"tool_use_id": "{_SECOND_TOOL_USE_ID}"' in last_user_message:
            return "done"
        if f'"tool_use_id": "{_FIRST_TOOL_USE_ID}"' in last_user_message:
            is_second_read_released.wait(_HOLD_SECONDS)
            return StandInToolUse(
                tool_use_id=_SECOND_TOOL_USE_ID, name="Read", arguments={"file_path": str(project_dir / "second.txt")}
            )
        if first_token in last_user_message:
            return StandInToolUse(
                tool_use_id=_FIRST_TOOL_USE_ID, name="Read", arguments={"file_path": str(project_dir / "first.txt")}
            )
        return "ok"

    try:
        with (
            stand_in_real_claude_agent(
                project_dir,
                tmp_path / "mngr.log",
                f"long-message-{uuid4().hex}",
                reply_for,
                _STAND_IN_API_KEY,
                monkeypatch,
            ) as (_api, agent),
            chat_state_over(agent) as (state, manager),
        ):
            watcher = state.get_or_create_watcher(agent)
            (project_dir / "first.txt").write_text("first\n")
            (project_dir / "second.txt").write_text("second\n")
            send_to_real_agent(manager, agent, first_message)
            send_to_real_agent(manager, agent, queued_message)

            def is_queued() -> bool:
                watcher.get_all_events()
                return any(queued_token in str(entry.get("content")) for entry in watcher.get_queued_messages())

            wait_for(is_queued, timeout=_WAIT_SECONDS, error_message="the second message never parked in the queue")
            assert [entry["content"] for entry in watcher.get_queued_messages()] == [queued_message]

            is_second_read_released.set()
            wait_for(
                lambda: bool(_user_messages_carrying(watcher, queued_token)),
                timeout=_WAIT_SECONDS,
                error_message="the second message never reached the transcript",
            )
            (first_event,) = _user_messages_carrying(watcher, first_token)
            (queued_event,) = _user_messages_carrying(watcher, queued_token)
            assert first_event["content"] == first_message
            assert "delivered_mid_turn" not in first_event
            assert queued_event["content"] == queued_message
            assert queued_event["delivered_mid_turn"] is True
    finally:
        is_second_read_released.set()

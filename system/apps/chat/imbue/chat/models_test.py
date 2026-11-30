from typing import Any

import pytest
from pydantic import ValidationError

from imbue.chat.models import ChatCreationOutcome
from imbue.chat.models import parse_subagent_key
from imbue.chat.primitives import SUBAGENT_KEY_SEPARATOR


def test_a_subagent_key_is_the_chat_the_agent_and_the_session() -> None:
    """A subagent view's key names all three; a chat's own key and a two-part shape are not one."""
    key = SUBAGENT_KEY_SEPARATOR.join(("agent-1", "agent-2", "sess-3"))
    parsed = parse_subagent_key(key)
    assert parsed is not None
    assert (parsed.chat_id, parsed.agent_id, parsed.session_id) == ("agent-1", "agent-2", "sess-3")
    assert parse_subagent_key("agent-1") is None
    assert parse_subagent_key("agent-1.sess-3") is None
    assert parse_subagent_key("not-an-agent.agent-2.sess-3") is None
    assert parse_subagent_key("agent-1.agent-2.") is None


@pytest.mark.parametrize(
    "contradiction",
    [
        pytest.param({"is_created": False, "is_first_message_delivered": True}, id="delivered to no agent"),
        pytest.param({"is_created": True, "error": "mngr create exited with code 3"}, id="created, with a reason"),
    ],
)
def test_a_creates_outcome_cannot_contradict_itself(contradiction: dict[str, Any]) -> None:
    """A caller that waits on a create reads the reason only when no chat was made, and whether the first message
    landed only when one was."""
    with pytest.raises(ValidationError):
        ChatCreationOutcome(**contradiction)

    assert ChatCreationOutcome(is_created=True, is_first_message_delivered=True).error == ""
    assert ChatCreationOutcome(is_created=False, error="mngr create exited with code 3").error != ""

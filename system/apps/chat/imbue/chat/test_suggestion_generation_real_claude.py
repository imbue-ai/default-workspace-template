"""The suggestion prompt asked through ai_integration and the pinned ``claude -p``, the way the chat app asks it at a
turn's end.

Only the model is a stand-in (``StandInAnthropicApi``). The binary is the real one, so this pins what the call depends
on it for: that it takes the flags and environment the library builds, asks the Sonnet the chat names on the chat's
account at the chat's effort, carries the system prompt and the conversation to it, and hands back the model's text
alone.
"""

import json
from pathlib import Path

import pytest
from ai_integration.ai import complete
from ai_integration.testing import write_ai_accounts

from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.models import ChatAccountBinding
from imbue.chat.suggestion_generation import ConversationEnd
from imbue.chat.suggestion_generation import SUGGESTION_COMPLETION_TIMEOUT_SECONDS
from imbue.chat.suggestion_generation import SUGGESTION_EFFORT
from imbue.chat.suggestion_generation import SUGGESTION_GENERATION_SYSTEM_PROMPT
from imbue.chat.suggestion_generation import parse_generated_suggestions
from imbue.chat.suggestion_generation import suggestion_generation_prompt
from imbue.chat.suggestion_generation import suggestion_model
from imbue.chat.testing import StandInAnthropicApi
from imbue.chat.testing import skip_unless_pinned_claude

pytestmark = [pytest.mark.real_claude]

_STAND_IN_TOKEN = "sk-ant-oat01-stand-in-suggestions"
_REPLY = "Plant Watering is built and open beside this chat. Do you want a reminder each morning?"
_ANSWER = (
    '<suggestion recommended="true">Yes, remind me each morning</suggestion>\n<suggestion>No reminders</suggestion>'
)


def test_the_suggestion_prompt_reaches_sonnet_at_the_chats_effort_and_its_answer_reads_back_as_suggestions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skip_unless_pinned_claude()
    root = write_ai_accounts(tmp_path / "accounts", [("a1", "anthropic", "Anthropic")])
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    binding = ChatAccountBinding(harness=HarnessType.CLAUDE, account_dir=root / "a1")
    prompt = suggestion_generation_prompt(
        ConversationEnd(
            reply_event_id="evt-reply",
            reply_text=_REPLY,
            is_reply_a_failure=False,
            earlier_turns=(SeedTurn(role=SeedRole.USER, text="Build me an app that tracks my houseplants"),),
        )
    )

    with StandInAnthropicApi(reply_for=lambda _body: _ANSWER) as api:
        # A sign-in's token in the account's settings ``env`` keeps the call on claude -p rather than on an API key.
        (binding.account_dir / "settings.json").write_text(
            json.dumps({"env": {"ANTHROPIC_BASE_URL": api.base_url, "CLAUDE_CODE_OAUTH_TOKEN": _STAND_IN_TOKEN}})
        )
        result = complete(
            prompt,
            system=SUGGESTION_GENERATION_SYSTEM_PROMPT,
            model=suggestion_model(binding),
            account=binding.account_dir.name,
            effort=SUGGESTION_EFFORT,
            timeout_seconds=SUGGESTION_COMPLETION_TIMEOUT_SECONDS,
        )

    assert [suggestion.label for suggestion in parse_generated_suggestions(result.text)] == [
        "Yes, remind me each morning",
        "No reminders",
    ]
    asked = [
        request["body"]
        for request in api.captured
        if request["path"].split("?")[0] == "/v1/messages" and _REPLY in json.dumps(request["body"].get("messages"))
    ]
    assert len(asked) == 1, f"expected one request carrying the conversation, saw {len(asked)}"
    assert asked[0]["model"] == suggestion_model(binding)
    assert asked[0]["output_config"]["effort"] == SUGGESTION_EFFORT.value
    assert "Your task is to come up with reasonable" in json.dumps(asked[0]["system"])
    assert asked[0].get("tools", []) == []
    assert result.effort is SUGGESTION_EFFORT

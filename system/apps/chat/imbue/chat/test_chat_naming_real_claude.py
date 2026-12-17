"""A chat's name asked through ai_integration and the pinned ``claude -p``, the way the chat app asks it.

Only the model is a stand-in (``StandInAnthropicApi``). The binary is the real one, so this pins that the call reaches
the Haiku the chat names with thinking off.
"""

import json
from pathlib import Path

import pytest
from ai_integration.ai import complete
from ai_integration.data_types import AIEffort
from ai_integration.testing import write_ai_accounts

from imbue.chat.chat_naming import CHAT_NAMING_SYSTEM_PROMPT
from imbue.chat.chat_naming import chat_naming_prompt
from imbue.chat.chat_naming import naming_model
from imbue.chat.chat_naming import parse_generated_chat_name
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.models import ChatAccountBinding
from imbue.chat.testing import StandInAnthropicApi
from imbue.chat.testing import skip_unless_pinned_claude

pytestmark = [pytest.mark.real_claude]

_STAND_IN_TOKEN = "sk-ant-oat01-stand-in-naming"
_MESSAGE = "Help me plan five days in Rome in May"


def test_a_name_reaches_haiku_with_thinking_off_and_its_answer_reads_back_as_the_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skip_unless_pinned_claude()
    root = write_ai_accounts(tmp_path / "accounts", [("a1", "anthropic", "Anthropic")])
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    binding = ChatAccountBinding(harness=HarnessType.CLAUDE, account_dir=root / "a1")

    with StandInAnthropicApi(reply_for=lambda _body: "Five days in Rome") as api:
        # A sign-in's token in the account's settings ``env`` keeps the call on claude -p rather than on an API key.
        (binding.account_dir / "settings.json").write_text(
            json.dumps({"env": {"ANTHROPIC_BASE_URL": api.base_url, "CLAUDE_CODE_OAUTH_TOKEN": _STAND_IN_TOKEN}})
        )
        result = complete(
            chat_naming_prompt(_MESSAGE),
            system=CHAT_NAMING_SYSTEM_PROMPT,
            model=naming_model(binding),
            account=binding.account_dir.name,
            effort=AIEffort.OFF,
            timeout_seconds=60.0,
        )

    assert parse_generated_chat_name(result.text) == "Five days in Rome"
    asked = [
        request["body"]
        for request in api.captured
        if request["path"].split("?")[0] == "/v1/messages" and _MESSAGE in json.dumps(request["body"].get("messages"))
    ]
    assert len(asked) == 1, f"expected one request carrying the message, saw {len(asked)}"
    assert asked[0]["model"] == naming_model(binding)
    assert asked[0].get("thinking") is None
    assert result.effort is AIEffort.OFF

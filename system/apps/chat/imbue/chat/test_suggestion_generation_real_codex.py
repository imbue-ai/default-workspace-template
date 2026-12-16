"""The suggestion prompt asked through ai_integration and the pinned ``codex exec``, the way the chat app asks it at a
turn's end.

Only the model is a stand-in: the real binary runs with a loopback ``StandInOpenAiResponsesApi`` as its model
provider. So this pins what the call depends on the binary for: that it takes the model the chat names on a
ChatGPT sign-in and the reasoning effort the chat asks for, prints only events on stdout under ``--json``, ends once it
has answered, and hands back the model's text alone.
"""

import json
from pathlib import Path
from typing import Final

import pytest
from ai_integration.ai import complete
from ai_integration.codex_models import codex_model_options_path
from ai_integration.codex_models import write_codex_model_entries
from ai_integration.testing import codex_model_entry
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
from imbue.chat.testing import StandInOpenAiResponsesApi
from imbue.chat.testing import put_stand_in_provider_codex_on_path
from imbue.chat.testing import skip_unless_pinned_codex

pytestmark = [pytest.mark.real_codex]

_STAND_IN_API_KEY: Final[str] = "sk-stand-in-codex-suggestions"
_MID_SIZED_MODEL: Final[str] = "gpt-6.1-terra"
_REPLY: Final[str] = "Plant Watering is built and open beside this chat. Do you want a reminder each morning?"
_ANSWER: Final[str] = (
    '<suggestion recommended="true">Yes, remind me each morning</suggestion>\n<suggestion>No reminders</suggestion>'
)


def test_the_suggestion_prompt_reaches_the_mid_sized_model_at_the_chats_effort_and_its_answer_reads_back_as_suggestions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skip_unless_pinned_codex()
    root = write_ai_accounts(tmp_path / "accounts", [("o1", "openai", "OpenAI")])
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    binding = ChatAccountBinding(harness=HarnessType.CODEX, account_dir=root / "o1")
    # A ChatGPT sign-in; the stand-in provider takes its key from the environment, so no token is read.
    (binding.account_dir / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt"}))
    # The account's model list as the chat last kept it, so the call reads no fresh one.
    write_codex_model_entries(
        codex_model_options_path(binding.account_dir),
        (
            codex_model_entry("gpt-6.2-sol", efforts=("low", "medium", "high", "xhigh"), is_default=True),
            codex_model_entry("gpt-6-luna", efforts=("low", "medium", "high")),
            codex_model_entry(_MID_SIZED_MODEL, efforts=("low", "medium", "high", "xhigh")),
        ),
    )
    prompt = suggestion_generation_prompt(
        ConversationEnd(
            reply_event_id="evt-reply",
            reply_text=_REPLY,
            is_reply_a_failure=False,
            earlier_turns=(SeedTurn(role=SeedRole.USER, text="Build me an app that tracks my houseplants"),),
        )
    )

    with StandInOpenAiResponsesApi(reply_for=lambda _body: _ANSWER) as api:
        put_stand_in_provider_codex_on_path(tmp_path, api, _STAND_IN_API_KEY, monkeypatch)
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
    turns = api.response_requests()
    assert len(turns) == 1, f"expected one turn, on the mid-sized model, saw {len(turns)}"
    asked = turns[0]["body"]
    assert asked["model"] == _MID_SIZED_MODEL
    assert asked["reasoning"]["effort"] == SUGGESTION_EFFORT.value
    assert "Your task is to come up with reasonable" in json.dumps(asked["input"])
    assert _REPLY in json.dumps(asked["input"])
    assert (result.model, result.effort) == (_MID_SIZED_MODEL, SUGGESTION_EFFORT)

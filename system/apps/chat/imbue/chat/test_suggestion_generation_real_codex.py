"""The suggestion prompt asked through the pinned ``codex exec``, the way the chat app asks it at a turn's end.

Only the model is a stand-in: the real binary runs with a loopback ``StandInOpenAiResponsesApi`` as its model
provider. So this pins what the one-shot call depends on the binary for: that it takes the model and reasoning
effort the call picks, prints only events on stdout under ``--json``, ends once it has answered, and hands back the
model's text alone.
"""

import json
from pathlib import Path
from typing import Final

import pytest

from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.harnesses.codex.model import codex_model_options_path
from imbue.chat.harnesses.codex.model import write_codex_model_options
from imbue.chat.harnesses.codex.one_shot import CodexOneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.chat.suggestion_generation import ConversationEnd
from imbue.chat.suggestion_generation import SUGGESTION_COMPLETION_TIMEOUT_SECONDS
from imbue.chat.suggestion_generation import SUGGESTION_GENERATION_SYSTEM_PROMPT
from imbue.chat.suggestion_generation import SUGGESTION_THINKING_TOKEN_ALLOWANCE
from imbue.chat.suggestion_generation import parse_generated_suggestions
from imbue.chat.suggestion_generation import suggestion_generation_prompt
from imbue.chat.testing import StandInOpenAiResponsesApi
from imbue.chat.testing import put_stand_in_provider_codex_on_path
from imbue.chat.testing import skip_unless_pinned_codex
from imbue.mngr_codex.app_server_client import CodexModel

pytestmark = [pytest.mark.real_codex]

_STAND_IN_API_KEY: Final[str] = "sk-stand-in-codex-suggestions"
_TERRA_MODEL: Final[str] = "gpt-6.1-terra"
_REPLY: Final[str] = "Plant Watering is built and open beside this chat. Do you want a reminder each morning?"
_ANSWER: Final[str] = (
    '<suggestion recommended="true">Yes, remind me each morning</suggestion>\n<suggestion>No reminders</suggestion>'
)


def test_the_suggestion_prompt_reaches_the_terra_model_at_medium_effort_and_its_answer_reads_back_as_suggestions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skip_unless_pinned_codex()
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    # The account's model list as the chat last read it, so the call reads no fresh one.
    terra = CodexModel.model_validate(
        {
            "id": _TERRA_MODEL,
            "model": _TERRA_MODEL,
            "displayName": _TERRA_MODEL,
            "isDefault": True,
            "supportedReasoningEfforts": [{"reasoningEffort": effort} for effort in ("low", "medium", "high")],
        }
    )
    write_codex_model_options(codex_model_options_path(account_dir), (terra,))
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
        answer = CodexOneShotCompletion().complete(
            account_dir,
            SUGGESTION_GENERATION_SYSTEM_PROMPT,
            prompt,
            model_tier=OneShotModelTier.MEDIUM,
            thinking_token_allowance=SUGGESTION_THINKING_TOKEN_ALLOWANCE,
            timeout_seconds=SUGGESTION_COMPLETION_TIMEOUT_SECONDS,
        )

    assert [suggestion.label for suggestion in parse_generated_suggestions(answer)] == [
        "Yes, remind me each morning",
        "No reminders",
    ]
    turns = api.response_requests()
    assert len(turns) == 1, f"expected one turn, on the terra model, saw {len(turns)}"
    asked = turns[0]["body"]
    assert asked["model"] == _TERRA_MODEL
    assert asked["reasoning"]["effort"] == "medium"
    assert "Your task is to come up with reasonable" in json.dumps(asked["input"])
    assert _REPLY in json.dumps(asked["input"])

import pytest
from ai_integration.data_types import AIEffort
from ai_integration.errors import AICallError
from ai_integration.errors import ProviderAuthError
from ai_integration.errors import ProviderCallError
from ai_integration.errors import ProviderTimeoutError
from ai_integration.errors import ProviderUsageLimitError

from imbue.chat.completion import complete_on_model_or_default
from imbue.chat.mock_completion_test import ScriptedCompletion


def _ask(completion: ScriptedCompletion, model: str | None) -> str:
    return complete_on_model_or_default(
        completion,
        "Help me plan 5 days in Rome",
        system="Title this chat.",
        model=model,
        account="acct-1",
        effort=AIEffort.OFF,
        timeout_seconds=60.0,
    ).text


def test_the_named_model_answers_when_it_can() -> None:
    completion = ScriptedCompletion(["Five days in Rome"])

    assert _ask(completion, "claude-haiku-5-5") == "Five days in Rome"
    assert completion.models == ["claude-haiku-5-5"]
    assert (completion.accounts, completion.efforts) == (["acct-1"], [AIEffort.OFF])


def test_a_named_model_the_account_refuses_is_followed_by_its_default_within_the_same_time() -> None:
    completion = ScriptedCompletion([ProviderCallError("model not available"), "Five days in Rome"])

    assert _ask(completion, "claude-haiku-5-5") == "Five days in Rome"
    assert completion.models == ["claude-haiku-5-5", None]
    first, second = completion.timeouts_seconds
    assert second <= first


@pytest.mark.parametrize(
    ("model", "error"),
    [
        ("claude-haiku-5-5", ProviderTimeoutError("did not finish within 60s")),
        ("claude-haiku-5-5", ProviderUsageLimitError("You've hit your 5-hour limit")),
        ("claude-haiku-5-5", ProviderAuthError("Invalid API key")),
        (None, ProviderCallError("claude -p exited 1")),
    ],
)
def test_a_timeout_an_account_wide_failure_or_a_failure_on_the_default_is_not_tried_again(
    model: str | None, error: AICallError
) -> None:
    completion = ScriptedCompletion([error, "Five days in Rome"])

    with pytest.raises(type(error)):
        _ask(completion, model)

    assert completion.models == [model]


def test_a_failure_on_the_default_after_a_refusal_is_raised() -> None:
    completion = ScriptedCompletion([ProviderCallError("model not available"), ProviderCallError("signed out")])

    with pytest.raises(ProviderCallError, match="signed out"):
        _ask(completion, "claude-sonnet-5-5")

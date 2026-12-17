from collections.abc import Callable

import httpx
import openai
import pytest
from pydantic import SecretStr

from ai_integration.data_types import AIEffort, AIFailureKind, AIProvider, AIUsage
from ai_integration.effort import EFFORT_LEVELS_BY_ROUTE, EffortRoute
from ai_integration.errors import (
    ProviderAuthError,
    ProviderCallError,
    ProviderTimeoutError,
)
from ai_integration.litellm_call import (
    LiteLLMRequest,
    call_litellm_with,
    litellm_api_base,
    litellm_effort_levels,
    litellm_model_name,
    litellm_reply_from_response,
)

_REQUEST = LiteLLMRequest(
    model="anthropic/claude-haiku-4-5",
    system="You are a classifier.",
    prompt="Classify: invoice overdue",
    api_key=SecretStr("sk-ant-test-key"),
    api_base="https://proxy.example.invalid",
    timeout_seconds=12.5,
    effort=None,
    effort_levels=EFFORT_LEVELS_BY_ROUTE[EffortRoute.LITELLM_ANTHROPIC],
)


def _response(
    content: str | None = "billing",
    *,
    prompt_tokens: int = 150,
    completion_tokens: int = 7,
    cached_tokens: int | None = 30,
    cache_creation_tokens: int | None = 20,
) -> dict[str, object]:
    """A response shaped like litellm's ``ModelResponse.model_dump()``."""
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "prompt_tokens_details": {
                "cached_tokens": cached_tokens,
                "cache_creation_tokens": cache_creation_tokens,
            },
        },
    }


def _recording_completion(
    calls: list[dict[str, object]], response: dict[str, object]
) -> Callable[..., dict[str, object]]:
    def completion(**kwargs: object) -> dict[str, object]:
        calls.append(kwargs)
        return response

    return completion


def _raising_completion(error: Exception) -> Callable[..., dict[str, object]]:
    def completion(**kwargs: object) -> dict[str, object]:
        raise error

    return completion


def _fixed_cost(**kwargs: object) -> float:
    return 0.0021


def _unpriced_cost(**kwargs: object) -> float:
    raise Exception("This model isn't mapped yet")


def test_model_name_is_prefixed_with_the_provider_once() -> None:
    assert (
        litellm_model_name(AIProvider.ANTHROPIC, "claude-haiku-4-5")
        == "anthropic/claude-haiku-4-5"
    )
    assert litellm_model_name(AIProvider.OPENAI, "openai/gpt-x") == "openai/gpt-x"


def test_model_name_on_google_is_prefixed_with_litellms_gemini_api_provider() -> None:
    assert (
        litellm_model_name(AIProvider.GOOGLE, "gemini-3.8-flash")
        == "gemini/gemini-3.8-flash"
    )
    assert (
        litellm_model_name(AIProvider.GOOGLE, "gemini/gemini-4-neon")
        == "gemini/gemini-4-neon"
    )


def test_api_base_on_google_is_the_accounts_endpoint_with_the_gemini_api_version() -> (
    None
):
    """An account names the host root, as agy takes it; litellm adds only /models/... to its base."""
    assert (
        litellm_api_base(AIProvider.GOOGLE, "http://127.0.0.1:4000")
        == "http://127.0.0.1:4000/v1beta"
    )
    assert (
        litellm_api_base(AIProvider.ANTHROPIC, "https://proxy.example.invalid")
        == "https://proxy.example.invalid"
    )
    assert litellm_api_base(AIProvider.GOOGLE, None) is None


def test_call_passes_the_model_key_base_and_messages() -> None:
    calls: list[dict[str, object]] = []

    call_litellm_with(
        _REQUEST,
        completion_function=_recording_completion(calls, _response()),
        cost_function=_fixed_cost,
        effort_levels=(),
    )

    assert calls == [
        {
            "model": "anthropic/claude-haiku-4-5",
            "messages": [
                {"role": "system", "content": "You are a classifier."},
                {"role": "user", "content": "Classify: invoice overdue"},
            ],
            "api_key": "sk-ant-test-key",
            "api_base": "https://proxy.example.invalid",
            "timeout": 12.5,
        }
    ]


def test_call_reports_litellms_cost() -> None:
    reply = call_litellm_with(
        _REQUEST,
        completion_function=_recording_completion([], _response()),
        cost_function=_fixed_cost,
        effort_levels=(),
    )

    assert reply.text == "billing"
    assert reply.cost_usd == 0.0021


def test_call_reports_no_cost_for_an_unpriced_model() -> None:
    reply = call_litellm_with(
        _REQUEST,
        completion_function=_recording_completion([], _response()),
        cost_function=_unpriced_cost,
        effort_levels=(),
    )

    assert reply.text == "billing"
    assert reply.cost_usd is None


def test_call_raises_provider_timeout_on_a_litellm_timeout() -> None:
    timeout = openai.APITimeoutError(
        request=httpx.Request("POST", "https://api.example.invalid")
    )

    with pytest.raises(ProviderTimeoutError, match="12.5s"):
        call_litellm_with(
            _REQUEST,
            completion_function=_raising_completion(timeout),
            cost_function=_fixed_cost,
            effort_levels=(),
        )


def test_call_raises_provider_call_error_on_an_api_error() -> None:
    with pytest.raises(ProviderCallError, match="bad key"):
        call_litellm_with(
            _REQUEST,
            completion_function=_raising_completion(openai.OpenAIError("bad key")),
            cost_function=_fixed_cost,
            effort_levels=(),
        )


def _status_error(
    error_class: type[openai.APIStatusError], status: int, body: str
) -> openai.APIStatusError:
    response = httpx.Response(
        status, request=httpx.Request("POST", "https://api.example.invalid")
    )
    return error_class(body, response=response, body=None)


@pytest.mark.parametrize(
    ("error", "raised", "kind"),
    [
        pytest.param(
            _status_error(
                openai.AuthenticationError,
                401,
                '{"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}',
            ),
            ProviderAuthError,
            AIFailureKind.AUTH,
            id="rejected-key",
        ),
        pytest.param(
            _status_error(
                openai.BadRequestError,
                400,
                '{"type":"error","error":{"type":"invalid_request_error","message":"Your credit balance is too low to access the Anthropic API."}}',
            ),
            ProviderAuthError,
            AIFailureKind.AUTH,
            id="spent-credit-balance",
        ),
        pytest.param(
            _status_error(
                openai.RateLimitError,
                429,
                '{"type":"error","error":{"type":"rate_limit_error","message":"Number of request tokens has exceeded your per-minute rate limit"}}',
            ),
            ProviderCallError,
            AIFailureKind.RATE_LIMIT,
            id="throttled",
        ),
        # litellm raises Anthropic's refusal as a ContextWindowExceededError, a 400 that keeps its wording.
        pytest.param(
            _status_error(
                openai.BadRequestError,
                400,
                'AnthropicError - {"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 214332 tokens > 200000 maximum"}}',
            ),
            ProviderCallError,
            AIFailureKind.CONTEXT_TOO_LONG,
            id="conversation-too-long",
        ),
    ],
)
def test_a_failed_call_raises_the_error_the_providers_answer_names(
    error: openai.APIStatusError, raised: type[ProviderCallError], kind: AIFailureKind
) -> None:
    with pytest.raises(ProviderCallError) as failure:
        call_litellm_with(
            _REQUEST,
            completion_function=_raising_completion(error),
            cost_function=_fixed_cost,
            effort_levels=(),
        )

    assert (type(failure.value), failure.value.kind) == (raised, kind)


def _effort_sent(
    asked: AIEffort | None, levels: tuple[AIEffort, ...]
) -> tuple[object, AIEffort | None]:
    """The reasoning_effort litellm is called with for ``asked`` on a model taking ``levels``, and the effort the reply reports."""
    calls: list[dict[str, object]] = []
    reply = call_litellm_with(
        _REQUEST.model_copy(update={"effort": asked}),
        completion_function=_recording_completion(calls, _response()),
        cost_function=_fixed_cost,
        effort_levels=levels,
    )
    return calls[0].get("reasoning_effort"), reply.effort


def test_call_sends_the_asked_effort_when_the_model_takes_it() -> None:
    assert _effort_sent(AIEffort.HIGH, (AIEffort.LOW, AIEffort.HIGH)) == (
        "high",
        AIEffort.HIGH,
    )


def test_call_sends_effort_off_as_litellms_none() -> None:
    assert _effort_sent(AIEffort.OFF, (AIEffort.OFF, AIEffort.LOW)) == (
        "none",
        AIEffort.OFF,
    )


@pytest.mark.parametrize(
    ("asked", "sent"),
    [
        (AIEffort.OFF, AIEffort.LOW),
        (AIEffort.MINIMAL, AIEffort.LOW),
        (AIEffort.MEDIUM, AIEffort.HIGH),
        (AIEffort.MAX, AIEffort.HIGH),
    ],
)
def test_call_sends_the_effort_clamped_to_the_levels_the_model_takes(
    asked: AIEffort, sent: AIEffort
) -> None:
    assert _effort_sent(asked, (AIEffort.LOW, AIEffort.HIGH)) == (sent.value, sent)


@pytest.mark.parametrize("levels", [(), (AIEffort.LOW,)])
def test_call_naming_no_effort_sends_none(levels: tuple[AIEffort, ...]) -> None:
    assert _effort_sent(None, levels) == (None, None)


def test_call_to_a_model_taking_no_effort_sends_none_and_reports_none() -> None:
    assert _effort_sent(AIEffort.HIGH, ()) == (None, None)


_OPENAI_LEVELS = EFFORT_LEVELS_BY_ROUTE[EffortRoute.LITELLM_OPENAI]


def test_a_model_taking_no_reasoning_effort_takes_no_level() -> None:
    assert (
        litellm_effort_levels(
            _OPENAI_LEVELS,
            takes_reasoning_effort=False,
            model_info={"supports_reasoning": True},
        )
        == ()
    )


def test_a_model_litellm_does_not_know_takes_every_level_of_its_provider() -> None:
    assert (
        litellm_effort_levels(
            _OPENAI_LEVELS, takes_reasoning_effort=True, model_info=None
        )
        == _OPENAI_LEVELS
    )


def test_a_model_takes_the_levels_its_map_does_not_rule_out() -> None:
    levels = litellm_effort_levels(
        _OPENAI_LEVELS,
        takes_reasoning_effort=True,
        model_info={
            "supports_none_reasoning_effort": True,
            "supports_minimal_reasoning_effort": False,
            "supports_low_reasoning_effort": None,
            "supports_xhigh_reasoning_effort": True,
        },
    )

    assert levels == (
        AIEffort.OFF,
        AIEffort.LOW,
        AIEffort.MEDIUM,
        AIEffort.HIGH,
        AIEffort.XHIGH,
    )


def test_a_model_takes_xhigh_and_max_only_where_its_map_says_it_does() -> None:
    levels = litellm_effort_levels(
        EFFORT_LEVELS_BY_ROUTE[EffortRoute.LITELLM_ANTHROPIC],
        takes_reasoning_effort=True,
        model_info={"supports_max_reasoning_effort": True},
    )

    assert AIEffort.XHIGH not in levels
    assert AIEffort.MAX in levels
    assert AIEffort.HIGH in levels


def test_reply_splits_anthropic_cached_tokens_out_of_the_input() -> None:
    reply = litellm_reply_from_response(_response(), cost_usd=None, effort=None)

    assert reply.usage == AIUsage(
        input_tokens=100, output_tokens=7, cache_read_tokens=30, cache_write_tokens=20
    )


def test_reply_counts_openai_cached_input() -> None:
    response = _response(
        prompt_tokens=2000,
        completion_tokens=40,
        cached_tokens=1500,
        cache_creation_tokens=None,
    )

    reply = litellm_reply_from_response(response, cost_usd=None, effort=None)

    assert reply.usage == AIUsage(
        input_tokens=500, output_tokens=40, cache_read_tokens=1500, cache_write_tokens=0
    )


def test_reply_keeps_the_response_as_raw() -> None:
    response = _response()

    assert (
        litellm_reply_from_response(response, cost_usd=None, effort=None).raw
        == response
    )


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(_response(content=None), id="no-content"),
        pytest.param({**_response(), "choices": []}, id="no-choices"),
    ],
)
def test_reply_without_text_raises_provider_call_error(
    response: dict[str, object],
) -> None:
    with pytest.raises(ProviderCallError, match="no text"):
        litellm_reply_from_response(response, cost_usd=None, effort=None)

from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from ai_integration.data_types import AIEffort, AIProvider, AIUsage
from ai_integration.effort import clamp_effort, none_spelled_effort_value
from ai_integration.errors import ProviderCallError, ProviderTimeoutError
from ai_integration.failures import classify_failure_text, provider_call_error

# litellm's prefix for each provider it does not name by the provider's value: it has no google
# provider, and calls the Gemini API on an API key as gemini
_LITELLM_PROVIDER_PREFIXES: Final[Mapping[AIProvider, str]] = MappingProxyType(
    {AIProvider.GOOGLE: "gemini"}
)
# What litellm wants after an account's endpoint: it adds /models/... to a Gemini base itself, and an
# account names the host root, as agy takes it
_LITELLM_API_BASE_SUFFIXES: Final[Mapping[AIProvider, str]] = MappingProxyType(
    {AIProvider.GOOGLE: "/v1beta"}
)
_REASONING_EFFORT_PARAMETER: Final = "reasoning_effort"
# The levels litellm sends a model only when its model map says the model takes them
_OPT_IN_LEVELS: Final = frozenset({AIEffort.XHIGH, AIEffort.MAX})


class LiteLLMRequest(BaseModel):
    """One litellm completion, fully specified."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str = Field(
        description="The provider-prefixed model, e.g. anthropic/claude-haiku-4-5"
    )
    system: str = Field(description="The system prompt")
    prompt: str = Field(description="The user prompt")
    api_key: SecretStr = Field(description="The API key")
    api_base: str | None = Field(
        description="The base URL, for a proxy; None for the provider's own"
    )
    timeout_seconds: float = Field(description="How long the call may take")
    effort: AIEffort | None = Field(
        description="The effort the call asks for; None for the model's default"
    )
    effort_levels: tuple[AIEffort, ...] = Field(
        description="The levels litellm takes for the provider, cheapest first"
    )


class LiteLLMReply(BaseModel):
    """What one litellm completion answered."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(description="The model's answer")
    usage: AIUsage = Field(
        description="Token counts; input_tokens excludes cache reads and writes"
    )
    cost_usd: float | None = Field(
        description="Dollars litellm prices the call at; None when unpriced"
    )
    raw: dict[str, object] = Field(description="The response, as litellm returned it")
    effort: AIEffort | None = Field(
        description="The effort the model was sent; None when it was sent none"
    )


LiteLLMCaller = Callable[[LiteLLMRequest], LiteLLMReply]


class _Message(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: str | None = None


class _Choice(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: _Message


class _PromptTokensDetails(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cached_tokens: int | None = None
    cache_creation_tokens: int | None = None


class _Usage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt_tokens: int = 0
    completion_tokens: int = 0
    prompt_tokens_details: _PromptTokensDetails | None = None


class _Response(BaseModel):
    """A litellm chat completion response, as far as the answer and its usage need it."""

    model_config = ConfigDict(extra="ignore")

    choices: list[_Choice] = Field(default_factory=list)
    usage: _Usage


def litellm_model_name(provider: AIProvider, model: str) -> str:
    """``model`` with its provider prefix, e.g. ``anthropic/claude-haiku-4-5``."""
    prefix = f"{_LITELLM_PROVIDER_PREFIXES.get(provider, provider.value)}/"
    return model if model.startswith(prefix) else f"{prefix}{model}"


def litellm_api_base(provider: AIProvider, api_base: str | None) -> str | None:
    """The base URL litellm is given for an account whose key goes to ``api_base``; None for the provider's own."""
    if api_base is None:
        return None
    return f"{api_base}{_LITELLM_API_BASE_SUFFIXES.get(provider, '')}"


def call_litellm(request: LiteLLMRequest) -> LiteLLMReply:
    # imported here: litellm is large and fetches its price map when imported
    import litellm

    effort_levels: tuple[AIEffort, ...] = ()
    if request.effort is not None:
        provider, _, model = request.model.partition("/")
        supported = litellm.get_supported_openai_params(
            model=model, custom_llm_provider=provider
        )
        effort_levels = litellm_effort_levels(
            request.effort_levels,
            takes_reasoning_effort=_REASONING_EFFORT_PARAMETER in (supported or ()),
            model_info=_answer_or_none(
                litellm.get_model_info, model=model, custom_llm_provider=provider
            ),
        )
    return call_litellm_with(
        request,
        completion_function=litellm.completion,
        cost_function=litellm.completion_cost,
        effort_levels=effort_levels,
    )


def _answer_or_none[T](function: Callable[..., T], **arguments: object) -> T | None:
    try:
        return function(**arguments)
    # litellm raises a bare Exception for a model missing from its map
    except Exception:
        return None


def _is_level_taken(level: AIEffort, flag: object) -> bool:
    return flag is True if level in _OPT_IN_LEVELS else flag is not False


def litellm_effort_levels(
    levels: Sequence[AIEffort],
    *,
    takes_reasoning_effort: bool,
    # the model's entry in litellm's model map; None for a model it does not know
    model_info: Mapping[str, object] | None,
) -> tuple[AIEffort, ...]:
    """The ``levels`` litellm sends a model: none when it takes no reasoning effort, else those its model map does not rule out."""
    if not takes_reasoning_effort:
        return ()
    if model_info is None:
        return tuple(levels)
    return tuple(
        level
        for level in levels
        if _is_level_taken(
            level,
            model_info.get(
                f"supports_{none_spelled_effort_value(level)}_reasoning_effort"
            ),
        )
    )


def call_litellm_with(
    request: LiteLLMRequest,
    *,
    completion_function: Callable[..., object],
    cost_function: Callable[..., float],
    # the levels the model takes, cheapest first
    effort_levels: Sequence[AIEffort],
) -> LiteLLMReply:
    """One completion through ``completion_function``, priced by ``cost_function``, at the effort asked clamped to ``effort_levels``."""
    # imported here: openai is large, and only an API-key call needs it
    from openai import APIStatusError, APITimeoutError, OpenAIError

    effort = (
        clamp_effort(request.effort, effort_levels)
        if request.effort is not None and effort_levels
        else None
    )
    try:
        response = completion_function(
            model=request.model,
            messages=[
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ],
            api_key=request.api_key.get_secret_value(),
            api_base=request.api_base,
            timeout=request.timeout_seconds,
            **(
                {_REASONING_EFFORT_PARAMETER: none_spelled_effort_value(effort)}
                if effort is not None
                else {}
            ),
        )
    except APITimeoutError as e:
        raise ProviderTimeoutError(
            f"{request.model} did not answer within {request.timeout_seconds:g}s"
        ) from e
    except OpenAIError as e:
        status = e.status_code if isinstance(e, APIStatusError) else None
        raise provider_call_error(
            f"{request.model} call failed: {e}",
            classify_failure_text(str(e), status=status),
        ) from e
    cost = _answer_or_none(cost_function, completion_response=response)
    return litellm_reply_from_response(
        response, cost_usd=None if cost is None else float(cost), effort=effort
    )


def _response_as_dict(response: object) -> dict[str, object]:
    if isinstance(response, BaseModel):
        return response.model_dump()
    elif isinstance(response, Mapping):
        return dict(response)
    else:
        return {}


def litellm_reply_from_response(
    response: object, *, cost_usd: float | None, effort: AIEffort | None
) -> LiteLLMReply:
    """The answer, usage and cost of a litellm response; input_tokens excludes cache reads and writes."""
    raw = _response_as_dict(response)
    try:
        parsed = _Response.model_validate(raw)
    except ValidationError as e:
        raise ProviderCallError(
            f"litellm returned a response without the expected shape: {e}"
        ) from e
    content = parsed.choices[0].message.content if parsed.choices else None
    if content is None or not content.strip():
        raise ProviderCallError("litellm returned no text")
    details = parsed.usage.prompt_tokens_details or _PromptTokensDetails()
    cache_read = details.cached_tokens or 0
    cache_write = details.cache_creation_tokens or 0
    usage = AIUsage(
        input_tokens=max(parsed.usage.prompt_tokens - cache_read - cache_write, 0),
        output_tokens=parsed.usage.completion_tokens,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
    )
    return LiteLLMReply(
        text=content, usage=usage, cost_usd=cost_usd, raw=raw, effort=effort
    )

"""One completion or task on an account already resolved, through the runner its credential calls for."""

import contextlib
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Final, assert_never

from ai_integration.ai_accounts import AIAccount, AICredential, AICredentialKind
from ai_integration.codex_models import (
    CODEX_MODEL_PROBE_TIMEOUT_SECONDS,
    CodexAccountModel,
    choose_small_codex_model,
    codex_model_effort_levels,
    read_codex_account_models,
)
from ai_integration.data_types import AIBilling, AIEffort, AIProvider, AIResult
from ai_integration.effort import (
    EFFORT_LEVELS_BY_ROUTE,
    EffortRoute,
    clamp_effort,
    route_effort,
)
from ai_integration.errors import (
    EmptySystemPromptError,
    ModelRequiredError,
    ProviderAuthError,
    ProviderCallError,
    ProviderTimeoutError,
    ProviderUsageLimitError,
)
from ai_integration.failures import provider_call_error
from ai_integration.harnesses.antigravity.runner import AgyRunner
from ai_integration.harnesses.claude.runner import ClaudeRunner, WorkspaceAICredentials
from ai_integration.harnesses.codex.runner import CodexRunner
from ai_integration.harnesses.grok.runner import GrokRunner
from ai_integration.harnesses.pi_coding.runner import PiRunner
from ai_integration.harnesses.runner import (
    HarnessAnswer,
    HarnessCompletion,
    HarnessRunner,
    HarnessTask,
)
from ai_integration.litellm_call import (
    LiteLLMCaller,
    LiteLLMRequest,
    litellm_api_base,
    litellm_model_name,
)

DEFAULT_ANTHROPIC_MODEL: Final = "claude-haiku-4-5"
DEFAULT_OPENAI_API_MODEL: Final = "gpt-5.6-luna"
DEFAULT_GEMINI_API_MODEL: Final = "gemini-3.8-flash"
# pi 0.87.1's default model for each provider a pi account can hold, with this library's small Anthropic and OpenAI defaults
DEFAULT_PI_MODELS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "anthropic": DEFAULT_ANTHROPIC_MODEL,
        "openai": DEFAULT_OPENAI_API_MODEL,
        "ant-ling": "Ring-2.6-1T",
        "cerebras": "gpt-oss-120b",
        "deepseek": "deepseek-v4-pro",
        "fireworks": "accounts/fireworks/models/kimi-k2p6",
        "google": "gemini-3.1-pro-preview",
        "groq": "openai/gpt-oss-120b",
        "kimi-coding": "kimi-for-coding",
        "minimax": "MiniMax-M2.7",
        "minimax-cn": "MiniMax-M2.7",
        "mistral": "devstral-medium-latest",
        "moonshotai": "kimi-k2.6",
        "moonshotai-cn": "kimi-k2.6",
        "nvidia": "nvidia/nemotron-3-super-120b-a12b",
        "opencode": "kimi-k2.6",
        "opencode-go": "kimi-k2.6",
        "openrouter": "moonshotai/kimi-k2.6",
        "qwen-token-plan": "qwen3.7-max",
        "qwen-token-plan-cn": "qwen3.7-max",
        "together": "moonshotai/Kimi-K2.6",
        "vercel-ai-gateway": "zai/glm-5.1",
        "xai": "grok-4.7",
        "xiaomi": "mimo-v2.5-pro",
        "xiaomi-token-plan-ams": "mimo-v2.5-pro",
        "xiaomi-token-plan-cn": "mimo-v2.5-pro",
        "xiaomi-token-plan-sgp": "mimo-v2.5-pro",
        "zai": "glm-5.3",
        "zai-coding-cn": "glm-5.3",
    }
)


def _default_api_model(provider: AIProvider) -> str:
    match provider:
        case AIProvider.ANTHROPIC:
            return DEFAULT_ANTHROPIC_MODEL
        case AIProvider.OPENAI:
            return DEFAULT_OPENAI_API_MODEL
        case AIProvider.GOOGLE:
            return DEFAULT_GEMINI_API_MODEL
        case (
            AIProvider.GROK
            | AIProvider.OPENCODE_GO
            | AIProvider.OPENROUTER
            | AIProvider.API_KEY
        ):
            raise ProviderCallError(f"{provider} has no litellm default model")
        case _ as unreachable:
            assert_never(unreachable)


def _litellm_effort_route(provider: AIProvider) -> EffortRoute:
    match provider:
        case AIProvider.ANTHROPIC:
            return EffortRoute.LITELLM_ANTHROPIC
        case AIProvider.OPENAI:
            return EffortRoute.LITELLM_OPENAI
        case AIProvider.GOOGLE:
            return EffortRoute.LITELLM_GEMINI
        case (
            AIProvider.GROK
            | AIProvider.OPENCODE_GO
            | AIProvider.OPENROUTER
            | AIProvider.API_KEY
        ):
            raise ProviderCallError(f"{provider} is not called through litellm")
        case _ as unreachable:
            assert_never(unreachable)


def _default_pi_model(provider_id: str) -> str:
    model = DEFAULT_PI_MODELS.get(provider_id)
    if model is None:
        raise ModelRequiredError(
            f"pi has no default model for the provider {provider_id!r}; pass model= to call it."
        )
    return model


def _pi_provider_id(account: AIAccount, credential: AICredential) -> str:
    if credential.pi_provider_id is None:
        raise ProviderCallError(
            f"the {credential.kind} credential of {account.label} names no pi provider"
        )
    return credential.pi_provider_id


def _codex_effort(
    effort: AIEffort | None,
    models: Sequence[CodexAccountModel],
    model: str | None,
) -> AIEffort | None:
    """The level a codex run on ``model`` asking for ``effort`` runs at, among the levels the account lists for that model, else codex's."""
    if effort is None:
        return None
    levels = (
        codex_model_effort_levels(models, model)
        or EFFORT_LEVELS_BY_ROUTE[EffortRoute.CODEX]
    )
    return clamp_effort(effort, levels)


def _codex_account_models(
    account: AIAccount, *, timeout_seconds: float
) -> tuple[CodexAccountModel, ...]:
    return read_codex_account_models(
        account.account_dir,
        timeout_seconds=min(CODEX_MODEL_PROBE_TIMEOUT_SECONDS, timeout_seconds),
    )


@contextlib.contextmanager
def _codex_deadline(
    timeout_seconds: float,
) -> Generator[Callable[[], float], None, None]:
    """The seconds left of ``timeout_seconds`` for each codex run of one call; running out raises ``ProviderTimeoutError`` naming ``timeout_seconds``."""
    deadline = time.monotonic() + timeout_seconds
    timed_out = f"codex did not finish within {timeout_seconds:g}s"

    def seconds_left() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise ProviderTimeoutError(timed_out)
        return left

    try:
        yield seconds_left
    except ProviderTimeoutError as e:
        raise ProviderTimeoutError(timed_out) from e


def _complete_on_chatgpt(
    prompt: str,
    *,
    system: str,
    model: str | None,
    effort: AIEffort | None,
    account: AIAccount,
    credential: AICredential,
    timeout_seconds: float,
) -> AIResult:
    """A completion on ``model``, else on the account's newest small model, else on its default; a small model refused falls back to the default.

    A usage limit or a refused credential is not retried: the default model would meet the same account. The model list,
    the small model and the fallback share ``timeout_seconds``.
    """
    runner = CodexRunner(base_url=credential.api_base)

    def complete_on(
        chosen: str | None, models: Sequence[CodexAccountModel], seconds_left: float
    ) -> AIResult:
        answer = runner.complete(
            HarnessCompletion(
                prompt=prompt,
                system=system,
                account_dir=account.account_dir,
                model=chosen,
                effort=_codex_effort(effort, models, chosen),
                timeout_seconds=seconds_left,
            )
        )
        return _ai_result(
            answer, account=account, model=chosen, billing=credential.billing
        )

    with _codex_deadline(timeout_seconds) as seconds_left:
        models = (
            _codex_account_models(account, timeout_seconds=seconds_left())
            if model is None or effort is not None
            else ()
        )
        small = choose_small_codex_model(models) if model is None else None
        try:
            return complete_on(
                model if small is None else small.model, models, seconds_left()
            )
        except ProviderCallError as e:
            if (
                small is None
                or small.is_default
                or isinstance(e, (ProviderUsageLimitError, ProviderAuthError))
            ):
                raise
            small_failure = e
        try:
            return complete_on(None, models, seconds_left())
        except ProviderCallError as e:
            raise provider_call_error(
                f"{small.model}: {small_failure}; the account's default model: {e}",
                e.kind,
            ) from e


def _run_task_on_codex(
    prompt: str,
    *,
    instructions: str | None,
    model: str | None,
    effort: AIEffort | None,
    account: AIAccount,
    credential: AICredential,
    working_dir: Path,
    timeout_seconds: float,
) -> AIResult:
    """A codex task at ``effort`` among the levels the account lists for its model; the model list and the task share ``timeout_seconds``."""
    with _codex_deadline(timeout_seconds) as seconds_left:
        models = (
            _codex_account_models(account, timeout_seconds=seconds_left())
            if effort is not None
            else ()
        )
        answer = CodexRunner(base_url=credential.api_base).run_task(
            HarnessTask(
                prompt=prompt,
                instructions=instructions,
                account_dir=account.account_dir,
                model=model,
                effort=_codex_effort(effort, models, model),
                working_dir=working_dir,
                timeout_seconds=seconds_left(),
            )
        )
    return _ai_result(answer, account=account, model=model, billing=credential.billing)


def complete_on_account(
    prompt: str,
    *,
    system: str,
    model: str | None,
    account: AIAccount,
    credential: AICredential,
    timeout_seconds: float,
    litellm_caller: LiteLLMCaller,
    effort: AIEffort | None,
) -> AIResult:
    # pi runs its own coding-agent prompt in place of an empty one
    if not system.strip():
        raise EmptySystemPromptError(
            "complete() needs a non-empty system prompt that frames the task."
        )
    runner: HarnessRunner
    match credential.kind:
        case (
            AICredentialKind.ANTHROPIC_API_KEY
            | AICredentialKind.OPENAI_API_KEY
            | AICredentialKind.GOOGLE_API_KEY
        ):
            if credential.api_key is None:
                raise ProviderCallError(
                    f"the {credential.kind} credential of {account.label} holds no key"
                )
            api_model = model or _default_api_model(account.provider)
            reply = litellm_caller(
                LiteLLMRequest(
                    model=litellm_model_name(account.provider, api_model),
                    system=system,
                    prompt=prompt,
                    api_key=credential.api_key,
                    api_base=litellm_api_base(account.provider, credential.api_base),
                    timeout_seconds=timeout_seconds,
                    effort=effort,
                    effort_levels=EFFORT_LEVELS_BY_ROUTE[
                        _litellm_effort_route(account.provider)
                    ],
                )
            )
            return AIResult(
                text=reply.text,
                provider=account.provider,
                account_id=account.account_id,
                model=api_model,
                usage=reply.usage,
                billing=credential.billing,
                cost_usd=reply.cost_usd,
                raw=reply.raw,
                effort=reply.effort,
            )
        case AICredentialKind.OPENAI_SIGN_IN:
            return _complete_on_chatgpt(
                prompt,
                system=system,
                model=model,
                effort=effort,
                account=account,
                credential=credential,
                timeout_seconds=timeout_seconds,
            )
        case AICredentialKind.ANTHROPIC_SIGN_IN:
            runner = ClaudeRunner()
            chosen_model = model or DEFAULT_ANTHROPIC_MODEL
            sent_effort = route_effort(effort, EffortRoute.CLAUDE)
        case AICredentialKind.GOOGLE_SIGN_IN:
            runner = AgyRunner()
            chosen_model = model
            sent_effort = route_effort(effort, EffortRoute.AGY)
        case AICredentialKind.GROK_SIGN_IN:
            runner = GrokRunner()
            chosen_model = model
            sent_effort = route_effort(effort, EffortRoute.GROK)
        case AICredentialKind.PI_KEY:
            provider_id = _pi_provider_id(account, credential)
            runner = PiRunner(provider_id=provider_id)
            chosen_model = model or _default_pi_model(provider_id)
            sent_effort = route_effort(effort, EffortRoute.PI)
        case _ as unreachable:
            assert_never(unreachable)
    answer = runner.complete(
        HarnessCompletion(
            prompt=prompt,
            system=system,
            account_dir=account.account_dir,
            model=chosen_model,
            effort=sent_effort,
            timeout_seconds=timeout_seconds,
        )
    )
    return _ai_result(
        answer, account=account, model=chosen_model, billing=credential.billing
    )


def run_task_on_account(
    prompt: str,
    *,
    instructions: str | None,
    model: str | None,
    account: AIAccount,
    credential: AICredential,
    working_dir: Path,
    timeout_seconds: float,
    effort: AIEffort | None,
) -> AIResult:
    runner: HarnessRunner
    match credential.kind:
        case AICredentialKind.OPENAI_API_KEY | AICredentialKind.OPENAI_SIGN_IN:
            return _run_task_on_codex(
                prompt,
                instructions=instructions,
                model=model,
                effort=effort,
                account=account,
                credential=credential,
                working_dir=working_dir,
                timeout_seconds=timeout_seconds,
            )
        case AICredentialKind.ANTHROPIC_API_KEY | AICredentialKind.ANTHROPIC_SIGN_IN:
            api_credentials = (
                WorkspaceAICredentials(
                    api_key=credential.api_key.get_secret_value(),
                    base_url=credential.api_base,
                    oauth_token=None,
                )
                if credential.api_key is not None
                else None
            )
            runner = ClaudeRunner(api_credentials=api_credentials)
            chosen_model = model or DEFAULT_ANTHROPIC_MODEL
            sent_effort = route_effort(effort, EffortRoute.CLAUDE)
        case AICredentialKind.GOOGLE_SIGN_IN | AICredentialKind.GOOGLE_API_KEY:
            runner = AgyRunner(
                gemini_api_key=credential.api_key, gemini_base_url=credential.api_base
            )
            chosen_model = model
            sent_effort = route_effort(effort, EffortRoute.AGY)
        case AICredentialKind.GROK_SIGN_IN:
            runner = GrokRunner()
            chosen_model = model
            sent_effort = route_effort(effort, EffortRoute.GROK)
        case AICredentialKind.PI_KEY:
            provider_id = _pi_provider_id(account, credential)
            runner = PiRunner(provider_id=provider_id)
            chosen_model = model or _default_pi_model(provider_id)
            sent_effort = route_effort(effort, EffortRoute.PI)
        case _ as unreachable:
            assert_never(unreachable)
    answer = runner.run_task(
        HarnessTask(
            prompt=prompt,
            instructions=instructions,
            account_dir=account.account_dir,
            model=chosen_model,
            effort=sent_effort,
            working_dir=working_dir,
            timeout_seconds=timeout_seconds,
        )
    )
    return _ai_result(
        answer, account=account, model=chosen_model, billing=credential.billing
    )


def _ai_result(
    answer: HarnessAnswer, *, account: AIAccount, model: str | None, billing: AIBilling
) -> AIResult:
    """The result of a run of the account's CLI: on the model asked, else the one the CLI reports; the CLI's price
    counts only when the call is billed per token."""
    return AIResult(
        text=answer.text,
        provider=account.provider,
        account_id=account.account_id,
        model=model or answer.model,
        usage=answer.usage,
        billing=billing,
        cost_usd=answer.cost_usd if billing is AIBilling.API_KEY else None,
        raw=answer.raw,
        effort=answer.effort,
    )

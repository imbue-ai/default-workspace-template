"""One completion or task on an account already resolved, through the runner its credential calls for."""

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final, assert_never

from ai_integration.ai_accounts import AIAccount, AICredential, AICredentialKind
from ai_integration.data_types import AIBilling, AIProvider, AIResult
from ai_integration.errors import (
    EmptySystemPromptError,
    ModelRequiredError,
    ProviderCallError,
)
from ai_integration.harnesses.antigravity.runner import AgyRunner
from ai_integration.harnesses.claude.runner import ClaudeRunner, WorkspaceAICredentials
from ai_integration.harnesses.codex.runner import CodexRunner
from ai_integration.harnesses.pi_coding.runner import PiRunner
from ai_integration.harnesses.runner import (
    HarnessAnswer,
    HarnessCompletion,
    HarnessRunner,
    HarnessTask,
    HarnessTaskRunner,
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
        case AIProvider.OPENCODE_GO | AIProvider.OPENROUTER | AIProvider.API_KEY:
            raise ProviderCallError(f"{provider} has no litellm default model")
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


def complete_on_account(
    prompt: str,
    *,
    system: str,
    model: str | None,
    account: AIAccount,
    credential: AICredential,
    timeout_seconds: float,
    litellm_caller: LiteLLMCaller,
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
            )
        case AICredentialKind.ANTHROPIC_SIGN_IN:
            runner, chosen_model = ClaudeRunner(), model or DEFAULT_ANTHROPIC_MODEL
        case AICredentialKind.OPENAI_SIGN_IN:
            runner, chosen_model = CodexRunner(base_url=credential.api_base), model
        case AICredentialKind.GOOGLE_SIGN_IN:
            runner, chosen_model = AgyRunner(), model
        case AICredentialKind.PI_KEY:
            provider_id = _pi_provider_id(account, credential)
            runner = PiRunner(provider_id=provider_id)
            chosen_model = model or _default_pi_model(provider_id)
        case _ as unreachable:
            assert_never(unreachable)
    answer = runner.complete(
        HarnessCompletion(
            prompt=prompt,
            system=system,
            account_dir=account.account_dir,
            model=chosen_model,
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
) -> AIResult:
    runner: HarnessTaskRunner
    match credential.kind:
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
        case AICredentialKind.OPENAI_API_KEY | AICredentialKind.OPENAI_SIGN_IN:
            runner, chosen_model = CodexRunner(base_url=credential.api_base), model
        case AICredentialKind.GOOGLE_SIGN_IN | AICredentialKind.GOOGLE_API_KEY:
            runner = AgyRunner(
                gemini_api_key=credential.api_key, gemini_base_url=credential.api_base
            )
            chosen_model = model
        case AICredentialKind.PI_KEY:
            provider_id = _pi_provider_id(account, credential)
            runner = PiRunner(provider_id=provider_id)
            chosen_model = model or _default_pi_model(provider_id)
        case _ as unreachable:
            assert_never(unreachable)
    answer = runner.run_task(
        HarnessTask(
            prompt=prompt,
            instructions=instructions,
            account_dir=account.account_dir,
            model=chosen_model,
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
    """The result of a run of the account's CLI; the CLI's price counts only when the call is billed per token."""
    return AIResult(
        text=answer.text,
        provider=account.provider,
        account_id=account.account_id,
        model=model,
        usage=answer.usage,
        billing=billing,
        cost_usd=answer.cost_usd if billing is AIBilling.API_KEY else None,
        raw=answer.raw,
    )

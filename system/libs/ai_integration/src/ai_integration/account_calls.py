"""One completion or task on an account already resolved, through the runner its credential calls for."""

import contextlib
import dataclasses
import tempfile
from collections.abc import Generator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final, assert_never

from ai_integration.agy_exec import AgyRunOutcome, agy_complete, agy_run_task
from ai_integration.ai_accounts import AIAccount, AICredential, AICredentialKind
from ai_integration.claude_p import (
    ClaudeCLIError,
    ClaudeCLITimeoutError,
    ClaudeResult,
    WorkspaceAICredentials,
    claude_p_completion,
    claude_p_task,
)
from ai_integration.codex_exec import (
    CODEX_TASK_SANDBOX,
    CodexExecOutcome,
    CodexSandboxMode,
    run_codex_exec,
)
from ai_integration.data_types import AIBilling, AIProvider, AIResult, AIUsage
from ai_integration.errors import (
    EmptySystemPromptError,
    ModelRequiredError,
    ProviderCallError,
    ProviderTimeoutError,
)
from ai_integration.grok_exec import GrokRunOutcome, grok_complete, grok_run_task
from ai_integration.litellm_call import (
    LiteLLMCaller,
    LiteLLMRequest,
    litellm_api_base,
    litellm_model_name,
)
from ai_integration.pi_exec import PiRunOutcome, pi_complete, pi_run_task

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
            chosen_model = model or _default_api_model(account.provider)
            reply = litellm_caller(
                LiteLLMRequest(
                    model=litellm_model_name(account.provider, chosen_model),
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
                model=chosen_model,
                usage=reply.usage,
                billing=credential.billing,
                cost_usd=reply.cost_usd,
                raw=reply.raw,
            )
        case AICredentialKind.ANTHROPIC_SIGN_IN:
            chosen_model = model or DEFAULT_ANTHROPIC_MODEL
            with _claude_failures_as_ai_errors():
                result = claude_p_completion(
                    prompt,
                    system=system,
                    model=chosen_model,
                    strip_mngr_agent_vars=True,
                    account_dir=str(account.account_dir),
                    timeout_seconds=timeout_seconds,
                    is_prompt_text_outside_argv=True,
                )
            return ai_result_from_claude(
                result, account=account, model=chosen_model, billing=credential.billing
            )
        case AICredentialKind.OPENAI_SIGN_IN:
            with tempfile.TemporaryDirectory(
                prefix="codex_exec_completion_"
            ) as isolated_dir:
                outcome = run_codex_exec(
                    f"{system}\n\n{prompt}",
                    account_dir=account.account_dir,
                    model=model,
                    sandbox_mode=CodexSandboxMode.READ_ONLY,
                    working_dir=Path(isolated_dir),
                    timeout_seconds=timeout_seconds,
                    base_url=credential.api_base,
                )
            return ai_result_from_codex(
                outcome, account=account, model=model, billing=credential.billing
            )
        case AICredentialKind.GOOGLE_SIGN_IN:
            agy_outcome = agy_complete(
                prompt,
                system=system,
                model=model,
                account_dir=account.account_dir,
                timeout_seconds=timeout_seconds,
            )
            return ai_result_from_agy(
                agy_outcome, account=account, model=model, billing=credential.billing
            )
        case AICredentialKind.GROK_SIGN_IN:
            grok_outcome = grok_complete(
                prompt,
                system=system,
                model=model,
                account_dir=account.account_dir,
                timeout_seconds=timeout_seconds,
            )
            return ai_result_from_grok(
                grok_outcome, account=account, model=model, billing=credential.billing
            )
        case AICredentialKind.PI_KEY:
            provider_id = _pi_provider_id(account, credential)
            chosen_model = model or _default_pi_model(provider_id)
            pi_outcome = pi_complete(
                prompt,
                system=system,
                provider_id=provider_id,
                model=chosen_model,
                account_dir=account.account_dir,
                timeout_seconds=timeout_seconds,
            )
            return ai_result_from_pi(
                pi_outcome,
                account=account,
                model=chosen_model,
                billing=credential.billing,
            )
        case _ as unreachable:
            assert_never(unreachable)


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
    match credential.kind:
        case AICredentialKind.ANTHROPIC_API_KEY | AICredentialKind.ANTHROPIC_SIGN_IN:
            chosen_model = model or DEFAULT_ANTHROPIC_MODEL
            api_credentials = (
                WorkspaceAICredentials(
                    api_key=credential.api_key.get_secret_value(),
                    base_url=credential.api_base,
                    oauth_token=None,
                )
                if credential.api_key is not None
                else None
            )
            with _claude_failures_as_ai_errors():
                result = claude_p_task(
                    prompt,
                    append_system=instructions,
                    model=chosen_model,
                    strip_mngr_agent_vars=True,
                    account_dir=str(account.account_dir),
                    api_credentials=api_credentials,
                    cwd=str(working_dir),
                    timeout_seconds=timeout_seconds,
                    is_prompt_text_outside_argv=True,
                )
            return ai_result_from_claude(
                result, account=account, model=chosen_model, billing=credential.billing
            )
        case AICredentialKind.OPENAI_API_KEY | AICredentialKind.OPENAI_SIGN_IN:
            outcome = run_codex_exec(
                f"{instructions}\n\n{prompt}" if instructions else prompt,
                account_dir=account.account_dir,
                model=model,
                sandbox_mode=CODEX_TASK_SANDBOX,
                working_dir=working_dir,
                timeout_seconds=timeout_seconds,
                base_url=credential.api_base,
            )
            return ai_result_from_codex(
                outcome, account=account, model=model, billing=credential.billing
            )
        case AICredentialKind.GOOGLE_SIGN_IN | AICredentialKind.GOOGLE_API_KEY:
            agy_outcome = agy_run_task(
                prompt,
                instructions=instructions,
                model=model,
                account_dir=account.account_dir,
                gemini_api_key=credential.api_key,
                gemini_base_url=credential.api_base,
                working_dir=working_dir,
                timeout_seconds=timeout_seconds,
            )
            return ai_result_from_agy(
                agy_outcome, account=account, model=model, billing=credential.billing
            )
        case AICredentialKind.GROK_SIGN_IN:
            grok_outcome = grok_run_task(
                prompt,
                instructions=instructions,
                model=model,
                account_dir=account.account_dir,
                working_dir=working_dir,
                timeout_seconds=timeout_seconds,
            )
            return ai_result_from_grok(
                grok_outcome, account=account, model=model, billing=credential.billing
            )
        case AICredentialKind.PI_KEY:
            provider_id = _pi_provider_id(account, credential)
            chosen_model = model or _default_pi_model(provider_id)
            pi_outcome = pi_run_task(
                prompt,
                instructions=instructions,
                provider_id=provider_id,
                model=chosen_model,
                account_dir=account.account_dir,
                working_dir=working_dir,
                timeout_seconds=timeout_seconds,
            )
            return ai_result_from_pi(
                pi_outcome,
                account=account,
                model=chosen_model,
                billing=credential.billing,
            )
        case _ as unreachable:
            assert_never(unreachable)


def ai_result_from_claude(
    result: ClaudeResult, *, account: AIAccount, model: str, billing: AIBilling
) -> AIResult:
    """The result of a ``claude -p`` run; its cost counts only when the call is billed per token."""
    return AIResult(
        text=result.text,
        provider=account.provider,
        account_id=account.account_id,
        model=model,
        usage=AIUsage(**dataclasses.asdict(result.usage)),
        billing=billing,
        cost_usd=result.cost_usd if billing is AIBilling.API_KEY else None,
        raw=result.raw,
    )


def ai_result_from_codex(
    outcome: CodexExecOutcome,
    *,
    account: AIAccount,
    model: str | None,
    billing: AIBilling,
) -> AIResult:
    """The result of a ``codex exec`` run, which reports no cost."""
    return AIResult(
        text=outcome.text,
        provider=account.provider,
        account_id=account.account_id,
        model=model,
        usage=outcome.usage,
        billing=billing,
        cost_usd=None,
        raw={"events": outcome.events},
    )


def ai_result_from_pi(
    outcome: PiRunOutcome, *, account: AIAccount, model: str, billing: AIBilling
) -> AIResult:
    """The result of a ``pi`` run; its cost counts only when the call is billed per token."""
    return AIResult(
        text=outcome.text,
        provider=account.provider,
        account_id=account.account_id,
        model=model,
        usage=outcome.usage,
        billing=billing,
        cost_usd=outcome.cost_usd if billing is AIBilling.API_KEY else None,
        raw={"events": outcome.events},
    )


def ai_result_from_agy(
    outcome: AgyRunOutcome,
    *,
    account: AIAccount,
    model: str | None,
    billing: AIBilling,
) -> AIResult:
    """The result of an ``agy`` run, which reports no cost."""
    return AIResult(
        text=outcome.text,
        provider=account.provider,
        account_id=account.account_id,
        model=model,
        usage=outcome.usage,
        billing=billing,
        cost_usd=None,
        raw=outcome.envelope,
    )


def ai_result_from_grok(
    outcome: GrokRunOutcome,
    *,
    account: AIAccount,
    model: str | None,
    billing: AIBilling,
) -> AIResult:
    """The result of a ``grok -p`` run on a sign-in, which has no dollar cost; the model is the one grok reports when the call named none."""
    return AIResult(
        text=outcome.text,
        provider=account.provider,
        account_id=account.account_id,
        model=model or outcome.model,
        usage=outcome.usage,
        billing=billing,
        cost_usd=None,
        raw=outcome.envelope,
    )


@contextlib.contextmanager
def _claude_failures_as_ai_errors() -> Generator[None, None, None]:
    try:
        yield
    except ClaudeCLITimeoutError as e:
        raise ProviderTimeoutError(str(e)) from e
    except ClaudeCLIError as e:
        raise ProviderCallError(str(e)) from e
    except OSError as e:
        raise ProviderCallError(f"could not start claude: {e}") from e

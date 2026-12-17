from pathlib import Path
from typing import Final

from ai_integration.account_calls import complete_on_account, run_task_on_account
from ai_integration.account_index import find_accounts_root
from ai_integration.ai_accounts import (
    AIAccount,
    list_ai_accounts,
    list_ai_providers,
    pin_anthropic_key_of_account,
    read_ai_credential,
    resolve_ai_account,
    resolve_anthropic_pin_account,
    resolve_provider_account,
)
from ai_integration.data_types import (
    AIAccountListing,
    AIEffort,
    AIProvider,
    AIProviderListing,
    AIResult,
)
from ai_integration.effort import parse_effort
from ai_integration.errors import AccountAndProviderBothNamedError
from ai_integration.harnesses.claude.runner import ANTHROPIC_ENV_SNAPSHOT_PATH
from ai_integration.litellm_call import call_litellm

DEFAULT_COMPLETION_TIMEOUT_SECONDS: Final = 300.0
DEFAULT_TASK_TIMEOUT_SECONDS: Final = 1800.0


def complete(
    prompt: str,
    *,
    system: str,
    model: str | None = None,
    account: str | None = None,
    provider: AIProvider | str | None = None,
    timeout_seconds: float = DEFAULT_COMPLETION_TIMEOUT_SECONDS,
    effort: AIEffort | str | None = None,
) -> AIResult:
    """One completion, on the named account, else the named provider's, else the workspace's default; tool-less except on a ChatGPT or Google sign-in.

    ``effort`` runs at that level, else the next one up the provider takes, else its highest, reported as
    ``AIResult.effort``; None leaves the model's default, except on a pi account, which then runs with thinking off.
    """
    asked_effort = parse_effort(effort)
    resolved = _resolve_call_account(account, provider)
    credential = read_ai_credential(
        resolved, anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH
    )
    return complete_on_account(
        prompt,
        system=system,
        model=model,
        account=resolved,
        credential=credential,
        timeout_seconds=timeout_seconds,
        litellm_caller=call_litellm,
        effort=asked_effort,
    )


def run_task(
    prompt: str,
    *,
    instructions: str | None = None,
    model: str | None = None,
    account: str | None = None,
    provider: AIProvider | str | None = None,
    cwd: Path | str | None = None,
    timeout_seconds: float = DEFAULT_TASK_TIMEOUT_SECONDS,
    effort: AIEffort | str | None = None,
) -> AIResult:
    """One agentic task with tools and file access in ``cwd``, on the named account, else the named provider's, else the default.

    ``effort`` runs at that level, else the next one up the provider takes, else its highest, reported as
    ``AIResult.effort``; None leaves the model's default.
    """
    asked_effort = parse_effort(effort)
    resolved = _resolve_call_account(account, provider)
    credential = read_ai_credential(
        resolved, anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH
    )
    return run_task_on_account(
        prompt,
        instructions=instructions,
        model=model,
        account=resolved,
        credential=credential,
        working_dir=Path(cwd) if cwd is not None else Path.cwd(),
        timeout_seconds=timeout_seconds,
        effort=asked_effort,
    )


def list_accounts() -> list[AIAccountListing]:
    """The workspace's accounts, with the default marked and how a call on each is billed."""
    return list_ai_accounts(
        find_accounts_root(), anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH
    )


def list_providers() -> list[AIProviderListing]:
    """The providers a call can name with ``provider=``, each with the account such a call runs on."""
    return list_ai_providers(
        find_accounts_root(), anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH
    )


def _resolve_call_account(
    account: str | None, provider: AIProvider | str | None
) -> AIAccount:
    if account is not None and provider is not None:
        raise AccountAndProviderBothNamedError(
            f"Pass account= or provider=, not both (got account={account!r}, provider={str(provider)!r})."
        )
    if provider is not None:
        return resolve_provider_account(provider, find_accounts_root())
    return resolve_ai_account(account, find_accounts_root())


def pin_anthropic_key(account: str | None = None) -> str:
    """Snapshot the API key of the named account, else of the one a ``provider="anthropic"`` call runs on, for every Anthropic call from code; returns the snapshot's path."""
    return pin_anthropic_key_of_account(
        resolve_anthropic_pin_account(account, find_accounts_root()),
        anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH,
    )

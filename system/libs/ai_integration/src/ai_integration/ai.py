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
from ai_integration.call_log import CallKind, CallLogWriter, CallRecord, resolve_caller
from ai_integration.claude_p import ANTHROPIC_ENV_SNAPSHOT_PATH
from ai_integration.data_types import (
    AIAccountListing,
    AIProvider,
    AIProviderListing,
    AIResult,
)
from ai_integration.errors import AccountAndProviderBothNamedError
from ai_integration.litellm_call import call_litellm

DEFAULT_COMPLETION_TIMEOUT_SECONDS: Final = 300.0
DEFAULT_TASK_TIMEOUT_SECONDS: Final = 1800.0
# Writes every call's line to the call log; it holds whether this process has warned that it cannot.
_CALL_LOG_WRITER: Final = CallLogWriter()


def complete(
    prompt: str,
    *,
    system: str,
    model: str | None = None,
    account: str | None = None,
    provider: AIProvider | str | None = None,
    timeout_seconds: float = DEFAULT_COMPLETION_TIMEOUT_SECONDS,
    caller: str | None = None,
) -> AIResult:
    """One completion, on the named account, else the named provider's, else the workspace's default; tool-less except on a ChatGPT or Google sign-in.

    Every call, failed or not, appends one line to the call log, naming ``caller`` (else ``$AI_CALLER``, the supervisord program, or the script).
    """
    record = CallRecord(
        kind=CallKind.COMPLETE, caller=resolve_caller(caller), model=model
    )
    error: BaseException | None = None
    try:
        resolved = _resolve_call_account(account, provider)
        record.account_id, record.provider = resolved.account_id, str(resolved.provider)
        credential = read_ai_credential(
            resolved, anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH
        )
        record.billing = credential.billing
        record.result = complete_on_account(
            prompt,
            system=system,
            model=model,
            account=resolved,
            credential=credential,
            timeout_seconds=timeout_seconds,
            litellm_caller=call_litellm,
        )
        return record.result
    except BaseException as exc:
        error = exc
        raise
    finally:
        _CALL_LOG_WRITER.write(record, error)


def run_task(
    prompt: str,
    *,
    instructions: str | None = None,
    model: str | None = None,
    account: str | None = None,
    provider: AIProvider | str | None = None,
    cwd: Path | str | None = None,
    timeout_seconds: float = DEFAULT_TASK_TIMEOUT_SECONDS,
    caller: str | None = None,
) -> AIResult:
    """One agentic task with tools and file access in ``cwd``, on the named account, else the named provider's, else the default.

    Every call, failed or not, appends one line to the call log, naming ``caller`` (else ``$AI_CALLER``, the supervisord program, or the script).
    """
    record = CallRecord(kind=CallKind.TASK, caller=resolve_caller(caller), model=model)
    error: BaseException | None = None
    try:
        resolved = _resolve_call_account(account, provider)
        record.account_id, record.provider = resolved.account_id, str(resolved.provider)
        credential = read_ai_credential(
            resolved, anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH
        )
        record.billing = credential.billing
        record.result = run_task_on_account(
            prompt,
            instructions=instructions,
            model=model,
            account=resolved,
            credential=credential,
            working_dir=Path(cwd) if cwd is not None else Path.cwd(),
            timeout_seconds=timeout_seconds,
        )
        return record.result
    except BaseException as exc:
        error = exc
        raise
    finally:
        _CALL_LOG_WRITER.write(record, error)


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

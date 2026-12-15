"""A one-shot completion through ai_integration on the model it defaults to for the account, for every tier."""

import time
from pathlib import Path
from typing import Final

from ai_integration.account_calls import complete_on_account
from ai_integration.ai_accounts import read_ai_credential
from ai_integration.ai_accounts import resolve_ai_account
from ai_integration.claude_p import ANTHROPIC_ENV_SNAPSHOT_PATH
from ai_integration.errors import AICallError
from ai_integration.errors import ProviderTimeoutError
from ai_integration.litellm_call import LiteLLMCaller
from ai_integration.litellm_call import call_litellm
from loguru import logger as _loguru_logger
from pydantic import Field

from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier
from imbue.imbue_common.frozen_model import FrozenModel

logger = _loguru_logger

_SLOW_WARNING_SECONDS: Final = 15.0


class AccountDefaultOneShotCompletion(OneShotCompletion, FrozenModel):
    """Runs the completion a call from code naming the account of ``account_dir`` runs, the account resolved from
    the index beside that folder.

    The tier and the thinking allowance are ignored. On a Google sign-in the call is an agy agent turn, which keeps
    the tools that need no approval, such as fetching web pages.
    """

    litellm_caller: LiteLLMCaller = Field(
        default=call_litellm, description="Answers a call on an account whose API key the library sends to litellm"
    )

    def complete(
        self,
        account_dir: Path,
        system_prompt: str,
        prompt: str,
        *,
        model_tier: OneShotModelTier,
        thinking_token_allowance: int | None,
        timeout_seconds: float,
    ) -> str:
        started_at = time.monotonic()
        try:
            account = resolve_ai_account(account_dir.name, account_dir.parent)
            result = complete_on_account(
                prompt,
                system=system_prompt,
                model=None,
                account=account,
                credential=read_ai_credential(account, anthropic_snapshot_path=ANTHROPIC_ENV_SNAPSHOT_PATH),
                timeout_seconds=timeout_seconds,
                litellm_caller=self.litellm_caller,
            )
        # Ahead of OSError, which a ProviderTimeoutError (a TimeoutError) also is.
        except ProviderTimeoutError as e:
            raise OneShotCompletionTimeoutError(str(e)) from e
        except AICallError as e:
            raise OneShotCompletionError(str(e)) from e
        except OSError as e:
            raise OneShotCompletionError(f"the one-shot call on {account_dir} could not run: {e}") from e
        elapsed_seconds = time.monotonic() - started_at
        if elapsed_seconds > _SLOW_WARNING_SECONDS:
            logger.warning("{} one-shot completion took {:.1f}s", account.provider, elapsed_seconds)
        return result.text

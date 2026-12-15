"""A one-shot completion through ai_integration's ``complete()`` on the chat's account, on the model it defaults to."""

import time
from pathlib import Path
from typing import Final

from ai_integration.ai import complete
from ai_integration.errors import AICallError
from ai_integration.errors import ProviderTimeoutError
from loguru import logger as _loguru_logger

from imbue.chat.harnesses.one_shot import OneShotCompletion
from imbue.chat.harnesses.one_shot import OneShotCompletionError
from imbue.chat.harnesses.one_shot import OneShotCompletionTimeoutError
from imbue.chat.harnesses.one_shot import OneShotModelTier

logger = _loguru_logger

_SLOW_WARNING_SECONDS: Final = 15.0


class AccountDefaultOneShotCompletion(OneShotCompletion):
    """``complete(account=<the folder's name>)``; the tier and the thinking allowance are ignored.

    On a Google sign-in the call is an agy agent turn, which keeps the tools that need no approval, such as fetching
    web pages.
    """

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
            result = complete(prompt, system=system_prompt, account=account_dir.name, timeout_seconds=timeout_seconds)
        # Ahead of OSError, which a ProviderTimeoutError (a TimeoutError) also is.
        except ProviderTimeoutError as e:
            raise OneShotCompletionTimeoutError(str(e)) from e
        except AICallError as e:
            raise OneShotCompletionError(str(e)) from e
        except OSError as e:
            raise OneShotCompletionError(f"the one-shot call on {account_dir} could not run: {e}") from e
        elapsed_seconds = time.monotonic() - started_at
        if elapsed_seconds > _SLOW_WARNING_SECONDS:
            logger.warning("{} one-shot completion took {:.1f}s", result.provider, elapsed_seconds)
        return result.text

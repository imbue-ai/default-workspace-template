"""The call the chat asks a model one question with, outside any chat's transcript."""

import time
from typing import Final
from typing import Protocol
from typing import runtime_checkable

from ai_integration.data_types import AIEffort
from ai_integration.data_types import AIResult
from ai_integration.errors import ProviderAuthError
from ai_integration.errors import ProviderCallError
from ai_integration.errors import ProviderUsageLimitError
from loguru import logger as _loguru_logger

logger = _loguru_logger

_SLOW_COMPLETION_SECONDS: Final[float] = 15.0


@runtime_checkable
class Completion(Protocol):
    """``ai_integration.ai.complete`` as the chat calls it: one answer on the named account, paid for by it."""

    def __call__(
        self,
        prompt: str,
        *,
        system: str,
        model: str | None = None,
        account: str | None = None,
        timeout_seconds: float = ...,
        effort: AIEffort | str | None = None,
    ) -> AIResult: ...


def complete_on_model_or_default(
    completion: Completion,
    prompt: str,
    *,
    system: str,
    model: str | None,
    account: str,
    effort: AIEffort,
    timeout_seconds: float,
) -> AIResult:
    """The answer on ``model``, else, when the account refuses it, on the model ``completion`` picks for the account.

    Both attempts share ``timeout_seconds``. A timeout, a usage limit or a refused credential is not tried again:
    the default model would wait as long, or meet the same account. Raises what ``completion`` raises.
    """
    started_at = time.monotonic()
    try:
        result = completion(
            prompt, system=system, model=model, account=account, effort=effort, timeout_seconds=timeout_seconds
        )
    except ProviderCallError as e:
        seconds_left = timeout_seconds - (time.monotonic() - started_at)
        if model is None or seconds_left <= 0 or isinstance(e, (ProviderUsageLimitError, ProviderAuthError)):
            raise
        logger.info("Account {} refused {}; asking the model it defaults to: {}", account, model, e)
        result = completion(
            prompt, system=system, model=None, account=account, effort=effort, timeout_seconds=seconds_left
        )
    elapsed_seconds = time.monotonic() - started_at
    if elapsed_seconds > _SLOW_COMPLETION_SECONDS:
        logger.warning(
            "A {} completion on {} took {:.1f}s", result.provider, result.model or "the default model", elapsed_seconds
        )
    return result

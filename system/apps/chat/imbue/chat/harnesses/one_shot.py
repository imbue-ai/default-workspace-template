"""Asking a harness one question on a chat's own account, outside the chat.

The chat app sometimes needs a model's answer about a chat -- its name, the replies to suggest
under its last message -- that must not land in the chat's transcript or spend its context. A
harness that can answer one prompt headlessly registers a ``OneShotCompletion`` on its
``HarnessSpec``; the answer is paid for by the account the chat already runs on, since a
workspace has no model access of its own.

Each harness's completion only names the models to ask, in order (``candidates``); the CLI runs
through the harness's runner in ``ai_integration``, which a call from code runs on too, and a
failure is the library's ``AICallError``.
"""

import time
from abc import ABC
from abc import abstractmethod
from collections.abc import Sequence
from enum import auto
from pathlib import Path
from typing import Final

from ai_integration.errors import AICallError
from ai_integration.errors import ProviderAuthError
from ai_integration.errors import ProviderCallError
from ai_integration.errors import ProviderTimeoutError
from ai_integration.errors import ProviderUsageLimitError
from ai_integration.harnesses.runner import HarnessCompletion
from ai_integration.harnesses.runner import HarnessRunner
from loguru import logger as _loguru_logger
from pydantic import ConfigDict
from pydantic import Field

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure

logger = _loguru_logger

_SLOW_WARNING_SECONDS: Final = 15.0


@pure
def describe_model_name(model: str | None) -> str:
    """A model named by its id, None meaning the account's default, as a failure names it."""
    return model or "default model"


class OneShotModelTier(LowerCaseStrEnum):
    """How large a model a question is asked of. Each harness names its own model for a tier."""

    # The harness's smallest model: a one-line answer about one message.
    SMALL = auto()
    # A mid-sized model, smaller than the one a chat usually runs on: a judgement over a stretch of conversation.
    MEDIUM = auto()


class OneShotCompletion(ABC):
    """Answers one prompt on an account with a model of the size asked for, with no tools and no session left behind."""

    @abstractmethod
    def complete(
        self,
        account_dir: Path,
        system_prompt: str,
        prompt: str,
        *,
        model_tier: OneShotModelTier,
        # How many tokens the model may think for before it answers; None for an answer with no thinking.
        thinking_token_allowance: int | None,
        # How long the harness's CLI may take over one model before the call gives up on it.
        timeout_seconds: float,
    ) -> str:
        """The model's answer text. Raises ``AICallError`` when the call fails, and its ``ProviderTimeoutError``
        when the CLI did not answer within ``timeout_seconds``."""


class OneShotCandidate(FrozenModel):
    """One model a question is asked of, and the runner that asks it."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    runner: HarnessRunner = Field(description="The harness's runner, set up for this model")
    model: str | None = Field(description="The model; None for the account's default")


class HarnessOneShotCompletion(OneShotCompletion):
    """Asks each of a harness's candidate models in turn, until one answers."""

    @abstractmethod
    def candidates(
        self, account_dir: Path, model_tier: OneShotModelTier, thinking_token_allowance: int | None
    ) -> Sequence[OneShotCandidate]:
        """The models to ask on the account at ``account_dir``, in order; never empty."""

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
        """The answer of the first candidate that gives one.

        A timeout, a usage limit and a refused credential end the call at once: another model on the same
        account would wait as long, or fail the same way. Any other failure moves on to the next candidate,
        and the error raised once none answers names each one's failure.
        """
        failures: list[str] = []
        for candidate in self.candidates(account_dir, model_tier, thinking_token_allowance):
            started_at = time.monotonic()
            try:
                answer = candidate.runner.complete(
                    HarnessCompletion(
                        prompt=prompt,
                        system=system_prompt,
                        account_dir=account_dir,
                        model=candidate.model,
                        timeout_seconds=timeout_seconds,
                    )
                )
            except (ProviderTimeoutError, ProviderUsageLimitError, ProviderAuthError):
                raise
            # OSError: a runner's scratch directory could not be made, before its CLI ran.
            except (AICallError, OSError) as e:
                logger.info("One-shot completion on {} failed: {}", describe_model_name(candidate.model), e)
                failures.append(f"{describe_model_name(candidate.model)}: {e}")
                continue
            elapsed_seconds = time.monotonic() - started_at
            if elapsed_seconds > _SLOW_WARNING_SECONDS:
                logger.warning("{} one-shot completion took {:.1f}s", type(self).__name__, elapsed_seconds)
            return answer.text.strip()
        raise ProviderCallError("; ".join(failures))

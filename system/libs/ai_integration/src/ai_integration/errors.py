from typing import Final

SIGN_IN_ADVICE: Final = "sign in to an AI provider to call a model from code."


class AICallError(Exception):
    """A model call from code could not be made, or did not succeed."""


class NoUsableAccountError(AICallError):
    """No signed-in account can serve the call."""


class UnsupportedProviderError(AICallError):
    """The account or provider named is of a type code cannot call."""

    def __init__(self, lane: str, message: str) -> None:
        self.lane = lane
        super().__init__(message)


class AccountAndProviderBothNamedError(AICallError, ValueError):
    """A call named both an account and a provider."""


class EmptySystemPromptError(AICallError, ValueError):
    """A completion was given no system prompt to frame it."""


class UnknownEffortError(AICallError, ValueError):
    """A call named an effort that is not one of ``AIEffort``'s values."""


class ModelRequiredError(AICallError):
    """The call names no model and its provider has no default one."""


class ProviderCallError(AICallError):
    """The provider's CLI or API ran and failed, or gave no answer."""


class ProviderTimeoutError(AICallError, TimeoutError):
    """The call did not finish within its timeout."""

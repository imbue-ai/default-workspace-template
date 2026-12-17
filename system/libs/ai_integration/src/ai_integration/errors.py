from typing import Final

from ai_integration.data_types import AIFailureKind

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

    def __init__(self, message: str, *, kind: AIFailureKind | None = None) -> None:
        # Why the call failed; None when the provider's answer does not say
        self.kind = kind
        super().__init__(message)


class ProviderUsageLimitError(ProviderCallError):
    """The account's plan has run out of usage; another account can answer until it lifts."""

    def __init__(self, message: str) -> None:
        super().__init__(message, kind=AIFailureKind.USAGE_LIMIT)


class ProviderAuthError(ProviderCallError):
    """The account's credential was refused, or the entitlement behind it is spent."""

    def __init__(self, message: str) -> None:
        super().__init__(message, kind=AIFailureKind.AUTH)


class ProviderTimeoutError(AICallError, TimeoutError):
    """The call did not finish within its timeout."""

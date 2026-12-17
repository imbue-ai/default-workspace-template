from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AIProvider(StrEnum):
    """The kind of account a call runs on; the value is the chat app's lane id."""

    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE = "google"
    GROK = "grok"
    OPENCODE_GO = "opencode-go"
    OPENROUTER = "openrouter"
    API_KEY = "api-key"


class AIEffort(StrEnum):
    """How hard the model thinks before it answers, cheapest first; a call runs at the level asked, else the next one up its provider takes, else the highest."""

    OFF = "off"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


class AIBilling(StrEnum):
    """How a call is paid for."""

    SUBSCRIPTION = "subscription"
    API_KEY = "api_key"


class AIFailureKind(StrEnum):
    """Why a model call failed, as far as the provider's answer says."""

    # The credential was refused, or the entitlement behind it (a credit balance, a key's
    # budget) is spent: different credentials are the way forward.
    AUTH = "auth"
    # The account's plan has run out (a 5-hour, weekly or monthly limit) rather than being
    # throttled: it lifts on its own, and another account can answer meanwhile.
    USAGE_LIMIT = "usage_limit"
    RATE_LIMIT = "rate_limit"
    # The conversation is too long for the model's context, so trying again fails the same way.
    CONTEXT_TOO_LONG = "context_too_long"
    INVALID_REQUEST = "invalid_request"
    PERMISSION = "permission"
    NOT_FOUND = "not_found"
    REQUEST_TOO_LARGE = "request_too_large"
    # The provider's servers failed, not the request.
    API_ERROR = "api_error"
    OVERLOADED = "overloaded"


class AIAccountListing(BaseModel):
    """One row of the workspace's accounts, as the skill lists them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    account_id: str = Field(description="The account's id")
    lane: str = Field(
        description="The chat app's lane id, e.g. anthropic, openai, google"
    )
    label: str = Field(
        description="The account's label as the chat's picker shows it: the user's name for it, else its provider's, numbered, with its harness, e.g. Anthropic 2 (Claude Code); without the harness on a lane the library does not know"
    )
    is_supported: bool = Field(
        description="Whether the library knows how to call this account's type"
    )
    is_default: bool = Field(
        description="Whether a call that names no account or provider runs on this one"
    )
    billing: AIBilling | None = Field(
        description="How a call on this account is billed; None when code cannot call it"
    )


class AIProviderListing(BaseModel):
    """One provider a call can name with ``provider=``, with the account such a call runs on."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: AIProvider = Field(description="The value to pass as provider=")
    label: str = Field(
        description="The provider's name as the chat shows it, e.g. OpenAI; on the api-key lane, the key provider of that account, e.g. Groq"
    )
    account_id: str = Field(description="The account a call with provider= runs on")
    billing: AIBilling = Field(description="How a call on that account is billed")
    is_default: bool = Field(
        description="Whether that account is the one a call that names no account or provider runs on"
    )


class AIUsage(BaseModel):
    """Token counts of one model call."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input_tokens: int = Field(
        description="Input tokens, excluding cache reads and writes"
    )
    output_tokens: int = Field(description="Output tokens")
    cache_read_tokens: int = Field(
        default=0, description="Input tokens read from the prompt cache"
    )
    cache_write_tokens: int = Field(
        default=0, description="Input tokens written to the prompt cache"
    )


class AIResult(BaseModel):
    """The answer to one model call from code."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(description="The model's answer")
    provider: AIProvider = Field(description="The kind of account the call ran on")
    account_id: str = Field(description="The account the call ran on")
    model: str | None = Field(
        description="The model that ran; None when the account's default ran unreported"
    )
    usage: AIUsage | None = Field(
        description="Token counts, or None when the CLI reported none; input_tokens excludes cache reads and writes"
    )
    billing: AIBilling = Field(description="How the call is paid for")
    cost_usd: float | None = Field(
        description="Dollars charged, for API-key billing only; None when unpriced"
    )
    raw: dict[str, object] = Field(
        description="What the provider's CLI or API returned, verbatim"
    )
    effort: AIEffort | None = Field(
        default=None,
        description="The effort level the call sent, the one passed moved to a level the provider takes; the provider's CLI can still change it for its model. None when the call sent none",
    )

    @model_validator(mode="after")
    def _check_cost_matches_billing(self) -> Self:
        if self.billing is AIBilling.SUBSCRIPTION and self.cost_usd is not None:
            raise ValueError("a call billed to a subscription has no dollar cost")
        return self

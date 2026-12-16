"""The Usage app's kinds and shared value types.

The enums' values are words the store and the page already use (an agent's kind in the ``agents`` table, a row's
group and what it opens in the JSON the page reads, an account's billing as the chat and the call log write it), so
they are lowercase.
"""

import math
from collections.abc import Mapping
from decimal import Decimal
from enum import auto
from typing import Annotated, Any, Final

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field, PlainSerializer

# An amount of US dollars. It is a Decimal in the code and a JSON number on the wire, which is what the page reads.
Usd = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]
ZERO_USD: Final = Decimal(0)


# The largest token count read as one: a bigger figure is a broken record, and would not fit SQLite's INTEGER.
MAX_TOKEN_COUNT: Final = 2**53
# The latest time a record may name, in epoch seconds: the end of the year 9999, the last a datetime holds.
MAX_EPOCH_SECONDS: Final = 253402300799.0
# The largest cost read as one, in dollars, either way: a bigger figure is a broken record.
MAX_ABS_USD: Final = Decimal(10**12)


def finite_number_of(value: Any) -> float | None:
    """A number read from a source record; None when it is not one or is not finite (JSON's NaN and Infinity)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def count_of(value: Any) -> int | None:
    """A token count read from a source record (a negative one as 0); None when it is not a count in range."""
    number = finite_number_of(value)
    if number is None or number > MAX_TOKEN_COUNT:
        return None
    return max(0, int(value) if isinstance(value, int) else int(number))


def epoch_seconds_of(value: Any) -> float | None:
    """A time in epoch seconds read from a source record or a store column; None when it is not one a date can hold."""
    number = finite_number_of(value)
    return number if number is not None and 0 <= number <= MAX_EPOCH_SECONDS else None


def usd_of(value: Any) -> Decimal | None:
    """A cost read from a source record or a store column as dollars; None when it is not a finite number in range."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    usd = Decimal(str(value))
    return usd if usd.is_finite() and abs(usd) <= MAX_ABS_USD else None


class AgentKind(LowerCaseStrEnum):
    """What an agent is to the page, from its labels."""

    CHAT = auto()
    HELPER = auto()
    CARETAKER = auto()
    ROUTINE = auto()
    OTHER = auto()


class EntityGroup(LowerCaseStrEnum):
    """Where a row's tokens are drawn: the chart's series and the kind filter."""

    CHATS = auto()
    AGENTS = auto()
    APPS = auto()


class OpenTargetType(LowerCaseStrEnum):
    """What a row's button opens."""

    CHAT = auto()
    ROUTINE = auto()
    APP = auto()
    DETAILS = auto()


class Billing(LowerCaseStrEnum):
    """How an account is paid for: per use (an API key) or by a plan."""

    API_KEY = auto()
    SUBSCRIPTION = auto()


class UsageSource(LowerCaseStrEnum):
    """Where a usage row came from: a step of an agent's transcript, or a line of the call log."""

    AGENT = auto()
    CALL = auto()


def billing_of(text: object) -> Billing | None:
    """The billing a source names (``api_key`` or ``subscription``); None for anything else."""
    return next((billing for billing in Billing if billing.value == text), None)


class AccountListing(FrozenModel):
    """One account as the chat app lists it."""

    account_id: str = Field(description="The account id")
    label: str | None = Field(description="What the chat calls it")
    provider: str | None = Field(description="Its provider, when it has no label")
    is_api_key: bool = Field(
        description="Whether it signs in with an API key, so each use is paid for"
    )


class Accounts(FrozenModel):
    """The workspace's accounts as the chat app lists them: a label and how each is billed."""

    by_id: Mapping[str, AccountListing] = Field(
        description="Each listed account, by its id"
    )

    def label(self, account_id: str | None) -> str:
        if not account_id:
            return "No account recorded"
        listing = self.by_id.get(account_id)
        if listing is None:
            return f"Account {account_id[:8]} (signed out)"
        return listing.label or listing.provider or account_id

    def billing(self, account_id: str | None, logged: object) -> Billing | None:
        """How a use is billed: as its own record says (``logged``), else as its account is."""
        logged_billing = billing_of(logged)
        if logged_billing is not None:
            return logged_billing
        listing = self.by_id.get(account_id or "")
        if listing is None:
            return None
        return Billing.API_KEY if listing.is_api_key else Billing.SUBSCRIPTION


def accounts_of_listing(rows: object) -> Accounts:
    """The accounts in the chat app's ``/api/accounts`` list (its ``accounts`` field); rows without an id are left out."""
    listings: dict[str, AccountListing] = {}
    for row in rows if isinstance(rows, list) else []:
        account_id = row.get("id") if isinstance(row, dict) else None
        if not account_id:
            continue
        label, provider = row.get("label"), row.get("provider")
        listings[str(account_id)] = AccountListing(
            account_id=str(account_id),
            label=str(label) if label else None,
            provider=str(provider) if provider else None,
            is_api_key=row.get("reauth_method") == "api_key",
        )
    return Accounts(by_id=listings)


NO_ACCOUNTS: Final = Accounts(by_id={})


class ModelPrice(FrozenModel):
    """What one token of each kind costs for a model, in US dollars."""

    input: Decimal = Field(description="Per uncached input token")
    output: Decimal = Field(description="Per output token")
    cache_read: Decimal = Field(
        description="Per input token read from the prompt cache"
    )
    cache_write: Decimal = Field(
        description="Per input token written to the prompt cache"
    )


class TokenCounts(FrozenModel):
    """Tokens in the store's four buckets."""

    input_uncached: int = Field(
        description="Input not read from or written to the cache"
    )
    cache_read: int = Field(description="Input read from the prompt cache")
    cache_write: int = Field(description="Input written to the prompt cache")
    output: int = Field(description="Output tokens")


def cost_at(price: ModelPrice, tokens: TokenCounts) -> Decimal:
    """What ``tokens`` cost at ``price``."""
    return (
        tokens.input_uncached * price.input
        + tokens.cache_write * price.cache_write
        + tokens.cache_read * price.cache_read
        + tokens.output * price.output
    )

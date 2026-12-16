"""The shapes the Usage app's JSON API answers, which its API document publishes."""

from typing import Any

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from usage.data_types import Billing, EntityGroup, OpenTargetType, UsageSource, Usd


class OpenTarget(FrozenModel):
    """What a row opens."""

    type: OpenTargetType = Field(
        description="chat, routine or app (opened at url), or details (the row's drawer)"
    )
    label: str = Field(description="The button's words, e.g. Open chat")
    url: str | None = Field(
        description="Where the chat, routine or app is; None when the row opens its drawer"
    )


class LimitMeter(FrozenModel):
    """One plan limit of an account, with its readings since its window began."""

    key: str = Field(description="The limit's window id, e.g. five_hour or seven_day")
    label: str = Field(description="What the page calls it, e.g. This week")
    used_pct: float = Field(description="The latest reading, 0-100")
    resets_at: float | None = Field(
        description="When the limit resets (epoch seconds), if known"
    )
    observed_at: float = Field(
        description="When the latest reading was taken (epoch seconds)"
    )
    window_start: float | None = Field(
        description="When the current window began (epoch seconds); None when the limit's window is not known"
    )
    tokens_in_window: int | None = Field(
        description="Tokens used on the account since the window began; None when the window is not known"
    )
    points: list[list[float]] = Field(
        description="Each stored reading in the window as [epoch seconds, used_pct]; none when the window is not known"
    )
    covered: list[list[float]] = Field(
        description="When the sampler was running in the window, as [start, end] epoch seconds; the rest is a gap"
    )


class LimitCard(FrozenModel):
    """One signed-in account's plan limits."""

    account_id: str = Field(description="The account id")
    label: str = Field(description="The account's label as the chat shows it")
    billing: Billing | None = Field(
        description="subscription or api_key; None when not known"
    )
    meters: list[LimitMeter] = Field(
        description="Each limit still in its window, shortest window first; empty when the account reports no limit"
    )
    spent_usd: Usd | None = Field(
        description="A pay-per-use account's cost in the range: each reply's and call's reported cost, else its "
        "list-price estimate; None for plan use or when nothing on it in the range could be priced"
    )
    cost_is_estimated: bool = Field(
        description="Whether spent_usd includes an estimate from public list prices"
    )


class Spend(FrozenModel):
    """What pay-per-use accounts cost in the range."""

    known_usd: Usd = Field(
        description="The sum of every reported cost, and of the list-price estimate of each use that reported none"
    )
    unknown_calls: int = Field(
        description="Pay-per-use replies and calls that reported no cost and could not be estimated"
    )
    has_per_use: bool = Field(
        description="Whether any pay-per-use use fell in the range"
    )
    cost_is_estimated: bool = Field(
        description="Whether known_usd includes an estimate from public list prices"
    )


class DayTokens(FrozenModel):
    """Tokens of one local day, by where they came from."""

    date: str = Field(description="The local day, YYYY-MM-DD")
    chats: int = Field(description="Tokens of chats")
    agents: int = Field(description="Tokens of background agents: helpers")
    apps: int = Field(description="Tokens of apps, routines and other calls from code")


class EntityRow(FrozenModel):
    """One row of "Where it went"."""

    key: str = Field(
        description="The row's id, e.g. chat:<chat id>, agent:<agent id>, routine:<id>, app:<name>"
    )
    name: str = Field(description="What the row is called")
    group: EntityGroup = Field(
        description="chats, agents or apps: the chart series and the kind filter"
    )
    label: str = Field(
        description="The kind as shown: Chat, Helper, Routine, App, Script, ..."
    )
    account: str = Field(description="The account it mostly ran on")
    tokens: int = Field(
        description="Tokens in the range: uncached input, cache reads and writes, and output"
    )
    replies: int = Field(description="Replies or calls counted")
    unreported: int = Field(
        description="Replies or calls whose tokens were not reported"
    )
    share: float = Field(description="Its tokens over all tokens in the range, 0-1")
    cost_usd: Usd | None = Field(
        description="Cost on pay-per-use accounts (reported, else estimated); None for plan use"
    )
    cost_is_estimated: bool = Field(
        description="Whether cost_usd includes an estimate from public list prices"
    )
    cost_unknown: int = Field(
        description="Pay-per-use replies or calls with no reported cost and no estimate"
    )
    is_removed: bool = Field(
        description="Whether every agent behind it has been removed"
    )
    open: OpenTarget = Field(description="What the row opens")


class AccountRow(FrozenModel):
    """One account's use in the range."""

    account_id: str | None = Field(
        description="The account id; None when no account was recorded"
    )
    label: str = Field(description="The account's label")
    billing: Billing | None = Field(
        description="subscription or api_key; None when not known"
    )
    chats: int = Field(description="Tokens of chats")
    agents: int = Field(description="Tokens of background agents")
    apps: int = Field(description="Tokens of apps and routines")
    cost_usd: Usd = Field(
        description="Cost (reported, else estimated), pay-per-use only"
    )
    cost_is_estimated: bool = Field(
        description="Whether cost_usd includes an estimate from public list prices"
    )
    unknown_cost: int = Field(
        description="Pay-per-use uses with no reported cost and no estimate"
    )


class Health(FrozenModel):
    """How the ingest is doing."""

    skipped_lines: int = Field(
        description="Source lines that did not parse, since the store began"
    )
    last_tick_ms: float | None = Field(description="How long the last ingest pass took")
    last_tick_at: float | None = Field(description="When it ran (epoch seconds)")
    rows: int = Field(description="Rows in the store")
    ingest_stopped: str | None = Field(
        description="Why the ingest is not reading its sources while it retries; None while it reads"
    )


class SummaryResponse(FrozenModel):
    """Everything the page draws for one range."""

    generated_at: str = Field(description="When this was computed (UTC ISO)")
    range: str = Field(description="today, 7d or 30d")
    range_start: str = Field(
        description="Where the range begins (UTC ISO of local midnight)"
    )
    limits: list[LimitCard] = Field(
        description="Every signed-in account, with its plan-limit readings when it has any"
    )
    spend: Spend = Field(description="Pay-per-use cost in the range")
    days: list[DayTokens] = Field(description="The last 30 local days, oldest first")
    entities: list[EntityRow] = Field(
        description="Every chat, agent, routine and app with use in the range, biggest first"
    )
    accounts: list[AccountRow] = Field(description="Use per account in the range")
    health: Health = Field(description="The ingest's health")


class AgentRef(FrozenModel):
    """One agent behind a row."""

    agent_id: str = Field(description="The mngr agent id")
    name: str | None = Field(description="Its name")
    harness: str | None = Field(description="Its agent type, e.g. claude")
    created_at: str | None = Field(description="When it was created, if known")
    removed_at: str | None = Field(
        description="When it was removed; None while it exists"
    )
    tokens: int = Field(description="Its tokens in the range")


class CallRow(FrozenModel):
    """One call from code."""

    id: int = Field(description="The store's row id")
    ts: str = Field(description="When it started (UTC ISO)")
    caller: str | None = Field(description="Who made it")
    model: str | None = Field(description="The model, if known")
    outcome: str | None = Field(description="ok, error or timeout")
    account: str = Field(description="The account's label")
    tokens: int | None = Field(description="Its tokens; None when not reported")
    cost_usd: Usd | None = Field(
        description="Its reported cost, else on a pay-per-use account its list-price estimate"
    )
    cost_is_estimated: bool = Field(
        description="Whether cost_usd is an estimate from public list prices"
    )
    billing: Billing | None = Field(description="subscription or api_key")


class TokenSplit(FrozenModel):
    """A row's tokens; None means not reported."""

    input_uncached: int | None = Field(
        description="Input not read from or written to the cache"
    )
    cache_read: int | None = Field(description="Input read from the prompt cache")
    cache_write: int | None = Field(description="Input written to the prompt cache")
    output: int | None = Field(description="Output tokens")


class RawRecord(FrozenModel):
    """A stored row with its raw source record."""

    id: int = Field(description="The store's row id")
    source: UsageSource = Field(
        description="agent (a transcript step) or call (a call-log line)"
    )
    ts: str = Field(description="When it happened (UTC ISO)")
    ts_estimated: bool = Field(
        description="Whether the time is when it was seen, the source having none usable"
    )
    model: str | None = Field(description="The model")
    tokens: TokenSplit = Field(description="Its tokens")
    cost_usd: Usd | None = Field(description="Its reported cost")
    source_ref: Any = Field(
        description="Where the source record is: the file and its event or call id"
    )
    record: Any = Field(
        description="The source record as read: a step's metrics block or the call-log line"
    )


class EntityDetail(FrozenModel):
    """One row's drawer."""

    key: str = Field(description="The row's id")
    name: str = Field(description="What it is called")
    label: str = Field(description="Its kind as shown")
    is_removed: bool = Field(
        description="Whether every agent behind it has been removed"
    )
    open: OpenTarget = Field(description="What it opens")
    chat_url: str | None = Field(
        description="For a helper, the chat of the agent that started it, while that chat exists; None otherwise"
    )
    agents: list[AgentRef] = Field(description="The agents behind it, newest first")
    sidechain_tokens: int = Field(
        description="Tokens of helpers inside the chat (Claude sidechains), included above"
    )
    calls: list[CallRow] = Field(description="Its latest calls from code, newest first")
    raw: list[RawRecord] = Field(
        description="Its latest stored rows with their raw records"
    )
    raw_total: int = Field(description="How many rows it has in the range")

"""Where a chat's tokens and costs went: by agent and account, by model, and by helper (sub-agent), plus the raw
records behind it.

A chat is a sequence of agents (``chat_transcript``), and each agent's replies may start helpers whose
conversations live in lanes of their own (claude's sidechain sessions). An agent can also move to another account
(a rebind keeps the agent and its session), so each agent's main conversation is split into SPANS at those moves,
by each reply's time: a span names the account it ran on, with its own tokens and cost.

Every figure is folded from a :class:`SegmentLedger`, one record per reply keyed by the API response id, else the
event id, so a reply re-read or written as several lines counts once, as its last line says. The full recount
(:func:`build_chat_usage`, behind ``GET /api/chats/<id>/usage``) builds a ledger from each agent's whole
transcript; the chat app's running totals, and the usage card's figures of its live agent
(:func:`reply_figures_of`), fold the live agent's events into one as they arrive. All of them read the same ledger
the same way, so they never disagree.

The main conversation and the helpers never overlap: "by agent" and "by model" count the main conversation
only, and the chat's total adds the helpers on top. A bucket whose replies report no usage at all has
``tokens`` None ("not reported"), never zeros.

Cost is shown only for an account billed per use (a subscription's spend is its plan's limits, not dollars). A
span's cost is the harness session's running cost across the span where the harness reports one (claude's status
line), from the account history the app keeps beside the agent's usage file
(:class:`imbue.chat.usage_state.CostBaseline`); that cost already covers the helpers the session started, so their
own estimates are shown on their rows but never added to the chat's cost. Otherwise a span's cost is the sum of its
replies' own costs: the harness's figure where it prices each reply (pi), else a list-price estimate
(:mod:`imbue.chat.model_prices`), which is weaker (it knows no long-context tier or 1-hour cache write). The
chat's cost is the sum of its per-use spans' and helpers', and is partial when one of them reports none, or prices
only some of its replies.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from typing import Any
from typing import Final

from pydantic import Field

from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.model_prices import estimate_reply_cost
from imbue.chat.model_prices import nonnegative_amount
from imbue.chat.model_prices import token_count
from imbue.chat.usage_state import BillingKind
from imbue.chat.usage_state import ChatReplyFigures
from imbue.chat.usage_state import CostBaseline
from imbue.chat.usage_state import cost_since
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure

# Models a transcript names that are not a model the user chose: claude's own framework notices.
_NOT_A_MODEL: Final[frozenset[str]] = frozenset({"<synthetic>", "unknown", ""})

_ASSISTANT_MESSAGE: Final[str] = "assistant_message"
_TOOL_RESULT: Final[str] = "tool_result"


class TokenCounts(FrozenModel):
    """Tokens as the usage meter counts them."""

    input_tokens: int = Field(description="New input: fresh input plus cache writes")
    output_tokens: int = Field(description="Output tokens")
    cached_tokens: int = Field(description="Input re-read from the prompt cache")
    cost_usd: float | None = Field(
        default=None,
        description="What it cost (US dollars) on an account billed per use, reported or estimated; None otherwise",
    )
    is_cost_estimated: bool = Field(
        default=False, description="Whether the cost includes list-price estimates rather than reported costs"
    )


class AgentUsageRow(FrozenModel):
    """One agent of the chat on one account (a span), and the tokens and cost of its main conversation there."""

    agent_id: str = Field(description="The agent's mngr id")
    harness: HarnessType = Field(description="The harness it ran")
    account_id: str | None = Field(default=None, description="The account it ran on; None when it had no label")
    account_label: str = Field(description="Whose plan or account it ran on, as the panel names it")
    billing: BillingKind | None = Field(default=None, description="How that account is paid for; None when unknown")
    started_at: str | None = Field(description="When it started on this account in this chat (ISO 8601), if known")
    ended_at: str | None = Field(
        description="When the chat or the agent moved on from it (ISO 8601); None while it is what the chat runs on"
    )
    is_active: bool = Field(description="Whether the chat runs on it now")
    last_model: str | None = Field(description="The display label of the last model its main conversation used")
    tokens: TokenCounts | None = Field(description="Its main conversation's tokens; None when none were reported")
    is_cost_missing: bool = Field(
        default=False, description="Whether it ran on a per-use account and reports no cost for its replies"
    )
    is_cost_partial: bool = Field(
        default=False,
        description="Whether it ran on a per-use account and its cost leaves out replies that have none",
    )


class ModelUsageRow(FrozenModel):
    """One model of one agent's main conversation on one account."""

    model: str = Field(description="The model id the transcript reports")
    label: str = Field(description="The catalog's name for it, else the raw id")
    agent_id: str = Field(description="The agent that ran it")
    account_label: str = Field(description="The account it ran on, as its agent row names it")
    tokens: TokenCounts | None = Field(description="Its tokens; None when none were reported")


class HelperUsageRow(FrozenModel):
    """One helper (sub-agent) a reply started."""

    session_id: str = Field(description="The helper's session id, which opens its conversation")
    agent_id: str = Field(description="The agent whose reply started it")
    title: str = Field(description="What the helper was asked to do, as its card says")
    agent_type: str = Field(description="The helper's kind, or empty")
    is_running: bool = Field(description="Whether the call that started it has not returned yet")
    tokens: TokenCounts | None = Field(description="Its tokens; None when none were reported")


class ChatUsageBreakdown(FrozenModel):
    """Where a chat's tokens went (GET /api/chats/<chat_id>/usage)."""

    first_reply_at: str | None = Field(description="When the chat's first reply landed (ISO 8601), if any")
    total: TokenCounts | None = Field(description="The whole chat: every agent's main conversation plus its helpers")
    main_total: TokenCounts | None = Field(description="The main conversation alone, helpers excluded")
    is_cost_partial: bool = Field(
        default=False,
        description="Whether the total's cost leaves out a per-use account or helper that reports no cost, or some "
        "of their replies",
    )
    agents: tuple[AgentUsageRow, ...] = Field(
        description="Every agent the chat has had, in order, one row per account it ran on"
    )
    models: tuple[ModelUsageRow, ...] = Field(description="Every model of the main conversation, in first-use order")
    helpers: tuple[HelperUsageRow, ...] = Field(description="Every helper the chat started, in order")


class AgentTotal(FrozenModel):
    """One agent's main-conversation figures over every account it ran on: what a switch marker says it used."""

    agent_id: str = Field(description="The agent's mngr id")
    account_label: str = Field(description="The account it ran on last, as the panel names it")
    last_model: str | None = Field(description="The display label of the last model it used")
    tokens: TokenCounts | None = Field(description="Its tokens; None when none were reported")


class HelperTotal(FrozenModel):
    """One helper's tokens, for its card in the transcript."""

    session_id: str = Field(description="The helper's session id")
    tokens: TokenCounts | None = Field(description="Its tokens; None when none were reported")


class ChatUsageTotals(FrozenModel):
    """The chat's running usage totals, pushed with its snapshot so the card and the cards in the transcript need
    no fetch; the full breakdown is fetched only when it is opened."""

    total: TokenCounts | None = Field(description="The whole chat, helpers included; None when nothing was reported")
    is_cost_partial: bool = Field(description="Whether the total's cost leaves out a per-use account with no cost")
    agents: tuple[AgentTotal, ...] = Field(description="Each agent the chat has had, in order")
    helpers: tuple[HelperTotal, ...] = Field(description="Each helper the chat started, in order")
    has_breakdown: bool = Field(
        description="Whether the breakdown has a section to show beyond the total: several accounts, several "
        "models, or a helper"
    )


class UsageRawLine(FrozenModel):
    """One transcript line of a reply, exactly as the transcript recorded its usage."""

    event_id: str = Field(description="The line's event id")
    timestamp: str | None = Field(description="When the line was written")
    model: str | None = Field(description="The model the line names")
    usage: dict[str, Any] | None = Field(description="The line's usage exactly as parsed; None when not reported")


class UsageRecord(FrozenModel):
    """One counted reply: the transcript lines that share its key (the provider's response id, else the event id)."""

    agent_id: str = Field(description="The agent the reply belongs to")
    helper_session_id: str | None = Field(description="The helper's session when a helper wrote it; None for main")
    where: str = Field(description="'This conversation', or the title of the helper that wrote it")
    key: str = Field(description="What the reply is counted by: its response id, else its event id")
    api_message_id: str | None = Field(description="The provider's response id, which several lines can share")
    model: str | None = Field(description="The model the reply names")
    model_label: str | None = Field(description="The catalog's name for that model, else the raw id")
    timestamp: str | None = Field(description="When the reply's last line was written")
    tokens: TokenCounts | None = Field(description="What the totals count for it; None when not reported")
    raw: tuple[UsageRawLine, ...] = Field(description="Every transcript line merged into this reply, in order")


class ChatUsageRecords(FrozenModel):
    """The raw records behind a chat's usage (GET /api/chats/<chat_id>/usage/records)."""

    records: tuple[UsageRecord, ...] = Field(description="One record per counted reply, newest first")


class AccountSpan(FrozenModel):
    """One account an agent ran on, from when, with where its costs started there."""

    account_id: str | None = Field(description="The account; None when the agent carried no account label")
    account_label: str = Field(description="What the panel calls it: the account's own name, else the plan's")
    billing: BillingKind | None = Field(description="How the account is paid for; None when unknown")
    started_at: float | None = Field(description="When the agent moved to it (epoch seconds); None from the start")
    session_cost_usd: float = Field(description="The harness session's running cost when the agent moved to it")


class SegmentMeta(FrozenModel):
    """One agent of a chat, with the accounts it ran on: what the figures need besides its events."""

    agent_id: str = Field(description="The agent's mngr id")
    harness: HarnessType = Field(description="The harness it ran")
    started_at: datetime | None = Field(description="When its entry in the chat began, if recorded")
    ended_at: datetime | None = Field(description="When it was archived; None for the active agent")
    is_active: bool = Field(description="Whether the chat runs on it now")
    spans: tuple[AccountSpan, ...] = Field(min_length=1, description="The accounts it ran on, oldest first")
    final_session_cost_usd: float | None = Field(
        description="The harness session's running cost as last reported; None for a harness that reports none"
    )
    model_options: tuple[ModelOption, ...] = Field(description="Its harness's catalog, to name models by")


class SegmentUsageInput(SegmentMeta):
    """One agent of a chat with the events the full recount reads."""

    main_events: tuple[dict[str, Any], ...] = Field(description="Its main conversation's events")
    helper_events: dict[str, tuple[dict[str, Any], ...]] = Field(description="Each helper's events, by session id")


class HelperRef(FrozenModel):
    """A helper as the main conversation's tool call names it."""

    session_id: str = Field(description="The helper's session id")
    title: str = Field(description="What it was asked to do")
    agent_type: str = Field(description="Its kind, or empty")
    is_running: bool = Field(description="Whether its call has no result yet")


class _HelperCall(FrozenModel):
    session_id: str
    title: str
    agent_type: str
    tool_call_id: str | None


class ReplyTokens(FrozenModel):
    """One reply's tokens, as the usage meter counts them."""

    input_tokens: int = Field(description="New input: fresh input plus cache writes")
    output_tokens: int = Field(description="Output tokens")
    cached_tokens: int = Field(description="Input re-read from the prompt cache")


class UnpricedUsage(FrozenModel):
    """What a reply its harness did not price is estimated from, kept to re-price it when a newer table lands."""

    model: str | None = Field(description="The model its line names")
    usage: dict[str, Any] = Field(description="Its usage as the line recorded it")


class LedgerReply(FrozenModel):
    """One counted reply: what its last line said, and what the totals count for it."""

    timestamp: str | None = Field(description="When its last line was written (ISO 8601)")
    at: float | None = Field(description="The same, as epoch seconds; None when absent or unparseable")
    model: str | None = Field(description="The model its last line names, when it is a model the user chose")
    tokens: ReplyTokens | None = Field(description="Its tokens; None when not reported")
    cost_usd: float | None = Field(
        description="Its own cost where the harness prices each reply, else its list-price estimate; None for neither"
    )
    is_cost_estimated: bool = Field(default=False, description="Whether its cost is a list-price estimate")
    unpriced: UnpricedUsage | None = Field(
        default=None, description="What it is estimated from when the harness reports no cost, to re-price it by"
    )


@pure
def epoch_of(timestamp: str | None) -> float | None:
    """An ISO 8601 time as epoch seconds (UTC when it names no zone), or None."""
    if not timestamp:
        return None
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _iso_of_epoch(at: float) -> str:
    return datetime.fromtimestamp(at, tz=timezone.utc).isoformat()


def _timestamp_of(event: dict[str, Any]) -> str | None:
    timestamp = event.get("timestamp")
    return timestamp if isinstance(timestamp, str) and timestamp else None


def _model_of(event: dict[str, Any]) -> str | None:
    model = event.get("model")
    return model if isinstance(model, str) and model not in _NOT_A_MODEL else None


def _reply_key(event: dict[str, Any]) -> str | None:
    key = event.get("api_message_id") or event.get("event_id")
    return key if isinstance(key, str) and key else None


def _assistant_events(events: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if event.get("type") == _ASSISTANT_MESSAGE]


class _LineFigures(FrozenModel):
    """What one transcript line of a reply says of its usage."""

    tokens: ReplyTokens | None = Field(description="Its tokens; None when not reported")
    cost_usd: float | None = Field(description="The harness's own cost, else a list-price estimate; None for neither")
    is_cost_estimated: bool = Field(description="Whether the cost is a list-price estimate")
    unpriced: UnpricedUsage | None = Field(
        description="What it is estimated from when the harness reports no cost, to re-price it by; None otherwise"
    )


def _line_figures(event: dict[str, Any], prices: Mapping[str, Any]) -> _LineFigures:
    """One line's tokens (a cache write is new text read for the first time; a cache read is a re-read) and cost."""
    usage = event.get("usage")
    if not isinstance(usage, dict):
        return _LineFigures(tokens=None, cost_usd=None, is_cost_estimated=False, unpriced=None)
    tokens = ReplyTokens(
        input_tokens=token_count(usage.get("input_tokens")) + token_count(usage.get("cache_write_tokens")),
        output_tokens=token_count(usage.get("output_tokens")),
        cached_tokens=token_count(usage.get("cache_read_tokens")),
    )
    reported = nonnegative_amount(usage.get("cost_usd"))
    if reported is not None or usage.get("cost_usd") is not None:
        return _LineFigures(tokens=tokens, cost_usd=reported, is_cost_estimated=False, unpriced=None)
    model = event.get("model")
    model_id = model if isinstance(model, str) else None
    estimate = nonnegative_amount(estimate_reply_cost(prices, model_id, usage))
    return _LineFigures(
        tokens=tokens,
        cost_usd=estimate,
        is_cost_estimated=estimate is not None,
        unpriced=UnpricedUsage(model=model_id, usage=dict(usage)),
    )


class SegmentLedger(MutableModel):
    """One agent's replies, one record per counted reply, with the helpers its main conversation started.

    Folding the same events again (a re-read, a re-broadcast) changes nothing; a later line of a reply replaces
    what an earlier one said, as the live tally does.
    """

    # Per (lane, reply key): the lane is None for the main conversation, else the helper's session id.
    replies: dict[tuple[str | None, str], LedgerReply] = Field(default_factory=dict)
    helper_calls: list[_HelperCall] = Field(default_factory=list)
    helper_ids: set[str] = Field(default_factory=set)
    finished_calls: set[str] = Field(default_factory=set)
    first_reply_at: str | None = Field(default=None)
    first_event_at: str | None = Field(default=None)
    last_event_at: str | None = Field(default=None)
    revision: int = Field(default=0, description="Bumped on every change, so a reader can tell when to re-read")
    counted_revision: int = Field(
        default=0,
        description="Bumped only when what the totals count moves (a reply, a helper, a cost), not an event's time",
    )

    def fold(
        self,
        events: Sequence[dict[str, Any]],
        prices: Mapping[str, Any],
        is_main: Callable[[dict[str, Any]], bool] | None = None,
        lane: str | None = None,
    ) -> bool:
        """Fold ``events`` in, each reply the harness does not price estimated at ``prices``; True on any change.

        ``lane`` None with no ``is_main``: every event is the main conversation's. ``lane`` None with ``is_main``:
        the events are the agent's whole live feed, each the main conversation's when ``is_main`` says so, else
        its helper's (its ``session_id``). A ``lane``: every event is that helper's.
        """
        before = self.revision
        for event in events:
            event_lane = lane
            if lane is None and is_main is not None and not is_main(event):
                session_id = event.get("session_id")
                if not isinstance(session_id, str) or not session_id:
                    continue
                event_lane = session_id
            if event_lane is None:
                self._note_main_event(event)
            if event.get("type") == _ASSISTANT_MESSAGE:
                self._fold_reply(event_lane, event, prices)
        return self.revision != before

    def _note_main_event(self, event: dict[str, Any]) -> None:
        timestamp = _timestamp_of(event)
        if timestamp is not None:
            if self.first_event_at is None or timestamp < self.first_event_at:
                self.first_event_at = timestamp
                self.revision += 1
            if self.last_event_at is None or timestamp > self.last_event_at:
                self.last_event_at = timestamp
                self.revision += 1
        event_type = event.get("type")
        if event_type == _TOOL_RESULT:
            call_id = event.get("tool_call_id")
            if isinstance(call_id, str) and call_id not in self.finished_calls:
                self.finished_calls.add(call_id)
                self.revision += 1
            return
        if event_type != _ASSISTANT_MESSAGE:
            return
        if timestamp is not None and (self.first_reply_at is None or timestamp < self.first_reply_at):
            self.first_reply_at = timestamp
            self.revision += 1
        for call in event.get("tool_calls") or ():
            helper = _helper_call_of(call)
            if helper is not None and helper.session_id not in self.helper_ids:
                self.helper_ids.add(helper.session_id)
                self.helper_calls.append(helper)
                self.revision += 1
                self.counted_revision += 1

    def _fold_reply(self, lane: str | None, event: dict[str, Any], prices: Mapping[str, Any]) -> None:
        key = _reply_key(event)
        if key is None:
            return
        line = _line_figures(event, prices)
        previous = self.replies.get((lane, key))
        timestamp = _timestamp_of(event)
        # A line without usage leaves what an earlier line of the reply reported, and one without a cost its cost.
        is_usage_kept = previous is not None and line.tokens is None
        is_cost_kept = previous is not None and line.cost_usd is None
        reply = LedgerReply(
            timestamp=timestamp,
            at=epoch_of(timestamp),
            model=_model_of(event),
            tokens=previous.tokens if previous is not None and is_usage_kept else line.tokens,
            cost_usd=previous.cost_usd if previous is not None and is_cost_kept else line.cost_usd,
            is_cost_estimated=previous.is_cost_estimated
            if previous is not None and is_cost_kept
            else line.is_cost_estimated,
            unpriced=previous.unpriced if previous is not None and is_usage_kept else line.unpriced,
        )
        if previous != reply:
            self.replies[(lane, key)] = reply
            self.revision += 1
            self.counted_revision += 1

    def reprice(self, prices: Mapping[str, Any]) -> bool:
        """Estimate every reply without a reported cost again, at ``prices``; True when a cost moved."""
        is_changed = False
        for slot, reply in list(self.replies.items()):
            if reply.unpriced is None:
                continue
            cost = estimate_reply_cost(prices, reply.unpriced.model, reply.unpriced.usage)
            if cost == reply.cost_usd and reply.is_cost_estimated == (cost is not None):
                continue
            self.replies[slot] = LedgerReply(
                timestamp=reply.timestamp,
                at=reply.at,
                model=reply.model,
                tokens=reply.tokens,
                cost_usd=cost,
                is_cost_estimated=cost is not None,
                unpriced=reply.unpriced,
            )
            is_changed = True
        if is_changed:
            self.revision += 1
            self.counted_revision += 1
        return is_changed

    def helpers(self) -> tuple[HelperRef, ...]:
        """The helpers the main conversation started and linked, in order."""
        return tuple(
            HelperRef(
                session_id=call.session_id,
                title=call.title,
                agent_type=call.agent_type,
                is_running=call.tool_call_id not in self.finished_calls,
            )
            for call in self.helper_calls
        )


def _helper_call_of(call: Any) -> _HelperCall | None:
    if not isinstance(call, dict):
        return None
    metadata = call.get("subagent_metadata")
    if not isinstance(metadata, dict):
        return None
    session_id = metadata.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None
    call_id = call.get("tool_call_id")
    return _HelperCall(
        session_id=session_id,
        title=call.get("description") or metadata.get("description") or "Sub-agent",
        agent_type=call.get("subagent_type") or metadata.get("agent_type") or "",
        tool_call_id=call_id if isinstance(call_id, str) else None,
    )


@pure
def helpers_of(main_events: Sequence[dict[str, Any]]) -> tuple[HelperRef, ...]:
    """The helpers a conversation's replies started and linked, in order, with the title their card shows."""
    ledger = SegmentLedger()
    # Only the helpers are read, so no reply needs a price.
    ledger.fold(main_events, prices={})
    return ledger.helpers()


@pure
def ledger_of(
    main_events: Sequence[dict[str, Any]],
    helper_events: Mapping[str, Sequence[dict[str, Any]]],
    prices: Mapping[str, Any],
) -> SegmentLedger:
    """The ledger of one agent's whole transcript, its main conversation and each helper it started (its events by
    session id), with the replies the harness does not price estimated at ``prices``."""
    ledger = SegmentLedger()
    ledger.fold(main_events, prices=prices)
    for helper in ledger.helpers():
        ledger.fold(helper_events.get(helper.session_id, ()), prices=prices, lane=helper.session_id)
    return ledger


@pure
def account_label_of(harness: HarnessType, harness_label: str) -> str:
    """The panel's name for an account it knows no name of: the plan for a subscription harness, else the harness's."""
    if harness is HarnessType.CLAUDE:
        return "Claude plan"
    if harness is HarnessType.CODEX:
        return "ChatGPT plan"
    return harness_label


@pure
def spans_of(
    history: Sequence[CostBaseline],
    current_account_id: str | None,
    label_of: Callable[[str | None], str],
    billing_of: Callable[[str | None], BillingKind | None],
) -> tuple[AccountSpan, ...]:
    """The accounts an agent ran on, from the account history kept beside its usage file; one span, on its current
    account, when it kept none."""
    entries = list(history) or [CostBaseline(account_id=current_account_id, session_cost_usd=0.0)]
    return tuple(
        AccountSpan(
            account_id=entry.account_id,
            account_label=label_of(entry.account_id),
            billing=billing_of(entry.account_id),
            started_at=entry.started_at,
            session_cost_usd=entry.session_cost_usd,
        )
        for entry in entries
    )


def _span_index(spans: tuple[AccountSpan, ...], at: float | None) -> int:
    """The span a reply at ``at`` ran in: the last one started by then; the last one for a reply with no time."""
    if at is None:
        return len(spans) - 1
    index = 0
    for position, span in enumerate(spans):
        if span.started_at is None or span.started_at <= at:
            index = position
    return index


def _sum_tokens(replies: Sequence[LedgerReply]) -> ReplyTokens | None:
    reported = [reply.tokens for reply in replies if reply.tokens is not None]
    if not reported:
        return None
    return ReplyTokens(
        input_tokens=sum(tokens.input_tokens for tokens in reported),
        output_tokens=sum(tokens.output_tokens for tokens in reported),
        cached_tokens=sum(tokens.cached_tokens for tokens in reported),
    )


def _reply_cost(replies: Sequence[LedgerReply]) -> float | None:
    costs = [reply.cost_usd for reply in replies if reply.cost_usd is not None]
    return sum(costs) if costs else None


def _is_estimated(replies: Sequence[LedgerReply]) -> bool:
    return any(reply.is_cost_estimated for reply in replies)


def _counts(tokens: ReplyTokens | None, cost_usd: float | None, is_cost_estimated: bool = False) -> TokenCounts | None:
    if tokens is None:
        return None
    return TokenCounts(
        input_tokens=tokens.input_tokens,
        output_tokens=tokens.output_tokens,
        cached_tokens=tokens.cached_tokens,
        cost_usd=cost_usd,
        is_cost_estimated=cost_usd is not None and is_cost_estimated,
    )


# A version part: a short number ("4", "12"); a longer one ("1234", a date) is a word of its own.
_VERSION_PART: Final = re.compile(r"\d{1,2}")
_VERSION: Final = re.compile(r"\d{1,2}(\.\d{1,2})*")
# What may follow a catalog id in a model id that is still that model: a date stamp ("-20250514", "@20250514",
# "-2024-08-06") or a known alias ("-latest"). Anything else ("-mini", "-1", ".1") is another model.
_CATALOG_VARIANT_SUFFIX: Final = re.compile(r"-\d{8}|@\d{8}|-\d{4}-\d{2}-\d{2}|-latest")
# A provider prefix (everything up to the last "/": "anthropic/", "openrouter/anthropic/") and a tag (everything
# from the first "@": Vertex's "claude-sonnet-4-5@20250929", "@001") that a readable name drops first.
_VENDOR_PREFIX: Final = re.compile(r"^.*/")
_AT_TAG: Final = re.compile(r"@.*$")


def _date_suffix_length(parts: Sequence[str]) -> int:
    """How many of an id's parts are the date it ends in: one stamp ("20250514") or a dashed date (three parts)."""
    last = len(parts) - 1
    if last >= 1 and re.fullmatch(r"\d{8}", parts[last]):
        return 1
    if (
        last >= 3
        and re.fullmatch(r"\d{4}", parts[last - 2])
        and re.fullmatch(r"\d{2}", parts[last - 1])
        and re.fullmatch(r"\d{2}", parts[last])
    ):
        return 3
    return 0


@pure
def readable_model_id(model_id: str) -> str:
    """A model id with no catalog entry made readable, as the frontend's ``readableModelId`` does for a reply's
    usage line: "gpt-6-luna" -> "GPT-6 Luna", "gemini-4-hydrogen" -> "Gemini 4 Hydrogen", "claude-opus-4-8" ->
    "Claude Opus 4.8"; a provider prefix and a trailing date are dropped ("anthropic/claude-sonnet-4.5" -> "Claude
    Sonnet 4.5", "claude-sonnet-4-20250514" -> "Claude Sonnet 4", "claude-sonnet-4-5@20250929" -> "Claude Sonnet
    4.5", "gpt-4o-2024-08-06" -> "GPT-4o"). Codex's and Antigravity's models come from each account's own list, not
    a fixed catalog."""
    bare = _AT_TAG.sub("", _VENDOR_PREFIX.sub("", model_id), count=1)
    parts = [part for part in re.split(r"[-_]", bare) if part]
    words: list[str] = []
    for word in parts[: len(parts) - _date_suffix_length(parts)]:
        # A version split into short parts ("4-8") reads as one number ("4.8").
        if _VERSION_PART.fullmatch(word) and words and _VERSION.fullmatch(words[-1]):
            words[-1] = f"{words[-1]}.{word}"
        else:
            words.append(word)
    if not words:
        return model_id
    shown = ["GPT" if word.lower() == "gpt" else word[:1].upper() + word[1:] for word in words]
    if shown[0] == "GPT" and len(shown) > 1:
        return " ".join([f"GPT-{shown[1]}", *shown[2:]])
    return " ".join(shown)


def _is_variant_of(model_id: str, key: str) -> bool:
    """Whether ``model_id`` is ``key`` followed only by a date stamp or a known alias suffix
    ("claude-sonnet-4-20250514", "claude-opus-4-latest"); "gpt-5-mini" and "gpt-5.1" are not variants of "gpt-5"."""
    if not key or not model_id.startswith(key):
        return False
    return _CATALOG_VARIANT_SUFFIX.fullmatch(model_id[len(key) :]) is not None


def _keys_of(option: ModelOption) -> tuple[str, ...]:
    """The ids an option is known by: the one its harness reports, then its own."""
    reported = option.harness_reported_model_id
    return (option.id,) if reported is None else (reported, option.id)


@pure
def catalog_label(model_id: str, options: tuple[ModelOption, ...]) -> str | None:
    """The catalog's label for ``model_id``, as the frontend's ``findModelLabel`` finds it in the harness's own
    catalog: the option whose id (or the id its harness reports) is ``model_id`` exactly, else the one with the
    longest id ``model_id`` is a dated or aliased variant of. None when the catalog lists neither."""
    exact = next((option for option in options if model_id in _keys_of(option)), None)
    if exact is not None:
        return exact.label
    best: tuple[int, str] | None = None
    for option in options:
        for key in _keys_of(option):
            if _is_variant_of(model_id, key) and (best is None or len(key) > best[0]):
                best = (len(key), option.label)
    return best[1] if best is not None else None


def _model_label(model: str, options: tuple[ModelOption, ...]) -> str:
    label = catalog_label(model, options)
    return label if label is not None else readable_model_id(model)


class _SpanCost(FrozenModel):
    """What a span (or a helper) cost, and how far to trust it."""

    cost_usd: float | None = Field(description="The cost; None when nothing reports one")
    is_estimated: bool = Field(description="Whether it includes list-price estimates")
    is_partial: bool = Field(description="Whether it leaves out replies that report no cost")


def _replies_cost(replies: Sequence[LedgerReply]) -> _SpanCost:
    """The replies' summed costs, partial when some replies with tokens have none."""
    counted = [reply for reply in replies if reply.tokens is not None or reply.cost_usd is not None]
    costed = [reply for reply in counted if reply.cost_usd is not None]
    return _SpanCost(
        cost_usd=sum(reply.cost_usd for reply in costed if reply.cost_usd is not None) if costed else None,
        is_estimated=any(reply.is_cost_estimated for reply in costed),
        is_partial=bool(costed) and len(costed) < len(counted),
    )


def _span_cost(meta: SegmentMeta, index: int, replies: Sequence[LedgerReply]) -> _SpanCost:
    """What the span cost: the harness session's running cost across it where the harness reports one, else its
    replies' own costs (reported, else estimated)."""
    if meta.final_session_cost_usd is None:
        return _replies_cost(replies)
    is_last = index == len(meta.spans) - 1
    end = meta.final_session_cost_usd if is_last else meta.spans[index + 1].session_cost_usd
    return _SpanCost(
        cost_usd=cost_since(end, meta.spans[index].session_cost_usd),
        is_estimated=False,
        is_partial=False,
    )


@pure
def reply_figures_of(
    ledger: SegmentLedger, since: float | None, session_cost_since_usd: float | None
) -> ChatReplyFigures | None:
    """What the usage card shows of one agent's replies, main conversation and helpers: all their tokens, and the
    cost run up on its current account (the replies written from ``since``; all of them when None).

    That cost is the harness session's running cost since the move where the harness reports one
    (``session_cost_since_usd``), as the breakdown's span counts it, else the replies' own costs, partial (as the
    breakdown marks a span) when some replies with usage have none. None with no reply counted.
    """
    replies = list(ledger.replies.values())
    if not replies:
        return None
    tokens = _sum_tokens(replies)
    on_account = [reply for reply in replies if since is None or reply.at is None or reply.at >= since]
    if session_cost_since_usd is not None:
        counted = [reply for reply in on_account if reply.tokens is not None]
        return ChatReplyFigures(
            input_tokens=tokens.input_tokens if tokens is not None else None,
            output_tokens=tokens.output_tokens if tokens is not None else None,
            cached_tokens=tokens.cached_tokens if tokens is not None else None,
            cost_usd=session_cost_since_usd if counted else None,
            costed_replies=len(counted),
            last_reply_cost_usd=None,
            is_cost_estimated=False,
            is_cost_partial=False,
        )
    on_account_cost = _replies_cost(on_account)
    costed = [reply for reply in on_account if reply.cost_usd is not None]
    # The latest by time; without times, the last one counted.
    latest = (
        max(enumerate(costed), key=lambda item: (item[1].at if item[1].at is not None else float("-inf"), item[0]))[1]
        if costed
        else None
    )
    return ChatReplyFigures(
        input_tokens=tokens.input_tokens if tokens is not None else None,
        output_tokens=tokens.output_tokens if tokens is not None else None,
        cached_tokens=tokens.cached_tokens if tokens is not None else None,
        cost_usd=on_account_cost.cost_usd,
        costed_replies=len(costed),
        last_reply_cost_usd=latest.cost_usd if latest is not None else None,
        is_cost_estimated=on_account_cost.is_estimated,
        is_cost_partial=on_account_cost.is_partial,
    )


class SegmentUsage(FrozenModel):
    """One agent's share of the breakdown."""

    first_reply_at: str | None = Field(description="When its first reply landed")
    agents: tuple[AgentUsageRow, ...] = Field(description="One row per account it ran on")
    models: tuple[ModelUsageRow, ...] = Field(description="One row per model per account")
    helpers: tuple[HelperUsageRow, ...] = Field(description="One row per helper")
    helper_totals: tuple[TokenCounts | None, ...] = Field(
        description="What the chat's total adds for each helper: its tokens, with its cost only where its account "
        "is per use and the agent's session cost does not already cover it"
    )
    is_helper_cost_partial: bool = Field(
        description="Whether a per-use helper the total adds a cost for reports none for some of its replies"
    )


@pure
def segment_usage(ledger: SegmentLedger, meta: SegmentMeta) -> SegmentUsage:
    """One agent's rows, from its ledger and the accounts it ran on."""
    spans = meta.spans
    main_by_span: list[list[LedgerReply]] = [[] for _ in spans]
    for (lane, _key), reply in ledger.replies.items():
        if lane is None:
            main_by_span[_span_index(spans, reply.at)].append(reply)
    agents: list[AgentUsageRow] = []
    models: list[ModelUsageRow] = []
    last = len(spans) - 1
    for index, span in enumerate(spans):
        replies = main_by_span[index]
        # An account the agent never replied on (an agent switched away from before its first reply) has nothing
        # to show, so it gets no row; the chat's live account keeps its row, with nothing counted yet.
        if not replies and not (meta.is_active and index == last):
            continue
        is_per_use = span.billing is BillingKind.PER_USE
        span_cost = _span_cost(meta, index, replies) if is_per_use else None
        cost = span_cost.cost_usd if span_cost is not None else None
        tokens = _sum_tokens(replies)
        modelled = [reply for reply in replies if reply.model is not None]
        last_model = max(modelled, key=lambda reply: reply.timestamp or "").model if modelled else None
        started_at = (
            _iso_of_epoch(span.started_at)
            if span.started_at is not None
            else (meta.started_at.isoformat() if meta.started_at is not None else ledger.first_event_at)
        )
        if index != last:
            next_start = spans[index + 1].started_at
            ended_at = _iso_of_epoch(next_start) if next_start is not None else None
        elif meta.is_active:
            ended_at = None
        else:
            ended_at = meta.ended_at.isoformat() if meta.ended_at is not None else ledger.last_event_at
        agents.append(
            AgentUsageRow(
                agent_id=meta.agent_id,
                harness=meta.harness,
                account_id=span.account_id,
                account_label=span.account_label,
                billing=span.billing,
                started_at=started_at,
                ended_at=ended_at,
                is_active=meta.is_active and index == last,
                last_model=_model_label(last_model, meta.model_options) if last_model is not None else None,
                tokens=_counts(tokens, cost, span_cost is not None and span_cost.is_estimated),
                is_cost_missing=is_per_use and cost is None and tokens is not None,
                is_cost_partial=span_cost is not None and span_cost.is_partial,
            )
        )
        by_model: dict[str, list[LedgerReply]] = {}
        for reply in sorted(modelled, key=lambda reply: reply.timestamp or ""):
            by_model.setdefault(reply.model or "", []).append(reply)
        models.extend(
            ModelUsageRow(
                model=model,
                label=_model_label(model, meta.model_options),
                agent_id=meta.agent_id,
                account_label=span.account_label,
                tokens=_counts(_sum_tokens(group), _reply_cost(group) if is_per_use else None, _is_estimated(group)),
            )
            for model, group in by_model.items()
        )
    helpers: list[HelperUsageRow] = []
    helper_totals: list[TokenCounts | None] = []
    is_helper_cost_partial = False
    for helper in ledger.helpers():
        replies = [reply for (lane, _key), reply in ledger.replies.items() if lane == helper.session_id]
        first_at = min((reply.at for reply in replies if reply.at is not None), default=None)
        is_per_use = spans[_span_index(spans, first_at)].billing is BillingKind.PER_USE
        helper_cost = _replies_cost(replies) if is_per_use else None
        cost = helper_cost.cost_usd if helper_cost is not None else None
        is_estimated = helper_cost is not None and helper_cost.is_estimated
        tokens = _sum_tokens(replies)
        # The session's running cost already includes what its helpers cost: the total adds only their tokens.
        is_cost_added = helper_cost is not None and meta.final_session_cost_usd is None
        helper_totals.append(_counts(tokens, cost if is_cost_added else None, is_estimated))
        is_helper_cost_partial = is_helper_cost_partial or (
            is_cost_added
            and tokens is not None
            and (cost is None or (helper_cost is not None and helper_cost.is_partial))
        )
        helpers.append(
            HelperUsageRow(
                session_id=helper.session_id,
                agent_id=meta.agent_id,
                title=helper.title,
                agent_type=helper.agent_type,
                is_running=helper.is_running,
                tokens=_counts(tokens, cost, is_estimated),
            )
        )
    return SegmentUsage(
        first_reply_at=ledger.first_reply_at,
        agents=tuple(agents),
        models=tuple(models),
        helpers=tuple(helpers),
        helper_totals=tuple(helper_totals),
        is_helper_cost_partial=is_helper_cost_partial,
    )


def _sum_counts(counts: Sequence[TokenCounts | None]) -> TokenCounts | None:
    reported = [count for count in counts if count is not None]
    if not reported:
        return None
    costs = [count.cost_usd for count in reported if count.cost_usd is not None]
    return TokenCounts(
        input_tokens=sum(count.input_tokens for count in reported),
        output_tokens=sum(count.output_tokens for count in reported),
        cached_tokens=sum(count.cached_tokens for count in reported),
        cost_usd=sum(costs) if costs else None,
        is_cost_estimated=bool(costs) and any(count.is_cost_estimated for count in reported),
    )


@pure
def combine_segments(segments: Sequence[SegmentUsage]) -> ChatUsageBreakdown:
    """The chat's breakdown from its agents' shares, in order."""
    agents = tuple(row for segment in segments for row in segment.agents)
    helpers = tuple(row for segment in segments for row in segment.helpers)
    main_total = _sum_counts([row.tokens for row in agents])
    return ChatUsageBreakdown(
        first_reply_at=min(
            (segment.first_reply_at for segment in segments if segment.first_reply_at is not None), default=None
        ),
        total=_sum_counts([main_total, *(total for segment in segments for total in segment.helper_totals)]),
        main_total=main_total,
        is_cost_partial=any(row.is_cost_missing or row.is_cost_partial for row in agents)
        or any(segment.is_helper_cost_partial for segment in segments),
        agents=agents,
        models=tuple(row for segment in segments for row in segment.models),
        helpers=helpers,
    )


@pure
def build_chat_usage(segments: Sequence[SegmentUsageInput], prices: Mapping[str, Any]) -> ChatUsageBreakdown:
    """The chat's usage breakdown from its agents' whole transcripts, a reply no harness priced estimated at
    ``prices``.

    A seed segment (the welcome conversation written before any agent joined) ran no model, so it is left out:
    it would otherwise show as an agent with nothing reported and move the chat's start back to the seed's date.
    """
    return combine_segments(
        [
            segment_usage(ledger_of(segment.main_events, segment.helper_events, prices), segment)
            for segment in segments
            if segment.harness is not HarnessType.SEED
        ]
    )


@pure
def totals_of(breakdown: ChatUsageBreakdown) -> ChatUsageTotals:
    """What the chat's snapshot carries of its breakdown: the totals, each agent's, and each helper's."""
    by_agent: dict[str, list[AgentUsageRow]] = {}
    for row in breakdown.agents:
        by_agent.setdefault(row.agent_id, []).append(row)
    agents = tuple(
        AgentTotal(
            agent_id=agent_id,
            account_label=rows[-1].account_label,
            last_model=next((row.last_model for row in reversed(rows) if row.last_model is not None), None),
            tokens=_sum_counts([row.tokens for row in rows]),
        )
        for agent_id, rows in by_agent.items()
    )
    return ChatUsageTotals(
        total=breakdown.total,
        is_cost_partial=breakdown.is_cost_partial,
        agents=agents,
        helpers=tuple(HelperTotal(session_id=row.session_id, tokens=row.tokens) for row in breakdown.helpers),
        has_breakdown=has_breakdown_sections(breakdown),
    )


@pure
def has_breakdown_sections(breakdown: ChatUsageBreakdown) -> bool:
    """Whether the breakdown panel has a section to show beyond the total, as the page picks its sections: a helper,
    more than one account among the agent rows, or more than one model. Two agents on one account and one model
    have nothing more to show."""
    return (
        len(breakdown.helpers) > 0
        or len({row.account_label for row in breakdown.agents}) > 1
        or len({row.label for row in breakdown.models}) > 1
    )


@pure
def build_usage_records(segments: Sequence[SegmentUsageInput], prices: Mapping[str, Any]) -> ChatUsageRecords:
    """One record per reply the totals count, newest first, each with the raw lines merged into it.

    Lines are grouped by the same key the totals dedupe on, within one agent's main conversation or one helper,
    and the record counts its last line's usage, as the tally does. The seed segment is left out, as in the totals.
    """
    records: list[UsageRecord] = []
    for segment in segments:
        if segment.harness is HarnessType.SEED:
            continue
        lanes: list[tuple[str | None, str, Sequence[dict[str, Any]]]] = [
            (None, "This conversation", segment.main_events)
        ]
        lanes.extend(
            (helper.session_id, helper.title, segment.helper_events.get(helper.session_id, ()))
            for helper in helpers_of(segment.main_events)
        )
        for helper_session_id, where, events in lanes:
            lines_by_key: dict[str, list[dict[str, Any]]] = {}
            for event in _assistant_events(events):
                key = _reply_key(event)
                if key is not None:
                    lines_by_key.setdefault(key, []).append(event)
            for key, lines in lines_by_key.items():
                last = lines[-1]
                model = _model_of(last)
                api_message_id = last.get("api_message_id")
                records.append(
                    UsageRecord(
                        agent_id=segment.agent_id,
                        helper_session_id=helper_session_id,
                        where=where,
                        key=key,
                        api_message_id=api_message_id if isinstance(api_message_id, str) else None,
                        model=model,
                        model_label=_model_label(model, segment.model_options) if model is not None else None,
                        timestamp=_timestamp_of(last),
                        tokens=_record_counts(last, prices),
                        raw=tuple(
                            UsageRawLine(
                                event_id=str(line.get("event_id", "")),
                                timestamp=_timestamp_of(line),
                                model=line.get("model") if isinstance(line.get("model"), str) else None,
                                usage=line.get("usage") if isinstance(line.get("usage"), dict) else None,
                            )
                            for line in lines
                        ),
                    )
                )
    records.sort(key=lambda record: record.timestamp or "", reverse=True)
    return ChatUsageRecords(records=tuple(records))


def _record_counts(event: dict[str, Any], prices: Mapping[str, Any]) -> TokenCounts | None:
    """What the totals count for one reply line: its tokens, and its cost (reported, else estimated at ``prices``)."""
    line = _line_figures(event, prices)
    return _counts(line.tokens, line.cost_usd, line.is_cost_estimated)

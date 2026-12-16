"""The composer's usage figures: plan limits with a pace forecast, the context window, and this chat's tokens.

A harness writes ``usage_state.json`` beside its ``model_state.json`` (claude: the status line
script) in one harness-agnostic schema, every field nullable::

    {"context_used_pct": 17, "session_cost_usd": 19.4,
     "limits": [{"key": "five_hour", "used_pct": 7.0, "resets_at": 1786261200}, ...],
     "observed_at": 1786250000.0}

``observed_at`` is when the harness learned the figures. Every harness's writer stamps it (claude's and agy's
status line scripts keep it unchanged while the limits are), and the file's modification time stands in only
for a file written without one.

A plan limit is one figure for the whole account, but each agent's harness learns it only when the
provider answers one of that agent's own requests. So the limits are kept per ACCOUNT
(:class:`AccountLimits`): whichever agent on the account learned a figure most recently (the file's
``observed_at``, else its modification time) sets it, and every agent on the account shows that latest figure. A limit whose
reset time has passed is dropped rather than shown at its old percentage. The context window and the
session cost stay per agent, since they are the agent's own.

What a chat shows (:class:`AgentUsage`): one meter per live limit, the limit closest to running out,
a linear projection of when it runs out, the context window, and the chat's tokens and cost, which
come from its transcript (:class:`ChatReplyFigures`, which the live agent's ledger in
:mod:`imbue.chat.usage_breakdown` counts the same way as the chat's running totals).
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Any
from typing import Final

from pydantic import Field
from pydantic import ValidationError

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.mngr.utils.file_utils import atomic_write
from imbue.mngr.utils.file_utils import read_json_dict

USAGE_STATE_NAME: Final[str] = "usage_state.json"

# How many readings an agent's history keeps. A reading is taken only when the file changes
# (after one of the agent's own API calls), so this spans hours of steady work.
_MAX_READINGS: Final[int] = 240

# The forecast projects from the readings of this recent stretch...
FORECAST_WINDOW_SECONDS: Final[float] = 30 * 60
# ...and only once what it projects from spans at least this long.
FORECAST_MIN_SPAN_SECONDS: Final[float] = 2 * 60

# A limit whose ``resets_at`` moves by more than this started a new window; a smaller move is
# the provider rounding the same reset time differently.
_RESET_MOVE_TOLERANCE_SECONDS: Final[float] = 60.0

_LIMIT_LABELS: Final[dict[str, str]] = {
    "five_hour": "5-hour",
    "seven_day": "Weekly",
}


class BillingKind(StrEnum):
    """How an account is paid for (see :mod:`imbue.chat.account_billing`)."""

    PER_USE = "per_use"
    SUBSCRIPTION = "subscription"


class UsageLimit(FrozenModel):
    """One plan limit as the harness reported it."""

    key: str = Field(
        description="The limit's window id, e.g. ``five_hour`` or ``seven_day``; ``<window>:<quota>`` for one of "
        "several quotas on one window (agy's ``seven_day:gemini-weekly``), or a quota's bare name when no window was "
        "read from it"
    )
    used_pct: float = Field(description="How much of the limit is used, 0-100")
    resets_at: float | None = Field(default=None, description="When the limit resets (epoch seconds), if known")


class UsageStateFile(FrozenModel):
    """The parsed ``usage_state.json`` a harness writes."""

    context_used_pct: float | None = Field(default=None, description="How full the context window is, 0-100")
    session_cost_usd: float | None = Field(default=None, description="The harness session's list-price cost")
    limits: tuple[UsageLimit, ...] = Field(default=(), description="The plan limits the harness reported")
    observed_at: float | None = Field(
        default=None,
        description="When the harness learned these figures (epoch seconds); None: the file's mtime stands in",
    )


class UsageMeter(FrozenModel):
    """One meter of the usage card."""

    key: str = Field(description="The limit's window id")
    label: str = Field(description="What the card calls the limit (``5-hour``, ``Weekly``)")
    unit: str = Field(default="percent", description="What ``used_pct`` measures; ``percent`` for every plan limit")
    used_pct: float = Field(description="How much of the limit is used, 0-100")
    resets_at: float | None = Field(description="When the limit resets (epoch seconds), if known")
    forecast: UsageForecast | None = Field(
        default=None, description="Where this limit is heading at the recent pace; None without enough readings"
    )


class UsageForecast(FrozenModel):
    """Where the worst limit is heading at the recent pace."""

    runs_out_at: float | None = Field(
        description="When the limit reaches 100% at the recent pace (epoch seconds); None when it lasts until it resets"
    )


class AgentUsage(FrozenModel):
    """What the composer's usage meter shows for one agent."""

    meters: tuple[UsageMeter, ...] = Field(description="One meter per reported limit, in the harness's order")
    worst_key: str | None = Field(description="The key of the meter closest to running out; None with no meters")
    context_used_pct: float | None = Field(description="How full the agent's context window is, 0-100, if known")
    session_cost_usd: float | None = Field(description="The harness session's list-price cost, if reported")
    chat_input_tokens: int | None = Field(
        description="New input tokens of this chat's replies (fresh + cache write; cache reads excluded)"
    )
    chat_output_tokens: int | None = Field(description="Output tokens of this chat's replies")
    chat_cached_tokens: int | None = Field(
        description="Input tokens this chat's replies re-read from the prompt cache"
    )
    billing: BillingKind | None = Field(
        default=None, description="How the agent's account is paid for; None when not known"
    )
    chat_cost_usd: float | None = Field(
        default=None,
        description="What this chat's replies on the current account cost: the harness session's running cost "
        "since the move where it reports one, else each reply's reported cost or list-price estimate; None when "
        "there is neither",
    )
    chat_costed_replies: int = Field(default=0, description="How many of those replies that cost covers")
    last_reply_cost_usd: float | None = Field(default=None, description="What the latest reply with a cost cost")
    is_chat_cost_estimated: bool = Field(
        default=False, description="Whether the chat's cost includes list-price estimates rather than reported costs"
    )
    is_chat_cost_partial: bool = Field(
        default=False,
        description="Whether the chat's cost leaves out replies on the current account that have no cost of their own",
    )


class ChatReplyFigures(FrozenModel):
    """What an agent's replies add up to for the usage card: their tokens, and the cost on its current account."""

    input_tokens: int | None = Field(description="New input tokens (fresh + cache write); None when not reported")
    output_tokens: int | None = Field(description="Output tokens; None when not reported")
    cached_tokens: int | None = Field(description="Input re-read from the prompt cache; None when not reported")
    cost_usd: float | None = Field(description="What the replies on the current account cost; None when unknown")
    costed_replies: int = Field(description="How many replies that cost covers")
    last_reply_cost_usd: float | None = Field(description="What the latest reply with a cost of its own cost")
    is_cost_estimated: bool = Field(description="Whether the cost includes list-price estimates")
    is_cost_partial: bool = Field(
        description="Whether the cost leaves out replies that report usage but no cost (as the breakdown marks a span)"
    )


class UsageReading(FrozenModel):
    """One learned set of an account's limits."""

    observed_at: float = Field(description="When a harness learned the reading (its file's mtime, epoch seconds)")
    limits: tuple[UsageLimit, ...] = Field(description="The limits in the reading")


# The suffix agy names a quota's window by, dropped from the quota's name where the window is shown beside it.
_AGY_WINDOW_SUFFIXES: Final[tuple[str, ...]] = ("-weekly", "-daily", "-monthly")


def label_of_limit(key: str) -> str:
    """The card's name for a limit: its window by name, with the quota's own name for one of several on the same
    window (``Weekly (gemini)``); any other key made readable."""
    window, separator, quota = key.partition(":")
    if not separator:
        return _label_of_window(key)
    for suffix in _AGY_WINDOW_SUFFIXES:
        if quota.endswith(suffix) and len(quota) > len(suffix):
            quota = quota[: -len(suffix)]
            break
    return f"{_label_of_window(window)} ({quota})" if quota else _label_of_window(window)


def _label_of_window(window: str) -> str:
    known = _LIMIT_LABELS.get(window)
    if known is not None:
        return known
    # A window named by its length (codex's ``30_day``) reads like the known ones: ``30-day``.
    count, _, unit = window.partition("_")
    if count.isdigit() and unit in ("minute", "hour", "day"):
        return f"{int(count)}-{unit}"
    words = window.replace("_", " ").replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else "Limit"


def read_usage_state(path: Path) -> UsageStateFile | None:
    """The harness's usage file, or None when it is absent or does not parse.

    Unknown keys and malformed limits are dropped rather than failing the whole file, so a newer
    writer still lights what this reader understands.
    """
    if not path.is_file():
        return None
    data = read_json_dict(path)
    if not data:
        return None
    limits: list[UsageLimit] = []
    raw_limits = data.get("limits")
    for raw in raw_limits if isinstance(raw_limits, list) else []:
        limit = _parse_limit(raw)
        if limit is not None:
            limits.append(limit)
    return UsageStateFile(
        context_used_pct=_as_number(data.get("context_used_pct")),
        session_cost_usd=_as_number(data.get("session_cost_usd")),
        limits=tuple(limits),
        observed_at=_as_number(data.get("observed_at")),
    )


def _parse_limit(raw: Any) -> UsageLimit | None:
    if not isinstance(raw, dict):
        return None
    key = raw.get("key")
    used_pct = _as_number(raw.get("used_pct"))
    if not isinstance(key, str) or not key or used_pct is None:
        return None
    try:
        return UsageLimit(key=key, used_pct=used_pct, resets_at=_as_number(raw.get("resets_at")))
    except ValidationError:
        return None


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class SessionCostCounter(FrozenModel):
    """A harness session's running cost, counted so that it only ever grows.

    Claude Code saves its running cost (``cost.total_cost_usd``) in the transcript when it exits and restores it on
    ``--resume``, so it carries on across a graceful restart. A restart that saved nothing (a kill) restores an older
    saved value, or none: the running cost then drops. Each reading adds what the running cost rose by since the
    last one, and a drop is a reset, which adds nothing: the counter never charges a restored older value twice, nor
    loses what was counted before it.
    """

    counted_usd: float = Field(description="Everything the running cost rose by, over every reading counted")
    last_reported_usd: float = Field(description="The running cost the last reading reported")


@pure
def count_session_cost(counter: SessionCostCounter | None, reported_usd: float | None) -> SessionCostCounter | None:
    """The counter after a reading of ``reported_usd`` (None: the reading has no cost, so it is unchanged).

    The first reading counts the whole running cost; a later one what it rose by; one that dropped (a reset) nothing.
    """
    if reported_usd is None:
        return counter
    if counter is None:
        return SessionCostCounter(counted_usd=reported_usd, last_reported_usd=reported_usd)
    rise = max(reported_usd - counter.last_reported_usd, 0.0)
    return SessionCostCounter(counted_usd=counter.counted_usd + rise, last_reported_usd=reported_usd)


class CostBaseline(FrozenModel):
    """Where the current account's share of a harness session's running cost starts.

    Switching a chat's account keeps its agent and its harness session, whose running cost carries
    on across the switch. The cost reported on the new account is the session's counted cost
    (:class:`SessionCostCounter`) minus this, and (for a harness that prices each reply, pi) the cost of
    the replies written since ``started_at``.
    """

    account_id: str | None = Field(description="The account the baseline was taken for")
    session_cost_usd: float = Field(
        description="The session's counted cost (``SessionCostCounter.counted_usd``) when the agent moved to that account"
    )
    started_at: float | None = Field(
        default=None,
        description="When the agent moved to the account (epoch seconds); None for the account it started on",
    )


COST_BASELINE_NAME: Final[str] = "usage_cost_baseline.json"


# How many account moves an agent's history keeps; an older move's start is folded into the next one's.
MAX_COST_HISTORY: Final[int] = 200


def _parse_baseline(data: Any) -> CostBaseline | None:
    if not isinstance(data, dict):
        return None
    cost = _as_number(data.get("session_cost_usd"))
    account_id = data.get("account_id")
    if cost is None or not (account_id is None or isinstance(account_id, str)):
        return None
    return CostBaseline(account_id=account_id, session_cost_usd=cost, started_at=_as_number(data.get("started_at")))


def read_cost_history(path: Path) -> tuple[CostBaseline, ...]:
    """Every account the agent ran on, oldest first, each with where its costs started; () when absent or broken.

    The file holds ``{"history": [...]}``. One written before the history was kept holds a single baseline,
    read as a history of one, from the agent's start.
    """
    if not path.is_file():
        return ()
    data = read_json_dict(path)
    if not data:
        return ()
    raw = data.get("history")
    if raw is None:
        single = _parse_baseline(data)
        return (single,) if single is not None else ()
    if not isinstance(raw, list):
        return ()
    entries = [entry for entry in (_parse_baseline(item) for item in raw) if entry is not None]
    return tuple(entries)


# A move that is undone or redirected within this long was the account label flickering mid-switch, not a span the
# agent ran on: it is folded away rather than kept as a near-empty row.
ACCOUNT_SETTLE_SECONDS: Final[float] = 30.0


@pure
def with_account_move(
    history: tuple[CostBaseline, ...], move: CostBaseline, settle_seconds: float = ACCOUNT_SETTLE_SECONDS
) -> tuple[CostBaseline, ...]:
    """The history after the agent moved to ``move``'s account at ``move.started_at``.

    When the latest entry is itself a move made under ``settle_seconds`` before this one, it never settled: a move
    back to the account before it drops it (the agent never really left), and a move on to a third account takes its
    place, keeping its start and baselines (the old account's span ends where it first looked like ending).
    """
    if len(history) >= 2 and move.started_at is not None:
        latest = history[-1]
        if latest.started_at is not None and move.started_at - latest.started_at < settle_seconds:
            settled = history[:-1]
            if settled[-1].account_id == move.account_id:
                return settled
            return (*settled, latest.model_copy_update(to_update(latest.field_ref().account_id, move.account_id)))
    return (*history, move)


def read_session_cost_counter(path: Path) -> SessionCostCounter | None:
    """The session's counted cost saved beside the history (``write_cost_history``); None when absent or broken."""
    if not path.is_file():
        return None
    raw = read_json_dict(path).get("session_cost")
    if not isinstance(raw, dict):
        return None
    counted = _as_number(raw.get("counted_usd"))
    last = _as_number(raw.get("last_reported_usd"))
    if counted is None or last is None:
        return None
    return SessionCostCounter(counted_usd=counted, last_reported_usd=last)


def read_cost_baseline(path: Path) -> CostBaseline | None:
    """Where the agent's current account's costs start (the history's last entry), or None when absent or broken."""
    history = read_cost_history(path)
    return history[-1] if history else None


def write_cost_history(path: Path, history: Sequence[CostBaseline], counter: SessionCostCounter | None) -> None:
    """Save the history, and the session's counted cost its baselines are taken from, beside the agent's usage file
    (written atomically), so a restart keeps both.

    Keeps the latest ``MAX_COST_HISTORY`` moves: the oldest kept one then starts at the agent's start.
    """
    kept = list(history[-MAX_COST_HISTORY:])
    if len(history) > MAX_COST_HISTORY and kept:
        kept[0] = kept[0].model_copy_update(to_update(kept[0].field_ref().started_at, None))
    body: dict[str, Any] = {"history": [entry.model_dump(mode="json") for entry in kept]}
    if counter is not None:
        body["session_cost"] = counter.model_dump(mode="json")
    atomic_write(path, json.dumps(body))


@pure
def cost_since(counted_usd: float | None, baseline_usd: float) -> float | None:
    """The session's counted cost (``SessionCostCounter``) run up since the baseline was taken; None with no cost.

    The counted cost only grows, so it is below a baseline only when that baseline was saved as a raw running cost
    before the counter was kept: nothing is charged then, rather than the whole session.
    """
    if counted_usd is None:
        return None
    return max(counted_usd - baseline_usd, 0.0)


def _is_same_window(first: float | None, second: float | None) -> bool:
    if first is None or second is None:
        return first is None and second is None
    return abs(first - second) <= _RESET_MOVE_TOLERANCE_SECONDS


def _limit_in(reading: UsageReading, key: str) -> UsageLimit | None:
    return next((limit for limit in reading.limits if limit.key == key), None)


class AccountLimits(MutableModel):
    """One account's plan limits as its agents last learned them, with recent readings for the forecast."""

    readings: deque[UsageReading] = Field(default_factory=lambda: deque(maxlen=_MAX_READINGS))
    latest: UsageReading | None = Field(default=None)

    def observe(self, limits: tuple[UsageLimit, ...], learned_at: float) -> bool:
        """Take a reading an agent learned at ``learned_at``; True when it is now the account's latest.

        A reading older than the latest one (an idle chat's file, read again after a restart or when
        it is first tracked) is ignored, so one chat's stale figure never covers another's fresh one.
        A reading with no limits (a harness that reports none) says nothing about the account.
        """
        if not limits or (self.latest is not None and learned_at < self.latest.observed_at):
            return False
        reading = UsageReading(observed_at=learned_at, limits=limits)
        if self.latest is not None and self.latest.limits == limits:
            self.latest = reading
            return False
        self.latest = reading
        self.readings.append(reading)
        return True


@pure
def live_limits(limits: tuple[UsageLimit, ...], now: float) -> tuple[UsageLimit, ...]:
    """The limits whose window has not reset yet: a passed reset makes the old percentage meaningless."""
    return tuple(limit for limit in limits if limit.resets_at is None or limit.resets_at > now)


@pure
def derive_usage(
    state: UsageStateFile,
    account: AccountLimits | None,
    replies: ChatReplyFigures | None,
    now: float,
    billing: BillingKind | None,
    cost_baseline: CostBaseline | None,
    counted_session_cost_usd: float | None,
) -> AgentUsage:
    """What an agent's chat shows now, from its own file, its account's limits and its replies' figures.

    The session's cost counts only what was run up on the agent's current account: ``counted_session_cost_usd``
    (the session's :class:`SessionCostCounter`) less ``cost_baseline``, where it stood when the agent moved to it
    (None: nothing to subtract); ``replies`` already counts from that move.
    """
    limits = live_limits(account.latest.limits, now) if account is not None and account.latest is not None else ()
    readings = tuple(account.readings) if account is not None else ()
    meters = tuple(
        UsageMeter(
            key=limit.key,
            label=label_of_limit(limit.key),
            used_pct=limit.used_pct,
            resets_at=limit.resets_at,
            forecast=project_runs_out_at(readings, limit.key, now),
        )
        for limit in limits
    )
    worst = max(meters, key=lambda meter: meter.used_pct, default=None)
    baseline_usd = cost_baseline.session_cost_usd if cost_baseline is not None else 0.0
    return AgentUsage(
        meters=meters,
        worst_key=worst.key if worst is not None else None,
        context_used_pct=state.context_used_pct,
        session_cost_usd=cost_since(counted_session_cost_usd, baseline_usd),
        chat_input_tokens=replies.input_tokens if replies is not None else None,
        chat_output_tokens=replies.output_tokens if replies is not None else None,
        chat_cached_tokens=replies.cached_tokens if replies is not None else None,
        billing=billing,
        chat_cost_usd=replies.cost_usd if replies is not None else None,
        chat_costed_replies=replies.costed_replies if replies is not None else 0,
        last_reply_cost_usd=replies.last_reply_cost_usd if replies is not None else None,
        is_chat_cost_estimated=replies.is_cost_estimated if replies is not None else False,
        is_chat_cost_partial=replies.is_cost_partial if replies is not None else False,
    )


@pure
def project_runs_out_at(readings: tuple[UsageReading, ...], key: str, now: float) -> UsageForecast | None:
    """A linear projection of when the ``key`` limit reaches 100%, from its recent readings.

    A limit holds its value between readings (a reading is taken only when it changed), so the
    pace is the rise from its value at the start of the recent window to its latest value, over
    the time from then to ``now``. Only readings of the limit's current window count. None
    until there are two of them and what it projects from spans ``FORECAST_MIN_SPAN_SECONDS``.
    """
    points = [(reading.observed_at, limit) for reading in readings if (limit := _limit_in(reading, key)) is not None]
    if not points:
        return None
    latest_at, latest = points[-1]
    in_window = [(at, limit) for at, limit in points if _is_same_window(limit.resets_at, latest.resets_at)]
    cutoff = now - FORECAST_WINDOW_SECONDS
    before_cutoff = [(at, limit) for at, limit in in_window if at <= cutoff]
    after_cutoff = [(at, limit) for at, limit in in_window if at > cutoff]
    if before_cutoff:
        start_at, start_pct = cutoff, before_cutoff[-1][1].used_pct
    else:
        start_at, start_pct = after_cutoff[0][0], after_cutoff[0][1].used_pct
    span = now - start_at
    if len(in_window) < 2 or span < FORECAST_MIN_SPAN_SECONDS:
        return None
    if latest.used_pct >= 100:
        return UsageForecast(runs_out_at=latest_at)
    rate = (latest.used_pct - start_pct) / span
    if rate <= 0:
        return UsageForecast(runs_out_at=None)
    runs_out_at = now + (100 - latest.used_pct) / rate
    if latest.resets_at is not None and runs_out_at >= latest.resets_at:
        return UsageForecast(runs_out_at=None)
    return UsageForecast(runs_out_at=round(runs_out_at))

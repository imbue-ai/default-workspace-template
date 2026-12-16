"""What the page shows, computed from the store: the limit cards, the activity figures, and one row's detail.

Cost (pay-per-use accounts only) is the sum of each reply's or call's own reported cost, else its tokens at the
model's list price (``prices.py``), priced here at query time so a newer price table re-prices history. Tokens with no
reported cost are summed per model in SQL and each model's sum is priced once; a total that includes an estimate says so.

Attribution (design section 4): an agent's kind comes from its labels; a call from code is attributed by its
caller (``routine:<id>``, a registered app's name or one of its ``<app>-<role>`` programs, ``script:<path>`` -- under
that app when the path is in an app's folder or venv --, anything else as named). Nothing is dropped: an unclassified use is shown as such.
"""

import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, time, timedelta, tzinfo
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, assert_never
from urllib.parse import quote

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from usage.api_models import (
    AccountRow,
    AgentRef,
    CallRow,
    DayTokens,
    EntityDetail,
    EntityRow,
    Health,
    LimitCard,
    LimitMeter,
    OpenTarget,
    RawRecord,
    Spend,
    SummaryResponse,
    TokenSplit,
)
from usage.data_types import (
    ZERO_USD,
    Accounts,
    AgentKind,
    Billing,
    EntityGroup,
    OpenTargetType,
    TokenCounts,
    UsageSource,
    epoch_seconds_of,
    usd_of,
)
from usage.interfaces import PriceSourceInterface
from usage.limits import drop_spikes, label_of_limit, window_seconds
from usage.prices import estimate_cost

# The nightly Caretaker is a chat of its own, and the page calls it by what the person sees it as.
CHECK_UP_NAME: Final = "Nightly check-up"
RANGE_DAYS: Final[Mapping[str, int]] = {"today": 1, "7d": 7, "30d": 30}
DEFAULT_RANGE: Final = "7d"
CHART_DAYS: Final = 30
RAW_ROWS_SHOWN: Final = 25
# How much of a script path's SHA-256 its row's key keeps.
SCRIPT_KEY_DIGEST_CHARS: Final = 16
# The folder the workspace's apps live in (``system/apps``, which ``apps`` at the root links to).
APPS_FOLDER_NAME: Final = "apps"
CALLS_SHOWN: Final = 100
# How many minutes' local days one summary keeps worked out: a month of minutes, more than the chart's rows span.
LOCAL_DAY_CACHE_SIZE: Final = 50_000
# Totals are shown to the hundredth of a cent, one call's cost to the ten-thousandth.
TOTAL_USD_STEP: Final = Decimal("0.0001")
CALL_USD_STEP: Final = Decimal("0.000001")
_TOKENS_SQL: Final = "(COALESCE(input_uncached,0)+COALESCE(cache_read,0)+COALESCE(cache_write,0)+COALESCE(output,0))"
_REPORTED_SQL: Final = "(input_uncached IS NOT NULL OR output IS NOT NULL)"
# Per group of rows: the reported costs, and the tokens of the rows that reported none (which an estimate prices).
COST_SQL: Final = (
    "SUM(cost_usd) AS cost, SUM(cost_usd IS NULL) AS no_cost, "
    f"SUM(cost_usd IS NULL AND {_REPORTED_SQL}) AS unpriced_n, "
    "SUM(CASE WHEN cost_usd IS NULL THEN COALESCE(input_uncached,0) ELSE 0 END) AS unpriced_input, "
    "SUM(CASE WHEN cost_usd IS NULL THEN COALESCE(cache_read,0) ELSE 0 END) AS unpriced_cache_read, "
    "SUM(CASE WHEN cost_usd IS NULL THEN COALESCE(cache_write,0) ELSE 0 END) AS unpriced_cache_write, "
    "SUM(CASE WHEN cost_usd IS NULL THEN COALESCE(output,0) ELSE 0 END) AS unpriced_output"
)


class GroupCost(FrozenModel):
    """What one group of rows of one model cost."""

    usd: Decimal = Field(description="Reported costs plus the estimate, if any")
    is_estimated: bool = Field(
        description="Whether an estimate from list prices is included"
    )
    unknown: int = Field(description="Rows with no reported cost and no estimate")
    priced: int = Field(description="Rows whose cost is reported or estimated")


NO_COST: Final = GroupCost(usd=ZERO_USD, is_estimated=False, unknown=0, priced=0)


class EntityKey(FrozenModel):
    """Which row of "Where it went" some use belongs to, and how that row is named."""

    key: str = Field(description="The row's id, e.g. chat:<chat id>")
    group: EntityGroup = Field(description="Its chart series")
    label: str = Field(description="Its kind as shown")
    name: str = Field(description="What it is called")


class _GroupedUse(FrozenModel):
    """One grouped row of the store (a source, agent or caller, account, billing, model and day), attributed."""

    entity: EntityKey = Field(description="The row of the page it belongs to")
    is_agent: bool = Field(
        description="Whether it is an agent's replies (else calls from code)"
    )
    is_named_by_agent: bool = Field(
        description="Whether its name comes from its agent's record"
    )
    is_removed: bool = Field(description="Whether its agent has been removed")
    day: str = Field(description="Its local day")
    last_ts: str = Field(description="Its latest use (UTC ISO)")
    tokens: int = Field(description="Its tokens")
    replies: int = Field(description="Its replies or calls")
    unreported: int = Field(description="Those whose tokens were not reported")
    account_id: str = Field(description="Its account, empty when none was recorded")
    account_label: str = Field(description="That account's label")
    billing: Billing | None = Field(description="How it is billed")
    cost: GroupCost | None = Field(
        description="What it cost, on a pay-per-use account; None for plan use"
    )


def sum_costs(costs: Sequence[GroupCost]) -> GroupCost:
    return GroupCost(
        usd=sum((cost.usd for cost in costs), ZERO_USD),
        is_estimated=any(cost.is_estimated for cost in costs),
        unknown=sum(cost.unknown for cost in costs),
        priced=sum(cost.priced for cost in costs),
    )


def price_group(
    row: Mapping[str, Any] | sqlite3.Row, prices: PriceSourceInterface
) -> GroupCost:
    """The cost of a group of rows selected with ``COST_SQL`` and grouped by model."""
    reported = usd_of(row["cost"]) or ZERO_USD
    n_rows, no_cost, unpriced = (
        int(row["n"] or 0),
        int(row["no_cost"] or 0),
        int(row["unpriced_n"] or 0),
    )
    if unpriced:
        tokens = TokenCounts(
            input_uncached=int(row["unpriced_input"] or 0),
            cache_read=int(row["unpriced_cache_read"] or 0),
            cache_write=int(row["unpriced_cache_write"] or 0),
            output=int(row["unpriced_output"] or 0),
        )
        estimate = estimate_cost(prices, row["model"], tokens)
        if estimate is not None:
            return GroupCost(
                usd=reported + estimate,
                is_estimated=True,
                unknown=no_cost - unpriced,
                priced=n_rows - no_cost + unpriced,
            )
    return GroupCost(
        usd=reported, is_estimated=False, unknown=no_cost, priced=n_rows - no_cost
    )


def day_bounds(now: datetime, zone: tzinfo, days: int) -> str:
    """The UTC ISO time of local midnight ``days - 1`` days before today, in the browser's time zone.

    The day is counted on the calendar, so a day with a daylight-saving change in it is 23 or 25 hours long.
    """
    start_day = now.astimezone(zone).date() - timedelta(days=days - 1)
    return _iso(datetime.combine(start_day, time.min, tzinfo=zone))


def local_day_of(zone: tzinfo) -> Callable[[str | None], str | None]:
    """The local date (``YYYY-MM-DD``) in ``zone`` of a row's UTC ISO time, for SQL to group by; None for a bad time.

    Each time is converted with its own offset, so a row from before a daylight-saving change lands on its own day.
    Results are kept per minute of the time, the finest step a zone's offset moves in.
    """

    @lru_cache(maxsize=LOCAL_DAY_CACHE_SIZE)
    def local_day_of_minute(minute: str) -> str | None:
        try:
            moment = datetime.fromisoformat(minute + ":00+00:00")
        except ValueError:
            return None
        return moment.astimezone(zone).date().isoformat()

    def local_day(ts: str | None) -> str | None:
        return local_day_of_minute(ts[:16]) if isinstance(ts, str) else None

    return local_day


def _iso(moment: datetime) -> str:
    return (
        moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _rounded(usd: Decimal, step: Decimal) -> Decimal:
    return usd.quantize(step)


def app_of_script(script: Path, app_names: frozenset[str]) -> str | None:
    """The registered app whose folder holds ``script`` (its code or its venv's entry point); None for any other script.

    An app's folder is ``system/apps/<folder>`` (``apps/`` links to it), named as the app is or with ``_`` for ``-``.
    """
    parts = script.parts
    for index in range(len(parts) - 2, -1, -1):
        if parts[index] != APPS_FOLDER_NAME:
            continue
        folder = parts[index + 1]
        for name in (folder, folder.replace("_", "-")):
            if name in app_names:
                return name
    return None


def caller_entity(caller: str | None, app_names: frozenset[str]) -> EntityKey:
    """The row a call from code belongs to, by its caller."""
    if not caller:
        return EntityKey(
            key="caller:",
            group=EntityGroup.APPS,
            label="Unknown caller",
            name="Unknown caller",
        )
    if caller.startswith("routine:"):
        routine = caller.removeprefix("routine:")
        if routine == "caretaker":
            return EntityKey(
                key="routine:caretaker",
                group=EntityGroup.CHATS,
                label="Chat",
                name=CHECK_UP_NAME,
            )
        return EntityKey(
            key=f"routine:{routine}",
            group=EntityGroup.APPS,
            label="Routine",
            name=routine,
        )
    app = caller.removeprefix("app:")
    if app in app_names:
        return EntityKey(
            key=f"app:{app}", group=EntityGroup.APPS, label="App", name=app
        )
    owner = next(
        (
            name
            for name in sorted(app_names, key=len, reverse=True)
            if app.startswith(f"{name}-")
        ),
        None,
    )
    if owner is not None:
        return EntityKey(
            key=f"app:{owner}", group=EntityGroup.APPS, label="App", name=owner
        )
    if caller.startswith("script:"):
        script = Path(caller.removeprefix("script:"))
        script_app = app_of_script(script, app_names)
        if script_app is not None:
            return EntityKey(
                key=f"app:{script_app}",
                group=EntityGroup.APPS,
                label="App",
                name=script_app,
            )
        # The row's key names the script by a digest of its path, so the page's rows carry no local path.
        digest = hashlib.sha256(str(script).encode("utf-8")).hexdigest()[
            :SCRIPT_KEY_DIGEST_CHARS
        ]
        return EntityKey(
            key=f"caller:script:{digest}",
            group=EntityGroup.APPS,
            label="Script",
            name=script.name,
        )
    return EntityKey(
        key=f"caller:{caller}", group=EntityGroup.APPS, label="Code", name=caller
    )


def agent_entity(
    agent: Mapping[str, Any] | sqlite3.Row | None, agent_id: str | None
) -> EntityKey:
    """The row an agent's replies belong to, by its kind."""
    if agent is None:
        return EntityKey(
            key=f"agent:{agent_id}",
            group=EntityGroup.AGENTS,
            label="Agent",
            name=agent_id or "Unknown agent",
        )
    name = agent["display_name"] or agent["name"] or agent["agent_id"]
    kind = AgentKind(agent["kind"]) if agent["kind"] in AgentKind else AgentKind.OTHER
    match kind:
        case AgentKind.CHAT | AgentKind.CARETAKER:
            # The nightly check-up is a chat of its own, which the chat app opens by its agent's id.
            chat_id = agent["chat_id"] or agent["agent_id"]
            return EntityKey(
                key=f"chat:{chat_id}", group=EntityGroup.CHATS, label="Chat", name=name
            )
        case AgentKind.ROUTINE:
            return EntityKey(
                key=f"routine:{agent['routine']}",
                group=EntityGroup.APPS,
                label="Routine",
                name=agent["routine"] or name,
            )
        case AgentKind.HELPER:
            return EntityKey(
                key=f"agent:{agent['agent_id']}",
                group=EntityGroup.AGENTS,
                label="Helper",
                name=name,
            )
        case AgentKind.OTHER:
            return EntityKey(
                key=f"agent:{agent['agent_id']}",
                group=EntityGroup.AGENTS,
                label="Agent",
                name=name,
            )
        case _ as unreachable:
            assert_never(unreachable)


def _agents(connection: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {
        row["agent_id"]: row
        for row in connection.execute("SELECT * FROM agents ORDER BY created_at")
    }


def _grouped_uses(
    connection: sqlite3.Connection,
    since: str,
    zone: tzinfo,
    accounts: Accounts,
    app_names: frozenset[str],
    prices: PriceSourceInterface,
) -> list[_GroupedUse]:
    """The store's use since ``since``, grouped by source, agent or caller, account, billing, model and local day."""
    agents = _agents(connection)
    connection.create_function("local_day", 1, local_day_of(zone), deterministic=True)
    rows = connection.execute(
        f"SELECT source, agent_id, caller, account_id, billing, model, local_day(ts) AS day, MAX(ts) AS last_ts, "
        f"COUNT(*) AS n, SUM({_TOKENS_SQL}) AS tokens, SUM(NOT {_REPORTED_SQL}) AS unreported, {COST_SQL} "
        f"FROM usage WHERE ts >= ? GROUP BY source, agent_id, caller, account_id, billing, model, day",
        (since,),
    ).fetchall()
    uses: list[_GroupedUse] = []
    for row in rows:
        is_agent = row["source"] == UsageSource.AGENT
        agent = agents.get(row["agent_id"]) if is_agent else None
        billing = accounts.billing(row["account_id"], row["billing"])
        uses.append(
            _GroupedUse(
                entity=agent_entity(agent, row["agent_id"])
                if is_agent
                else caller_entity(row["caller"], app_names),
                is_agent=is_agent,
                is_named_by_agent=agent is not None,
                is_removed=is_agent
                and (agent is None or agent["removed_at"] is not None),
                day=row["day"],
                last_ts=row["last_ts"],
                tokens=int(row["tokens"] or 0),
                replies=int(row["n"]),
                unreported=int(row["unreported"] or 0),
                account_id=row["account_id"] or "",
                account_label=accounts.label(row["account_id"]),
                billing=billing,
                cost=price_group(row, prices) if billing == Billing.API_KEY else None,
            )
        )
    return uses


def _entity_row(
    uses: Sequence[_GroupedUse], total_tokens: int, links: Mapping[str, str | None]
) -> EntityRow:
    """One row of "Where it went" from its uses in the range (newest name wins for an agent that was renamed)."""
    first = uses[0].entity
    named = max(
        (use for use in uses if use.is_named_by_agent),
        key=lambda use: use.last_ts,
        default=None,
    )
    name = named.entity.name if named is not None else first.name
    tokens = sum(use.tokens for use in uses)
    tokens_by_account: dict[str, int] = {}
    for use in uses:
        tokens_by_account[use.account_id] = (
            tokens_by_account.get(use.account_id, 0) + use.tokens
        )
    main_account = max(
        tokens_by_account, key=lambda account: tokens_by_account[account]
    )
    main_label = next(
        use.account_label for use in uses if use.account_id == main_account
    )
    others = len(tokens_by_account) - 1
    costs = [use.cost for use in uses if use.cost is not None]
    cost = sum_costs(costs) if costs else None
    is_removed = all(use.is_removed for use in uses)
    return EntityRow(
        key=first.key,
        name=name,
        group=first.group,
        label=first.label,
        account=main_label + (f" and {others} more" if others else ""),
        tokens=tokens,
        replies=sum(use.replies for use in uses),
        unreported=sum(use.unreported for use in uses),
        share=tokens / total_tokens if total_tokens else 0.0,
        cost_usd=_rounded(cost.usd, TOTAL_USD_STEP) if cost is not None else None,
        cost_is_estimated=cost.is_estimated if cost is not None else False,
        cost_unknown=cost.unknown if cost is not None else 0,
        is_removed=is_removed,
        open=open_target(first.key, is_removed, links),
    )


def _account_row(uses: Sequence[_GroupedUse]) -> AccountRow:
    """One account's use in the range."""
    first = uses[0]
    cost = sum_costs([use.cost for use in uses if use.cost is not None])
    return AccountRow(
        account_id=first.account_id or None,
        label=first.account_label,
        billing=first.billing,
        chats=sum(use.tokens for use in uses if use.entity.group == EntityGroup.CHATS),
        agents=sum(
            use.tokens for use in uses if use.entity.group == EntityGroup.AGENTS
        ),
        apps=sum(use.tokens for use in uses if use.entity.group == EntityGroup.APPS),
        cost_usd=_rounded(cost.usd, TOTAL_USD_STEP),
        cost_is_estimated=cost.is_estimated,
        unknown_cost=cost.unknown,
    )


def _chart_days(
    uses: Sequence[_GroupedUse], now: datetime, zone: tzinfo
) -> list[DayTokens]:
    """The last ``CHART_DAYS`` local days, oldest first, each day's tokens by series."""
    tokens_by_day_and_group: dict[tuple[str, EntityGroup], int] = {}
    for use in uses:
        slot = (use.day, use.entity.group)
        tokens_by_day_and_group[slot] = (
            tokens_by_day_and_group.get(slot, 0) + use.tokens
        )
    local_today = now.astimezone(zone).date()
    days: list[DayTokens] = []
    for offset in range(CHART_DAYS - 1, -1, -1):
        date = (local_today - timedelta(days=offset)).isoformat()
        days.append(
            DayTokens(
                date=date,
                chats=tokens_by_day_and_group.get((date, EntityGroup.CHATS), 0),
                agents=tokens_by_day_and_group.get((date, EntityGroup.AGENTS), 0),
                apps=tokens_by_day_and_group.get((date, EntityGroup.APPS), 0),
            )
        )
    return days


def summary(
    connection: sqlite3.Connection,
    *,
    range_key: str,
    zone: tzinfo,
    now: datetime,
    accounts: Accounts,
    app_names: frozenset[str],
    links: Mapping[str, str | None],
    prices: PriceSourceInterface,
    ingest_stopped: str | None,
) -> SummaryResponse:
    """Everything the page draws, for one range; ``ingest_stopped`` is why the ingest is not reading, if it is not."""
    shown_range = range_key if range_key in RANGE_DAYS else DEFAULT_RANGE
    range_start = day_bounds(now, zone, RANGE_DAYS[shown_range])
    chart_uses = _grouped_uses(
        connection,
        day_bounds(now, zone, CHART_DAYS),
        zone,
        accounts,
        app_names,
        prices,
    )
    uses = [use for use in chart_uses if use.last_ts >= range_start]

    # Gather the range's uses by row and by account, in the order they first appear
    by_entity: dict[str, list[_GroupedUse]] = {}
    by_account: dict[str, list[_GroupedUse]] = {}
    for use in uses:
        by_entity.setdefault(use.entity.key, []).append(use)
        by_account.setdefault(use.account_id, []).append(use)

    # Build the rows, biggest first, and the pay-per-use spend
    total_tokens = sum(use.tokens for use in uses)
    entity_rows = sorted(
        (
            _entity_row(of_entity, total_tokens, links)
            for of_entity in by_entity.values()
        ),
        key=lambda row: row.tokens,
        reverse=True,
    )
    account_rows = sorted(
        (_account_row(of_account) for of_account in by_account.values()),
        key=lambda row: -(row.chats + row.agents + row.apps),
    )
    per_use = [use for use in uses if use.cost is not None]
    spend = sum_costs([use.cost for use in per_use if use.cost is not None])
    return SummaryResponse(
        generated_at=_iso(now),
        range=shown_range,
        range_start=range_start,
        limits=limit_cards(
            connection, now=now, since=range_start, accounts=accounts, prices=prices
        ),
        spend=Spend(
            known_usd=_rounded(spend.usd, TOTAL_USD_STEP),
            unknown_calls=spend.unknown,
            has_per_use=bool(per_use),
            cost_is_estimated=spend.is_estimated,
        ),
        days=_chart_days(chart_uses, now, zone),
        entities=entity_rows,
        accounts=account_rows,
        health=health(connection, ingest_stopped),
    )


def open_target(
    key: str, is_removed: bool, links: Mapping[str, str | None]
) -> OpenTarget:
    """What the row's button opens: the chat, the routine's runs, the app, or else the row's drawer.

    The page never shows what was said: a conversation is read in the chat app, which a shared copy of this app does
    not reach.
    """
    kind, _, ident = key.partition(":")
    chat, routines, app = (
        links.get("chat"),
        links.get("routines"),
        links.get(f"app:{ident}"),
    )
    if kind == "chat" and not is_removed and chat:
        return OpenTarget(
            type=OpenTargetType.CHAT,
            label="Open chat",
            url=f"{chat}/?chat={quote(ident, safe='')}",
        )
    if kind == "routine" and ident != "caretaker" and routines:
        return OpenTarget(
            type=OpenTargetType.ROUTINE,
            label="Open routine",
            url=f"{routines}/{quote(ident, safe='')}",
        )
    if kind == "app" and app:
        return OpenTarget(type=OpenTargetType.APP, label="Open app", url=app)
    return OpenTarget(type=OpenTargetType.DETAILS, label="Details", url=None)


def lead_chat_url(
    members: Sequence[sqlite3.Row],
    agents: Mapping[str, sqlite3.Row],
    links: Mapping[str, str | None],
) -> str | None:
    """Where a helper's work can be followed: the chat of the agent that started it, while that chat exists."""
    lead = agents.get(members[-1]["lead_agent"] or "") if members else None
    if lead is None or lead["removed_at"] is not None or not links.get("chat"):
        return None
    return (
        f"{links['chat']}/?chat={quote(lead['chat_id'] or lead['agent_id'], safe='')}"
    )


def _limit_meter(
    connection: sqlite3.Connection,
    reading: sqlite3.Row,
    now_s: float,
    runs: Sequence[tuple[float, float]],
) -> LimitMeter:
    """One limit of an account, with its readings and the account's tokens since its window began.

    A limit whose window its key does not name gets its latest reading only: no history and no tokens, rather than
    figures over a window it may not have.
    """
    # A reset time stored before the reader checked its range is taken as unknown.
    resets_at = epoch_seconds_of(reading["resets_at"])
    window = window_seconds(reading["key"])
    window_start = (
        None
        if window is None
        else (resets_at - window if resets_at is not None else now_s - window)
    )
    points = (
        []
        if window_start is None
        else [
            [row["observed_at"], row["used_pct"]]
            for row in connection.execute(
                "SELECT observed_at, used_pct FROM limit_reading WHERE account_id = ? AND key = ? AND observed_at >= ? "
                "ORDER BY observed_at",
                (reading["account_id"], reading["key"], window_start),
            )
        ]
    )
    tokens = (
        None
        if window_start is None
        else connection.execute(
            f"SELECT SUM({_TOKENS_SQL}) FROM usage WHERE account_id = ? AND ts >= ?",
            (reading["account_id"], _iso(datetime.fromtimestamp(window_start, UTC))),
        ).fetchone()[0]
    )
    return LimitMeter(
        key=reading["key"],
        label=label_of_limit(reading["key"]),
        used_pct=reading["used_pct"],
        resets_at=resets_at,
        observed_at=reading["observed_at"],
        window_start=window_start,
        tokens_in_window=None if window_start is None else int(tokens or 0),
        points=drop_spikes(points),
        covered=[]
        if window_start is None
        else [
            [max(start, window_start), min(end, now_s)]
            for start, end in runs
            if end >= window_start
        ],
    )


def _window_length(meter: LimitMeter) -> float:
    """How long the meter's window lasts, for drawing the shortest first; an unknown window goes last."""
    return window_seconds(meter.key) or float("inf")


def limit_cards(
    connection: sqlite3.Connection,
    *,
    now: datetime,
    since: str,
    accounts: Accounts,
    prices: PriceSourceInterface,
) -> list[LimitCard]:
    """Per signed-in account that has been used, each limit still in its window with its readings since the window began; an account that reports no limit gets a card without meters, and one never used gets none.

    A pay-per-use account's card says what it cost since ``since`` (the page's range). The usage queries are bounded by
    a window or read one account through its index; the latest-reading lookup reads the whole ``limit_reading`` table
    through its primary key, which holds one row per change of a limit, so it grows with the history of limit changes,
    not with use.
    """
    now_s = now.timestamp()
    runs = [
        (row["started_at"], row["last_seen_at"])
        for row in connection.execute(
            "SELECT started_at, last_seen_at FROM sampler_run ORDER BY started_at"
        )
    ]

    # Each account's limits still in their window, shortest window first
    meters_by_account: dict[str, list[LimitMeter]] = {}
    for reading in connection.execute(
        "SELECT r.* FROM limit_reading r JOIN (SELECT account_id, key, MAX(observed_at) AS at FROM limit_reading "
        "GROUP BY account_id, key) m ON r.account_id = m.account_id AND r.key = m.key AND r.observed_at = m.at "
        "ORDER BY r.account_id, r.key DESC"
    ).fetchall():
        if reading["resets_at"] is None or reading["resets_at"] > now_s:
            meters_by_account.setdefault(reading["account_id"], []).append(
                _limit_meter(connection, reading, now_s, runs)
            )

    # A signed-in account that reports no limit still gets a card once it has been used (its spend or tokens show
    # there); one that has not been used yet is left out, as it has nothing to graph or bill.
    for account_id in accounts.by_id:
        is_used = connection.execute(
            "SELECT 1 FROM usage WHERE account_id = ? LIMIT 1", (account_id,)
        ).fetchone()
        if account_id not in meters_by_account and is_used is not None:
            meters_by_account[account_id] = []

    # A pay-per-use account's cost in the range: every reply and call on it, as the activity figures price them.
    costs_by_account: dict[str, list[GroupCost]] = {}
    for row in connection.execute(
        f"SELECT account_id, billing, model, COUNT(*) AS n, {COST_SQL} FROM usage WHERE account_id IS NOT NULL "
        "AND ts >= ? GROUP BY account_id, billing, model",
        (since,),
    ):
        if accounts.billing(row["account_id"], row["billing"]) == Billing.API_KEY:
            costs_by_account.setdefault(row["account_id"], []).append(
                price_group(row, prices)
            )

    cards: list[LimitCard] = []
    for account_id, meters in meters_by_account.items():
        billing = accounts.billing(account_id, None)
        spent = sum_costs(costs_by_account.get(account_id, []))
        is_shown = billing == Billing.API_KEY and spent.priced > 0
        cards.append(
            LimitCard(
                account_id=account_id,
                label=accounts.label(account_id),
                billing=billing,
                meters=sorted(meters, key=_window_length),
                spent_usd=_rounded(spent.usd, TOTAL_USD_STEP) if is_shown else None,
                cost_is_estimated=spent.is_estimated if is_shown else False,
            )
        )
    return cards


def health(connection: sqlite3.Connection, ingest_stopped: str | None) -> Health:
    stored = {
        row["key"]: row["value"]
        for row in connection.execute("SELECT key, value FROM health")
    }
    return Health(
        skipped_lines=int(stored.get("skipped_lines", 0)),
        last_tick_ms=stored.get("last_tick_ms"),
        last_tick_at=stored.get("last_tick_at"),
        rows=connection.execute("SELECT COUNT(*) FROM usage").fetchone()[0],
        ingest_stopped=ingest_stopped,
    )


def _rows_of_entity(
    connection: sqlite3.Connection, key: str, since: str, app_names: frozenset[str]
) -> list[sqlite3.Row]:
    """The usage rows (newest first) attributed to ``key`` since ``since``."""
    kind, _, ident = key.partition(":")
    agents = _agents(connection)
    agent_ids = (
        [
            agent_id
            for agent_id, agent in agents.items()
            if agent_entity(agent, agent_id).key == key
        ]
        if kind in ("chat", "agent", "routine")
        else []
    )
    if kind == "agent" and ident and ident not in agent_ids:
        agent_ids.append(ident)
    rows: list[sqlite3.Row] = []
    if agent_ids:
        marks = ",".join("?" * len(agent_ids))
        rows += connection.execute(
            f"SELECT * FROM usage WHERE source = 'agent' AND agent_id IN ({marks}) AND ts >= ?",
            (*agent_ids, since),
        ).fetchall()
    callers = [
        row["caller"]
        for row in connection.execute(
            "SELECT DISTINCT caller FROM usage WHERE source = 'call'"
        )
        if caller_entity(row["caller"], app_names).key == key
    ]
    for caller in callers:
        rows += connection.execute(
            "SELECT * FROM usage WHERE source = 'call' AND caller IS ? AND ts >= ?",
            (caller, since),
        ).fetchall()
    return sorted(rows, key=lambda row: row["ts"], reverse=True)


def entity_detail(
    connection: sqlite3.Connection,
    *,
    key: str,
    range_key: str,
    zone: tzinfo,
    now: datetime,
    accounts: Accounts,
    app_names: frozenset[str],
    links: Mapping[str, str | None],
    prices: PriceSourceInterface,
    is_guest: bool,
) -> EntityDetail | None:
    """One row's drawer: what it is, what opens it, its agents or calls, and its latest raw records.

    A share guest (``is_guest``) gets no raw records and no local paths: those are the owner's to see.
    """
    since = day_bounds(now, zone, RANGE_DAYS.get(range_key, RANGE_DAYS[DEFAULT_RANGE]))
    rows = _rows_of_entity(connection, key, since, app_names)
    agents = _agents(connection)
    kind, _, ident = key.partition(":")
    members = [
        agent
        for agent_id, agent in agents.items()
        if agent_entity(agent, agent_id).key == key
    ]
    if not rows and not members:
        return None
    tokens_by_agent: dict[str, int] = {}
    for row in rows:
        if row["agent_id"]:
            tokens_by_agent[row["agent_id"]] = tokens_by_agent.get(
                row["agent_id"], 0
            ) + _tokens(row)
    is_removed = bool(members) and all(
        agent["removed_at"] is not None for agent in members
    )
    entity = (
        agent_entity(members[-1], members[-1]["agent_id"])
        if members
        else caller_entity(rows[0]["caller"], app_names)
    )
    member_name = (
        (members[-1]["display_name"] or members[-1]["name"]) if members else None
    )
    if kind == "routine":
        name = CHECK_UP_NAME if ident == "caretaker" else ident
    elif member_name is not None:
        name = member_name
    elif kind == "agent":
        name = agent_entity(None, ident).name
    else:
        name = entity.name
    return EntityDetail(
        key=key,
        name=name,
        label=entity.label,
        is_removed=is_removed,
        open=open_target(key, is_removed, links),
        chat_url=lead_chat_url(members, agents, links) if kind == "agent" else None,
        agents=[
            AgentRef(
                agent_id=agent["agent_id"],
                name=agent["display_name"] or agent["name"],
                harness=agent["harness"],
                created_at=agent["created_at"],
                removed_at=agent["removed_at"],
                tokens=tokens_by_agent.get(agent["agent_id"], 0),
            )
            for agent in reversed(members)
        ],
        sidechain_tokens=sum(_tokens(row) for row in rows if row["sidechain"]),
        calls=[
            _call_row(row, accounts, prices, is_guest)
            for row in rows
            if row["source"] == UsageSource.CALL
        ][:CALLS_SHOWN],
        raw=[] if is_guest else [raw_record(row) for row in rows[:RAW_ROWS_SHOWN]],
        raw_total=len(rows),
    )


def _call_row(
    row: sqlite3.Row, accounts: Accounts, prices: PriceSourceInterface, is_guest: bool
) -> CallRow:
    """One call from code for the drawer, its cost estimated from list prices when it reported none.

    A share guest sees a script caller by its file name, not its path.
    """
    billing = accounts.billing(row["account_id"], row["billing"])
    reported = usd_of(row["cost_usd"])
    is_estimable = reported is None and billing == Billing.API_KEY and _is_reported(row)
    estimate = (
        estimate_cost(prices, row["model"], _token_counts(row))
        if is_estimable
        else None
    )
    cost = reported if reported is not None else estimate
    return CallRow(
        id=row["id"],
        ts=row["ts"],
        caller=_caller_for_guest(row["caller"]) if is_guest else row["caller"],
        model=row["model"],
        outcome=row["outcome"],
        account=accounts.label(row["account_id"]),
        tokens=_tokens(row) if _is_reported(row) else None,
        cost_usd=_rounded(cost, CALL_USD_STEP) if cost is not None else None,
        cost_is_estimated=estimate is not None,
        billing=billing,
    )


def _caller_for_guest(caller: str | None) -> str | None:
    if caller is None or not caller.startswith("script:"):
        return caller
    return f"script:{Path(caller.removeprefix('script:')).name}"


def _token_counts(row: sqlite3.Row) -> TokenCounts:
    return TokenCounts(
        input_uncached=int(row["input_uncached"] or 0),
        cache_read=int(row["cache_read"] or 0),
        cache_write=int(row["cache_write"] or 0),
        output=int(row["output"] or 0),
    )


def _tokens(row: sqlite3.Row) -> int:
    counts = _token_counts(row)
    return (
        counts.input_uncached + counts.cache_read + counts.cache_write + counts.output
    )


def _is_reported(row: sqlite3.Row) -> bool:
    return row["input_uncached"] is not None or row["output"] is not None


def raw_record(row: sqlite3.Row) -> RawRecord:
    """A usage row as stored, with its raw source record parsed for pretty-printing."""
    raw: Any = None
    if row["raw_json"]:
        try:
            raw = json.loads(row["raw_json"])
        except ValueError:
            raw = row["raw_json"]
    try:
        ref = json.loads(row["raw_ref"]) if row["raw_ref"] else None
    except ValueError:
        ref = row["raw_ref"]
    return RawRecord(
        id=row["id"],
        source=row["source"],
        ts=row["ts"],
        ts_estimated=bool(row["ts_estimated"]),
        model=row["model"],
        tokens=TokenSplit(
            input_uncached=row["input_uncached"],
            cache_read=row["cache_read"],
            cache_write=row["cache_write"],
            output=row["output"],
        ),
        cost_usd=usd_of(row["cost_usd"]),
        source_ref=ref,
        record=raw,
    )

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from usage.data_types import Accounts, accounts_of_listing
from usage.ingest import Ingestor
from usage.prices import SavedPriceTable
from usage.queries import caller_entity, entity_detail, open_target, summary

_NOW = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)
_PLAN = "1049c63f75654531b7680a6cf95076bb"
_KEY = "acct-key"
_ACCOUNTS_LIST = [
    {"id": _PLAN, "label": "Anthropic (Claude Code)", "reauth_method": "subscription"},
    {"id": _KEY, "label": "OpenAI key", "reauth_method": "api_key"},
]
_ACCOUNTS = accounts_of_listing(_ACCOUNTS_LIST)
_APPS = frozenset({"receipt-scanner", "chat", "routines"})
_LINKS = {
    "chat": "http://localhost:8010",
    "routines": "http://localhost:8050",
    "app:receipt-scanner": "http://localhost:8099",
}


def _call(
    call_id: str,
    caller: str | None,
    *,
    billing: str,
    account: str,
    cost: float | None,
    output: int = 100,
    model: str = "m",
) -> str:
    return json.dumps(
        {
            "call_id": call_id,
            "started_at": "2026-12-14T21:00:00.000Z",
            "caller": caller,
            "account_id": account,
            "billing": billing,
            "model": model,
            "kind": "complete",
            "outcome": "ok",
            "usage": {
                "input_uncached": 900,
                "cache_read": 0,
                "cache_write": 0,
                "output": output,
            },
            "cost_usd": cost,
        }
    )


@pytest.fixture
def ingested(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> sqlite3.Connection:
    (call_dir / "2026-12-14.jsonl").write_text(
        "\n".join(
            [
                _call(
                    "c1", "receipt-scanner", billing="api_key", account=_KEY, cost=0.25
                ),
                _call(
                    "c2",
                    "receipt-scanner-worker",
                    billing="api_key",
                    account=_KEY,
                    cost=None,
                ),
                _call(
                    "c3",
                    "routine:inbox-digest",
                    billing="subscription",
                    account=_PLAN,
                    cost=None,
                ),
                _call("c4", None, billing="subscription", account=_PLAN, cost=None),
            ]
        )
        + "\n"
    )
    Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: _NOW.timestamp(),
    ).tick()
    return connection


_NO_PRICES = SavedPriceTable(path=None)


def _summary(
    connection: sqlite3.Connection,
    range_key: str = "7d",
    *,
    accounts: Accounts = _ACCOUNTS,
    prices: SavedPriceTable = _NO_PRICES,
) -> dict[str, Any]:
    """The summary as the page reads it (its JSON)."""
    return summary(
        connection,
        range_key=range_key,
        zone=UTC,
        now=_NOW,
        accounts=accounts,
        app_names=_APPS,
        links=_LINKS,
        prices=prices,
        ingest_stopped=None,
    ).model_dump(mode="json")


def _detail(
    connection: sqlite3.Connection,
    key: str,
    range_key: str,
    prices: SavedPriceTable = _NO_PRICES,
) -> dict[str, Any]:
    """A row's drawer as the page reads it (its JSON)."""
    detail = entity_detail(
        connection,
        key=key,
        range_key=range_key,
        zone=UTC,
        now=_NOW,
        accounts=_ACCOUNTS,
        app_names=_APPS,
        links=_LINKS,
        prices=prices,
        is_guest=False,
    )
    assert detail is not None
    return detail.model_dump(mode="json")


def test_every_source_is_attributed_and_opens_something(
    ingested: sqlite3.Connection,
) -> None:
    rows = {row["key"]: row for row in _summary(ingested)["entities"]}

    main = rows["chat:agent-421c78df1691430b93bdb082c27ebe05"]
    assert (main["label"], main["group"], main["name"]) == ("Chat", "chats", "Main")
    assert main["open"] == {
        "type": "chat",
        "label": "Open chat",
        "url": "http://localhost:8010/?chat=agent-421c78df1691430b93bdb082c27ebe05",
    }
    removed = rows["chat:agent-4ffecd6e0ce44787b3521ebbc13c7971"]
    assert removed["is_removed"] and removed["open"]["type"] == "details"
    assert rows["agent:agent-03be89f618de4736b96eba04852584b9"]["label"] == "Helper"
    caretaker = rows["chat:agent-7ab8e726b414449ab2421d144b1507fc"]
    assert (caretaker["label"], caretaker["group"], caretaker["name"]) == (
        "Chat",
        "chats",
        "Nightly check-up",
    )
    assert caretaker["open"] == {
        "type": "chat",
        "label": "Open chat",
        "url": "http://localhost:8010/?chat=agent-7ab8e726b414449ab2421d144b1507fc",
    }
    routine = rows["routine:inbox-digest"]
    assert routine["open"]["url"] == "http://localhost:8050/inbox-digest"
    app = rows["app:receipt-scanner"]
    assert (app["label"], app["replies"], app["open"]["url"]) == (
        "App",
        2,
        "http://localhost:8099",
    )
    assert rows["caller:"]["label"] == "Unknown caller"
    assert sum(row["share"] for row in rows.values()) == pytest.approx(1.0)


def test_a_total_that_includes_unpriced_use_says_so(
    ingested: sqlite3.Connection,
) -> None:
    data = _summary(ingested)
    app = next(row for row in data["entities"] if row["key"] == "app:receipt-scanner")
    plan_chat = next(row for row in data["entities"] if row["group"] == "chats")

    assert (app["cost_usd"], app["cost_unknown"]) == (0.25, 1)
    assert plan_chat["cost_usd"] is None
    assert data["spend"] == {
        "known_usd": 0.25,
        "unknown_calls": 1,
        "has_per_use": True,
        "cost_is_estimated": False,
    }
    key_account = next(row for row in data["accounts"] if row["account_id"] == _KEY)
    assert (
        key_account["billing"],
        key_account["apps"],
        key_account["unknown_cost"],
    ) == ("api_key", 2000, 1)


def test_the_chart_stacks_each_day_by_source(ingested: sqlite3.Connection) -> None:
    days = {day["date"]: day for day in _summary(ingested)["days"]}

    assert len(days) == 30
    assert days["2026-12-14"]["apps"] == 4000
    assert days["2026-12-14"]["chats"] > 0 and days["2026-12-14"]["agents"] > 0


def test_the_range_follows_today_7_and_30_days(ingested: sqlite3.Connection) -> None:
    today = {row["key"] for row in _summary(ingested, "today")["entities"]}
    week = {row["key"] for row in _summary(ingested, "7d")["entities"]}

    assert today < week
    assert "routine:inbox-digest" not in today


def test_a_used_account_without_a_reading_is_listed_with_no_meters_and_an_unused_one_is_not(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    for path in mngr_root.glob("agents/*/usage_state.json"):
        path.unlink()
    Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: _NOW.timestamp(),
    ).tick()
    connection.execute(
        "INSERT INTO usage (source, source_key, account_id, ts, ts_estimated, input_uncached, output, caller) "
        "VALUES ('call', 'k1', ?, '2026-12-14T00:00:00.000Z', 0, 5, 5, 'x')",
        (_KEY,),
    )
    accounts = accounts_of_listing(
        [
            *_ACCOUNTS_LIST,
            {"id": "acct-new", "label": "Never used", "reauth_method": "subscription"},
        ]
    )

    cards = _summary(connection, accounts=accounts)["limits"]

    listed = {card["account_id"] for card in cards}
    assert _KEY in listed and "acct-new" not in listed
    assert all(card["meters"] == [] for card in cards)


def test_limit_cards_carry_the_history_of_the_current_window(
    ingested: sqlite3.Connection,
) -> None:
    [card] = [c for c in _summary(ingested)["limits"] if c["meters"]]

    assert card["label"] == "Anthropic (Claude Code)"
    [meter] = card["meters"]
    assert meter["key"] == "seven_day" and meter["label"] == "This week"
    assert meter["points"] and meter["covered"]
    assert meter["window_start"] == meter["resets_at"] - 7 * 86400


def test_a_rows_detail_lists_its_calls_and_raw_records(
    ingested: sqlite3.Connection,
) -> None:
    detail = _detail(ingested, "app:receipt-scanner", "7d")

    assert [call["caller"] for call in detail["calls"]] == [
        "receipt-scanner",
        "receipt-scanner-worker",
    ]
    assert detail["raw"][0]["record"]["call_id"] in {"c1", "c2"}


def test_a_chat_detail_names_its_agents(ingested: sqlite3.Connection) -> None:
    detail = _detail(ingested, "chat:agent-4ffecd6e0ce44787b3521ebbc13c7971", "30d")

    assert detail["is_removed"] and detail["name"] == "Chat 1"
    assert [agent["agent_id"] for agent in detail["agents"]] == [
        "agent-4ffecd6e0ce44787b3521ebbc13c7971"
    ]
    assert detail["raw"][0]["record"]["metrics"]["prompt_tokens"] > 0


def test_callers_map_to_routines_apps_scripts_and_unknown() -> None:
    caretaker = caller_entity("routine:caretaker", _APPS)
    assert (caretaker.key, caretaker.group, caretaker.label) == (
        "routine:caretaker",
        "chats",
        "Chat",
    )
    assert caller_entity("receipt-scanner-worker", _APPS).key == "app:receipt-scanner"
    script = caller_entity("script:/home/user/workspace/x.py", _APPS)
    assert (script.label, script.name) == ("Script", "x.py")
    assert caller_entity("my-thing", _APPS).label == "Code"
    assert caller_entity(None, _APPS).label == "Unknown caller"


# Every fixture agent runs on _PLAN; billed per use here, its replies (which report no cost) are priced from the table.
_PER_USE = accounts_of_listing(
    [{"id": _PLAN, "label": "Anthropic key", "reauth_method": "api_key"}]
)


def _list_price(connection: sqlite3.Connection, where: str) -> float:
    """The fixture prices of claude-opus-5-5 applied row by row, independently of the queries."""
    return sum(
        (row["input_uncached"] or 0) * 4e-06
        + (row["cache_write"] or 0) * 5e-06
        + (row["cache_read"] or 0) * 2e-07
        + (row["output"] or 0) * 2e-05
        for row in connection.execute(f"SELECT * FROM usage WHERE {where}")
    )


def test_a_script_under_an_apps_folder_or_its_venv_is_filed_under_that_app() -> None:
    apps = frozenset({"receipt-scanner", "terminal"})
    entry_point = "script:/home/user/workspace/system/apps/receipt_scanner/.venv/bin/receipt-scanner"
    module = (
        "script:/home/user/workspace/apps/receipt_scanner/src/receipt_scanner/digest.py"
    )
    elsewhere = "script:/home/user/workspace/data/scripts/sum_receipts.py"

    assert caller_entity(entry_point, apps).key == "app:receipt-scanner"
    assert caller_entity(module, apps).key == "app:receipt-scanner"
    assert (
        caller_entity(elsewhere, apps).label,
        caller_entity(elsewhere, apps).name,
    ) == (
        "Script",
        "sum_receipts.py",
    )
    # A folder that is no registered app's stays a script.
    assert (
        caller_entity("script:/home/user/workspace/system/apps/gone/run.py", apps).label
        == "Script"
    )


def test_a_scripts_row_key_names_no_local_path() -> None:
    entity = caller_entity(
        "script:/home/user/workspace/data/scripts/sum_receipts.py", frozenset()
    )

    assert "/home/user" not in entity.key and entity.key.startswith("caller:script:")
    assert entity.name == "sum_receipts.py"


def test_a_per_use_reply_with_no_reported_cost_is_estimated_from_list_prices(
    ingested: sqlite3.Connection, prices: SavedPriceTable
) -> None:
    data = _summary(ingested, "30d", accounts=_PER_USE, prices=prices)

    main = next(
        row
        for row in data["entities"]
        if row["key"] == "chat:agent-421c78df1691430b93bdb082c27ebe05"
    )
    expected = _list_price(
        ingested, "agent_id = 'agent-aa0f84e56e50410ebe0db26f1c29cc41'"
    )
    assert expected > 0
    assert main["cost_usd"] == pytest.approx(expected, abs=1e-4)
    assert (main["cost_is_estimated"], main["cost_unknown"]) == (True, 0)
    all_agents = _list_price(ingested, "source = 'agent'")
    account = next(row for row in data["accounts"] if row["account_id"] == _PLAN)
    assert account["cost_is_estimated"] and account["cost_usd"] == pytest.approx(
        all_agents, abs=1e-3
    )
    assert data["spend"]["cost_is_estimated"] and data["spend"]["has_per_use"]
    [card] = [c for c in data["limits"] if c["account_id"] == _PLAN]
    assert card["cost_is_estimated"] and card["spent_usd"] == pytest.approx(
        all_agents, abs=1e-3
    )


def test_without_a_price_table_a_per_use_reply_counts_as_unknown_cost(
    ingested: sqlite3.Connection,
) -> None:
    data = _summary(ingested, "30d", accounts=_PER_USE)

    main = next(
        row
        for row in data["entities"]
        if row["key"] == "chat:agent-421c78df1691430b93bdb082c27ebe05"
    )
    assert (main["cost_usd"], main["cost_is_estimated"], main["cost_unknown"]) == (
        0.0,
        False,
        main["replies"],
    )
    assert not data["spend"]["cost_is_estimated"] and data["spend"]["unknown_calls"] > 0
    [card] = [c for c in data["limits"] if c["account_id"] == _PLAN]
    assert (card["spent_usd"], card["cost_is_estimated"]) == (None, False)


def test_plan_use_shows_no_cost_even_when_it_could_be_priced(
    ingested: sqlite3.Connection, prices: SavedPriceTable
) -> None:
    data = _summary(ingested, "30d", prices=prices)

    chats = [row for row in data["entities"] if row["group"] == "chats"]
    assert chats and all(
        (row["cost_usd"], row["cost_is_estimated"]) == (None, False) for row in chats
    )
    assert (
        next(c for c in data["limits"] if c["account_id"] == _PLAN)["spent_usd"] is None
    )


def test_a_reported_cost_wins_and_an_unknown_model_stays_unknown(
    connection: sqlite3.Connection,
    mngr_root: Path,
    call_dir: Path,
    prices: SavedPriceTable,
) -> None:
    (call_dir / "2026-12-14.jsonl").write_text(
        "\n".join(
            [
                _call(
                    "r1",
                    "receipt-scanner",
                    billing="api_key",
                    account=_KEY,
                    cost=0.5,
                    model="claude-opus-5-5",
                ),
                _call(
                    "e1",
                    "receipt-scanner",
                    billing="api_key",
                    account=_KEY,
                    cost=None,
                    model="claude-opus-5-5[1m]",
                ),
                _call(
                    "e2",
                    "receipt-scanner",
                    billing="api_key",
                    account=_KEY,
                    cost=None,
                    model="gemini-4-hydrogen",
                ),
                _call(
                    "u1",
                    "receipt-scanner",
                    billing="api_key",
                    account=_KEY,
                    cost=None,
                    model="nobody-knows-1",
                ),
            ]
        )
        + "\n"
    )
    Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: _NOW.timestamp(),
    ).tick()

    data = _summary(connection, prices=prices)
    detail = _detail(connection, "app:receipt-scanner", "7d", prices)

    # Each call is 900 uncached input and 100 output tokens.
    opus, gemini = 900 * 4e-06 + 100 * 2e-05, 900 * 1e-06 + 100 * 4e-06
    app = next(row for row in data["entities"] if row["key"] == "app:receipt-scanner")
    assert app["cost_usd"] == pytest.approx(0.5 + opus + gemini, abs=1e-4)
    assert (app["cost_is_estimated"], app["cost_unknown"]) == (True, 1)
    assert data["spend"]["unknown_calls"] == 1
    by_model = {
        call["model"]: (call["cost_usd"], call["cost_is_estimated"])
        for call in detail["calls"]
    }
    assert by_model["claude-opus-5-5"] == (0.5, False)
    assert (
        by_model["claude-opus-5-5[1m]"][0] == pytest.approx(opus)
        and by_model["claude-opus-5-5[1m]"][1]
    )
    assert (
        by_model["gemini-4-hydrogen"][0] == pytest.approx(gemini)
        and by_model["gemini-4-hydrogen"][1]
    )
    assert by_model["nobody-knows-1"] == (None, False)


def test_a_30_day_limit_is_drawn_over_its_own_window_after_the_shorter_ones(
    ingested: sqlite3.Connection,
) -> None:
    resets_at = _NOW.timestamp() + 86400
    ingested.execute(
        "INSERT INTO limit_reading (account_id, key, used_pct, resets_at, observed_at, agent_id) VALUES (?, '30_day', 20, ?, ?, NULL)",
        (_PLAN, resets_at, _NOW.timestamp() - 600),
    )

    [card] = [c for c in _summary(ingested)["limits"] if c["meters"]]

    assert [meter["key"] for meter in card["meters"]] == ["seven_day", "30_day"]
    monthly = card["meters"][1]
    assert monthly["label"] == "30-day"
    assert monthly["window_start"] == resets_at - 30 * 86400
    assert monthly["points"] == [[_NOW.timestamp() - 600, 20.0]]


def test_a_stored_reading_with_an_out_of_range_reset_time_still_draws_the_page(
    ingested: sqlite3.Connection,
) -> None:
    ingested.execute(
        "INSERT INTO limit_reading (account_id, key, used_pct, resets_at, observed_at, agent_id) "
        "VALUES (?, '30_day', 20, 1e20, ?, NULL)",
        (_PLAN, _NOW.timestamp() - 600),
    )

    [card] = [c for c in _summary(ingested)["limits"] if c["meters"]]

    monthly = next(meter for meter in card["meters"] if meter["key"] == "30_day")
    assert monthly["resets_at"] is None
    assert monthly["window_start"] == _NOW.timestamp() - 30 * 86400


def test_two_weekly_quotas_are_drawn_over_a_week_and_one_of_unknown_window_gets_no_window_figures(
    ingested: sqlite3.Connection,
) -> None:
    resets_at = _NOW.timestamp() + 3 * 86400
    for key in (
        "seven_day:gemini-weekly",
        "seven_day:flash-weekly",
        "gemini-pro-quota",
    ):
        ingested.execute(
            "INSERT INTO limit_reading (account_id, key, used_pct, resets_at, observed_at, agent_id) "
            "VALUES (?, ?, 30, ?, ?, NULL)",
            (_PLAN, key, resets_at, _NOW.timestamp() - 600),
        )

    [card] = [c for c in _summary(ingested)["limits"] if c["meters"]]

    meters = {meter["key"]: meter for meter in card["meters"]}
    for key in ("seven_day:gemini-weekly", "seven_day:flash-weekly"):
        assert meters[key]["window_start"] == resets_at - 7 * 86400
        assert meters[key]["tokens_in_window"] is not None
    unknown = meters["gemini-pro-quota"]
    assert (
        unknown["window_start"],
        unknown["tokens_in_window"],
        unknown["points"],
        unknown["covered"],
    ) == (
        None,
        None,
        [],
        [],
    )
    assert [meter["key"] for meter in card["meters"]][-1] == "gemini-pro-quota"


def test_a_chat_or_routine_id_is_quoted_in_the_link_that_opens_it() -> None:
    links = {"chat": "http://localhost:8010", "routines": "http://localhost:8050"}

    assert (
        open_target("chat:a&b=c#d", False, links).url
        == "http://localhost:8010/?chat=a%26b%3Dc%23d"
    )
    assert (
        open_target("routine:weekly digest/2?x", False, links).url
        == "http://localhost:8050/weekly%20digest%2F2%3Fx"
    )


def test_what_cannot_be_opened_elsewhere_opens_its_drawer_and_never_a_conversation() -> (
    None
):
    links = {"chat": "http://localhost:8010"}

    details = {"type": "details", "label": "Details", "url": None}

    assert open_target("chat:agent-1", False, links).label == "Open chat"
    assert open_target("chat:agent-1", True, links).model_dump(mode="json") == details
    assert (
        open_target("routine:caretaker", False, links).model_dump(mode="json")
        == details
    )
    assert open_target("agent:agent-2", False, links).model_dump(mode="json") == details


def test_a_per_use_cards_cost_covers_the_range_shown_and_not_all_time(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    (call_dir / "2026-11-20.jsonl").write_text(
        _call(
            "old-20871", "receipt-scanner", billing="api_key", account=_KEY, cost=1.0
        ).replace("2026-12-14T21:00:00.000Z", "2026-11-20T21:00:00.000Z")
        + "\n"
    )
    (call_dir / "2026-12-14.jsonl").write_text(
        _call(
            "new-20871", "receipt-scanner", billing="api_key", account=_KEY, cost=0.25
        )
        + "\n"
    )
    Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: _NOW.timestamp(),
    ).tick()

    week = next(
        c for c in _summary(connection, "7d")["limits"] if c["account_id"] == _KEY
    )
    month = next(
        c for c in _summary(connection, "30d")["limits"] if c["account_id"] == _KEY
    )

    assert (week["spent_usd"], month["spent_usd"]) == (0.25, 1.25)

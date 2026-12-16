"""The Usage page's counting, checked against the fixture chat the chat card's counting is checked against.

``system/testdata/usage_counting`` holds one small chat (a main conversation and one helper, each response written as
two lines, the main one also as mngr's converter records it), the list prices both price it at, and the tokens and cost
both implementations must report on a pay-per-use account. The chat app's ``shared_counting_test.py`` reads the same
files, so the two screens cannot drift apart without one of the tests failing.
"""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from usage.ingest import Ingestor
from usage.prices import SavedPriceTable
from usage.queries import COST_SQL, price_group

_FIXTURE = Path(__file__).resolve().parents[4] / "testdata" / "usage_counting"
_AGENT = "agent-0123456789abcdef0123456789abcdef"
_SESSION = "bbbbbbbb-0000-0000-0000-000000000001"
_ACCOUNT = "acct-shared-counting-per-use"


def _build(tmp_path: Path) -> tuple[Path, Path]:
    """A mngr folder holding the fixture chat's history, and an account folder holding its helper's session file."""
    agent = tmp_path / "mngr" / "agents" / _AGENT
    transcript = agent / "events" / "claude" / "common_transcript"
    transcript.mkdir(parents=True)
    shutil.copy(_FIXTURE / "common_transcript.jsonl", transcript / "events.jsonl")
    (agent / "data.json").write_text(
        json.dumps(
            {
                "name": "chat",
                "type": "claude",
                "labels": {"chat_id": _AGENT, "account": _ACCOUNT},
            }
        )
    )
    (agent / "claude_session_id").write_text(_SESSION)
    account = tmp_path / "account"
    helpers = account / "projects" / "-work" / _SESSION / "subagents"
    helpers.mkdir(parents=True)
    shutil.copy(_FIXTURE / "helper_session.jsonl", helpers / "agent-h1.jsonl")
    return tmp_path / "mngr", account


def _totals(connection: sqlite3.Connection, where: str) -> tuple[int, int, int]:
    row = connection.execute(
        "SELECT SUM(COALESCE(input_uncached, 0) + COALESCE(cache_write, 0)), SUM(COALESCE(cache_read, 0)), "
        f"SUM(COALESCE(output, 0)) FROM usage WHERE agent_id = ? AND {where}",
        (_AGENT,),
    ).fetchone()
    return row[0], row[1], row[2]


def _cost(connection: sqlite3.Connection, where: str) -> float:
    """The rows' cost as the page prices it: per model, reported costs plus the list-price estimate of the rest."""
    prices = SavedPriceTable(path=_FIXTURE / "model_prices.json")
    groups = connection.execute(
        f"SELECT model, COUNT(*) AS n, {COST_SQL} FROM usage WHERE agent_id = ? AND {where} GROUP BY model",
        (_AGENT,),
    ).fetchall()
    costs = [price_group(group, prices) for group in groups]
    assert all(cost.unknown == 0 for cost in costs)
    return float(sum(cost.usd for cost in costs))


def test_the_usage_page_reports_the_shared_fixture_totals(
    connection: sqlite3.Connection, call_dir: Path, tmp_path: Path
) -> None:
    expected = json.loads((_FIXTURE / "expected.json").read_text(encoding="utf-8"))
    mngr_root, account = _build(tmp_path)

    Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: 1797300000.0,
        config_roots=(account,),
    ).tick()

    assert _totals(connection, "1 = 1") == (
        expected["new_input"],
        expected["cached"],
        expected["output"],
    )
    assert _totals(connection, "sidechain = 0") == (
        expected["main"]["new_input"],
        expected["main"]["cached"],
        expected["main"]["output"],
    )
    assert _totals(connection, "sidechain = 1") == (
        expected["helper"]["new_input"],
        expected["helper"]["cached"],
        expected["helper"]["output"],
    )
    assert _cost(connection, "1 = 1") == pytest.approx(expected["cost_usd"], rel=1e-9)
    assert _cost(connection, "sidechain = 0") == pytest.approx(
        expected["main"]["cost_usd"], rel=1e-9
    )
    assert _cost(connection, "sidechain = 1") == pytest.approx(
        expected["helper"]["cost_usd"], rel=1e-9
    )

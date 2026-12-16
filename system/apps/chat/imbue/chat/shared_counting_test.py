"""The chat card's counting, checked against the fixture chat the Usage page's counting is checked against.

``system/testdata/usage_counting`` holds one small chat (a main conversation and one helper, each response written as
two lines), the list prices both price it at, and the tokens and cost both implementations must report on a pay-per-use
account. The Usage app's ``shared_counting_test.py`` reads the same files, so the two screens cannot drift apart
without one of the tests failing.
"""

import json
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any

import pytest

from imbue.chat.harnesses.claude.session_parser import parse_lines
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.usage_breakdown import AccountSpan
from imbue.chat.usage_breakdown import SegmentUsageInput
from imbue.chat.usage_breakdown import build_chat_usage
from imbue.chat.usage_state import BillingKind

_FIXTURE = Path(__file__).resolve().parents[3].parent / "testdata" / "usage_counting"
_HELPER_SESSION = "h1"


def _events(name: str, session_id: str | None = None) -> list[dict[str, Any]]:
    lines = (_FIXTURE / name).read_text(encoding="utf-8").splitlines()
    return parse_lines(lines, session_id=session_id)


def _linked(main: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The main events with the helper's call linked to its session, as the session watcher links it."""
    for event in main:
        for call in event.get("tool_calls") or ():
            call["subagent_metadata"] = {"session_id": _HELPER_SESSION, "description": "d", "agent_type": "general"}
    return main


def test_the_chat_card_reports_the_shared_fixture_totals() -> None:
    expected = json.loads((_FIXTURE / "expected.json").read_text(encoding="utf-8"))
    saved_prices = json.loads((_FIXTURE / "model_prices.json").read_text(encoding="utf-8"))
    segment = SegmentUsageInput(
        agent_id="agent-shared",
        harness=HarnessType.CLAUDE,
        started_at=datetime(2026, 12, 14, 9, tzinfo=timezone.utc),
        ended_at=None,
        is_active=True,
        # A pay-per-use account whose harness reports no cost of its own: every reply is priced at the list prices.
        spans=(
            AccountSpan(
                account_id="acct-shared-counting-per-use",
                account_label="Claude key",
                billing=BillingKind.PER_USE,
                started_at=None,
                session_cost_usd=0.0,
            ),
        ),
        final_session_cost_usd=None,
        main_events=tuple(_linked(_events("main_session.jsonl"))),
        helper_events={_HELPER_SESSION: tuple(_events("helper_session.jsonl", _HELPER_SESSION))},
        model_options=(),
    )

    breakdown = build_chat_usage([segment], saved_prices["prices"])

    assert breakdown.total is not None and breakdown.main_total is not None
    assert (breakdown.total.input_tokens, breakdown.total.cached_tokens, breakdown.total.output_tokens) == (
        expected["new_input"],
        expected["cached"],
        expected["output"],
    )
    assert (
        breakdown.main_total.input_tokens,
        breakdown.main_total.cached_tokens,
        breakdown.main_total.output_tokens,
    ) == (
        expected["main"]["new_input"],
        expected["main"]["cached"],
        expected["main"]["output"],
    )
    assert breakdown.total.cost_usd == pytest.approx(expected["cost_usd"], rel=1e-9)
    assert breakdown.main_total.cost_usd == pytest.approx(expected["main"]["cost_usd"], rel=1e-9)

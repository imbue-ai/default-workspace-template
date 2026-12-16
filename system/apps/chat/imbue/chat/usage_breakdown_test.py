"""Unit tests for the chat usage breakdown: agents, models, helpers, no double counting, not-reported rows."""

import json
from collections.abc import Mapping
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any

import pytest

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.antigravity.testing import add_generator
from imbue.chat.harnesses.antigravity.testing import build_steps_db
from imbue.chat.harnesses.antigravity.testing import load_captured_model_call
from imbue.chat.harnesses.antigravity.watcher import AntigravitySessionWatcher
from imbue.chat.harnesses.claude.model import CLAUDE_CATALOG
from imbue.chat.harnesses.codex.watcher import CodexTranscriptLoader
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.testing import write_codex_rollout
from imbue.chat.usage_breakdown import AccountSpan
from imbue.chat.usage_breakdown import SegmentLedger
from imbue.chat.usage_breakdown import SegmentUsageInput
from imbue.chat.usage_breakdown import TokenCounts
from imbue.chat.usage_breakdown import account_label_of
from imbue.chat.usage_breakdown import build_chat_usage
from imbue.chat.usage_breakdown import build_usage_records
from imbue.chat.usage_breakdown import catalog_label
from imbue.chat.usage_breakdown import combine_segments
from imbue.chat.usage_breakdown import epoch_of
from imbue.chat.usage_breakdown import helpers_of
from imbue.chat.usage_breakdown import ledger_of
from imbue.chat.usage_breakdown import readable_model_id
from imbue.chat.usage_breakdown import reply_figures_of
from imbue.chat.usage_breakdown import segment_usage
from imbue.chat.usage_breakdown import totals_of
from imbue.chat.usage_state import BillingKind
from imbue.imbue_common.model_update import to_update


def _reply(
    event_id: str,
    model: str,
    usage: dict[str, Any] | None,
    api_message_id: str | None = None,
    timestamp: str = "2026-12-12T10:00:00Z",
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "type": "assistant_message",
        "event_id": event_id,
        "model": model,
        "usage": usage,
        "timestamp": timestamp,
        "tool_calls": tool_calls or [],
    }
    if api_message_id is not None:
        event["api_message_id"] = api_message_id
    return event


def _usage(new_in: int, out: int, cached: int = 0) -> dict[str, int]:
    return {"input_tokens": new_in, "output_tokens": out, "cache_read_tokens": cached, "cache_write_tokens": 0}


def _helper_call(tool_call_id: str, session_id: str, description: str) -> dict[str, Any]:
    return {
        "tool_call_id": tool_call_id,
        "tool_name": "Agent",
        "description": description,
        "subagent_type": "general-purpose",
        "subagent_metadata": {"session_id": session_id, "description": description, "agent_type": "general-purpose"},
    }


def _segment(
    agent_id: str,
    harness: HarnessType,
    main_events: list[dict[str, Any]],
    helper_events: dict[str, tuple[dict[str, Any], ...]] | None = None,
    is_active: bool = True,
    spans: tuple[AccountSpan, ...] | None = None,
    final_session_cost_usd: float | None = None,
) -> SegmentUsageInput:
    return SegmentUsageInput(
        agent_id=agent_id,
        harness=harness,
        started_at=datetime(2026, 12, 12, 9, tzinfo=timezone.utc),
        ended_at=None if is_active else datetime(2026, 12, 13, 9, tzinfo=timezone.utc),
        is_active=is_active,
        spans=spans or (_span(None, account_label_of(harness, harness.value)),),
        final_session_cost_usd=final_session_cost_usd,
        main_events=tuple(main_events),
        helper_events=helper_events or {},
        model_options=CLAUDE_CATALOG.options if harness is HarnessType.CLAUDE else (),
    )


def _span(
    account_id: str | None,
    label: str,
    billing: BillingKind | None = None,
    started_at: str | None = None,
    session_cost_usd: float = 0.0,
) -> AccountSpan:
    return AccountSpan(
        account_id=account_id,
        account_label=label,
        billing=billing,
        started_at=epoch_of(started_at),
        session_cost_usd=session_cost_usd,
    )


def test_one_agent_one_model_counts_each_reply_once() -> None:
    breakdown = build_chat_usage(
        [
            _segment(
                "agent-1",
                HarnessType.CLAUDE,
                [
                    _reply("a1", "claude-opus-4-8", _usage(10, 5, 100), api_message_id="msg_1"),
                    _reply("a2", "claude-opus-4-8", _usage(10, 5, 100), api_message_id="msg_1"),
                    _reply("a3", "<synthetic>", None),
                ],
            )
        ],
        {},
    )
    assert breakdown.total == TokenCounts(input_tokens=10, output_tokens=5, cached_tokens=100)
    assert [model.model for model in breakdown.models] == ["claude-opus-4-8"]
    assert breakdown.agents[0].account_label == "Claude plan"
    assert breakdown.agents[0].ended_at is None
    assert breakdown.helpers == ()
    assert breakdown.first_reply_at == "2026-12-12T10:00:00Z"


def test_agents_models_and_helpers_do_not_double_count() -> None:
    first = _segment(
        "agent-1",
        HarnessType.CLAUDE,
        [
            _reply(
                "a1", "claude-opus-4-8", _usage(100, 10), tool_calls=[_helper_call("t1", "agent-h1", "Find tests")]
            ),
            {"type": "tool_result", "event_id": "r1", "tool_call_id": "t1"},
            _reply("a2", "claude-sonnet-4-6", _usage(50, 5)),
        ],
        helper_events={"agent-h1": (_reply("h1", "claude-haiku-4-5", _usage(7, 3, 1000)),)},
        is_active=False,
    )
    second = _segment("agent-2", HarnessType.CODEX, [_reply("c1", "gpt-5.6-terra", None)])
    breakdown = build_chat_usage([first, second], {})

    assert [agent.agent_id for agent in breakdown.agents] == ["agent-1", "agent-2"]
    assert breakdown.agents[0].tokens == TokenCounts(input_tokens=150, output_tokens=15, cached_tokens=0)
    assert breakdown.agents[0].ended_at == "2026-12-13T09:00:00+00:00"
    # Codex reports no usage: not reported, never zeros.
    assert breakdown.agents[1].tokens is None
    assert breakdown.agents[1].account_label == "ChatGPT plan"
    # Models cover the main conversation only: the helper's haiku is not a row.
    assert [model.model for model in breakdown.models] == ["claude-opus-4-8", "claude-sonnet-4-6", "gpt-5.6-terra"]
    assert breakdown.models[2].tokens is None
    # Codex names its models per account, so a model with no catalog entry reads as the reply line names it.
    assert breakdown.models[2].label == "GPT-5.6 Terra"
    # The helper is its own row, finished since its call has a result.
    (helper,) = breakdown.helpers
    assert (helper.session_id, helper.title, helper.is_running) == ("agent-h1", "Find tests", False)
    assert helper.tokens == TokenCounts(input_tokens=7, output_tokens=3, cached_tokens=1000)
    # The main total leaves helpers out; the chat's total adds them once.
    assert breakdown.main_total == TokenCounts(input_tokens=150, output_tokens=15, cached_tokens=0)
    assert breakdown.total == TokenCounts(input_tokens=157, output_tokens=18, cached_tokens=1000)


def test_a_chat_with_no_reported_usage_has_no_total() -> None:
    breakdown = build_chat_usage([_segment("agent-1", HarnessType.CODEX, [_reply("c1", "gpt-5.6-terra", None)])], {})
    assert breakdown.total is None
    assert breakdown.agents[0].tokens is None


def test_a_running_helper_without_a_transcript_is_not_reported() -> None:
    events = [_reply("a1", "claude-opus-4-8", _usage(1, 1), tool_calls=[_helper_call("t1", "agent-h1", "Read docs")])]
    (helper,) = helpers_of(events)
    assert helper.is_running
    breakdown = build_chat_usage([_segment("agent-1", HarnessType.CLAUDE, events)], {})
    assert breakdown.helpers[0].tokens is None
    assert breakdown.total == TokenCounts(input_tokens=1, output_tokens=1, cached_tokens=0)


def test_records_are_one_per_counted_reply_newest_first_with_their_raw_lines() -> None:
    segment = _segment(
        "agent-1",
        HarnessType.CLAUDE,
        [
            _reply(
                "a1",
                "claude-opus-4-8",
                _usage(1, 2),
                api_message_id="msg_1",
                timestamp="2026-12-14T10:00:00Z",
                tool_calls=[_helper_call("t1", "h1", "Read the docs")],
            ),
            _reply("a2", "claude-opus-4-8", _usage(1, 2), api_message_id="msg_1", timestamp="2026-12-14T10:00:01Z"),
            _reply("a3", "claude-opus-4-8", _usage(5, 6, 70), timestamp="2026-12-14T10:05:00Z"),
        ],
        helper_events={"h1": (_reply("h-a1", "claude-haiku-4-5", None, timestamp="2026-12-14T10:02:00Z"),)},
    )
    seed = _segment(
        "seed", HarnessType.SEED, [_reply("s1", "", None, timestamp="2026-12-11T17:39:36Z")], is_active=False
    )
    records = build_usage_records([seed, segment], {}).records
    assert [(record.key, record.where, len(record.raw)) for record in records] == [
        ("a3", "This conversation", 1),
        ("h-a1", "Read the docs", 1),
        ("msg_1", "This conversation", 2),
    ]
    assert records[0].tokens == TokenCounts(input_tokens=5, output_tokens=6, cached_tokens=70)
    assert records[1].tokens is None
    assert records[1].helper_session_id == "h1"
    assert [line.event_id for line in records[2].raw] == ["a1", "a2"]
    assert records[2].raw[0].usage == _usage(1, 2)
    assert records[2].tokens == TokenCounts(input_tokens=1, output_tokens=2, cached_tokens=0)


def test_the_welcome_seed_is_not_an_agent_of_the_breakdown() -> None:
    seed_reply = {"type": "assistant_message", "event_id": "s1", "timestamp": "2026-12-11T17:39:36Z", "usage": None}
    breakdown = build_chat_usage(
        [
            _segment("agent-seed", HarnessType.SEED, [seed_reply], is_active=False),
            _segment("agent-1", HarnessType.CLAUDE, [_reply("a1", "claude-opus-4-8", _usage(10, 5, 100))]),
        ],
        {},
    )
    assert [agent.agent_id for agent in breakdown.agents] == ["agent-1"]
    assert breakdown.first_reply_at == "2026-12-12T10:00:00Z"


def _priced(cost: float) -> dict[str, Any]:
    return {**_usage(1, 1), "cost_usd": cost}


def test_an_agent_that_moved_account_is_split_at_the_move_with_each_accounts_cost() -> None:
    plan = _span("acct-plan", "Claude (1)", BillingKind.SUBSCRIPTION)
    key = _span(
        "acct-key", "Claude (2)", BillingKind.PER_USE, started_at="2026-12-12T10:30:00Z", session_cost_usd=50.0
    )
    breakdown = build_chat_usage(
        [
            _segment(
                "agent-1",
                HarnessType.CLAUDE,
                [
                    _reply("a1", "claude-opus-4-8", _usage(100, 10), timestamp="2026-12-12T10:00:00Z"),
                    _reply("a2", "claude-sonnet-4-6", _usage(20, 2), timestamp="2026-12-12T11:00:00Z"),
                ],
                spans=(plan, key),
                final_session_cost_usd=52.5,
            )
        ],
        {},
    )
    plan_row, key_row = breakdown.agents
    assert (plan_row.account_label, plan_row.is_active, plan_row.ended_at) == (
        "Claude (1)",
        False,
        "2026-12-12T10:30:00+00:00",
    )
    # Plan time shows its tokens and never dollars; the key's row has what it cost after the move.
    assert plan_row.tokens == TokenCounts(input_tokens=100, output_tokens=10, cached_tokens=0)
    assert key_row.tokens == TokenCounts(input_tokens=20, output_tokens=2, cached_tokens=0, cost_usd=2.5)
    assert (key_row.account_label, key_row.started_at, key_row.is_active) == (
        "Claude (2)",
        "2026-12-12T10:30:00+00:00",
        True,
    )
    assert [(model.model, model.account_label) for model in breakdown.models] == [
        ("claude-opus-4-8", "Claude (1)"),
        ("claude-sonnet-4-6", "Claude (2)"),
    ]
    assert breakdown.total is not None and breakdown.total.cost_usd == 2.5
    assert not breakdown.is_cost_partial
    totals = totals_of(breakdown)
    assert totals.has_breakdown
    (agent,) = totals.agents
    assert agent.tokens == TokenCounts(input_tokens=120, output_tokens=12, cached_tokens=0, cost_usd=2.5)


def test_reply_costs_count_per_span_and_only_on_per_use_accounts() -> None:
    plan = _span("acct-plan", "Opencode Go", BillingKind.SUBSCRIPTION)
    router = _span("acct-or", "OpenRouter", BillingKind.PER_USE, started_at="2026-12-12T10:30:00Z")
    breakdown = build_chat_usage(
        [
            _segment(
                "agent-1",
                HarnessType.PI_CODING,
                [
                    _reply("p1", "kimi-k2", _priced(0.4), timestamp="2026-12-12T10:00:00Z"),
                    _reply("p2", "kimi-k2", _priced(0.25), timestamp="2026-12-12T11:00:00Z"),
                    _reply("p3", "kimi-k2", _priced(0.5), timestamp="2026-12-12T11:05:00Z"),
                ],
                spans=(plan, router),
            )
        ],
        {},
    )
    plan_row, router_row = breakdown.agents
    assert plan_row.tokens is not None and plan_row.tokens.cost_usd is None
    assert router_row.tokens is not None and router_row.tokens.cost_usd == 0.75
    assert breakdown.total is not None and breakdown.total.cost_usd == 0.75
    assert [model.tokens.cost_usd if model.tokens else None for model in breakdown.models] == [None, 0.75]


def test_the_chat_cost_is_partial_when_a_per_use_account_reports_none() -> None:
    priced = _segment(
        "agent-1",
        HarnessType.PI_CODING,
        [_reply("p1", "kimi-k2", _priced(1.5))],
        is_active=False,
        spans=(_span("acct-or", "OpenRouter", BillingKind.PER_USE),),
    )
    unpriced = _segment(
        "agent-2",
        HarnessType.CLAUDE,
        [_reply("a1", "claude-opus-4-8", _usage(5, 5))],
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE),),
        final_session_cost_usd=None,
    )
    breakdown = build_chat_usage([priced, unpriced], {})
    assert breakdown.total is not None and breakdown.total.cost_usd == 1.5
    assert breakdown.is_cost_partial
    assert breakdown.agents[1].is_cost_missing
    assert totals_of(breakdown).is_cost_partial
    # A subscription reports no cost and is not missing one.
    subscription = _segment(
        "agent-3",
        HarnessType.CLAUDE,
        [_reply("a1", "claude-opus-4-8", _usage(5, 5))],
        spans=(_span("acct-plan", "Claude (1)", BillingKind.SUBSCRIPTION),),
    )
    assert not build_chat_usage([priced, subscription], {}).is_cost_partial


def test_the_running_totals_equal_a_full_recount() -> None:
    """The live agent's ledger, folded batch by batch from its whole feed (helpers and re-read lines included),
    gives the chat the same totals as counting every transcript again."""
    finished = _segment(
        "agent-1",
        HarnessType.CLAUDE,
        [_reply("f1", "claude-opus-4-8", _usage(40, 4, 400), api_message_id="msg_f")],
        is_active=False,
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE),),
        final_session_cost_usd=3.0,
    )
    main = [
        {
            **_reply(
                "a1",
                "claude-opus-4-8",
                _usage(10, 1),
                api_message_id="msg_1",
                tool_calls=[_helper_call("t1", "h1", "Find tests")],
            ),
            "session_id": "main",
        },
        {**_reply("a2", "claude-opus-4-8", _usage(10, 1), api_message_id="msg_1"), "session_id": "main"},
        {"type": "tool_result", "event_id": "r1", "tool_call_id": "t1", "session_id": "main"},
        {
            **_reply("a3", "claude-sonnet-4-6", _usage(7, 2, 90), timestamp="2026-12-12T11:00:00Z"),
            "session_id": "main",
        },
    ]
    helper = [
        {**_reply("h1", "claude-haiku-4-5", _usage(3, 3, 30), api_message_id="msg_h"), "session_id": "h1"},
        {**_reply("h2", "claude-haiku-4-5", _usage(3, 3, 30), api_message_id="msg_h"), "session_id": "h1"},
    ]
    spans = (
        _span("acct-plan", "Claude (1)", BillingKind.SUBSCRIPTION),
        _span("acct-key", "Claude (2)", BillingKind.PER_USE, started_at="2026-12-12T10:30:00Z", session_cost_usd=8.0),
    )
    active = _segment(
        "agent-2",
        HarnessType.CLAUDE,
        main,
        helper_events={"h1": tuple(helper)},
        spans=spans,
        final_session_cost_usd=9.5,
    )
    recount = totals_of(build_chat_usage([finished, active], {}))

    live = SegmentLedger()
    feed = [main[0], helper[0], main[1], main[2], helper[1], main[3]]
    for batch in (feed[:2], feed[2:4], feed[1:5], feed[4:]):
        live.fold(batch, prices={}, is_main=lambda event: event.get("session_id") == "main")
    running = totals_of(
        combine_segments(
            [
                segment_usage(ledger_of(finished.main_events, finished.helper_events, {}), finished),
                segment_usage(live, active),
            ]
        )
    )

    assert running == recount
    assert running.total == TokenCounts(input_tokens=60, output_tokens=10, cached_tokens=520, cost_usd=4.5)
    assert [(helper.session_id, helper.tokens) for helper in running.helpers] == [
        ("h1", TokenCounts(input_tokens=3, output_tokens=3, cached_tokens=30))
    ]


_OPUS_PRICE = {"claude-opus-4-8": {"input_cost_per_token": 1e-05, "output_cost_per_token": 1e-04}}


def test_a_per_use_reply_with_no_reported_cost_is_estimated_at_list_price_and_marked() -> None:
    priced = _segment(
        "agent-1",
        HarnessType.PI_CODING,
        [_reply("p1", "kimi-k2", _priced(1.5))],
        is_active=False,
        spans=(_span("acct-or", "OpenRouter", BillingKind.PER_USE),),
    )
    estimated = _segment(
        "agent-2",
        HarnessType.CLAUDE,
        [_reply("a1", "claude-opus-4-8", _usage(1000, 100))],
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE),),
        final_session_cost_usd=None,
    )
    breakdown = build_chat_usage([priced, estimated], _OPUS_PRICE)
    estimate = 1000 * 1e-05 + 100 * 1e-04
    # With no running cost from the harness session, the estimate is the agent's cost, and no cost is missing.
    pi_row, claude_row = breakdown.agents
    assert claude_row.tokens is not None and claude_row.tokens.cost_usd == pytest.approx(estimate)
    assert claude_row.tokens.is_cost_estimated and not claude_row.is_cost_missing
    assert pi_row.tokens is not None and pi_row.tokens.cost_usd == 1.5 and not pi_row.tokens.is_cost_estimated
    (pi_model, claude_model) = breakdown.models
    assert claude_model.tokens is not None and claude_model.tokens.is_cost_estimated
    assert pi_model.tokens is not None and not pi_model.tokens.is_cost_estimated
    # The total includes an estimate, so it is one.
    assert breakdown.total is not None and breakdown.total.cost_usd == pytest.approx(1.5 + estimate)
    assert breakdown.total.is_cost_estimated and not breakdown.is_cost_partial
    totals = totals_of(breakdown)
    assert totals.total is not None and totals.total.is_cost_estimated
    # The raw records say which reply's cost is an estimate.
    records = {record.key: record for record in build_usage_records([priced, estimated], _OPUS_PRICE).records}
    assert records["a1"].tokens is not None and records["a1"].tokens.is_cost_estimated
    assert records["p1"].tokens is not None and not records["p1"].tokens.is_cost_estimated


def test_a_model_the_table_does_not_list_keeps_the_session_cost_fallback() -> None:
    segment = _segment(
        "agent-1",
        HarnessType.CLAUDE,
        [_reply("a1", "claude-sonnet-4-6", _usage(1000, 100))],
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE),),
        final_session_cost_usd=2.0,
    )
    (row,) = build_chat_usage([segment], _OPUS_PRICE).agents
    assert row.tokens is not None and row.tokens.cost_usd == 2.0 and not row.tokens.is_cost_estimated


def test_the_harness_sessions_reported_cost_wins_over_a_list_price_estimate() -> None:
    """Claude's status line reports what the session cost (long-context tier and 1-hour cache writes included): the
    agent's row and the chat's total show that, and only the model rows keep the estimate."""
    segment = _segment(
        "agent-1",
        HarnessType.CLAUDE,
        [_reply("a1", "claude-opus-4-8[1m]", _usage(1000, 100))],
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE, session_cost_usd=1.0),),
        final_session_cost_usd=9.0,
    )
    breakdown = build_chat_usage([segment], _OPUS_PRICE)
    (row,) = breakdown.agents
    assert row.tokens is not None and row.tokens.cost_usd == 8.0 and not row.tokens.is_cost_estimated
    assert breakdown.total is not None and breakdown.total.cost_usd == 8.0 and not breakdown.total.is_cost_estimated
    (model,) = breakdown.models
    assert model.tokens is not None and model.tokens.is_cost_estimated


def test_a_span_priced_for_only_some_of_its_replies_is_partial() -> None:
    """A codex reply of a model the price table lists has an estimate, one of a model it does not list has none: the
    span's cost is what it can count, and says it leaves the other out."""
    segment = _segment(
        "agent-1",
        HarnessType.CODEX,
        [
            _reply("c1", "claude-opus-4-8", _usage(1000, 100), timestamp="2026-12-12T10:00:00Z"),
            _reply("c2", "gpt-unlisted", _usage(1000, 100), timestamp="2026-12-12T10:01:00Z"),
        ],
        spans=(_span("acct-key", "OpenAI key", BillingKind.PER_USE),),
    )
    breakdown = build_chat_usage([segment], _OPUS_PRICE)
    (row,) = breakdown.agents
    assert row.tokens is not None and row.tokens.cost_usd == pytest.approx(1000 * 1e-05 + 100 * 1e-04)
    assert row.is_cost_partial and not row.is_cost_missing
    assert breakdown.is_cost_partial
    assert totals_of(breakdown).is_cost_partial


def test_a_helpers_estimate_is_not_added_on_top_of_the_session_cost_that_covers_it() -> None:
    """Claude's session cost already includes its sub-agents' calls: the helper's row shows its own estimate, and
    the chat's total stays the session's cost."""
    segment = _segment(
        "agent-1",
        HarnessType.CLAUDE,
        [_reply("a1", "claude-opus-4-8", _usage(10, 1), tool_calls=[_helper_call("t1", "h1", "Find tests")])],
        helper_events={"h1": (_reply("h-1", "claude-opus-4-8", _usage(1000, 100)),)},
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE),),
        final_session_cost_usd=5.0,
    )
    breakdown = build_chat_usage([segment], _OPUS_PRICE)
    (helper,) = breakdown.helpers
    assert helper.tokens is not None and helper.tokens.cost_usd == pytest.approx(1000 * 1e-05 + 100 * 1e-04)
    assert breakdown.total is not None and breakdown.total.cost_usd == 5.0
    assert (breakdown.total.input_tokens, breakdown.total.output_tokens) == (1010, 101)
    # Without a session cost the helper's estimate is all there is, so the total adds it.
    unreported = build_chat_usage(
        [segment.model_copy_update(to_update(segment.field_ref().final_session_cost_usd, None))], _OPUS_PRICE
    )
    assert unreported.total is not None and unreported.total.cost_usd == pytest.approx(
        10 * 1e-05 + 1e-04 + 1000 * 1e-05 + 100 * 1e-04
    )


def _agent_info(state_dir: Path, agent_id: str, harness: HarnessType) -> AgentInfo:
    return AgentInfo(
        id=agent_id, name="t", state="STOPPED", agent_state_dir=state_dir, claude_config_dir=state_dir, harness=harness
    )


def _real_codex_replies(state_dir: Path) -> list[dict[str, Any]]:
    testdata = Path(__file__).parent / "harnesses" / "codex" / "testdata" / "rollout_reply_usage_free_plan.jsonl"
    write_codex_rollout(state_dir, [json.loads(line) for line in testdata.read_text().splitlines()])
    loader = CodexTranscriptLoader.build_loader(_agent_info(state_dir, "agent-codex", HarnessType.CODEX))
    return [e for e in loader.get_all_events() if e["type"] == "assistant_message"]


def _real_gemini_replies(state_dir: Path) -> list[dict[str, Any]]:
    conv, step_row, (generator_idx, data) = load_captured_model_call()
    (state_dir / "antigravity_conversation_ids").write_text(conv + "\n")
    conversations = state_dir / "plugin" / "antigravity" / "home" / ".gemini" / "antigravity-cli" / "conversations"
    conversations.mkdir(parents=True)
    build_steps_db(conversations / f"{conv}.db", [step_row])
    add_generator(conversations / f"{conv}.db", generator_idx, data)
    loader = AntigravitySessionWatcher.build_loader(
        _agent_info(state_dir, f"agent-{state_dir.name}", HarnessType.ANTIGRAVITY)
    )
    try:
        return [e for e in loader.get_all_events() if e["type"] == "assistant_message"]
    finally:
        loader.close()


def test_codex_and_gemini_replies_count_their_tokens_and_an_estimated_cost(tmp_path: Path) -> None:
    """Real codex and Gemini replies, read by their harnesses: the card's figures, the breakdown and the estimate all
    count them."""
    prices = {
        "gpt-6-luna": {
            "input_cost_per_token": 1e-06,
            "output_cost_per_token": 1e-05,
            "cache_read_input_token_cost": 1e-07,
        },
        "gemini/gemini-4-hydrogen": {"input_cost_per_token": 2e-06, "output_cost_per_token": 2e-05},
    }
    (tmp_path / "codex").mkdir()
    (tmp_path / "gemini").mkdir()
    codex = _real_codex_replies(tmp_path / "codex")
    gemini = _real_gemini_replies(tmp_path / "gemini")

    ledger = SegmentLedger()
    assert ledger.fold(codex + gemini, prices=prices)
    figures = reply_figures_of(ledger, None, None)
    assert figures is not None
    assert (figures.input_tokens, figures.output_tokens, figures.cached_tokens) == (
        25797 + 24 + 26913,
        12 + 13 + 142,
        25794,
    )
    codex_cost = (25797 + 24) * 1e-06 + 25794 * 1e-07 + 25 * 1e-05
    gemini_cost = 26913 * 2e-06 + 142 * 2e-05
    assert figures.cost_usd == pytest.approx(codex_cost + gemini_cost)
    assert figures.is_cost_estimated
    breakdown = build_chat_usage(
        [_segment("agent-codex", HarnessType.CODEX, codex), _segment("agent-gemini", HarnessType.ANTIGRAVITY, gemini)],
        prices,
    )
    assert breakdown.total is not None
    assert (breakdown.total.input_tokens, breakdown.total.output_tokens, breakdown.total.cached_tokens) == (
        25797 + 24 + 26913,
        167,
        25794,
    )
    assert sorted(model.model for model in breakdown.models) == ["gemini-4-hydrogen", "gpt-6-luna"]


def _ledger_of_lines(*events: dict[str, Any], prices: Mapping[str, Any]) -> SegmentLedger:
    ledger = SegmentLedger()
    ledger.fold(list(events), prices=prices)
    return ledger


def _at(seconds_from_t0: float) -> str:
    return datetime.fromtimestamp(_CARD_T0 + seconds_from_t0, tz=timezone.utc).isoformat()


_CARD_T0 = 1_786_250_000.0


def test_the_cards_figures_count_each_reply_once_as_its_last_line_says() -> None:
    usage = {"input_tokens": 2, "output_tokens": 30, "cache_read_tokens": 1000, "cache_write_tokens": 100}
    events = [
        _reply("a1", "claude-opus-4-8", usage, api_message_id="msg_1"),
        # Claude's second line of the same API response carries the same usage.
        _reply("a2", "claude-opus-4-8", usage, api_message_id="msg_1"),
        _reply("a3", "claude-opus-4-8", _usage(5, 7)),
        _reply("a4", "claude-opus-4-8", None),
        {"type": "user_message", "event_id": "u1"},
    ]
    ledger = _ledger_of_lines(*events, prices={})
    figures = reply_figures_of(ledger, None, None)
    assert figures is not None
    assert (figures.input_tokens, figures.output_tokens, figures.cached_tokens) == (102 + 5, 37, 1000)
    # A re-folded backlog (a rebuilt watcher) changes nothing.
    assert not ledger.fold(events, prices={})
    assert reply_figures_of(ledger, None, None) == figures
    assert reply_figures_of(SegmentLedger(), None, None) is None


def test_the_cards_cost_adds_up_each_replys_reported_cost_once() -> None:
    ledger = _ledger_of_lines(
        _reply("a1", "kimi-k2", _priced(0.5), timestamp=_at(1)),
        _reply("a1", "kimi-k2", _priced(0.5), timestamp=_at(1)),
        _reply("a2", "kimi-k2", _priced(0.25), timestamp=_at(2)),
        _reply("a3", "kimi-k2", _usage(1, 1), timestamp=_at(3)),
        prices={},
    )
    figures = reply_figures_of(ledger, None, None)
    assert figures is not None
    assert (figures.cost_usd, figures.costed_replies, figures.last_reply_cost_usd) == (0.75, 2, 0.25)
    assert not figures.is_cost_estimated
    # The reply with usage but no cost is left out, so the cost is partial, as the breakdown marks its span.
    assert figures.is_cost_partial
    every_reply_priced = reply_figures_of(
        _ledger_of_lines(_reply("a1", "kimi-k2", _priced(0.5), timestamp=_at(1)), prices={}), None, None
    )
    assert every_reply_priced is not None and not every_reply_priced.is_cost_partial
    # No reply with a cost: no cost, rather than $0, and nothing to call partial.
    unpriced = reply_figures_of(_ledger_of_lines(_reply("a3", "kimi-k2", _usage(1, 1)), prices={}), None, None)
    assert unpriced is not None and (unpriced.cost_usd, unpriced.costed_replies) == (None, 0)
    assert not unpriced.is_cost_partial


def test_the_cards_cost_counts_only_the_replies_written_after_the_move_to_the_account() -> None:
    ledger = _ledger_of_lines(
        *(
            _reply(f"r{index}", "kimi-k2", _priced(cost), timestamp=_at(offset))
            for index, (cost, offset) in enumerate(((0.5, -100), (0.25, -50), (0.1, 10), (0.2, 20)))
        ),
        prices={},
    )
    moved = reply_figures_of(ledger, _CARD_T0, None)
    assert moved is not None
    assert moved.cost_usd == pytest.approx(0.3)
    assert (moved.costed_replies, moved.last_reply_cost_usd) == (2, 0.2)
    # The tokens stay the agent's whole conversation's.
    assert moved.output_tokens == 4
    # No priced reply on the new account yet: no cost, and no last reply from the old account.
    just_moved = reply_figures_of(
        _ledger_of_lines(_reply("r0", "kimi-k2", _priced(0.5), timestamp=_at(-100)), prices={}), _CARD_T0, None
    )
    assert just_moved is not None
    assert (just_moved.cost_usd, just_moved.costed_replies, just_moved.last_reply_cost_usd) == (None, 0, None)
    # An agent that never moved counts every reply, timed or not.
    never_moved = reply_figures_of(
        _ledger_of_lines(
            {**_reply("u0", "kimi-k2", _priced(0.4)), "timestamp": None},
            {**_reply("u1", "kimi-k2", _priced(0.1)), "timestamp": None},
            prices={},
        ),
        None,
        None,
    )
    assert never_moved is not None and (never_moved.cost_usd, never_moved.costed_replies) == (pytest.approx(0.5), 2)


def test_the_cards_cost_is_the_sessions_reported_cost_where_the_harness_gives_one() -> None:
    """As the breakdown's span counts it: claude's session cost since the move, not the list-price estimates."""
    ledger = _ledger_of_lines(
        _reply("old", "claude-opus-4-8", _usage(1000, 100), timestamp=_at(-60)),
        _reply("new", "claude-opus-4-8", _usage(1000, 100), timestamp=_at(60)),
        prices=_OPUS_PRICE,
    )
    estimated = reply_figures_of(ledger, _CARD_T0, None)
    assert estimated is not None and estimated.is_cost_estimated
    assert estimated.cost_usd == pytest.approx(1000 * 1e-05 + 100 * 1e-04)
    reported = reply_figures_of(ledger, _CARD_T0, 2.5)
    assert reported is not None
    assert (reported.cost_usd, reported.costed_replies, reported.is_cost_estimated) == (2.5, 1, False)
    # No reply has a cost of its own to show as the last one's.
    assert reported.last_reply_cost_usd is None


def test_a_later_line_reporting_a_cost_replaces_the_estimate_for_good() -> None:
    ledger = _ledger_of_lines(_reply("a", "claude-opus-4-8", _usage(1000, 100)), prices=_OPUS_PRICE)
    (estimated,) = ledger.replies.values()
    assert estimated.is_cost_estimated
    assert ledger.fold([_reply("a", "claude-opus-4-8", {**_usage(1000, 100), "cost_usd": 0.02})], prices=_OPUS_PRICE)
    (reported,) = ledger.replies.values()
    assert (reported.cost_usd, reported.is_cost_estimated, reported.unpriced) == (0.02, False, None)
    # Re-pricing never turns it back into an estimate.
    assert not ledger.reprice({})
    (kept,) = ledger.replies.values()
    assert (kept.cost_usd, kept.is_cost_estimated) == (0.02, False)


def test_an_agent_switched_away_from_before_it_replied_has_no_account_row() -> None:
    # The chat's first agent lived seconds on a per-use key before the chat moved to Codex; it never replied.
    never_replied = _segment(
        "agent-1",
        HarnessType.CLAUDE,
        [],
        is_active=False,
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE),),
        final_session_cost_usd=0.0,
    )
    codex = _segment("agent-2", HarnessType.CODEX, [_reply("c1", "gpt-6-luna", _usage(40, 4))])
    breakdown = build_chat_usage([never_replied, codex], {})

    assert [(agent.agent_id, agent.account_label) for agent in breakdown.agents] == [("agent-2", "ChatGPT plan")]
    assert breakdown.main_total == TokenCounts(input_tokens=40, output_tokens=4, cached_tokens=0)
    assert not breakdown.is_cost_partial
    totals = totals_of(breakdown)
    assert [agent.agent_id for agent in totals.agents] == ["agent-2"]
    assert not totals.has_breakdown


def test_two_agents_on_one_account_with_one_model_have_no_breakdown_to_open() -> None:
    """A handoff that kept the account and the model leaves the panel nothing beyond the total to show."""
    plan = _span("acct-plan", "Claude (1)", BillingKind.SUBSCRIPTION)
    first = _segment(
        "agent-1", HarnessType.CLAUDE, [_reply("a1", "claude-opus-4-8", _usage(10, 1))], is_active=False, spans=(plan,)
    )
    second = _segment("agent-2", HarnessType.CLAUDE, [_reply("b1", "claude-opus-4-8", _usage(20, 2))], spans=(plan,))
    breakdown = build_chat_usage([first, second], {})
    assert len(breakdown.agents) == 2 and len(breakdown.models) == 2
    assert not totals_of(breakdown).has_breakdown
    # Another account, another model, or a helper each give it a section.
    moved = _segment(
        "agent-2",
        HarnessType.CLAUDE,
        [_reply("b1", "claude-opus-4-8", _usage(20, 2))],
        spans=(_span("acct-key", "Claude (2)", BillingKind.PER_USE),),
    )
    assert totals_of(build_chat_usage([first, moved], {})).has_breakdown
    other_model = _segment(
        "agent-2", HarnessType.CLAUDE, [_reply("b1", "claude-sonnet-4-6", _usage(20, 2))], spans=(plan,)
    )
    assert totals_of(build_chat_usage([first, other_model], {})).has_breakdown
    with_helper = _segment(
        "agent-2",
        HarnessType.CLAUDE,
        [_reply("b1", "claude-opus-4-8", _usage(20, 2), tool_calls=[_helper_call("t1", "h1", "Find tests")])],
        spans=(plan,),
    )
    assert totals_of(build_chat_usage([first, with_helper], {})).has_breakdown


def test_an_earlier_account_with_no_replies_has_no_row_but_the_live_account_keeps_one() -> None:
    spans = (
        _span("acct-plan", "Claude plan", BillingKind.SUBSCRIPTION),
        _span("acct-key", "Claude (2)", BillingKind.PER_USE, started_at="2026-12-12T10:30:00Z"),
    )
    # Every reply landed on the plan, before the move; the live key has replied to nothing yet.
    events = [_reply("a1", "claude-opus-4-8", _usage(10, 1), timestamp="2026-12-12T10:00:00Z")]
    active = build_chat_usage([_segment("agent-1", HarnessType.CLAUDE, events, spans=spans)], {})
    finished = build_chat_usage([_segment("agent-1", HarnessType.CLAUDE, events, spans=spans, is_active=False)], {})

    assert [(row.account_label, row.is_active, row.tokens is None) for row in active.agents] == [
        ("Claude plan", False, False),
        ("Claude (2)", True, True),
    ]
    assert not active.is_cost_partial
    # Once the agent is archived, the key it never used is no row of its own.
    assert [row.account_label for row in finished.agents] == ["Claude plan"]
    assert finished.main_total == TokenCounts(input_tokens=10, output_tokens=1, cached_tokens=0)


def test_a_reply_that_reported_no_usage_still_keeps_its_account_row() -> None:
    breakdown = build_chat_usage(
        [_segment("agent-1", HarnessType.CODEX, [_reply("c1", "gpt-6-luna", None)], is_active=False)], {}
    )

    assert [(row.account_label, row.tokens) for row in breakdown.agents] == [("ChatGPT plan", None)]


@pytest.mark.parametrize(
    ("model_id", "readable"),
    [
        ("gpt-6-luna", "GPT-6 Luna"),
        ("gpt-5.6-terra", "GPT-5.6 Terra"),
        ("gemini-4-hydrogen", "Gemini 4 Hydrogen"),
        ("claude-opus-4-8", "Claude Opus 4.8"),
        ("gemini_4_1_pro", "Gemini 4.1 Pro"),
        ("grok", "Grok"),
        ("gpt", "GPT"),
        ("--", "--"),
        ("", ""),
        # A trailing date is dropped, and only short numbers join into a version.
        ("claude-sonnet-4-20250514", "Claude Sonnet 4"),
        ("gpt-4o-2024-08-06", "GPT-4o"),
        ("claude-opus-4-8-20251101", "Claude Opus 4.8"),
        ("model-4-1234", "Model 4 1234"),
        ("20250514", "20250514"),
        # Everything from the first "@" is a tag, dated or not, and everything up to the last "/" a provider.
        ("claude-sonnet-4-5@001", "Claude Sonnet 4.5"),
        ("openrouter/anthropic/claude-opus-4-8", "Claude Opus 4.8"),
    ],
)
def test_a_model_with_no_catalog_entry_reads_as_the_reply_line_names_it(model_id: str, readable: str) -> None:
    # The same cases as the frontend's readableModelId, which names the model in a reply's usage line.
    assert readable_model_id(model_id) == readable


# The model-naming cases the frontend's tests read too (HarnessCatalog.test.ts, UsageBreakdown.test.ts).
_MODEL_LABEL_CASES: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[3].parent / "testdata" / "model_labels" / "cases.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize(
    ("model_id", "readable"),
    [(case["id"], case["readable"]) for case in _MODEL_LABEL_CASES["readable_cases"]],
)
def test_a_readable_model_id_matches_the_shared_cases(model_id: str, readable: str) -> None:
    assert readable_model_id(model_id) == readable


@pytest.mark.parametrize(
    ("model_id", "label"),
    [(case["id"], case["label"]) for case in _MODEL_LABEL_CASES["label_cases"]],
)
def test_a_catalog_label_matches_the_shared_cases(model_id: str, label: str | None) -> None:
    options = tuple(_option(option_id, name) for option_id, name in _MODEL_LABEL_CASES["catalog"].items())
    assert catalog_label(model_id, options) == label


def _option(option_id: str, label: str, reported: str | None = None) -> ModelOption:
    return ModelOption(id=option_id, label=label, efforts=(), supports_fast=False, harness_reported_model_id=reported)


def test_a_dated_or_aliased_variant_takes_the_label_of_the_catalog_id_it_extends() -> None:
    options = (
        _option("gpt-5", "GPT-5"),
        _option("gpt-5-codex", "GPT-5 Codex"),
        _option("opus[1m]", "Opus 5.5", reported="claude-opus-5-5"),
    )

    assert catalog_label("gpt-5", options) == "GPT-5"
    assert catalog_label("opus[1m]", options) == "Opus 5.5"
    assert catalog_label("claude-opus-5-5", options) == "Opus 5.5"
    assert catalog_label("claude-opus-5-5-20261101", options) == "Opus 5.5"
    assert catalog_label("claude-opus-5-5@20261101", options) == "Opus 5.5"
    assert catalog_label("gpt-5-codex-2026-01-01", options) == "GPT-5 Codex"
    assert catalog_label("gpt-5-2026-01-01", options) == "GPT-5"
    # Another model that only starts like a catalog id gets no catalog label.
    assert catalog_label("gpt-5-codex-mini", options) is None
    assert catalog_label("claude-opus-5-5-1", options) is None
    # A date only counts after its separator.
    assert catalog_label("claude-opus-5-520261101", options) is None
    assert catalog_label("claude-opus-5-5_20261101", options) is None
    assert catalog_label("gpt-5.1", options) is None
    assert catalog_label("gpt-6", options) is None


def test_breakdown_rows_and_records_name_an_uncatalogued_model_readably_and_keep_the_raw_id() -> None:
    segment = _segment("agent-1", HarnessType.CODEX, [_reply("c1", "gpt-6-luna", _usage(5, 1))], is_active=False)
    breakdown = build_chat_usage([segment], {})

    assert [(row.model, row.label) for row in breakdown.models] == [("gpt-6-luna", "GPT-6 Luna")]
    assert breakdown.agents[0].last_model == "GPT-6 Luna"
    assert totals_of(breakdown).agents[0].last_model == "GPT-6 Luna"
    (record,) = build_usage_records([segment], {}).records
    assert (record.model, record.model_label) == ("gpt-6-luna", "GPT-6 Luna")
    # A model the harness's catalog lists keeps the catalog's name, and so does a dated variant of it.
    claude = build_chat_usage(
        [
            _segment(
                "agent-2",
                HarnessType.CLAUDE,
                [
                    _reply("a1", "claude-fable-5-2", _usage(1, 1)),
                    _reply("a2", "claude-fable-5-2-20261201", _usage(1, 1)),
                ],
            )
        ],
        {},
    )
    assert [row.label for row in claude.models] == ["Fable 5.2", "Fable 5.2"]

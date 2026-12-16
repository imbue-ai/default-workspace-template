"""Unit tests for the usage figures: the file reader, the per-account limits, the forecast, the cost baseline."""

import json
from pathlib import Path

import pytest

from imbue.chat.usage_state import ACCOUNT_SETTLE_SECONDS
from imbue.chat.usage_state import AccountLimits
from imbue.chat.usage_state import AgentUsage
from imbue.chat.usage_state import BillingKind
from imbue.chat.usage_state import COST_BASELINE_NAME
from imbue.chat.usage_state import ChatReplyFigures
from imbue.chat.usage_state import CostBaseline
from imbue.chat.usage_state import SessionCostCounter
from imbue.chat.usage_state import UsageForecast
from imbue.chat.usage_state import UsageLimit
from imbue.chat.usage_state import UsageStateFile
from imbue.chat.usage_state import cost_since
from imbue.chat.usage_state import count_session_cost
from imbue.chat.usage_state import derive_usage
from imbue.chat.usage_state import label_of_limit
from imbue.chat.usage_state import read_cost_baseline
from imbue.chat.usage_state import read_session_cost_counter
from imbue.chat.usage_state import read_usage_state
from imbue.chat.usage_state import with_account_move
from imbue.chat.usage_state import write_cost_history

_T0 = 1_786_250_000.0
_SESSION_RESET = 1_786_261_200.0
_WEEK_RESET = 1_786_869_600.0


def _state(session_pct: float, week_pct: float = 20.0, session_reset: float = _SESSION_RESET) -> UsageStateFile:
    return UsageStateFile(
        context_used_pct=17,
        session_cost_usd=1.5,
        limits=(
            UsageLimit(key="five_hour", used_pct=session_pct, resets_at=session_reset),
            UsageLimit(key="seven_day", used_pct=week_pct, resets_at=_WEEK_RESET),
        ),
    )


def test_reads_the_status_line_schema(tmp_path: Path) -> None:
    path = tmp_path / "usage_state.json"
    path.write_text(
        json.dumps(
            {
                "context_used_pct": 17,
                "session_cost_usd": 19.4,
                "limits": [
                    {"key": "five_hour", "used_pct": 7.0, "resets_at": 1786261200},
                    {"key": "seven_day", "used_pct": None, "resets_at": 1786269600},
                    "junk",
                ],
                "future_field": 1,
            }
        )
    )
    assert read_usage_state(path) == UsageStateFile(
        context_used_pct=17,
        session_cost_usd=19.4,
        limits=(UsageLimit(key="five_hour", used_pct=7.0, resets_at=1786261200),),
    )


def test_reads_when_the_harness_learned_the_figures(tmp_path: Path) -> None:
    """``observed_at`` is read as epoch seconds; absent, or not a number, it is None (the file's mtime stands in)."""
    path = tmp_path / "usage_state.json"
    path.write_text(json.dumps({"limits": [], "observed_at": 1797306887.934}))
    usage = read_usage_state(path)
    assert usage is not None and usage.observed_at == 1797306887.934
    for junk in ("2026-12-15T03:54:47Z", True, None, [1]):
        path.write_text(json.dumps({"limits": [], "observed_at": junk}))
        usage = read_usage_state(path)
        assert usage is not None and usage.observed_at is None
    path.write_text(json.dumps({"limits": []}))
    usage = read_usage_state(path)
    assert usage is not None and usage.observed_at is None


def test_a_missing_or_broken_file_reads_as_none(tmp_path: Path) -> None:
    assert read_usage_state(tmp_path / "usage_state.json") is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    assert read_usage_state(broken) is None


def _usage_after(
    readings: list[tuple[UsageStateFile, float]], now: float, replies: ChatReplyFigures | None = None
) -> AgentUsage:
    """What a chat shows at ``now`` after its account took ``readings`` (each with when it was learned)."""
    account = AccountLimits()
    for state, learned_at in readings:
        account.observe(state.limits, learned_at)
    return derive_usage(readings[-1][0], account, replies, now, None, None, readings[-1][0].session_cost_usd)


def test_a_chat_with_no_account_reading_shows_its_context_but_no_meters() -> None:
    usage = derive_usage(_state(10), None, None, _T0, None, None, None)
    assert usage.meters == ()
    assert usage.worst_key is None
    assert usage.context_used_pct == 17


def test_meters_name_the_known_windows_and_pick_the_worst() -> None:
    usage = _usage_after([(_state(30, week_pct=62), _T0)], _T0)
    assert [(meter.key, meter.label, meter.unit) for meter in usage.meters] == [
        ("five_hour", "5-hour", "percent"),
        ("seven_day", "Weekly", "percent"),
    ]
    assert usage.worst_key == "seven_day"
    assert usage.context_used_pct == 17
    assert usage.chat_input_tokens is None
    # One reading is not enough for a forecast.
    assert [meter.forecast for meter in usage.meters] == [None, None]
    assert label_of_limit("daily_quota") == "Daily quota"
    assert label_of_limit("30_day") == "30-day"
    assert label_of_limit("1_hour") == "1-hour"
    assert label_of_limit("90_minute") == "90-minute"
    assert label_of_limit("30_weeks") == "30 weeks"


def test_two_agy_quotas_on_one_window_and_an_unknown_one_each_get_a_meter_named_by_its_window() -> None:
    """agy keeps quotas that share a window apart as ``<window>:<agy name>``, and one whose window it cannot read as
    its bare name: each is a meter of its own, the shared window named once with the quota beside it."""
    limits = (
        UsageLimit(key="seven_day:gemini-weekly", used_pct=40, resets_at=_T0 + 86400),
        UsageLimit(key="seven_day:flash-weekly", used_pct=70, resets_at=_T0 + 86400),
        UsageLimit(key="gemini-pro-quota", used_pct=10, resets_at=_T0 + 3600),
    )
    account = AccountLimits()
    account.observe(limits, _T0)
    usage = derive_usage(UsageStateFile(limits=limits), account, None, _T0 + 60, None, None, None)
    assert [(meter.key, meter.label) for meter in usage.meters] == [
        ("seven_day:gemini-weekly", "Weekly (gemini)"),
        ("seven_day:flash-weekly", "Weekly (flash)"),
        ("gemini-pro-quota", "Gemini pro quota"),
    ]
    assert usage.worst_key == "seven_day:flash-weekly"
    # A quota name with no suffix to drop, or nothing after the window, still reads.
    assert label_of_limit("five_hour:pro") == "5-hour (pro)"
    assert label_of_limit("30_day:") == "30-day"


def test_the_account_keeps_the_most_recently_learned_reading() -> None:
    account = AccountLimits()
    # Chat B learned 85% at noon; chat A's file, last written at 10:00, says 30%.
    assert account.observe(_state(85).limits, _T0 + 7200)
    assert not account.observe(_state(30).limits, _T0)
    usage = derive_usage(_state(30), account, None, _T0 + 7300, None, None, None)
    assert [meter.used_pct for meter in usage.meters if meter.key == "five_hour"] == [85]
    # A fresher reading from either chat replaces it.
    assert account.observe(_state(87).limits, _T0 + 7400)
    # A reading with no limits (a harness that reports none) says nothing about the account.
    assert not account.observe((), _T0 + 7500)
    assert account.latest is not None and account.latest.limits == _state(87).limits


def test_a_limit_past_its_reset_is_dropped_rather_than_shown_stale() -> None:
    usage = _usage_after([(_state(92), _T0)], _SESSION_RESET + 1)
    assert [meter.key for meter in usage.meters] == ["seven_day"]
    assert usage.worst_key == "seven_day"


def _forecast_of(usage: AgentUsage, key: str) -> UsageForecast | None:
    return next(meter.forecast for meter in usage.meters if meter.key == key)


def test_every_limit_gets_its_own_pace() -> None:
    # The 5-hour limit climbs 10 points in 10 minutes; the weekly one holds.
    usage = _usage_after([(_state(60, week_pct=40), _T0), (_state(70, week_pct=40), _T0 + 600)], _T0 + 600)
    assert _forecast_of(usage, "five_hour") == UsageForecast(runs_out_at=_T0 + 600 + 1800)
    assert _forecast_of(usage, "seven_day") == UsageForecast(runs_out_at=None)


def test_forecast_needs_two_readings_over_two_minutes() -> None:
    usage = _usage_after([(_state(40), _T0), (_state(41), _T0 + 30)], _T0 + 60)
    assert _forecast_of(usage, "five_hour") is None


def test_forecast_projects_a_run_out_before_the_reset() -> None:
    # 10 points per 10 minutes from 70%: 100% in 30 more minutes, well before the reset.
    usage = _usage_after([(_state(60), _T0), (_state(70), _T0 + 600)], _T0 + 600)
    assert usage.worst_key == "five_hour"
    assert _forecast_of(usage, "five_hour") == UsageForecast(runs_out_at=_T0 + 600 + 1800)


def test_forecast_lasts_until_reset_when_the_pace_is_slow() -> None:
    usage = _usage_after([(_state(60), _T0), (_state(61), _T0 + 600)], _T0 + 600)
    assert _forecast_of(usage, "five_hour") == UsageForecast(runs_out_at=None)


def test_forecast_uses_only_the_recent_window_and_the_current_reset() -> None:
    # An old burst, then the limit holds at 70% for the whole recent window: it lasts.
    usage = _usage_after([(_state(30), _T0), (_state(70), _T0 + 300)], _T0 + 300 + 3600)
    assert _forecast_of(usage, "five_hour") == UsageForecast(runs_out_at=None)

    # Readings from before a reset do not count toward the new window's pace.
    usage = _usage_after(
        [(_state(90, week_pct=0), _T0), (_state(1, week_pct=0, session_reset=_SESSION_RESET + 18000), _T0 + 600)],
        _T0 + 600,
    )
    assert usage.worst_key == "five_hour"
    assert _forecast_of(usage, "five_hour") is None


def test_derived_usage_carries_the_replies_figures_and_counts_the_session_cost_from_the_move() -> None:
    replies = ChatReplyFigures(
        input_tokens=3,
        output_tokens=4,
        cached_tokens=0,
        cost_usd=0.3,
        costed_replies=2,
        last_reply_cost_usd=0.2,
        is_cost_estimated=True,
        is_cost_partial=True,
    )
    baseline = CostBaseline(account_id="acct-2", session_cost_usd=50.0, started_at=_T0)
    usage = derive_usage(
        UsageStateFile(session_cost_usd=52.5), None, replies, _T0, BillingKind.PER_USE, baseline, 52.5
    )
    assert (usage.chat_input_tokens, usage.chat_output_tokens, usage.chat_cached_tokens) == (3, 4, 0)
    assert (usage.chat_cost_usd, usage.chat_costed_replies, usage.last_reply_cost_usd) == (0.3, 2, 0.2)
    assert usage.is_chat_cost_estimated and usage.billing is BillingKind.PER_USE
    assert usage.is_chat_cost_partial
    assert usage.session_cost_usd == 2.5
    # No reply counted yet: no tokens and no cost, rather than zeros.
    empty = derive_usage(UsageStateFile(), None, None, _T0, None, None, None)
    assert (empty.chat_input_tokens, empty.chat_cost_usd, empty.chat_costed_replies) == (None, None, 0)


def test_a_cost_baseline_round_trips_and_reads_an_older_file(tmp_path: Path) -> None:
    path = tmp_path / COST_BASELINE_NAME
    baseline = CostBaseline(account_id="acct-1", session_cost_usd=4.5, started_at=_T0)
    counter = SessionCostCounter(counted_usd=9.5, last_reported_usd=1.25)
    write_cost_history(path, [baseline], counter)
    assert read_cost_baseline(path) == baseline
    assert read_session_cost_counter(path) == counter
    write_cost_history(path, [baseline], None)
    assert read_session_cost_counter(path) is None
    assert [entry.name for entry in tmp_path.iterdir()] == [COST_BASELINE_NAME]
    # A single baseline saved before the history was kept, or one carrying the reply totals older files saved, reads
    # as a history of one.
    path.write_text(json.dumps({"account_id": None, "session_cost_usd": 2, "chat_cost_usd": 0.75}))
    assert read_cost_baseline(path) == CostBaseline(account_id=None, session_cost_usd=2.0)
    for broken in ("not json", json.dumps({"account_id": 7, "session_cost_usd": 1}), json.dumps({"account_id": "a"})):
        path.write_text(broken)
        assert read_cost_baseline(path) is None
    assert read_cost_baseline(tmp_path / "missing.json") is None


def test_cost_since_counts_from_the_baseline_and_never_below_nothing() -> None:
    assert cost_since(52.0, 50.0) == 2.0
    assert cost_since(None, 50.0) is None
    # Only a baseline saved as a raw running cost before the counter was kept can be above it: nothing is charged.
    assert cost_since(3.0, 50.0) == 0.0


def _counted(*reported: float | None) -> SessionCostCounter | None:
    counter: SessionCostCounter | None = None
    for cost in reported:
        counter = count_session_cost(counter, cost)
    return counter


def test_the_session_cost_counts_each_rise_and_a_drop_as_a_reset() -> None:
    # Claude restores its saved running cost on --resume, so a graceful restart just carries on.
    carried_on = _counted(10.0, 12.0, 12.0, 15.5)
    assert carried_on == SessionCostCounter(counted_usd=15.5, last_reported_usd=15.5)
    # A kill saves nothing: the resumed session restores an older saved cost (12) and runs on from it. Only the rise
    # after the drop is new spend; the restored 12 was counted already.
    after_a_kill = _counted(10.0, 15.0, 12.0, 13.0)
    assert after_a_kill is not None and after_a_kill.counted_usd == pytest.approx(16.0)
    # With nothing saved it starts again from zero; what it reports after the drop's own reading counts.
    from_zero = _counted(40.0, 0.5, 2.0)
    assert from_zero is not None and from_zero.counted_usd == pytest.approx(41.5)
    # A reading with no cost moves nothing.
    assert _counted(5.0, None) == SessionCostCounter(counted_usd=5.0, last_reported_usd=5.0)
    assert _counted(None) is None


def test_an_account_label_flickering_mid_switch_leaves_one_move() -> None:
    """The switch the preview recorded as three moves in 15 s: to the key, back to the plan 0.2 s later, then to
    the key for good."""
    plan = CostBaseline(account_id="acct-plan", session_cost_usd=0.0)

    def move(account_id: str, at: float, cost: float = 10.0) -> CostBaseline:
        return CostBaseline(account_id=account_id, session_cost_usd=cost, started_at=at)

    history: tuple[CostBaseline, ...] = (plan,)
    history = with_account_move(history, move("acct-key", 1797294389.548))
    history = with_account_move(history, move("acct-plan", 1797294389.761))
    assert history == (plan,)
    history = with_account_move(history, move("acct-key", 1797294404.726, cost=10.5))
    assert history == (plan, move("acct-key", 1797294404.726, cost=10.5))
    # A move on to a third account before the last one settled takes its place, from where it started.
    redirected = with_account_move(history, move("acct-other", 1797294410.0, cost=11.0))
    assert redirected == (plan, move("acct-other", 1797294404.726, cost=10.5))
    # A move after the last one settled is a move of its own, back or not.
    settled_at = 1797294404.726 + ACCOUNT_SETTLE_SECONDS
    assert with_account_move(history, move("acct-plan", settled_at))[-1].account_id == "acct-plan"
    assert len(with_account_move(history, move("acct-plan", settled_at))) == 3

from usage.limits import (
    account_at,
    drop_spikes,
    label_of_limit,
    parse_account_history,
    parse_usage_state,
    window_seconds,
)


def test_windows_named_by_their_length_get_a_length_and_a_label() -> None:
    assert (window_seconds("30_day"), label_of_limit("30_day")) == (
        30 * 86400.0,
        "30-day",
    )
    assert (window_seconds("1_hour"), label_of_limit("1_hour")) == (3600.0, "1-hour")
    assert (window_seconds("90_minute"), label_of_limit("90_minute")) == (
        90 * 60.0,
        "90-minute",
    )


def test_the_known_windows_keep_their_names_and_an_unknown_one_has_no_length() -> None:
    assert (window_seconds("five_hour"), label_of_limit("five_hour")) == (
        5 * 3600.0,
        "Current session",
    )
    assert (window_seconds("seven_day"), label_of_limit("seven_day")) == (
        7 * 86400.0,
        "This week",
    )
    assert (window_seconds("monthly_spend"), label_of_limit("monthly_spend")) == (
        None,
        "Monthly spend",
    )


def test_the_usage_file_says_when_its_figures_were_learned() -> None:
    state = parse_usage_state(
        '{"observed_at": 1797295000.5, "limits": [{"key": "30_day", "used_pct": 140, "resets_at": null}]}'
    )

    assert state.observed_at == 1797295000.5
    assert [(limit.key, limit.used_pct, limit.resets_at) for limit in state.limits] == [
        ("30_day", 100.0, None)
    ]
    assert (
        parse_usage_state('{"observed_at": "soon", "limits": []}').observed_at is None
    )
    assert parse_usage_state("not json").limits == ()


def test_a_reply_belongs_to_the_account_the_agent_had_moved_to_last() -> None:
    spans = parse_account_history(
        '{"history": [{"account_id": "plan", "started_at": null}, {"account_id": "key", "started_at": 1797294404.7257519},'
        ' {"account_id": "plan", "started_at": 1797294534.3}, {"account_id": "", "started_at": 1}, "junk"]}'
    )

    assert [(s.account_id, s.started_at) for s in spans] == [
        ("plan", None),
        ("key", "2026-12-15T00:26:44.725Z"),
        ("plan", "2026-12-15T00:28:54.300Z"),
    ]
    assert account_at(spans, "2026-12-15T00:00:00.000Z", "current") == "plan"
    assert account_at(spans, "2026-12-15T00:26:44.725Z", "current") == "key"
    assert account_at(spans, "2026-12-15T00:27:30.000Z", "current") == "key"
    assert account_at(spans, "2026-12-15T01:00:00.000Z", "current") == "plan"
    assert account_at((), "2026-12-15T01:00:00.000Z", "current") == "current"
    assert parse_account_history("not json") == ()


def test_a_reading_a_lower_one_follows_soon_after_is_dropped_from_the_graph() -> None:
    # The real shape: 7%, a few minutes at 82-93% (the session limit under the weekly label), then 7% again.
    points = [[0, 7], [1281, 82], [1370, 93], [1431, 7], [6000, 8]]

    assert drop_spikes(points) == [[0, 7], [1431, 7], [6000, 8]]


def test_a_lone_drop_that_goes_straight_back_is_dropped_but_a_real_rise_is_kept() -> (
    None
):
    points = [[0, 8], [100, 9], [102, 7], [105, 9], [200, 10], [90000, 11]]

    assert drop_spikes(points) == [[0, 8], [100, 9], [105, 9], [200, 10], [90000, 11]]


def test_a_slow_steady_rise_and_a_late_odd_reading_leave_the_early_history_alone() -> (
    None
):
    steady = [[0, 1], [4000, 2], [9000, 3]]
    late_low = [[0, 40], [100000, 5]]

    assert drop_spikes(steady) == steady
    assert drop_spikes(late_low) == late_low


def test_a_usage_file_with_malformed_limits_keeps_the_good_ones_and_its_time() -> None:
    state = parse_usage_state(
        '{"observed_at": 5, "limits": [{"key": "five_hour", "used_pct": -3, "resets_at": "later"}, "junk",'
        ' {"key": "", "used_pct": 10}, {"key": "seven_day", "used_pct": null}, {"key": "seven_day", "used_pct": 12.5}]}'
    )

    assert [(limit.key, limit.used_pct, limit.resets_at) for limit in state.limits] == [
        ("five_hour", 0.0, None),
        ("seven_day", 12.5, None),
    ]
    assert parse_usage_state(
        '{"observed_at": 5, "limits": "none"}'
    ) == parse_usage_state('{"observed_at": 5}')
    assert parse_usage_state('{"observed_at": 5}').observed_at == 5
    assert parse_usage_state("[1, 2]").observed_at is None


def test_a_move_whose_time_is_out_of_range_is_left_out_of_the_history() -> None:
    spans = parse_account_history(
        '{"history": [{"account_id": "plan", "started_at": null}, {"account_id": "key", "started_at": 1e20},'
        ' {"account_id": "key", "started_at": Infinity}, {"account_id": "other", "started_at": 1797294534.3}]}'
    )

    assert [(s.account_id, s.started_at) for s in spans] == [
        ("plan", None),
        ("other", "2026-12-15T00:28:54.300Z"),
    ]


def test_a_usage_files_numbers_that_are_not_finite_or_out_of_range_count_as_missing() -> (
    None
):
    state = parse_usage_state(
        '{"observed_at": Infinity, "limits": [{"key": "five_hour", "used_pct": NaN, "resets_at": 1},'
        ' {"key": "seven_day", "used_pct": 12.5, "resets_at": 1e20}]}'
    )

    assert state.observed_at is None
    assert [(limit.key, limit.used_pct, limit.resets_at) for limit in state.limits] == [
        ("seven_day", 12.5, None)
    ]


def test_a_quota_that_shares_its_window_reads_the_window_from_its_key_and_keeps_its_own_label() -> (
    None
):
    gemini, flash = "seven_day:gemini-weekly", "seven_day:flash-weekly"

    assert (window_seconds(gemini), window_seconds(flash)) == (7 * 86400.0, 7 * 86400.0)
    assert window_seconds("1_day:gemini-daily") == 86400.0
    assert (label_of_limit(gemini), label_of_limit(flash)) == (
        "This week (gemini-weekly)",
        "This week (flash-weekly)",
    )
    assert (window_seconds("gemini-pro-quota"), label_of_limit("gemini-pro-quota")) == (
        None,
        "Gemini pro quota",
    )

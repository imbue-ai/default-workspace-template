import pytest

from ai_integration.data_types import AIEffort
from ai_integration.effort import (
    EFFORT_LEVELS_BY_ROUTE,
    EffortRoute,
    clamp_effort,
    parse_effort,
    route_effort,
)
from ai_integration.errors import AICallError, UnknownEffortError

_ORDER = tuple(AIEffort)


@pytest.mark.parametrize("effort", list(AIEffort))
def test_an_effort_is_parsed_from_its_value(effort: AIEffort) -> None:
    assert parse_effort(effort.value) is effort
    assert parse_effort(effort) is effort


def test_no_effort_parses_as_none() -> None:
    assert parse_effort(None) is None


@pytest.mark.parametrize("text", ["extreme", "HIGH", "", "none"])
def test_a_string_naming_no_effort_raises_naming_the_values_it_could_be(
    text: str,
) -> None:
    with pytest.raises(UnknownEffortError) as raised:
        parse_effort(text)

    assert isinstance(raised.value, AICallError)
    assert isinstance(raised.value, ValueError)
    assert all(effort.value in str(raised.value) for effort in AIEffort)


@pytest.mark.parametrize("route", list(EffortRoute))
def test_every_route_has_its_levels_cheapest_first(route: EffortRoute) -> None:
    levels = EFFORT_LEVELS_BY_ROUTE[route]

    assert levels
    assert list(levels) == sorted(levels, key=_ORDER.index)


@pytest.mark.parametrize("route", list(EffortRoute))
def test_a_level_a_route_takes_runs_as_asked(route: EffortRoute) -> None:
    for level in EFFORT_LEVELS_BY_ROUTE[route]:
        assert route_effort(level, route) is level


@pytest.mark.parametrize("route", list(EffortRoute))
def test_a_level_below_a_routes_lowest_runs_at_its_lowest(route: EffortRoute) -> None:
    lowest = EFFORT_LEVELS_BY_ROUTE[route][0]

    for level in _ORDER[: _ORDER.index(lowest)]:
        assert route_effort(level, route) is lowest


@pytest.mark.parametrize("route", list(EffortRoute))
def test_a_level_above_a_routes_highest_runs_at_its_highest(
    route: EffortRoute,
) -> None:
    highest = EFFORT_LEVELS_BY_ROUTE[route][-1]

    for level in _ORDER[_ORDER.index(highest) + 1 :]:
        assert route_effort(level, route) is highest


def test_claude_runs_minimal_at_low_since_its_effort_starts_there() -> None:
    assert route_effort(AIEffort.MINIMAL, EffortRoute.CLAUDE) is AIEffort.LOW


def test_a_level_in_a_gap_runs_at_the_next_one_up() -> None:
    assert (
        clamp_effort(AIEffort.MEDIUM, (AIEffort.OFF, AIEffort.HIGH, AIEffort.MAX))
        is AIEffort.HIGH
    )


def test_levels_given_out_of_order_clamp_the_same() -> None:
    assert clamp_effort(AIEffort.MAX, (AIEffort.HIGH, AIEffort.LOW)) is AIEffort.HIGH
    assert clamp_effort(AIEffort.OFF, (AIEffort.HIGH, AIEffort.LOW)) is AIEffort.LOW


def test_no_effort_asked_runs_at_none() -> None:
    assert route_effort(None, EffortRoute.CLAUDE) is None

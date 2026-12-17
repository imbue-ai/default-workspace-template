"""The effort levels each way of calling a model takes, and the level a call asking for one runs at."""

from collections.abc import Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from ai_integration.data_types import AIEffort
from ai_integration.errors import UnknownEffortError

# What codex and litellm call AIEffort.OFF
NO_EFFORT_VALUE: Final = "none"


class EffortRoute(StrEnum):
    """A way a call reaches a model, each taking its own effort levels."""

    CLAUDE = "claude"
    CODEX = "codex"
    AGY = "agy"
    GROK = "grok"
    PI = "pi"
    LITELLM_ANTHROPIC = "litellm-anthropic"
    LITELLM_OPENAI = "litellm-openai"
    LITELLM_GEMINI = "litellm-gemini"


def effort_span(lowest: AIEffort, highest: AIEffort) -> tuple[AIEffort, ...]:
    """The levels from ``lowest`` to ``highest``, both included."""
    levels = tuple(AIEffort)
    return levels[levels.index(lowest) : levels.index(highest) + 1]


# Cheapest first
EFFORT_LEVELS_BY_ROUTE: Final[Mapping[EffortRoute, tuple[AIEffort, ...]]] = (
    MappingProxyType(
        {
            # claude's --effort takes low to max; OFF is thinking turned off at low
            EffortRoute.CLAUDE: (
                AIEffort.OFF,
                *effort_span(AIEffort.LOW, AIEffort.MAX),
            ),
            # Every model of codex 0.169's own catalog takes low to xhigh
            EffortRoute.CODEX: effort_span(AIEffort.LOW, AIEffort.XHIGH),
            # Every model with effort levels agy lists on a starter and a paid plan takes low to high
            EffortRoute.AGY: effort_span(AIEffort.LOW, AIEffort.HIGH),
            # Both models of grok 2.0.13's default model list take low to high
            EffortRoute.GROK: effort_span(AIEffort.LOW, AIEffort.HIGH),
            EffortRoute.PI: effort_span(AIEffort.OFF, AIEffort.MAX),
            EffortRoute.LITELLM_ANTHROPIC: effort_span(AIEffort.OFF, AIEffort.MAX),
            EffortRoute.LITELLM_OPENAI: effort_span(AIEffort.OFF, AIEffort.XHIGH),
            EffortRoute.LITELLM_GEMINI: effort_span(AIEffort.OFF, AIEffort.HIGH),
        }
    )
)


def parse_effort(effort: AIEffort | str | None) -> AIEffort | None:
    """``effort`` as an ``AIEffort``; raises ``UnknownEffortError`` for a string that is none of its values."""
    if effort is None or isinstance(effort, AIEffort):
        return effort
    try:
        return AIEffort(effort)
    except ValueError:
        raise UnknownEffortError(
            f"There is no effort {effort!r}; pass one of {', '.join(AIEffort)}."
        ) from None


def clamp_effort(effort: AIEffort, levels: Sequence[AIEffort]) -> AIEffort:
    """The level of ``levels`` a call asking for ``effort`` runs at: ``effort``, else the next one up, else the highest."""
    order = tuple(AIEffort)
    ranked = sorted(levels, key=order.index)
    return next(
        (level for level in ranked if order.index(level) >= order.index(effort)),
        ranked[-1],
    )


def route_effort(effort: AIEffort | None, route: EffortRoute) -> AIEffort | None:
    """The level a call on ``route`` asking for ``effort`` runs at; None when it asks for none."""
    if effort is None:
        return None
    return clamp_effort(effort, EFFORT_LEVELS_BY_ROUTE[route])


def none_spelled_effort_value(effort: AIEffort) -> str:
    """``effort``'s value, with OFF spelled ``NO_EFFORT_VALUE``."""
    return NO_EFFORT_VALUE if effort is AIEffort.OFF else effort.value

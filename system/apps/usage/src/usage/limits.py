"""Plan-limit readings from each live agent's ``usage_state.json``, which the chat's harness writes.

The file holds only the latest reading, so the Usage app samples it and keeps the history itself.
Its format comes from the chat app's Phase 1 work and may still change: ``parse_usage_state`` is the
only code that knows it.
"""

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from usage.data_types import epoch_seconds_of, finite_number_of

USAGE_STATE_NAME: Final = "usage_state.json"
# Where an agent's harness writes the file, relative to the agent's folder, in the order they are looked for:
# Claude writes it at the agent's root, Codex inside its plugin home.
USAGE_STATE_PATHS: Final = (
    Path(USAGE_STATE_NAME),
    Path("plugin/codex/home") / USAGE_STATE_NAME,
)

# How long each known window lasts, for drawing a limit's history since its window began.
WINDOW_SECONDS: Final[Mapping[str, float]] = {
    "five_hour": 5 * 3600.0,
    "seven_day": 7 * 86400.0,
}
LIMIT_LABELS: Final[Mapping[str, str]] = {
    "five_hour": "Current session",
    "seven_day": "This week",
}
# Any other window named by its length, e.g. 30_day, 1_hour or 90_minute.
_SIZED_KEY: Final = re.compile(r"^(\d+)_(day|hour|minute)s?$")
_UNIT_SECONDS: Final[Mapping[str, float]] = {
    "day": 86400.0,
    "hour": 3600.0,
    "minute": 60.0,
}
# A reset time that moved by less than this is the provider rounding the same window differently.
RESET_TOLERANCE_SECONDS: Final = 60.0


class LimitValue(FrozenModel):
    """One plan limit as the harness reported it."""

    key: str = Field(description="The limit's window id, e.g. five_hour or seven_day")
    used_pct: float = Field(description="How much of it is used, 0-100")
    resets_at: float | None = Field(
        description="When it resets (epoch seconds), if known"
    )


# A limit that shares its window with another (two weekly quotas of one agy account) is keyed ``<window>:<name>``, e.g.
# ``seven_day:gemini-weekly``; a limit whose window its harness could not tell is keyed by its own name alone.
QUALIFIED_KEY_SEPARATOR: Final = ":"


def window_seconds(key: str) -> float | None:
    """How long the limit's window lasts, from its key (the part before any ``:``); None when the key does not say."""
    window = key.partition(QUALIFIED_KEY_SEPARATOR)[0]
    known = WINDOW_SECONDS.get(window)
    if known is not None:
        return known
    sized = _SIZED_KEY.match(window)
    return int(sized.group(1)) * _UNIT_SECONDS[sized.group(2)] if sized else None


def label_of_limit(key: str) -> str:
    """What the page calls a limit: its window's name, and the provider's own name for a limit that shares one."""
    window, separator, name = key.partition(QUALIFIED_KEY_SEPARATOR)
    if separator and name:
        return f"{_label_of_window(window)} ({name})"
    return _label_of_window(key)


def _label_of_window(key: str) -> str:
    known = LIMIT_LABELS.get(key)
    if known is not None:
        return known
    sized = _SIZED_KEY.match(key)
    if sized:
        return f"{int(sized.group(1))}-{sized.group(2)}"
    words = key.replace("_", " ").replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else "Limit"


class UsageState(FrozenModel):
    """What a ``usage_state.json`` says about plan limits."""

    limits: tuple[LimitValue, ...] = Field(description="Each limit it reports")
    observed_at: float | None = Field(
        description="When the harness learned the figures (epoch seconds), if it says"
    )


def parse_usage_state(text: str) -> UsageState:
    """The limits in a ``usage_state.json`` body, and when they were learned; no limits when it does not parse.

    The file is ``{"observed_at": .., "context_used_pct": .., "limits": [{"key", "used_pct", "resets_at"}]}``,
    every field nullable. Malformed limits are dropped rather than failing the file.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return UsageState(limits=(), observed_at=None)
    if not isinstance(data, dict):
        return UsageState(limits=(), observed_at=None)
    observed_at = epoch_seconds_of(data.get("observed_at"))
    raw_limits = data.get("limits")
    if not isinstance(raw_limits, list):
        return UsageState(limits=(), observed_at=observed_at)
    limits: list[LimitValue] = []
    for raw in raw_limits:
        if not isinstance(raw, dict):
            continue
        key, used_pct = raw.get("key"), finite_number_of(raw.get("used_pct"))
        if not isinstance(key, str) or not key or used_pct is None:
            continue
        limits.append(
            LimitValue(
                key=key,
                used_pct=max(0.0, min(100.0, used_pct)),
                resets_at=epoch_seconds_of(raw.get("resets_at")),
            )
        )
    return UsageState(limits=tuple(limits), observed_at=observed_at)


def read_usage_state(path: Path) -> UsageState:
    try:
        return parse_usage_state(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return UsageState(limits=(), observed_at=None)


def is_same_reading(
    used_pct: float,
    resets_at: float | None,
    other_pct: float,
    other_resets_at: float | None,
) -> bool:
    if used_pct != other_pct:
        return False
    if resets_at is None or other_resets_at is None:
        return resets_at is None and other_resets_at is None
    return abs(resets_at - other_resets_at) <= RESET_TOLERANCE_SECONDS


# The chat's record of which account an agent was on when, beside its usage file (the name is the chat's).
ACCOUNT_HISTORY_NAME: Final = "usage_cost_baseline.json"
ACCOUNT_HISTORY_PATHS: Final = (
    Path(ACCOUNT_HISTORY_NAME),
    Path("plugin/codex/home") / ACCOUNT_HISTORY_NAME,
)


class AccountSpan(FrozenModel):
    """From when an agent was on an account."""

    account_id: str = Field(description="The account")
    started_at: str | None = Field(
        description="When the agent moved to it (UTC ISO, as usage rows are stamped); None for the first"
    )


def _iso_of(seconds: float) -> str:
    return (
        datetime.fromtimestamp(seconds, UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def parse_account_history(text: str) -> tuple[AccountSpan, ...]:
    """The account moves in a ``usage_cost_baseline.json`` body, oldest first; () when it has none or does not parse.

    The file is ``{"history": [{"account_id", "started_at" (epoch seconds, null for the first), ...}]}``; it belongs
    to the chat app and may change, and this is the only code that reads it.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return ()
    history = data.get("history") if isinstance(data, dict) else None
    if not isinstance(history, list):
        return ()
    spans: list[AccountSpan] = []
    for entry in history:
        if not isinstance(entry, dict):
            continue
        account, raw_started_at = entry.get("account_id"), entry.get("started_at")
        started_at = epoch_seconds_of(raw_started_at)
        # A move whose time cannot be read is left out: taken as the first move, it would claim every earlier reply.
        if raw_started_at is not None and started_at is None:
            continue
        if isinstance(account, str) and account:
            spans.append(
                AccountSpan(
                    account_id=account,
                    started_at=_iso_of(started_at) if started_at is not None else None,
                )
            )
    return tuple(spans)


def account_at(
    spans: tuple[AccountSpan, ...], ts: str, fallback: str | None
) -> str | None:
    """The account the agent was on at ``ts`` (UTC ISO): the last move at or before it; ``fallback`` with no history.

    A reply from before the first recorded move is filed under the first account.
    """
    if not spans:
        return fallback
    current = spans[0].account_id
    for span in spans:
        if span.started_at is None or span.started_at <= ts:
            current = span.account_id
    return current


# A limit's percentage only rises inside its window, so a reading that a lower one follows soon after (a figure
# reported under the wrong label, or a chat that was behind) is noise, and so is a lone drop that goes straight back.
SPIKE_SECONDS: Final = 1800.0


def drop_spikes(points: Sequence[Sequence[float]]) -> list[list[float]]:
    """``[time, percent]`` readings of one window, oldest first, without the readings that cannot be right.

    First a lone drop is dropped when the next reading, within ``SPIKE_SECONDS``, is back at least as high as the one
    before it. Then a reading is dropped when a lower one follows within ``SPIKE_SECONDS``. The stored readings are
    untouched: this only decides what the graph draws.
    """
    steady: list[list[float]] = []
    for index, raw in enumerate(points):
        point = list(raw)
        if steady and point[1] < steady[-1][1] and index + 1 < len(points):
            following = points[index + 1]
            if (
                following[0] - point[0] <= SPIKE_SECONDS
                and following[1] >= steady[-1][1]
            ):
                continue
        steady.append(point)
    return [
        point
        for index, point in enumerate(steady)
        if not any(
            later[0] - point[0] <= SPIKE_SECONDS and later[1] < point[1]
            for later in steady[index + 1 :]
        )
    ]

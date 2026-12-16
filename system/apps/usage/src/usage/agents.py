"""Reading mngr's agent histories: which agents exist (live and removed), what kind each is, and its counted replies.

This is the one module that knows mngr's on-disk layout, which is not a published interface:

- a live agent is ``<mngr>/agents/<agent-id>/`` with its record in ``data.json`` (labels, name, type);
- a removed agent is ``<mngr>/preserved/<name>--<agent-id>/`` with ``manifest.json`` (``identity.labels``);
- either keeps one append-only ``events/<harness>/common_transcript/events.jsonl`` per harness, where every
  finished model response is one ``step`` from ``source: agent`` carrying its ``metrics``.
"""

import json
import os
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from usage.data_types import AgentKind, count_of, usd_of

LIVE_DIR: Final = "agents"
PRESERVED_DIR: Final = "preserved"
TRANSCRIPT_GLOB: Final = "events/*/common_transcript/events.jsonl"
# mngr's own logs sit beside the harness folders; they hold no steps.
_NOT_A_HARNESS: Final = frozenset({"logs", "services", "requests"})

CARETAKER_ROUTINE: Final = "caretaker"
# What a counted step's kept raw record holds of its open-ended ``extra`` and ``metrics``: the fields this reader knows.
# Anything else a harness puts there (which could be text) is left out of the store.
KEPT_STEP_EXTRA_KEYS: Final = (
    "message_id",
    "finish_reason",
    "harness_session_id",
    "is_sidechain",
    "is_copied_context",
)
KEPT_METRIC_KEYS: Final = (
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "cost_usd",
)
KEPT_METRIC_EXTRA_KEYS: Final = ("cache_creation_input_tokens",)


def mngr_dir() -> Path:
    """mngr's host folder: ``$MNGR_HOST_DIR``, else ``~/.mngr``."""
    return Path(os.environ.get("MNGR_HOST_DIR") or Path.home() / ".mngr")


class AgentDir(FrozenModel):
    """One agent's folder, live or preserved."""

    agent_id: str = Field(description="The mngr agent id")
    path: Path = Field(description="The folder")
    is_live: bool = Field(description="Whether it is under agents/ (else preserved/)")

    @property
    def record_path(self) -> Path:
        return self.path / ("data.json" if self.is_live else "manifest.json")

    def transcripts(self) -> list[Path]:
        return [
            path
            for path in sorted(self.path.glob(TRANSCRIPT_GLOB))
            if path.parent.parent.name not in _NOT_A_HARNESS
        ]


class AgentInfo(FrozenModel):
    """What the store keeps about one agent."""

    agent_id: str
    name: str | None
    display_name: str | None
    kind: AgentKind
    chat_id: str | None
    routine: str | None
    lead_agent: str | None
    account_id: str | None
    harness: str | None
    created_at: str | None
    removed_at: str | None
    source_path: str
    labels: dict[str, str]


def find_agent_dirs(root: Path) -> Iterator[AgentDir]:
    """Every live agent's folder, then every preserved one's."""
    live = root / LIVE_DIR
    if live.is_dir():
        for path in sorted(live.iterdir()):
            if path.name.startswith("agent-") and path.is_dir():
                yield AgentDir(agent_id=path.name, path=path, is_live=True)
    preserved = root / PRESERVED_DIR
    if preserved.is_dir():
        for path in sorted(preserved.iterdir()):
            _, separator, agent_id = path.name.rpartition("--")
            if separator and agent_id.startswith("agent-") and path.is_dir():
                yield AgentDir(agent_id=agent_id, path=path, is_live=False)


def classify(labels: Mapping[str, str], agent_type: str | None) -> AgentKind:
    """The page's bucket for an agent, from its labels alone."""
    routine = labels.get("routine")
    if routine:
        return (
            AgentKind.CARETAKER if routine == CARETAKER_ROUTINE else AgentKind.ROUTINE
        )
    if labels.get("lead_agent"):
        return AgentKind.HELPER
    if labels.get("chat_id") or labels.get("user_created") == "true":
        return AgentKind.CHAT if agent_type != "main" else AgentKind.OTHER
    return AgentKind.OTHER


def read_agent_info(agent: AgentDir) -> AgentInfo | None:
    """The agent's labels and kind from its record; None when the record is missing or unreadable."""
    try:
        record = json.loads(agent.record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    if agent.is_live:
        labels = record.get("labels")
        name, agent_type, created_at, removed_at = (
            record.get("name"),
            record.get("type"),
            record.get("create_time"),
            None,
        )
    else:
        identity = (
            record.get("identity") if isinstance(record.get("identity"), dict) else {}
        )
        labels = identity.get("labels")
        name, agent_type, created_at, removed_at = (
            identity.get("agent_name"),
            identity.get("agent_type"),
            None,
            record.get("preserved_at"),
        )
    clean = (
        {str(k): str(v) for k, v in labels.items()} if isinstance(labels, dict) else {}
    )
    kind = classify(clean, agent_type if isinstance(agent_type, str) else None)
    return AgentInfo(
        agent_id=agent.agent_id,
        name=name if isinstance(name, str) else None,
        display_name=clean.get("display_name")
        or (name if isinstance(name, str) else None),
        kind=kind,
        chat_id=clean.get("chat_id")
        or (agent.agent_id if kind == AgentKind.CHAT else None),
        routine=clean.get("routine"),
        lead_agent=clean.get("lead_agent"),
        account_id=clean.get("account"),
        harness=agent_type if isinstance(agent_type, str) else None,
        created_at=created_at if isinstance(created_at, str) else None,
        removed_at=removed_at if isinstance(removed_at, str) else None,
        source_path=str(agent.path),
        labels=clean,
    )


class StepUsage(FrozenModel):
    """One counted reply, normalized to the store's four token buckets."""

    source_key: str
    ts: str
    ts_estimated: bool
    sidechain: bool
    model: str | None
    input_uncached: int | None
    cache_read: int | None
    cache_write: int | None
    output: int | None
    cost_usd: Decimal | None
    raw_ref: str
    raw_json: str


def normalize_timestamp(raw: Any, observed_at: datetime) -> tuple[str, bool]:
    """An ISO UTC timestamp (``...Z``) and whether it was estimated from ``observed_at``."""
    parsed = _utc_datetime_of(raw)
    # A reply stamped in the future is clock skew: use when it was seen.
    if parsed is not None and parsed <= observed_at.astimezone(UTC):
        return _iso(parsed), False
    return _iso(observed_at), True


def _utc_datetime_of(raw: Any) -> datetime | None:
    """An ISO timestamp as a UTC datetime (a naive one is taken as UTC); None when it is not one a date can hold."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    # A time near the first or last day a datetime holds can fall outside it once moved to UTC.
    try:
        return (
            parsed.astimezone(UTC)
            if parsed.tzinfo is not None
            else parsed.replace(tzinfo=UTC)
        )
    except OverflowError:
        return None


def _iso(moment: datetime) -> str:
    return (
        moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _known_fields(record: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: record[key] for key in keys if key in record}


def step_usage(
    event: Mapping[str, Any], agent_id: str, path: Path, observed_at: datetime
) -> StepUsage | None:
    """The reply ``event`` counts as, or None when it is not a counted reply.

    Counted: ``type == "step"``, ``source == "agent"``, with ``metrics``, ``llm_call_count`` not 0, and not
    ``is_copied_context``. Keyed by ``extra.message_id`` (one API response), else the event id, so the
    same rule as the chat's own tally applies and a copy read twice counts once.
    """
    if event.get("type") != "step" or event.get("source") != "agent":
        return None
    metrics = event.get("metrics")
    if not isinstance(metrics, dict):
        return None
    if event.get("llm_call_count") == 0:
        return None
    raw_extra = event.get("extra")
    extra: dict[str, Any] = raw_extra if isinstance(raw_extra, dict) else {}
    if event.get("is_copied_context") is True or extra.get("is_copied_context") is True:
        return None
    event_id = event.get("event_id")
    key = extra.get("message_id") or event_id
    if not isinstance(key, str) or not key:
        return None
    raw_metrics_extra = metrics.get("extra")
    metrics_extra: dict[str, Any] = (
        raw_metrics_extra if isinstance(raw_metrics_extra, dict) else {}
    )
    prompt = count_of(metrics.get("prompt_tokens"))
    cached = count_of(metrics.get("cached_tokens"))
    cache_write = count_of(metrics_extra.get("cache_creation_input_tokens"))
    output = count_of(metrics.get("completion_tokens"))
    if prompt is None:
        input_uncached = None
    else:
        input_uncached = max(0, prompt - (cached or 0) - (cache_write or 0))
    is_reported = prompt is not None or output is not None
    ts, ts_estimated = normalize_timestamp(event.get("timestamp"), observed_at)
    raw = {
        "event_id": event_id,
        "timestamp": event.get("timestamp"),
        "model_name": event.get("model_name"),
        "llm_call_count": event.get("llm_call_count"),
        "metrics": {
            **_known_fields(metrics, KEPT_METRIC_KEYS),
            "extra": _known_fields(metrics_extra, KEPT_METRIC_EXTRA_KEYS),
        },
        "extra": _known_fields(extra, KEPT_STEP_EXTRA_KEYS),
    }
    return StepUsage(
        source_key=f"{agent_id}:{key}",
        ts=ts,
        ts_estimated=ts_estimated,
        sidechain=extra.get("is_sidechain") is True,
        model=event.get("model_name")
        if isinstance(event.get("model_name"), str)
        else None,
        input_uncached=input_uncached if is_reported else None,
        cache_read=(cached or 0) if is_reported else None,
        cache_write=(cache_write or 0) if is_reported else None,
        output=output if is_reported else None,
        cost_usd=usd_of(metrics.get("cost_usd")),
        raw_ref=json.dumps({"path": str(path), "event_id": event_id}),
        raw_json=json.dumps(raw, separators=(",", ":")),
    )

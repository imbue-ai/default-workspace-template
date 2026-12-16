"""Reading ai_integration's call log: one JSON line per model call from code, a file per UTC day."""

import json
import os
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from usage.agents import normalize_timestamp
from usage.data_types import count_of, usd_of

CALL_LOG_GLOB: Final = "*.jsonl"
DEFAULT_CALL_LOG_DIR: Final = "data/.state/ai_calls"
# The fields of a call-log line (ai_integration's ``CallLogLine`` and ``TruncatedCallLogLine``), which are all a stored
# row keeps of it: a field a later writer adds is left out until this reader knows it.
CALL_LOG_FIELDS: Final = (
    "v",
    "call_id",
    "started_at",
    "ended_at",
    "caller",
    "account_id",
    "provider",
    "billing",
    "model",
    "kind",
    "outcome",
    "usage",
    "cost_usd",
    "error_class",
    "pid",
    "truncated",
)


def call_log_dir() -> Path:
    """Where ai_integration writes the call log: ``$AI_CALL_LOG_DIR``, else ``data/.state/ai_calls``."""
    return Path(os.environ.get("AI_CALL_LOG_DIR") or DEFAULT_CALL_LOG_DIR)


class CallUsage(FrozenModel):
    """One call from code as the store keeps it."""

    call_id: str
    caller: str | None
    account_id: str | None
    billing: str | None
    model: str | None
    outcome: str | None
    ts: str
    ts_estimated: bool
    input_uncached: int | None
    cache_read: int | None
    cache_write: int | None
    output: int | None
    cost_usd: Decimal | None
    raw_ref: str = Field(description="Where the line is: the day file and the call id")
    raw_json: str = Field(description="The logged line's known fields, as written")


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def call_usage(
    record: Mapping[str, Any], path: Path, observed_at: datetime
) -> CallUsage | None:
    """The call a log line records, or None when the line is not a call record."""
    call_id = _text(record.get("call_id"))
    if call_id is None:
        return None
    usage = record.get("usage") if isinstance(record.get("usage"), dict) else None
    ts, ts_estimated = normalize_timestamp(record.get("started_at"), observed_at)
    return CallUsage(
        call_id=call_id,
        caller=_text(record.get("caller")),
        account_id=_text(record.get("account_id")),
        billing=_text(record.get("billing")),
        model=_text(record.get("model")),
        outcome=_text(record.get("outcome")),
        ts=ts,
        ts_estimated=ts_estimated,
        input_uncached=count_of(usage.get("input_uncached")) if usage else None,
        cache_read=count_of(usage.get("cache_read")) if usage else None,
        cache_write=count_of(usage.get("cache_write")) if usage else None,
        output=count_of(usage.get("output")) if usage else None,
        cost_usd=usd_of(record.get("cost_usd")),
        raw_ref=json.dumps({"path": str(path), "call_id": call_id}),
        raw_json=json.dumps(
            {field: record[field] for field in CALL_LOG_FIELDS if field in record},
            separators=(",", ":"),
        ),
    )

"""The call log: one JSON line per model call from code, under ``data/.state/ai_calls/``.

Each call through ``complete()`` or ``run_task()`` appends one line to the file of its UTC day,
whether it succeeded, failed or timed out. A line holds metadata only, never prompt or answer text.
The writer keeps the log's size in hand itself: the call that starts a new day's file deletes the day
files older than ``CALL_LOG_RETENTION_DAYS``. The workspace's Usage app reads these files; nothing else
depends on their layout.
"""

import logging
import os
import re
import sys
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import auto
from pathlib import Path
from typing import Annotated, Final

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from pydantic import Field, PlainSerializer

from ai_integration.data_types import AIBilling, AIResult, AIUsage
from ai_integration.errors import ProviderTimeoutError

CALL_LOG_DIR_ENV: Final = "AI_CALL_LOG_DIR"
DEFAULT_CALL_LOG_DIR: Final = "/home/user/workspace/data/.state/ai_calls"
CALLER_ENV: Final = "AI_CALLER"
SUPERVISOR_PROGRAM_ENV: Final = "SUPERVISOR_PROCESS_NAME"
CALL_LOG_VERSION: Final = 1
# A line goes out in one write() to a file opened O_APPEND. The assumption is that, on a local Linux filesystem, such
# writes from several processes land whole, one after another, never interleaved (PIPE_BUF's guarantee is for pipes,
# not regular files); a line is kept under this size so it is never split into several writes.
MAX_LINE_BYTES: Final = 4000
# A day file older than this is deleted when the next day's file is started.
CALL_LOG_RETENTION_DAYS: Final = 400
_DAY_FILE_NAME: Final = re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")
_MAX_FIELD_CHARS: Final = 200

_logger = logging.getLogger(__name__)


class CallKind(LowerCaseStrEnum):
    """Which entry point made a call. The value is the line's ``kind``, part of the log's format."""

    COMPLETE = auto()
    TASK = auto()


class CallOutcome(LowerCaseStrEnum):
    """How a call ended. The value is the line's ``outcome``, part of the log's format."""

    OK = auto()
    ERROR = auto()
    TIMEOUT = auto()


class CallLogUsage(FrozenModel):
    """A call's tokens in the Usage store's four buckets."""

    input_uncached: int = Field(
        description="Input tokens, excluding cache reads and writes"
    )
    cache_read: int = Field(description="Input tokens read from the prompt cache")
    cache_write: int = Field(description="Input tokens written to the prompt cache")
    output: int = Field(description="Output tokens")


# An amount of US dollars: a Decimal in the code and a JSON number in the line, which is what the Usage app reads.
LoggedUsd = Annotated[
    Decimal, PlainSerializer(float, return_type=float, when_used="json")
]


class CallLogLine(FrozenModel):
    """One line of the call log, as written."""

    v: int = Field(description="The line format's version")
    call_id: str = Field(description="A new id per call")
    started_at: str = Field(description="When the call started (UTC ISO, milliseconds)")
    ended_at: str = Field(description="When it ended")
    caller: str | None = Field(description="Who made it")
    account_id: str | None = Field(description="The account it ran on, once known")
    provider: str | None = Field(description="That account's kind, once known")
    billing: AIBilling | None = Field(description="How it is paid for, once known")
    model: str | None = Field(description="The model that ran, else the one asked for")
    kind: CallKind = Field(description="complete or task")
    outcome: CallOutcome = Field(description="ok, error or timeout")
    usage: CallLogUsage | None = Field(
        description="Its tokens; None when the CLI reported none"
    )
    cost_usd: LoggedUsd | None = Field(
        description="Dollars charged, for API-key billing only"
    )
    error_class: str | None = Field(
        description="The exception's class name when it failed"
    )
    pid: int = Field(description="The process that made the call")


class TruncatedCallLogLine(FrozenModel):
    """What is written instead of a line that would not fit in one write."""

    v: int = Field(description="The line format's version")
    call_id: str = Field(description="A new id per call")
    started_at: str = Field(description="When the call started")
    ended_at: str = Field(description="When it ended")
    kind: CallKind = Field(description="complete or task")
    outcome: CallOutcome = Field(description="ok, error or timeout")
    truncated: bool = Field(description="Always true: the other fields were left out")


def call_log_dir() -> Path:
    """Where the call log's daily files live: ``$AI_CALL_LOG_DIR`` when set, else the workspace's ``data/.state/ai_calls``."""
    return Path(os.environ.get(CALL_LOG_DIR_ENV) or DEFAULT_CALL_LOG_DIR)


def resolve_caller(
    explicit: str | None,
    environ: Mapping[str, str] | None = None,
    argv: Sequence[str] | None = None,
) -> str | None:
    """Who made a call: ``caller=``, else ``$AI_CALLER``, else the script's path, else the supervisord program; None when none is known.

    The script comes before the program because every process a supervised program starts inherits the program's
    name, the workspace's terminals included: a script run from a terminal is named by its own path, and an app's own
    entry point by its path under the app's folder or venv. The program is left for a run with no script (``python
    -c``).
    """
    env = os.environ if environ is None else environ
    args = sys.argv if argv is None else argv
    script = args[0] if args else ""
    script_caller = (
        f"script:{os.path.abspath(script)}" if script and script != "-c" else None
    )
    return next(
        (
            candidate
            for candidate in (
                explicit,
                env.get(CALLER_ENV),
                script_caller,
                env.get(SUPERVISOR_PROGRAM_ENV),
            )
            if candidate
        ),
        None,
    )


def normalized_usage(usage: AIUsage | None) -> CallLogUsage | None:
    """The call's tokens in the Usage store's four buckets; None when the CLI reported none."""
    if usage is None:
        return None
    return CallLogUsage(
        input_uncached=usage.input_tokens,
        cache_read=usage.cache_read_tokens,
        cache_write=usage.cache_write_tokens,
        output=usage.output_tokens,
    )


class CallLogWriteError(Exception):
    """A line could not be appended whole to the call log."""


class CallRecord(MutableModel):
    """One call while it runs: what the call log will say about it, filled in as it learns its account and result."""

    call_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        frozen=True,
        description="A new id per call",
    )
    started_at: str = Field(
        default_factory=lambda: _now(), frozen=True, description="When the call started"
    )
    kind: CallKind = Field(frozen=True, description="Which entry point made the call")
    caller: str | None = Field(frozen=True, description="Who made the call")
    model: str | None = Field(frozen=True, description="The model asked for, if any")
    account_id: str | None = Field(
        default=None, description="The account the call resolved to"
    )
    provider: str | None = Field(default=None, description="That account's kind")
    billing: AIBilling | None = Field(
        default=None, description="How a call on it is paid for"
    )
    result: AIResult | None = Field(
        default=None, description="The answer, once the call succeeded"
    )


def outcome_of(error: BaseException | None) -> CallOutcome:
    """How a call that ended with ``error`` (None for success) is logged."""
    if error is None:
        return CallOutcome.OK
    if isinstance(error, (ProviderTimeoutError, TimeoutError)):
        return CallOutcome.TIMEOUT
    return CallOutcome.ERROR


def call_log_line(record: CallRecord, error: BaseException | None) -> bytes:
    """The line the call log keeps for ``record``, ended now with ``error`` (None for success), newline included."""
    result = record.result
    outcome = outcome_of(error)
    ended_at = _now()
    full = CallLogLine(
        v=CALL_LOG_VERSION,
        call_id=record.call_id,
        started_at=record.started_at,
        ended_at=ended_at,
        caller=_clip(record.caller),
        account_id=_clip(result.account_id if result else record.account_id),
        provider=str(result.provider) if result else record.provider,
        billing=result.billing if result else record.billing,
        model=_clip(result.model if result and result.model else record.model),
        kind=record.kind,
        outcome=outcome,
        usage=normalized_usage(result.usage) if result else None,
        cost_usd=Decimal(str(result.cost_usd))
        if result and result.cost_usd is not None
        else None,
        error_class=type(error).__name__ if error is not None else None,
        pid=os.getpid(),
    )
    line = (full.model_dump_json() + "\n").encode("utf-8")
    if len(line) <= MAX_LINE_BYTES:
        return line
    # Unreachable with clipped fields; kept so a future field can never produce a torn line.
    truncated = TruncatedCallLogLine(
        v=CALL_LOG_VERSION,
        call_id=record.call_id,
        started_at=record.started_at,
        ended_at=ended_at,
        kind=record.kind,
        outcome=outcome,
        truncated=True,
    )
    return (truncated.model_dump_json() + "\n").encode("utf-8")


def append_line(
    line: bytes, *, log_dir: Path | None = None, day: str | None = None
) -> Path:
    """Append one line to the day's file in a single ``write()`` on an ``O_APPEND`` descriptor.

    The write that starts a day's file also deletes the day files past ``CALL_LOG_RETENTION_DAYS``; a failure to delete
    them is logged at debug level and does not fail the write.
    """
    directory = log_dir or call_log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    today = day or datetime.now(UTC).strftime("%Y-%m-%d")
    path = directory / f"{today}.jsonl"
    is_new_day = not path.exists()
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        # A write cut short (a full disk) leaves a line with no newline; the next line starts with one, so it is not
        # glued onto that one. A reader skips the blank line a race between two writers here can leave.
        payload = (b"\n" + line) if _ends_mid_line(fd) else line
        written = os.write(fd, payload)
    finally:
        os.close(fd)
    if written != len(payload):
        raise CallLogWriteError(
            f"short write to the call log: {written} of {len(payload)} bytes"
        )
    if is_new_day:
        delete_expired_day_files(directory, date.fromisoformat(today))
    return path


def _ends_mid_line(fd: int) -> bool:
    """Whether the file open on ``fd`` is not empty and does not end with a newline."""
    size = os.fstat(fd).st_size
    return size > 0 and os.pread(fd, 1, size - 1) != b"\n"


def delete_expired_day_files(directory: Path, today: date) -> None:
    """Delete the day files in ``directory`` more than ``CALL_LOG_RETENTION_DAYS`` before ``today``; other files stay."""
    cutoff = (today - timedelta(days=CALL_LOG_RETENTION_DAYS)).isoformat()
    try:
        expired = [
            path
            for path in directory.iterdir()
            if _DAY_FILE_NAME.match(path.name) and path.stem < cutoff
        ]
    except OSError as exc:
        _logger.debug(
            "could not list the call log to delete old days (%s: %s)",
            type(exc).__name__,
            exc,
        )
        return
    for path in expired:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            _logger.debug(
                "could not delete an old call log day %s (%s: %s)",
                path,
                type(exc).__name__,
                exc,
            )


class CallLogWriter(MutableModel):
    """Writes call records to the call log; a failure to write is warned about once per writer and never raised."""

    is_failure_reported: bool = Field(
        default=False, description="Whether this writer has warned that it cannot log"
    )

    def write(self, record: CallRecord, error: BaseException | None) -> None:
        """Log the call that ended with ``error`` (None for success)."""
        try:
            append_line(call_log_line(record, error))
        except Exception as exc:  # noqa: BLE001 -- logging must never break the call it logs.
            if not self.is_failure_reported:
                self.is_failure_reported = True
                _logger.warning(
                    "could not write the call log (%s: %s); calls still run",
                    type(exc).__name__,
                    exc,
                )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _clip(value: str | None) -> str | None:
    if value is None:
        return None
    return (
        value if len(value) <= _MAX_FIELD_CHARS else value[: _MAX_FIELD_CHARS - 1] + "…"
    )

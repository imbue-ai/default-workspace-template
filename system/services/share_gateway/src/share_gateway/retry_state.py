"""Backoff for bringing the share stack up, and the status file that reports it.

Starting the stack needs the connector twice (the certificate, then the relay
assignment), and either can fail: the connector is briefly down, a CA is
slow, the share is being throttled. Retrying every watch tick (10 seconds)
would hammer the connector and, through it, the certificate authorities, so
failures are spaced out on a fixed schedule -- tight at first for the
transient cases, capped at 15 minutes -- and a refusal the connector marks as
permanent halts retries until the share materials change (a re-share). A relay
token the connector no longer recognizes is not such a refusal: it is retried
on the schedule for as long as it lasts, so an answer given in error heals by
itself within 15 minutes.

A stack that comes up and goes down again is one more failure on the same
schedule, which starts over only once a stack has stayed up for a while, and
the schedule outlives the runner: each attempt is recorded in
``data/.state/share_gateway/start_attempts.json`` before the connector is asked
for anything, so a runner that dies and is restarted takes the schedule up
where the last one left it rather than asking the connector again on every
restart.

Every outcome is written to ``data/.state/share_gateway/status.json`` so the
Imbue Studio desktop client can tell the owner why a share is not live yet instead
of showing a spinner forever.
"""

import json
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

from share_grants.json_values import is_json_object

from share_gateway.log import log as _log

# Seconds between consecutive failed attempts; the last value repeats. A
# connector ``Retry-After`` longer than the scheduled delay wins.
RETRY_DELAYS_SECONDS = (15, 30, 60, 120, 480, 900)

_MAX_STATUS_ERROR_CHARS = 500

STATUS_UP = "up"
STATUS_RETRYING = "retrying"
STATUS_HALTED = "halted"


class ShareStackStartError(RuntimeError):
    """One failed attempt to bring the share stack up, with how it should be retried.

    ``is_support_needed`` marks a failure only Imbue can clear, which the
    desktop tells the owner to report.
    """

    def __init__(
        self, message: str, is_retryable: bool, retry_after_seconds: int | None, is_support_needed: bool = False
    ) -> None:
        super().__init__(message)
        self.is_retryable = is_retryable
        self.retry_after_seconds = retry_after_seconds
        self.is_support_needed = is_support_needed


def delay_for_failed_attempt(failed_attempt_count: int, retry_after_seconds: int | None) -> int:
    """Seconds to wait after the N-th consecutive failure (N >= 1), honoring a longer Retry-After."""
    scheduled = RETRY_DELAYS_SECONDS[min(failed_attempt_count, len(RETRY_DELAYS_SECONDS)) - 1]
    if retry_after_seconds is not None and retry_after_seconds > scheduled:
        return retry_after_seconds
    return scheduled


class ProvisioningRetryState:
    """Consecutive-failure bookkeeping for one share's stack bring-up."""

    def __init__(self) -> None:
        self.failed_attempt_count = 0
        self.last_error = ""
        # Monotonic time before which no attempt is made; None means "now".
        self.next_attempt_at: float | None = None
        self.is_halted = False

    def is_attempt_due(self, now: float) -> bool:
        if self.is_halted:
            return False
        return self.next_attempt_at is None or now >= self.next_attempt_at

    def record_failure(self, error: ShareStackStartError, now: float) -> int | None:
        """Note a failed attempt; returns the delay until the next one, or None when halted."""
        self.failed_attempt_count += 1
        self.last_error = str(error)
        if not error.is_retryable:
            self.is_halted = True
            self.next_attempt_at = None
            return None
        delay = delay_for_failed_attempt(self.failed_attempt_count, error.retry_after_seconds)
        self.next_attempt_at = now + delay
        return delay

    def resume(self, failed_attempt_count: int, seconds_since_last_attempt: float, now: float) -> int:
        """Take up the schedule an earlier runner left after ``failed_attempt_count`` attempts, the last of them
        ``seconds_since_last_attempt`` ago; returns the seconds still to wait before the next one.

        A last attempt stamped in the future (the clock was set back) is read as made just now, so the wait is
        never longer than the schedule's own delay.
        """
        self.failed_attempt_count = failed_attempt_count
        delay = delay_for_failed_attempt(failed_attempt_count, None)
        remaining = max(0, delay - max(0, int(seconds_since_last_attempt)))
        self.next_attempt_at = now + remaining
        return remaining

    def reset(self) -> None:
        """Forget every failure: the stack stayed up, or the share materials changed."""
        self.failed_attempt_count = 0
        self.last_error = ""
        self.next_attempt_at = None
        self.is_halted = False


def _write_json_atomically(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(payload))
    tmp_path.replace(path)


class StartAttempts:
    """The attempts made to bring one share's stack up since it last stayed up, as recorded on disk."""

    def __init__(self, materials_digest: str, attempt_count: int, attempted_at: datetime) -> None:
        # Which share the attempts were for (``materials.share_materials_digest``); another share starts over.
        self.materials_digest = materials_digest
        self.attempt_count = attempt_count
        self.attempted_at = attempted_at

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, StartAttempts):
            return NotImplemented
        return vars(self) == vars(other)


def write_start_attempts(path: Path, attempts: StartAttempts) -> None:
    """Atomically record an attempt that is about to be made; raises OSError when the disk refuses."""
    _write_json_atomically(
        path,
        {
            "materials_digest": attempts.materials_digest,
            "attempt_count": attempts.attempt_count,
            "attempted_at": attempts.attempted_at.isoformat(),
        },
    )


def read_start_attempts(path: Path) -> StartAttempts | None:
    """The recorded attempts; None when there is no record, or (logged) when what is there cannot be read as one."""
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        _log(f"Could not read the start attempts record at {path}: {exc}")
        return None
    attempts = _parse_start_attempts(raw)
    if attempts is None:
        _log(f"The start attempts record at {path} does not have a record's shape; ignoring it")
    return attempts


def _parse_start_attempts(raw: object) -> StartAttempts | None:
    if not is_json_object(raw):
        return None
    materials_digest = raw.get("materials_digest")
    attempt_count = raw.get("attempt_count")
    attempted_at_text = raw.get("attempted_at")
    if not isinstance(materials_digest, str) or not isinstance(attempted_at_text, str):
        return None
    if not isinstance(attempt_count, int) or isinstance(attempt_count, bool) or attempt_count < 1:
        return None
    try:
        attempted_at = datetime.fromisoformat(attempted_at_text)
    except ValueError:
        return None
    if attempted_at.tzinfo is None:
        return None
    return StartAttempts(materials_digest=materials_digest, attempt_count=attempt_count, attempted_at=attempted_at)


def remove_start_attempts(path: Path) -> None:
    path.unlink(missing_ok=True)


def write_gateway_status(
    path: Path,
    state: str,
    workspace_domain: str,
    failed_attempt_count: int,
    last_error: str,
    is_support_needed: bool,
    # Seconds until the next attempt; None when up or halted.
    next_retry_in_seconds: int | None,
    now: datetime,
) -> None:
    """Atomically write the status document the Imbue Studio desktop client reads."""
    next_retry_at = now + timedelta(seconds=next_retry_in_seconds) if next_retry_in_seconds is not None else None
    payload = {
        "state": state,
        "workspace_domain": workspace_domain,
        "failed_attempt_count": failed_attempt_count,
        "last_error": last_error[:_MAX_STATUS_ERROR_CHARS],
        "is_support_needed": is_support_needed,
        "next_retry_at": next_retry_at.isoformat() if next_retry_at is not None else None,
        "updated_at": now.isoformat(),
    }
    _write_json_atomically(path, payload)


def remove_gateway_status(path: Path) -> None:
    path.unlink(missing_ok=True)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)

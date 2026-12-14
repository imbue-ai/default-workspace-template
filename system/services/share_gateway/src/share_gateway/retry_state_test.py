import json
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest

from share_gateway.retry_state import ProvisioningRetryState
from share_gateway.retry_state import RETRY_DELAYS_SECONDS
from share_gateway.retry_state import STATUS_RETRYING
from share_gateway.retry_state import ShareStackStartError
from share_gateway.retry_state import StartAttempts
from share_gateway.retry_state import delay_for_failed_attempt
from share_gateway.retry_state import read_start_attempts
from share_gateway.retry_state import remove_gateway_status
from share_gateway.retry_state import remove_start_attempts
from share_gateway.retry_state import write_gateway_status
from share_gateway.retry_state import write_start_attempts


def _retryable(retry_after_seconds: int | None = None) -> ShareStackStartError:
    return ShareStackStartError("connector unreachable", is_retryable=True, retry_after_seconds=retry_after_seconds)


def test_delay_schedule_walks_the_table_then_holds_at_the_cap() -> None:
    delays = [delay_for_failed_attempt(count, None) for count in range(1, len(RETRY_DELAYS_SECONDS) + 3)]
    assert delays == [15, 30, 60, 120, 480, 900, 900, 900]


def test_connector_retry_after_wins_only_when_longer_than_the_schedule() -> None:
    assert delay_for_failed_attempt(1, 600) == 600
    assert delay_for_failed_attempt(6, 60) == 900


def test_failures_space_attempts_out_and_success_resets() -> None:
    state = ProvisioningRetryState()
    assert state.is_attempt_due(now=100.0) is True

    assert state.record_failure(_retryable(), now=100.0) == 15
    assert state.is_attempt_due(now=110.0) is False
    assert state.is_attempt_due(now=115.0) is True

    assert state.record_failure(_retryable(), now=115.0) == 30
    assert state.failed_attempt_count == 2
    assert state.is_attempt_due(now=144.0) is False
    assert state.is_attempt_due(now=145.0) is True

    state.reset()
    assert state.failed_attempt_count == 0
    assert state.is_attempt_due(now=145.0) is True


def test_a_retryable_failure_that_never_clears_is_retried_at_the_cap_and_never_halts() -> None:
    state = ProvisioningRetryState()
    unrecognized = ShareStackStartError(
        "the connector no longer recognizes this share's relay token", is_retryable=True, retry_after_seconds=None
    )
    now = 0.0
    delays: list[int] = []

    # A share that is gone for good: far more attempts than the table has delays.
    for _ in range(500):
        assert state.is_attempt_due(now) is True
        delay = state.record_failure(unrecognized, now)
        assert delay is not None
        delays.append(delay)
        now += delay

    assert state.is_halted is False
    assert delays[: len(RETRY_DELAYS_SECONDS)] == list(RETRY_DELAYS_SECONDS)
    assert set(delays[len(RETRY_DELAYS_SECONDS) :]) == {RETRY_DELAYS_SECONDS[-1]}
    # One request every fifteen minutes, and the share comes back at once when its materials change.
    assert RETRY_DELAYS_SECONDS[-1] == 15 * 60
    state.reset()
    assert state.is_attempt_due(now) is True


def test_permanent_refusal_halts_retries_until_reset() -> None:
    state = ProvisioningRetryState()
    refusal = ShareStackStartError("connector refused the CSR (400)", is_retryable=False, retry_after_seconds=None)

    assert state.record_failure(refusal, now=5.0) is None

    assert state.is_halted is True
    assert state.is_attempt_due(now=10_000.0) is False
    assert state.last_error == "connector refused the CSR (400)"
    state.reset()
    assert state.is_halted is False
    assert state.is_attempt_due(now=10_000.0) is True


def test_status_file_reports_the_next_retry_and_truncates_the_error(tmp_path: Path) -> None:
    status_path = tmp_path / "state" / "status.json"
    now = datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc)

    write_gateway_status(
        status_path,
        state=STATUS_RETRYING,
        workspace_domain="abc.def.us1.example.com",
        failed_attempt_count=3,
        last_error="x" * 900,
        is_support_needed=True,
        next_retry_in_seconds=60,
        now=now,
    )

    payload = json.loads(status_path.read_text())
    assert payload["state"] == "retrying"
    assert payload["workspace_domain"] == "abc.def.us1.example.com"
    assert payload["failed_attempt_count"] == 3
    assert len(payload["last_error"]) == 500
    assert payload["is_support_needed"] is True
    assert payload["next_retry_at"] == "2026-09-13T12:01:00+00:00"
    assert payload["updated_at"] == "2026-09-13T12:00:00+00:00"
    assert not status_path.with_name("status.json.tmp").exists()

    remove_gateway_status(status_path)
    assert not status_path.exists()
    remove_gateway_status(status_path)


def test_a_resumed_schedule_waits_out_what_is_left_of_the_delay_the_last_attempt_earned() -> None:
    state = ProvisioningRetryState()

    assert state.resume(failed_attempt_count=2, seconds_since_last_attempt=10.0, now=1000.0) == 20
    assert state.failed_attempt_count == 2
    assert state.is_attempt_due(now=1019.0) is False
    assert state.is_attempt_due(now=1020.0) is True
    # The attempt after a resumed one is delayed as the third failure in a row.
    assert state.record_failure(_retryable(), now=1020.0) == 60


def test_a_resumed_schedule_whose_delay_has_passed_is_due_at_once() -> None:
    state = ProvisioningRetryState()

    assert state.resume(failed_attempt_count=1, seconds_since_last_attempt=3600.0, now=1000.0) == 0
    assert state.is_attempt_due(now=1000.0) is True


def test_a_last_attempt_stamped_in_the_future_waits_no_longer_than_the_schedules_own_delay() -> None:
    state = ProvisioningRetryState()

    assert state.resume(failed_attempt_count=6, seconds_since_last_attempt=-86400.0, now=1000.0) == 900


def test_recorded_start_attempts_round_trip_and_are_gone_once_removed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    attempts_path = tmp_path / "state" / "start_attempts.json"
    attempts = StartAttempts(
        materials_digest="d" * 64,
        attempt_count=3,
        attempted_at=datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc),
    )

    assert read_start_attempts(attempts_path) is None
    assert capsys.readouterr().err == ""
    write_start_attempts(attempts_path, attempts)
    assert read_start_attempts(attempts_path) == attempts
    assert not attempts_path.with_name("start_attempts.json.tmp").exists()

    remove_start_attempts(attempts_path)
    assert read_start_attempts(attempts_path) is None
    remove_start_attempts(attempts_path)


@pytest.mark.parametrize(
    "stored_text",
    [
        "not json",
        "[]",
        json.dumps({"materials_digest": "d", "attempt_count": 0, "attempted_at": "2026-12-12T09:30:00+00:00"}),
        json.dumps({"materials_digest": "d", "attempt_count": True, "attempted_at": "2026-12-12T09:30:00+00:00"}),
        json.dumps({"materials_digest": "d", "attempt_count": 2, "attempted_at": "yesterday"}),
        json.dumps({"materials_digest": "d", "attempt_count": 2, "attempted_at": "2026-12-12T09:30:00"}),
        json.dumps({"attempt_count": 2, "attempted_at": "2026-12-12T09:30:00+00:00"}),
    ],
)
def test_a_start_attempts_record_that_is_not_one_reads_as_none_and_is_logged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], stored_text: str
) -> None:
    attempts_path = tmp_path / "start_attempts.json"
    attempts_path.write_text(stored_text)

    assert read_start_attempts(attempts_path) is None
    assert f"start attempts record at {attempts_path}" in capsys.readouterr().err

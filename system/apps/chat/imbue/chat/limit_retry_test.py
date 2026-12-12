import threading
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

from imbue.chat.limit_retry import ArmedLimitRetry
from imbue.chat.limit_retry import LIMIT_RETRY_FILENAME
from imbue.chat.limit_retry import LimitRetryScheduler
from imbue.chat.primitives import ChatId
from imbue.mngr.utils.polling import wait_for

_CHAT_ID = ChatId("agent-limited")


class _Runs:
    """What a scheduler ran and disarmed, in order; each run waits for ``release`` when one is given."""

    def __init__(self, release: threading.Event | None = None) -> None:
        self.ran: list[tuple[ChatId, ArmedLimitRetry]] = []
        self.disarmed: list[ChatId] = []
        self._release = release

    def run(self, chat_id: ChatId, retry: ArmedLimitRetry) -> None:
        self.ran.append((chat_id, retry))
        if self._release is not None:
            self._release.wait(timeout=10.0)

    def scheduler(self, root: Path) -> LimitRetryScheduler:
        return LimitRetryScheduler.build(chat_files_root=root, run_retry=self.run, on_disarmed=self.disarmed.append)


def _retry(resets_in: timedelta, failed_event_id: str = "failure-1") -> ArmedLimitRetry:
    return ArmedLimitRetry(
        agent_id="agent-limited", failed_event_id=failed_event_id, resets_at=datetime.now(timezone.utc) + resets_in
    )


def test_a_retry_armed_before_a_restart_runs_once_its_reset_has_passed_and_is_then_disarmed(tmp_path: Path) -> None:
    retry = _retry(-timedelta(minutes=5))
    _Runs().scheduler(tmp_path).arm(_CHAT_ID, retry)
    runs = _Runs()
    scheduler = runs.scheduler(tmp_path)
    scheduler.start()
    try:
        wait_for(lambda: runs.disarmed == [_CHAT_ID], timeout=10.0, error_message="the due retry was never disarmed")
    finally:
        scheduler.stop()
    assert runs.ran == [(_CHAT_ID, retry)]
    assert scheduler.armed_retry(_CHAT_ID) is None
    assert not (tmp_path / _CHAT_ID / LIMIT_RETRY_FILENAME).exists()


def test_a_retry_stays_armed_while_it_runs(tmp_path: Path) -> None:
    release = threading.Event()
    runs = _Runs(release)
    scheduler = runs.scheduler(tmp_path)
    retry = _retry(-timedelta(minutes=5))
    scheduler.start()
    try:
        scheduler.arm(_CHAT_ID, retry)
        wait_for(lambda: len(runs.ran) == 1, timeout=10.0, error_message="the due retry never ran")
        assert scheduler.armed_retry(_CHAT_ID) == retry
        release.set()
        wait_for(lambda: runs.disarmed == [_CHAT_ID], timeout=10.0, error_message="the retry was never disarmed")
    finally:
        release.set()
        scheduler.stop()
    assert runs.ran == [(_CHAT_ID, retry)]


def test_a_retry_armed_again_while_the_last_one_runs_is_kept_and_runs_in_turn(tmp_path: Path) -> None:
    release = threading.Event()
    runs = _Runs(release)
    scheduler = runs.scheduler(tmp_path)
    first = _retry(-timedelta(minutes=5))
    second = _retry(-timedelta(minutes=1), failed_event_id="failure-2")
    scheduler.start()
    try:
        scheduler.arm(_CHAT_ID, first)
        wait_for(lambda: len(runs.ran) == 1, timeout=10.0, error_message="the first retry never ran")
        scheduler.arm(_CHAT_ID, second)
        release.set()
        wait_for(
            lambda: runs.disarmed == [_CHAT_ID], timeout=10.0, error_message="the second retry was never disarmed"
        )
    finally:
        release.set()
        scheduler.stop()
    assert runs.ran == [(_CHAT_ID, first), (_CHAT_ID, second)]


def test_a_retry_still_to_come_is_not_run_and_can_be_called_off(tmp_path: Path) -> None:
    runs = _Runs()
    scheduler = runs.scheduler(tmp_path)
    scheduler.start()
    try:
        scheduler.arm(_CHAT_ID, _retry(timedelta(hours=1)))
        assert (tmp_path / _CHAT_ID / LIMIT_RETRY_FILENAME).exists()
        assert scheduler.disarm(_CHAT_ID)
    finally:
        scheduler.stop()
    assert runs.ran == []
    assert scheduler.armed_retry(_CHAT_ID) is None
    assert not (tmp_path / _CHAT_ID / LIMIT_RETRY_FILENAME).exists()

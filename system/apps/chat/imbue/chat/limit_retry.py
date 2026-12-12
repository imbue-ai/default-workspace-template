"""A chat's retry of the messages its plan's usage limit refused, armed from the failure's card to run once the limit
resets.

The retry is kept as one small file in the chat's own folder (``chat_setting_files.py``), so it survives a restart of
the chat app, and the scheduler here wakes when the earliest armed retry falls due. What a retry sends, and whether it
still should, is the manager's to decide when it falls due (``AgentManager._run_limit_retry``): the scheduler only
keeps the time.
"""

import threading
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Final

from pydantic import Field

from imbue.chat.chat_setting_files import read_chat_setting_file
from imbue.chat.chat_setting_files import remove_chat_setting_file
from imbue.chat.chat_setting_files import write_chat_setting_file
from imbue.chat.errors import ChatAppError
from imbue.chat.primitives import ChatId
from imbue.concurrency_group.thread_utils import ObservableThread
from imbue.imbue_common.frozen_model import FrozenModel

LIMIT_RETRY_FILENAME: Final[str] = "limit_retry.json"
# How long after the reset time the provider names the retry runs: the provider's clock and the workspace's can
# disagree a little, and a message that lands before the reset is refused again.
LIMIT_RETRY_MARGIN: Final[timedelta] = timedelta(seconds=60)
# The longest the scheduler sleeps between looks, so a clock that jumps (a laptop waking) is noticed.
_MAX_WAIT_SECONDS: Final[float] = 300.0
_STOP_JOIN_TIMEOUT_SECONDS: Final[float] = 5.0


class LimitRetryRefusedError(ChatAppError, ValueError):
    """A retry that cannot be armed: the failure is not one a retry can answer, or the chat has moved on from it."""


class ArmedLimitRetry(FrozenModel):
    """A retry the user armed on a usage-limit failure: which failure, of which agent, and when its limit resets."""

    agent_id: str = Field(description="The agent the failure is from; the retry is dropped once the chat leaves it")
    failed_event_id: str = Field(description="The usage-limit failure the retry was armed on")
    resets_at: datetime = Field(description="When the limit resets, as the harness recorded it (UTC)")

    @property
    def due_at(self) -> datetime:
        return self.resets_at + LIMIT_RETRY_MARGIN


def read_limit_retry(chat_dir: Path) -> ArmedLimitRetry | None:
    """The chat's armed retry; None for a chat with none, or an unreadable file (warned about)."""
    return read_chat_setting_file(chat_dir, LIMIT_RETRY_FILENAME, ArmedLimitRetry, "usage-limit retry")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class LimitRetryScheduler:
    """The armed retries of every chat, and the thread that runs each once it falls due.

    A retry stays armed while it runs, so the chat keeps reporting it until the send is over, and is disarmed when it
    returns, whatever it did: a retry runs once. One armed again while it ran (a later failure's) is kept.
    """

    _chat_files_root: Path
    _run_retry: Callable[[ChatId, ArmedLimitRetry], None]
    _on_disarmed: Callable[[ChatId], None]
    _armed_by_chat: dict[ChatId, ArmedLimitRetry]
    _running: set[ChatId]
    _condition: threading.Condition
    _is_stopped: bool
    _thread: threading.Thread | None

    @classmethod
    def build(
        cls,
        chat_files_root: Path,
        run_retry: Callable[[ChatId, ArmedLimitRetry], None],
        # Told once a retry that ran is disarmed, outside the scheduler's lock, so the chat stops reporting it.
        on_disarmed: Callable[[ChatId], None],
    ) -> "LimitRetryScheduler":
        instance = cls.__new__(cls)
        instance._chat_files_root = chat_files_root
        instance._run_retry = run_retry
        instance._on_disarmed = on_disarmed
        instance._armed_by_chat = {}
        instance._running = set()
        instance._condition = threading.Condition()
        instance._is_stopped = False
        instance._thread = None
        return instance

    def start(self) -> None:
        """Read the retries armed before a restart, and start the thread that runs them; one already due runs now."""
        armed: dict[ChatId, ArmedLimitRetry] = {}
        if self._chat_files_root.is_dir():
            for path in sorted(self._chat_files_root.glob(f"*/{LIMIT_RETRY_FILENAME}")):
                retry = read_limit_retry(path.parent)
                if retry is not None:
                    armed[ChatId(path.parent.name)] = retry
        with self._condition:
            self._armed_by_chat.update(armed)
            self._is_stopped = False
        thread = threading.Thread(target=self._run, daemon=True, name="limit-retry-scheduler")
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        with self._condition:
            self._is_stopped = True
            self._condition.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=_STOP_JOIN_TIMEOUT_SECONDS)
            self._thread = None

    def arm(self, chat_id: ChatId, retry: ArmedLimitRetry) -> None:
        """Arm the chat's retry, in place of any it had."""
        with self._condition:
            write_chat_setting_file(self._chat_files_root / chat_id, LIMIT_RETRY_FILENAME, retry)
            self._armed_by_chat[chat_id] = retry
            self._condition.notify_all()

    def disarm(self, chat_id: ChatId) -> bool:
        """Drop the chat's armed retry; False when it had none. A retry already running finishes its send."""
        with self._condition:
            return self._disarm_locked(chat_id, None)

    def armed_retry(self, chat_id: ChatId) -> ArmedLimitRetry | None:
        with self._condition:
            return self._armed_by_chat.get(chat_id)

    def _disarm_locked(self, chat_id: ChatId, expected: ArmedLimitRetry | None) -> bool:
        current = self._armed_by_chat.get(chat_id)
        if current is None or (expected is not None and current != expected):
            return False
        del self._armed_by_chat[chat_id]
        remove_chat_setting_file(self._chat_files_root / chat_id, LIMIT_RETRY_FILENAME)
        return True

    def _run(self) -> None:
        due = self._claim_due()
        while due is not None:
            for chat_id, retry in due:
                ObservableThread(
                    target=self._run_one, args=(chat_id, retry), daemon=True, name=f"limit-retry-{chat_id[:14]}"
                ).start()
            due = self._claim_due()

    def _claim_due(self) -> list[tuple[ChatId, ArmedLimitRetry]] | None:
        """Wait until some armed retries fall due, and mark them running; None once the scheduler is stopped."""
        with self._condition:
            while not self._is_stopped:
                now = _utc_now()
                waiting = {
                    chat_id: retry for chat_id, retry in self._armed_by_chat.items() if chat_id not in self._running
                }
                due = [(chat_id, retry) for chat_id, retry in waiting.items() if retry.due_at <= now]
                if due:
                    self._running.update(chat_id for chat_id, _retry in due)
                    return due
                next_due_at = min((retry.due_at for retry in waiting.values()), default=None)
                self._condition.wait(
                    _MAX_WAIT_SECONDS
                    if next_due_at is None
                    else min((next_due_at - now).total_seconds(), _MAX_WAIT_SECONDS)
                )
            return None

    def _run_one(self, chat_id: ChatId, retry: ArmedLimitRetry) -> None:
        try:
            self._run_retry(chat_id, retry)
        finally:
            with self._condition:
                self._running.discard(chat_id)
                is_disarmed = self._disarm_locked(chat_id, retry)
                self._condition.notify_all()
            if is_disarmed:
                self._on_disarmed(chat_id)

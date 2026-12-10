"""Unit tests for the shared stop-button lock helpers and the locked restart-drain."""

import fcntl
import os
from collections.abc import Generator
from contextlib import AbstractContextManager
from contextlib import contextmanager
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.antigravity.queue_tracker import AntigravityQueueTracker
from imbue.chat.harnesses.interrupt import MESSAGE_LOCK_FILENAME
from imbue.chat.harnesses.interrupt import restart_drain
from imbue.chat.harnesses.interrupt import restart_drain_under_message_lock
from imbue.chat.harnesses.interrupt import try_hold_message_lock


@contextmanager
def _hold_lock_via_other_fd(agent_state_dir: Path) -> Generator[None, None, None]:
    """Hold the agent's ``message.lock`` through a SEPARATE open file description, the way an
    in-flight mngr send does -- so ``try_hold_message_lock`` contends with it even in-process."""
    lock_path = agent_state_dir / MESSAGE_LOCK_FILENAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as other:
        fcntl.flock(other.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(other.fileno(), fcntl.LOCK_UN)


def test_try_hold_message_lock_acquires_when_free(tmp_path: Path) -> None:
    with try_hold_message_lock(tmp_path) as held:
        assert held is True


def test_try_hold_message_lock_yields_false_when_held(tmp_path: Path) -> None:
    # A send holds the lock through the whole bounded wait -> the stop gets False (and holds
    # nothing), which is its signal to fall back to the restart hammer.
    with _hold_lock_via_other_fd(tmp_path):
        with try_hold_message_lock(tmp_path, wait_seconds=0.1, poll_interval_seconds=0.01) as held:
            assert held is False


def test_try_hold_message_lock_acquires_once_the_holder_releases(tmp_path: Path) -> None:
    # It is a bounded WAIT, not an instant give-up: a send that releases within the window lets
    # the stop through, so a just-parked message is captured under the lock.
    ticks = {"n": 0}

    def _fake_now() -> float:
        return ticks["n"]

    lock_path = tmp_path / MESSAGE_LOCK_FILENAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    holder = open(lock_path, "w")
    fcntl.flock(holder.fileno(), fcntl.LOCK_EX)

    def _fake_sleep(_seconds: float) -> None:
        # Simulate the holder releasing after the first poll, then advance the clock.
        if ticks["n"] == 0:
            fcntl.flock(holder.fileno(), fcntl.LOCK_UN)
        ticks["n"] += 1

    try:
        with try_hold_message_lock(tmp_path, wait_seconds=1.0, now=_fake_now, sleep=_fake_sleep) as held:
            assert held is True
    finally:
        holder.close()


def test_try_hold_message_lock_releases_so_a_later_acquire_succeeds(tmp_path: Path) -> None:
    with try_hold_message_lock(tmp_path) as first:
        assert first is True
    # The block exited and unlocked, so a fresh contender can take it immediately.
    with try_hold_message_lock(tmp_path, wait_seconds=0.1) as second:
        assert second is True


def _agent_info(agent_state_dir: Path) -> AgentInfo:
    return AgentInfo(
        id="agent-1",
        name="stub-agent",
        state="RUNNING",
        agent_state_dir=agent_state_dir,
        claude_config_dir=agent_state_dir / "config",
    )


class _ParkingWatcher:
    """A watcher stand-in whose mirror gains a late-parked message on refresh (``get_all_events``),
    the way a send that was still in flight at the caller's last mirror read parks one."""

    def __init__(self, initial_block: str, refreshed_block: str) -> None:
        self._block = initial_block
        self._refreshed_block = refreshed_block
        self.refresh_calls = 0
        self.clear_calls = 0

    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        self.refresh_calls += 1
        self._block = self._refreshed_block
        return []

    def get_queued_block(self) -> str:
        return self._block

    def clear_queue(self) -> None:
        self.clear_calls += 1

    def holding_queue_for_restart(self) -> AbstractContextManager[None]:
        return nullcontext()


def test_restart_drain_clears_the_mirror_before_settling_activity(tmp_path: Path) -> None:
    # The settle can read the agent as IDLE; were the returned messages still in the mirror then,
    # the idle backstop would show them as being delivered.
    watcher = _ParkingWatcher("queued message", "queued message")
    clear_calls_seen_by_settle: list[int] = []
    block = restart_drain(
        _agent_info(tmp_path),
        watcher,
        lambda: (True, "ok"),
        lambda: clear_calls_seen_by_settle.append(watcher.clear_calls),
    )
    assert block == "queued message"
    assert clear_calls_seen_by_settle == [1]


class _HeldQueueWatcher:
    """The watcher surface of a harness whose queue the chat holds itself (grok, antigravity), over the real tracker."""

    def __init__(self, tracker: AntigravityQueueTracker) -> None:
        self._tracker = tracker

    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        return []

    def get_queued_block(self) -> str:
        return self._tracker.concatenated_block()

    def clear_queue(self) -> None:
        self._tracker.clear()

    def holding_queue_for_restart(self) -> AbstractContextManager[None]:
        return self._tracker.holding_for_restart()


def test_restart_drain_resends_what_it_captured_once_when_a_new_process_starts_under_it(tmp_path: Path) -> None:
    """The relaunch moves the process-start marker while mngr's restart still runs, so the new process is adopted
    then; what the drain captured is neither handed back to a page nor typed by the worker meanwhile."""
    session_marker = tmp_path / "antigravity_process_started"
    session_marker.touch()
    tracker = AntigravityQueueTracker.build(tmp_path / "agy_outbox.jsonl", session_marker)
    tracker.enqueue("held during a turn", "t0")
    seen_mid_restart: list[object] = []

    def restart() -> tuple[bool, str]:
        started_ns = session_marker.stat().st_mtime_ns + 1_000_000_000
        os.utime(session_marker, ns=(started_ns, started_ns))
        tracker.adopt_current_session()
        seen_mid_restart.extend([tracker.take_returned(), tracker.begin_flush()[1]])
        return True, "ok"

    block = restart_drain(_agent_info(tmp_path), _HeldQueueWatcher(tracker), restart, lambda: None)

    assert block == "held during a turn"
    assert seen_mid_restart == ["", ()]
    assert tracker.snapshot() == []


def test_restart_drain_under_message_lock_captures_a_late_parked_message(tmp_path: Path) -> None:
    # The refresh and the capture run under the lock, so a message that parked after the
    # caller's last mirror read is in the returned block (message conservation) rather than
    # dying silently with the SIGKILLed process.
    watcher = _ParkingWatcher("first message", "first message\n\nparked mid-stop")
    restarts: list[bool] = []
    block = restart_drain_under_message_lock(
        _agent_info(tmp_path), watcher, lambda: restarts.append(True) or (True, "ok"), lambda: None
    )
    assert block == "first message\n\nparked mid-stop"
    assert watcher.refresh_calls == 1
    assert restarts == [True]
    assert watcher.clear_calls == 1


def test_restart_drain_under_message_lock_hammers_when_the_lock_stays_held(tmp_path: Path) -> None:
    # Stop wins, bounded: a send holding the lock past the wait does not stall the drain -- it
    # still refreshes (a best-effort re-capture) and restarts without the lock. The injected
    # clock jumps straight past the bounded-wait deadline so the acquire gives up immediately.
    watcher = _ParkingWatcher("first message", "first message\n\nparked mid-stop")
    restarts: list[bool] = []
    ticks = iter([0.0, 1000.0])
    with _hold_lock_via_other_fd(tmp_path):
        block = restart_drain_under_message_lock(
            _agent_info(tmp_path),
            watcher,
            lambda: restarts.append(True) or (True, "ok"),
            lambda: None,
            now=lambda: next(ticks, 1000.0),
            sleep=lambda _seconds: None,
        )
    assert block == "first message\n\nparked mid-stop"
    assert watcher.refresh_calls == 1
    assert restarts == [True]

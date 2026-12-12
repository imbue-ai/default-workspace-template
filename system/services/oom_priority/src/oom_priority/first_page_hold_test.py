"""Tests for the hold that keeps a creation's boot to the programs its first page needs."""

import os
import socket
from pathlib import Path

import pytest
from imbue.chat.config import Config as ChatConfig
from imbue.system_interface.config import Config as ShellConfig

from oom_priority.first_page_hold import (
    FIRST_PAGE_ADDRESSES,
    FIRST_PAGE_LOAD_SECONDS,
    FIRST_PAGE_SERVICE_KEYS,
    HOLD_SECONDS,
    begin_hold,
    end_hold,
    is_accepting_connections,
    read_hold_end,
    wait_out_hold,
)

_HELD_SERVICE_KEY = "files"


class _Boot:
    """A boot as the wait sees it: a clock that only a pause moves, and the moment the first page's programs
    begin to accept connections."""

    def __init__(
        self, started_at: float, first_page_served_after_seconds: float | None
    ) -> None:
        self.started_at = started_at
        self.now = started_at
        self.first_page_served_after_seconds = first_page_served_after_seconds
        self.pauses: list[float] = []

    def clock(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.now += seconds

    def is_first_page_served(self) -> bool:
        if self.first_page_served_after_seconds is None:
            return False
        return self.now - self.started_at >= self.first_page_served_after_seconds

    @property
    def waited_seconds(self) -> float:
        return self.now - self.started_at


def _boot_marked_now(
    hold_path: Path, first_page_served_after_seconds: float | None
) -> _Boot:
    begin_hold(hold_path)
    return _Boot(hold_path.stat().st_mtime, first_page_served_after_seconds)


def _wait(boot: _Boot, service_key: str, hold_path: Path) -> None:
    wait_out_hold(
        service_key,
        hold_path,
        boot.is_first_page_served,
        boot.clock,
        boot.clock,
        boot.pause,
    )


def test_a_held_program_starts_once_the_first_page_is_served_and_has_had_time_to_load(
    tmp_path: Path,
) -> None:
    hold_path = tmp_path / "run" / "hold"
    boot = _boot_marked_now(hold_path, first_page_served_after_seconds=6.0)

    _wait(boot, _HELD_SERVICE_KEY, hold_path)

    assert boot.waited_seconds == pytest.approx(6.0 + FIRST_PAGE_LOAD_SECONDS)


@pytest.mark.parametrize("service_key", sorted(FIRST_PAGE_SERVICE_KEYS))
def test_a_program_the_first_page_needs_is_never_held(
    tmp_path: Path, service_key: str
) -> None:
    hold_path = tmp_path / "hold"
    boot = _boot_marked_now(hold_path, first_page_served_after_seconds=None)

    _wait(boot, service_key, hold_path)

    assert boot.pauses == []


def test_nothing_is_held_on_a_boot_with_no_mark(tmp_path: Path) -> None:
    boot = _Boot(started_at=1000.0, first_page_served_after_seconds=None)

    _wait(boot, _HELD_SERVICE_KEY, tmp_path / "no-hold")

    assert boot.pauses == []


def test_a_program_started_after_the_first_page_is_served_is_not_held(
    tmp_path: Path,
) -> None:
    hold_path = tmp_path / "hold"
    boot = _boot_marked_now(hold_path, first_page_served_after_seconds=0.0)

    _wait(boot, _HELD_SERVICE_KEY, hold_path)

    assert boot.pauses == []


def test_a_held_program_starts_when_the_mark_runs_out_though_the_first_page_is_never_served(
    tmp_path: Path,
) -> None:
    hold_path = tmp_path / "hold"
    boot = _boot_marked_now(hold_path, first_page_served_after_seconds=None)

    _wait(boot, _HELD_SERVICE_KEY, hold_path)

    assert boot.waited_seconds == pytest.approx(HOLD_SECONDS)


def test_the_time_given_to_the_first_page_ends_with_the_mark(tmp_path: Path) -> None:
    hold_path = tmp_path / "hold"
    boot = _boot_marked_now(
        hold_path, first_page_served_after_seconds=HOLD_SECONDS - 2.0
    )

    _wait(boot, _HELD_SERVICE_KEY, hold_path)

    assert boot.waited_seconds == pytest.approx(HOLD_SECONDS)


def test_a_wall_clock_set_back_since_the_mark_was_written_holds_a_program_no_longer(
    tmp_path: Path,
) -> None:
    hold_path = tmp_path / "hold"
    boot = _boot_marked_now(hold_path, first_page_served_after_seconds=None)
    an_hour_before_the_mark = boot.started_at - 3600.0

    wait_out_hold(
        _HELD_SERVICE_KEY,
        hold_path,
        boot.is_first_page_served,
        lambda: an_hour_before_the_mark,
        boot.clock,
        boot.pause,
    )

    assert boot.waited_seconds == pytest.approx(HOLD_SECONDS)


def test_a_mark_that_has_run_out_holds_nothing(tmp_path: Path) -> None:
    hold_path = tmp_path / "hold"
    begin_hold(hold_path)
    long_ago = hold_path.stat().st_mtime - HOLD_SECONDS - 1.0
    os.utime(hold_path, (long_ago, long_ago))
    boot = _Boot(
        started_at=long_ago + HOLD_SECONDS + 1.0, first_page_served_after_seconds=None
    )

    _wait(boot, _HELD_SERVICE_KEY, hold_path)

    assert boot.pauses == []


def test_a_mark_an_earlier_boot_left_counts_from_the_boot_that_marks_again(
    tmp_path: Path,
) -> None:
    hold_path = tmp_path / "hold"
    begin_hold(hold_path)
    long_ago = hold_path.stat().st_mtime - 10 * HOLD_SECONDS
    os.utime(hold_path, (long_ago, long_ago))

    begin_hold(hold_path)

    hold_end = read_hold_end(hold_path)
    assert hold_end is not None
    assert hold_end > long_ago + 9 * HOLD_SECONDS


def test_ending_a_hold_removes_the_mark_and_ending_none_is_harmless(
    tmp_path: Path,
) -> None:
    hold_path = tmp_path / "hold"
    begin_hold(hold_path)

    end_hold(hold_path)
    end_hold(hold_path)

    assert read_hold_end(hold_path) is None


def test_the_addresses_asked_are_where_the_shell_and_the_chat_app_listen() -> None:
    # An address neither listens on is never accepted, so every held program would wait out the whole mark.
    shell = ShellConfig.model_fields
    chat = ChatConfig.model_fields

    assert FIRST_PAGE_ADDRESSES == (
        (
            shell["system_interface_host"].default,
            shell["system_interface_port"].default,
        ),
        (chat["chat_host"].default, chat["chat_port"].default),
    )


def test_an_address_accepts_connections_only_while_something_listens_on_it() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        address = ("127.0.0.1", listener.getsockname()[1])
        assert is_accepting_connections(address) is True
    assert is_accepting_connections(address) is False

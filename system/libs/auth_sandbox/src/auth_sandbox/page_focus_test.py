from auth_sandbox.mock_browser_window_test import FakeBrowserWindow
from auth_sandbox.mock_latchkey_test import FakeClock
from auth_sandbox.page_focus import (
    WINDOW_POLL_SECONDS,
    WINDOW_SETTLE_SECONDS,
    give_page_the_keyboard,
)


def test_moves_the_keyboard_once_the_window_appears_after_a_settle() -> None:
    clock = FakeClock()
    window = FakeBrowserWindow(looks_until_shown=3, clock=clock)
    assert give_page_the_keyboard(window, clock, 60.0) is True
    assert window.looks == 4
    assert window.moved_at == [clock.current]
    assert clock.pauses == [WINDOW_POLL_SECONDS] * 3 + [WINDOW_SETTLE_SECONDS]


def test_gives_up_when_no_window_appears_in_time() -> None:
    clock = FakeClock()
    window = FakeBrowserWindow(looks_until_shown=10_000, clock=clock)
    started = clock.now()
    assert give_page_the_keyboard(window, clock, 2.0) is False
    assert window.moved_at == []
    assert clock.now() - started >= 2.0


def test_leaves_a_display_that_cannot_be_asked() -> None:
    clock = FakeClock()
    window = FakeBrowserWindow(looks_until_shown=0, is_display_broken=True, clock=clock)
    assert give_page_the_keyboard(window, clock, 60.0) is False
    assert clock.pauses == []

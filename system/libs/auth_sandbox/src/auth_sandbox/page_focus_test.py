from pydantic import Field

from auth_sandbox.errors import BrowserWindowError
from auth_sandbox.interfaces import BrowserWindowInterface
from auth_sandbox.mock_latchkey_test import FakeClock
from auth_sandbox.page_focus import (
    WINDOW_POLL_SECONDS,
    WINDOW_SETTLE_SECONDS,
    give_page_the_keyboard,
)


class FakeBrowserWindow(BrowserWindowInterface):
    """A window that appears after a number of looks, and records when the keyboard was moved."""

    looks_until_shown: int = Field(description="How many looks answer no before the window is there")
    is_display_broken: bool = Field(default=False, description="Whether every look raises")
    looks: int = Field(default=0, description="How many looks were made")
    moved_at: list[float] = Field(default_factory=list, description="The clock when the keyboard was moved")
    clock: FakeClock = Field(description="The clock the moves are stamped with")

    def is_shown(self) -> bool:
        if self.is_display_broken:
            raise BrowserWindowError("no display")
        self.looks += 1
        return self.looks > self.looks_until_shown

    def move_keyboard_into_page(self) -> None:
        self.moved_at.append(self.clock.now())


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
    assert give_page_the_keyboard(window, clock, 2.0) is False
    assert window.moved_at == []
    assert clock.current - 1_000_000.0 >= 2.0


def test_leaves_a_display_that_cannot_be_asked() -> None:
    clock = FakeClock()
    window = FakeBrowserWindow(looks_until_shown=0, is_display_broken=True, clock=clock)
    assert give_page_the_keyboard(window, clock, 60.0) is False
    assert clock.pauses == []

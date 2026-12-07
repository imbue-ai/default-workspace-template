"""A stand-in for the sign-in browser's window, for the page-focus wait and the sign-in program run over the fake
latchkey."""

from pydantic import Field

from auth_sandbox.errors import BrowserWindowError
from auth_sandbox.interfaces import BrowserWindowInterface, ClockInterface


class FakeBrowserWindow(BrowserWindowInterface):
    """A window that appears after a number of looks (none, for one there from the first), and records when the
    keyboard was moved."""

    looks_until_shown: int = Field(
        description="How many looks answer no before the window is there"
    )
    is_display_broken: bool = Field(
        default=False, description="Whether every look raises"
    )
    looks: int = Field(default=0, description="How many looks were made")
    moved_at: list[float] = Field(
        default_factory=list, description="The clock when the keyboard was moved"
    )
    clock: ClockInterface = Field(description="The clock the moves are stamped with")

    def is_shown(self) -> bool:
        if self.is_display_broken:
            raise BrowserWindowError("no display")
        self.looks += 1
        return self.looks > self.looks_until_shown

    def move_keyboard_into_page(self) -> None:
        self.moved_at.append(self.clock.now())

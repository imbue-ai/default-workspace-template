"""A stand-in for the sign-in browser's window, for the sign-in program run over the fake latchkey."""

from pydantic import Field

from auth_sandbox.interfaces import BrowserWindowInterface


class AlwaysShownBrowserWindow(BrowserWindowInterface):
    """A window that is there from the first look; the keyboard move is counted."""

    moves: int = Field(default=0, description="How many times the keyboard was moved into the page")

    def is_shown(self) -> bool:
        return True

    def move_keyboard_into_page(self) -> None:
        self.moves += 1

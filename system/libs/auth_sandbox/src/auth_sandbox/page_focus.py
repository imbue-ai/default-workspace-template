"""Where the sign-in browser's keyboard focus sits, and putting it into the page.

Playwright opens the browser on a blank page, whose omnibox takes the keyboard, and navigates it over the DevTools
protocol, which, unlike a navigation the person makes, leaves the keyboard there. The login page's own field shows
its focus ring all the same (``autofocus`` makes it the document's active element), so the owner sees two things
focused and the first keys they send replace the address. Shift+F6 moves Chromium's focus from the omnibox into the
page, which hands it to that field, and the focus stays there across the navigation, so it is pressed once as soon
as the browser's window is on the display (measured on the template's Fortress: one Shift+F6, or two F6, before or
after the navigation).
"""

import threading
from typing import Final

from loguru import logger

from auth_sandbox.errors import BrowserWindowError
from auth_sandbox.interfaces import BrowserWindowInterface, ClockInterface

# How long the browser's window is waited for (latchkey has its own preparation to do first), how often it is
# looked for, and how long it is left to settle once it is there.
WINDOW_WAIT_SECONDS: Final[float] = 60.0
WINDOW_POLL_SECONDS: Final[float] = 0.25
WINDOW_SETTLE_SECONDS: Final[float] = 0.5


def give_page_the_keyboard(
    window: BrowserWindowInterface, clock: ClockInterface, wait_seconds: float
) -> bool:
    """Move the keyboard into the page once the browser's window is on the display; answers whether it was done. A
    display that cannot be asked, or a window that never comes, is logged and left: the owner can still tap the page."""
    deadline = clock.now() + wait_seconds
    while clock.now() < deadline:
        try:
            is_shown = window.is_shown()
        except BrowserWindowError as e:
            logger.warning("Could not look for the browser's window: {}", e)
            return False
        if is_shown:
            clock.pause(WINDOW_SETTLE_SECONDS)
            try:
                window.move_keyboard_into_page()
            except BrowserWindowError as e:
                logger.warning("Could not move the keyboard into the page: {}", e)
                return False
            return True
        clock.pause(WINDOW_POLL_SECONDS)
    logger.warning("No browser window appeared within {}s", wait_seconds)
    return False


def start_giving_page_the_keyboard(
    window: BrowserWindowInterface, clock: ClockInterface
) -> threading.Thread:
    """Run ``give_page_the_keyboard`` beside the sign-in, which blocks until the browser closes."""
    thread = threading.Thread(
        target=give_page_the_keyboard,
        args=(window, clock, WINDOW_WAIT_SECONDS),
        name="page-focus",
        daemon=True,
    )
    thread.start()
    return thread

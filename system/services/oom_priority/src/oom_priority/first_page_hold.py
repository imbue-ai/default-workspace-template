"""On the boot of a workspace's creation, the programs its first page does not need start after that page.

Whoever creates a workspace waits for its first page, which the share gateway, the shell and the chat app serve.
Every other program supervisord starts at the same moment takes the cores those three start on. So the boot that
finds the creator's initial data marks a hold (``begin_hold``), and the service launch wrapper keeps every other
program back (``wait_out_hold``) until the shell and the chat app accept connections and the first page has had
time to load. A program that finds them accepting already was started after the boot's own start, and is not
kept back. Every other boot removes the mark (``end_hold``), and a mark holds nothing once it is
``HOLD_SECONDS`` old.

The mark is a file whose age is the whole of what it says. It is under ``/run``, which is the container's own and
is never backed up.

This module imports nothing beyond the standard library: the wrapper that reads the mark runs under a plain
``python3``.
"""

import socket
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

HOLD_PATH: Final[Path] = Path("/run/first-page-hold")
# The longest a mark holds a program back, counted from the moment the boot wrote it.
HOLD_SECONDS: Final[float] = 60.0
# How long the first page is given to load once the programs that serve it accept connections.
FIRST_PAGE_LOAD_SECONDS: Final[float] = 10.0
_POLL_SECONDS: Final[float] = 0.25
_CONNECT_TIMEOUT_SECONDS: Final[float] = 0.5

# The keys the programs that serve the first page pass to the service launch wrapper.
FIRST_PAGE_SERVICE_KEYS: Final[frozenset[str]] = frozenset(
    {"chat", "share-gateway", "system_interface"}
)
# Where the shell and the chat app listen. The share gateway is not asked: it listens only once a share exists.
FIRST_PAGE_ADDRESSES: Final[tuple[tuple[str, int], ...]] = (
    ("127.0.0.1", 8000),
    ("127.0.0.1", 8010),
)


def begin_hold(hold_path: Path) -> None:
    """Mark that this boot is one a first page is waited on."""
    hold_path.parent.mkdir(parents=True, exist_ok=True)
    # Touching a mark an earlier boot left sets its time to now, so it counts from this boot.
    hold_path.touch()


def end_hold(hold_path: Path) -> None:
    hold_path.unlink(missing_ok=True)


def read_hold_end(hold_path: Path) -> float | None:
    """When the mark stops holding programs back, on the wall clock; None when there is no mark."""
    try:
        return hold_path.stat().st_mtime + HOLD_SECONDS
    except OSError:
        return None


def is_accepting_connections(address: tuple[str, int]) -> bool:
    try:
        with socket.create_connection(address, timeout=_CONNECT_TIMEOUT_SECONDS):
            return True
    except OSError:
        return False


def is_first_page_served() -> bool:
    return all(is_accepting_connections(address) for address in FIRST_PAGE_ADDRESSES)


def pause(seconds: float) -> None:
    time.sleep(seconds)


def wait_out_hold(
    service_key: str,
    hold_path: Path,
    is_first_page_served: Callable[[], bool],
    wall_clock: Callable[[], float],
    monotonic_clock: Callable[[], float],
    pause: Callable[[float], None],
) -> None:
    """Return once the program named by ``service_key`` may start.

    At once for a program the first page needs, on a boot with no mark, once the mark has run out, and when the
    first page's programs already accept connections: the boot's own start is over then, and this is a program
    started or restarted after it. Otherwise once those programs accept connections and
    ``FIRST_PAGE_LOAD_SECONDS`` have passed, or the mark has run out, whichever is first. Never raises: the
    program must start whatever happens here.

    How much of the mark is left is read on ``wall_clock``, once, and is never more than ``HOLD_SECONDS``. The
    wait is counted on ``monotonic_clock``, so a wall clock that is set back holds a program no longer.
    """
    if service_key in FIRST_PAGE_SERVICE_KEYS:
        return
    hold_end = read_hold_end(hold_path)
    if hold_end is None:
        return
    wait_end = monotonic_clock() + min(hold_end - wall_clock(), HOLD_SECONDS)
    if monotonic_clock() >= wait_end or is_first_page_served():
        return
    while monotonic_clock() < wait_end and not is_first_page_served():
        pause(min(_POLL_SECONDS, max(wait_end - monotonic_clock(), 0.0)))
    remaining_seconds = wait_end - monotonic_clock()
    if remaining_seconds > 0:
        pause(min(FIRST_PAGE_LOAD_SECONDS, remaining_seconds))


def wait_out_first_page_hold(service_key: str) -> None:
    """``wait_out_hold`` against the workspace's own mark, ports and clocks."""
    wait_out_hold(
        service_key,
        HOLD_PATH,
        is_first_page_served,
        time.time,
        time.monotonic,
        pause,
    )

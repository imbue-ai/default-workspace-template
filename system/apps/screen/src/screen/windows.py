"""The X window list, the frontmost window and a window's maximizing, through ``wmctrl`` and ``xdotool`` on the
Screen's display, and a window's hints, read from the display with python-xlib (neither tool prints them, and the
env.d unit installs no ``xprop``)."""

import contextlib
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import Xlib.X
import Xlib.Xatom
import Xlib.display
import Xlib.error
import Xlib.xobject.drawable
from pydantic import Field

from imbue.imbue_common.pure import pure
from screen.data_types import XWindow
from screen.data_types import XWindowHints
from screen.errors import WindowToolError
from screen.interfaces import WindowToolsInterface
from screen.primitives import CHROMIUM_MAIN_WINDOW_ROLE
from screen.primitives import DISPLAY
from screen.primitives import FILE_MANAGER_COMMAND
from screen.primitives import XWindowId

_TOOL_TIMEOUT_SECONDS: Final[float] = 10.0

_ROLE_PROPERTY: Final[str] = "WM_WINDOW_ROLE"
_WINDOW_TYPE_PROPERTY: Final[str] = "_NET_WM_WINDOW_TYPE"
_STATE_PROPERTY: Final[str] = "_NET_WM_STATE"
NORMAL_WINDOW_TYPE: Final[str] = "_NET_WM_WINDOW_TYPE_NORMAL"
MAXIMIZED_STATES: Final[frozenset[str]] = frozenset({"_NET_WM_STATE_MAXIMIZED_VERT", "_NET_WM_STATE_MAXIMIZED_HORZ"})
FULLSCREEN_STATE: Final[str] = "_NET_WM_STATE_FULLSCREEN"
# What ``wmctrl -b`` is told for a window maximized in both directions.
_WMCTRL_MAXIMIZE_ACTION: Final[str] = "add,maximized_vert,maximized_horz"

# ``wmctrl -lpxG`` prints: id, desktop, pid, x, y, width, height, class, host, then the title (which may hold
# spaces, so it is everything after the ninth field).
_WMCTRL_FIXED_FIELD_COUNT: Final[int] = 9


@pure
def parse_wmctrl_list(output: str) -> list[XWindow]:
    """The windows ``wmctrl -lpxG`` printed, one per line; a line that does not fit the shape is skipped."""
    windows: list[XWindow] = []
    for line in output.splitlines():
        fields = line.split(None, _WMCTRL_FIXED_FIELD_COUNT)
        if len(fields) < _WMCTRL_FIXED_FIELD_COUNT:
            continue
        title = fields[_WMCTRL_FIXED_FIELD_COUNT] if len(fields) > _WMCTRL_FIXED_FIELD_COUNT else ""
        try:
            windows.append(
                XWindow(
                    id=XWindowId(fields[0]),
                    desktop=int(fields[1]),
                    pid=int(fields[2]),
                    x=int(fields[3]),
                    y=int(fields[4]),
                    width=int(fields[5]),
                    height=int(fields[6]),
                    window_class=fields[7],
                    title=title.rstrip("\n"),
                )
            )
        except (ValueError, WindowToolError):
            continue
    return windows


@pure
def window_id_from_tool_output(output: str) -> XWindowId | None:
    """The id ``xdotool getactivewindow`` printed (decimal), as the window list spells it, or None for an empty or
    unreadable answer."""
    text = output.strip()
    if not text.isdigit():
        return None
    return XWindowId(f"0x{int(text):08x}")


@pure
def find_file_manager_window(windows: Sequence[XWindow], folder: Path) -> XWindow | None:
    """The file manager's window showing ``folder``, by its class and the folder's name in its title, or None."""
    for window in windows:
        if FILE_MANAGER_COMMAND in window.window_class.lower() and folder.name.lower() in window.title.lower():
            return window
    return None


@pure
def find_window(windows: list[XWindow], window_id: XWindowId) -> XWindow | None:
    """The listed window with this id; ids compare by value, since the tools pad them differently."""
    wanted = int(window_id, 16)
    return next((window for window in windows if int(window.id, 16) == wanted), None)


@pure
def is_browser_main_window(hints: XWindowHints) -> bool:
    """Whether a Chromium window's hints are a tabbed browser window's, rather than a pop-up's, a DevTools window's
    or a dialog's: the role Chromium gives a tabbed browser window alone, on a normal top-level window that belongs
    to no other."""
    is_normal_type = not hints.window_types or NORMAL_WINDOW_TYPE in hints.window_types
    return hints.role == CHROMIUM_MAIN_WINDOW_ROLE and is_normal_type and not hints.is_transient


@pure
def is_filling_display(hints: XWindowHints) -> bool:
    """Whether the window manager already keeps the window at the display's size, through its later size changes
    too: maximized in both directions, or fullscreen."""
    return FULLSCREEN_STATE in hints.states or MAXIMIZED_STATES <= set(hints.states)


@pure
def decode_window_role(value: bytes | str | None) -> str | None:
    """A ``WM_WINDOW_ROLE`` as the display holds it (text of either encoding), or None for a window that sets none."""
    if value is None:
        return None
    return value.decode(errors="replace") if isinstance(value, bytes) else value


def _read_atom_names(
    display: Xlib.display.Display, window: Xlib.xobject.drawable.Window, name: str
) -> tuple[str, ...]:
    found = window.get_full_property(display.get_atom(name), Xlib.Xatom.ATOM)
    if found is None:
        return ()
    return tuple(display.get_atom_name(int(atom)) for atom in found.value)


def _read_window_hints(display: Xlib.display.Display, window_id: XWindowId) -> XWindowHints:
    window = display.create_resource_object("window", int(window_id, 16))
    role = window.get_full_property(display.get_atom(_ROLE_PROPERTY), Xlib.X.AnyPropertyType)
    transient_for = window.get_full_property(Xlib.Xatom.WM_TRANSIENT_FOR, Xlib.Xatom.WINDOW)
    return XWindowHints(
        role=decode_window_role(role.value if role is not None else None),
        window_types=_read_atom_names(display, window, _WINDOW_TYPE_PROPERTY),
        is_transient=transient_for is not None and any(int(owner) != 0 for owner in transient_for.value),
        states=_read_atom_names(display, window, _STATE_PROPERTY),
    )


class DisplayWindowTools(WindowToolsInterface):
    """Runs wmctrl and xdotool against the Screen's display, and reads window hints from it."""

    display: str = Field(default=DISPLAY, frozen=True, description="The X display the tools talk to")

    def _run(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=_TOOL_TIMEOUT_SECONDS,
                check=False,
                env={"DISPLAY": self.display, "PATH": "/usr/local/bin:/usr/bin:/bin"},
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise WindowToolError(f"{command[0]} failed: {e}") from e

    def list_windows(self) -> list[XWindow]:
        completed = self._run(["wmctrl", "-lpxG"])
        if completed.returncode != 0:
            raise WindowToolError(f"wmctrl -l failed: {completed.stderr.strip()}")
        return parse_wmctrl_list(completed.stdout)

    def active_window(self) -> XWindow | None:
        completed = self._run(["xdotool", "getactivewindow"])
        # xdotool exits non-zero when no window is active (an empty desktop), which is an answer, not an error.
        if completed.returncode != 0:
            return None
        window_id = window_id_from_tool_output(completed.stdout)
        if window_id is None:
            return None
        return find_window(self.list_windows(), window_id)

    def activate_window(self, window_id: XWindowId) -> None:
        completed = self._run(["wmctrl", "-i", "-a", str(window_id)])
        if completed.returncode != 0:
            raise WindowToolError(f"wmctrl could not activate {window_id}: {completed.stderr.strip()}")

    def window_hints(self, window_id: XWindowId) -> XWindowHints:
        """Read on a connection of its own: an X connection is not thread-safe, and the service asks from several
        threads."""
        try:
            display = Xlib.display.Display(self.display)
        except (Xlib.error.DisplayError, Xlib.error.XauthError, Xlib.error.ConnectionClosedError, OSError) as e:
            raise WindowToolError(f"could not open {self.display} to read the hints of {window_id}: {e}") from e
        try:
            return _read_window_hints(display, window_id)
        except (Xlib.error.XError, Xlib.error.ConnectionClosedError, OSError) as e:
            raise WindowToolError(f"could not read the hints of {window_id}: {e}") from e
        finally:
            # Closing flushes, which raises on a connection the server already dropped (the stack ending).
            with contextlib.suppress(OSError, Xlib.error.ConnectionClosedError):
                display.close()

    def maximize_window(self, window_id: XWindowId) -> None:
        completed = self._run(["wmctrl", "-i", "-r", str(window_id), "-b", _WMCTRL_MAXIMIZE_ACTION])
        if completed.returncode != 0:
            raise WindowToolError(f"wmctrl could not maximize {window_id}: {completed.stderr.strip()}")

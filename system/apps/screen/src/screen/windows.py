"""The X window list, a raise and a window's maximizing, through ``wmctrl`` on the Screen's display, and what is read
from the display with python-xlib: a window's hints (no tool prints them, and the env.d unit installs no ``xprop``)
and the frontmost window (asked every second, where a tool would be a process started every second)."""

import contextlib
import subprocess
import threading
from collections.abc import Callable
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import Xlib.X
import Xlib.Xatom
import Xlib.display
import Xlib.error
import Xlib.xobject.drawable
from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.pure import pure
from screen.data_types import ActiveWindow
from screen.data_types import XWindow
from screen.data_types import XWindowHints
from screen.errors import WindowGoneError
from screen.errors import WindowToolError
from screen.interfaces import DisplayConnectionInterface
from screen.interfaces import WindowToolsInterface
from screen.primitives import CHROMIUM_MAIN_WINDOW_ROLE
from screen.primitives import DISPLAY
from screen.primitives import FILE_MANAGER_COMMAND
from screen.primitives import XPropertyValue
from screen.primitives import XWindowId

_TOOL_TIMEOUT_SECONDS: Final[float] = 10.0

# What python-xlib raises when the display cannot be opened, and when an open connection stops answering (the X
# server ending with the stack) or refuses a request.
_DISPLAY_OPEN_ERRORS: Final[tuple[type[Exception], ...]] = (
    Xlib.error.DisplayError,
    Xlib.error.XauthError,
    Xlib.error.ConnectionClosedError,
    OSError,
)
_DISPLAY_READ_ERRORS: Final[tuple[type[Exception], ...]] = (
    Xlib.error.XError,
    Xlib.error.ConnectionClosedError,
    OSError,
)

_ROLE_PROPERTY: Final[str] = "WM_WINDOW_ROLE"
_WINDOW_TYPE_PROPERTY: Final[str] = "_NET_WM_WINDOW_TYPE"
_STATE_PROPERTY: Final[str] = "_NET_WM_STATE"
# Where the window manager names the frontmost window, on the root window (0 for none), and what that window
# says of itself: its class, and its title under the newer name (UTF-8) or the older one.
_ACTIVE_WINDOW_PROPERTY: Final[str] = "_NET_ACTIVE_WINDOW"
_CLASS_PROPERTY: Final[str] = "WM_CLASS"
_TITLE_PROPERTY: Final[str] = "_NET_WM_NAME"
_LEGACY_TITLE_PROPERTY: Final[str] = "WM_NAME"
# The parts of a ``WM_CLASS`` (instance, class) each end with a NUL.
_PROPERTY_TEXT_SEPARATOR: Final[str] = "\0"
# How much of a property one request reads, in the 4-byte units the request counts in: 4096 bytes, where a longer
# title is cut. One request, because python-xlib's ``get_full_property`` asks twice for a property over 40 bytes
# and raises ``AttributeError`` when the property is deleted in between.
_PROPERTY_READ_LENGTH: Final[int] = 1024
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
def active_window_id_from_property(value: XPropertyValue | None) -> XWindowId | None:
    """The window a root window's ``_NET_ACTIVE_WINDOW`` names, as the window list spells its id, or None when it
    names none (an empty desktop) or is not set."""
    if not isinstance(value, tuple) or not value or value[0] == 0:
        return None
    return XWindowId(f"0x{value[0]:08x}")


@pure
def _text_from_property(value: XPropertyValue | None) -> str:
    return value.decode(errors="replace") if isinstance(value, bytes) else ""


@pure
def window_class_from_property(value: XPropertyValue | None) -> str:
    """A ``WM_CLASS`` as the window list spells it (``instance.class``), empty for a window that sets none."""
    return ".".join(part for part in _text_from_property(value).split(_PROPERTY_TEXT_SEPARATOR) if part)


@pure
def window_title_from_property(value: XPropertyValue | None) -> str:
    """A window's title from its name property, empty for a window that sets none."""
    return _text_from_property(value).partition(_PROPERTY_TEXT_SEPARATOR)[0].strip()


@pure
def find_file_manager_window(windows: Sequence[XWindow], folder: Path) -> XWindow | None:
    """The file manager's window showing ``folder``, by its class and the folder's name in its title, or None."""
    for window in windows:
        if FILE_MANAGER_COMMAND in window.window_class.lower() and folder.name.lower() in window.title.lower():
            return window
    return None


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


def _read_active_window_facts(connection: DisplayConnectionInterface, window_id: XWindowId) -> ActiveWindow:
    window_class = connection.read_window_property(window_id, _CLASS_PROPERTY)
    title = connection.read_window_property(window_id, _TITLE_PROPERTY)
    title_to_show = title if title is not None else connection.read_window_property(window_id, _LEGACY_TITLE_PROPERTY)
    return ActiveWindow(
        id=window_id,
        window_class=window_class_from_property(window_class),
        title=window_title_from_property(title_to_show),
    )


def read_active_window(connection: DisplayConnectionInterface) -> ActiveWindow | None:
    """The frontmost window with its class and title, or None for an empty desktop, and for a window that closed
    after the window manager named it."""
    window_id = active_window_id_from_property(connection.read_root_property(_ACTIVE_WINDOW_PROPERTY))
    if window_id is None:
        return None
    try:
        return _read_active_window_facts(connection, window_id)
    except WindowGoneError as e:
        logger.debug("The active window closed while it was read: {}", e)
        return None


class XlibDisplayConnection(DisplayConnectionInterface):
    """A python-xlib connection to the Screen's display. It is not thread-safe: whoever keeps one serializes its
    reads."""

    model_config = {"arbitrary_types_allowed": True}

    xlib_display: Xlib.display.Display = Field(frozen=True, description="The open connection")

    def _read_property(self, window: Xlib.xobject.drawable.Window, property_name: str) -> XPropertyValue | None:
        found = window.get_property(
            self.xlib_display.get_atom(property_name), Xlib.X.AnyPropertyType, 0, _PROPERTY_READ_LENGTH
        )
        if found is None:
            return None
        return found.value if isinstance(found.value, bytes) else tuple(int(item) for item in found.value)

    def _discard_events(self) -> None:
        # The server tells every client of some changes (a keyboard mapping, as neko makes), and python-xlib queues
        # what it is sent until it is taken: on a connection kept for days, without bound.
        for _ in range(self.xlib_display.pending_events()):
            self.xlib_display.next_event()

    def read_root_property(self, property_name: str) -> XPropertyValue | None:
        try:
            self._discard_events()
            return self._read_property(self.xlib_display.screen().root, property_name)
        except _DISPLAY_READ_ERRORS as e:
            raise WindowToolError(f"could not read {property_name} from the display: {e}") from e

    def read_window_property(self, window_id: XWindowId, property_name: str) -> XPropertyValue | None:
        window = self.xlib_display.create_resource_object("window", int(window_id, 16))
        try:
            return self._read_property(window, property_name)
        except Xlib.error.BadWindow as e:
            raise WindowGoneError(f"window {window_id} is gone: {e}") from e
        except _DISPLAY_READ_ERRORS as e:
            raise WindowToolError(f"could not read {property_name} of {window_id}: {e}") from e

    def close(self) -> None:
        # Closing flushes, which raises on a connection the server already dropped (the stack ending).
        with contextlib.suppress(OSError, Xlib.error.ConnectionClosedError):
            self.xlib_display.close()


def open_display_connection(display: str) -> DisplayConnectionInterface:
    """Raises WindowToolError when the display cannot be opened (no X server while the stack is down)."""
    try:
        xlib_display = Xlib.display.Display(display)
    except _DISPLAY_OPEN_ERRORS as e:
        raise WindowToolError(f"could not open {display}: {e}") from e
    return XlibDisplayConnection(xlib_display=xlib_display)


class DisplayWindowTools(WindowToolsInterface):
    """Runs wmctrl against the Screen's display, and reads the active window and window hints from it."""

    display: str = Field(default=DISPLAY, frozen=True, description="The X display the tools talk to")
    connect: Callable[[str], DisplayConnectionInterface] = Field(
        default=open_display_connection,
        frozen=True,
        description="Opens the connection the active window is read on",
    )

    _active_window_connection: DisplayConnectionInterface | None = PrivateAttr(default=None)
    _active_window_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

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

    def active_window(self) -> ActiveWindow | None:
        """Read on a connection kept between calls, one caller at a time (an X connection is not thread-safe). A
        read that fails drops the connection, so the next call opens another: to the next stack's X server, once
        there is one."""
        with self._active_window_lock:
            kept = self._active_window_connection
            connection = kept if kept is not None else self.connect(self.display)
            self._active_window_connection = connection
            try:
                return read_active_window(connection)
            except WindowToolError:
                self._active_window_connection = None
                connection.close()
                raise

    def drop_connection(self) -> None:
        with self._active_window_lock:
            connection = self._active_window_connection
            self._active_window_connection = None
        if connection is not None:
            connection.close()

    def activate_window(self, window_id: XWindowId) -> None:
        completed = self._run(["wmctrl", "-i", "-a", str(window_id)])
        if completed.returncode != 0:
            raise WindowToolError(f"wmctrl could not activate {window_id}: {completed.stderr.strip()}")

    def window_hints(self, window_id: XWindowId) -> XWindowHints:
        """Read on a connection of its own: an X connection is not thread-safe, and the service asks from several
        threads."""
        try:
            display = Xlib.display.Display(self.display)
        except _DISPLAY_OPEN_ERRORS as e:
            raise WindowToolError(f"could not open {self.display} to read the hints of {window_id}: {e}") from e
        try:
            return _read_window_hints(display, window_id)
        except _DISPLAY_READ_ERRORS as e:
            raise WindowToolError(f"could not read the hints of {window_id}: {e}") from e
        finally:
            # Closing flushes, which raises on a connection the server already dropped (the stack ending).
            with contextlib.suppress(OSError, Xlib.error.ConnectionClosedError):
                display.close()

    def maximize_window(self, window_id: XWindowId) -> None:
        completed = self._run(["wmctrl", "-i", "-r", str(window_id), "-b", _WMCTRL_MAXIMIZE_ACTION])
        if completed.returncode != 0:
            raise WindowToolError(f"wmctrl could not maximize {window_id}: {completed.stderr.strip()}")

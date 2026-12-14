import socket
import threading

import pytest
from inline_snapshot import snapshot

from screen.data_types import XWindowHints
from screen.errors import WindowToolError
from screen.primitives import XWindowId
from screen.windows import DisplayWindowTools
from screen.windows import NORMAL_WINDOW_TYPE
from screen.windows import decode_window_role
from screen.windows import find_window
from screen.windows import is_browser_main_window
from screen.windows import is_filling_display
from screen.windows import parse_wmctrl_list
from screen.windows import window_id_from_tool_output

_WMCTRL_OUTPUT = """\
0x01400003  0 1234   0    0    1920 28   xfce4-panel.Xfce4-panel  box xfce4-panel
0x02200007 -1 0      0    0    1920 1080 xfdesktop.Xfdesktop  box Desktop
0x03400007  0 5678   120  80   800  600  xfce4-terminal.Xfce4-terminal  box josh@box: ~/workspace - Terminal
0x03600001  0 9012   400  300  150  100  xeyes.XEyes  box xeyes
this line does not fit
"""


def test_wmctrl_list_is_parsed_with_titles_that_hold_spaces() -> None:
    windows = parse_wmctrl_list(_WMCTRL_OUTPUT)
    assert [(window.id, window.window_class, window.title) for window in windows] == snapshot(
        [
            ("0x01400003", "xfce4-panel.Xfce4-panel", "xfce4-panel"),
            ("0x02200007", "xfdesktop.Xfdesktop", "Desktop"),
            ("0x03400007", "xfce4-terminal.Xfce4-terminal", "josh@box: ~/workspace - Terminal"),
            ("0x03600001", "xeyes.XEyes", "xeyes"),
        ]
    )
    terminal = windows[2]
    assert (terminal.desktop, terminal.pid, terminal.x, terminal.y, terminal.width, terminal.height) == (
        0,
        5678,
        120,
        80,
        800,
        600,
    )
    assert windows[1].desktop == -1


def test_empty_output_lists_no_windows() -> None:
    assert parse_wmctrl_list("") == []


def test_the_active_window_id_is_read_in_decimal_and_found_in_the_list_by_value() -> None:
    assert window_id_from_tool_output("") is None
    assert window_id_from_tool_output("not a number\n") is None
    window_id = window_id_from_tool_output("54525953\n")
    assert window_id == XWindowId("0x03400001")
    windows = parse_wmctrl_list(_WMCTRL_OUTPUT)
    found = find_window(windows, XWindowId("0x3400007"))
    assert found is not None and found.title == "josh@box: ~/workspace - Terminal"
    assert find_window(windows, XWindowId("0x0fffffff")) is None


def _hints(
    role: str | None = "browser",
    window_types: tuple[str, ...] = (NORMAL_WINDOW_TYPE,),
    is_transient: bool = False,
    states: tuple[str, ...] = (),
) -> XWindowHints:
    return XWindowHints(role=role, window_types=window_types, is_transient=is_transient, states=states)


def test_a_main_browser_window_is_told_by_its_role_its_type_and_belonging_to_no_other_window() -> None:
    assert is_browser_main_window(_hints())
    # A window that names no type is a normal one (the window manager reads it so).
    assert is_browser_main_window(_hints(window_types=()))
    # Chromium's pop-ups, app windows and DevTools windows carry another role, its task manager none.
    assert not is_browser_main_window(_hints(role="pop-up"))
    assert not is_browser_main_window(_hints(role=None))
    # A dialog is typed as one and belongs to the window it was opened from.
    assert not is_browser_main_window(_hints(window_types=("_NET_WM_WINDOW_TYPE_DIALOG",)))
    assert not is_browser_main_window(_hints(is_transient=True))
    assert not is_browser_main_window(
        _hints(role="GtkFileChooserDialog", window_types=("_NET_WM_WINDOW_TYPE_DIALOG",), is_transient=True)
    )


def test_a_window_fills_the_display_when_maximized_both_ways_or_fullscreen() -> None:
    assert not is_filling_display(_hints())
    assert not is_filling_display(_hints(states=("_NET_WM_STATE_MAXIMIZED_VERT", "_NET_WM_STATE_FOCUSED")))
    assert not is_filling_display(_hints(states=("_NET_WM_STATE_MAXIMIZED_HORZ",)))
    assert is_filling_display(
        _hints(states=("_NET_WM_STATE_MAXIMIZED_HORZ", "_NET_WM_STATE_MAXIMIZED_VERT", "_NET_WM_STATE_FOCUSED"))
    )
    assert is_filling_display(_hints(states=("_NET_WM_STATE_FULLSCREEN",)))


def test_a_window_role_is_read_from_either_text_encoding() -> None:
    assert decode_window_role(None) is None
    assert decode_window_role(b"browser") == "browser"
    assert decode_window_role("pop-up") == "pop-up"


def test_the_hints_of_a_window_on_a_display_that_is_not_there_are_a_window_tool_error() -> None:
    with pytest.raises(WindowToolError, match="could not open :4242 to read the hints of 0x04000003"):
        DisplayWindowTools(display=":4242").window_hints(XWindowId("0x04000003"))


def test_a_display_that_drops_the_connection_while_it_is_opened_is_a_window_tool_error() -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(10.0)

        def drop_the_connection() -> None:
            connection, _ = listener.accept()
            connection.close()

        dropping = threading.Thread(target=drop_the_connection, daemon=True)
        dropping.start()
        # An X display ``host:N`` is TCP port 6000 + N.
        display = f"127.0.0.1:{listener.getsockname()[1] - 6000}"
        with pytest.raises(WindowToolError, match=f"could not open {display} to read the hints of 0x04000003"):
            DisplayWindowTools(display=display).window_hints(XWindowId("0x04000003"))
        dropping.join()

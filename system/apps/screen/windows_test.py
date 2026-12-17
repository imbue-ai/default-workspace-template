import socket
import threading

import pytest
from inline_snapshot import snapshot

from mock_display_test import FakeDisplayServer
from screen.data_types import ActiveWindow
from screen.data_types import XWindowHints
from screen.errors import WindowToolError
from screen.primitives import XPropertyValue
from screen.primitives import XWindowId
from screen.windows import DisplayWindowTools
from screen.windows import NORMAL_WINDOW_TYPE
from screen.windows import active_window_id_from_property
from screen.windows import decode_window_role
from screen.windows import is_browser_main_window
from screen.windows import is_filling_display
from screen.windows import open_display_connection
from screen.windows import parse_wmctrl_list
from screen.windows import window_class_from_property
from screen.windows import window_title_from_property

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


@pytest.mark.parametrize("value", [None, (), (0,), b"54525953"])
def test_a_root_window_that_names_no_active_window_gives_no_id(value: XPropertyValue | None) -> None:
    assert active_window_id_from_property(value) is None


def test_the_active_window_id_is_spelled_as_the_window_list_spells_it() -> None:
    assert active_window_id_from_property((54525953,)) == XWindowId("0x03400001")
    assert active_window_id_from_property((0xFFFFFFFF,)) == XWindowId("0xffffffff")


def test_a_window_class_joins_its_instance_and_class_as_the_window_list_does() -> None:
    assert window_class_from_property(b"xfce4-terminal\0Xfce4-terminal\0") == "xfce4-terminal.Xfce4-terminal"
    assert window_class_from_property(b"tilion\0Tilion") == "tilion.Tilion"
    assert window_class_from_property(None) == ""
    assert window_class_from_property((1, 2)) == ""


def test_a_window_title_is_read_as_text_up_to_its_end() -> None:
    assert window_title_from_property("Caf\u00e9 \u2014 Terminal".encode()) == "Caf\u00e9 \u2014 Terminal"
    assert window_title_from_property(b"xeyes\0") == "xeyes"
    assert window_title_from_property(b" spaced out \n") == "spaced out"
    # Bytes that are not UTF-8 (an older client's Latin-1 name) still give a title.
    assert window_title_from_property(b"Caf\xe9") == "Caf\ufffd"
    assert window_title_from_property(None) == ""
    assert window_title_from_property((1,)) == ""


_TERMINAL_ID = "0x03400007"
_BROWSER_ID = "0x04000003"


def _server_with_windows() -> FakeDisplayServer:
    return FakeDisplayServer(
        root_properties={"_NET_ACTIVE_WINDOW": (int(_TERMINAL_ID, 16),)},
        window_properties={
            _TERMINAL_ID: {
                "WM_CLASS": b"xfce4-terminal\0Xfce4-terminal\0",
                "_NET_WM_NAME": "josh@box: ~/workspace \u2014 Terminal".encode(),
                "WM_NAME": b"josh@box: ~/workspace - Terminal",
            },
            _BROWSER_ID: {"WM_CLASS": b"tilion\0Tilion\0", "_NET_WM_NAME": b"Example Domain - Chromium"},
        },
    )


def _tools_on(server: FakeDisplayServer) -> DisplayWindowTools:
    return DisplayWindowTools(display=":4242", connect=server.connect)


def test_the_active_window_is_read_with_its_class_and_title_on_one_kept_connection() -> None:
    server = _server_with_windows()
    tools = _tools_on(server)
    assert tools.active_window() == ActiveWindow(
        id=XWindowId(_TERMINAL_ID),
        window_class="xfce4-terminal.Xfce4-terminal",
        title="josh@box: ~/workspace \u2014 Terminal",
    )
    server.root_properties["_NET_ACTIVE_WINDOW"] = (int(_BROWSER_ID, 16),)
    assert tools.active_window() == ActiveWindow(
        id=XWindowId(_BROWSER_ID), window_class="tilion.Tilion", title="Example Domain - Chromium"
    )
    assert (server.opened_count, server.closed_count) == (1, 0)


def test_a_window_with_only_the_older_name_is_titled_by_it_and_one_with_neither_has_no_title() -> None:
    server = _server_with_windows()
    del server.window_properties[_TERMINAL_ID]["_NET_WM_NAME"]
    tools = _tools_on(server)
    older = tools.active_window()
    assert older is not None and older.title == "josh@box: ~/workspace - Terminal"
    server.window_properties[_TERMINAL_ID] = {}
    bare = tools.active_window()
    assert bare == ActiveWindow(id=XWindowId(_TERMINAL_ID), window_class="", title="")


@pytest.mark.parametrize("root_properties", [{}, {"_NET_ACTIVE_WINDOW": (0,)}])
def test_an_empty_desktop_has_no_active_window_and_keeps_the_connection(
    root_properties: dict[str, XPropertyValue],
) -> None:
    server = _server_with_windows()
    server.root_properties = root_properties
    tools = _tools_on(server)
    assert tools.active_window() is None
    assert tools.active_window() is None
    assert (server.opened_count, server.closed_count) == (1, 0)


def test_an_active_window_that_closed_before_it_was_read_is_no_active_window() -> None:
    server = _server_with_windows()
    del server.window_properties[_TERMINAL_ID]
    tools = _tools_on(server)
    assert tools.active_window() is None
    # The window being gone is no fault of the connection, which goes on answering.
    server.root_properties["_NET_ACTIVE_WINDOW"] = (int(_BROWSER_ID, 16),)
    found = tools.active_window()
    assert found is not None and found.title == "Example Domain - Chromium"
    assert (server.opened_count, server.closed_count) == (1, 0)


def test_a_read_that_fails_drops_the_connection_and_the_next_one_reaches_the_new_server() -> None:
    server = _server_with_windows()
    tools = _tools_on(server)
    assert tools.active_window() is not None
    server.stop()
    with pytest.raises(WindowToolError, match="no longer answers"):
        tools.active_window()
    assert (server.opened_count, server.closed_count) == (1, 1)
    # While no server runs, every read fails at the open and keeps nothing.
    with pytest.raises(WindowToolError, match="could not open :4242"):
        tools.active_window()
    assert server.opened_count == 1
    server.start()
    found = tools.active_window()
    assert found is not None and found.id == XWindowId(_TERMINAL_ID)
    assert (server.opened_count, server.closed_count) == (2, 1)


def test_a_connection_left_from_a_server_that_restarted_fails_once_and_is_replaced() -> None:
    server = _server_with_windows()
    tools = _tools_on(server)
    assert tools.active_window() is not None
    server.stop()
    server.start()
    with pytest.raises(WindowToolError, match="no longer answers"):
        tools.active_window()
    assert tools.active_window() is not None
    assert (server.opened_count, server.closed_count) == (2, 1)


def test_dropping_the_connection_closes_it_and_the_next_read_opens_another() -> None:
    server = _server_with_windows()
    tools = _tools_on(server)
    # With nothing kept there is nothing to close.
    tools.drop_connection()
    assert (server.opened_count, server.closed_count) == (0, 0)
    assert tools.active_window() is not None
    tools.drop_connection()
    tools.drop_connection()
    assert (server.opened_count, server.closed_count) == (1, 1)
    server.stop()
    server.start()
    assert tools.active_window() is not None
    assert (server.opened_count, server.closed_count) == (2, 1)


def test_opening_a_display_that_is_not_there_is_a_window_tool_error() -> None:
    with pytest.raises(WindowToolError, match="could not open :4242"):
        open_display_connection(":4242")
    with pytest.raises(WindowToolError, match="could not open :4242"):
        DisplayWindowTools(display=":4242").active_window()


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

"""The browser's window and the Screen's size (docs/system/specs/screen/spec.md section 7.2) over the service fixture:
after every launch and after every applied size change the service has the window manager maximize the main windows
of the Chromium the fleet launched, and nothing else, at no other moment, never on a Screen of fixed size, and never
at the browser's or the Screen's expense when the window tools fail."""

import pytest
from flask.testing import FlaskClient

from mock_chromium_test import FIRST_FAKE_CHROMIUM_PID
from mock_chromium_test import FakeChromiumLauncher
from mock_window_tools_test import FakeWindowTools
from screen.browser_fleet import KEEPALIVE_SECONDS
from screen.data_types import BrowserLifecycle
from screen.data_types import DisplaySettings
from screen.data_types import Lifecycle
from screen.data_types import ScreenSize
from screen.data_types import VideoCodec
from screen.data_types import XWindow
from screen.data_types import XWindowHints
from screen.primitives import BrowserName
from screen.primitives import XWindowId
from screen.service import ScreenService
from screen.windows import MAXIMIZED_STATES
from screen.windows import NORMAL_WINDOW_TYPE
from screen.windows import is_filling_display
from testing import start_browser
from testing import start_service_stack
from testing import wait_for_browser_threads
from testing import wait_until

_MAIN_WINDOW_HINTS = XWindowHints(role="browser", window_types=(NORMAL_WINDOW_TYPE,), is_transient=False, states=())
_MAXIMIZED_MAIN_WINDOW_HINTS = XWindowHints(
    role="browser", window_types=(NORMAL_WINDOW_TYPE,), is_transient=False, states=tuple(sorted(MAXIMIZED_STATES))
)
_POP_UP_HINTS = XWindowHints(role="pop-up", window_types=(NORMAL_WINDOW_TYPE,), is_transient=False, states=())
_FILE_CHOOSER_HINTS = XWindowHints(
    role="GtkFileChooserDialog", window_types=("_NET_WM_WINDOW_TYPE_DIALOG",), is_transient=True, states=()
)
_HINTLESS = XWindowHints(role=None, window_types=(NORMAL_WINDOW_TYPE,), is_transient=False, states=())
_MAIN_WINDOW_ID = "0x04000003"
_RELAUNCHED_WINDOW_ID = "0x04200003"
# An auth sandbox's Screen (system/libs/auth_sandbox/sandbox/boot.sh).
_SIGN_IN_SCREEN = DisplaySettings(video_codec=VideoCodec.VP8, fixed_size=ScreenSize(width=1288, height=806, rate=60))
# The pid of a Chromium on the Screen that the fleet did not launch, as latchkey's sign-in browser is.
_FOREIGN_CHROMIUM_PID = 5123
_SIZE_REPORT = {"width": 1552, "height": 1080}


def _tools(service: ScreenService) -> FakeWindowTools:
    tools = service.window_tools
    assert isinstance(tools, FakeWindowTools)
    return tools


def _show(tools: FakeWindowTools, window_id: str, pid: int, hints: XWindowHints, window_class: str) -> None:
    """Put a window on the fake display the way a browser that ignored the maximize hint comes up: at the bounds its
    profile remembers, larger than the Screen."""
    tools.hints[window_id] = hints
    tools.windows.append(
        XWindow(
            id=XWindowId(window_id),
            desktop=0,
            pid=pid,
            x=-16,
            y=17,
            width=2560,
            height=1440,
            window_class=window_class,
            title="New Tab - Chromium",
        )
    )


def _show_main_window(tools: FakeWindowTools, window_id: str, pid: int) -> None:
    _show(tools, window_id, pid, _MAIN_WINDOW_HINTS, "tilion.Tilion")


def _start_browser_with_main_window(client: FlaskClient, service: ScreenService) -> str:
    """Launch the one browser with its main window on the display, and wait out what the launch does to it."""
    _show_main_window(_tools(service), _MAIN_WINDOW_ID, FIRST_FAKE_CHROMIUM_PID)
    name = start_browser(client, service)
    wait_for_browser_threads()
    return name


def _show_relaunched_main_window(tools: FakeWindowTools) -> None:
    """The display once the Chromium that ran is gone and the next one has come up: the first one's windows went with
    it, and the new one's main window is there."""
    tools.windows = []
    _show_main_window(tools, _RELAUNCHED_WINDOW_ID, FIRST_FAKE_CHROMIUM_PID + 1)


def _stop_and_start_browser_again(client: FlaskClient, service: ScreenService, name: str) -> None:
    """Stop the browser and start it again with the new Chromium's main window on the display, and wait out what the
    launch does to it."""
    assert client.post(f"/browsers/{name}/stop").get_json() == {"stopped": True}
    _show_relaunched_main_window(_tools(service))
    assert client.post(f"/browsers/{name}/start").get_json() == {"started": True}
    assert wait_until(lambda: service.fleet.get(BrowserName(name)).is_running)
    wait_for_browser_threads()


def test_a_launched_browsers_main_window_is_maximized(client: FlaskClient, service: ScreenService) -> None:
    _start_browser_with_main_window(client, service)
    tools = _tools(service)
    assert tools.maximized == [_MAIN_WINDOW_ID]
    assert is_filling_display(tools.hints[_MAIN_WINDOW_ID])


def test_a_main_window_that_comes_up_maximized_is_left_as_it_is(client: FlaskClient, service: ScreenService) -> None:
    tools = _tools(service)
    _show(tools, _MAIN_WINDOW_ID, FIRST_FAKE_CHROMIUM_PID, _MAXIMIZED_MAIN_WINDOW_HINTS, "tilion.Tilion")
    start_browser(client, service)
    wait_for_browser_threads()
    assert tools.hints_read == [_MAIN_WINDOW_ID]
    assert tools.maximized == []


def test_a_launch_waits_for_the_main_window_to_appear(client: FlaskClient, service: ScreenService) -> None:
    start_browser(client, service)
    tools = _tools(service)
    assert tools.maximized == []
    _show_main_window(tools, _MAIN_WINDOW_ID, FIRST_FAKE_CHROMIUM_PID)
    assert wait_until(lambda: tools.maximized == [_MAIN_WINDOW_ID])
    wait_for_browser_threads()
    assert tools.maximized == [_MAIN_WINDOW_ID]


@pytest.mark.parametrize("browser_fit_wait_seconds", [0.3])
def test_a_launch_gives_up_on_a_main_window_that_never_appears_and_does_not_keep_looking(
    client: FlaskClient, service: ScreenService, warning_messages: list[str]
) -> None:
    name = start_browser(client, service)
    wait_for_browser_threads()
    assert any("it has shown no main window" in message for message in warning_messages), warning_messages
    assert service.fleet.get(BrowserName(name)).is_running
    # A window that turns up after the wait is not this launch's any more: nothing polls for it.
    tools = _tools(service)
    _show_main_window(tools, _MAIN_WINDOW_ID, FIRST_FAKE_CHROMIUM_PID)
    for _ in range(2 * KEEPALIVE_SECONDS):
        service.fleet.tick()
    service.poll_title()
    assert tools.maximized == []


@pytest.mark.parametrize("browser_fit_wait_seconds", [0.3])
def test_a_main_window_the_window_manager_does_not_maximize_is_asked_for_again_until_the_wait_ends(
    client: FlaskClient, service: ScreenService, warning_messages: list[str]
) -> None:
    tools = _tools(service)
    tools.is_maximize_ignored = True
    name = _start_browser_with_main_window(client, service)
    assert len(tools.maximized) > 1 and set(tools.maximized) == {_MAIN_WINDOW_ID}
    expected = f"the window manager has not maximized {_MAIN_WINDOW_ID}"
    assert any(expected in message for message in warning_messages), warning_messages
    assert service.fleet.get(BrowserName(name)).is_running


@pytest.mark.parametrize("browser_fit_wait_seconds", [60.0])
def test_a_wait_for_the_main_window_ends_when_the_browser_stops(client: FlaskClient, service: ScreenService) -> None:
    name = start_browser(client, service)
    assert client.post(f"/browsers/{name}/stop").get_json() == {"stopped": True}
    wait_for_browser_threads()
    assert _tools(service).maximized == []


@pytest.mark.parametrize("browser_fit_wait_seconds", [60.0])
def test_a_wait_for_the_main_window_ends_when_the_browser_is_closed(
    client: FlaskClient, service: ScreenService
) -> None:
    name = start_browser(client, service)
    assert client.delete(f"/browsers/{name}").get_json() == {"closed": True}
    wait_for_browser_threads()
    assert _tools(service).maximized == []


def test_a_browser_relaunched_after_a_crash_is_maximized_again(
    client: FlaskClient, service: ScreenService, fake_chromium_launcher: FakeChromiumLauncher
) -> None:
    name = _start_browser_with_main_window(client, service)
    tools = _tools(service)
    browser = service.fleet.get(BrowserName(name))
    # Chromium dies (its window closed, or killed).
    fake_chromium_launcher.handles[0].alive = False
    for _ in range(2 * KEEPALIVE_SECONDS):
        service.fleet.tick()
    assert browser.lifecycle == BrowserLifecycle.CRASHED
    # The launch path starts it again, and the new Chromium opens at the bounds its profile saved.
    _show_relaunched_main_window(tools)
    assert client.post("/launch/browser", json={"client_id": "c1"}).status_code == 200
    assert wait_until(lambda: browser.is_running)
    wait_for_browser_threads()
    assert tools.maximized == [_MAIN_WINDOW_ID, _RELAUNCHED_WINDOW_ID]


def test_a_browser_started_again_after_a_stop_is_maximized_again(client: FlaskClient, service: ScreenService) -> None:
    name = _start_browser_with_main_window(client, service)
    _stop_and_start_browser_again(client, service, name)
    assert _tools(service).maximized == [_MAIN_WINDOW_ID, _RELAUNCHED_WINDOW_ID]


def test_a_browser_restored_with_the_stack_is_maximized_again(client: FlaskClient, service: ScreenService) -> None:
    name = _start_browser_with_main_window(client, service)
    tools = _tools(service)
    service.stack.stop("quit")
    _show_relaunched_main_window(tools)
    start_service_stack(service)
    assert wait_until(lambda: service.fleet.get(BrowserName(name)).is_running)
    wait_for_browser_threads()
    assert tools.maximized == [_MAIN_WINDOW_ID, _RELAUNCHED_WINDOW_ID]


def test_an_applied_size_change_maximizes_a_main_window_that_does_not_fill_the_screen(
    client: FlaskClient, service: ScreenService
) -> None:
    _start_browser_with_main_window(client, service)
    tools = _tools(service)
    tools.hints[_MAIN_WINDOW_ID] = _MAIN_WINDOW_HINTS
    answer = client.post("/api/screen-size", json=_SIZE_REPORT)
    assert answer.get_json()["applied"] is True
    assert tools.maximized == [_MAIN_WINDOW_ID, _MAIN_WINDOW_ID]
    assert is_filling_display(tools.hints[_MAIN_WINDOW_ID])
    # A window still maximized needs nothing at the next size: the window manager resizes it with the Screen.
    assert client.post("/api/screen-size", json={"width": 1280, "height": 720}).get_json()["applied"] is True
    assert tools.maximized == [_MAIN_WINDOW_ID, _MAIN_WINDOW_ID]


def test_a_window_unmaximized_by_hand_is_left_alone_until_the_next_resize_or_launch(
    client: FlaskClient, service: ScreenService
) -> None:
    name = _start_browser_with_main_window(client, service)
    tools = _tools(service)
    assert client.post("/api/screen-size", json=_SIZE_REPORT).get_json()["applied"] is True
    assert tools.maximized == [_MAIN_WINDOW_ID]
    # The person restores the window; the service's clocks, a raise, a new tab and a report of the size that already
    # stands all leave it restored.
    tools.hints[_MAIN_WINDOW_ID] = _MAIN_WINDOW_HINTS
    for _ in range(2 * KEEPALIVE_SECONDS):
        service.fleet.tick()
    service.poll_title()
    assert client.post("/launch/browser", json={"url": "https://example.com"}).status_code == 200
    assert tools.activated[-1] == _MAIN_WINDOW_ID
    assert client.post("/api/screen-size", json=_SIZE_REPORT).get_json()["applied"] is True
    wait_for_browser_threads()
    assert tools.maximized == [_MAIN_WINDOW_ID]
    assert not is_filling_display(tools.hints[_MAIN_WINDOW_ID])
    # The next applied size change is a moment the service sizes it at.
    assert client.post("/api/screen-size", json={"width": 1280, "height": 720}).get_json()["applied"] is True
    assert tools.maximized == [_MAIN_WINDOW_ID, _MAIN_WINDOW_ID]
    # And so is the next launch.
    tools.hints[_MAIN_WINDOW_ID] = _MAIN_WINDOW_HINTS
    _stop_and_start_browser_again(client, service, name)
    assert tools.maximized == [_MAIN_WINDOW_ID, _MAIN_WINDOW_ID, _RELAUNCHED_WINDOW_ID]


def test_only_the_main_windows_of_the_fleets_own_chromium_are_maximized(
    client: FlaskClient, service: ScreenService
) -> None:
    tools = _tools(service)
    second_main_window_id = "0x04000021"
    _show_main_window(tools, _MAIN_WINDOW_ID, FIRST_FAKE_CHROMIUM_PID)
    _show_main_window(tools, second_main_window_id, FIRST_FAKE_CHROMIUM_PID)
    # The fleet's Chromium also has a pop-up, a DevTools window (a pop-up to the window manager), a file chooser and
    # a window that names no role (its task manager).
    _show(tools, "0x04000030", FIRST_FAKE_CHROMIUM_PID, _POP_UP_HINTS, "tilion.Tilion")
    _show(tools, "0x04000031", FIRST_FAKE_CHROMIUM_PID, _POP_UP_HINTS, "devtools.Tilion")
    _show(tools, "0x04000032", FIRST_FAKE_CHROMIUM_PID, _FILE_CHOOSER_HINTS, "tilion.Tilion")
    _show(tools, "0x04000033", FIRST_FAKE_CHROMIUM_PID, _HINTLESS, "tilion.Tilion")
    # Other programs on the Screen: a terminal, and a Chromium the fleet did not launch.
    _show(tools, "0x05000001", 77, _HINTLESS, "xfce4-terminal.Xfce4-terminal")
    _show(tools, "0x06000003", _FOREIGN_CHROMIUM_PID, _MAIN_WINDOW_HINTS, "tilion.Tilion")
    start_browser(client, service)
    wait_for_browser_threads()
    assert tools.maximized == [_MAIN_WINDOW_ID, second_main_window_id]
    # A size change sizes the same two and no other, however the rest stand.
    tools.hints[_MAIN_WINDOW_ID] = _MAIN_WINDOW_HINTS
    tools.hints[second_main_window_id] = _MAIN_WINDOW_HINTS
    assert client.post("/api/screen-size", json=_SIZE_REPORT).get_json()["applied"] is True
    assert tools.maximized == [_MAIN_WINDOW_ID, second_main_window_id, _MAIN_WINDOW_ID, second_main_window_id]
    # Only the fleet's own Chromium windows were even asked for their hints.
    assert "0x05000001" not in tools.hints_read
    assert "0x06000003" not in tools.hints_read


@pytest.mark.parametrize("failing_call", ["list_windows", "window_hints", "maximize_window"])
def test_a_window_tool_failure_after_a_resize_is_logged_and_the_resize_stands(
    client: FlaskClient, service: ScreenService, warning_messages: list[str], failing_call: str
) -> None:
    name = _start_browser_with_main_window(client, service)
    tools = _tools(service)
    tools.hints[_MAIN_WINDOW_ID] = _MAIN_WINDOW_HINTS
    tools.failing_calls = {failing_call}
    answer = client.post("/api/screen-size", json=_SIZE_REPORT)
    assert answer.status_code == 200
    assert answer.get_json() == {
        "applied": True,
        "reason": None,
        "screen_size": {"width": 1552, "height": 1080, "rate": 60},
    }
    expected = f"Could not make the browser's windows fill the resized Screen: {failing_call}: refused"
    assert expected in warning_messages
    assert service.fleet.get(BrowserName(name)).is_running
    assert service.stack.lifecycle == Lifecycle.RUNNING


@pytest.mark.parametrize("browser_fit_wait_seconds", [0.3])
@pytest.mark.parametrize("failing_call", ["list_windows", "window_hints", "maximize_window"])
def test_a_window_tool_failure_after_a_launch_is_logged_and_the_browser_stays_up(
    client: FlaskClient, service: ScreenService, warning_messages: list[str], failing_call: str
) -> None:
    tools = _tools(service)
    tools.failing_calls = {failing_call}
    name = _start_browser_with_main_window(client, service)
    assert any(f"the window tools failed ({failing_call}: refused)" in message for message in warning_messages), (
        warning_messages
    )
    assert service.fleet.get(BrowserName(name)).is_running
    assert service.stack.lifecycle == Lifecycle.RUNNING
    assert client.get("/api/state").get_json()["chromium"]["state"] == "running"


@pytest.mark.parametrize("display_settings", [_SIGN_IN_SCREEN])
def test_a_screen_of_fixed_size_has_no_window_sized_by_the_service(
    client: FlaskClient, service: ScreenService
) -> None:
    tools = _tools(service)
    # The sign-in browser latchkey launched, and a browser of the fleet's own beside it: neither is touched.
    _show(tools, "0x06000003", _FOREIGN_CHROMIUM_PID, _MAIN_WINDOW_HINTS, "tilion.Tilion")
    name = _start_browser_with_main_window(client, service)
    report = client.post("/api/screen-size", json=_SIZE_REPORT).get_json()
    assert report["applied"] is False and report["reason"] == "fixed size"
    service.fit_browser_to_screen()
    service.fit_launched_browser_to_screen(BrowserName(name))
    assert tools.maximized == []
    assert tools.hints_read == []
    # Raising a window is not sizing it: the launch brings the fleet's browser to the front on this Screen too.
    assert set(tools.activated) == {_MAIN_WINDOW_ID}

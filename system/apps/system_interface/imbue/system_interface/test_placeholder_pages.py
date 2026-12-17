"""The pages the shell serves in place of a page it cannot show, driven in a real browser: the recovery page, for an
interface that is not built and for desktops that couldn't be loaded, asking an agent to repair it and opening a
terminal, and a stopped app's could-not-start page asking the shell that frames it for an agent. None needs the built
frontend: each is a string the backend serves."""

from pathlib import Path

import pytest
from playwright.sync_api import FrameLocator
from playwright.sync_api import Page
from playwright.sync_api import Route
from playwright.sync_api import expect
from workspace_layout.identity import ANONYMOUS_OWNER

from imbue.system_interface.recovery_page import DESKTOPS_RECOVERY_PATH
from imbue.system_interface.recovery_page import INTERFACE_NOT_BUILT_REPAIR_MESSAGE
from imbue.system_interface.recovery_page import RECOVERY_POLL_SECONDS
from imbue.system_interface.shell.desktops import DESKTOPS_FILENAME
from imbue.system_interface.shell.launches import LaunchPostOutcome
from imbue.system_interface.shell.port_parking import ParkedPageKind
from imbue.system_interface.shell.port_parking import ParkedPort
from imbue.system_interface.shell.port_parking import ParkingTarget
from imbue.system_interface.shell.port_parking import START_BUDGET_SPENT_PAGE_SENTENCE
from imbue.system_interface.shell.port_parking import could_not_start_request
from imbue.system_interface.shell.port_parking import parked_page_html
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import recovery_shell
from imbue.system_interface.testing import is_e2e_browser_installed
from imbue.system_interface.testing import serve_app

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not is_e2e_browser_installed(), reason="Playwright browsers not installed"),
]

# A workspace host: the placeholder derives an app's origin from the coordinate label in it (``*.localhost`` resolves
# to loopback in Chromium).
_COORDINATE: str = "host-abc123.localhost"

# The stand-in shell's greeting to the page it frames, called with the shell's id.
_GREET_FRAMED_PAGE: str = (
    "(shellId) => document.getElementById('app').contentWindow.postMessage("
    "{ type: 'shell:handshake', windowId: 'w', shellId, canReportBug: true }, '*')"
)
# The parked page's primary (filled slate) and secondary (outlined, on white) buttons, as the browser computes them.
_PRIMARY_BACKGROUND: str = "rgb(51, 65, 85)"
_SECONDARY_BACKGROUND: str = "rgb(255, 255, 255)"
# The stand-in shell's answer to an ask, called with the answer's fields.
_ANSWER_FRAMED_PAGE: str = (
    "(answer) => document.getElementById('app').contentWindow.postMessage("
    "Object.assign({ type: 'shell:ask-agent-result' }, answer), '*')"
)


def _parked_page(kind: ParkedPageKind, port: int) -> ParkedPort:
    return ParkedPort(
        app="docs",
        target=ParkingTarget(host="127.0.0.1", port=port),
        on_first_connection=lambda: kind,
        page_for=lambda answered: parked_page_html(answered, "Docs", "docs", None),
    )


def _framed_by_a_stand_in_shell(page: Page, port: int) -> FrameLocator:
    """The page parked at ``port`` in a frame of a stand-in for the shell, which keeps what the page posts."""
    page.set_content(
        "<script>window.received = [];"
        "window.addEventListener('message', (event) => window.received.push(event.data));</script>"
        f"<iframe id='app' src='http://127.0.0.1:{port}/'></iframe>"
    )
    return page.frame_locator("#app")


def test_the_not_built_page_asks_an_agent_and_frames_the_main_chat_and_a_terminal_session(
    tmp_path: Path, page: Page
) -> None:
    outcomes = [
        LaunchPostOutcome(status_code=500, body={"detail": "boom"}),
        LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-1"}),
    ]
    app, posts = recovery_shell(tmp_path, outcomes)
    with serve_app(app) as served:
        # The workspace's front door stamps every request it forwards with who sent it; a request under the
        # coordinate's host that carries none is refused.
        page.set_extra_http_headers(identity_headers(ANONYMOUS_OWNER))
        terminal_launches: list[str] = []
        page.on(
            "request",
            lambda request: terminal_launches.append(request.url)
            if request.method == "POST" and '"terminal"' in (request.post_data or "")
            else None,
        )
        page.goto(f"http://shell-z.{_COORDINATE}:{served.port}/")
        # The command and the terminal wait behind "See details"; the agent is the way out on the page.
        expect(page.locator("#repair-command")).not_to_be_visible()
        ask = page.locator("#ask-agent-button")
        expect(ask).to_have_text("Ask an agent to fix this")
        see_details = page.locator("#repair-details > summary")
        see_details.click()
        expect(page.locator("#repair-command")).to_be_visible()
        # The button asks in the main chat; the command is another way in, and the page says which.
        expect(
            page.get_by_text(
                "Run in a terminal, this starts a new chat with an agent and tells it what you are looking at, "
                "for when an agent can't be asked from this page:",
                exact=True,
            )
        ).to_be_visible()
        # Looking at the details opens no terminal session: that waits for the terminal's own section.
        page.wait_for_timeout(500)
        assert terminal_launches == []
        see_details.click()

        # While the launch is out the button says so and takes no second press; it comes back with the failure.
        held: list[Route] = []
        page.route("**/api/recovery/launch", lambda route: held.append(route))
        ask.click()
        expect(ask).to_have_text("Asking an agent…")
        expect(ask).to_be_disabled()
        expect(page.locator("#ask-agent-failure-message")).to_be_hidden()
        # The sync API hands the route over only while it is called.
        for _ in range(50):
            if held:
                break
            page.wait_for_timeout(100)
        (launch,) = held
        launch.continue_()
        page.unroute("**/api/recovery/launch")
        expect(ask).to_have_text("Ask an agent to fix this")
        expect(ask).to_be_enabled()
        # Once the ask failed, the way out is in the open: the command, and the terminal to run it in, opened.
        expect(page.locator("#ask-agent-failure-message")).to_have_text(
            "Couldn't ask an agent. You can start one yourself: run this command in the terminal below."
        )
        expect(page.locator("#repair-command")).to_be_visible()
        expect(page.locator("#terminal")).to_have_attribute(
            "src", f"http://terminal-x1.{_COORDINATE}:{served.port}/new"
        )
        expect(page.locator("#no-terminal")).to_be_hidden()
        assert len(terminal_launches) == 1
        # The page's one "See details" keeps only why the ask failed.
        expect(see_details).to_have_count(1)
        expect(page.locator("#ask-agent-failure-details")).not_to_be_visible()
        see_details.click()
        expect(page.locator("#ask-agent-failure-reason")).to_contain_text("Why the agent couldn't be asked:")
        expect(page.locator("#ask-agent-failure-sentence")).to_have_text("Couldn't ask an agent.")
        expect(page.locator("#ask-agent-failure-details")).to_contain_text("HTTP 502")
        expect(page.locator("#ask-agent-failure-details")).to_contain_text("boom")
        expect(page.locator("#repair-intro")).to_be_hidden()
        see_details.click()

        ask.click()
        expect(page.locator("#agent-started")).to_have_text("An agent is on it. Follow along below.")
        expect(page.locator("#agent-chat")).to_have_attribute(
            "src", f"http://helper-y2.{_COORDINATE}:{served.port}/?chat=agent-1"
        )
        expect(ask).to_be_hidden()
        expect(page.locator("#ask-agent-failure-reason")).to_be_hidden()
        assert [post.body for post in posts] == [
            {"target": "main_chat", "message": INTERFACE_NOT_BUILT_REPAIR_MESSAGE}
        ] * 2
        assert len(terminal_launches) == 1


def test_the_not_built_pages_terminal_says_why_it_did_not_open_and_opens_on_try_again(
    tmp_path: Path, page: Page
) -> None:
    """The shell's own reason waits behind "See details" rather than on the line, and Try again asks again."""
    app, _posts = recovery_shell(tmp_path, [])
    with serve_app(app) as served:
        page.set_extra_http_headers(identity_headers(ANONYMOUS_OWNER))
        refusals = ["the terminal app answered 500"]

        def refuse_the_first_terminal_launch(route: Route) -> None:
            if '"terminal"' in (route.request.post_data or "") and refusals:
                route.fulfill(status=502, json={"detail": refusals.pop()})
            else:
                route.continue_()

        page.route("**/api/recovery/launch", refuse_the_first_terminal_launch)
        page.goto(f"http://shell-z.{_COORDINATE}:{served.port}/")
        page.locator("#repair-details > summary").click()
        page.get_by_text("Open this workspace's terminal", exact=True).click()
        expect(page.locator("#terminal-failure-sentence")).to_have_text(
            "The workspace's terminal couldn't be opened here."
        )
        expect(page.locator("#terminal-failure-details")).to_be_hidden()
        expect(page.locator("#terminal-failure-details")).to_have_text("HTTP 502\nthe terminal app answered 500")
        # Its one button, filled in light on the dark page.
        expect(page.locator("#terminal-try-again")).to_have_css("background-color", "rgb(230, 232, 235)")
        page.locator("#terminal-try-again").click()
        expect(page.locator("#terminal")).to_have_attribute(
            "src", f"http://terminal-x1.{_COORDINATE}:{served.port}/new"
        )
        expect(page.locator("#terminal-failure")).to_be_hidden()


def test_the_not_built_page_says_there_is_no_terminal_beside_the_command_once_an_ask_failed(
    tmp_path: Path, page: Page
) -> None:
    app, _posts = recovery_shell(tmp_path, [LaunchPostOutcome(status_code=500, body={"detail": "boom"})])
    with serve_app(app) as served:
        page.set_extra_http_headers(identity_headers(ANONYMOUS_OWNER))
        # A direct hit on the loopback port names no workspace, so no terminal can be framed.
        page.goto(f"http://127.0.0.1:{served.port}/")
        page.locator("#ask-agent-button").click()
        expect(page.locator("#ask-agent-failure-message")).to_have_text(
            "Couldn't ask an agent. You can start one yourself: run this command in a terminal."
        )
        expect(page.locator("#repair-command")).to_be_visible()
        expect(page.locator("#no-terminal")).to_be_visible()
        expect(page.locator("#terminal-details")).to_be_hidden()


def test_the_desktops_recovery_page_falls_back_to_the_command_and_a_terminal_when_the_ask_is_refused_then_frames_the_chat(
    tmp_path: Path, page: Page
) -> None:
    outcomes = [
        LaunchPostOutcome(status_code=500, body={"detail": "boom"}),
        LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-2"}),
    ]
    app, posts = recovery_shell(tmp_path, outcomes)
    # A directory where the desktops file should be: the shell cannot seed the first desktop, so its read fails.
    (tmp_path / "state" / DESKTOPS_FILENAME).mkdir(parents=True)
    with serve_app(app) as served:
        page.set_extra_http_headers(identity_headers(ANONYMOUS_OWNER))
        page.goto(f"http://shell-z.{_COORDINATE}:{served.port}{DESKTOPS_RECOVERY_PATH}")
        expect(page.get_by_role("heading")).to_have_text("This workspace's desktops couldn't be loaded.")
        reload = page.get_by_role("button", name="Reload")
        expect(reload).to_be_visible()
        # The agent's button leads, filled in light on this dark page; Reload follows, edged in light.
        ask = page.get_by_role("button", name="Ask an agent to fix this")
        expect(ask).to_have_css("background-color", "rgb(230, 232, 235)")
        expect(reload).to_have_css("background-color", "rgba(0, 0, 0, 0)")
        expect(reload).to_have_css("border-top-color", "rgb(138, 146, 156)")
        # The failure's own details, the command and the terminal wait behind "See details".
        expect(page.locator("#failure-details")).not_to_be_visible()
        expect(page.locator("#repair-command")).not_to_be_visible()
        see_details = page.locator("#repair-details > summary")
        see_details.click()
        expect(page.locator("#failure-details")).to_contain_text("cannot write shell state file")
        expect(page.locator("#repair-command")).to_contain_text("This workspace's desktops couldn't be loaded.")
        see_details.click()

        ask = page.get_by_role("button", name="Ask an agent to fix this")
        ask.click()
        expect(page.locator("#ask-agent-failure-message")).to_have_text(
            "Couldn't ask an agent. You can start one yourself: run this command in the terminal below."
        )
        expect(ask).to_be_enabled()
        expect(page.locator("#repair-command")).to_be_visible()
        expect(page.locator("#terminal")).to_have_attribute(
            "src", f"http://terminal-x1.{_COORDINATE}:{served.port}/new"
        )
        # "See details" keeps the failure and why the agent couldn't be asked.
        see_details.click()
        expect(page.locator("#failure-details")).to_be_visible()
        expect(page.locator("#ask-agent-failure-details")).to_contain_text("boom")
        see_details.click()

        ask.click()
        expect(page.locator("#agent-started")).to_have_text("An agent is on it. Follow along below.")
        expect(page.locator("#agent-chat")).to_have_attribute(
            "src", f"http://helper-y2.{_COORDINATE}:{served.port}/?chat=agent-2"
        )
        expect(ask).to_be_hidden()
        assert len(posts) == 2
        for post in posts:
            assert post.body["target"] == "main_chat"
            assert post.body["message"].startswith(
                "/assist Imbue Studio showed the user this failure: This workspace's desktops couldn't be loaded."
                "\n\nDetails:\n```\ncannot write shell state file "
            )


def test_the_desktops_recovery_page_goes_back_to_the_desktop_on_its_own_once_they_load(
    tmp_path: Path, page: Page
) -> None:
    app, _posts = recovery_shell(tmp_path, [])
    unreadable = tmp_path / "state" / DESKTOPS_FILENAME
    unreadable.mkdir(parents=True)
    with serve_app(app) as served:
        page.set_extra_http_headers(identity_headers(ANONYMOUS_OWNER))
        page.clock.install()
        page.goto(f"http://127.0.0.1:{served.port}{DESKTOPS_RECOVERY_PATH}?solo=win-1")
        expect(page.get_by_role("heading")).to_have_text("This workspace's desktops couldn't be loaded.")
        # A poll while the read still fails leaves the page where it is.
        page.clock.run_for(RECOVERY_POLL_SECONDS * 1000)
        page.wait_for_timeout(300)
        assert page.url.endswith(f"{DESKTOPS_RECOVERY_PATH}?solo=win-1")

        unreadable.rmdir()
        page.clock.run_for(RECOVERY_POLL_SECONDS * 1000)
        # Back to the desktop (here the page served while the interface is not built), with the window's own query.
        page.wait_for_url(f"http://127.0.0.1:{served.port}/?solo=win-1")


def test_a_could_not_start_page_asks_the_shell_that_frames_it_for_an_agent(closed_port: int, page: Page) -> None:
    parked = _parked_page(ParkedPageKind.FAILED, closed_port)
    parked.start()
    try:
        framed = _framed_by_a_stand_in_shell(page, closed_port)
        expect(framed.get_by_role("heading")).to_have_text("Docs couldn't start.")
        try_again = framed.get_by_role("button", name="Try again", exact=True)
        expect(try_again).to_be_visible()
        # The first button is filled (primary) and the rest outlined (secondary), as on every failure surface.
        expect(try_again).to_have_css("background-color", _PRIMARY_BACKGROUND)
        # With no error log to show, "See details" waits for something to hold.
        expect(framed.get_by_text("See details", exact=True)).to_be_hidden()
        # Only a shell can ask an agent, so the button waits for its greeting.
        ask = framed.locator("#ask-agent")
        expect(ask).to_have_text("Ask an agent to look at it")
        expect(ask).to_be_hidden()
        page.evaluate(_GREET_FRAMED_PAGE, "shell-1")
        expect(ask).to_have_css("background-color", _SECONDARY_BACKGROUND)
        ask.click()
        page.wait_for_function("window.received.length > 0")
        (asked,) = page.evaluate("window.received")
        assert asked["type"] == "shell:ask-agent"
        assert asked["text"] == could_not_start_request("Docs", "docs")
        # The button says the ask is out and takes no second press until the shell answers this request.
        expect(ask).to_have_text("Asking an agent…")
        expect(ask).to_be_disabled()
        page.evaluate(_ANSWER_FRAMED_PAGE, {"requestId": "some-other-request", "isOpened": True})
        expect(ask).to_be_disabled()
        # A refused ask is the shell's to toast: the page gives the button back and draws nothing of it.
        page.evaluate(
            _ANSWER_FRAMED_PAGE,
            {
                "requestId": asked["requestId"],
                "isOpened": False,
                "failure": {"message": "Chat couldn't open that.", "details": "HTTP 500\nboom", "isHelpOwed": True},
            },
        )
        expect(ask).to_have_text("Ask an agent to look at it")
        expect(ask).to_be_enabled()
        expect(framed.get_by_text("Chat couldn't open that.")).to_have_count(0)
        expect(framed.get_by_role("button", name="Report a bug")).to_have_count(0)
        expect(framed.get_by_role("button", name="Draft it in a chat")).to_have_count(0)

        # The same shell greeting the page again (a window moved) leaves an ask out; a restarted shell gives it back.
        ask.click()
        page.wait_for_function("window.received.length === 2")
        page.evaluate(_GREET_FRAMED_PAGE, "shell-1")
        page.wait_for_timeout(300)
        expect(ask).to_be_disabled()
        page.evaluate(_GREET_FRAMED_PAGE, "shell-2")
        expect(ask).to_be_enabled()
        expect(ask).to_have_text("Ask an agent to look at it")
    finally:
        parked.release()


def test_a_page_whose_wake_budget_is_spent_offers_the_agent_and_no_try_again(closed_port: int, page: Page) -> None:
    """A press cannot start an app whose wake budget is spent, so the page keeps everything but Try again."""
    parked = _parked_page(ParkedPageKind.BUDGET_SPENT, closed_port)
    parked.start()
    try:
        framed = _framed_by_a_stand_in_shell(page, closed_port)
        expect(framed.get_by_role("heading")).to_have_text("Docs couldn't start.")
        expect(framed.get_by_text(START_BUDGET_SPENT_PAGE_SENTENCE, exact=True)).to_be_visible()
        expect(framed.get_by_role("button", name="Try again", exact=True)).to_have_count(0)

        ask = framed.get_by_role("button", name="Ask an agent to look at it")
        expect(ask).to_be_hidden()
        page.evaluate(_GREET_FRAMED_PAGE, "shell-1")
        # With no Try again, the agent's button leads, filled.
        expect(ask).to_have_css("background-color", _PRIMARY_BACKGROUND)
        ask.click()
        page.wait_for_function("window.received.length > 0")
        (asked,) = page.evaluate("window.received")
        assert asked["type"] == "shell:ask-agent"
        assert asked["text"] == could_not_start_request("Docs", "docs")
    finally:
        parked.release()

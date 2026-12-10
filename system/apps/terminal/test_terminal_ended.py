"""Browser: what a terminal window says when its terminal ended for a reason, or its page could not be served, in a
real Chromium.

The wrapper page frames the real patched ttyd client with the script dwt adds to it; with no ttyd behind it, the test
writes what a dispatch script would print straight into the client's terminal. The wrapper is itself framed by a
stand-in for the shell, and speaks to it through the shell's built app contract, which draws the shared failure state;
the stand-in keeps what the page posted.
"""

import base64
import gzip
import json
from collections.abc import Iterator
from typing import Final, Literal

import pytest
from app_manifest.registry import SHELL_APP_CONTRACT_PATH
from app_manifest.testing import (
    SHELL_HANDSHAKE_COUNTER_SCRIPT,
    answer_ask_agent,
    built_app_contract_source,
    shell_messages,
    shell_stand_in_page,
)
from playwright.sync_api import (
    Browser,
    BrowserContext,
    Frame,
    Locator,
    Page,
    Route,
    expect,
)
from terminal_app.dispatch import (
    ENDED_MISSING_FOLDER,
    ENDED_NOT_STARTED,
    ENDED_WITH_ERROR,
    load_ttyd_web_client,
)
from terminal_app.errors import TerminalAppError, TerminalStoreError, TmuxCommandError
from terminal_app.pages import (
    PAGE_KIT_STYLESHEET_NAME,
    PAGE_KIT_STYLESHEET_ROUTE,
    PageConfig,
    PageFailure,
    SessionPage,
    page_failure,
    render_failure_page,
    render_page,
)
from terminal_app.primitives import TerminalTitle, TmuxSessionName
from terminal_app.pty_page import TERMINAL_ENDED_OSC, add_pty_page_script

pytestmark = [pytest.mark.browser, pytest.mark.timeout(60)]

_WRAPPER_HOST: Final[str] = "terminal.test"
_PTY_LABEL: Final[str] = "pty"
_SHELL_URL: Final[str] = "http://shell.test/"
_WRAPPER_URL: Final[str] = f"http://{_WRAPPER_HOST}/?session=terminal-1"


def _wrapper_html(session: str) -> str:
    name = TmuxSessionName(session)
    page = SessionPage(
        name=name,
        title=TerminalTitle(f"Terminal {session.removeprefix('terminal-')}"),
        pty_path=f"/?arg=_&arg=session&arg={session}",
        pty_label=_PTY_LABEL,
    )
    return render_page(PageConfig(session=name, page=page))


@pytest.fixture
def desktop_context(module_browser: Browser) -> Iterator[BrowserContext]:
    context = module_browser.new_context(viewport={"width": 1024, "height": 768})
    yield context
    context.close()


def _serve(
    context: BrowserContext,
    wrapper_html: str,
    can_report_bug: bool = False,
    new_outcome: Literal["opened", "refused", "unanswered"] = "opened",
) -> list[str]:
    """Serve a shell stand-in saying ``can_report_bug`` and framing ``wrapper_html``, the real ttyd client, the shell's
    built contract and page kit, and the wrapper's ``new`` (opened, refused with a 500, or dropped unanswered, by
    ``new_outcome``) and session routes; answers the methods ``new`` was asked with."""
    client = add_pty_page_script(gzip.decompress(load_ttyd_web_client(None) or b""))
    contract_source = built_app_contract_source()
    page_kit = (SHELL_APP_CONTRACT_PATH.parent / PAGE_KIT_STYLESHEET_NAME).read_text()
    stand_in = shell_stand_in_page(_WRAPPER_URL, can_report_bug)
    launched: list[str] = []

    def answer(route: Route) -> None:
        url = route.request.url
        if url == _SHELL_URL:
            route.fulfill(content_type="text/html", body=stand_in)
        elif url == _WRAPPER_URL:
            route.fulfill(content_type="text/html", body=wrapper_html)
        elif url.startswith(f"http://{_PTY_LABEL}.{_WRAPPER_HOST}/?arg="):
            route.fulfill(content_type="text/html", body=client)
        elif url == f"http://{_WRAPPER_HOST}/_static/app_contract.js":
            route.fulfill(content_type="text/javascript", body=contract_source)
        elif url == f"http://{_WRAPPER_HOST}{PAGE_KIT_STYLESHEET_ROUTE}":
            route.fulfill(content_type="text/css", body=page_kit)
        elif url == f"http://{_WRAPPER_HOST}/new":
            launched.append(route.request.method)
            if new_outcome == "refused":
                route.fulfill(
                    status=500,
                    content_type="text/plain",
                    body="tmux refused new-session",
                )
            elif new_outcome == "unanswered":
                route.abort()
            else:
                route.fulfill(
                    content_type="application/json",
                    body=json.dumps({"path": "/?session=terminal-2"}),
                )
        elif url == f"http://{_WRAPPER_HOST}/api/sessions/terminal-2":
            body = {
                "name": "terminal-2",
                "title": "Terminal 2",
                "pty_path": "/?arg=_&arg=session&arg=terminal-2",
                "pty_label": _PTY_LABEL,
            }
            route.fulfill(content_type="application/json", body=json.dumps(body))
        else:
            route.fulfill(status=404, body="")

    context.route("**/*", answer)
    context.add_init_script(SHELL_HANDSHAKE_COUNTER_SCRIPT)
    return launched


def _open(context: BrowserContext) -> tuple[Page, Frame, Frame]:
    page = context.new_page()
    pty_url = f"http://{_PTY_LABEL}.{_WRAPPER_HOST}/?arg=_&arg=session&arg=terminal-1"
    # A framed wrapper points its pty only once the shell's handshake has said whether the window is viewed.
    with page.expect_event(
        "framenavigated", predicate=lambda frame: frame.url == pty_url
    ) as navigated:
        page.goto(_SHELL_URL)
    pty = navigated.value
    wrapper = page.frame(url=_WRAPPER_URL)
    assert wrapper is not None
    pty.wait_for_function(
        "window.term !== undefined && window.term.element !== undefined", timeout=5000
    )
    return page, wrapper, pty


def _print_end(pty: Frame, kind: str, detail: str) -> None:
    encoded = base64.b64encode(detail.encode()).decode()
    pty.evaluate(
        "(text) => new Promise((resolve) => term.write(text, resolve))",
        f"\x1b]{TERMINAL_ENDED_OSC};{kind};{encoded}\x07",
    )


def _ending(wrapper: Frame) -> Locator:
    """The shared failure state the wrapper draws in place of the terminal."""
    return wrapper.locator("#ended .failure-state")


def _expect_asked(page: Page, count: int) -> dict[str, object]:
    """The ``count``-th ``shell:ask-agent`` the page posted, once it has."""
    page.wait_for_function(
        f"window.shellMessages.filter((message) => message.type === 'shell:ask-agent').length === {count}"
    )
    return shell_messages(page, "shell:ask-agent")[count - 1]


def _refuse_ask(page: Page) -> None:
    """Answer the latest ask as refused with a failure that owes help, which the shell toasts itself."""
    answer_ask_agent(
        page,
        {
            "isOpened": False,
            "failure": {
                "message": "Chat couldn't open that.",
                "details": "HTTP 500",
                "isHelpOwed": True,
            },
        },
    )


def test_a_terminal_tmux_would_not_start_offers_try_again_and_an_agent_through_the_shared_failure_state(
    desktop_context: BrowserContext,
) -> None:
    _serve(desktop_context, _wrapper_html("terminal-1"), can_report_bug=True)
    page, wrapper, pty = _open(desktop_context)

    _print_end(pty, ENDED_NOT_STARTED, "no server running on /tmp/tmux-1000/default")

    ending = _ending(wrapper)
    expect(ending.locator(".failure-state-message")).to_have_text(
        "This terminal couldn't start. Try again."
    )
    expect(wrapper.locator("#pty")).to_be_hidden()
    ending.get_by_text("See details").click()
    expect(ending.locator(".see-details-text")).to_have_text(
        "no server running on /tmp/tmux-1000/default"
    )
    # The agent is the remedy: no Report a bug stands beside it, though the shell could open one.
    expect(ending.locator("button")).to_have_text(
        ["Try again", "Ask an agent to fix this"]
    )

    ending.get_by_role("button", name="Ask an agent to fix this").click()
    asked = _expect_asked(page, 1)
    # The shell toasts a refused ask, and the chat about the terminal takes it: neither is said on the message.
    assert "showsOutcome" not in asked and "delivery" not in asked
    task = str(asked["text"])
    assert task.startswith(
        "Imbue Studio showed the user this failure: The terminal terminal-1 couldn't start.\n\n"
    )
    assert "\n\nDetails:\n```\nno server running on /tmp/tmux-1000/default\n```" in task
    expect(ending.get_by_role("button", name="Asking an agent…")).to_be_disabled()
    _refuse_ask(page)
    expect(
        ending.get_by_role("button", name="Ask an agent to fix this")
    ).to_be_enabled()
    # A refused ask is not drawn under the ending.
    expect(wrapper.get_by_text("Chat couldn't open that.")).to_have_count(0)
    expect(ending.locator("button")).to_have_text(
        ["Try again", "Ask an agent to fix this"]
    )

    ending.get_by_role("button", name="Try again").click()
    expect(wrapper.locator("#ended")).to_be_hidden()
    expect(wrapper.locator("#pty")).to_be_visible()


def test_a_terminal_that_closed_with_an_error_offers_a_new_terminal_and_an_agent(
    desktop_context: BrowserContext,
) -> None:
    launched = _serve(desktop_context, _wrapper_html("terminal-1"), can_report_bug=True)
    page, wrapper, pty = _open(desktop_context)

    _print_end(pty, ENDED_WITH_ERROR, "lost server")

    ending = _ending(wrapper)
    expect(ending.locator(".failure-state-message")).to_have_text(
        "This terminal closed."
    )
    ending.get_by_text("See details").click()
    expect(ending.locator(".see-details-text")).to_have_text("lost server")
    # The surface's own way out leads, then the agent; no Report a bug stands beside it.
    expect(ending.locator("button")).to_have_text(
        ["Start a new terminal", "Ask an agent to fix this"]
    )

    ending.get_by_role("button", name="Ask an agent to fix this").click()
    task = str(_expect_asked(page, 1)["text"])
    assert task.startswith(
        "Imbue Studio showed the user this failure: The terminal terminal-1 closed with an error.\n\n"
    )
    assert "\n\nDetails:\n```\nlost server\n```" in task

    ending.get_by_role("button", name="Start a new terminal").click()
    expect(wrapper.locator("#ended")).to_be_hidden()
    assert launched == ["POST"]


def test_a_terminal_whose_folder_is_gone_says_so_and_starts_a_new_one_in_the_same_window(
    desktop_context: BrowserContext,
) -> None:
    launched = _serve(desktop_context, _wrapper_html("terminal-1"), can_report_bug=True)
    page, wrapper, pty = _open(desktop_context)

    _print_end(pty, ENDED_MISSING_FOLDER, "/data/gone")

    ending = _ending(wrapper)
    expect(ending.locator(".failure-state-message")).to_have_text(
        "This terminal couldn't open because its folder no longer exists."
    )
    ending.get_by_text("See details").click()
    expect(ending.locator(".see-details-text")).to_have_text("/data/gone")
    # Start a new terminal is the whole remedy: no agent and no bug report.
    expect(ending.locator("button")).to_have_text(["Start a new terminal"])

    ending.get_by_role("button", name="Start a new terminal").click()

    expect(wrapper.locator("#ended")).to_be_hidden()
    expect(wrapper.locator("#pty")).to_have_attribute(
        "src", f"http://{_PTY_LABEL}.{_WRAPPER_HOST}/?arg=_&arg=session&arg=terminal-2"
    )
    assert launched == ["POST"]
    page.wait_for_function(
        "window.shellMessages.some((message) => message.path === '/?session=terminal-2')"
    )
    locations = shell_messages(page, "shell:location")
    assert locations[-1] == {
        "type": "shell:location",
        "path": "/?session=terminal-2",
        "title": "Terminal 2",
    }


def _press_start_a_new_terminal_on_a_gone_folder(
    context: BrowserContext, new_outcome: Literal["refused", "unanswered"]
) -> tuple[Page, Frame, Locator]:
    """A terminal whose folder is gone, its "Start a new terminal" pressed and answered by ``new_outcome``: the page,
    the wrapper, and the toast that tells it."""
    _serve(
        context,
        _wrapper_html("terminal-1"),
        can_report_bug=True,
        new_outcome=new_outcome,
    )
    page, wrapper, pty = _open(context)
    _print_end(pty, ENDED_MISSING_FOLDER, "/data/gone")
    _ending(wrapper).get_by_role("button", name="Start a new terminal").click()
    toast = wrapper.locator("#toasts .toast")
    expect(toast).to_be_visible()
    return page, wrapper, toast


def _expect_folder_ending_as_it_was(wrapper: Frame) -> None:
    ending = _ending(wrapper)
    expect(ending.locator(".failure-state-message")).to_have_text(
        "This terminal couldn't open because its folder no longer exists."
    )
    expect(ending.locator("button")).to_have_text(["Start a new terminal"])


def test_a_new_terminal_that_could_not_be_opened_raises_a_toast_with_an_agent_and_leaves_the_ending_as_it_was(
    desktop_context: BrowserContext,
) -> None:
    page, wrapper, toast = _press_start_a_new_terminal_on_a_gone_folder(
        desktop_context, "refused"
    )

    expect(toast.locator(".toast-message")).to_have_text(
        "A new terminal couldn't be opened. Try again."
    )
    toast.get_by_text("See details").click()
    expect(toast.locator(".see-details-text")).to_have_text(
        "HTTP 500 tmux refused new-session"
    )
    # Start a new terminal is still on the page, so the toast carries no Try again of its own; the agent is the
    # remedy, with no Report a bug beside it.
    expect(toast.locator(".toast-actions button")).to_have_text(
        ["Ask an agent to fix this"]
    )
    _expect_folder_ending_as_it_was(wrapper)

    toast.get_by_role("button", name="Ask an agent to fix this").click()
    task = str(_expect_asked(page, 1)["text"])
    assert task.startswith(
        "Imbue Studio showed the user this failure: A new terminal couldn't be opened.\n\n"
    )
    assert "HTTP 500 tmux refused new-session" in task
    expect(toast.get_by_role("button", name="Asking an agent…")).to_be_disabled()
    _refuse_ask(page)
    # The ask hands the failure on and leaves the toast up; its close button takes it down.
    expect(toast.get_by_role("button", name="Ask an agent to fix this")).to_be_enabled()
    toast.get_by_role("button", name="Dismiss").click()
    expect(wrapper.locator("#toasts .toast")).to_have_count(0)
    _expect_folder_ending_as_it_was(wrapper)


def test_a_new_terminal_nothing_answered_raises_a_toast_saying_so_with_no_agent(
    desktop_context: BrowserContext,
) -> None:
    _page, wrapper, toast = _press_start_a_new_terminal_on_a_gone_folder(
        desktop_context, "unanswered"
    )

    expect(toast.locator(".toast-message")).to_have_text(
        "The workspace didn't answer. This may not have gone through."
    )
    expect(toast.locator(".toast-actions button")).to_have_count(0)
    _expect_folder_ending_as_it_was(wrapper)


def test_a_toast_paints_over_an_overlay_opened_after_it(
    desktop_context: BrowserContext,
) -> None:
    _page, wrapper, toast = _press_start_a_new_terminal_on_a_gone_folder(
        desktop_context, "refused"
    )
    # An overlay put on the page later (a dialog's scrim, on the page kit's overlay layer) comes after the toast's
    # host in the page, so at an equal layer it would paint over the toast.
    wrapper.evaluate(
        """() => {
            const scrim = document.createElement("div");
            scrim.id = "scrim";
            scrim.style.cssText = "position: fixed; inset: 0; z-index: var(--layer-overlay)";
            document.body.append(scrim);
        }"""
    )
    trigger = toast.locator(".see-details > summary")
    box = trigger.bounding_box()
    assert box is not None

    # A real press where the trigger is drawn lands on whatever paints on top there.
    wrapper.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    expect(toast.locator(".see-details")).to_have_attribute("open", "")


def test_an_unknown_kind_from_the_pty_reads_as_a_terminal_that_closed(
    desktop_context: BrowserContext,
) -> None:
    _serve(desktop_context, _wrapper_html("terminal-1"))
    _page, wrapper, pty = _open(desktop_context)

    # Anything in the pty can print the sequence; a kind naming an Object member is not one of the endings.
    _print_end(pty, "constructor", "printed by a program")

    ending = _ending(wrapper)
    expect(ending.locator(".failure-state-message")).to_have_text(
        "This terminal closed."
    )
    expect(ending.locator("button")).to_have_text(
        ["Start a new terminal", "Ask an agent to fix this"]
    )


def test_an_ending_in_a_window_no_shell_frames_is_drawn_with_its_own_way_out_and_no_agent(
    desktop_context: BrowserContext,
) -> None:
    _serve(desktop_context, _wrapper_html("terminal-1"), can_report_bug=True)
    page = desktop_context.new_page()
    page.goto(_WRAPPER_URL)
    pty = page.frame(
        url=f"http://{_PTY_LABEL}.{_WRAPPER_HOST}/?arg=_&arg=session&arg=terminal-1"
    )
    assert pty is not None
    pty.wait_for_function(
        "window.term !== undefined && window.term.element !== undefined", timeout=5000
    )

    _print_end(pty, ENDED_NOT_STARTED, "no server running")

    ending = page.locator("#ended .failure-state")
    expect(ending.locator(".failure-state-message")).to_have_text(
        "This terminal couldn't start. Try again."
    )
    expect(ending.locator("button")).to_have_text(["Try again"])


def _open_failure_page(
    context: BrowserContext, failure: PageFailure, can_report_bug: bool
) -> tuple[Page, Locator]:
    _serve(context, render_failure_page(failure), can_report_bug)
    page = context.new_page()
    page.goto(_SHELL_URL)
    wrapper = page.frame(url=_WRAPPER_URL)
    assert wrapper is not None
    wrapper.wait_for_function("window.shellHandshakes > 0")
    return page, wrapper.locator("#failed .failure-state")


def test_a_failure_page_for_unreadable_saved_terminals_asks_an_agent_through_the_shell(
    desktop_context: BrowserContext,
) -> None:
    error = TerminalStoreError(
        "the terminal store /x/instances.json is not valid JSON: x"
    )
    page, state = _open_failure_page(
        desktop_context, page_failure(error, "terminal-1"), can_report_bug=True
    )

    expect(state.locator(".failure-state-message")).to_have_text(
        "This workspace's saved terminals can't be read, so terminals can't open."
    )
    # The agent is the one remedy: a reload cannot help, and no Report a bug stands beside the ask.
    expect(state.locator("button")).to_have_text(["Ask an agent to fix this"])
    state.get_by_role("button", name="Ask an agent to fix this").click()

    asked = _expect_asked(page, 1)
    assert "showsOutcome" not in asked
    task = str(asked["text"])
    assert task.startswith(
        "Imbue Studio showed the user this failure: "
        "The Terminal app can't open terminals: it can't read this workspace's saved terminals."
    )
    assert "the terminal store /x/instances.json is not valid JSON: x\n```" in task
    expect(state.get_by_role("button", name="Asking an agent…")).to_be_disabled()
    _refuse_ask(page)
    expect(state.locator("button")).to_have_text(["Ask an agent to fix this"])
    expect(state.get_by_text("Chat couldn't open that.")).to_have_count(0)


def test_a_failure_page_while_tmux_does_not_answer_offers_only_try_again(
    desktop_context: BrowserContext,
) -> None:
    error = TmuxCommandError("tmux did not finish list-sessions within 5.0s")
    _page, state = _open_failure_page(
        desktop_context, page_failure(error, "terminal-1"), can_report_bug=True
    )

    expect(state.locator(".failure-state-message")).to_have_text(
        "Terminals aren't responding in this workspace right now. Try again in a moment."
    )
    # Every agent runs in the tmux server that is not answering, so none is offered, and no bug report either.
    expect(state.locator("button")).to_have_text(["Try again"])


def test_a_failure_page_that_owes_help_offers_try_again_and_an_agent(
    desktop_context: BrowserContext,
) -> None:
    failure = page_failure(TerminalAppError("unexpected"), "terminal-1")
    page, state = _open_failure_page(desktop_context, failure, can_report_bug=True)

    expect(state.locator("button")).to_have_text(
        ["Try again", "Ask an agent to fix this"]
    )
    state.get_by_role("button", name="Ask an agent to fix this").click()
    asked = _expect_asked(page, 1)
    assert "delivery" not in asked
    assert str(asked["text"]).startswith(
        "Imbue Studio showed the user this failure: The terminal terminal-1 couldn't be opened.\n\n"
    )


def test_a_failure_page_that_owes_help_with_no_agent_to_ask_offers_the_bug_report_in_its_place(
    desktop_context: BrowserContext,
) -> None:
    failure = PageFailure(
        message="This terminal couldn't be opened. Try again.",
        details="unexpected",
        is_retryable=True,
        agent_fix=None,
        is_help_owed=True,
        status=500,
    )
    page, state = _open_failure_page(desktop_context, failure, can_report_bug=True)

    expect(state.locator("button")).to_have_text(["Try again", "Report a bug"])
    expect(state.locator("button.report-bug svg")).to_have_count(1)
    state.get_by_role("button", name="Report a bug").click()
    page.wait_for_function(
        "window.shellMessages.some((message) => message.type === 'shell:report-bug')"
    )
    [reported] = shell_messages(page, "shell:report-bug")
    assert reported == {
        "type": "shell:report-bug",
        "message": "This terminal couldn't be opened. Try again.",
        "details": "unexpected",
    }


def test_a_failure_page_fills_the_window_with_its_failure_state_centred(
    desktop_context: BrowserContext,
) -> None:
    error = TmuxCommandError("tmux did not finish list-sessions within 5.0s")
    _page, state = _open_failure_page(
        desktop_context, page_failure(error, "terminal-1"), can_report_bug=True
    )
    expect(state.locator("button")).to_have_text(["Try again"])

    window_height = state.evaluate(
        "state => state.ownerDocument.defaultView.innerHeight"
    )
    state_box = state.bounding_box()
    message_box = state.locator(".failure-state-message").bounding_box()
    assert state_box is not None and message_box is not None

    # The state is the window's own height, so what it holds is centred in the window rather than in a box of its
    # own size.
    assert state_box["height"] == window_height
    assert message_box["y"] > window_height / 4


def test_a_failure_page_opened_on_its_own_offers_no_agent(
    desktop_context: BrowserContext,
) -> None:
    error = TerminalStoreError(
        "the terminal store /x/instances.json is not valid JSON: x"
    )
    _serve(
        desktop_context,
        render_failure_page(page_failure(error, "terminal-1")),
        can_report_bug=True,
    )
    page = desktop_context.new_page()

    page.goto(_WRAPPER_URL)

    state = page.locator("#failed .failure-state")
    expect(state.locator(".failure-state-message")).to_have_text(
        "This workspace's saved terminals can't be read, so terminals can't open."
    )
    expect(state.locator("button")).to_have_count(0)

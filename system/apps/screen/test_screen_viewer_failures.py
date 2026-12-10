"""Browser: the Screen's built viewer, framed by a stand-in for the shell, draws why the Screen stopped as the shared
in-page failure state (our sentence, the service's text behind "See details", Start, and "Ask an agent to fix this"
through the shell), leaves a refused ask to the shell, and raises a Start the service fails as a lasting toast while the
overlay stays as it was. A state that got no answer names the Screen, offers Try again, and shows no control for a
Screen it knows nothing about.

The service is stood in for by routes answering a crashed stack's state and a start that fails; the viewer's event
socket finds nothing and keeps retrying, which changes nothing here.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from typing import Final

import pytest
from playwright.sync_api import Browser
from playwright.sync_api import BrowserContext
from playwright.sync_api import Frame
from playwright.sync_api import Page
from playwright.sync_api import Route
from playwright.sync_api import expect

from app_manifest.testing import SHELL_HANDSHAKE_COUNTER_SCRIPT
from app_manifest.testing import answer_ask_agent
from app_manifest.testing import resend_shell_handshake
from app_manifest.testing import shell_messages
from app_manifest.testing import shell_stand_in_page

pytestmark = [pytest.mark.browser, pytest.mark.timeout(60)]

_STATIC_DIR: Final[Path] = Path(__file__).parent / "src" / "screen" / "static"
_SCREEN_ORIGIN: Final[str] = "http://screen.test"
_SHELL_URL: Final[str] = "http://shell.test/"
_CRASH_REASON: Final[str] = "screen-neko exited unexpectedly"

_CRASHED_STATE: Final[dict[str, Any]] = {
    "lifecycle": "stopped",
    "install_reason": None,
    "install_failure": None,
    "stop_reason": _CRASH_REASON,
    "stop_cause": "crashed",
    "title": "Screen",
    "video_id": "watch",
    "control": {
        "controller": "nobody",
        "human_pinned": False,
        "human_session_id": None,
        "human_name": None,
        "agent_id": None,
        "agent_name": None,
        "waiting": [],
        "idle_seconds": None,
        "idle_release_seconds": None,
    },
    "screen_size": None,
    "chromium": {"state": "absent", "name": None, "pending_url": None},
}

_REFUSED_ASK: Final[dict[str, Any]] = {
    "isOpened": False,
    "failure": {"message": "Chat couldn't open that. Try again.", "details": "HTTP 500\nboom", "isHelpOwed": True},
}


@pytest.fixture
def desktop_context(module_browser: Browser) -> Iterator[BrowserContext]:
    if not (_STATIC_DIR / "index.html").is_file():
        pytest.skip(
            f"the Screen's viewer is not built: no {_STATIC_DIR / 'index.html'} (`cd system && npm run build`)"
        )
    context = module_browser.new_context(viewport={"width": 1024, "height": 768})
    yield context
    context.close()


def _serve(context: BrowserContext, can_report_bug: bool, unanswered_state_reads: int = 0) -> None:
    """The shell stand-in saying ``can_report_bug``, the built viewer, a crashed stack's state (after the first
    ``unanswered_state_reads`` reads of it get the front door's own 503), and a start that fails in the service."""
    stand_in = shell_stand_in_page(f"{_SCREEN_ORIGIN}/", can_report_bug)
    state_reads = 0

    def answer(route: Route) -> None:
        url = route.request.url
        if url == _SHELL_URL:
            route.fulfill(content_type="text/html", body=stand_in)
        elif url == f"{_SCREEN_ORIGIN}/":
            route.fulfill(content_type="text/html", body=(_STATIC_DIR / "index.html").read_text())
        elif url.startswith(f"{_SCREEN_ORIGIN}/assets/"):
            asset = _STATIC_DIR / url.removeprefix(f"{_SCREEN_ORIGIN}/")
            content_type = "text/css" if asset.suffix == ".css" else "text/javascript"
            route.fulfill(content_type=content_type, body=asset.read_bytes())
        elif url == f"{_SCREEN_ORIGIN}/api/state":
            nonlocal state_reads
            state_reads += 1
            if state_reads <= unanswered_state_reads:
                route.fulfill(status=503, content_type="text/plain", body="upstream connect error")
            else:
                route.fulfill(content_type="application/json", body=json.dumps(_CRASHED_STATE))
        elif url == f"{_SCREEN_ORIGIN}/api/start":
            route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"detail": "supervisord refused the start"}),
            )
        else:
            route.fulfill(status=404, body="")

    context.route("**/*", answer)
    context.add_init_script(SHELL_HANDSHAKE_COUNTER_SCRIPT)


def _open_unsettled(context: BrowserContext) -> tuple[Page, Frame]:
    page = context.new_page()
    page.goto(_SHELL_URL)
    viewer = page.frame(url=f"{_SCREEN_ORIGIN}/")
    assert viewer is not None
    # The handshake has been handled once the counter moved: what the overlay hides for want of it is hidden for that.
    viewer.wait_for_function("window.shellHandshakes > 0", timeout=10000)
    return page, viewer


def _open(context: BrowserContext) -> tuple[Page, Frame]:
    page, viewer = _open_unsettled(context)
    expect(viewer.locator(".failure-state-message")).to_have_text("The Screen stopped unexpectedly.")
    return page, viewer


def test_a_crash_offers_start_and_an_agent_and_leaves_a_refused_ask_to_the_shell(
    desktop_context: BrowserContext,
) -> None:
    _serve(desktop_context, can_report_bug=True)
    page, viewer = _open(desktop_context)
    failure = viewer.locator("[data-screen-overlay] .failure-state")
    expect(failure.locator(".see-details pre")).to_have_text(_CRASH_REASON)
    expect(failure.locator("button")).to_have_text(["Start", "Ask an agent to fix this"])

    failure.locator(".ask-agent-to-fix").click()
    page.wait_for_function("window.shellMessages.some((message) => message.type === 'shell:ask-agent')")
    answer_ask_agent(page, _REFUSED_ASK)

    expect(failure.locator(".ask-agent-to-fix")).to_have_text("Ask an agent to fix this")
    expect(failure.locator("button")).to_have_text(["Start", "Ask an agent to fix this"])
    expect(viewer.locator("body")).not_to_contain_text("Chat couldn't open that.")
    [asked] = shell_messages(page, "shell:ask-agent")
    assert "delivery" not in asked
    assert "The Screen stopped unexpectedly." in str(asked["text"])
    assert _CRASH_REASON in str(asked["text"])
    assert shell_messages(page, "shell:report-bug") == []


def test_an_ask_stays_pending_while_the_same_shell_greets_again_and_settles_when_it_answers(
    desktop_context: BrowserContext,
) -> None:
    _serve(desktop_context, can_report_bug=True)
    page, viewer = _open(desktop_context)
    ask = viewer.locator("[data-screen-overlay] .failure-state .ask-agent-to-fix")
    ask.click()
    expect(ask).to_have_text("Asking an agent…")

    resend_shell_handshake(page)
    viewer.wait_for_function("window.shellHandshakes > 1")
    expect(ask).to_have_text("Asking an agent…")
    expect(ask).to_be_disabled()

    answer_ask_agent(page, {"isOpened": True})
    expect(ask).to_have_text("Ask an agent to fix this")


def test_a_failed_start_is_a_lasting_toast_and_the_overlay_stays_as_it_was(desktop_context: BrowserContext) -> None:
    _serve(desktop_context, can_report_bug=True)
    page, viewer = _open(desktop_context)
    viewer.locator("[data-screen-overlay] .failure-state-action").click()

    toast = viewer.locator("[data-toast].toast--lasting")
    expect(toast.locator(".toast-message")).to_have_text("The Screen couldn't start. Try again.")
    expect(toast.locator(".see-details pre")).to_have_text("HTTP 500\nsupervisord refused the start")
    expect(toast.locator(".toast-action")).to_have_text(["Ask an agent to fix this"])
    expect(viewer.locator(".failure-state-message")).to_have_text("The Screen stopped unexpectedly.")
    expect(viewer.locator("[data-screen-overlay] .failure-state button")).to_have_text(
        ["Start", "Ask an agent to fix this"]
    )

    toast.locator(".ask-agent-to-fix").click()
    page.wait_for_function("window.shellMessages.some((message) => message.type === 'shell:ask-agent')")
    [asked] = shell_messages(page, "shell:ask-agent")
    assert "The Screen couldn't start." in str(asked["text"])
    assert "supervisord refused the start" in str(asked["text"])
    assert _CRASH_REASON in str(asked["text"])


def test_a_state_nothing_answered_names_the_screen_and_try_again_loads_it(desktop_context: BrowserContext) -> None:
    _serve(desktop_context, can_report_bug=True, unanswered_state_reads=1)
    _page, viewer = _open_unsettled(desktop_context)
    failure = viewer.locator("[data-screen-overlay] .failure-state")
    expect(failure.locator(".failure-state-message")).to_have_text(
        "The Screen couldn't load. The workspace didn't answer. Try again in a moment."
    )
    expect(failure.locator("button")).to_have_text(["Try again"])
    expect(viewer.locator("[data-screen-agent-overlay]")).to_be_hidden()
    expect(viewer.locator("[data-screen-take-control]")).to_be_hidden()
    expect(viewer.locator("[data-screen-return-control]")).to_be_hidden()

    failure.locator(".failure-state-action").click()

    expect(viewer.locator(".failure-state-message")).to_have_text("The Screen stopped unexpectedly.")
    expect(viewer.locator("[data-screen-overlay] .failure-state button")).to_have_text(
        ["Start", "Ask an agent to fix this"]
    )

"""Browser: a preview frame's page answering for the user, in a real Chromium.

The real wrapper server is loaded at ``sketch.localhost``, which Chromium resolves to loopback and treats as a
secure context, so it sends the fetch metadata the server checks, as it does for a workspace's own origins. The
framed page is a stub served by request routing at the inner app's sibling origin; its controls marked
``data-not-built`` post what the scaffolded page script posts for one (build-app's ``test_scaffold_page_script.py``
runs the real script inside the real frame). The page kit is the shell's build, which the frame serves from the
repo root.
"""

import contextlib
import json
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import pytest
from app_registration import forward_port
from playwright.sync_api import Browser, BrowserContext, FloatRect, Page, Route, expect

from agents_shared import preview_wrapper_server
from agents_shared.preview_frame import (
    NOT_BUILT_HOVER_MESSAGE_TYPE,
    NOT_BUILT_MESSAGE_TYPE,
    FrameKind,
)
from agents_shared.testing import RecordingChatSender, running_wrapper, settled_box

pytestmark = [pytest.mark.browser, pytest.mark.timeout(30)]

_CHAT_ID: Final[str] = "chat-a"
_NOT_BUILT: Final[str] = "Not built yet: this sketch only shows how the app will look."
_REFUSAL: Final[str] = (
    "Could not reach the chat (the chat is being handed off). Say it in the chat instead."
)

_SKETCH_PAGE: Final[str] = """<!doctype html>
<html><body style="margin: 40px">
<button id="archive" data-not-built>Archive</button>
<button id="corner" data-not-built style="position: fixed; right: 0; bottom: 0">Corner</button>
<script>
for (const control of document.querySelectorAll("[data-not-built]")) {
  control.addEventListener("pointerenter", () => {
    const box = control.getBoundingClientRect();
    parent.postMessage({ type: HOVER, box: { left: box.left, top: box.top, width: box.width } }, "*");
  });
  control.addEventListener("pointerleave", () => parent.postMessage({ type: HOVER, box: null }, "*"));
  control.addEventListener("click", (event) => {
    parent.postMessage({ type: USED, x: event.clientX, y: event.clientY }, "*");
  });
}
</script></body></html>""".replace(
    "HOVER", json.dumps(NOT_BUILT_HOVER_MESSAGE_TYPE)
).replace("USED", json.dumps(NOT_BUILT_MESSAGE_TYPE))


def _refusing_sender() -> RecordingChatSender:
    return RecordingChatSender(
        result=preview_wrapper_server.ChatSendResult(
            False, "the chat is being handed off"
        )
    )


@pytest.fixture
def desktop_context(module_browser: Browser) -> Iterator[BrowserContext]:
    """A browser context the size of a desktop window."""
    context = module_browser.new_context(viewport={"width": 900, "height": 700})
    try:
        yield context
    finally:
        context.close()


@contextlib.contextmanager
def _frame_page(
    context: BrowserContext,
    tmp_path: Path,
    sender: RecordingChatSender,
    *,
    kind: FrameKind = FrameKind.MOCK,
) -> Generator[Page]:
    """The frame page of a frame of ``kind`` put up by ``_CHAT_ID``, opened in ``context`` and framing the stub
    page."""
    apps_file = tmp_path / "apps.toml"
    forward_port.register(
        apps_file, "inbox", "http://localhost:8301", is_icon_declined=True
    )
    label = preview_wrapper_server.registered_origin_label(apps_file, "inbox")
    assert label is not None
    with running_wrapper(
        apps_file, "inbox", kind=kind, chat_id=_CHAT_ID, send_to_chat=sender
    ) as url:
        port = urlsplit(url).port
        inner_origin = f"http://{label}.localhost:{port}"

        def serve_sketch_page(route: Route) -> None:
            route.fulfill(status=200, content_type="text/html", body=_SKETCH_PAGE)

        page = context.new_page()
        page.route(lambda target: target.startswith(inner_origin), serve_sketch_page)
        page.goto(f"http://sketch.localhost:{port}/")
        yield page


def test_the_frame_holds_the_app_with_no_text_but_its_answers_under_it(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        expect(page.locator("#confirm")).to_have_text("Looks good, build it")
        # The kit's stylesheet loaded: the confirming answer is the workspace's primary button.
        expect(page.locator("#confirm")).to_have_css(
            "height",
            page.evaluate(
                "getComputedStyle(document.documentElement).getPropertyValue('--control-md').trim()"
            ),
        )
        assert page.locator("body").inner_text().split() == [
            "Looks",
            "good,",
            "build",
            "it",
            "Request",
            "changes",
        ]
        stage = page.locator("#preview-frame").bounding_box()
        answers = page.locator("#confirm").bounding_box()
        assert stage is not None and answers is not None
        assert answers["y"] >= stage["y"] + stage["height"]
        assert page.title() == "UI Preview · Inbox"


def _box(page: Page, selector: str) -> FloatRect:
    box = page.locator(selector).bounding_box()
    assert box is not None, selector
    return box


def test_a_control_that_is_not_built_is_labelled_above_it_while_the_pointer_rests_on_it(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        archive.hover()

        expect(page.locator("#not-built-tip")).to_have_text("Not built yet")
        expect(page.locator("#not-built-tip")).to_be_visible()
        tip = _box(page, "#not-built-tip")
        control = archive.bounding_box()
        assert control is not None
        assert tip["y"] + tip["height"] <= control["y"]
        assert (
            abs((tip["x"] + tip["width"] / 2) - (control["x"] + control["width"] / 2))
            <= 1
        )

        page.mouse.move(5, 5)
        expect(page.locator("#not-built-tip")).to_be_hidden()


def test_using_a_control_that_is_not_built_says_so_by_the_click_and_the_callout_passes(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        archive.hover()
        expect(page.locator("#not-built-tip")).to_be_visible()
        control = archive.bounding_box()
        assert control is not None
        click_x, click_y = control["x"] + 10, control["y"] + 5
        page.mouse.click(click_x, click_y)

        expect(page.locator("#not-built-callout")).to_have_text(_NOT_BUILT)
        expect(page.locator("#not-built-callout")).to_be_visible()
        expect(page.locator("#not-built-tip")).to_be_hidden()
        callout = settled_box(page.locator("#not-built-callout"))
        assert abs(callout["x"] - (click_x + 12)) <= 1
        assert abs(callout["y"] - (click_y + 12)) <= 1
        expect(page.locator("#frame-toast")).to_be_hidden()

        expect(page.locator("#not-built-callout")).to_be_hidden(timeout=10_000)


def test_a_callout_by_the_windows_edge_stays_inside_the_window(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        page.frame_locator("#preview-frame").locator("#corner").click()

        expect(page.locator("#not-built-callout")).to_be_visible()
        callout = settled_box(page.locator("#not-built-callout"))
        assert page.viewport_size is not None
        assert callout["x"] + callout["width"] <= page.viewport_size["width"]
        assert callout["y"] + callout["height"] <= page.viewport_size["height"]


@pytest.mark.parametrize(
    ("kind", "label", "message", "status"),
    [
        (
            FrameKind.MOCK,
            "Looks good, build it",
            "Looks good, build it.",
            "Sent to the chat. Building the real app now.",
        ),
        (
            FrameKind.CHANGE,
            "Looks good, apply it",
            "Looks good, apply it.",
            "Sent to the chat. Applying the change now.",
        ),
    ],
    ids=["sketch", "change-preview"],
)
def test_looks_good_sends_the_confirmation_to_the_chat_that_put_the_frame_up(
    desktop_context: BrowserContext,
    tmp_path: Path,
    kind: FrameKind,
    label: str,
    message: str,
    status: str,
) -> None:
    sender = RecordingChatSender()

    with _frame_page(desktop_context, tmp_path, sender, kind=kind) as page:
        expect(page.locator("#confirm")).to_have_text(label)
        page.locator("#confirm").click()

        expect(page.locator("#frame-toast")).to_have_text(status)
        expect(page.locator("#confirm")).to_be_disabled()
        expect(page.locator("#request-changes")).to_be_disabled()
        expect(page.locator("#frame-toast")).to_be_hidden(timeout=10_000)
        expect(page.locator("#confirm")).to_be_disabled()

    assert sender.sends == [(_CHAT_ID, message, None)]


def test_a_send_the_chat_refused_stays_up_until_the_next_press_and_can_be_retried(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, _refusing_sender()) as page:
        page.locator("#confirm").click()

        expect(page.locator("#frame-toast")).to_have_text(_REFUSAL)
        expect(page.locator("#confirm")).to_be_enabled()
        page.wait_for_timeout(5_000)
        expect(page.locator("#frame-toast")).to_have_text(_REFUSAL)

        page.locator("#request-changes").click()
        expect(page.locator("#frame-toast")).to_have_text(
            "Tell the chat what you'd like changed."
        )
        expect(page.locator("#frame-toast")).to_be_hidden(timeout=10_000)


def test_a_not_built_callout_leaves_a_failed_sends_message_up(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    """A "Not built yet" callout after a refused send must not erase the instruction to answer in the chat."""
    with _frame_page(desktop_context, tmp_path, _refusing_sender()) as page:
        page.locator("#confirm").click()
        expect(page.locator("#frame-toast")).to_have_text(_REFUSAL)

        page.frame_locator("#preview-frame").locator("#archive").click()
        expect(page.locator("#not-built-callout")).to_be_visible()

        expect(page.locator("#frame-toast")).to_have_text(_REFUSAL)
        expect(page.locator("#frame-toast")).to_be_visible()


def test_someone_viewing_the_desktop_cannot_answer(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        # At the top level the page is its own parent, so it stands in for the shell.
        page.evaluate(
            "window.postMessage({ type: 'shell:handshake', isViewing: true }, '*')"
        )
        expect(page.locator("#confirm")).to_be_disabled()
        expect(page.locator("#request-changes")).to_be_disabled()

        page.evaluate(
            "window.postMessage({ type: 'shell:handshake', isViewing: false }, '*')"
        )
        expect(page.locator("#confirm")).to_be_enabled()
        expect(page.locator("#request-changes")).to_be_enabled()


def test_on_a_phone_the_frame_takes_the_phones_width_with_touch_sized_answers(
    phone_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(phone_context, tmp_path, RecordingChatSender()) as page:
        assert page.viewport_size is not None
        phone_width = page.viewport_size["width"]
        assert page.evaluate("innerWidth") == phone_width
        assert page.evaluate("document.documentElement.scrollWidth") <= phone_width
        stage_width = page.locator("#preview-frame").evaluate(
            "frame => frame.clientWidth"
        )
        sketch_width = (
            page.frame_locator("#preview-frame")
            .locator("#archive")
            .evaluate("() => innerWidth")
        )
        assert sketch_width == stage_width
        touch_height = page.evaluate(
            "parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--control-touch'))"
        )
        for answer in ("#request-changes", "#confirm"):
            box = page.locator(answer).bounding_box()
            assert box is not None
            assert box["x"] >= 0 and box["x"] + box["width"] <= phone_width
            assert box["height"] == touch_height

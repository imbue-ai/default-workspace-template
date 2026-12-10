"""Browser: a UI sketch's frame page answering for the user, in a real Chromium.

The real wrapper server is loaded at ``sketch.localhost``, which Chromium resolves to loopback and treats as a
secure context, so it sends the fetch metadata the server checks, as it does for a workspace's own origins. The
framed page is a stub served by request routing at the inner app's sibling origin; its control marked
``data-not-built`` posts what the scaffolded page script posts for one.
"""

import contextlib
from collections.abc import Generator
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import pytest
from app_registration import forward_port
from playwright.sync_api import Browser, Page, Route, expect

from agents_shared import preview_wrapper_server
from agents_shared.testing import RecordingChatSender, running_wrapper

pytestmark = [pytest.mark.browser, pytest.mark.timeout(30)]

_CHAT_ID: Final[str] = "chat-a"
_PHONE_WIDTH: Final[int] = 390

_SKETCH_PAGE: Final[str] = """<!doctype html>
<html><body><button id="archive" data-not-built>Archive</button><script>
document.getElementById("archive").addEventListener("click", () => {
  parent.postMessage({ type: "sketch:not-built" }, "*");
});
</script></body></html>"""


@contextlib.contextmanager
def _sketch_frame(
    browser: Browser,
    tmp_path: Path,
    sender: RecordingChatSender,
    *,
    is_phone: bool = False,
) -> Generator[Page]:
    """The frame page of a sketch made by ``_CHAT_ID``, loaded and framing the stub sketch page; with ``is_phone``,
    opened on its own in a phone's browser."""
    apps_file = tmp_path / "apps.toml"
    forward_port.register(
        apps_file, "inbox", "http://localhost:8301", is_icon_declined=True
    )
    label = preview_wrapper_server.registered_origin_label(apps_file, "inbox")
    assert label is not None
    with running_wrapper(
        apps_file, "inbox", chat_id=_CHAT_ID, send_to_chat=sender
    ) as url:
        port = urlsplit(url).port
        inner_origin = f"http://{label}.localhost:{port}"

        def serve_sketch_page(route: Route) -> None:
            route.fulfill(status=200, content_type="text/html", body=_SKETCH_PAGE)

        context = (
            browser.new_context(
                viewport={"width": _PHONE_WIDTH, "height": 844},
                is_mobile=True,
                has_touch=True,
            )
            if is_phone
            else browser.new_context()
        )
        try:
            page = context.new_page()
            page.route(
                lambda target: target.startswith(inner_origin), serve_sketch_page
            )
            page.goto(f"http://sketch.localhost:{port}/")
            yield page
        finally:
            context.close()


def test_using_a_control_that_is_not_built_says_so_in_the_frame(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _sketch_frame(module_browser, tmp_path, RecordingChatSender()) as page:
        page.frame_locator("#preview-frame").locator("#archive").click()

        expect(page.locator("#sketch-status")).to_have_text(
            "Not built yet: this sketch only shows how the app will look."
        )


def test_looks_good_sends_the_confirmation_to_the_chat_that_made_the_sketch(
    module_browser: Browser, tmp_path: Path
) -> None:
    sender = RecordingChatSender()

    with _sketch_frame(module_browser, tmp_path, sender) as page:
        page.locator("#build-it").click()

        expect(page.locator("#sketch-status")).to_have_text(
            "Sent to the chat. Building the real app now."
        )
        expect(page.locator("#build-it")).to_be_disabled()
        expect(page.locator("#request-changes")).to_be_disabled()

    assert sender.sends == [(_CHAT_ID, preview_wrapper_server.BUILD_IT_MESSAGE, None)]


def test_a_send_the_chat_refused_says_to_answer_in_the_chat_and_can_be_retried(
    module_browser: Browser, tmp_path: Path
) -> None:
    sender = RecordingChatSender(
        result=preview_wrapper_server.ChatSendResult(
            False, "the chat is being handed off"
        )
    )

    with _sketch_frame(module_browser, tmp_path, sender) as page:
        page.locator("#build-it").click()

        expect(page.locator("#sketch-status")).to_have_text(
            "Could not reach the chat (the chat is being handed off). "
            "Say it in the chat instead."
        )
        expect(page.locator("#build-it")).to_be_enabled()


def test_a_passing_notice_gives_way_to_what_the_send_last_said(
    module_browser: Browser, tmp_path: Path
) -> None:
    """A "Not built yet" notice after a refused send must not erase the instruction to answer in the chat."""
    refusal = "Could not reach the chat (the chat is being handed off). Say it in the chat instead."
    sender = RecordingChatSender(
        result=preview_wrapper_server.ChatSendResult(
            False, "the chat is being handed off"
        )
    )

    with _sketch_frame(module_browser, tmp_path, sender) as page:
        page.locator("#build-it").click()
        expect(page.locator("#sketch-status")).to_have_text(refusal)

        page.frame_locator("#preview-frame").locator("#archive").click()
        expect(page.locator("#sketch-status")).to_have_text(
            "Not built yet: this sketch only shows how the app will look."
        )

        expect(page.locator("#sketch-status")).to_have_text(refusal, timeout=10_000)
        expect(page.locator("#sketch-status")).to_be_visible()


def test_someone_viewing_the_desktop_cannot_answer_the_sketch(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _sketch_frame(module_browser, tmp_path, RecordingChatSender()) as page:
        # At the top level the page is its own parent, so it stands in for the shell.
        page.evaluate(
            "window.postMessage({ type: 'shell:handshake', isViewing: true }, '*')"
        )
        expect(page.locator("#build-it")).to_be_disabled()
        expect(page.locator("#request-changes")).to_be_disabled()

        page.evaluate(
            "window.postMessage({ type: 'shell:handshake', isViewing: false }, '*')"
        )
        expect(page.locator("#build-it")).to_be_enabled()
        expect(page.locator("#request-changes")).to_be_enabled()


def test_on_a_phone_the_frame_and_the_sketch_inside_it_take_the_phones_width(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _sketch_frame(
        module_browser, tmp_path, RecordingChatSender(), is_phone=True
    ) as page:
        assert page.evaluate("innerWidth") == _PHONE_WIDTH
        assert page.evaluate("document.documentElement.scrollWidth") <= _PHONE_WIDTH
        stage_width = page.locator("#preview-frame").evaluate(
            "frame => frame.clientWidth"
        )
        sketch_width = (
            page.frame_locator("#preview-frame")
            .locator("#archive")
            .evaluate("() => innerWidth")
        )
        assert sketch_width == stage_width
        for answer in ("#request-changes", "#build-it"):
            box = page.locator(answer).bounding_box()
            assert box is not None
            assert box["x"] >= 0 and box["x"] + box["width"] <= _PHONE_WIDTH

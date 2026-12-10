"""Browser: a preview frame's page answering for the user, in a real Chromium.

The real wrapper server is loaded at ``sketch.localhost``, which Chromium resolves to loopback and treats as a
secure context, so it sends the fetch metadata the server checks, as it does for a workspace's own origins. The
framed page is a stub served by request routing at the inner app's sibling origin; its control marked
``data-not-built`` posts what the scaffolded page script posts for one. The page kit is the shell's build, which
the frame serves from the repo root.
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
from agents_shared.preview_frame import FrameKind
from agents_shared.testing import RecordingChatSender, running_wrapper

pytestmark = [pytest.mark.browser, pytest.mark.timeout(30)]

_CHAT_ID: Final[str] = "chat-a"
_PHONE_WIDTH: Final[int] = 390
_NOT_BUILT: Final[str] = "Not built yet: this sketch only shows how the app will look."
_REFUSAL: Final[str] = (
    "Could not reach the chat (the chat is being handed off). Say it in the chat instead."
)

_SKETCH_PAGE: Final[str] = """<!doctype html>
<html><body><button id="archive" data-not-built>Archive</button><script>
document.getElementById("archive").addEventListener("click", () => {
  parent.postMessage({ type: "sketch:not-built" }, "*");
});
</script></body></html>"""


def _refusing_sender() -> RecordingChatSender:
    return RecordingChatSender(
        result=preview_wrapper_server.ChatSendResult(
            False, "the chat is being handed off"
        )
    )


@contextlib.contextmanager
def _frame_page(
    browser: Browser,
    tmp_path: Path,
    sender: RecordingChatSender,
    *,
    kind: FrameKind = FrameKind.MOCK,
    is_phone: bool = False,
) -> Generator[Page]:
    """The frame page of a frame of ``kind`` put up by ``_CHAT_ID``, loaded and framing the stub page; with
    ``is_phone``, opened on its own in a phone's browser."""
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

        context = (
            browser.new_context(
                viewport={"width": _PHONE_WIDTH, "height": 844},
                is_mobile=True,
                has_touch=True,
            )
            if is_phone
            else browser.new_context(viewport={"width": 900, "height": 700})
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


def test_the_frame_holds_the_app_with_no_text_but_its_answers_under_it(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _frame_page(module_browser, tmp_path, RecordingChatSender()) as page:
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


def test_using_a_control_that_is_not_built_says_so_and_the_notice_passes(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _frame_page(module_browser, tmp_path, RecordingChatSender()) as page:
        page.frame_locator("#preview-frame").locator("#archive").click()

        expect(page.locator("#frame-toast")).to_have_text(_NOT_BUILT)
        expect(page.locator("#frame-toast")).to_be_hidden(timeout=10_000)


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
    module_browser: Browser,
    tmp_path: Path,
    kind: FrameKind,
    label: str,
    message: str,
    status: str,
) -> None:
    sender = RecordingChatSender()

    with _frame_page(module_browser, tmp_path, sender, kind=kind) as page:
        expect(page.locator("#confirm")).to_have_text(label)
        page.locator("#confirm").click()

        expect(page.locator("#frame-toast")).to_have_text(status)
        expect(page.locator("#confirm")).to_be_disabled()
        expect(page.locator("#request-changes")).to_be_disabled()
        expect(page.locator("#frame-toast")).to_be_hidden(timeout=10_000)
        expect(page.locator("#confirm")).to_be_disabled()

    assert sender.sends == [(_CHAT_ID, message, None)]


def test_a_send_the_chat_refused_stays_up_until_the_next_press_and_can_be_retried(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _frame_page(module_browser, tmp_path, _refusing_sender()) as page:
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


def test_a_passing_notice_gives_way_to_what_the_send_last_said(
    module_browser: Browser, tmp_path: Path
) -> None:
    """A "Not built yet" notice after a refused send must not erase the instruction to answer in the chat."""
    with _frame_page(module_browser, tmp_path, _refusing_sender()) as page:
        page.locator("#confirm").click()
        expect(page.locator("#frame-toast")).to_have_text(_REFUSAL)

        page.frame_locator("#preview-frame").locator("#archive").click()
        expect(page.locator("#frame-toast")).to_have_text(_NOT_BUILT)

        expect(page.locator("#frame-toast")).to_have_text(_REFUSAL, timeout=10_000)
        expect(page.locator("#frame-toast")).to_be_visible()


def test_someone_viewing_the_desktop_cannot_answer(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _frame_page(module_browser, tmp_path, RecordingChatSender()) as page:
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
    module_browser: Browser, tmp_path: Path
) -> None:
    with _frame_page(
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
        touch_height = page.evaluate(
            "parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--control-touch'))"
        )
        for answer in ("#request-changes", "#confirm"):
            box = page.locator(answer).bounding_box()
            assert box is not None
            assert box["x"] >= 0 and box["x"] + box["width"] <= _PHONE_WIDTH
            assert box["height"] == touch_height

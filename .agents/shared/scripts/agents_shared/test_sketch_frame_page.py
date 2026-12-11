"""Browser: a preview frame's page answering for the user, and showing a rebuild in place, in a real Chromium.

The real wrapper server is loaded at ``sketch.localhost``, which Chromium resolves to loopback and treats as a
secure context, so it sends the fetch metadata the server checks, as it does for a workspace's own origins. The
framed page is a stub served by request routing at the inner app's sibling origin; its controls marked
``data-not-built`` post what the scaffolded page script posts for one (build-app's ``test_scaffold_page_script.py``
runs the real script inside the real frame). The page kit is the shell's build, which the frame serves from the repo
root. A rebuild is driven through its real record, with the chat app's word on the chat doing it stood in for.
"""

import contextlib
import json
from collections.abc import Generator
from pathlib import Path
from typing import Final

import pytest
from playwright.sync_api import BrowserContext, Locator, Page, Route, expect

from agents_shared import preview_wrapper_server
from agents_shared.preview_frame import (
    NOT_BUILT_HOVER_MESSAGE_TYPE,
    NOT_BUILT_MESSAGE_TYPE,
    REBUILDING_MARKER_FILENAME,
    FrameKind,
    RebuildingMarker,
    write_rebuilding_marker,
)
from agents_shared.testing import (
    RecordingChatSender,
    StubChatActivity,
    box_of,
    opened_frame_page,
    settled_box,
)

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
<button id="unleft" data-not-built data-leave-unreported>Unleft</button>
<script>
for (const control of document.querySelectorAll("[data-not-built]")) {
  control.addEventListener("pointerenter", () => {
    const box = control.getBoundingClientRect();
    parent.postMessage({ type: HOVER, box: { left: box.left, top: box.top, width: box.width } }, "*");
  });
  // A control marked data-leave-unreported stands in for a pointer that left the page without its leave events.
  if (!control.hasAttribute("data-leave-unreported")) {
    control.addEventListener("pointerleave", () => parent.postMessage({ type: HOVER, box: null }, "*"));
  }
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

    def serve_sketch_page(route: Route) -> None:
        route.fulfill(status=200, content_type="text/html", body=_SKETCH_PAGE)

    with opened_frame_page(
        context,
        tmp_path,
        serve_sketch_page,
        kind=kind,
        chat_id=_CHAT_ID,
        send_to_chat=sender,
    ) as page:
        yield page


def test_the_frame_holds_the_app_with_no_text_but_its_answers_under_it(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        expect(page.locator("#confirm")).to_have_text("Looks good, build it")
        # The kit's stylesheet loaded: the confirming answer is the workspace's small primary button.
        expect(page.locator("#confirm")).to_have_css(
            "height",
            page.evaluate(
                "getComputedStyle(document.documentElement).getPropertyValue('--control-sm').trim()"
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
        assert page.title() == "Sketch: Inbox"

        # The pale frame is 8px on all four sides, whatever title bar is over the window, and the answers sit
        # 8px inside it: 16px from the stage above and the window's left and bottom edges.
        viewport = page.viewport_size
        assert viewport is not None
        held = box_of(page.locator(".stage"))
        assert (held["x"], held["y"]) == (8, 8)
        assert held["x"] + held["width"] == viewport["width"] - 8
        expect(page.locator(".stage")).to_have_css("border-top-width", "1px")
        confirm = box_of(page.locator("#confirm"))
        assert confirm["x"] == 16
        assert confirm["y"] == held["y"] + held["height"] + 16
        assert confirm["y"] + confirm["height"] == viewport["height"] - 16


def test_a_control_that_is_not_built_is_labelled_above_it_while_the_pointer_rests_on_it(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        archive.hover()

        expect(page.locator("#not-built-tip")).to_have_text("Not built yet")
        expect(page.locator("#not-built-tip")).to_be_visible()
        tip = box_of(page.locator("#not-built-tip"))
        control = box_of(archive)
        assert tip["y"] + tip["height"] <= control["y"]
        assert (
            abs((tip["x"] + tip["width"] / 2) - (control["x"] + control["width"] / 2))
            <= 1
        )

        page.mouse.move(5, 5)
        expect(page.locator("#not-built-tip")).to_be_hidden()


def test_the_label_goes_once_the_pointer_is_on_the_frame_even_if_the_sketch_never_says_it_left(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    """A pointer that leaves the stage in one move can skip the sketch page's leave events."""
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        page.frame_locator("#preview-frame").locator("#unleft").hover()
        expect(page.locator("#not-built-tip")).to_be_visible()

        page.mouse.move(5, 5)

        expect(page.locator("#not-built-tip")).to_be_hidden()


def test_using_a_control_that_is_not_built_says_so_by_the_click_and_the_callout_passes(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _frame_page(desktop_context, tmp_path, RecordingChatSender()) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        archive.hover()
        expect(page.locator("#not-built-tip")).to_be_visible()
        control = box_of(archive)
        click_x, click_y = control["x"] + 10, control["y"] + 5
        page.mouse.click(click_x, click_y)

        expect(page.locator("#not-built-callout")).to_have_text(_NOT_BUILT)
        expect(page.locator("#not-built-callout")).to_be_visible()
        expect(page.locator("#not-built-tip")).to_be_hidden()
        callout = settled_box(page.locator("#not-built-callout"))
        assert abs(callout["x"] - (click_x + 12)) <= 1
        assert abs(callout["y"] - (click_y + 12)) <= 1
        expect(page.locator("#frame-toast")).to_be_hidden()

        # The callout stays for 2 seconds from the click. The page times it, so a slow test run cannot stretch it.
        shown_for = page.evaluate(
            """() => new Promise((resolve) => {
              const callout = document.getElementById("not-built-callout");
              const shownAt = performance.now();
              new MutationObserver(() => {
                if (callout.hidden) resolve(performance.now() - shownAt);
              }).observe(callout, { attributes: true, attributeFilter: ["hidden"] });
            })"""
        )
        assert 1000 <= shown_for <= 2100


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


_REBUILDING: Final[str] = "Rebuilding based on your feedback"
_STOPPED: Final[str] = "The rebuild stopped before it finished."
# The playing animations of the rebuild's loading animation: none once it is held still or hidden.
_RUNNING_FRAMES: Final[str] = (
    "() => document.getAnimations().filter((animation) =>"
    " animation.effect.target.closest('#rebuild-panel') && animation.playState === 'running').length"
)


class _VersionedSketch:
    """The framed page, whose heading says which version of the sketch is being served, counting its loads."""

    def __init__(self) -> None:
        self.version = 1
        self.load_count = 0

    def serve(self, route: Route) -> None:
        self.load_count += 1
        route.fulfill(
            status=200,
            content_type="text/html",
            body=f"<!doctype html><h1 id='version'>Version {self.version}</h1>",
        )


def _rebuild_record(tmp_path: Path) -> Path:
    """Where the test frame's rebuild is recorded."""
    return tmp_path / REBUILDING_MARKER_FILENAME


def _start_rebuild(tmp_path: Path, chat_id: str) -> None:
    write_rebuilding_marker(
        _rebuild_record(tmp_path), RebuildingMarker(chat_id=chat_id)
    )


def _end_rebuild(tmp_path: Path) -> None:
    _rebuild_record(tmp_path).unlink()


@contextlib.contextmanager
def _rebuildable_frame_page(
    context: BrowserContext,
    tmp_path: Path,
    sketch: _VersionedSketch,
    chats: StubChatActivity,
) -> Generator[Page]:
    with opened_frame_page(
        context,
        tmp_path,
        sketch.serve,
        kind=FrameKind.MOCK,
        chat_id=_CHAT_ID,
        send_to_chat=RecordingChatSender(),
        rebuilding_marker=_rebuild_record(tmp_path),
        is_chat_busy=chats,
    ) as page:
        yield page


def _sketch_heading(page: Page) -> Locator:
    return page.frame_locator("#preview-frame").locator("#version")


def test_a_rebuild_shows_the_loading_animation_in_place_and_the_next_round_loads_in_the_same_window(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    sketch = _VersionedSketch()
    chats = StubChatActivity({_CHAT_ID: True})
    with _rebuildable_frame_page(desktop_context, tmp_path, sketch, chats) as page:
        expect(_sketch_heading(page)).to_have_text("Version 1")
        # Gone if the window's own page is ever loaded again: the rebuild happens inside it.
        page.evaluate("window.sameFramePage = true")
        stage = box_of(page.locator(".stage"))

        _start_rebuild(tmp_path, _CHAT_ID)

        expect(page.locator("#rebuild-text")).to_have_text(_REBUILDING)
        # The status line stands in for the answers at their height, so the stage does not move.
        assert box_of(page.locator(".stage")) == stage
        expect(page.locator("#rebuild-panel")).to_be_visible()
        expect(page.locator("#confirm")).to_be_hidden()
        expect(page.locator("#request-changes")).to_be_hidden()
        expect(page.locator("#open-chat")).to_be_hidden()
        assert page.locator("#preview-frame").get_attribute("src") == "about:blank"
        animation = page.locator("#rebuild-panel .loading-animation")
        expect(animation).to_be_visible()
        assert page.evaluate(_RUNNING_FRAMES) == 6
        # Drawn in the colour of the text on the warning surface it stands on, which it inherits.
        assert animation.locator("path").first.evaluate(
            "path => getComputedStyle(path).stroke"
        ) == page.evaluate(
            "() => { const probe = document.createElement('i');"
            " probe.style.color = 'var(--color-content-on-warning)'; document.body.append(probe);"
            " const color = getComputedStyle(probe).color; probe.remove(); return color; }"
        )
        loads_while_rebuilding = sketch.load_count

        sketch.version = 2
        _end_rebuild(tmp_path)

        expect(_sketch_heading(page)).to_have_text("Version 2")
        expect(page.locator("#rebuild-panel")).to_be_hidden()
        expect(page.locator("#rebuild-status")).to_be_hidden()
        assert page.evaluate(_RUNNING_FRAMES) == 0
        expect(page.locator("#confirm")).to_be_visible()
        expect(page.locator("#confirm")).to_be_enabled()
        assert page.evaluate("window.sameFramePage") is True
        assert sketch.load_count == loads_while_rebuilding + 1


def test_a_rebuild_whose_chat_went_idle_says_it_stopped_and_brings_the_chat_back(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    chats = StubChatActivity({"chat-b": False})
    with _rebuildable_frame_page(
        desktop_context,
        tmp_path,
        _VersionedSketch(),
        chats,
    ) as page:
        page.evaluate(
            "window.toParent = []; addEventListener('message', (event) => toParent.push(event.data))"
        )
        _start_rebuild(tmp_path, "chat-b")

        expect(page.locator("#rebuild-text")).to_have_text(_STOPPED)
        expect(page.locator(".loading-animation")).to_have_attribute("data-still", "")
        assert page.evaluate(_RUNNING_FRAMES) == 0
        page.locator("#open-chat").click()
        # A message to the parent arrives on a later task, not within the click.
        page.wait_for_function(
            "() => toParent.some((data) => data.type === 'shell:message')"
        )
        focus_requests = page.evaluate(
            "toParent.filter((data) => data.type === 'shell:message').map((data) => data.message)"
        )
        assert focus_requests == [{"type": "minds:focus-chat", "chatId": "chat-b"}]

        # The chat picked the rebuild up again: it reads as going once more.
        chats.busy_by_chat["chat-b"] = True
        expect(page.locator("#rebuild-text")).to_have_text(_REBUILDING)
        expect(page.locator("#open-chat")).to_be_hidden()
        expect(page.locator(".loading-animation")).not_to_have_attribute(
            "data-still", ""
        )
        assert page.evaluate(_RUNNING_FRAMES) == 6


def test_a_window_opened_during_a_rebuild_never_loads_the_half_made_sketch(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    sketch = _VersionedSketch()
    _start_rebuild(tmp_path, _CHAT_ID)
    with _rebuildable_frame_page(
        desktop_context,
        tmp_path,
        sketch,
        StubChatActivity({_CHAT_ID: True}),
    ) as page:
        expect(page.locator("#rebuild-text")).to_have_text(_REBUILDING)
        # The page asks again only once it has acted on the last answer, so by the second
        # answer the first one's state has been shown.
        for _ in range(2):
            with page.expect_response(
                lambda response: response.url.endswith(
                    preview_wrapper_server.FRAME_STATE_PATH
                )
            ):
                pass
        assert sketch.load_count == 0

        _end_rebuild(tmp_path)

        expect(_sketch_heading(page)).to_have_text("Version 1")
        expect(page.locator("#confirm")).to_be_visible()

"""Browser: the script a scaffolded app serves on every page, as the generated runner carries it, in a real Chromium.

The page and the two shell modules the script imports are served by request routing; the modules are stubs, since
what is under test is the script's own handling of a control marked ``data-not-built``. On its own the page is at the
top level, so the script's ``window.parent`` is the page itself, which records what it is sent; framed, it is inside
the real UI sketch frame, which answers what the script reports.
"""

import ast
import contextlib
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import pytest
from agents_shared.preview_wrapper_server import registered_origin_label
from agents_shared.testing import RecordingChatSender, running_wrapper, settled_box
from app_registration import forward_port
from playwright.sync_api import Browser, Page, Route, expect

from build_app_skill import scaffold_flask_lib

pytestmark = [pytest.mark.browser, pytest.mark.timeout(30)]

_ORIGIN: Final[str] = "http://inbox-status.localhost"

_STUB_MODULE_BY_PATH: Final[dict[str, str]] = {
    "/_static/app_contract.js": "export function connectToShell() { return { location() {} }; }",
    "/_static/context_menu.js": "export function installElementContextMenu() {}",
}


def _scaffolded_page_script_body() -> str:
    """``SHELL_PAGE_SCRIPT_BODY`` as a scaffolded app's runner defines it."""
    source = scaffold_flask_lib._lib_runner(
        "inbox-status", "inbox_status", "inbox status dashboard", "Inbox status"
    )
    for node in ast.parse(source).body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "SHELL_PAGE_SCRIPT_BODY"
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("the scaffolded runner defines no SHELL_PAGE_SCRIPT_BODY")


def _page_html(script_body: str) -> str:
    return f"""<!doctype html>
<html><body>
<button id="archive" data-not-built><span id="archive-label">Archive</span></button>
<button id="tab">Tab</button>
<output id="posted"></output>
<output id="handled"></output>
<script>
window.addEventListener("message", (event) => {{
  if (event.data.type === "sketch:not-built") document.getElementById("posted").textContent += event.data.type;
}});
for (const id of ["archive", "tab"]) {{
  document.getElementById(id).addEventListener("click", () => {{
    document.getElementById("handled").textContent += id;
  }});
}}
</script>
<script type="module">{script_body}</script>
</body></html>"""


def _serving(page_html: str) -> Callable[[Route], None]:
    """A route handler serving ``page_html``, and the stub shell modules beside it."""

    def serve(route: Route) -> None:
        path = urlsplit(route.request.url).path
        module = _STUB_MODULE_BY_PATH.get(path)
        if module is not None:
            route.fulfill(status=200, content_type="text/javascript", body=module)
        else:
            route.fulfill(status=200, content_type="text/html", body=page_html)

    return serve


@contextlib.contextmanager
def _scaffolded_page(browser: Browser) -> Generator[Page]:
    page_html = _page_html(_scaffolded_page_script_body())
    context = browser.new_context()
    try:
        page = context.new_page()
        page.route(lambda url: url.startswith(_ORIGIN), _serving(page_html))
        page.goto(f"{_ORIGIN}/")
        yield page
    finally:
        context.close()


@contextlib.contextmanager
def _scaffolded_page_in_its_sketch_frame(
    browser: Browser, tmp_path: Path
) -> Generator[Page]:
    """The real UI sketch frame, framing a page that carries the scaffolded script."""
    apps_file = tmp_path / "apps.toml"
    forward_port.register(
        apps_file, "inbox-status", "http://localhost:8301", is_icon_declined=True
    )
    label = registered_origin_label(apps_file, "inbox-status")
    assert label is not None
    page_html = _page_html(_scaffolded_page_script_body())
    with running_wrapper(
        apps_file, "inbox-status", chat_id="chat-a", send_to_chat=RecordingChatSender()
    ) as url:
        port = urlsplit(url).port
        inner_origin = f"http://{label}.localhost:{port}"
        context = browser.new_context(viewport={"width": 900, "height": 700})
        try:
            page = context.new_page()
            page.route(
                lambda target: target.startswith(inner_origin),
                _serving(page_html),
            )
            page.goto(f"http://sketch.localhost:{port}/")
            yield page
        finally:
            context.close()


def test_only_a_control_marked_not_built_is_stopped_and_tells_the_frame(
    module_browser: Browser,
) -> None:
    with _scaffolded_page(module_browser) as page:
        page.locator("#tab").click()
        page.locator("#archive-label").click()

        # Messages arrive in order, so once the archive's has, a post for the tab would be here too.
        expect(page.locator("#posted")).to_have_text("sketch:not-built")
        expect(page.locator("#handled")).to_have_text("tab")


def test_in_its_frame_a_control_not_built_is_labelled_on_hover_and_answered_by_the_click(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _scaffolded_page_in_its_sketch_frame(module_browser, tmp_path) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        archive.hover()
        expect(page.locator("#not-built-tip")).to_be_visible()
        control = archive.bounding_box()
        assert control is not None
        page.mouse.click(control["x"] + 10, control["y"] + 5)

        expect(page.locator("#not-built-callout")).to_be_visible()
        expect(page.locator("#not-built-tip")).to_be_hidden()
        callout = settled_box(page.locator("#not-built-callout"))
        assert abs(callout["x"] - (control["x"] + 22)) <= 1
        assert abs(callout["y"] - (control["y"] + 17)) <= 1
        expect(page.frame_locator("#preview-frame").locator("#handled")).to_have_text(
            ""
        )


def test_in_its_frame_a_control_not_built_pressed_from_the_keyboard_is_answered_at_the_control(
    module_browser: Browser, tmp_path: Path
) -> None:
    with _scaffolded_page_in_its_sketch_frame(module_browser, tmp_path) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        expect(archive).to_be_visible()
        # The stage comes before the answers, so the first Tab reaches the sketch's first control.
        page.keyboard.press("Tab")
        expect(archive).to_be_focused()
        expect(page.locator("#not-built-tip")).to_be_visible()
        page.keyboard.press("Enter")

        expect(page.locator("#not-built-callout")).to_be_visible()
        control = archive.bounding_box()
        callout = settled_box(page.locator("#not-built-callout"))
        assert control is not None
        assert abs(callout["x"] - (control["x"] + 12)) <= 1
        assert abs(callout["y"] - (control["y"] + control["height"] + 12)) <= 1

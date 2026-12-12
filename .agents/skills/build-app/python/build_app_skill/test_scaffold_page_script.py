"""Browser: the script a scaffolded app serves on every page, as the generated runner carries it, in a real Chromium.

The page and the two shell modules the script imports are served by request routing; the modules are stubs, since
what is under test is the script's own handling of a control marked ``data-not-built``. On its own the page is at the
top level, so the script's ``window.parent`` is the page itself, which records what it is sent; framed, it is inside
the real UI sketch frame, which answers what the script reports.
"""

import ast
import contextlib
import json
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import pytest
from agents_shared.testing import (
    RecordingChatSender,
    box_of,
    opened_frame_page,
    settled_box,
)
from playwright.sync_api import Browser, BrowserContext, Page, Route, expect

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
    context: BrowserContext, tmp_path: Path
) -> Generator[Page]:
    """The real UI sketch frame, opened in ``context``, framing a page that carries the scaffolded script."""
    page_html = _page_html(_scaffolded_page_script_body())
    with opened_frame_page(
        context,
        tmp_path,
        _serving(page_html),
        chat_id="chat-a",
        send_to_chat=RecordingChatSender(),
    ) as page:
        yield page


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
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _scaffolded_page_in_its_sketch_frame(desktop_context, tmp_path) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        archive.hover()
        expect(page.locator("#not-built-tip")).to_be_visible()
        control = box_of(archive)
        click_x, click_y = control["x"] + 10, control["y"] + 5
        page.mouse.click(click_x, click_y)

        expect(page.locator("#not-built-callout")).to_be_visible()
        expect(page.locator("#not-built-tip")).to_be_hidden()
        callout = settled_box(page.locator("#not-built-callout"))
        assert abs(callout["x"] - (click_x + 12)) <= 1
        assert abs(callout["y"] - (click_y + 12)) <= 1
        expect(page.frame_locator("#preview-frame").locator("#handled")).to_have_text(
            ""
        )


def test_in_its_frame_a_control_not_built_pressed_from_the_keyboard_is_answered_at_the_control(
    desktop_context: BrowserContext, tmp_path: Path
) -> None:
    with _scaffolded_page_in_its_sketch_frame(desktop_context, tmp_path) as page:
        archive = page.frame_locator("#preview-frame").locator("#archive")
        expect(archive).to_be_visible()
        # The stage comes before the answers, so the first Tab reaches the sketch's first control.
        page.keyboard.press("Tab")
        expect(archive).to_be_focused()
        expect(page.locator("#not-built-tip")).to_be_visible()
        page.keyboard.press("Enter")

        expect(page.locator("#not-built-callout")).to_be_visible()
        control = box_of(archive)
        callout = settled_box(page.locator("#not-built-callout"))
        assert abs(callout["x"] - (control["x"] + 12)) <= 1
        assert abs(callout["y"] - (control["y"] + control["height"] + 12)) <= 1


_SKETCH_ROUTES_MODULE: Final[str] = scaffold_flask_lib._SKETCH_ROUTES_SOURCE.read_text()

# A sketch's own script: its made-up data, and three of the app's routes answered from it.
_SKETCH_SCRIPT: Final[str] = """
import { answerRoutes, respond } from "./sketch_routes.js";
const books = [{ id: "1", title: "Dune" }];
answerRoutes({
  "GET /api/books": ({ query }) => ({ books: books.filter((book) => book.title.includes(query.get("q") ?? "")) }),
  "POST /api/books": ({ body }) => {
    const book = { id: String(books.length + 1), ...body };
    books.push(book);
    return respond(201, book);
  },
  "DELETE /api/books/{id}": ({ params }) => {
    const index = books.findIndex((book) => book.id === params.id);
    if (index < 0) return respond(404, { detail: "no such book" });
    books.splice(index, 1);
    return respond(204);
  },
});
"""

# The page's script, written as the real page's is: it only ever asks the app's routes.
_ROUTE_CALLING_PAGE: Final[str] = """<!doctype html>
<html><body><output id="answers"></output>
<script type="module" src="/assets/sketch.js"></script>
<script type="module">
const answers = [];
const ask = async (method, path, body) => {
  const response = await fetch(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });
  answers.push([response.status, response.status === 204 ? null : await response.json()]);
};
await ask("POST", "/api/books", { title: "Emma" });
await ask("GET", "/api/books?q=Em");
await ask("DELETE", "/api/books/1");
await ask("DELETE", "/api/books/9");
await ask("GET", "/api/books");
await ask("GET", "/api/shelves");
const passedOn = await fetch(new Request("/api/shelves", { method: "POST", body: '{"name": "Hall"}' }));
answers.push([passedOn.status, await passedOn.json()]);
document.getElementById("answers").textContent = JSON.stringify(answers);
</script>
</body></html>"""


def test_a_sketchs_script_answers_the_routes_it_names_and_leaves_every_other_request_to_the_app(
    module_browser: Browser,
) -> None:
    def serve(route: Route) -> None:
        path = urlsplit(route.request.url).path
        if path == "/assets/sketch_routes.js":
            route.fulfill(
                status=200, content_type="text/javascript", body=_SKETCH_ROUTES_MODULE
            )
        elif path == "/assets/sketch.js":
            route.fulfill(
                status=200, content_type="text/javascript", body=_SKETCH_SCRIPT
            )
        elif path == "/api/shelves":
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {"served_by": "the app"}
                    if route.request.method == "GET"
                    else {"received": route.request.post_data}
                ),
            )
        else:
            route.fulfill(
                status=200, content_type="text/html", body=_ROUTE_CALLING_PAGE
            )

    context = module_browser.new_context()
    try:
        page = context.new_page()
        page.route(lambda url: url.startswith(_ORIGIN), serve)
        page.goto(f"{_ORIGIN}/")

        expect(page.locator("#answers")).not_to_be_empty()
        assert json.loads(page.locator("#answers").inner_text()) == [
            [201, {"id": "2", "title": "Emma"}],
            [200, {"books": [{"id": "2", "title": "Emma"}]}],
            [204, None],
            [404, {"detail": "no such book"}],
            [200, {"books": [{"id": "2", "title": "Emma"}]}],
            [200, {"served_by": "the app"}],
            # A request made with a Request object reaches the app with its body.
            [200, {"received": '{"name": "Hall"}'}],
        ]
    finally:
        context.close()

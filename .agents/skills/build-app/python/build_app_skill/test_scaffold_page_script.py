"""Browser: the script a scaffolded app serves on every page, as the generated runner carries it, in a real Chromium.

The page and the two shell modules the script imports are served by request routing; the modules are stubs, since
what is under test is the script's own handling of a control marked ``data-not-built``. The page is at the top level,
so the script's ``window.parent`` is the page itself, which records what it is sent.
"""

import ast
import contextlib
from collections.abc import Generator
from typing import Final

import pytest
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
  document.getElementById("posted").textContent += event.data.type;
}});
for (const id of ["archive", "tab"]) {{
  document.getElementById(id).addEventListener("click", () => {{
    document.getElementById("handled").textContent += id;
  }});
}}
</script>
<script type="module">{script_body}</script>
</body></html>"""


@contextlib.contextmanager
def _scaffolded_page(browser: Browser) -> Generator[Page]:
    page_html = _page_html(_scaffolded_page_script_body())

    def serve(route: Route) -> None:
        path = route.request.url.removeprefix(_ORIGIN)
        module = _STUB_MODULE_BY_PATH.get(path)
        if module is not None:
            route.fulfill(status=200, content_type="text/javascript", body=module)
        else:
            route.fulfill(status=200, content_type="text/html", body=page_html)

    context = browser.new_context()
    try:
        page = context.new_page()
        page.route(lambda url: url.startswith(_ORIGIN), serve)
        page.goto(f"{_ORIGIN}/")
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

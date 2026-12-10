"""The page Getting Started serves while its bundle is missing, framed by a stand-in shell in a real browser: its
"Ask an agent to rebuild it" asks the shell to rebuild it, and leaves a refused ask to the shell, which toasts it."""

import contextlib
import json
import shutil
from pathlib import Path
from typing import Final

import pytest
from flask import Flask
from playwright.sync_api import Browser
from playwright.sync_api import expect

from app_manifest.registry import SHELL_APP_CONTRACT_PATH
from getting_started.pages import build_pages_app
from getting_started.serving import serve_in_background
from getting_started.template_catalog import TemplateCatalogStore
from getting_started.testing import FakeTemplateCatalogFetcher

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[5]
_BUILT_CONTRACT: Final[Path] = _REPO_ROOT / SHELL_APP_CONTRACT_PATH

pytestmark = pytest.mark.browser

_FAILURE: Final[dict[str, object]] = {
    "message": "Chat couldn't open that. Try again.",
    "details": "HTTP 500\nboom",
    "isHelpOwed": True,
}

# The stand-in shell: it records what the page posts, greets the page when its contract module connects (as the shell
# does on a page's shell:capabilities) and refuses its ask, as a shell whose launch was refused does.
_SHELL_PAGE: Final[str] = """<!doctype html><html><body><script>
window.posted = [];
window.addEventListener("message", (event) => {
  window.posted.push(event.data);
  const frame = document.getElementById("page").contentWindow;
  if (event.source !== frame) return;
  if (event.data.type === "shell:capabilities") {
    frame.postMessage({ type: "shell:handshake", clientId: "c", windowId: "w", desktopId: "d", app: "getting-started",
      path: "/", shellId: "shell-1", canReportBug: __CAN_REPORT_BUG__ }, "*");
  } else if (event.data.type === "shell:ask-agent" && event.data.delivery !== "draft") {
    frame.postMessage({ type: "shell:ask-agent-result", requestId: event.data.requestId, isOpened: false,
      failure: __FAILURE__ }, "*");
  }
});
</script><iframe id="page" src="__PAGE_URL__"></iframe></body></html>"""


def test_the_ask_sends_the_rebuild_request_and_draws_nothing_of_a_refusal(
    tmp_path: Path, module_browser: Browser
) -> None:
    """The stand-in shell refuses the ask; the button comes back, and the page shows no failure of it."""
    if not _BUILT_CONTRACT.is_file():
        pytest.fail("The shell's app contract is not built: run `npm run build` in system/ first")
    contract_path = tmp_path / "app_contract.js"
    shutil.copyfile(_BUILT_CONTRACT, contract_path)
    store = TemplateCatalogStore(
        catalog_url="https://example.test/catalog.json",
        cache_path=tmp_path / "catalog.json",
        fetcher=FakeTemplateCatalogFetcher(),
    )
    with contextlib.ExitStack() as stack:
        app_server = stack.enter_context(
            serve_in_background("127.0.0.1", 0, build_pages_app(tmp_path / "static", store, contract_path))
        )
        shell = Flask(__name__)
        shell_page = (
            _SHELL_PAGE.replace("__CAN_REPORT_BUG__", "true")
            .replace("__FAILURE__", json.dumps(_FAILURE))
            .replace("__PAGE_URL__", f"http://127.0.0.1:{app_server.socket.getsockname()[1]}/")
        )
        shell.add_url_rule("/", "shell", lambda: shell_page)
        shell_port = stack.enter_context(serve_in_background("127.0.0.1", 0, shell)).socket.getsockname()[1]
        page = stack.enter_context(contextlib.closing(module_browser.new_context())).new_page()
        page.goto(f"http://localhost:{shell_port}/")
        framed = page.frame_locator("#page")
        # The shared failure state draws the ask once the shell greets the page.
        ask = framed.get_by_role("button", name="Ask an agent to rebuild it")
        expect(ask).to_be_visible()
        ask.click()
        page.wait_for_function("window.posted.some((message) => message.type === 'shell:ask-agent')")
        (asked,) = page.evaluate("window.posted.filter((message) => message.type === 'shell:ask-agent')")
        assert asked["text"] == (
            "Imbue Studio showed the user this failure: Getting Started isn't available right now.\n\n"
            "Details:\n```\nIts built files are missing. They are rebuilt with npm run build in system/.\n```\n\n"
            "Rebuild it so the page comes back, then tell the user what was wrong and what you changed."
        )
        expect(ask).to_be_enabled()
        expect(framed.get_by_text(str(_FAILURE["message"]))).to_have_count(0)
        expect(framed.get_by_role("button", name="Report a bug")).to_have_count(0)
        expect(framed.get_by_role("button", name="Draft it in a chat")).to_have_count(0)

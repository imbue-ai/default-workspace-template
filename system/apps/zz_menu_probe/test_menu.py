from collections.abc import Iterator
from threading import Thread

import pytest
from app_manifest.testing import built_shell_module_source
from imbue.app_sdk import shell_modules
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server
from zz_menu_probe.runner import app


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(shell_modules, "fetch_from_shell", built_shell_module_source)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.mark.browser
def test_the_real_menu_installs(served: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(served)
        page.wait_for_selector("html[data-element-context-menu]", state="attached", timeout=15000)
        browser.close()

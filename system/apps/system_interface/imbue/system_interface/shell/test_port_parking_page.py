"""The page a parked app answers with, drawn in a small panel. Its type scales down with the window's width, so its
words show whole in a page area of 260 by 180 pixels; the shell allows a window smaller still (the compact minimum),
where the page scrolls."""

import pytest
from playwright.sync_api import Page

from imbue.system_interface.shell.port_parking import ParkedPageKind
from imbue.system_interface.shell.port_parking import parked_page_html
from imbue.system_interface.testing import is_e2e_browser_installed

pytestmark = [
    pytest.mark.browser,
    pytest.mark.timeout(60),
    pytest.mark.skipif(not is_e2e_browser_installed(), reason="Playwright browsers not installed"),
]

_SMALL_PANEL_PAGE_WIDTH = 260
_SMALL_PANEL_PAGE_HEIGHT = 180

_OVERFLOW_SCRIPT = (
    "() => { const root = document.documentElement;"
    " return [root.scrollWidth - root.clientWidth, root.scrollHeight - root.clientHeight]; }"
)


@pytest.mark.parametrize("kind", list(ParkedPageKind))
def test_the_parked_page_shows_whole_in_a_small_panel_without_scrolling(page: Page, kind: ParkedPageKind) -> None:
    page.set_viewport_size({"width": _SMALL_PANEL_PAGE_WIDTH, "height": _SMALL_PANEL_PAGE_HEIGHT})
    page.set_content(parked_page_html(kind, "Weekly sales report", "weekly-sales-report"))
    assert page.evaluate(_OVERFLOW_SCRIPT) == [0, 0]

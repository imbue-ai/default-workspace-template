"""The page a parked app answers with, drawn in the smallest window the shell opens: the onboarding checklist's
260px-wide panel, whose page area is about 180px tall under its title bar."""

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

_OVERFLOW_SCRIPT = (
    "() => { const root = document.documentElement;"
    " return [root.scrollWidth - root.clientWidth, root.scrollHeight - root.clientHeight]; }"
)


@pytest.mark.parametrize("kind", list(ParkedPageKind))
def test_the_parked_page_fits_the_onboarding_checklists_window_without_scrolling(
    page: Page, kind: ParkedPageKind
) -> None:
    page.set_viewport_size({"width": 260, "height": 180})
    page.set_content(parked_page_html(kind, "Onboarding checklist", "onboarding-checklist"))
    assert page.evaluate(_OVERFLOW_SCRIPT) == [0, 0]

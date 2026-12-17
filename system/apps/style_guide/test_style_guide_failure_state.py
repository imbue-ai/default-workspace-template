"""The shared failure state as a browser lays it out, in its Mithril form (the Style Guide's page patterns) and its
plain-DOM form (the page kit sample, drawn by mountFailureState): jsdom lays nothing out, so it cannot see where a
trigger sits, how text aligns, or whether a button fits its container."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser
from playwright.sync_api import Locator
from playwright.sync_api import Page
from playwright.sync_api import Route

from app_manifest.failure_pages import WORKSPACE_FRONTEND_BUILD
from app_manifest.failure_pages import not_built_page_html
from style_guide_app.server import APP_DISPLAY_NAME
from style_guide_app.server import HEALTH_PATH

pytestmark = [pytest.mark.browser, pytest.mark.timeout(120, func_only=False)]

# A page whose only content is the failure state, as a page its server writes only to say what failed: a `<main>`
# with no height of its own.
_WHOLE_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Not built</title>
<link rel="stylesheet" href="/_static/workspace_theme.css"></head>
<body><main id="failed"></main>
<script type="module">
  import { mountFailureState } from "/_static/app_contract.js";
  const shell = { hasShell: () => false, askAgent: () => undefined, canReportBug: () => false, reportBug: () => undefined };
  mountFailureState(document.getElementById("failed"), shell, {
    failure: { message: "Docs isn't built.", details: "dist/index.html is missing", isHelpOwed: false },
    action: { label: "Reload", onclick: () => undefined },
    fillsWindow: true,
  });
</script></body></html>"""


@pytest.fixture
def page(module_browser: Browser) -> Iterator[Page]:
    page = module_browser.new_page(viewport={"width": 1280, "height": 800})
    try:
        yield page
    finally:
        page.close()


def _x_centre(locator: Locator) -> float:
    box = locator.bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2


def _top(locator: Locator) -> float:
    box = locator.bounding_box()
    assert box is not None
    return box["y"]


def _open_details_in_place(state: Locator) -> None:
    trigger = state.locator(".see-details > summary")
    before = _x_centre(trigger)
    trigger.click()
    assert state.locator(".see-details").get_attribute("open") is not None
    assert abs(_x_centre(trigger) - before) < 1
    assert state.locator(".see-details-text").evaluate("text => getComputedStyle(text).textAlign") == "left"


def test_see_details_in_a_centred_failure_state_stays_put_when_opened_and_reads_left_aligned(
    page: Page, style_guide_origin: str
) -> None:
    page.goto(style_guide_origin)
    _open_details_in_place(page.locator(".pattern-failure-state"))
    _open_details_in_place(page.locator(".pattern-failure-inverse"))

    page.goto(f"{style_guide_origin}/page-kit-sample")
    _open_details_in_place(page.locator("#failure-page .failure-state"))


def test_the_page_kits_see_details_draws_the_librarys_chevron_and_no_browser_marker(
    page: Page, style_guide_origin: str
) -> None:
    page.goto(f"{style_guide_origin}/page-kit-sample")
    trigger = page.locator("#failure-page .see-details > summary")
    trigger.wait_for()
    assert trigger.evaluate("summary => getComputedStyle(summary).display") == "inline-flex"
    chevron = trigger.evaluate(
        "summary => { const s = getComputedStyle(summary, '::before'); return [s.width, s.maskImage || s.webkitMaskImage]; }"
    )
    assert chevron[0] == "12px" and "M9 6l6 6-6 6" in chevron[1]


def _buttons_fit(container: Locator) -> None:
    box = container.bounding_box()
    assert box is not None
    buttons = container.locator("button")
    assert buttons.count() >= 2
    for index in range(buttons.count()):
        button = buttons.nth(index)
        button_box = button.bounding_box()
        assert button_box is not None
        assert button_box["x"] + button_box["width"] <= box["x"] + box["width"] + 0.5, button.inner_text()
        assert button.evaluate("b => b.scrollWidth <= b.clientWidth"), button.inner_text()


def test_the_inline_failure_state_fits_a_narrow_sidebar_and_keeps_one_row_when_wide(
    page: Page, style_guide_origin: str
) -> None:
    page.goto(style_guide_origin)
    _buttons_fit(page.locator(".pattern-failure-narrow"))
    wide = page.locator(".pattern-failure-inline button")
    tops = {round(_top(wide.nth(index))) for index in range(wide.count())}
    assert len(tops) == 1

    page.goto(f"{style_guide_origin}/page-kit-sample")
    page.locator("#failure-narrow button").first.wait_for()
    _buttons_fit(page.locator("#failure-narrow"))


def test_a_page_that_is_only_the_failure_state_centres_it_in_the_window(page: Page, style_guide_origin: str) -> None:
    def whole_page(route: Route) -> None:
        route.fulfill(status=200, content_type="text/html", body=_WHOLE_PAGE)

    page.route(f"{style_guide_origin}/whole-page-failure", whole_page)
    page.goto(f"{style_guide_origin}/whole-page-failure")
    message = page.locator(".failure-state-message")
    message.wait_for()
    state = page.locator(".failure-state").bounding_box()
    assert state is not None
    assert abs(state["y"] + state["height"] / 2 - 400) < 2


def test_the_not_built_page_centres_its_failure_state_in_the_window(page: Page, style_guide_origin: str) -> None:
    """Every app's not-built page is only the failure state, so it centres it, as the Style Guide serves it."""

    def not_built(route: Route) -> None:
        route.fulfill(
            status=200,
            content_type="text/html",
            body=not_built_page_html(APP_DISPLAY_NAME, WORKSPACE_FRONTEND_BUILD, HEALTH_PATH),
        )

    page.route(f"{style_guide_origin}/not-built-page", not_built)
    page.goto(f"{style_guide_origin}/not-built-page")
    page.locator(".failure-state-message").wait_for()
    state = page.locator(".failure-state").bounding_box()
    assert state is not None
    assert abs(state["y"] + state["height"] / 2 - 400) < 2
    assert abs(state["x"] + state["width"] / 2 - 640) < 2

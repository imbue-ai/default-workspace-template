"""How the shared components stack, in a real browser: jsdom lays nothing out, so it cannot see which element a
press lands on."""

import pytest
from playwright.sync_api import Browser
from playwright.sync_api import Page
from playwright.sync_api import expect

pytestmark = [pytest.mark.browser, pytest.mark.timeout(120, func_only=False)]


def _press_at_centre_of(page: Page, selector: str) -> None:
    """A real press where the element is drawn, which lands on whatever paints on top there."""
    box = page.locator(selector).bounding_box()
    assert box is not None
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def test_a_toast_raised_over_an_open_dialog_takes_presses_and_leaves_the_dialog_open(
    module_browser: Browser, style_guide_origin: str
) -> None:
    page = module_browser.new_page(viewport={"width": 1280, "height": 800})
    try:
        page.goto(style_guide_origin)
        page.locator("#open-notice").click()
        dialog = page.locator(".modal-card")
        expect(dialog).to_be_visible()
        # A failed save toasts while its dialog is still open: the demo's button raises one behind the scrim.
        page.locator("#show-lasting-toast").evaluate("button => button.click()")
        toast = page.locator(".page-toasts .toast--lasting")
        expect(toast).to_be_visible()
        # The toast rises into place: a press aimed while it moves lands beside its controls.
        toast.evaluate("toast => Promise.all(toast.getAnimations().map((animation) => animation.finished))")

        _press_at_centre_of(page, ".page-toasts .toast--lasting .see-details-toggle")

        expect(toast.locator("details")).to_have_attribute("open", "")
        expect(dialog).to_be_visible()

        # A press on the backdrop away from the toast still dismisses the dialog.
        page.mouse.click(40, 40)
        expect(dialog).to_have_count(0)
    finally:
        page.close()

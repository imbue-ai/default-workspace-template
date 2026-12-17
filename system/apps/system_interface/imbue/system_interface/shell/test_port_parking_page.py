"""The page a parked app answers with, as a browser draws it: whole in a small window, in the workspace's own type
and colours, and turning a spinner while the app starts. In a window smaller still, the page scrolls."""

from pathlib import Path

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

_SMALL_WINDOW_PAGE_WIDTH = 260
_SMALL_WINDOW_PAGE_HEIGHT = 180

_OVERFLOW_SCRIPT = (
    "() => { const root = document.documentElement;"
    " return [root.scrollWidth - root.clientWidth, root.scrollHeight - root.clientHeight]; }"
)

_TOKENS_CSS_PATH = Path(__file__).resolve().parents[5] / "libs" / "workspace_ui" / "src" / "tokens.css"

# What each part of the starting page wears: the element, the property, and the design token whose default it carries.
_STARTING_PAGE_TOKENS = (
    ("h1", "color", "--color-content-subtle"),
    ("h1", "fontFamily", "--font-sans"),
    ("h1", "fontSize", "--text-body"),
    ("h1", "lineHeight", "--text-body--line-height"),
    ("h1", "fontWeight", "--text-body--font-weight"),
    ("p", "color", "--color-content-subtlest"),
    ("p", "fontFamily", "--font-sans"),
    ("p", "fontSize", "--text-caption"),
    ("p", "lineHeight", "--text-caption--line-height"),
    ("p", "fontWeight", "--text-caption--font-weight"),
    (".spinner", "width", "--icon"),
    (".spinner", "height", "--icon"),
    (".spinner", "borderTopColor", "--color-content-subtlest"),
)

# The rows whose element does not carry its token's value, each as [selector, property, token, worn, expected]. The
# page is read first, as it is served (with no token defined, so its own fallbacks show); the tokens are loaded only
# then, and a probe resolves each one. Colours are compared as the pixels they paint, since a token may be written in
# another colour space than the page's fallback.
_TOKEN_MISMATCHES_SCRIPT = """
([rows, tokensCss]) => {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  const comparable = (property, value) => {
    if (!property.toLowerCase().includes("color")) return value;
    context.clearRect(0, 0, 1, 1);
    context.fillStyle = value;
    context.fillRect(0, 0, 1, 1);
    return Array.from(context.getImageData(0, 0, 1, 1).data).join(",");
  };
  const worn = rows.map(([selector, property]) =>
    comparable(property, getComputedStyle(document.querySelector(selector))[property]),
  );
  const sheet = document.createElement("style");
  sheet.textContent = tokensCss;
  document.head.appendChild(sheet);
  return rows
    .map(([selector, property, token], index) => {
      const probe = document.createElement("div");
      probe.style[property] = `var(${token})`;
      document.body.appendChild(probe);
      const expected = comparable(property, getComputedStyle(probe)[property]);
      probe.remove();
      return [selector, property, token, worn[index], expected];
    })
    .filter((row) => row[3] !== row[4]);
}
"""


@pytest.mark.parametrize("kind", list(ParkedPageKind))
def test_the_parked_page_shows_whole_in_a_small_window_without_scrolling(page: Page, kind: ParkedPageKind) -> None:
    page.set_viewport_size({"width": _SMALL_WINDOW_PAGE_WIDTH, "height": _SMALL_WINDOW_PAGE_HEIGHT})
    page.set_content(parked_page_html(kind, "Weekly sales report", "weekly-sales-report"))
    assert page.evaluate(_OVERFLOW_SCRIPT) == [0, 0]


@pytest.mark.frontend
def test_the_starting_page_wears_the_default_of_each_design_token(page: Page) -> None:
    page.set_content(parked_page_html(ParkedPageKind.STARTING, "Weekly sales report", "weekly-sales-report"))

    mismatches = page.evaluate(
        _TOKEN_MISMATCHES_SCRIPT, [[list(row) for row in _STARTING_PAGE_TOKENS], _TOKENS_CSS_PATH.read_text()]
    )

    assert mismatches == []


def test_the_starting_page_turns_a_spinner_and_the_failed_page_shows_none(page: Page) -> None:
    page.set_content(parked_page_html(ParkedPageKind.STARTING, "Weekly sales report", "weekly-sales-report"))
    spinner = page.locator(".spinner")
    assert spinner.is_visible()
    assert spinner.evaluate("element => getComputedStyle(element).animationName") == "spin"

    page.set_content(parked_page_html(ParkedPageKind.FAILED, "Weekly sales report", "weekly-sales-report"))
    assert page.locator(".spinner").count() == 0

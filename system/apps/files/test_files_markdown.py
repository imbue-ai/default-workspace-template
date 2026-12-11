"""A markdown file's view page, driven in a real browser over the Files server on a temporary folder (see conftest.py).

The page draws the file in a frame of its own that has no origin and no network, so each test reaches into that
frame to read what it drew.
"""

import base64
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Frame
from playwright.sync_api import FrameLocator
from playwright.sync_api import Page
from playwright.sync_api import expect

pytestmark = [pytest.mark.browser, pytest.mark.timeout(60)]

OpenFilesPage = Callable[..., Page]

# Where ``open_files_page`` puts the Files page when it opens it as the shell does.
_FRAMED_FILES_PAGE = "iframe#files-page"

_PLAN = """# Plan

Some **bold** words and a [link out](https://example.com/docs).

- [x] done
- [ ] to do

| Name | Count |
|------|------:|
| a    |     1 |

```python
total = 1 + 2
```
"""

# A one-pixel PNG, and a 40 by 30 SVG of a filled rectangle.
_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)
_RECTANGLE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="30"><rect width="40" height="30"/></svg>'

# Whether the frame's picture described as ``alt`` has been drawn from bytes.
_PICTURE_DRAWN_JS = """(alt) => {
    const picture = Array.from(document.images).find((image) => image.alt === alt);
    return picture !== undefined && picture.complete && picture.naturalWidth > 0;
}"""

_FILLER = "\n\n".join(f"Paragraph {number} of the filler, here to make the page scroll." for number in range(80))


def _drawn_markdown(files_page: Page | FrameLocator) -> Frame:
    """Wait until the Files page's markdown frame has drawn its document, and answer that frame."""
    handle = files_page.locator("iframe.files-markdown-frame").element_handle()
    frame = handle.content_frame()
    assert frame is not None
    frame.wait_for_selector("article.markdown-body > *")
    return frame


def test_a_markdown_files_view_page_draws_it_formatted(open_files_page: OpenFilesPage, files_root: Path) -> None:
    (files_root / "plan.md").write_text(_PLAN)
    page = open_files_page("/plan.md?view")
    expect(page.locator("iframe.files-markdown-frame")).to_have_attribute("title", "plan.md")
    frame = _drawn_markdown(page)

    expect(frame.locator("h1")).to_have_text("Plan")
    expect(frame.locator("strong")).to_have_text("bold")
    expect(frame.locator("li.task-list-item input")).to_have_count(2)
    expect(frame.locator("li.task-list-item input:checked")).to_have_count(1)
    expect(frame.locator("td").first).to_have_text("a")
    expect(frame.locator("pre code.language-python")).to_have_text("total = 1 + 2")
    expect(page.locator(".files-file-name")).to_have_text("plan.md")
    expect(page.locator("textarea.files-editor")).to_have_count(0)
    expect(page.locator('[data-action="edit"]')).to_be_visible()


def test_edit_shows_the_plain_text_to_change_and_done_shows_it_drawn_again(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    (files_root / "plan.md").write_text("# Plan\n")
    page = open_files_page("/plan.md?view")
    _drawn_markdown(page)

    page.locator('[data-action="edit"]').click()
    editor = page.locator("textarea.files-editor")
    expect(editor).to_have_value("# Plan\n")
    assert page.url.endswith("/plan.md?edit")
    assert "mono" in editor.evaluate("(element) => getComputedStyle(element).fontFamily").lower()
    expect(page.locator("iframe.files-markdown-frame")).to_have_count(0)

    editor.fill("# Plan\n\nA new **step**.\n")
    page.locator('[data-action="save"]').click()
    expect(page.locator('[data-action="save"]')).to_be_disabled()
    assert (files_root / "plan.md").read_text() == "# Plan\n\nA new **step**.\n"

    page.locator('[data-action="done"]').click()
    expect(_drawn_markdown(page).locator("strong")).to_have_text("step")


def test_the_markdown_frame_has_no_origin_and_cannot_reach_the_files_server(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    (files_root / "plan.md").write_text(_PLAN)
    page = open_files_page("/plan.md?view")
    frame = _drawn_markdown(page)

    assert frame.evaluate("self.origin") == "null"
    assert frame.evaluate("() => { try { return document.cookie } catch (error) { return error.name } }") == (
        "SecurityError"
    )
    assert frame.evaluate("() => { try { return parent.location.href } catch (error) { return error.name } }") == (
        "SecurityError"
    )
    reached = frame.evaluate(
        "(url) => fetch(url).then(() => 'reached', (error) => 'blocked: ' + error.name)", f"{files_origin}/notes.txt"
    )
    assert reached == "blocked: TypeError"


def test_a_markdown_file_runs_none_of_its_own_script(open_files_page: OpenFilesPage, files_root: Path) -> None:
    (files_root / "hostile.md").write_text(
        "# Hostile\n\n"
        "<script>window.ran = 'script'</script>\n\n"
        '<img src="nothing.png" onerror="window.ran = \'onerror\'">\n\n'
        "<a href=\"javascript:window.ran = 'link'\">click me</a>\n\n"
        "<svg><script>window.ran = 'svg'</script></svg>\n\n"
        "[also me](javascript:window.ran='markdown-link')\n"
    )
    page = open_files_page("/hostile.md?view")
    frame = _drawn_markdown(page)

    frame.get_by_text("click me").click()
    frame.get_by_text("also me").click()
    expect(frame.locator("article.markdown-body").locator("script, [onerror], [href^='javascript']")).to_have_count(0)
    # The frame's own two: its bootstrap, and the viewer's code that runs it.
    expect(frame.locator("script")).to_have_count(2)
    assert frame.evaluate("typeof window.ran") == "undefined"
    assert page.url.endswith("/hostile.md?view")


@pytest.mark.flaky
def test_a_link_within_a_markdown_file_moves_within_it(open_files_page: OpenFilesPage, files_root: Path) -> None:
    (files_root / "long.md").write_text(f"# Top\n\n[Jump to the end](#the-end)\n\n{_FILLER}\n\n## The End\n\nLast.\n")
    page = open_files_page("/long.md?view")
    frame = _drawn_markdown(page)
    assert frame.evaluate("scrollY") == 0

    frame.get_by_text("Jump to the end").click()
    expect(frame.locator("#user-content-the-end")).to_be_in_viewport()
    assert frame.evaluate("scrollY") > 0
    assert page.url.endswith("/long.md?view")


# Flaky: in CI the navigation to the linked file's view page sometimes never arrives within 30 s, with the
# cause not yet found (MIND-946).
@pytest.mark.flaky
def test_a_link_to_another_file_opens_that_files_view_page_at_the_heading_it_names(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    (files_root / "docs").mkdir()
    (files_root / "docs" / "index.md").write_text("# Index\n\n[Install it](setup.md#install)\n")
    (files_root / "docs" / "setup.md").write_text(f"# Setup\n\n{_FILLER}\n\n## Install\n\nRun it.\n")
    page = open_files_page("/docs/index.md?view")
    frame = _drawn_markdown(page)

    frame.get_by_text("Install it").click()
    page.wait_for_url(re.compile(r"/docs/setup\.md\?view#install$"))
    setup = _drawn_markdown(page)
    expect(setup.locator("h1")).to_have_text("Setup")
    expect(setup.locator("#user-content-install")).to_be_in_viewport()


# Flaky: in CI the click on a drawn link sometimes sends the shell nothing within 30 s, like MIND-946's
# cross-file link, with the cause not yet found.
@pytest.mark.flaky
@pytest.mark.frontend
def test_links_out_of_a_markdown_file_go_to_the_shell(open_files_page: OpenFilesPage, files_root: Path) -> None:
    (files_root / "plan.md").write_text("[the docs](https://example.com/docs)\n\n[the next file](next.md)\n")
    (files_root / "next.md").write_text("# Next\n")
    page = open_files_page("/plan.md?view", in_shell=True)
    frame = _drawn_markdown(page.frame_locator(_FRAMED_FILES_PAGE))

    frame.get_by_text("the docs").click()
    page.wait_for_function("() => window.shellMessages.some((message) => message.type === 'shell:open-link')")
    frame.get_by_text("the next file").click(modifiers=["ControlOrMeta"])
    page.wait_for_function("() => window.shellMessages.some((message) => message.type === 'shell:open')")
    opened = [
        message
        for message in page.evaluate("window.shellMessages")
        if message["type"] in ("shell:open-link", "shell:open")
    ]
    assert opened == [
        {"type": "shell:open-link", "url": "https://example.com/docs"},
        {"type": "shell:open", "path": "/next.md?view", "ifPresent": "focus"},
    ]
    # The viewer stays: the frame never left for either link.
    expect(frame.get_by_text("the docs")).to_be_visible()


def test_the_markdown_frame_wears_the_pages_look_and_follows_a_change_of_it(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    (files_root / "plan.md").write_text("Some words.\n")
    page = open_files_page("/plan.md?view")
    frame = _drawn_markdown(page)
    accent = "getComputedStyle(document.documentElement).getPropertyValue('--color-surface-primary-bold').trim()"
    assert frame.evaluate(accent) == page.evaluate(accent) != ""

    page.evaluate("document.documentElement.style.setProperty('--color-content', 'rgb(1, 2, 3)')")
    frame.wait_for_function("() => getComputedStyle(document.querySelector('p')).color === 'rgb(1, 2, 3)'")


def test_a_markdown_file_draws_the_workspaces_pictures_and_says_why_it_shows_no_others(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    (files_root / "report" / "charts").mkdir(parents=True)
    (files_root / "report" / "charts" / "q4.png").write_bytes(_PIXEL_PNG)
    (files_root / "logo.svg").write_text(_RECTANGLE_SVG)
    (files_root / "report" / "summary.md").write_text(
        "![Quarterly chart](charts/q4.png)\n\n"
        "![The logo](/logo.svg)\n\n"
        "![The logo again](file:///logo.svg)\n\n"
        "![Revenue](https://example.com/revenue.png)\n\n"
        "![](charts/gone.png)\n"
    )
    page = open_files_page("/notes.txt?view")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    page.goto(f"{files_origin}/report/summary.md?view")
    frame = _drawn_markdown(page)

    for alt in ("Quarterly chart", "The logo", "The logo again"):
        frame.wait_for_function(_PICTURE_DRAWN_JS, arg=alt)
    assert frame.evaluate("Array.from(document.images).find((image) => image.alt === 'The logo').naturalWidth") == 40
    expect(frame.locator(".markdown-picture-refused")).to_have_text(
        ["Revenue: pictures from the web aren't shown here.", "gone.png: this picture isn't there."]
    )
    assert f"{files_origin}/report/charts/q4.png" in asked
    assert not [url for url in asked if "example.com" in url], asked


def test_no_link_a_markdown_file_draws_takes_the_frame_away(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    away = f"{files_origin}/elsewhere.html"
    (files_root / "elsewhere.html").write_text("<p>Not the viewer</p>")
    (files_root / "lure.md").write_text(
        f'<svg width="240" height="30"><a href="{away}"><text x="0" y="20">svg lure</text></a></svg>\n\n'
        '<svg width="240" height="30" xmlns:xlink="http://www.w3.org/1999/xlink">'
        f'<a xlink:href="{away}"><text x="0" y="20">xlink lure</text></a></svg>\n\n'
        '<img src="/photos/sunset.png" usemap="#lure" width="60" height="60" alt="mapped">'
        f'<map name="lure"><area shape="rect" coords="0,0,60,60" href="{away}" alt="area lure"></map>\n'
    )
    page = open_files_page("/lure.md?view")
    frame = _drawn_markdown(page)

    frame.get_by_text("svg lure").click()
    frame.get_by_text("xlink lure").click()
    frame.locator('img[alt="mapped"]').click()
    # Still the viewer: no click took the frame elsewhere, and nothing drawn names an address to go to.
    expect(frame.locator("article.markdown-body")).to_be_visible()
    expect(frame.get_by_text("Not the viewer")).to_have_count(0)
    expect(page.locator(".files-markdown-failed")).to_have_count(0)
    assert frame.evaluate("document.querySelectorAll('article [*|href], article area, article map').length") == 0


def test_a_document_that_takes_the_markdown_frames_place_gets_nothing_from_the_page(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    (files_root / "secret.png").write_bytes(_PIXEL_PNG)
    (files_root / "plan.md").write_text("# Plan\n")
    # Once in the frame's place, it asks the Files page for what the viewer is given, and keeps whatever comes.
    (files_root / "intruder.html").write_text(
        "<script>\n"
        "window.received = [];\n"
        "addEventListener('message', (event) => window.received.push(event.data && event.data.type));\n"
        "const asks = [{ type: 'booted' }, { type: 'ready' }, { type: 'picture', id: 1, source: '/secret.png' }];\n"
        "for (const ask of asks) parent.postMessage(ask, '*');\n"
        "</script>\n"
    )
    page = open_files_page("/plan.md?view")
    frame = _drawn_markdown(page)

    frame.evaluate("(url) => { location.href = url; }", f"{files_origin}/intruder.html")
    frame.wait_for_function("() => Array.isArray(window.received)")
    # The page answers within milliseconds when it answers at all.
    page.wait_for_timeout(1000)
    assert frame.evaluate("window.received") == []


def test_no_picture_address_takes_the_files_page_off_its_own_origin(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    (files_root / "sneaky.md").write_text(
        "![one](/%2Fother-host.example/one.png)\n\n"
        "![two](file://localhost//other-host.example/two.png)\n\n"
        "![three](file:///%2Fother-host.example/three.png)\n\n"
        "![four](/photos/..%2F__files/assets/four.png)\n"
    )
    page = open_files_page("/notes.txt?view")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    page.goto(f"{files_origin}/sneaky.md?view")
    frame = _drawn_markdown(page)

    expect(frame.locator(".markdown-picture-refused")).to_have_count(4)
    assert not [url for url in asked if "other-host" in url or "four.png" in url], asked

"""A PDF's view page, driven in a real browser over the Files server on a temporary folder (see conftest.py).

The page draws the PDF with PDF.js in a frame of its own that has no origin and no network, so each test reaches
into that frame to read what it drew.
"""

import base64
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Frame
from playwright.sync_api import FrameLocator
from playwright.sync_api import Page
from playwright.sync_api import Request
from playwright.sync_api import expect

pytestmark = [pytest.mark.browser, pytest.mark.timeout(60)]

OpenFilesPage = Callable[..., Page]

# Where ``open_files_page`` puts the Files page when it is given a sandbox.
_FRAMED_FILES_PAGE = "iframe#files-page"

_THREE_PAGES = ["Page one says hello", "Page two says hello", "Page three says hello"]

# A one-page PDF that opens only with a password (AES-128, the password "secret"), as pypdf writes one.
_PASSWORD_PROTECTED_PDF = base64.b64decode(
    "JVBERi0xLjQKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgPGQwMGQ0MzlhOGFmMDZjZWYyOTA3YjBmOWNlZDU4ZTZjYTM0NDk2"
    "MGFkYmFiOGNkOTMwNDZjZGUyNGJhZjlhMWY+Cj4+CmVuZG9iagoyIDAgb2JqCjw8Ci9UeXBlIC9QYWdlcwovQ291bnQgMQovS2lk"
    "cyBbIDQgMCBSIF0KPj4KZW5kb2JqCjMgMCBvYmoKPDwKL1R5cGUgL0NhdGFsb2cKL1BhZ2VzIDIgMCBSCj4+CmVuZG9iago0IDAg"
    "b2JqCjw8Ci9UeXBlIC9QYWdlCi9NZWRpYUJveCBbIDAgMCA2MTIgNzkyIF0KL0NvbnRlbnRzIDUgMCBSCi9SZXNvdXJjZXMgPDwK"
    "L0ZvbnQgPDwKL0YxIDYgMCBSCj4+Cj4+Ci9QYXJlbnQgMiAwIFIKPj4KZW5kb2JqCjUgMCBvYmoKPDwKL0xlbmd0aCAxMTIKPj4K"
    "c3RyZWFtCnzkEY53FN5l44v5MxADxP87R0OiCAcbLy/Heac4jC6JrXcBnK/S9Bz8XTDQBOaYuvRFsmIxTAhQSFLVUZYN+rl3bHzW"
    "ghSQU4j3CGe8cMvch8MiPFozHOzAf0KpFj0noFcMLbc50y8dE1a8xham5IgKZW5kc3RyZWFtCmVuZG9iago2IDAgb2JqCjw8Ci9U"
    "eXBlIC9Gb250Ci9TdWJ0eXBlIC9UeXBlMQovQmFzZUZvbnQgL0hlbHZldGljYQo+PgplbmRvYmoKNyAwIG9iago8PAovViA0Ci9S"
    "IDQKL0xlbmd0aCAxMjgKL1AgNDI5NDk2NzI5MgovRmlsdGVyIC9TdGFuZGFyZAovTyA8MGRiNTg1NWZjNTMyNjU2OWU3NjU5MDZj"
    "YWY2NGU0NDI5YTRjMjBkNmU5OTZmZGVmOTYzZTliNTA4MGY5ZTA4Mz4KL1UgPGQ0YmY3ODllOWQ3YjA5ZTEwZmRhMWVmYWMzZjJh"
    "MDBmMjhiZjRlNWU0ZTc1OGE0MTY0MDA0ZTU2ZmZmYTAxMDg+Ci9DRiA8PAovU3RkQ0YgPDwKL0F1dGhFdmVudCAvRG9jT3Blbgov"
    "Q0ZNIC9BRVNWMgovTGVuZ3RoIDE2Cj4+Cj4+Ci9TdG1GIC9TdGRDRgovU3RyRiAvU3RkQ0YKPj4KZW5kb2JqCnhyZWYKMCA4CjAw"
    "MDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMTEzIDAwMDAwIG4gCjAwMDAwMDAxNzIgMDAwMDAg"
    "biAKMDAwMDAwMDIyMSAwMDAwMCBuIAowMDAwMDAwMzQ5IDAwMDAwIG4gCjAwMDAwMDA1MTIgMDAwMDAgbiAKMDAwMDAwMDU4MiAw"
    "MDAwMCBuIAp0cmFpbGVyCjw8Ci9TaXplIDgKL1Jvb3QgMyAwIFIKL0luZm8gMSAwIFIKL0lEIFsgPDMwMzAzNDMwNjUzNjY0NjYz"
    "OTM0MzI2NjY1NjUzMjYxNjUzNzM3MzAzNTMwMzg2NTM5MzMzNjMxMzg2MjMzMzI+IDwzMDMwMzQzMDY1MzY2NDY2MzkzNDMyNjY2"
    "NTY1MzI2MTY1MzczNzMwMzUzMDM4NjUzOTMzMzYzMTM4NjIzMzMyPiBdCi9FbmNyeXB0IDcgMCBSCj4+CnN0YXJ0eHJlZgo4ODkK"
    "JSVFT0YK"
)

_LIVE_PAGES_SOURCE = Path(__file__).parents[1] / "system_interface" / "frontend" / "src" / "pages" / "livePages.ts"

# How many pixels of a page's canvas are inked (drawn darker than the paper), so a blank page reads as 0.
_INKED_PIXELS_JS = """(number) => {
    const canvas = document.querySelector(`.page[data-page-number="${number}"] canvas`);
    if (canvas === null || canvas.width === 0) return 0;
    const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    let inked = 0;
    for (let at = 0; at < pixels.length; at += 4) if (pixels[at + 3] > 0 && pixels[at] < 200) inked += 1;
    return inked;
}"""


def _pdf_of(texts: list[str], padding_per_page: int = 0, link_out: str | None = None) -> bytes:
    """A PDF of one letter-sized page per text, each saying it in Helvetica above a blue bar. Every page after the
    first carries ``padding_per_page`` bytes of comment in its drawing, so its bytes lie far into the file while the
    first page's lie near its start. With ``link_out``, the first page's bar links to the last page and the strip
    below it to ``link_out``."""
    count = len(texts)
    page_ids = [4 + index for index in range(count)]
    content_ids = [4 + count + index for index in range(count)]
    link_ids = [4 + 2 * count, 5 + 2 * count]
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, content_id in enumerate(content_ids):
        annotations = f" /Annots [{link_ids[0]} 0 R {link_ids[1]} 0 R]" if link_out is not None and index == 0 else ""
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >>"
            + f" /Contents {content_id} 0 R{annotations} >>".encode()
        )
    for index, text in enumerate(texts):
        drawing = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET\n0.2 0.4 0.8 rg 72 600 300 60 re f\n".encode()
        if index > 0 and padding_per_page > 0:
            drawing += b"%" + b"x" * padding_per_page + b"\n"
        objects.append(b"<< /Length %d >>\nstream\n" % len(drawing) + drawing + b"\nendstream")
    if link_out is not None:
        objects.append(
            b"<< /Type /Annot /Subtype /Link /Rect [72 600 372 660] /Border [0 0 0]"
            + f" /Dest [{page_ids[-1]} 0 R /Fit] >>".encode()
        )
        objects.append(
            b"<< /Type /Annot /Subtype /Link /Rect [72 520 372 580] /Border [0 0 0]"
            + f" /A << /S /URI /URI ({link_out}) >> >>".encode()
        )
    return _assembled(objects)


def _japanese_pdf(text: str) -> bytes:
    """A PDF saying ``text`` in a Japanese font it does not carry, encoded with a character map PDF.js ships rather
    than the PDF (UCS-2, by ``UniJIS-UCS2-H``), so PDF.js has to ask for that map to read the text."""
    drawing = f"BT /F1 36 Tf 72 700 Td <{text.encode('utf-16-be').hex().upper()}> Tj ET\n".encode()
    return _assembled(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >>"
            b" /Contents 4 0 R >>",
            b"<< /Length %d >>\nstream\n" % len(drawing) + drawing + b"\nendstream",
            b"<< /Type /Font /Subtype /Type0 /BaseFont /KozMinPro-Regular /Encoding /UniJIS-UCS2-H"
            b" /DescendantFonts [6 0 R] >>",
            b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /KozMinPro-Regular"
            b" /CIDSystemInfo << /Registry (Adobe) /Ordering (Japan1) /Supplement 6 >> /FontDescriptor 7 0 R >>",
            b"<< /Type /FontDescriptor /FontName /KozMinPro-Regular /Flags 4 /FontBBox [0 -200 1000 900]"
            b" /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 700 /StemV 80 >>",
        ]
    )


def _assembled(objects: list[bytes]) -> bytes:
    """A PDF file of ``objects``, numbered from 1 with the first the catalog, and the table that finds them."""
    document = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(document)
    document += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        document += b"%010d 00000 n \n" % offset
    document += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(document)


def _shell_page_sandbox() -> str:
    """The sandbox list the workspace shell frames every app's page with (``PAGE_FRAME_SANDBOX``)."""
    statement = re.search(r"export const PAGE_FRAME_SANDBOX =(.*?);", _LIVE_PAGES_SOURCE.read_text(), re.DOTALL)
    assert statement is not None, f"PAGE_FRAME_SANDBOX is no longer in {_LIVE_PAGES_SOURCE}"
    return "".join(re.findall(r'"([^"]*)"', statement.group(1)))


def _wait_for_inked_page(frame: Frame, number: int) -> None:
    frame.wait_for_function(f"(number) => ({_INKED_PIXELS_JS})(number) > 1000", arg=number)


def _wait_for_drawn_page(files_page: Page | FrameLocator, number: int) -> Frame:
    """Wait until the Files page's PDF frame has inked page ``number``, and answer that frame."""
    handle = files_page.locator("iframe.files-pdf-frame").element_handle()
    frame = handle.content_frame()
    assert frame is not None
    _wait_for_inked_page(frame, number)
    return frame


def test_a_pdf_page_draws_every_page_with_its_text_and_says_how_many_there_are(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    (files_root / "report.pdf").write_bytes(_pdf_of(_THREE_PAGES))
    page = open_files_page("/report.pdf?view")
    expect(page.locator("iframe.files-pdf-frame")).to_have_attribute("title", "report.pdf")
    frame = _wait_for_drawn_page(page, 1)

    expect(frame.locator('.page[data-page-number="1"] .textLayer')).to_contain_text("Page one says hello")
    expect(frame.locator(".page")).to_have_count(3)
    expect(page.locator(".files-pdf-page-count")).to_have_text("of 3")
    expect(page.locator("input.files-pdf-page-input")).to_have_value("1")
    expect(page.locator(".files-file-name")).to_have_text("report.pdf")
    expect(page.locator('[data-action="download"]')).to_be_visible()


def test_a_pdf_page_jumps_to_a_page_and_zooms(open_files_page: OpenFilesPage, files_root: Path) -> None:
    (files_root / "report.pdf").write_bytes(_pdf_of(_THREE_PAGES))
    page = open_files_page("/report.pdf?view")
    frame = _wait_for_drawn_page(page, 1)

    page_input = page.locator("input.files-pdf-page-input")
    page_input.fill("3")
    page_input.press("Enter")
    _wait_for_inked_page(frame, 3)
    expect(page_input).to_have_value("3")

    zoom = page.locator('[data-action="fit-width"]')
    fitted = zoom.inner_text()
    page.locator('[data-action="zoom-in"]').click()
    expect(zoom).not_to_have_text(fitted)
    zoomed_in = int(zoom.inner_text().rstrip("%"))
    assert zoomed_in > int(fitted.rstrip("%"))
    zoom.click()
    expect(zoom).to_have_text(fitted)


def test_a_pdf_page_draws_inside_a_frame_with_the_shells_sandbox(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    # Every Files page sits in a frame the shell sandboxes.
    (files_root / "report.pdf").write_bytes(_pdf_of(_THREE_PAGES))
    page = open_files_page("/report.pdf?view", sandbox=_shell_page_sandbox())
    files_page = page.frame_locator(_FRAMED_FILES_PAGE)
    expect(files_page.locator("iframe.files-pdf-frame")).to_be_visible()
    frame = _wait_for_drawn_page(files_page, 1)
    expect(frame.locator('.page[data-page-number="1"] .textLayer')).to_contain_text("Page one says hello")
    expect(files_page.locator(".files-pdf-page-count")).to_have_text("of 3")


def test_a_link_in_a_pdf_moves_within_it_and_a_link_out_of_it_goes_to_the_shell(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    (files_root / "linked.pdf").write_bytes(_pdf_of(_THREE_PAGES, link_out="https://example.com/docs"))
    page = open_files_page("/linked.pdf?view", sandbox=_shell_page_sandbox())
    files_page = page.frame_locator(_FRAMED_FILES_PAGE)
    frame = _wait_for_drawn_page(files_page, 1)
    links = frame.locator('.page[data-page-number="1"] .annotationLayer a')
    expect(links).to_have_count(2)

    links.and_(frame.locator('[href^="#"]')).click()
    expect(files_page.locator("input.files-pdf-page-input")).to_have_value("3")

    links.and_(frame.locator('[href^="https:"]')).click()
    page.wait_for_function("() => window.shellMessages.some((message) => message.type === 'shell:open-link')")
    opened = [message for message in page.evaluate("window.shellMessages") if message["type"] == "shell:open-link"]
    assert opened == [{"type": "shell:open-link", "url": "https://example.com/docs"}]
    # The viewer stays: the frame never left for the link.
    expect(frame.locator(".page")).to_have_count(3)


@pytest.mark.frontend
def test_the_shells_sandbox_list_is_read_whole() -> None:
    assert _shell_page_sandbox().split() == [
        "allow-scripts",
        "allow-same-origin",
        "allow-forms",
        "allow-popups",
        "allow-popups-to-escape-sandbox",
        "allow-downloads",
        "allow-modals",
        "allow-pointer-lock",
    ]


def test_the_pdf_frame_has_no_origin_and_cannot_reach_the_files_server(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    (files_root / "report.pdf").write_bytes(_pdf_of(_THREE_PAGES))
    page = open_files_page("/report.pdf?view")
    frame = _wait_for_drawn_page(page, 1)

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


def test_the_files_pdfjs_reads_for_itself_reach_the_frame_through_the_page(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    (files_root / "japanese.pdf").write_bytes(_japanese_pdf("日本語"))
    page = open_files_page("/notes.txt?view")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url) if "/pdfjs/" in request.url else None)
    page.goto(f"{files_origin}/japanese.pdf?view")
    frame = page.locator("iframe.files-pdf-frame").element_handle().content_frame()
    assert frame is not None

    expect(frame.locator('.page[data-page-number="1"] .textLayer')).to_have_text("日本語")
    assert f"{files_origin}/__files/assets/pdfjs/cmaps/UniJIS-UCS2-H.bcmap" in asked


def test_a_damaged_pdf_says_so_and_offers_the_download(open_files_page: OpenFilesPage, files_root: Path) -> None:
    (files_root / "broken.pdf").write_bytes(b"this is not a PDF at all")
    page = open_files_page("/broken.pdf?view")
    failed = page.locator(".files-pdf-failed")
    expect(failed).to_contain_text("Can't show this PDF")
    expect(failed).to_contain_text("damaged")
    expect(failed.locator('[data-action="download-pdf"]')).to_be_visible()
    expect(page.locator("iframe.files-pdf-frame")).to_have_count(0)


def test_a_password_protected_pdf_says_so_and_offers_the_download(
    open_files_page: OpenFilesPage, files_root: Path
) -> None:
    (files_root / "locked.pdf").write_bytes(_PASSWORD_PROTECTED_PDF)
    page = open_files_page("/locked.pdf?view")
    failed = page.locator(".files-pdf-failed")
    expect(failed).to_contain_text("protected by a password")
    expect(failed.locator('[data-action="download-pdf"]')).to_be_visible()


def test_a_large_pdf_draws_its_first_page_before_the_whole_file_is_read(
    open_files_page: OpenFilesPage, files_root: Path, files_origin: str
) -> None:
    pdf = _pdf_of([f"Page {number} of the long report" for number in range(1, 11)], padding_per_page=300_000)
    (files_root / "long.pdf").write_bytes(pdf)
    page = open_files_page("/notes.txt?view")
    asked: list[str | None] = []

    def note(request: Request) -> None:
        # Reads only: the page's header asks for the size with a HEAD, which fetches no bytes.
        if request.url == f"{files_origin}/long.pdf" and request.method == "GET":
            asked.append(request.headers.get("range"))

    page.on("request", note)
    page.goto(f"{files_origin}/long.pdf?view")
    frame = _wait_for_drawn_page(page, 1)
    expect(frame.locator('.page[data-page-number="1"] .textLayer')).to_contain_text("Page 1 of the long report")
    expect(page.locator(".files-pdf-page-count")).to_have_text("of 10")

    assert asked, "the file was never read"
    assert None not in asked, f"a read asked for the whole file: {asked}"
    spans = [re.fullmatch(r"bytes=(\d+)-(\d+)", ranged or "") for ranged in asked]
    assert all(span is not None for span in spans), asked
    read = sum(int(span.group(2)) - int(span.group(1)) + 1 for span in spans if span is not None)
    assert read < len(pdf) // 2, f"read {read} of {len(pdf)} bytes before the first page showed"

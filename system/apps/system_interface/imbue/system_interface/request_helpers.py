"""The error handler the shell's routes share: an unhandled exception as a 500 ``ErrorResponse``, or, for a page load,
as a page saying so."""

import html
import traceback
from typing import Final

from disk_headroom.full import DISK_FULL_HTTP_STATUS
from disk_headroom.full import DISK_FULL_MESSAGE
from disk_headroom.full import is_disk_full_error
from flask import Response
from flask import request
from loguru import logger
from werkzeug.exceptions import HTTPException

from imbue.app_sdk.routes import error_response

# What a page load that failed shows in the workspace frame: a sentence of ours and a Try again (the one button on a
# dark page, filled in light as the design system's primary-inverse), with the server's own text behind "See details"
# rather than a JSON body filling the frame. Try again is bound from the script, since
# the page's Content-Security-Policy admits no inline handler.
_PAGE_FAILED_TEMPLATE: Final[str] = """<!doctype html>
<html><head><meta charset="utf-8"><title>This workspace couldn't load</title>
<style>body{{font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;
min-height:100vh;margin:0;background:#14161a;color:#e6e8eb}}main{{max-width:34rem;padding:2rem}}
p{{line-height:1.5;color:#b6bcc4}}button{{font:inherit;padding:0.4rem 1rem;color:#14161a;background:#e6e8eb;
border:1px solid #e6e8eb;border-radius:6px;cursor:pointer}}button:hover{{background:#ffffff;border-color:#ffffff}}
details{{margin-top:1.5rem;font-size:0.85em;color:#8a929c}}summary{{cursor:pointer}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere}}</style></head>
<body><main><p>This workspace couldn't load.</p>
<p><button type="button" id="try-again">Try again</button></p>
<details><summary>See details</summary><pre>{details}</pre></details></main>
<script>document.getElementById("try-again").addEventListener("click", function () {{ location.reload(); }});</script>
</body></html>
"""


def _is_page_request() -> bool:
    """Whether the failed request was a page load (a browser navigating to the workspace) rather than a call that
    reads the answer as JSON."""
    if request.path.startswith("/api/"):
        return False
    return request.accept_mimetypes.best_match(["application/json", "text/html"]) == "text/html"


def handle_unhandled_exception(exc: Exception) -> Response | HTTPException:
    # Let werkzeug's own HTTP errors (404 routing, 405, etc.) render normally;
    # only genuine unhandled exceptions become a 500 JSON body. Returning the
    # exception (not re-raising it) is how Flask keeps the real status code --
    # a raise from inside the handler re-enters handle_exception and comes out
    # as a 500.
    if isinstance(exc, HTTPException):
        return exc
    if is_disk_full_error(exc):
        return answer_disk_full(exc)
    tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
    logger.error("Unhandled exception on {} {}: {}\n{}", request.method, request.path, exc, "".join(tb))
    detail = f"Internal server error: {exc}"
    if _is_page_request():
        page = _PAGE_FAILED_TEMPLATE.format(details=html.escape(detail))
        return Response(page, status=500, mimetype="text/html", headers={"Cache-Control": "no-store"})
    return error_response(detail, 500)


def answer_disk_full(exc: BaseException, user_facing_message: str | None = None, kind: str | None = None) -> Response:
    """A request the full disk refused: the one line the user is told, not the OS error. A refusal that words the full
    disk itself (``user_facing_message``, and the ``kind`` a frontend words it by) carries those beside the line."""
    logger.warning("Refused {} {}: the disk is full ({})", request.method, request.path, exc)
    return error_response(DISK_FULL_MESSAGE, DISK_FULL_HTTP_STATUS, user_facing_message, kind=kind)

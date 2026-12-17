"""The request and response helpers the chat app's routes share.

A modelled route reads its body through ``imbue.app_sdk.routes.parse_request_body`` and answers through
``model_response``; ``json_response`` here is for the routes the route table declares schemaless (the events, the
harness catalogs), whose answers are loosely shaped JSON no model describes.
"""

import json
import traceback
from typing import Any
from typing import Final

from disk_headroom.full import DISK_FULL_HTTP_STATUS
from disk_headroom.full import DISK_FULL_MESSAGE
from disk_headroom.full import is_disk_full_error
from flask import Response
from flask import request
from loguru import logger
from werkzeug.exceptions import HTTPException

from imbue.app_sdk.api_schema import ErrorResponse
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import is_loopback_address
from imbue.app_sdk.identity import is_loopback_host
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.chat.errors import ChatAppError

# The peer addresses a loopback-only route answers, as the shell's routes of that kind do.
_LOOPBACK_CLIENT_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "::1", "localhost"})


def json_response(content: Any, status_code: int = 200) -> Response:
    """Build a compact JSON response, matching the wire format the frontend expects."""
    body = json.dumps(content, separators=(",", ":"), ensure_ascii=False)
    return Response(body, status=status_code, mimetype="application/json")


def refusal_answer(
    detail: str, user_facing_message: str | None = None, kind: str | None = None, is_routine: bool = False
) -> ErrorResponse:
    """A refusal's answer. ``detail`` is the developer's reason, which scripts and logs read; ``user_facing_message``,
    when given, is the sentence a page shows in its place (the details keep ``detail``); ``kind`` names the case for a
    page that offers different controls per case. A sentence owes the person help (an agent to ask, a bug report)
    unless ``is_routine`` says the refusal is ordinary operation the sentence fully explains: a chat still starting,
    an account to sign in to first, a chat that is gone."""
    return ErrorResponse(
        detail=detail, user_facing_message=user_facing_message, routine=True if is_routine else None, kind=kind
    )


def refusal_response(
    detail: str,
    status_code: int,
    user_facing_message: str | None = None,
    kind: str | None = None,
    is_routine: bool = False,
) -> Response:
    """``refusal_answer`` as the response under ``status_code``."""
    return model_response(refusal_answer(detail, user_facing_message, kind, is_routine), status_code)


def require_loopback() -> Response | None:
    """A 403 for a request from a peer that is not this machine, else None."""
    if (request.remote_addr or "") not in _LOOPBACK_CLIENT_HOSTS:
        return error_response("this route is only callable from loopback", 403)
    return None


def require_program_in_the_workspace() -> Response | None:
    """A 403 for a request that is not a program's inside the workspace, else None: only a request from a loopback
    peer, under a loopback ``Host``, carrying no identity header, is one. A header any proxy stamped, the owner's own
    page's included, marks a request that came through the shell or a share."""
    if IDENTITY_HEADER in request.headers:
        return error_response(f"this route takes no request carrying {IDENTITY_HEADER}", 403)
    if not is_loopback_address(request.remote_addr) or not is_loopback_host(request.host):
        return error_response("this route is only callable from loopback, under a loopback Host", 403)
    return None


def answer_chat_app_error(error: ChatAppError) -> Response:
    """The error handler for the chat app's own errors: a 400 with a ``{\"detail\"}`` body (a 507 for a full disk)."""
    if is_disk_full_error(error):
        return answer_disk_full(error)
    return error_response(str(error), 400)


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
    # No sentence for people: each page names what failed, which a route that did not expect this cannot.
    return refusal_response(f"Internal server error: {exc}", 500)


def answer_disk_full(exc: BaseException) -> Response:
    """A request the full disk refused: the one line the user is told, not the OS error."""
    logger.warning("Refused {} {}: the disk is full ({})", request.method, request.path, exc)
    return error_response(DISK_FULL_MESSAGE, DISK_FULL_HTTP_STATUS)

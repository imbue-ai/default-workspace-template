"""The request and response helpers the chat app's routes share.

A modelled route reads its body through ``imbue.app_sdk.routes.parse_request_body`` and answers through
``model_response``; ``json_response`` here is for the routes the route table declares schemaless (the events, the
harness catalogs), whose answers are loosely shaped JSON no model describes.
"""

import json
import traceback
from typing import Any
from typing import Final

from flask import Response
from flask import request
from loguru import logger
from werkzeug.exceptions import HTTPException
from workspace_layout.identity import IDENTITY_HEADER
from workspace_layout.identity import is_loopback_address
from workspace_layout.identity import is_loopback_host

from imbue.app_sdk.routes import error_response
from imbue.chat.chat_recurrences import RecurrenceInterruptedError
from imbue.chat.errors import ChatAppError

# The peer addresses a loopback-only route answers, as the shell's routes of that kind do.
_LOOPBACK_CLIENT_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "::1", "localhost"})


def json_response(content: Any, status_code: int = 200) -> Response:
    """Build a compact JSON response, matching the wire format the frontend expects."""
    body = json.dumps(content, separators=(",", ":"), ensure_ascii=False)
    return Response(body, status=status_code, mimetype="application/json")


def require_loopback() -> Response | None:
    """A 403 for a request from a peer that is not this machine, else None."""
    if (request.remote_addr or "") not in _LOOPBACK_CLIENT_HOSTS:
        return error_response("this route is only callable from loopback", 403)
    return None


def require_program_in_the_workspace() -> Response | None:
    """A 403 for a request that is not a program's inside the workspace, else None: only a request from a loopback
    peer, under a loopback ``Host``, carrying no identity header, is one (spec section 4.2). A header any proxy
    stamped, the owner's own page's included, marks a request that came through the shell or a share."""
    if IDENTITY_HEADER in request.headers:
        return error_response(f"this route takes no request carrying {IDENTITY_HEADER}", 403)
    if not is_loopback_address(request.remote_addr) or not is_loopback_host(request.host):
        return error_response("this route is only callable from loopback, under a loopback Host", 403)
    return None


def answer_chat_app_error(error: ChatAppError) -> Response | HTTPException:
    """The error handler for the chat app's own errors: a 400 with a ``{\"detail\"}`` body, which tells the caller
    its request was at fault.

    A recurrence call the chat app's stop cut short is the one that is not the request's fault: its caller has to
    repeat it, so it is answered as any failure of the chat app's own is.
    """
    if isinstance(error, RecurrenceInterruptedError):
        return handle_unhandled_exception(error)
    return error_response(str(error), 400)


def handle_unhandled_exception(exc: Exception) -> Response | HTTPException:
    # Let werkzeug's own HTTP errors (404 routing, 405, etc.) render normally;
    # only genuine unhandled exceptions become a 500 JSON body. Returning the
    # exception (not re-raising it) is how Flask keeps the real status code --
    # a raise from inside the handler re-enters handle_exception and comes out
    # as a 500.
    if isinstance(exc, HTTPException):
        return exc
    tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
    logger.error("Unhandled exception on {} {}: {}\n{}", request.method, request.path, exc, "".join(tb))
    return error_response(f"Internal server error: {exc}", 500)

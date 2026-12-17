"""The outbox service's socket: HTTP on a Unix socket, where a sender hands over a notification's inbox copy, a chat
read or a settled report, and is answered what became of it."""

import json
import socketserver
from collections.abc import Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Final

from loguru import logger

from imbue.imbue_common.pure import pure
from notification_outbox.drainer import OutboxDrainer
from notification_outbox.errors import InvalidOutboxRequestError
from notification_sender.outbox_client import OutboxRoute

_ROUTE_BY_PATH: Final[Mapping[str, OutboxRoute]] = {route.value: route for route in OutboxRoute}
# Far above the largest body the connector accepts, and small enough that no writer to the socket can exhaust memory.
_MAX_BODY_BYTES: Final[int] = 1024 * 1024
# Longer than the 8 seconds a sender waits for its answer, so only a sender that already gave up is cut off.
_READ_TIMEOUT_SECONDS: Final[float] = 10.0


@pure
def _readable_length(declared: str) -> int | None:
    """The body length a Content-Length declares, or None when it is malformed or beyond the cap."""
    try:
        length = int(declared)
    except ValueError:
        return None
    return length if 0 <= length <= _MAX_BODY_BYTES else None


@pure
def _parsed_json_object(data: bytes) -> dict[str, object] | None:
    """The JSON object ``data`` holds, or None when it holds none."""
    try:
        parsed = json.loads(data)
    # Bytes that are not UTF-8 raise UnicodeDecodeError, a ValueError like any malformed JSON; JSON nested deeper
    # than the parser goes raises RecursionError.
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


class _OutboxRequestHandler(BaseHTTPRequestHandler):
    def setup(self) -> None:
        super().setup()
        assert isinstance(self.server, _OutboxServer)
        # A sender that stalls lets go of its thread after this long.
        self.connection.settimeout(self.server.read_timeout_seconds)

    def address_string(self) -> str:
        # A Unix socket's peer has no host, which the stock log line would read.
        return "outbox-client"

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        status = code.value if isinstance(code, HTTPStatus) else code
        logger.debug('Answered "{}" {} {}', self.requestline, status, size)

    def log_message(self, format: str, *args: object) -> None:
        # What the stock handler logs besides answers: a request line it cannot parse, a method it does not serve,
        # a sender that sent nothing in time.
        logger.debug("Refused an outbox request: {}", format % args)

    def do_POST(self) -> None:
        assert isinstance(self.server, _OutboxServer)
        length = _readable_length(self.headers.get("Content-Length", "0"))
        if length is None:
            self._answer(400, {"error": "the body's length is malformed or too large"})
            return
        # The body is read whatever the route, since an answer that comes while the sender is still sending closes
        # the connection under it.
        try:
            data = self.rfile.read(length)
        except OSError as e:
            logger.debug("Failed to read a request's body, so it was not answered ({})", type(e).__name__)
            return
        route = _ROUTE_BY_PATH.get(self.path)
        if route is None:
            self._answer(404, {"error": "no such route"})
            return
        body = _parsed_json_object(data)
        if body is None:
            self._answer(400, {"error": "the body is not a JSON object"})
            return
        try:
            outcome = self.server.drainer.ingest(route, body)
        except InvalidOutboxRequestError as e:
            logger.warning("Refused a {} request: {}", route.value, e)
            self._answer(400, {"error": str(e)})
            return
        # The socket must keep answering whatever a request meets, so any failure is answered 500, which has the
        # sender write the request to the drop box. The body is not logged: it holds a notification's text.
        except Exception as e:
            logger.opt(exception=e).error("Failed to ingest a {} request, so it was answered 500", route.value)
            self._answer(500, {"error": "the outbox failed to take the request"})
            return
        self._answer(200, {"inbox": outcome.value})

    def _answer(self, status: int, answer: Mapping[str, str]) -> None:
        try:
            self._write_answer(status, answer)
        # A sender waits a few seconds and then writes its request to the drop box instead, which the outbox
        # ingests as the same request.
        except OSError as e:
            logger.debug(
                "Failed to answer a request with {}, since its sender had gone ({})", status, type(e).__name__
            )

    def _write_answer(self, status: int, answer: Mapping[str, str]) -> None:
        encoded = json.dumps(dict(answer)).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class _OutboxServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, socket_path: Path, drainer: OutboxDrainer, read_timeout_seconds: float) -> None:
        self.drainer = drainer
        self.read_timeout_seconds = read_timeout_seconds
        super().__init__(str(socket_path), _OutboxRequestHandler)


def build_server(
    socket_path: Path, drainer: OutboxDrainer, read_timeout_seconds: float = _READ_TIMEOUT_SECONDS
) -> socketserver.BaseServer:
    """A server bound to ``socket_path`` that hands each request to ``drainer``, each on a thread of its own, and
    lets go of a sender that sends nothing for ``read_timeout_seconds``; the caller serves it."""
    return _OutboxServer(socket_path, drainer, read_timeout_seconds)

"""Port parking: holding a stopped app's loopback port so a request for the app starts it (the stop-when-no-windows
spec, section 5).

A parked port is a listening socket on the app's registered host and port. Its first accepted connection closes
the listener (so the app can bind), asks for the app to be woken, and is answered with a loading page that
reloads itself until the app answers, so neither ``mngr forward`` nor the share gateway learns anything about
starting apps: they see a backend that answers. It reads the request only far enough to answer sensibly, never
proxies anything, and answers every method and path the same way. The page goes out under a
``Content-Security-Policy`` admitting its inline stylesheet and nothing else, like the share gateway's own loading page.
"""

import errno
import html
import socket
import threading
from collections.abc import Callable
from enum import auto
from typing import Final
from typing import assert_never
from urllib.parse import urlsplit

from app_manifest.content_security_policy import inline_source
from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.errors import PortInUseError
from imbue.system_interface.shell.errors import PortParkingError
from imbue.system_interface.shell.errors import ShellError

# The hosts an app's registered URL may name for its port to be parked: the shell binds the same loopback address.
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})
# How long the parker waits for the request to arrive on an accepted connection before answering anyway.
_REQUEST_READ_TIMEOUT_SECONDS: Final[float] = 2.0
_REQUEST_READ_LIMIT_BYTES: Final[int] = 8192
_LISTEN_BACKLOG: Final[int] = 8
# A stopped app's page reloads every few seconds until the app answers; one that failed to start waits longer
# between attempts, since each reload is a new request and so a new wake.
STARTING_REFRESH_SECONDS: Final[int] = 2
FAILED_REFRESH_SECONDS: Final[int] = 15


class ParkedPageKind(LowerCaseStrEnum):
    """What the parker answers the request that woke the app with: that it is starting, or that it could not start."""

    STARTING = auto()
    FAILED = auto()


class ParkingTarget(FrozenModel):
    """Where a parkable app's registered URL points: the loopback host and port the shell holds while it is stopped."""

    host: str = Field(description="The loopback host the URL names")
    port: int = Field(description="The port the URL names")


@pure
def parking_target_of(url: str) -> ParkingTarget | None:
    """The host and port to park for a registered URL, or None for one the shell cannot hold (a remote host, no
    explicit port)."""
    parsed = urlsplit(url)
    if parsed.hostname is None or parsed.hostname not in _LOOPBACK_HOSTS or parsed.port is None:
        return None
    return ParkingTarget(host=parsed.hostname, port=parsed.port)


# The page cannot load the workspace's stylesheet, so each value is a design token written with the token's default
# as its fallback (system/libs/workspace_ui/src/tokens.css). The starting page is an empty state's shape, a line and
# a quieter one, under the workspace's spinner; the sizes are small enough to show whole in a small window.
_PAGE_STYLE: Final[str] = (
    "body{box-sizing:border-box;min-height:100vh;margin:0;padding:16px;display:flex;flex-direction:column;\n"
    "align-items:center;justify-content:center;gap:4px;text-align:center;overflow-wrap:anywhere;\n"
    "color:var(--color-content-subtle,#524e46);font-weight:var(--text-body--font-weight,400);\n"
    "font-size:var(--text-body,14.5px);line-height:var(--text-body--line-height,20px);\n"
    'font-family:var(--font-sans,"ABC Diatype",-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif)}\n'
    "h1{max-width:480px;margin:0;font:inherit}\n"
    "p{max-width:360px;margin:0;color:var(--color-content-subtlest,#706c64);\n"
    "font-size:var(--text-caption,13px);line-height:var(--text-caption--line-height,18px);\n"
    "font-weight:var(--text-caption--font-weight,400)}\n"
    ".spinner{box-sizing:border-box;width:var(--icon,16px);height:var(--icon,16px);margin-bottom:4px;\n"
    "color:var(--color-content-subtlest,#706c64);\n"
    "border:2px solid color-mix(in oklab,currentColor 18%,transparent);border-top-color:currentColor;\n"
    "border-radius:var(--radius-full,9999px);animation:spin 0.7s linear infinite}\n"
    "@keyframes spin{to{transform:rotate(360deg)}}\n"
    'code{font-family:var(--font-mono,"ABC Diatype Mono","SF Mono","Cascadia Code",ui-monospace,monospace)}'
)
_PAGE_CONTENT_SECURITY_POLICY: Final[str] = (
    f"default-src 'none'; style-src {inline_source(_PAGE_STYLE)}; base-uri 'none'; form-action 'none'"
)

_PAGE_TEMPLATE: Final[str] = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta http-equiv="refresh" content="{refresh}">
<title>{title}</title>
<style>{style}</style></head>
<body>{content}</body></html>
"""


@pure
def parked_refresh_seconds(kind: ParkedPageKind) -> int:
    """How long a page of the kind waits before asking again: the page's meta refresh and the answer's Retry-After."""
    match kind:
        case ParkedPageKind.STARTING:
            return STARTING_REFRESH_SECONDS
        case ParkedPageKind.FAILED:
            return FAILED_REFRESH_SECONDS
        case _ as unreachable:
            assert_never(unreachable)


@pure
def parked_page_html(kind: ParkedPageKind, display_name: str, program: str) -> str:
    """The page the parker answers with: starting (reloading every few seconds) or could not start."""
    name = html.escape(display_name)
    match kind:
        case ParkedPageKind.STARTING:
            return _PAGE_TEMPLATE.format(
                style=_PAGE_STYLE,
                refresh=parked_refresh_seconds(kind),
                title=f"Starting {name}",
                content=(
                    '<span class="spinner" aria-hidden="true"></span>'
                    f"<h1>Starting {name}&hellip;</h1>"
                    "<p>The app was stopped while nothing showed it. This page opens it once it answers.</p>"
                ),
            )
        case ParkedPageKind.FAILED:
            return _PAGE_TEMPLATE.format(
                style=_PAGE_STYLE,
                refresh=parked_refresh_seconds(kind),
                title=f"{name} could not start",
                content=(
                    f"<h1>{name} could not start</h1>"
                    "<p>The app's program did not stay up. Its log says why: "
                    f"<code>supervisorctl tail {html.escape(program)} stderr</code>. "
                    "This page tries again in a while.</p>"
                ),
            )
        case _ as unreachable:
            assert_never(unreachable)


@pure
def parked_response_bytes(kind: ParkedPageKind, page: str) -> bytes:
    """One complete HTTP/1.1 503 answer carrying ``page``, asking for the kind's own retry and closing the
    connection so nothing is pooled against the parker."""
    body = page.encode("utf-8")
    head = (
        "HTTP/1.1 503 Service Unavailable\r\n"
        f"Retry-After: {parked_refresh_seconds(kind)}\r\n"
        "Cache-Control: no-store\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Security-Policy: {_PAGE_CONTENT_SECURITY_POLICY}\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n"
        "\r\n"
    )
    return head.encode("ascii") + body


class ParkedPort(MutableModel):
    """One stopped app's port, held until the first connection asks for the app."""

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    app: str = Field(frozen=True, description="The app whose port is held")
    target: ParkingTarget = Field(frozen=True, description="The host and port held")
    on_first_connection: Callable[[], ParkedPageKind] = Field(
        frozen=True,
        description="Called once, from the accept thread, after the listener is closed; answers what the page says",
    )
    page_for: Callable[[ParkedPageKind], str] = Field(
        frozen=True, description="The page for each kind, rendered when answering"
    )

    _listener: socket.socket | None = PrivateAttr(default=None)
    _thread: threading.Thread | None = PrivateAttr(default=None)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _is_woken: bool = PrivateAttr(default=False)

    @property
    def is_woken(self) -> bool:
        """Whether a connection has come in and the wake was asked for; the listener is closed from then on."""
        with self._lock:
            return self._is_woken

    def start(self) -> None:
        """Bind and listen. Raises PortInUseError when something already listens there (the app, most likely),
        PortParkingError for any other bind failure."""
        family = socket.AF_INET6 if ":" in self.target.host else socket.AF_INET
        listener = socket.socket(family, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((self.target.host, self.target.port))
            listener.listen(_LISTEN_BACKLOG)
        except OSError as e:
            listener.close()
            if e.errno == errno.EADDRINUSE:
                raise PortInUseError(f"{self.target.host}:{self.target.port} is in use") from e
            raise PortParkingError(f"could not park {self.target.host}:{self.target.port}: {e}") from e
        self._listener = listener
        thread = threading.Thread(target=self._serve, daemon=True, name=f"parked-port-{self.app}")
        self._thread = thread
        thread.start()

    def release(self) -> None:
        """Close the listener (idempotent) and wait briefly for the accept thread."""
        with self._lock:
            listener = self._listener
            self._listener = None
        if listener is not None:
            # A close alone leaves an accept blocked in the other thread holding the port; the shutdown wakes it.
            try:
                listener.shutdown(socket.SHUT_RDWR)
            except OSError as e:
                logger.debug("Closed the listener parked for {} without a shutdown: {}", self.app, e)
            listener.close()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _serve(self) -> None:
        with self._lock:
            listener = self._listener
        if listener is None:
            return
        try:
            connection, _address = listener.accept()
        except OSError as e:
            # Released before anything connected, in the usual case.
            logger.debug("Stopped accepting on the port parked for {}: {}", self.app, e)
            return
        with self._lock:
            self._is_woken = True
            self._listener = None
        # The listener goes first, so the app can bind the moment it starts; connections still queued behind it are
        # reset, and whoever sent them retries through the proxy's own loading page.
        listener.close()
        # The connection closes on every path, so a wake that raises something unexpected resets the requester
        # rather than leaving it waiting for an answer.
        with connection:
            try:
                kind = self.on_first_connection()
            except (ShellError, OSError) as e:
                logger.opt(exception=e).error(
                    "Answered the request that woke {} as a failed start: the wake raised", self.app
                )
                kind = ParkedPageKind.FAILED
            self._answer(connection, kind)

    def _answer(self, connection: socket.socket, kind: ParkedPageKind) -> None:
        try:
            connection.settimeout(_REQUEST_READ_TIMEOUT_SECONDS)
            try:
                connection.recv(_REQUEST_READ_LIMIT_BYTES)
            except OSError as e:
                logger.debug("Answering the request that woke {} without reading it: {}", self.app, e)
            connection.sendall(parked_response_bytes(kind, self.page_for(kind)))
        except OSError as e:
            logger.debug("Could not answer the request that woke {}: {}", self.app, e)

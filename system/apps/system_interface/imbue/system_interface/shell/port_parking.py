"""Port parking: holding a stopped app's loopback port so a request for the app starts it (the stop-when-no-windows
spec, section 5).

A parked port is a listening socket on the app's registered host and port. Its first accepted connection closes
the listener (so the app can bind), asks for the app to be woken, and is answered with a loading page that
reloads itself until the app answers, so neither ``mngr forward`` nor the share gateway learns anything about
starting apps: they see a backend that answers. It reads the request only far enough to answer sensibly, never
proxies anything, and answers every method and path the same way. The page goes out under a
``Content-Security-Policy`` admitting its inline stylesheet and its own inline script and nothing else, like the share
gateway's own loading page.
"""

import errno
import html
import json
import socket
import threading
from collections.abc import Callable
from enum import auto
from typing import Final
from typing import assert_never
from urllib.parse import urlsplit

from app_manifest.content_security_policy import inline_script_hashes
from app_manifest.content_security_policy import inline_source
from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.agent_asks import agent_fix_task
from imbue.system_interface.shell.errors import PortInUseError
from imbue.system_interface.shell.errors import PortParkingError
from imbue.system_interface.shell.errors import ShellError

# The hosts an app's registered URL may name for its port to be parked: the shell binds the same loopback address.
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})
# How long the parker waits for the request to arrive on an accepted connection before answering anyway.
_REQUEST_READ_TIMEOUT_SECONDS: Final[float] = 2.0
_REQUEST_READ_LIMIT_BYTES: Final[int] = 8192
_LISTEN_BACKLOG: Final[int] = 8
# A stopped app's page reloads every few seconds until the app answers. A page saying it could not start does not
# reload itself: each reload is a new request and so a new wake, which spends the app's wake budget, so it waits for
# the person's Try again. Its answer still asks a client that retries on its own to wait longer between attempts.
STARTING_REFRESH_SECONDS: Final[int] = 2
FAILED_REFRESH_SECONDS: Final[int] = 15
# How much of the end of a program's stderr log the could-not-start page shows behind "See details".
STDERR_TAIL_BYTES: Final[int] = 4096


class ParkedPageKind(LowerCaseStrEnum):
    """What the parker answers the request that woke the app with: that it is starting, that it could not start, or
    that it was not started again because its recent starts all failed (the wake budget is spent)."""

    STARTING = auto()
    FAILED = auto()
    BUDGET_SPENT = auto()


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


# The type scales with the window's width, so the page shows whole in a small window rather than scrolling.
_PAGE_STYLE: Final[str] = (
    "body{font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;\n"
    "box-sizing:border-box;min-height:100vh;margin:0;padding:1rem;color:#334155}\n"
    "div{text-align:center;max-width:32rem;overflow-wrap:anywhere}\n"
    "h1{font-size:clamp(1rem,5vw,2rem);margin:0 0 0.5em}p{font-size:clamp(0.8125rem,3vw,1rem);margin:0 0 0.75em}\n"
    "code{font-size:0.9em}button{font:inherit;padding:0.4rem 1rem;border:1px solid #cbd5e1;border-radius:6px;"
    "background:#fff;color:inherit;\ncursor:pointer}button:hover{background:#f1f5f9}\n"
    "button[data-variant=primary]{background:#334155;border-color:#334155;color:#fff}\n"
    "button[data-variant=primary]:hover{background:#1e293b;border-color:#1e293b}details{margin-top:1.5rem;"
    "font-size:0.85em;color:#64748b}\nsummary{cursor:pointer}pre{text-align:left;white-space:pre-wrap;"
    "word-break:break-word;max-height:16rem;overflow:auto;\nbackground:#f8fafc;border:1px solid #e2e8f0;"
    "border-radius:6px;padding:0.5rem}"
)

_PAGE_TEMPLATE: Final[str] = """<!DOCTYPE html>
<html><head><meta charset="utf-8">{refresh}
<title>{title}</title>
<style>{style}</style></head>
<body><div><h1>{heading}</h1>{body}</div></body></html>
"""

# The app contract's wire (system/libs/workspace_ui/src/app_contract.ts), which this page speaks without the
# contract module: the parker answers every path with this page, so it cannot serve the module beside it.
SHELL_HANDSHAKE_TYPE: Final[str] = "shell:handshake"
SHELL_ASK_AGENT_TYPE: Final[str] = "shell:ask-agent"
SHELL_ASK_AGENT_RESULT_TYPE: Final[str] = "shell:ask-agent-result"
ASKING_AN_AGENT_LABEL: Final[str] = "Asking an agent\u2026"

# What a page that could not start offers: a Try again that asks once more (left out when the wake budget is spent:
# the budget refuses the next wake too, so a press could not help), the end of the program's error log behind "See
# details" (which the page leaves out while it has nothing to show), and an agent asked to look at it (shown once a
# shell that frames the page has greeted it, since only a shell can ask one). While the shell has not answered the
# ask it reads "Asking an agent...". A refused ask is the shell's to tell, in a toast, so the page draws nothing of
# it. A handshake from a shell with another ``shellId`` means the shell restarted and forgot the ask, so the button
# is given back (the same shell greets the page again for ordinary reasons). As on every failure surface, the first
# button is primary and the rest secondary: Try again leads where it is offered, and the agent's button otherwise.
_TRY_AGAIN_BUTTON: Final[str] = '<button type="button" id="try-again" data-variant="primary">Try again</button> '
_TRY_AGAIN_BINDING: Final[str] = (
    'document.getElementById("try-again").addEventListener("click", function () { location.reload(); });'
)
_FAILED_BODY_TEMPLATE: Final[str] = (
    "{sentence}<p>{try_again_button}"
    '<button type="button" id="ask-agent" data-variant="{ask_variant}" hidden>Ask an agent to look at it</button></p>'
    '<details id="page-details"{details_hidden}><summary>See details</summary>'
    "{stderr_tail}</details>"
    "<script>(function () {"
    "{try_again_binding}"
    'var ask = document.getElementById("ask-agent");'
    "var askLabel = ask.textContent;"
    "var pendingId = null;"
    "var shellId = null;"
    "if (window.parent === window) return;"
    "function settle() {"
    "pendingId = null;"
    "ask.disabled = false;"
    "ask.textContent = askLabel;"
    "}"
    'window.addEventListener("message", function (event) {'
    "if (event.source !== window.parent || !event.data) return;"
    "var data = event.data;"
    "if (data.type === {handshake}) {"
    "ask.hidden = false;"
    'var greeter = typeof data.shellId === "string" ? data.shellId : "";'
    "if (shellId !== null && greeter !== shellId) settle();"
    "shellId = greeter;"
    "} else if (data.type === {result} && data.requestId === pendingId) {"
    "settle();"
    "}"
    "});"
    'ask.addEventListener("click", function () {'
    "if (pendingId !== null) return;"
    "pendingId = Math.random().toString(16).slice(2) + Date.now().toString(16);"
    "ask.disabled = true;"
    "ask.textContent = {asking};"
    'window.parent.postMessage({ type: {ask_agent}, text: {request}, requestId: pendingId }, "*");'
    "});"
    "})();</script>"
)


@pure
def _script_literal(value: str) -> str:
    """``value`` as a JavaScript string literal that cannot close the script element it sits in."""
    return json.dumps(value).replace("<", "\\u003c")


COULD_NOT_START_INSTRUCTION: Final[str] = (
    "Find out why and get it running again, then tell the user what was wrong and what you changed."
)


@pure
def could_not_start_log_hint(program: str) -> str:
    return f"Its program's log may say why (supervisorctl tail {program} stderr)."


@pure
def could_not_start_request(display_name: str, program: str) -> str:
    """What an agent asked to look at an app that could not start is told: what the page says, where the app's log
    is, and what to do (the desktop's ``couldNotStartRequest`` asks the same). The shell that carries the ask says
    which app and window it is about."""
    instruction = f"{could_not_start_log_hint(program)} {COULD_NOT_START_INSTRUCTION}"
    return agent_fix_task(could_not_start_sentence(display_name), None, instruction)


@pure
def _stderr_tail_html(stderr_tail: str | None) -> str:
    """The end of the program's error log as the page shows it, escaped; nothing when it could not be read or is
    empty."""
    if stderr_tail is None or stderr_tail.strip() == "":
        return ""
    return f'<pre class="stderr-tail">{html.escape(stderr_tail)}</pre>'


@pure
def could_not_start_sentence(display_name: str) -> str:
    return f"{display_name} couldn't start."


@pure
def start_budget_spent_sentence(display_name: str) -> str:
    return (
        f"{display_name} failed to start several times in the last few minutes, so it wasn't started again. "
        "Try again in a few minutes."
    )


# What the page whose wake budget is spent says under its heading, which already says the app couldn't start.
START_BUDGET_SPENT_PAGE_SENTENCE: Final[str] = (
    "It failed several times in the last few minutes, so it won't be started again until a few minutes have passed."
)


@pure
def parked_refresh_seconds(kind: ParkedPageKind) -> int:
    """How long a client that retries on its own should wait before asking again: the answer's Retry-After, and the
    starting page's own reload."""
    match kind:
        case ParkedPageKind.STARTING:
            return STARTING_REFRESH_SECONDS
        case ParkedPageKind.FAILED | ParkedPageKind.BUDGET_SPENT:
            return FAILED_REFRESH_SECONDS
        case _ as unreachable:
            assert_never(unreachable)


@pure
def parked_page_html(kind: ParkedPageKind, display_name: str, program: str, stderr_tail: str | None) -> str:
    """The page the parker answers with: starting (reloading every few seconds until the app answers), or could not
    start (with a Try again unless the wake budget is spent, an agent to look at it, and behind "See details" the end
    of the program's error log, ``stderr_tail``, when it could be read)."""
    name = html.escape(display_name)
    has_log = _stderr_tail_html(stderr_tail) != ""
    failed_body = (
        _FAILED_BODY_TEMPLATE.replace("{details_hidden}", "" if has_log else " hidden")
        .replace("{handshake}", _script_literal(SHELL_HANDSHAKE_TYPE))
        .replace("{ask_agent}", _script_literal(SHELL_ASK_AGENT_TYPE))
        .replace("{result}", _script_literal(SHELL_ASK_AGENT_RESULT_TYPE))
        .replace("{asking}", _script_literal(ASKING_AN_AGENT_LABEL))
        .replace("{request}", _script_literal(could_not_start_request(display_name, program)))
    )
    match kind:
        case ParkedPageKind.STARTING:
            return _PAGE_TEMPLATE.format(
                style=_PAGE_STYLE,
                refresh=f'<meta http-equiv="refresh" content="{parked_refresh_seconds(kind)}">',
                title=f"Starting {name}",
                heading=f"Starting {name}&hellip;",
                body="<p>This opens on its own once it's ready.</p>",
            )
        case ParkedPageKind.FAILED:
            return _PAGE_TEMPLATE.format(
                style=_PAGE_STYLE,
                refresh="",
                title=name,
                heading=html.escape(could_not_start_sentence(display_name), quote=False),
                body=failed_body.replace("{try_again_button}", _TRY_AGAIN_BUTTON)
                .replace("{ask_variant}", "secondary")
                .replace("{try_again_binding}", _TRY_AGAIN_BINDING)
                .replace("{sentence}", "")
                # The log last, so nothing in it is read as a placeholder.
                .replace("{stderr_tail}", _stderr_tail_html(stderr_tail)),
            )
        case ParkedPageKind.BUDGET_SPENT:
            return _PAGE_TEMPLATE.format(
                style=_PAGE_STYLE,
                refresh="",
                title=name,
                heading=html.escape(could_not_start_sentence(display_name), quote=False),
                body=failed_body.replace("{try_again_button}", "")
                .replace("{ask_variant}", "primary")
                .replace("{try_again_binding}", "")
                .replace("{sentence}", f"<p>{html.escape(START_BUDGET_SPENT_PAGE_SENTENCE, quote=False)}</p>")
                .replace("{stderr_tail}", _stderr_tail_html(stderr_tail)),
            )
        case _ as unreachable:
            assert_never(unreachable)


@pure
def _page_content_security_policy(page: str) -> str:
    """The policy a parked page goes out under: its own stylesheet and its own inline script (the could-not-start
    page's buttons), each admitted by hash, and nothing else."""
    script_sources = inline_script_hashes(page)
    script_directive = f"; script-src {' '.join(script_sources)}" if script_sources else ""
    return (
        f"default-src 'none'; style-src {inline_source(_PAGE_STYLE)}{script_directive}; base-uri 'none'; "
        "form-action 'none'"
    )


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
        f"Content-Security-Policy: {_page_content_security_policy(page)}\r\n"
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

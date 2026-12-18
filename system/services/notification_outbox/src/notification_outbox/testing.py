"""Stand-ins for the inbox app, the shell's inventory and the clock, and the real inbox app served in process, for the
package's tests."""

import http.client
import json
import socket
import socketserver
import threading
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from typing import Final

import httpx
from flask import Flask
from inbox_app.contract_cases import format_settings_toml
from inbox_app.server import SETTINGS_FILE_NAME
from inbox_app.server import create_app
from inbox_app.server import open_inbox_store
from pydantic import ConfigDict
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from notification_outbox.errors import OutboxStoreError
from notification_outbox.inbox_client import HttpInboxClient
from notification_outbox.inbox_client import InboxAnswer
from notification_outbox.inbox_client import InboxClientInterface
from notification_outbox.inbox_client import InboxOperation
from notification_outbox.inbox_client import InboxReply
from notification_outbox.inbox_client import answer_for_status
from notification_outbox.store import IncomingRequest
from notification_outbox.store import OutboxStore
from notification_outbox.store import PendingEntry
from notification_sender.outbox_client import SocketOutboxClient
from notification_sender.sender import Notification

# 12:00:00 UTC, where every drainer test's clock starts.
TEST_NOON: Final[datetime] = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)
TEST_INBOX_URL: Final[str] = "http://127.0.0.1:8471"
# The inbox app's owner listing, which also answers a caller inside the workspace.
_OWNER_LISTING_PATH: Final[str] = "/api/notifications/v1/entries"
# Where the workspace shell answers its inventory of apps.
_INVENTORY_PATH: Final[str] = "/api/inventory"
# How long a held request waits to be released before it answers anyway, so a broken test cannot hang.
_HELD_REQUEST_TIMEOUT_SECONDS: Final[float] = 5.0
# How long a test waits for the outbox service's answer.
_SOCKET_ANSWER_TIMEOUT_SECONDS: Final[float] = 10.0


@contextmanager
def served_on_a_thread(server: socketserver.BaseServer) -> Generator[None, None, None]:
    """Serve ``server`` on a thread for the block, then shut it down and close it."""
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class LoopbackInbox:
    """What a stand-in inbox app on loopback received: the path of each POST, which it answers 200."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.paths: list[str] = []


class _LoopbackInboxHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        assert isinstance(self.server, _LoopbackInboxServer)
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.inbox.paths.append(self.path)
        answer = b'{"is_new": true, "is_viewed": false}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)


class _LoopbackInboxServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _LoopbackInboxHandler)
        self.inbox = LoopbackInbox(f"http://127.0.0.1:{self.server_address[1]}")


@contextmanager
def loopback_inbox() -> Generator[LoopbackInbox, None, None]:
    """A stand-in for the inbox app on a loopback port, served on a thread for the block."""
    server = _LoopbackInboxServer()
    with served_on_a_thread(server):
        yield server.inbox


class _LoopbackShellHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        assert isinstance(self.server, _LoopbackShellServer)
        if self.path != _INVENTORY_PATH:
            self.send_error(404)
            return
        answer = json.dumps({"apps": self.server.inventory_apps}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)


class _LoopbackShellServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, inventory_apps: Sequence[Mapping[str, str]]) -> None:
        super().__init__(("127.0.0.1", 0), _LoopbackShellHandler)
        self.inventory_apps = [dict(app) for app in inventory_apps]


@contextmanager
def loopback_shell(inventory_apps: Sequence[Mapping[str, str]]) -> Generator[str, None, None]:
    """A stand-in for the workspace shell on a loopback port, served on a thread for the block, whose inventory
    lists ``inventory_apps`` (each a ``name`` and a ``url``); yields its base URL."""
    server = _LoopbackShellServer(inventory_apps)
    with served_on_a_thread(server):
        yield f"http://127.0.0.1:{server.server_address[1]}"


class SocketAnswer(FrozenModel):
    """What the outbox service answered one request."""

    status: int = Field(description="The HTTP status")
    body: bytes = Field(description="The answer's body")


def post_to_outbox_socket(
    socket_path: Path, path: str, body: bytes, declared_length: str | None = None
) -> SocketAnswer:
    """POST ``body`` as it is to the outbox service on ``socket_path``, as any program in the workspace can, with
    ``declared_length`` as its Content-Length in place of the body's own length when given.

    The request goes in one write: a service that answers without reading the body (a length it refuses) closes
    the connection, and a body sent after that answer would fail with a broken pipe."""
    length = str(len(body)) if declared_length is None else declared_length
    head = f"POST {path} HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {length}\r\n\r\n"
    unix_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    unix_socket.settimeout(_SOCKET_ANSWER_TIMEOUT_SECONDS)
    try:
        unix_socket.connect(str(socket_path))
        unix_socket.sendall(head.encode("ascii") + body)
        response = http.client.HTTPResponse(unix_socket)
        response.begin()
        return SocketAnswer(status=response.status, body=response.read())
    finally:
        unix_socket.close()


def drop_box_writer_for(workspace_root: Path) -> SocketOutboxClient:
    """The library's client with no service to reach, so everything it delivers is written to the drop box under
    ``workspace_root``, as a sender writes it while the service is down."""
    return SocketOutboxClient(workspace_root / "no-outbox-service.sock", workspace_root)


def add_body(notification_id: str, chat_id: str, sent_at: datetime) -> dict[str, object]:
    """The body the library sends the outbox for a notification."""
    notification = Notification(
        notification_id=notification_id,
        chat_id=chat_id,
        title="Build finished",
        message="All 31 checks passed.",
        destination={"kind": "chat", "chat_id": chat_id},
        sent_at=sent_at,
        watched_by=(),
    )
    return notification.inbox_body()


class FakeClock(MutableModel):
    """A clock the test sets and moves on."""

    current: datetime = Field(description="What now() answers")

    def now(self) -> datetime:
        return self.current

    def monotonic(self) -> float:
        """The same time as seconds since noon, as a monotonic clock answers it."""
        return (self.current - TEST_NOON).total_seconds()

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta


class StandInResolver(MutableModel):
    """A stand-in for ``resolve_app_url("inbox")``: answers ``url``, or raises ``error``, and counts its calls. With
    a ``clock``, each call moves it on by ``seconds_per_call``, as a slow shell does."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid", frozen=False)

    url: str = Field(default=TEST_INBOX_URL, description="The inbox app's URL it answers")
    error: Exception | None = Field(default=None, description="What it raises instead of answering")
    clock: FakeClock | None = Field(default=None, description="A clock each call moves on")
    seconds_per_call: float = Field(default=0.0, description="How far each call moves the clock on")
    call_count: int = Field(default=0, description="How often it was called")

    def resolve(self) -> str:
        self.call_count += 1
        if self.clock is not None:
            self.clock.advance(timedelta(seconds=self.seconds_per_call))
        if self.error is not None:
            raise self.error
        return self.url


def real_inbox_app(data_directory: Path, settings: Mapping[str, int | float]) -> Flask:
    """The workspace's inbox app itself, keeping its inbox in ``data_directory``, with ``settings`` (when any) as its
    ``settings.toml``."""
    if settings:
        data_directory.mkdir(parents=True, exist_ok=True)
        (data_directory / SETTINGS_FILE_NAME).write_text(format_settings_toml(settings))
    return create_app(open_inbox_store(data_directory))


class InboxAppTransport(httpx.BaseTransport):
    """The inbox app served in process, as a sender reaches it over loopback. It keeps the response the app gave the
    last request, and refuses every connection while ``is_refusing_connections``, as an app that is down does."""

    def __init__(self, app: Flask) -> None:
        self._to_the_app = httpx.WSGITransport(app=app)
        self.is_refusing_connections = False
        self.last_response: httpx.Response | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.last_response = None
        if self.is_refusing_connections:
            raise httpx.ConnectError("Connection refused", request=request)
        response = self._to_the_app.handle_request(request)
        response.read()
        self.last_response = response
        return response


def inbox_client_over(transport: httpx.BaseTransport, clock: FakeClock) -> HttpInboxClient:
    """The outbox's own inbox client, finding the app at the stand-in URL and reaching it over ``transport``, built
    at ``clock``'s time."""
    return HttpInboxClient(
        resolve_url=StandInResolver().resolve,
        transport=transport,
        monotonic=clock.monotonic,
        started_at=clock.monotonic(),
    )


def listed_entries(app: Flask) -> list[dict[str, Any]]:
    """Every entry the inbox app's owner listing holds, listed from the start by a caller inside the workspace."""
    answer = app.test_client().get(_OWNER_LISTING_PATH)
    assert answer.status_code == 200, answer.get_data(as_text=True)
    return answer.get_json()["entries"]


class RecordedInboxCall(FrozenModel):
    """One request the fake inbox app received."""

    operation: InboxOperation = Field(description="The route it was posted to")
    body: dict[str, object] = Field(description="What was posted")
    deadline_seconds: float = Field(description="How long the attempt was given")


class FakeInbox(InboxClientInterface):
    """A stand-in for the inbox app: answers an add with the status ``status_by_notification_id`` gives its id, else
    each operation with the status ``status_by_operation`` gives it, else ``default_status``, and records every
    request. A status of None stands for an app that cannot be reached or does
    not answer in time.

    A request to ``held_operation`` is answered only once ``release`` is called, which is how a test keeps a request
    in flight. With a ``clock``, each request moves it on by ``seconds_per_request``, as a slow or timed-out request
    takes time.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid", frozen=False)

    default_status: int | None = Field(default=200, description="The status of an operation with none of its own")
    status_by_operation: dict[InboxOperation, int | None] = Field(
        default_factory=dict, description="Statuses by operation"
    )
    status_by_notification_id: dict[str, int | None] = Field(
        default_factory=dict, description="Statuses by the add's notification id, before those by operation"
    )
    held_operation: InboxOperation | None = Field(default=None, description="The operation whose requests wait")
    clock: FakeClock | None = Field(default=None, description="A clock each request moves on")
    seconds_per_request: float = Field(default=0.0, description="How far each request moves the clock on")
    error_for_next_request: Exception | None = Field(
        default=None, description="An error the next request raises instead of answering, as a broken client would"
    )

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _calls: list[RecordedInboxCall] = PrivateAttr(default_factory=list)
    _held_request_received: threading.Event = PrivateAttr(default_factory=threading.Event)
    _release: threading.Event = PrivateAttr(default_factory=threading.Event)

    @property
    def calls(self) -> list[RecordedInboxCall]:
        with self._lock:
            return list(self._calls)

    def operations(self) -> list[InboxOperation]:
        return [call.operation for call in self.calls]

    def wait_for_held_request(self) -> bool:
        return self._held_request_received.wait(timeout=_HELD_REQUEST_TIMEOUT_SECONDS)

    def release(self) -> None:
        self._release.set()

    def post(self, operation: InboxOperation, body: Mapping[str, object], deadline_seconds: float) -> InboxReply:
        with self._lock:
            self._calls.append(
                RecordedInboxCall(operation=operation, body=dict(body), deadline_seconds=deadline_seconds)
            )
        error = self.error_for_next_request
        if error is not None:
            self.error_for_next_request = None
            raise error
        if operation == self.held_operation:
            self._held_request_received.set()
            self._release.wait(timeout=_HELD_REQUEST_TIMEOUT_SECONDS)
        if self.clock is not None:
            self.clock.advance(timedelta(seconds=self.seconds_per_request))
        status = self.status_by_notification_id.get(
            str(body.get("notification_id")), self.status_by_operation.get(operation, self.default_status)
        )
        if status is None:
            return InboxReply(answer=InboxAnswer.UNREACHABLE, status=None)
        return InboxReply(answer=answer_for_status(operation, status), status=status)


class UnwritableOutboxStore(OutboxStore):
    """An outbox on a full disk: every entry it is given fails to be written."""

    def put(self, entry: PendingEntry) -> None:
        raise OutboxStoreError(f"cannot write {entry.entry_id}.json: No space left on device")


class SlowDropBoxOutboxStore(OutboxStore):
    """An outbox whose drop box takes ``seconds_per_listing`` on ``clock`` to list, as a slow disk would."""

    clock: FakeClock = Field(frozen=True, description="The clock each listing moves on")
    seconds_per_listing: float = Field(frozen=True, description="How far each listing moves the clock on")

    def list_incoming(self) -> list[IncomingRequest]:
        self.clock.advance(timedelta(seconds=self.seconds_per_listing))
        return super().list_incoming()


class ListingFailingOutboxStore(OutboxStore):
    """An outbox whose next listing of pending entries raises once ``fail_next_listing`` is called, as an outbox
    that breaks partway through a request would; every other listing lists."""

    _is_next_listing_failing: bool = PrivateAttr(default=False)

    def fail_next_listing(self) -> None:
        self._is_next_listing_failing = True

    def list_pending(self) -> list[PendingEntry]:
        if self._is_next_listing_failing:
            self._is_next_listing_failing = False
            raise OutboxStoreError("cannot list pending/: Input/output error")
        return super().list_pending()

"""Stand-ins for the connector, the clock and the share's materials, for the package's tests."""

import http.client
import socket
import socketserver
import threading
from collections.abc import Generator
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Final

from pydantic import ConfigDict
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from notification_outbox.connector import ConnectorAnswer
from notification_outbox.connector import ConnectorClientInterface
from notification_outbox.connector import ConnectorReply
from notification_outbox.connector import answer_for_status
from notification_outbox.errors import OutboxStoreError
from notification_outbox.store import OutboxStore
from notification_outbox.store import PendingEntry
from notification_sender.outbox_client import SocketOutboxClient
from notification_sender.sender import Notification
from notification_sender.sender import NotificationKind
from share_gateway.materials import MATERIALS_FILE
from share_gateway.materials import ShareMaterials
from share_gateway.materials import parse_share_materials

# 12:00:00 UTC, where every drainer test's clock starts.
TEST_NOON: Final[datetime] = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)
TEST_RELAY_TOKEN: Final[str] = "relay-token-39184"
TEST_CONNECTOR_URL: Final[str] = "https://connector.test"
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


def share_env_text(relay_token: str, connector_url: str) -> str:
    """``share.env`` text holding every key ``parse_share_materials`` requires."""
    return (
        "export SHARE_WORKSPACE_DOMAIN=ws-5d2e.share.test\n"
        f"export SHARE_RELAY_TOKEN={relay_token}\n"
        f"export SHARE_CONNECTOR_URL={connector_url}\n"
        "export SHARE_BROKER_URL=https://broker.test\n"
    )


def write_share_env(workspace_root: Path, relay_token: str) -> None:
    """Turn web access on for the workspace, as the desktop does: write its ``share.env``."""
    path = workspace_root / MATERIALS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(share_env_text(relay_token=relay_token, connector_url=TEST_CONNECTOR_URL))


def make_share_materials(relay_token: str, connector_url: str) -> ShareMaterials:
    materials = parse_share_materials(share_env_text(relay_token=relay_token, connector_url=connector_url))
    assert materials is not None
    return materials


def drop_box_writer_for(workspace_root: Path) -> SocketOutboxClient:
    """The library's client with no service to reach, so everything it delivers is written to the drop box under
    ``workspace_root``, as a sender writes it while the service is down."""
    return SocketOutboxClient(workspace_root / "no-outbox-service.sock", workspace_root)


def add_body(notification_id: str, kind: NotificationKind, chat_id: str, sent_at: datetime) -> dict[str, object]:
    """The body the library sends the outbox for a notification."""
    notification = Notification(
        notification_id=notification_id,
        kind=kind,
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

    def advance(self, delta: timedelta) -> None:
        self.current = self.current + delta


class RecordedConnectorCall(FrozenModel):
    """One request the fake connector received."""

    path: str = Field(description="The route it was posted to")
    body: dict[str, object] = Field(description="What was posted")
    relay_token: str = Field(description="The token it was posted with")


class FakeConnector(ConnectorClientInterface):
    """A stand-in for the connector: answers each path with the status of the first part of
    ``status_by_path_part`` the path contains, else ``default_status``, and records every request. A status of None
    stands for a connector that cannot be reached or does not answer in time.

    A request to ``held_path`` is answered only once ``release`` is called, which is how a test keeps a request in
    flight. With a ``clock``, each request moves it on by ``seconds_per_request``, as a slow or timed-out request
    takes time.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid", frozen=False)

    default_status: int | None = Field(default=200, description="The status of a path no part matches")
    status_by_path_part: dict[str, int | None] = Field(default_factory=dict, description="Statuses by path part")
    held_path: str | None = Field(default=None, description="The path whose requests wait for release()")
    clock: FakeClock | None = Field(default=None, description="A clock each request moves on")
    seconds_per_request: float = Field(default=0.0, description="How far each request moves the clock on")
    error_for_next_request: Exception | None = Field(
        default=None, description="An error the next request raises instead of answering, as a broken client would"
    )

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _calls: list[RecordedConnectorCall] = PrivateAttr(default_factory=list)
    _held_request_received: threading.Event = PrivateAttr(default_factory=threading.Event)
    _release: threading.Event = PrivateAttr(default_factory=threading.Event)

    @property
    def calls(self) -> list[RecordedConnectorCall]:
        with self._lock:
            return list(self._calls)

    def paths(self) -> list[str]:
        return [call.path for call in self.calls]

    def wait_for_held_request(self) -> bool:
        return self._held_request_received.wait(timeout=_HELD_REQUEST_TIMEOUT_SECONDS)

    def release(self) -> None:
        self._release.set()

    def post(self, materials: ShareMaterials, path: str, body: Mapping[str, object]) -> ConnectorReply:
        with self._lock:
            self._calls.append(RecordedConnectorCall(path=path, body=dict(body), relay_token=materials.relay_token))
        error = self.error_for_next_request
        if error is not None:
            self.error_for_next_request = None
            raise error
        if path == self.held_path:
            self._held_request_received.set()
            self._release.wait(timeout=_HELD_REQUEST_TIMEOUT_SECONDS)
        if self.clock is not None:
            self.clock.advance(timedelta(seconds=self.seconds_per_request))
        status = next(
            (status for part, status in self.status_by_path_part.items() if part in path), self.default_status
        )
        if status is None:
            return ConnectorReply(answer=ConnectorAnswer.UNREACHABLE, status=None)
        return ConnectorReply(answer=answer_for_status(status), status=status)


class UnwritableOutboxStore(OutboxStore):
    """An outbox on a full disk: every entry it is given fails to be written."""

    def put(self, entry: PendingEntry) -> None:
        raise OutboxStoreError(f"cannot write {entry.entry_id}.json: No space left on device")


class FillingOutboxStore(OutboxStore):
    """An outbox on a disk that fills partway: the entries named fail to be written, the rest are written."""

    unwritable_entry_ids: frozenset[str] = Field(frozen=True, description="The entries whose writes fail")

    def put(self, entry: PendingEntry) -> None:
        if entry.entry_id in self.unwritable_entry_ids:
            raise OutboxStoreError(f"cannot write {entry.entry_id}.json: No space left on device")
        super().put(entry)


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

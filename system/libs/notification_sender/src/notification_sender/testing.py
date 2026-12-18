"""Stand-ins for the outbox service and the outbound HTTP, for the tests of this package and of its callers."""

import socketserver
import tempfile
import threading
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import NamedTuple

from notification_sender.outbox_client import (
    InboxOutcome,
    OutboxClientInterface,
    OutboxRoute,
)
from notification_sender.sender import HttpClient


class RecordedDelivery(NamedTuple):
    route: OutboxRoute
    body: Mapping[str, object]


class RecordingOutboxClient(OutboxClientInterface):
    """Answers every hand-off with ``outcome`` and records it; safe to call from the sender's second thread."""

    def __init__(self, outcome: InboxOutcome = InboxOutcome.ACCEPTED) -> None:
        self.outcome = outcome
        self._lock = threading.Lock()
        self._deliveries: list[RecordedDelivery] = []

    @property
    def deliveries(self) -> tuple[RecordedDelivery, ...]:
        with self._lock:
            return tuple(self._deliveries)

    def deliver(self, route: OutboxRoute, body: Mapping[str, object]) -> InboxOutcome:
        with self._lock:
            self._deliveries.append(RecordedDelivery(route=route, body=body))
        return self.outcome


class StubRequest(NamedTuple):
    method: str
    path: str
    content_type: str | None
    body: bytes


class StubOutboxService:
    """What a stub outbox service answers, and the requests it received."""

    def __init__(
        self, socket_path: Path, status: int, answer: bytes, is_silent: bool
    ) -> None:
        self.socket_path = socket_path
        self.status = status
        self.answer = answer
        self.is_silent = is_silent
        self.requests: list[StubRequest] = []
        # Set when the stub stops, so a silent handler lets go of its connection.
        self.is_stopping = threading.Event()


class _StubHandler(BaseHTTPRequestHandler):
    def address_string(self) -> str:
        # A Unix socket's peer has no host, which the stock log line would read.
        return "stub-client"

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        assert isinstance(self.server, _StubServer)
        stub = self.server.stub
        length = int(self.headers.get("Content-Length", "0"))
        stub.requests.append(
            StubRequest(
                method=self.command,
                path=self.path,
                content_type=self.headers.get("Content-Type"),
                body=self.rfile.read(length),
            )
        )
        if stub.is_silent:
            stub.is_stopping.wait(timeout=10)
            return
        self.send_response(stub.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(stub.answer)))
        self.end_headers()
        self.wfile.write(stub.answer)


class _StubServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, stub: StubOutboxService) -> None:
        self.stub = stub
        super().__init__(str(stub.socket_path), _StubHandler)


@contextmanager
def stub_outbox_service(
    status: int = 200,
    answer: bytes = b'{"inbox": "accepted"}',
    *,
    is_silent: bool = False,
) -> Generator[StubOutboxService, None, None]:
    """A stand-in for the outbox service on a Unix socket, served on a thread for the block: it answers every POST
    with ``status`` and ``answer``, or with nothing at all when ``is_silent``. The socket sits in a short directory
    under ``/tmp``, since a Unix socket path cannot be long (104 bytes on macOS)."""
    with tempfile.TemporaryDirectory(dir="/tmp") as short_dir:
        stub = StubOutboxService(Path(short_dir) / "s.sock", status, answer, is_silent)
        server = _StubServer(stub)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        try:
            yield stub
        finally:
            stub.is_stopping.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class RecordedPost(NamedTuple):
    url: str
    payload: dict
    headers: dict
    timeout: float


class RecordedGet(NamedTuple):
    url: str
    timeout: float


class RecordingHttpClient(HttpClient):
    """Records every POST and GET and answers each with a chosen ``(status, text)``: the answer of the first key of
    ``answers_by_url_part`` the URL contains, else ``post_answer`` or ``get_answer``. A status of None stands for an
    unreachable or too slow server, as HttpClient reports one."""

    def __init__(
        self,
        post_answer: tuple[int | None, str] = (200, "{}"),
        get_answer: tuple[int | None, str] = (200, "{}"),
        answers_by_url_part: Mapping[str, tuple[int | None, str]] | None = None,
    ) -> None:
        self._post_answer = post_answer
        self._get_answer = get_answer
        self._answers_by_url_part = dict(answers_by_url_part or {})
        self.posts: list[RecordedPost] = []
        self.gets: list[RecordedGet] = []

    def post_json(
        self, url: str, payload: dict, headers: dict, timeout: float
    ) -> tuple[int | None, str]:
        self.posts.append(
            RecordedPost(url=url, payload=payload, headers=headers, timeout=timeout)
        )
        return self._answer_for(url, self._post_answer)

    def get(self, url: str, timeout: float) -> tuple[int | None, str]:
        self.gets.append(RecordedGet(url=url, timeout=timeout))
        return self._answer_for(url, self._get_answer)

    def _answer_for(
        self, url: str, default: tuple[int | None, str]
    ) -> tuple[int | None, str]:
        for url_part, answer in self._answers_by_url_part.items():
            if url_part in url:
                return answer
        return default

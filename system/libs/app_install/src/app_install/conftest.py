import json
import os
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

from supervisord_client.rpc import SUPERVISOR_SOCKET_ENV
from supervisord_client.testing import refused_supervisord

_HTTP_FORBIDDEN = 403


class RepositoryHostStandIn(ThreadingHTTPServer):
    """A local HTTP server standing in for a repository host: it answers every request with ``status`` and keeps
    the path of each one."""

    status: int
    requested_paths: list[str]

    @property
    def repository_url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/someone/notes"


class ChatAppStandIn(ThreadingHTTPServer):
    """A local HTTP server standing in for the workspace's chat app: it keeps the path and JSON body of every
    post, and answers each with the next of ``answers`` (a status and a JSON body), the last one from then on."""

    answers: list[tuple[int, object]]
    posted: list[tuple[str, object]]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


class _ChatAppHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        assert isinstance(self.server, ChatAppStandIn)
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.posted.append((self.path, json.loads(body)))
        answers = self.server.answers
        status, answer = answers.pop(0) if len(answers) > 1 else answers[0]
        payload = json.dumps(answer).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class _RepositoryHostHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        assert isinstance(self.server, RepositoryHostStandIn)
        self.server.requested_paths.append(self.path)
        self.send_response(self.server.status)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture(autouse=True)
def no_registry_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test scans a tree of its own: without this, a workspace that points ``MINDS_APPS_FILE`` at its live
    registry would have the port scan read that registry's ports."""
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)


@pytest.fixture(autouse=True)
def no_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads a repository through the gateway of the workspace it happens to run in."""
    for name in ("LATCHKEY_GATEWAY", "LATCHKEY_GATEWAY_PASSWORD", "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_global_git_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every git command a test runs, the installer's included, reads only the configuration of its repository.

    A workspace with GitHub sync on carries a global ``core.hooksPath``, which makes git skip the hooks a test
    installs in a repository of its own (a published repository's ``update`` hook, say), and a global rewrite of
    every github.com URL to the latchkey gateway. A push to a local repository hands the receiving git the
    environment but not ``-c`` or ``GIT_CONFIG_COUNT`` entries, so only an environment that names the global file
    keeps it out of both ends. A test about the global configuration points ``GIT_CONFIG_GLOBAL`` at a file of
    its own."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture(autouse=True)
def no_supervisord(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """No test reaches the supervisord of the workspace it happens to run in, which would apply whatever program
    files are waiting there: the control socket is one nobody listens on."""
    with refused_supervisord() as socket_path:
        monkeypatch.setenv(SUPERVISOR_SOCKET_ENV, str(socket_path))
        yield


@pytest.fixture
def repository_host() -> Generator[RepositoryHostStandIn, None, None]:
    """A running stand-in for a repository host, which refuses every read (403) until a test sets its status."""
    server = RepositoryHostStandIn(("127.0.0.1", 0), _RepositoryHostHandler)
    server.status = _HTTP_FORBIDDEN
    server.requested_paths = []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def chat_app() -> Generator[ChatAppStandIn, None, None]:
    """A running stand-in for the chat app, which keeps every handover for the first chat until a test sets its
    answers."""
    server = ChatAppStandIn(("127.0.0.1", 0), _ChatAppHandler)
    server.answers = [(200, {"outcome": "kept", "chat_id": None})]
    server.posted = []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()

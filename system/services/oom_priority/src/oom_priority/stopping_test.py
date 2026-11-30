"""Tests for stopping each kind through its owner: one stand-in HTTP server answers as the chat app, the shell
and the Screen service do, and a worker's stop is a real subprocess."""

import json
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from oom_priority import stopping
from oom_priority.stopping import StopEndpoints, StopKind, StopRefusedError

# Each path the stand-in refuses, with the status and reason it answers.
_REFUSALS = {
    "/api/chats/main/stop": (409, {"detail": "The main chat cannot be stopped"}),
    "/api/apps/chat/quit": (400, {"detail": "chat is critical"}),
    "/browsers/browser-2/stop": (500, {"detail": "Chromium did not exit"}),
}


class _Owners(BaseHTTPRequestHandler):
    asked: list[str] = []

    def do_POST(self) -> None:
        _Owners.asked.append(self.path)
        status, body = _REFUSALS.get(self.path, (200, {"ok": True}))
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def owners_url() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), _Owners)
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}
    )
    serving.start()
    _Owners.asked = []
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        serving.join(timeout=5)
        server.server_close()


def _endpoints(tmp_path: Path, url: str) -> StopEndpoints:
    return StopEndpoints(
        repo_root=tmp_path, chat_url=url, shell_url=url, screen_url=url
    )


def test_each_kind_is_stopped_through_its_own_owner(
    tmp_path: Path, owners_url: str
) -> None:
    endpoints = _endpoints(tmp_path, owners_url)

    stopping.stop(StopKind.CHAT, "chat-1", endpoints)
    stopping.stop(StopKind.APP, "notes", endpoints)
    stopping.stop(StopKind.BROWSER, "browser-1", endpoints)
    # A name is one path segment however it is spelled.
    stopping.stop(StopKind.CHAT, "odd/id?", endpoints)

    assert _Owners.asked == [
        "/api/chats/chat-1/stop",
        "/api/apps/notes/quit",
        "/browsers/browser-1/stop",
        "/api/chats/odd%2Fid%3F/stop",
    ]


def test_an_owners_refusal_is_relayed_with_its_reason_and_a_server_error_as_bad_gateway(
    tmp_path: Path, owners_url: str
) -> None:
    endpoints = _endpoints(tmp_path, owners_url)
    refusals = []
    for kind, target in (
        (StopKind.CHAT, "main"),
        (StopKind.APP, "chat"),
        (StopKind.BROWSER, "browser-2"),
    ):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(kind, target, endpoints)
        refusals.append((refused.value.status, refused.value.detail))

    assert refusals == [
        (409, "The main chat cannot be stopped"),
        (400, "chat is critical"),
        (502, "Chromium did not exit"),
    ]


def test_an_unreachable_owner_or_an_unregistered_chat_app_is_refused(
    tmp_path: Path,
) -> None:
    unreachable = _endpoints(tmp_path, "http://127.0.0.1:1")
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop(StopKind.APP, "notes", unreachable)
    assert refused.value.status == 502
    assert refused.value.detail.startswith("Could not reach the workspace")

    no_chat_app = unreachable._replace(chat_url=None)
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop(StopKind.CHAT, "chat-1", no_chat_app)
    assert refused.value.status == 503


def _fake_worker_stop(tmp_path: Path, exit_code: int) -> list[str]:
    """A stand-in for ``create_worker.py stop --name``: records the name it was given and the directory it ran
    in, says why when it fails, and exits ``exit_code``."""
    script = tmp_path / "create_worker.py"
    script.write_text(
        "import os, sys\n"
        f"open({str(tmp_path / 'asked')!r}, 'a').write(sys.argv[-1] + ' ' + os.getcwd() + '\\n')\n"
        f"if {exit_code}:\n"
        "    print('create_worker: no agent named ' + sys.argv[-1], file=sys.stderr)\n"
        f"sys.exit({exit_code})\n"
    )
    return [sys.executable, str(script), "stop", "--name"]


def test_a_worker_is_stopped_by_create_worker_from_the_repo_root(
    tmp_path: Path,
) -> None:
    endpoints = _endpoints(tmp_path, "http://127.0.0.1:1")

    stopping.stop_worker("fix-tests", endpoints, _fake_worker_stop(tmp_path, 0))

    assert (tmp_path / "asked").read_text() == f"fix-tests {tmp_path}\n"


def test_a_worker_stop_that_fails_is_refused_with_what_create_worker_said(
    tmp_path: Path,
) -> None:
    endpoints = _endpoints(tmp_path, "http://127.0.0.1:1")

    with pytest.raises(StopRefusedError) as refused:
        stopping.stop_worker("gone", endpoints, _fake_worker_stop(tmp_path, 1))

    assert (refused.value.status, refused.value.detail) == (
        502,
        "Could not stop the worker gone: create_worker: no agent named gone",
    )


def test_the_endpoints_come_from_the_registry_under_the_repo_root_unless_overridden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    registry = tmp_path / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True)
    registry.write_text(
        '[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:8010/"\n\n'
        '[[apps]]\nname = "screen"\nurl = "http://127.0.0.1:8091"\n'
    )

    found = stopping.resolve_endpoints(tmp_path, {})
    overridden = stopping.resolve_endpoints(
        tmp_path,
        {
            "MINDS_SCREEN_SERVICE_URL": "http://screen.test/",
            "MINDS_WORKSPACE_SERVER_URL": "http://shell.test/",
        },
    )

    assert found == StopEndpoints(
        tmp_path, "http://127.0.0.1:8010", "http://127.0.0.1:8000", "http://127.0.0.1:8091"
    )
    assert (overridden.shell_url, overridden.screen_url) == (
        "http://shell.test",
        "http://screen.test",
    )

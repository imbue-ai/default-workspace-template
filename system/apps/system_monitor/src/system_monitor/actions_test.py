"""Tests for what the Stop buttons do: a chat's code checkers by signal, one of the user's apps by quitting it
through the shell, and a chat or a browser through its owner, as ``oom_priority.stopping`` stops them."""

import json
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from oom_priority.processes import Process
from oom_priority.stopping import StopEndpoints

from system_monitor import actions


class _Owners(BaseHTTPRequestHandler):
    """A stand-in for the chat app, the shell and the Screen service: it records each request and answers 200."""

    asked: list[str] = []

    def do_POST(self) -> None:
        _Owners.asked.append(self.path)
        payload = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def endpoints(tmp_path: Path) -> Iterator[StopEndpoints]:
    server = HTTPServer(("127.0.0.1", 0), _Owners)
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}
    )
    serving.start()
    _Owners.asked = []
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield StopEndpoints(tmp_path, url, url, url)
    finally:
        server.shutdown()
        serving.join(timeout=5)
        server.server_close()


def _registry(tmp_path: Path) -> Path:
    registry = tmp_path / "apps.toml"
    registry.write_text(
        '[[apps]]\nname = "budget"\nprogram = "budget-app"\npriority = "user"\n\n'
        '[[apps]]\nname = "files"\nprogram = "files"\npriority = "files"\n'
    )
    return registry


def test_only_the_users_own_apps_are_quit_and_through_the_shell_which_closes_their_windows(
    tmp_path: Path, endpoints: StopEndpoints
) -> None:
    registry = _registry(tmp_path)

    actions.stop_app("budget-app", registry=registry, endpoints=endpoints)
    with pytest.raises(actions.StopRefusedError) as built_in:
        actions.stop_app("files", registry=registry, endpoints=endpoints)

    assert built_in.value.status == 403
    # The app is quit by its name, not its program; the built-in one was never asked about.
    assert _Owners.asked == ["/api/apps/budget/quit"]


def test_a_chat_and_a_browser_are_stopped_through_their_owners(
    endpoints: StopEndpoints,
) -> None:
    actions.stop("chat", "chat-123", endpoints)
    actions.stop("browser", "browser-1", endpoints)

    assert _Owners.asked == ["/api/chats/chat-123/stop", "/browsers/browser-1/stop"]


def test_a_chats_code_checkers_are_told_to_stop_and_a_chat_without_any_is_refused() -> (
    None
):
    # A real process to signal, under a made-up chat whose pid exists only in the walk.
    checker = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal; signal.pause()  # fake pyright-langserver",
        ]
    )
    try:
        procs = {
            99901: Process(
                99901,
                1,
                0,
                ["claude", "--settings", "/home/user/.mngr/agents/agent-abc/x"],
            ),
            checker.pid: Process(
                checker.pid, 99901, 0, ["node", "pyright-langserver", "--stdio"]
            ),
        }

        stopped = actions.stop_checkers("agent-abc", procs, {})

        assert stopped == 1
        assert checker.wait(timeout=10) == -15
    finally:
        if checker.poll() is None:
            checker.kill()
    with pytest.raises(actions.StopRefusedError) as refused:
        actions.stop_checkers("agent-nobody", procs, {})
    assert refused.value.status == 404


def test_an_unknown_kind_is_refused_before_anything_runs() -> None:
    with pytest.raises(actions.StopRefusedError) as refused:
        actions.stop("service", "sshd")
    assert refused.value.status == 400

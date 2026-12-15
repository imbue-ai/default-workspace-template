"""Fixtures for the scripts' tests: a fake chat app and a fake ``mngr`` for message_chat.py and
run_in_background.py, an artifact server that fails on cue for _download.sh, a marker root of its
own for every test, so no test marks a chat busy in the real checkout, and the exited pid, live
processes and worktree the marker tests build on."""

from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from chat_background_tasks import markers
from workspace_bare_scripts import message_chat


@pytest.fixture(autouse=True)
def background_task_markers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The background-task marker root every script (and every subprocess a test starts) writes
    and reads, in place of the checkout's ``data/.apps/chat/background_tasks``."""
    root = tmp_path / "background_tasks"
    monkeypatch.setenv(markers.MARKER_ROOT_ENV, str(root))
    return root


@pytest.fixture
def exited_pid() -> int:
    """The pid of a process that has already exited, which a marker naming it is stale by."""
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def _sleeping_process_named(directory: Path, name: str) -> subprocess.Popen[bytes]:
    sleep = shutil.which("sleep")
    assert sleep is not None
    directory.mkdir()
    executable = directory / name
    # A link, not a copy: macOS kills a copied system binary, and a process run through a link is
    # named after the link.
    executable.symlink_to(sleep)
    return subprocess.Popen([str(executable), "60"])


@pytest.fixture
def live_claude_pid(tmp_path: Path) -> Iterator[int]:
    """The pid of a live process whose executable is named ``claude``, as an agent's main claude is."""
    process = _sleeping_process_named(tmp_path / "claude-bin", "claude")
    yield process.pid
    process.kill()
    process.wait()


@pytest.fixture
def live_other_pid(tmp_path: Path) -> Iterator[int]:
    """The pid of a live process that is not a claude."""
    process = _sleeping_process_named(tmp_path / "other-bin", "sleeper")
    yield process.pid
    process.kill()
    process.wait()


@pytest.fixture
def main_checkout_and_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """A git main checkout with one commit, and a worker's worktree of it, as ``(main, worktree)``."""
    main = tmp_path / "workspace"
    main.mkdir()
    worktree = tmp_path / "worktrees" / "worker"
    for args in (
        ("init", "-q", "-b", "main"),
        (
            "-c",
            "user.email=t@example.com",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "root",
        ),
        ("worktree", "add", "-q", "-b", "worker", str(worktree)),
    ):
        subprocess.run(["git", *args], cwd=main, check=True, capture_output=True)
    return main, worktree


@pytest.fixture(autouse=True)
def _clear_github_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the runner's GitHub Actions environment out of these tests.

    ``check_changelog_entries`` reads the branch and the diff base from the
    process environment -- ``resolve_diff_base`` takes ``CHANGELOG_BASE_REF``
    then ``GITHUB_BASE_REF``, and ``detect_branch`` takes ``GITHUB_HEAD_REF``
    then ``GITHUB_REF_NAME`` -- while its tests run it against throwaway repos
    built in ``tmp_path``. Under CI those variables describe the *real* PR, so
    they answer questions about a repo the test never created.

    The base bites hardest: a stacked PR's base branch does not exist in a
    throwaway repo, and ``resolve_diff_base`` deliberately raises rather than
    falling back to ``main`` for an unresolvable named base. All four are
    cleared regardless, since the branch pair is read by the same module.

    The tests that exercise a named base set their own value, which still wins
    because that happens inside the test body.
    """
    for var in (
        "CHANGELOG_BASE_REF",
        "GITHUB_BASE_REF",
        "GITHUB_HEAD_REF",
        "GITHUB_REF_NAME",
    ):
        monkeypatch.delenv(var, raising=False)


class _FakeChatAppHandler(BaseHTTPRequestHandler):
    """The chat app's send route, answering a scripted sequence of verdicts, and its GET routes,
    answering what ``server.get_answers`` holds per path (404 for any other)."""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        server: Any = self.server
        status, answer_body = server.get_answers.get(
            self.path, (404, {"detail": "not found"})
        )
        payload = json.dumps(answer_body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        server: Any = self.server
        body_length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(body_length) or b"{}")
        server.posted.append((self.path, body))
        is_dropped = server.drop_connections or server.requests_left_to_drop > 0
        server.requests_left_to_drop = max(server.requests_left_to_drop - 1, 0)
        if is_dropped:
            # The request was taken; the socket closes with no answer at all.
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        # The last scripted answer repeats, so a test scripts only the transitions it is about.
        status, answer_body = (
            server.answers.pop(0) if len(server.answers) > 1 else server.answers[0]
        )
        payload = json.dumps(answer_body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class _FakeChatAppServer(ThreadingHTTPServer):
    answers: list[tuple[int, Any]]
    get_answers: dict[str, tuple[int, Any]]
    posted: list[tuple[str, Any]]
    drop_connections: bool
    requests_left_to_drop: int


@pytest.fixture
def fake_chat_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A chat app over loopback, registered under the ``chat`` row of a registry the script reads.

    ``server.answers`` is the sequence of ``(status, body)`` the send route gives, the last one
    repeating; ``server.get_answers`` maps a GET path to its ``(status, body)``; ``server.posted``
    is every ``(path, body)`` it received; ``server.drop_connections``
    makes it read each request and then close the connection without answering, and
    ``server.requests_left_to_drop`` does that to only the next that many.
    """
    server = _FakeChatAppServer(("127.0.0.1", 0), _FakeChatAppHandler)
    server.answers = [(200, {"status": "ok"})]
    server.get_answers = {}
    server.posted = []
    server.drop_connections = False
    server.requests_left_to_drop = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    registry = tmp_path / "apps.toml"
    registry.write_text(
        f'[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:{server.server_address[1]}"\n'
    )
    monkeypatch.setenv(message_chat.ENV_APPS_FILE, str(registry))
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def fake_mngr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A ``mngr`` on PATH that records its argv, the message file's contents and its cwd, prints
    ``$FAKE_MNGR_STDOUT`` (default nothing), then exits with the code in ``$FAKE_MNGR_EXIT``
    (default 0). A ``mngr list`` prints ``$FAKE_MNGR_LIST_STDOUT`` and exits with
    ``$FAKE_MNGR_LIST_EXIT`` instead, so a listing and the command after it answer apart.
    Returns the file the record is written to."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    record = tmp_path / "mngr-calls.json"
    fake = bin_dir / "mngr"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "argv = sys.argv[1:]\n"
        "text = open(argv[argv.index('--message-file') + 1]).read() if '--message-file' in argv else None\n"
        f"with open({str(record)!r}, 'a') as handle:\n"
        "    handle.write(json.dumps({'argv': argv, 'text': text, 'cwd': os.getcwd()}) + '\\n')\n"
        "if argv[:1] == ['list']:\n"
        "    sys.stdout.write(os.environ.get('FAKE_MNGR_LIST_STDOUT', ''))\n"
        "    raise SystemExit(int(os.environ.get('FAKE_MNGR_LIST_EXIT', '0')))\n"
        "sys.stdout.write(os.environ.get('FAKE_MNGR_STDOUT', ''))\n"
        "raise SystemExit(int(os.environ.get('FAKE_MNGR_EXIT', '0')))\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    return record


class _FlakyArtifactHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, _FlakyArtifactServer)
        now = time.monotonic()
        server.request_count += 1
        if server.first_request_at is None:
            server.first_request_at = now
        if now - server.first_request_at < server.fail_for_seconds:
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(server.body)))
        self.end_headers()
        if server.cut_offs_left > 0:
            server.cut_offs_left -= 1
            self.wfile.write(server.body[: len(server.body) // 2])
            self.close_connection = True
            return
        self.wfile.write(server.body)


class _FlakyArtifactServer(ThreadingHTTPServer):
    url: str
    body: bytes
    fail_for_seconds: float
    cut_offs_left: int
    request_count: int
    first_request_at: float | None


@pytest.fixture
def flaky_artifact_server() -> Iterator[_FlakyArtifactServer]:
    """One artifact at ``server.url`` over loopback, served whole unless told to fail.

    It answers 500 to every GET until ``server.fail_for_seconds`` after the first one arrived, then
    cuts the next ``server.cut_offs_left`` transfers off halfway through ``server.body`` before
    serving it whole. ``server.request_count`` is how many GETs arrived.
    """
    server = _FlakyArtifactServer(("127.0.0.1", 0), _FlakyArtifactHandler)
    server.url = f"http://127.0.0.1:{server.server_address[1]}/artifact"
    server.body = os.urandom(64 * 1024)
    server.fail_for_seconds = 0.0
    server.cut_offs_left = 0
    server.request_count = 0
    server.first_request_at = None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

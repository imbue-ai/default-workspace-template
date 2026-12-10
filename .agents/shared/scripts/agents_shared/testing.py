"""Test helpers shared by the suites of the scripts that boot isolated instances."""

from __future__ import annotations

import contextlib
import os
import subprocess
import threading
from collections.abc import Generator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import FloatRect, Locator
from werkzeug.serving import make_server

from agents_shared import preview_wrapper_app
from agents_shared.preview_frame import FrameKind
from agents_shared.preview_wrapper_server import ChatSender, ChatSendResult


def _hermetic_git_env() -> dict[str, str]:
    """The environment for a test's git: identity pinned and the user's git config
    disabled, so a developer's gpgsign or hooks cannot make it flaky."""
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "Test Workspace",
        "GIT_AUTHOR_EMAIL": "workspace@example.invalid",
        "GIT_COMMITTER_NAME": "Test Workspace",
        "GIT_COMMITTER_EMAIL": "workspace@example.invalid",
    }


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        env=_hermetic_git_env(),
    )


def add_linked_worktree(live: Path, worktree: Path) -> None:
    """Commit everything under ``live`` as a new git checkout and add ``worktree`` as a linked worktree of it.

    ``data/`` is left out of the commit, as the workspace's ``.gitignore`` leaves it out,
    so the worktree holds the committed code and none of the live checkout's data.
    """
    live.mkdir(parents=True, exist_ok=True)
    (live / ".gitignore").write_text("data/\n")
    _git(live, "init", "-q", "-b", "main")
    _git(live, "add", "-A")
    _git(live, "commit", "-q", "-m", "workspace")
    _git(live, "worktree", "add", "-q", "-b", "mngr/change", str(worktree))


@dataclass
class RecordingChatSender:
    """Stands in for a frame's send to the chat app: records each send and answers ``result``."""

    result: ChatSendResult = ChatSendResult(True, "")
    sends: list[tuple[str, str, str | None]] = field(default_factory=list)

    def __call__(
        self, chat_id: str, text: str, identity_header: str | None
    ) -> ChatSendResult:
        self.sends.append((chat_id, text, identity_header))
        return self.result


@contextlib.contextmanager
def running_wrapper(
    apps_file: Path,
    inner_service: str,
    *,
    kind: FrameKind = FrameKind.MOCK,
    chat_id: str | None = None,
    send_to_chat: ChatSender | None = None,
) -> Generator[str]:
    """A frame's wrapper server showing "Inbox" on a free loopback port, yielding its URL; shut down on exit."""
    app = preview_wrapper_app.create_app(
        apps_file=apps_file,
        inner_service=inner_service,
        title="Inbox",
        kind=kind,
        chat_id=chat_id,
        send_to_chat=send_to_chat,
    )
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@contextlib.contextmanager
def serving_on_loopback(handler: type[BaseHTTPRequestHandler]) -> Generator[str]:
    """``handler`` served on a free loopback port, yielding its base URL (no trailing slash); shut down on exit."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def settled_box(locator: Locator) -> FloatRect:
    """Where ``locator``'s element is once its entrance animations have finished, which move and scale it."""
    locator.evaluate(
        "element => Promise.all(element.getAnimations().map(animation => animation.finished))"
    )
    box = locator.bounding_box()
    assert box is not None
    return box

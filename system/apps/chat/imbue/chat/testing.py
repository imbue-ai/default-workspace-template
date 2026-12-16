"""Shared test fakes for the chat package.

Houses deterministic stand-ins for outside-world dependencies that
`ClaudeAuthService` takes as constructor-injected callables
(`command_runner`, `pexpect_spawner`). Both `claude_auth_test.py` and
`harnesses/claude/auth_endpoints_test.py` need the same fakes, so they live here
rather than being copy-pasted into each test module.

Also houses `build_test_state`, the test-side composition root: it builds a
`ChatAppState` with fakes for whichever collaborators a test overrides and cheap real
instances for the rest, mirroring `main.build_production_state` without ever starting
the agent manager.
"""

from __future__ import annotations

import base64
import errno
import fcntl
import io
import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from concurrent.futures import Executor
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from typing import Final
from typing import Self
from unittest.mock import patch
from uuid import uuid4

import httpx
import pexpect
import pytest
import simple_websocket
import tomlkit
from app_manifest.testing import write_app_manifest
from chat_background_tasks import markers
from chat_background_tasks.markers import TaskSource
from flask import Flask
from flask import request
from onboarding_activity.markers import MARKER_DIR_ENV
from pydantic import Field
from pydantic import PrivateAttr
from workspace_layout.client import DisconnectedShell
from workspace_layout.interfaces import ShellLayoutInterface

from imbue.chat.accounts import commit_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.activity_state import ActivityState
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import MngrMessenger
from imbue.chat.agent_discovery import SendDelivery
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_discovery import SendFailure
from imbue.chat.agent_discovery import discover_agents
from imbue.chat.agent_discovery import read_claude_config_dir_from_env_file
from imbue.chat.agent_manager import AgentManager
from imbue.chat.agent_manager import _account_binding_args
from imbue.chat.agent_manager import _build_chat_create_command
from imbue.chat.authors import AuthorStore
from imbue.chat.background_tasks import BackgroundTaskReader
from imbue.chat.chat_handoffs import HandoffCancelledError
from imbue.chat.chat_handoffs import SuccessorCreateSpec
from imbue.chat.chat_handoffs import prompt_message_id
from imbue.chat.chat_naming import ChatNamer
from imbue.chat.chat_records import ChatAgentEntry
from imbue.chat.chat_records import ChatHandoffRecord
from imbue.chat.chat_records import ChatRebindRecord
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import InMemoryChatRecordStore
from imbue.chat.config import Config
from imbue.chat.create_defaults import LOCAL_SETTINGS_FILENAME
from imbue.chat.create_defaults import TYPE_KEY
from imbue.chat.event_queues import AgentEventQueues
from imbue.chat.harnesses.auth_flows import AuthFlowService
from imbue.chat.harnesses.claude.auth import ClaudeAuthService
from imbue.chat.harnesses.codex.watcher import codex_sessions_dir
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.interrupt import MESSAGE_LOCK_FILENAME
from imbue.chat.harnesses.message_display import HANDOFF_SUMMARY_COMMAND
from imbue.chat.harnesses.mock_transcript_reader_test import ListTranscriptReader
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.signed_in import SignedIn
from imbue.chat.lounge import LoungeKeeper
from imbue.chat.mentions import MentionStore
from imbue.chat.model_prices import ModelPriceTable
from imbue.chat.models import ActiveAgentSnapshot
from imbue.chat.models import AgentStateItem
from imbue.chat.models import ChatSnapshot
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HeldSend
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import ModelApplyError
from imbue.chat.models import ModelPick
from imbue.chat.models import ProvisionalChat
from imbue.chat.models import ProvisionalChatPhase
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatKind
from imbue.chat.primitives import ChatStatus
from imbue.chat.roster_client import RosterClient
from imbue.chat.secret_requests import SecretRequestStore
from imbue.chat.server import create_application
from imbue.chat.server import publish_switch
from imbue.chat.shell_client import build_chat_shell_client
from imbue.chat.state import ChatAppState
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.suggestions import Suggestion
from imbue.chat.suggestions import SuggestionSource
from imbue.chat.tray_feed import TrayFeed
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.chat.wsgi import make_threaded_server
from imbue.chat.wsgi import make_threaded_server_on
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.mngr.api.find import AgentMatch
from imbue.mngr.api.message import AgentSendFailure
from imbue.mngr.api.message import MessageResult
from imbue.mngr.api.observe import acquire_observe_lock
from imbue.mngr.api.observe import release_observe_lock
from imbue.mngr.config.data_types import MngrContext
from imbue.mngr.errors import AgentIdNotFoundError
from imbue.mngr.errors import SendFailureKind
from imbue.mngr.primitives import AgentId
from imbue.mngr.primitives import AgentName
from imbue.mngr.primitives import HostId
from imbue.mngr.primitives import HostName
from imbue.mngr.primitives import ProviderInstanceName
from imbue.mngr.utils.polling import poll_until
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_claude.claude_config import COMPACTING_MARKER_FILENAME
from imbue.mngr_claude.claude_config import LAST_COMPACTION_FILENAME
from imbue.mngr_codex.codex_config import parse_codex_cli_version
from imbue.system_interface.app_context import SystemInterfaceState
from imbue.system_interface.config import Config as ShellConfig
from imbue.system_interface.server import create_application as create_shell_application
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import write_registry
from imbue.system_interface.testing import build_test_state as build_shell_test_state
from imbue.system_interface.testing import listening_loopback_socket
from imbue.system_interface.wsgi import make_threaded_server_on as make_shell_server_on

# The workspace's browser engine is Fortress (a stealth-patched Chromium fork)
# provisioned by env-converge. Playwright's own browser-cache lookup only
# auto-discovers builds Playwright downloaded itself, so launches must name
# this binary explicitly via ``executable_path`` (see the
# ``browser_type_launch_args`` fixture override in ``conftest.py``).
FORTRESS_CHROMIUM_PATH = Path("/opt/fortress/tilion-fortress/tilion")


class FixedPriceTable(ModelPriceTable):
    """A price table that never reads or fetches: replies are estimated at ``fixed_prices`` (LiteLLM's own shape)."""

    path: Path = Field(default=Path("/nonexistent/model_prices.json"), frozen=True, description="Never read")
    is_fetching: bool = Field(default=False, frozen=True, description="Never fetches")
    fixed_prices: Mapping[str, Any] = Field(
        description="The prices every reply is estimated at; a test sets new ones to stand for a newer table"
    )

    def prices(self) -> Mapping[str, Any]:
        return self.fixed_prices


def settle_usage_totals(manager: AgentManager) -> None:
    """Run the usage poller until every chat's running totals are counted: a pass queues the finished agents' shares
    it lacks for their own reader thread, and the pass after that thread is done counts them in."""
    manager._usage_state_poller.poll_once()
    wait_for(
        lambda: not manager._is_finished_usage_reader_running,
        timeout=10.0,
        poll_interval=0.01,
        error_message="the finished agents' usage reads did not finish",
    )
    manager._usage_state_poller.poll_once()


@contextmanager
def agent_message_lock(agent_state_dir: Path) -> Generator[None, None, None]:
    """Hold mngr's per-agent ``message.lock`` for the duration of the block (blocking acquire).

    A test-only helper: the conservation storms stage a completed in-flight send by taking the
    same exclusive flock mngr's send holds (``BaseAgent._message_lock`` -- same filename, same
    agent state dir) so a stop/flush executor under test contends with it exactly as it would in
    production. Nothing in production takes this blocking lock (the executors use the bounded
    ``try_hold_message_lock``), which is why it lives here rather than in the harness code.
    """
    lock_path = agent_state_dir / MESSAGE_LOCK_FILENAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


@contextmanager
def observer_holding_the_lock(events_base_dir: Path) -> Generator[None, None, None]:
    """Hold the observe lock for the body, standing in for a live ``mngr observe``.

    The chat's follower reads the lock as the observer's liveness, so a test that wants
    the stream to count as up holds it while writing events with mngr's own writer.
    """
    fd = acquire_observe_lock(events_base_dir)
    try:
        yield
    finally:
        release_observe_lock(fd)


class StandInToolUse(FrozenModel):
    """A tool call the stand-in answers a message request with, in place of text."""

    tool_use_id: str = Field(description="The id Claude Code echoes back on the call's tool_result")
    name: str = Field(description="The tool to call, e.g. ``Read``")
    arguments: dict[str, Any] = Field(description="The tool's input")


# What a stand-in answers a request with: its status, its content type and its body.
_StandInAnswer = tuple[int, str, bytes]


class _LoopbackStandInApi:
    """A loopback HTTP server that records every request it gets and answers each with ``answer``.

    Each record in ``captured`` holds the request's method, path, ``x-api-key`` and ``authorization`` headers and
    JSON body; ``answer`` gets the method, the path without its query, and the body.
    """

    def __init__(self, answer: Callable[[str, str, dict[str, Any]], _StandInAnswer]) -> None:
        self.captured: list[dict[str, Any]] = []
        self.first_request_event = threading.Event()
        captured = self.captured
        first_request_event = self.first_request_event

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                raw_body = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw_body) if raw_body else {}
                except ValueError:
                    body = {}
                captured.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "x-api-key": self.headers.get("x-api-key"),
                        "authorization": self.headers.get("authorization"),
                        "body": body,
                    }
                )
                first_request_event.set()
                status, content_type, payload = answer(self.command, self.path.split("?")[0], body)
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST

            # Signature mirrors BaseHTTPRequestHandler.log_message (including
            # the builtin-shadowing `format` name) to satisfy override checks.
            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


class StandInAnthropicApi(_LoopbackStandInApi):
    """A loopback stand-in for the Anthropic API, to point Claude Code at with ``ANTHROPIC_BASE_URL``.

    It records every request's path, auth headers and body. With ``reply_for`` set, ``POST /v1/messages`` gets a
    valid answer carrying the text or tool call ``reply_for`` picks from the request body: the server-sent events of
    a streamed message when the request asks for a stream, else the message as JSON. Every other request, and every
    request when ``reply_for`` is None, is answered 401, which is enough to observe the credential a request carries.
    """

    def __init__(self, reply_for: Callable[[dict[str, Any]], str | StandInToolUse] | None = None) -> None:
        def _answer(method: str, path: str, body: dict[str, Any]) -> _StandInAnswer:
            if reply_for is None or method != "POST" or path != "/v1/messages":
                return 401, "application/json", _anthropic_error("authentication_error", "stand-in")
            model = str(body.get("model", "claude-haiku-4-5"))
            reply = reply_for(body)
            if body.get("stream"):
                return 200, "text/event-stream", _streamed_message_events(model, reply)
            return 200, "application/json", json.dumps(_message(model, reply)).encode()

        super().__init__(_answer)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _anthropic_error(error_type: str, message: str) -> bytes:
    return json.dumps({"type": "error", "error": {"type": error_type, "message": message}}).encode()


def _content_block(reply: str | StandInToolUse) -> dict[str, Any]:
    if isinstance(reply, StandInToolUse):
        return {"type": "tool_use", "id": reply.tool_use_id, "name": reply.name, "input": reply.arguments}
    return {"type": "text", "text": reply}


def _stop_reason(reply: str | StandInToolUse) -> str:
    return "tool_use" if isinstance(reply, StandInToolUse) else "end_turn"


def _message(model: str, reply: str | StandInToolUse) -> dict[str, Any]:
    return {
        "id": "msg_stand_in",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [_content_block(reply)],
        "stop_reason": _stop_reason(reply),
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def _streamed_message_events(model: str, reply: str | StandInToolUse) -> bytes:
    started = {
        **_message(model, ""),
        "content": [],
        "stop_reason": None,
        "usage": {"input_tokens": 10, "output_tokens": 1},
    }
    # A streamed block opens empty and its content arrives as one delta: a tool call's input as partial JSON.
    if isinstance(reply, StandInToolUse):
        opening_block = {**_content_block(reply), "input": {}}
        delta = {"type": "input_json_delta", "partial_json": json.dumps(reply.arguments)}
    else:
        opening_block = {"type": "text", "text": ""}
        delta = {"type": "text_delta", "text": reply}
    events: list[tuple[str, dict[str, Any]]] = [
        ("message_start", {"type": "message_start", "message": started}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": opening_block}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": _stop_reason(reply), "stop_sequence": None},
                "usage": {"output_tokens": 5},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


def _protobuf_bytes_field(field_number: int, value: bytes) -> bytes:
    # Every length here is under 128, so the length is a single varint byte.
    assert len(value) < 0x80
    return bytes([(field_number << 3) | 2, len(value)]) + value


def anthropic_thinking_block_signature(block_kind: str) -> str:
    """A minimal stand-in for an Anthropic Messages API thinking-block signature carrying ``block_kind``.

    Only the nesting the chat reads is real (field 2, then 1, then 8 holds the kind, beside a
    varint and opaque bytes like a real one); the rest of a real signature is encrypted.
    """
    kind_message = bytes([0x08, 19]) + _protobuf_bytes_field(8, block_kind.encode())
    envelope = _protobuf_bytes_field(1, kind_message) + _protobuf_bytes_field(5, b"\x00" * 16)
    return base64.b64encode(bytes([0x08, 4]) + _protobuf_bytes_field(2, envelope)).decode()


class StandInOpenAiResponsesApi(_LoopbackStandInApi):
    """A loopback stand-in for the OpenAI Responses API, for a codex model provider whose ``base_url`` is ``base_url``.

    It records every request's method, path, ``authorization`` header and body. ``POST /v1/responses`` gets the
    server-sent events of a completed response carrying the text ``reply_for`` picks from the request body; every
    other request is answered 404.
    """

    def __init__(self, reply_for: Callable[[dict[str, Any]], str]) -> None:
        def _answer(method: str, path: str, body: dict[str, Any]) -> _StandInAnswer:
            if method == "POST" and path == "/v1/responses":
                events = _streamed_response_events(str(body.get("model", "gpt-stand-in")), reply_for(body))
                return 200, "text/event-stream", events
            error = {"error": {"message": "stand-in", "type": "invalid_request_error", "code": "not_found"}}
            return 404, "application/json", json.dumps(error).encode()

        super().__init__(_answer)

    @property
    def base_url(self) -> str:
        """The provider ``base_url``: codex posts a turn to ``<base_url>/responses``."""
        return f"http://127.0.0.1:{self.port}/v1"

    def response_requests(self) -> list[dict[str, Any]]:
        """The ``POST /v1/responses`` requests recorded so far, the turns codex sent."""
        return [request for request in list(self.captured) if request["path"].split("?")[0] == "/v1/responses"]


def _streamed_response_events(model: str, reply: str) -> bytes:
    """A completed response carrying ``reply`` as one assistant message, the events codex's stream reader takes."""
    message_id = "msg_stand_in"
    opening_message = {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "status": "in_progress",
        "content": [],
    }
    finished_message = {
        **opening_message,
        "status": "completed",
        "content": [{"type": "output_text", "text": reply, "annotations": []}],
    }
    response = {"id": "resp_stand_in", "object": "response", "model": model}
    events: list[dict[str, Any]] = [
        {"type": "response.created", "response": {**response, "status": "in_progress"}},
        {"type": "response.output_item.added", "output_index": 0, "item": opening_message},
        {"type": "response.output_text.delta", "item_id": message_id, "output_index": 0, "delta": reply},
        {"type": "response.output_item.done", "output_index": 0, "item": finished_message},
        {
            "type": "response.completed",
            "response": {
                **response,
                "status": "completed",
                "output": [finished_message],
                "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            },
        },
    ]
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()


def _skip_unless_pinned(agent_type: str, is_pinned: Callable[[str, str], bool]) -> None:
    """Skip the calling test unless ``is_pinned(<agent_type> --version output, pin)`` holds for the binary on PATH."""
    if shutil.which(agent_type) is None:
        pytest.skip(f"{agent_type} binary not on PATH")
    installed = subprocess.run([agent_type, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    settings = tomllib.loads((Path(__file__).parents[5] / ".mngr" / "settings.toml").read_text())
    pinned = settings["agent_types"][agent_type]["version"]
    if not is_pinned(installed, pinned):
        pytest.skip(f"{agent_type} on PATH is {installed!r}, not the pinned {pinned!r}; these tests assert the pin")


def skip_unless_pinned_claude() -> None:
    """Skip the calling test unless ``claude`` on PATH is the version ``.mngr/settings.toml`` pins.

    For the ``real_claude`` tests, which assert behaviours of the exact binary workspaces ship.
    """
    _skip_unless_pinned("claude", lambda installed, pinned: installed.startswith(pinned))


def skip_unless_pinned_codex() -> None:
    """Skip the calling test unless ``codex`` on PATH is the version ``.mngr/settings.toml`` pins.

    For the ``real_codex`` tests, which assert behaviours of the exact binary workspaces ship.
    """
    _skip_unless_pinned("codex", lambda installed, pinned: parse_codex_cli_version(installed) == pinned)


def skip_unless_mngr_agent_can_start() -> None:
    """Skip the calling test unless a real ``mngr create`` can start an agent here (mngr, tmux and git on PATH)."""
    for binary in ("mngr", "tmux", "git"):
        if shutil.which(binary) is None:
            pytest.skip(f"{binary} not on PATH")


def skip_unless_real_claude_agent_can_start() -> None:
    """Skip the calling test unless ``real_claude_agent`` can start the pinned ``claude``."""
    skip_unless_pinned_claude()
    skip_unless_mngr_agent_can_start()


def skip_unless_real_codex_agent_can_start() -> None:
    """Skip the calling test unless ``real_codex_agent`` can start the pinned ``codex``."""
    skip_unless_pinned_codex()
    skip_unless_mngr_agent_can_start()


def prepare_isolated_mngr_host_dir(host_dir: Path) -> None:
    """An isolated mngr host dir with its own profile, opted into pytest, local provider only.

    A real ``mngr`` spawned from a test inherits ``PYTEST_CURRENT_TEST`` and refuses any
    config that does not opt in, so the profile written here is the only one it may load.
    """
    profile_dir = host_dir / "profiles" / "isolated"
    profile_dir.mkdir(parents=True)
    (host_dir / "config.toml").write_text('profile = "isolated"\n')
    (profile_dir / "settings.toml").write_text(
        "is_allowed_in_pytest = true\n\n[providers.modal]\nis_enabled = false\n\n[providers.docker]\nis_enabled = false\n"
    )
    (profile_dir / "tmux_onboarding_shown").write_text("")


_REAL_AGENT_CREATE_TIMEOUT_SECONDS: Final[float] = 300.0


def environment_without_own_agent_identity() -> dict[str, str]:
    """This process's environment without the conftest's own-agent identity, which would make mngr act as that agent."""
    return {key: value for key, value in os.environ.items() if not key.startswith("MNGR_AGENT_")}


def run_mngr_in(project_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the ``mngr`` CLI in ``project_dir`` as no agent of its own, capturing its output."""
    return subprocess.run(
        ["mngr", *args],
        cwd=project_dir,
        env=environment_without_own_agent_identity(),
        capture_output=True,
        text=True,
        timeout=180,
    )


def published_agent_state(project_dir: Path, agent_name: str) -> str:
    """The lifecycle state ``mngr list`` publishes for the local agent ``agent_name``."""
    listing = run_mngr_in(project_dir, "list", "--provider", "local", "--format", "json")
    assert listing.returncode == 0, f"mngr list failed:\n{listing.stdout}\n{listing.stderr}"
    (agent,) = [agent for agent in json.loads(listing.stdout)["agents"] if agent["name"] == agent_name]
    return agent["state"]


def wait_for_published_agent_state(project_dir: Path, agent_name: str, is_wanted: Callable[[str], bool]) -> str:
    """Poll the agent's published state until ``is_wanted`` accepts it; return the last state read either way."""
    states_read: list[str] = []

    def _is_wanted_state_read() -> bool:
        states_read.append(published_agent_state(project_dir, agent_name))
        return is_wanted(states_read[-1])

    poll_until(_is_wanted_state_read, timeout=60)
    return states_read[-1]


@contextmanager
def private_tmux_server(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """Point every tmux call (mngr's subprocesses and its in-process sends) at a server of this test's own.

    The directory is short because tmux refuses a socket path over about 100 bytes. The server's sessions are
    killed by name at the end, never with ``kill-server``.
    """
    tmux_dir = Path(tempfile.mkdtemp(prefix="tmx", dir="/tmp"))
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("TMUX_TMPDIR", str(tmux_dir))
    socket_path = tmux_dir / f"tmux-{os.getuid()}" / "default"
    try:
        yield
    finally:
        if socket_path.exists():
            listed = subprocess.run(
                ["tmux", "-S", str(socket_path), "list-sessions", "-F", "#{session_name}"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            for session_name in listed.stdout.split():
                subprocess.run(
                    ["tmux", "-S", str(socket_path), "kill-session", "-t", f"={session_name}"],
                    capture_output=True,
                    timeout=30,
                )
        shutil.rmtree(tmux_dir, ignore_errors=True)


def make_git_project(project_dir: Path) -> None:
    """An empty git repository with one commit, for ``mngr create`` to start an agent in."""
    project_dir.mkdir()
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@test.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@test.com",
    }
    subprocess.run(["git", "init", "-q", str(project_dir)], check=True, timeout=30)
    subprocess.run(
        ["git", "-C", str(project_dir), "commit", "-q", "--allow-empty", "-m", "init"],
        check=True,
        env=git_env,
        timeout=30,
    )


def prepare_stand_in_claude_profile(host_dir: Path, api: StandInAnthropicApi, api_key: str) -> None:
    """An isolated mngr profile whose Claude agents start without dialogs and talk to ``api``.

    The URL and key go in the agent's settings ``env``, which Claude Code applies over its process environment
    (``test_claude_settings_env_auth.py``), so a key the agent's login shell exports cannot replace the stand-in's.
    The ``env`` extends the home settings' own rather than replacing it, which mngr refuses as a narrowing.
    """
    prepare_isolated_mngr_host_dir(host_dir)
    with (host_dir / "profiles" / "isolated" / "settings.toml").open("a") as settings:
        settings.write(
            "\n[agent_types.claude]\nauto_dismiss_dialogs_at_startup = true\n"
            "\n[agent_types.claude.settings_overrides.env]\n"
            f'ANTHROPIC_BASE_URL = "{api.base_url}"\n'
            f'ANTHROPIC_API_KEY = "{api_key}"\n'
            '\n[agent_types.claude.settings_overrides.__mngr_merge]\n"env" = "extend"\n'
        )


@contextmanager
def _real_mngr_agent(
    agent_type: str, project_dir: Path, log_path: Path, agent_name: str
) -> Generator[AgentInfo, None, None]:
    """An agent of ``agent_type`` ``mngr create`` starts in ``project_dir``, destroyed on exit; mngr's output goes to ``log_path``."""
    try:
        with open(log_path, "ab") as log:
            created = subprocess.run(
                ["mngr", "create", agent_name, "--type", agent_type, "--no-connect", "--transfer", "none", "--yes"],
                cwd=project_dir,
                env=environment_without_own_agent_identity(),
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=_REAL_AGENT_CREATE_TIMEOUT_SECONDS,
            )
        assert created.returncode == 0, f"mngr create failed:\n{log_path.read_text()[-4000:]}"
        (agent,) = [candidate for candidate in discover_agents() if candidate.name == agent_name]
        yield agent
    finally:
        with open(log_path, "ab") as log:
            subprocess.run(
                ["mngr", "destroy", agent_name, "--force"],
                cwd=project_dir,
                env=environment_without_own_agent_identity(),
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=120,
            )


@contextmanager
def real_claude_agent(project_dir: Path, log_path: Path, agent_name: str) -> Generator[AgentInfo, None, None]:
    """A Claude agent ``mngr create`` starts in ``project_dir``, destroyed on exit; mngr's output goes to ``log_path``."""
    with _real_mngr_agent("claude", project_dir, log_path, agent_name) as agent:
        yield agent


@contextmanager
def stand_in_real_claude_agent(
    project_dir: Path,
    mngr_log_path: Path,
    agent_name: str,
    reply_for: Callable[[dict[str, Any]], str | StandInToolUse],
    api_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[StandInAnthropicApi, AgentInfo], None, None]:
    """A ``real_claude_agent`` in a fresh git project at ``project_dir``, talking to a ``StandInAnthropicApi``.

    Skips the calling test unless the agent can start. Yields the stand-in, whose ``captured`` requests stay readable
    after the block, and the agent.
    """
    skip_unless_real_claude_agent_can_start()
    make_git_project(project_dir)
    # mngr approves the key it finds in its own environment, so claude asks nothing about it.
    monkeypatch.setenv("ANTHROPIC_API_KEY", api_key)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    with (
        StandInAnthropicApi(reply_for=reply_for) as api,
        private_tmux_server(monkeypatch),
    ):
        prepare_stand_in_claude_profile(Path(os.environ["MNGR_HOST_DIR"]), api, api_key)
        with real_claude_agent(project_dir, mngr_log_path, agent_name) as agent:
            yield api, agent


def last_user_message_text(body: dict[str, Any]) -> str:
    """The latest ``user`` message of a stand-in request, as JSON; a ``system`` message carrying hook output can
    follow it."""
    user_messages = [message for message in body.get("messages") or [] if message.get("role") == "user"]
    return json.dumps(user_messages[-1]) if user_messages else ""


@contextmanager
def chat_state_over(agent: AgentInfo) -> Generator[tuple[ChatAppState, AgentManager], None, None]:
    """A chat app state whose manager tracks only ``agent``, shut down on exit."""
    manager = AgentManager.build(WebSocketBroadcaster())
    seed_agent_state(manager, agent.id, name=agent.name, labels=agent.labels, harness=agent.harness)
    state = build_test_state(agent_manager=manager)
    try:
        yield state, manager
    finally:
        state.shutdown()


def send_to_real_agent(manager: AgentManager, agent: AgentInfo, text: str) -> None:
    """Send ``text`` to ``agent`` through mngr; the send must be delivered."""
    result = manager.send_message_to_agent(AgentId(agent.id), text)
    assert isinstance(result, SendDelivery), f"mngr could not deliver {text!r}: {result}"


# The provider id the stand-in codex profile defines; codex reserves ``openai``, ``ollama`` and ``lmstudio``.
_STAND_IN_CODEX_PROVIDER_ID: Final[str] = "mngr_stand_in"
# The variable the stand-in provider's ``env_key`` names, which holds the key codex sends the stand-in.
STAND_IN_CODEX_API_KEY_ENV_VAR: Final[str] = "MNGR_STAND_IN_OPENAI_API_KEY"


def prepare_stand_in_codex_profile(host_dir: Path, api: StandInOpenAiResponsesApi, api_key: str) -> None:
    """An isolated mngr profile whose codex agents start without dialogs and talk to ``api``.

    codex reads a custom model provider only from the agent's own ``CODEX_HOME`` config (a project's
    ``.codex/config.toml`` ignores ``model_providers``), which mngr writes from ``config_overrides``. The provider's
    ``env_key`` names a variable codex reads from the daemon's environment; the agent type's ``env``
    puts it in the agent's env file, which the daemon's window sources on every launch, a relaunch included.
    """
    prepare_isolated_mngr_host_dir(host_dir)
    with (host_dir / "profiles" / "isolated" / "settings.toml").open("a") as settings:
        settings.write(
            "\n[agent_types.codex]\nauto_dismiss_dialogs_at_startup = true\n"
            f'env = ["{STAND_IN_CODEX_API_KEY_ENV_VAR}={api_key}"]\n'
            f'\n[agent_types.codex.config_overrides]\nmodel_provider = "{_STAND_IN_CODEX_PROVIDER_ID}"\n'
            f"\n[agent_types.codex.config_overrides.model_providers.{_STAND_IN_CODEX_PROVIDER_ID}]\n"
            'name = "Stand-in OpenAI"\n'
            f'base_url = "{api.base_url}"\n'
            f'env_key = "{STAND_IN_CODEX_API_KEY_ENV_VAR}"\n'
            'wire_api = "responses"\n'
        )


def put_stand_in_provider_codex_on_path(
    tmp_path: Path, api: StandInOpenAiResponsesApi, api_key: str, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Put a ``codex`` first on PATH that runs the real one with ``api`` as its model provider; returns its argv log.

    For a ``codex exec --ignore-user-config`` run, which reads no provider from its ``CODEX_HOME``: the provider is
    set by ``-c`` overrides ahead of the run's own arguments.
    """
    real_codex = shutil.which("codex")
    assert real_codex is not None, "codex is not on PATH"
    monkeypatch.setenv(STAND_IN_CODEX_API_KEY_ENV_VAR, api_key)
    provider = (
        f'{{name = "Stand-in OpenAI", base_url = "{api.base_url}", '
        f'env_key = "{STAND_IN_CODEX_API_KEY_ENV_VAR}", wire_api = "responses"}}'
    )
    overrides = (
        f'model_provider="{_STAND_IN_CODEX_PROVIDER_ID}"',
        f"model_providers.{_STAND_IN_CODEX_PROVIDER_ID}={provider}",
    )
    flags = " ".join(f"-c {shlex.quote(override)}" for override in overrides)
    return put_stand_in_cli_on_path(tmp_path, "codex", f'exec {shlex.quote(real_codex)} {flags} "$@"', monkeypatch)


@contextmanager
def real_codex_agent(project_dir: Path, log_path: Path, agent_name: str) -> Generator[AgentInfo, None, None]:
    """A codex agent ``mngr create`` starts in ``project_dir``, destroyed on exit; mngr's output goes to ``log_path``."""
    with _real_mngr_agent("codex", project_dir, log_path, agent_name) as agent:
        yield agent


@contextmanager
def stand_in_real_codex_agent(
    project_dir: Path,
    mngr_log_path: Path,
    agent_name: str,
    reply_for: Callable[[dict[str, Any]], str],
    api_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[StandInOpenAiResponsesApi, AgentInfo], None, None]:
    """A ``real_codex_agent`` in a fresh git project at ``project_dir``, talking to a ``StandInOpenAiResponsesApi``.

    Skips the calling test unless the agent can start. Yields the stand-in, whose ``captured`` requests stay readable
    after the block, and the agent.
    """
    skip_unless_real_codex_agent_can_start()
    make_git_project(project_dir)
    # The user's codex home: mngr records its trust of the project in this home's config.toml and links each
    # agent's auth.json to this home's, so it must not be the developer's own ~/.codex.
    user_codex_home = project_dir.parent / "user-codex-home"
    user_codex_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(user_codex_home))
    with (
        StandInOpenAiResponsesApi(reply_for=reply_for) as api,
        private_tmux_server(monkeypatch),
    ):
        prepare_stand_in_codex_profile(Path(os.environ["MNGR_HOST_DIR"]), api, api_key)
        with real_codex_agent(project_dir, mngr_log_path, agent_name) as agent:
            yield api, agent


# The two openings of the made-up word tests: the first recurrence is given the word, the second is asked for it.
MADE_UP_WORD_FIRST_ASK: Final[str] = "Remember this made-up word"
MADE_UP_WORD_SECOND_ASK: Final[str] = "What made-up word were you asked to remember?"
MADE_UP_WORD_UNKNOWN_ANSWER: Final[str] = "Nobody has given me a word to remember."


class MadeUpWordModel:
    """A ``StandInAnthropicApi`` reply that knows the made-up word exactly when the request it answers carries it.

    Asked for the word, it names it when anything in the request holds it, and says it was given none otherwise; told
    to remember it, it repeats it. What a model knows is what its request carries, so an agent's answer shows whether
    anything of an earlier conversation reached it.
    """

    def __init__(self, word: str) -> None:
        self.word = word

    def __call__(self, body: dict[str, Any]) -> str:
        # The agent's own turns carry its tools; the side requests Claude Code makes (titles, topics) do not.
        if not body.get("tools"):
            return "ok"
        conversation = json.dumps(body.get("messages"))
        if MADE_UP_WORD_SECOND_ASK in conversation:
            return self.word if self.word in json.dumps(body) else MADE_UP_WORD_UNKNOWN_ANSWER
        if MADE_UP_WORD_FIRST_ASK in conversation:
            return self.word
        return "ok"


def keep_isolated_mngr_out_of_the_keychain(host_dir: Path) -> None:
    """Give the isolated profile's Claude agents no copy of the user's credentials, and no hook that syncs one.

    On macOS mngr copies the user's Claude credentials from the login keychain into a keychain entry of each agent's
    own; an agent that talks to a stand-in needs none.
    """
    settings_path = host_dir / "profiles" / "isolated" / "settings.toml"
    settings = tomllib.loads(settings_path.read_text())
    claude = settings.setdefault("agent_types", {}).setdefault("claude", {})
    claude.update(convert_macos_credentials=False, sync_credentials_on_login=False)
    settings_path.write_text(tomlkit.dumps(settings))


# The repo's Claude agent settings a test's agent cannot take: the launch wrapper is a script of the workspace's
# checkout, and a shared config dir would be the user's own.
_WORKSPACE_ONLY_CLAUDE_SETTINGS: Final[frozenset[str]] = frozenset({"command", "isolate_local_config_dir"})


def write_project_config_for_pytest(config_dir: Path) -> None:
    """The project config a real mngr reads in a test: the repo's ``chat`` and ``automation`` create templates, and
    its Claude agent settings (the dialogs mngr answers, the launch flags, the settings overlay) but for the ones
    only a workspace can take.

    Both layers opt into pytest, the local one before the account store writes the workspace's create defaults to
    it: mngr refuses any config a test did not write for testing, and the writer keeps the key.
    """
    committed = tomllib.loads((Path(__file__).parents[5] / ".mngr" / "settings.toml").read_text())
    claude = committed["agent_types"]["claude"]
    document = tomlkit.document()
    document["is_allowed_in_pytest"] = True
    document["agent_types"] = {
        "claude": {key: value for key, value in claude.items() if key not in _WORKSPACE_ONLY_CLAUDE_SETTINGS}
    }
    document["create_templates"] = {name: committed["create_templates"][name] for name in ("chat", "automation")}
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "settings.toml").write_text(tomlkit.dumps(document))
    (config_dir / LOCAL_SETTINGS_FILENAME).write_text("is_allowed_in_pytest = true\n")


def make_workspace_checkout(work_dir: Path, files: Sequence[tuple[str, str]] = ()) -> None:
    """A git project for the chat app to create agents in, as the workspace's checkout is: the output style the
    ``chat`` template names, the status line that records each Claude session's model and effort, ``data/`` ignored,
    and ``files`` (relative path and text) committed beside them."""
    repo_root = Path(__file__).parents[5]
    status_line = json.loads((repo_root / ".claude" / "settings.json").read_text())["statusLine"]
    make_git_project(work_dir)
    contents = {
        ".gitignore": "data/\n",
        ".claude/settings.json": json.dumps({"statusLine": status_line}),
        ".claude/output-styles/engineering-subordinate.md": (
            repo_root / ".agents" / "output-styles" / "engineering-subordinate.md"
        ).read_text(),
        **dict(files),
    }
    for relative_path, text in contents.items():
        (work_dir / relative_path).parent.mkdir(parents=True, exist_ok=True)
        (work_dir / relative_path).write_text(text)
    (work_dir / "system" / "scripts").mkdir(parents=True)
    shutil.copy2(repo_root / "system" / "scripts" / "claude_status_line.sh", work_dir / "system" / "scripts")
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@test.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@test.com",
    }
    subprocess.run(["git", "-C", str(work_dir), "add", "."], check=True, timeout=30)
    subprocess.run(
        ["git", "-C", str(work_dir), "commit", "-q", "-m", "workspace"], check=True, env=git_env, timeout=30
    )


def destroy_every_listed_agent() -> None:
    """Destroy every agent the mngr host dir of this process's environment lists."""
    for agent in discover_agents():
        subprocess.run(
            ["mngr", "destroy", agent.id, "--force"],
            env=environment_without_own_agent_identity(),
            capture_output=True,
            timeout=120,
        )


def is_chat_frontend_built() -> bool:
    """True when the chat page's bundle (``static/chat.html``) exists, which the browser tests serve."""
    return (Path(__file__).parent / "static" / "chat.html").is_file()


def is_e2e_browser_installed() -> bool:
    """True when a Chromium the e2e suite can launch is present on this host.

    Either the workspace-provisioned Fortress build (which the
    ``browser_type_launch_args`` fixture prefers) or a browser in Playwright's
    own download cache satisfies the check; with neither present the e2e tests
    skip instead of erroring at browser launch.
    """
    if FORTRESS_CHROMIUM_PATH.exists():
        return True
    env_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env_path:
        cache_dir = Path(env_path)
    elif sys.platform == "darwin":
        cache_dir = Path.home() / "Library" / "Caches" / "ms-playwright"
    else:
        cache_dir = Path.home() / ".cache" / "ms-playwright"
    return cache_dir.exists() and any(cache_dir.iterdir())


def drain_pushes(client_queue: queue.Queue[str | None]) -> list[dict[str, Any]]:
    """Every message queued so far for a registered client, in order; the client must not have been evicted."""
    messages: list[dict[str, Any]] = []
    while not client_queue.empty():
        raw = client_queue.get_nowait()
        assert raw is not None, "the broadcaster evicted the test's client"
        messages.append(json.loads(raw))
    return messages


def drain_connecting_pushes(client_queue: queue.Queue[str | None], chat_id: str) -> list[tuple[bool, bool]]:
    """Every ``(is_connecting, is_waking_up)`` pair the ``chats_updated`` pushes queued so far carried for
    ``chat_id``, in order."""
    return [
        (chat["active_agent"]["is_connecting"], chat["active_agent"]["is_waking_up"])
        for message in drain_pushes(client_queue)
        if message["type"] == "chats_updated"
        for chat in message["chats"]
        if chat["chat_id"] == chat_id
    ]


def drain_is_connecting_pushes(client_queue: queue.Queue[str | None], chat_id: str) -> list[bool]:
    """Every ``is_connecting`` value the ``chats_updated`` pushes queued so far carried for ``chat_id``, in order."""
    return [is_connecting for is_connecting, _is_waking_up in drain_connecting_pushes(client_queue, chat_id)]


def is_chat_connecting(manager: AgentManager, chat_id: str) -> bool:
    """The ``is_connecting`` the chat's current snapshot reports; the chat must have one."""
    snapshot = manager.get_chat_snapshot(chat_id)
    assert snapshot is not None
    return snapshot.active_agent.is_connecting


def is_chat_waking_up(manager: AgentManager, chat_id: str) -> bool:
    """The ``is_waking_up`` the chat's current snapshot reports; the chat must have one."""
    snapshot = manager.get_chat_snapshot(chat_id)
    assert snapshot is not None
    return snapshot.active_agent.is_waking_up


def is_chat_resending_after_sign_in(manager: AgentManager, chat_id: str) -> bool:
    """The ``is_resending_after_sign_in`` the chat's current snapshot reports; the chat must have one."""
    snapshot = manager.get_chat_snapshot(chat_id)
    assert snapshot is not None
    return snapshot.active_agent.is_resending_after_sign_in


def seed_agent_state(
    manager: AgentManager,
    agent_id: str,
    *,
    name: str,
    state: str = "RUNNING",
    labels: Mapping[str, str] | None = None,
    harness: HarnessType = HarnessType.CLAUDE,
    activity_state: ActivityState | None = None,
) -> None:
    """Insert an ``AgentStateItem`` straight into the manager's tracked map, bypassing discovery."""
    with manager._lock:
        manager._agents[agent_id] = AgentStateItem(
            id=agent_id,
            name=name,
            state=state,
            labels=dict(labels) if labels is not None else {},
            work_dir=None,
            harness=harness,
            activity_state=activity_state,
        )


def make_chat_agent_entry(
    seq: int,
    agent_id: str,
    *,
    is_archived: bool,
    harness: HarnessType = HarnessType.CLAUDE,
    final_event_count: int = 7,
    account_id: str | None = None,
) -> ChatAgentEntry:
    """One agent of a hand-built chat record: archived (ended, named, counted) or the live one.

    ``account_id`` names the account the entry ran on; None takes a per-seq placeholder.
    """
    return ChatAgentEntry(
        seq=seq,
        agent_id=agent_id,
        lane="anthropic" if harness is HarnessType.CLAUDE else "openai",
        account_id=account_id if account_id is not None else f"acct-{seq}",
        harness=harness,
        started_at=datetime(2026, 9, 1, 12, seq, tzinfo=timezone.utc),
        ended_at=datetime(2026, 9, 1, 13, seq, tzinfo=timezone.utc) if is_archived else None,
        archived_name=f"archived-{seq}-Chat-1-{agent_id}" if is_archived else None,
        final_event_count=final_event_count if is_archived else None,
    )


def make_generated_suggestions(reply_event_id: str, label: str = "Yes, go ahead") -> ChatSuggestions:
    """The set a model worked out for the reply ``reply_event_id``: one suggestion, saying ``label``."""
    return ChatSuggestions(
        after_event_id=reply_event_id,
        source=SuggestionSource.GENERATED,
        suggestions=(Suggestion(suggestion_id="generated-1", label=label),),
    )


# The repo's own handoff prompt template, so a test renders the real placeholders against the runner's fields.
CONTINUE_CHAT_TEMPLATE_PATH: Final[Path] = (
    Path(__file__).parents[5] / ".agents" / "shared" / "references" / "continue-chat.md"
)


def write_background_task_marker(
    reader: BackgroundTaskReader,
    chat_id: str,
    task_id: str,
    pid: int,
    description: str = "Rebuild the worker image",
    started_at: str = "2026-10-08T12:00:00+00:00",
    harness: str = "",
) -> None:
    """Write a marker into the chat's directory with the library's own writer: ``run_in_background``'s, or the
    named harness's."""
    task = markers.BackgroundTask(
        source=TaskSource.HARNESS if harness else TaskSource.RUN_IN_BACKGROUND,
        id=task_id,
        description=description,
        started_at=started_at,
        pid=pid,
        harness=harness,
    )
    markers.write_marker(reader.root, chat_id, task)


def remove_background_task_marker(reader: BackgroundTaskReader, chat_id: str, task_id: str) -> None:
    """Remove a ``run_in_background`` marker, as the runner does once its report is delivered."""
    markers.remove_marker(reader.root, chat_id, TaskSource.RUN_IN_BACKGROUND, task_id)


def write_summary_for_request(text: str) -> None:
    """What a fake ``deliver`` does with a handoff summary request: write a stub summary at the path it names.

    A no-op for any other message, so a fake send can call it on everything it is handed.
    """
    if not text.startswith(f"{HANDOFF_SUMMARY_COMMAND} "):
        return
    path = Path(text.split(" ", 1)[1])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Summary\n\nThe user wants the tests green.\n")


def make_chat_handoff_record(
    *,
    retiring_seq: int,
    next_agent_id: str,
    phase: HandoffPhase = HandoffPhase.SUMMARIZING,
    handoff_id: str = "handoff-1",
    held_sends: tuple[HeldSend, ...] | None = None,
    target_account_id: str = "acct-openai",
    model_pick: ModelPick | None = None,
) -> ChatHandoffRecord:
    """The handoff entry of a hand-built record: a claude chat named ``Chat 1`` moving to a codex account."""
    started_at = datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc)
    trigger = HeldSend(
        message_id="trigger-1", text="Carry on in Codex", origin=HeldSendOrigin.CLIENT, received_at=started_at
    )
    return ChatHandoffRecord(
        handoff_id=handoff_id,
        phase=phase,
        started_at=started_at,
        target_lane="openai",
        target_account_id=target_account_id,
        target_harness=HarnessType.CODEX,
        retiring_seq=retiring_seq,
        next_agent_id=next_agent_id,
        next_seq=retiring_seq + 1,
        chat_name="Chat-1",
        chat_title="Chat 1",
        trigger_message_id=trigger.message_id,
        trigger_text=trigger.text,
        held_sends=held_sends if held_sends is not None else (trigger,),
        model_pick=model_pick,
    )


def make_chat_rebind_record(
    *,
    agent_id: str,
    phase: HandoffPhase = HandoffPhase.RESTARTING,
    rebind_id: str = "rebind-1",
    held_sends: tuple[HeldSend, ...] | None = None,
    target_account_id: str = "acct-anthropic-2",
    previous_account_id: str = "acct-anthropic",
    error: str | None = None,
    model_pick: ModelPick | None = None,
) -> ChatRebindRecord:
    """The rebind entry of a hand-built record: a claude chat's agent moving to a second Anthropic account.

    ``error`` is what the failed phase carries; a record in another phase has none.
    """
    started_at = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)
    trigger = HeldSend(
        message_id="trigger-1",
        text="Carry on on the other account",
        origin=HeldSendOrigin.CLIENT,
        received_at=started_at,
    )
    return ChatRebindRecord(
        rebind_id=rebind_id,
        phase=phase,
        started_at=started_at,
        target_lane="anthropic",
        target_account_id=target_account_id,
        target_harness=HarnessType.CLAUDE,
        target_label="Anthropic 2 (Claude Code)",
        agent_id=agent_id,
        previous_account_id=previous_account_id,
        previous_lane="anthropic",
        trigger_message_id=trigger.message_id,
        trigger_text=trigger.text,
        held_sends=held_sends if held_sends is not None else (trigger,),
        model_pick=model_pick,
        error=error,
    )


def make_two_member_chat_record(first_id: str, second_id: str, first_event_count: int = 7) -> ChatRecord:
    """A chat that ran on ``first_id`` (claude, archived) and moved to ``second_id`` (codex, active)."""
    return ChatRecord(
        chat_id=ChatId(first_id),
        agents=(
            make_chat_agent_entry(1, first_id, is_archived=True, final_event_count=first_event_count),
            make_chat_agent_entry(2, second_id, is_archived=False, harness=HarnessType.CODEX),
        ),
    )


def write_recording_mngr_binary(tmp_path: Path) -> tuple[str, Path]:
    """A stand-in ``mngr`` that succeeds and appends every argv it is given to a log; returns its path and the log's.

    One line per invocation, whatever the arguments hold: a newline inside an argument (a
    ``--message`` carrying a whole conversation) is written as a space, so a reader can still
    count the calls and split a line into its tokens. A create run with the no-account mark in
    its environment (a room's) ends its line with ``MINDS_CREATE_WITHOUT_ACCOUNT=<value>``.
    """
    log_path = tmp_path / "mngr-argv.log"
    script = tmp_path / "fake-mngr"
    script.write_text(
        "#!/bin/sh\n"
        "printf '%s%s\\n' \"$(printf '%s' \"$*\" | tr '\\n' ' ')\" "
        '"${MINDS_CREATE_WITHOUT_ACCOUNT:+ MINDS_CREATE_WITHOUT_ACCOUNT=$MINDS_CREATE_WITHOUT_ACCOUNT}" '
        f'>> "{log_path}"\n'
    )
    script.chmod(0o755)
    return str(script), log_path


def write_gated_mngr_binary(tmp_path: Path, exit_code: int = 0) -> tuple[str, Path, Path]:
    """A stand-in ``mngr`` that logs each argv on one line, then waits for a gate file before it exits with
    ``exit_code``.

    Returns its path, the log's, and the gate's: a test holds a call open until it creates the gate.
    """
    log_path = tmp_path / "mngr-argv.log"
    gate_path = tmp_path / "mngr-gate"
    script = tmp_path / "gated-mngr"
    script.write_text(
        f'#!/bin/sh\nprintf \'%s\\n\' "$*" >> "{log_path}"\nwhile [ ! -e "{gate_path}" ]; do sleep 0.05; done\n'
        f"exit {exit_code}\n"
    )
    script.chmod(0o755)
    return str(script), log_path, gate_path


class ScriptedMngr(FrozenModel):
    """A stand-in ``mngr`` that logs each argv on one line, as ``write_recording_mngr_binary``'s does, and that a test
    tells to refuse, or to hold until released, every call whose argv holds a given text."""

    binary: str = Field(description="The stand-in's path, for the manager to run")
    log: Path = Field(description="Where each call's argv is logged, one line each")
    control_dir: Path = Field(description="Where the test's instructions are kept, one file each")

    def refuse(self, name: str, argv_part: str) -> None:
        """Make every call whose argv holds ``argv_part`` exit 3, until ``stop_refusing(name)``."""
        (self.control_dir / f"refuse-{name}").write_text(argv_part)

    def stop_refusing(self, name: str) -> None:
        (self.control_dir / f"refuse-{name}").unlink()

    def hold(self, name: str, argv_part: str) -> None:
        """Make every call whose argv holds ``argv_part`` wait, once it is logged, until ``release(name)``."""
        (self.control_dir / f"hold-{name}").write_text(argv_part)

    def release(self, name: str) -> None:
        (self.control_dir / f"hold-{name}").unlink()

    def note(self, line: str) -> None:
        """Log a line of the test's own among the calls, such as a send the test's stand-in delivered."""
        with self.log.open("a") as log:
            log.write(f"{line}\n")

    def lines(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []


def write_scripted_mngr_binary(tmp_path: Path) -> ScriptedMngr:
    """A ``ScriptedMngr`` under ``tmp_path``: a call it is not told about succeeds and prints nothing."""
    log_path = tmp_path / "mngr-argv.log"
    control_dir = tmp_path / "mngr-control"
    control_dir.mkdir()
    script = tmp_path / "scripted-mngr"
    script.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$(printf '%s' \"$*\" | tr '\\n' ' ')\" >> \"{log_path}\"\n"
        f'for f in "{control_dir}"/hold-*; do\n'
        '  part=$(cat "$f" 2>/dev/null) || continue\n'
        '  case "$*" in *"$part"*) while [ -f "$f" ]; do sleep 0.05; done ;; esac\n'
        "done\n"
        f'for f in "{control_dir}"/refuse-*; do\n'
        '  part=$(cat "$f" 2>/dev/null) || continue\n'
        '  case "$*" in *"$part"*) echo "the test refused: $part" >&2; exit 3 ;; esac\n'
        "done\n"
        "exit 0\n"
    )
    script.chmod(0o755)
    return ScriptedMngr(binary=str(script), log=log_path, control_dir=control_dir)


def put_stand_in_cli_on_path(tmp_path: Path, name: str, body: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put a shell script named ``name`` first on PATH that logs its argv, then runs ``body``; returns the log.

    One line per invocation, the arguments space-joined.
    """
    bin_dir = tmp_path / "stand-in-bin"
    bin_dir.mkdir(exist_ok=True)
    log_path = tmp_path / f"{name}-argv.log"
    script = bin_dir / name
    script.write_text(f'#!/bin/sh\nprintf \'%s\\n\' "$*" >> "{log_path}"\n{body}\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log_path


def put_stand_in_pi_on_path(
    tmp_path: Path, provider: str, model_ids: Sequence[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Put a ``pi`` first on PATH whose bundled catalog and ``--list-models`` offer ``model_ids`` on ``provider``.

    The catalog sits where ``find_provider_data_dir`` looks from the binary; every model reasons, so each offers
    pi's default thinking levels.
    """
    bin_dir = tmp_path / "stand-in-pi" / "bin"
    data_dir = bin_dir / "node_modules" / "@earendil-works" / "pi-ai" / "dist" / "providers" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / f"{provider}.json").write_text(
        json.dumps({"openai-completions": {model_id: {"reasoning": True} for model_id in model_ids}})
    )
    listing = "".join(f"{provider} {model_id}\\n" for model_id in model_ids)
    script = bin_dir / "pi"
    script.write_text(f"#!/bin/sh\nprintf 'provider model\\n{listing}'\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


class InlineExecutor(Executor):
    """Runs each submitted call to completion before ``submit`` returns, so work a request hands off has finished
    when the request returns.

    The call runs on a one-off pool, so a call that raises leaves its exception on the future, as with any executor.
    """

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(fn, *args, **kwargs)


class RecordingMngrMessenger(MngrMessenger):
    """A `MngrMessenger` that records sends, key-chord presses and compaction requests and never contacts mngr.

    Overrides `send_to_agent` (records each `(agent_id, message)`), `press_key_chord_to_agent` and
    `press_key_reporting_failure` (record each `(agent_id, key)`) and `request_compaction` (records each
    `(agent_id, instructions)`), returning fixed results, so a test exercises the manager's send /
    keypress / compaction paths without building a real mngr context or hitting the network. Inject via
    `AgentManager.build(broadcaster, messenger=RecordingMngrMessenger())`.
    """

    sent: list[tuple[str, str]] = []
    pressed: list[tuple[str, str]] = []
    # What each send was given to tell whether a stop took it back, in send order.
    taken_back_checks: list[Callable[[], bool]] = []
    # Each compaction requested, as ``(agent_id, instructions)``.
    compactions: list[tuple[str, str | None]] = []
    succeeds: bool = True
    # How a succeeding send reports it got there.
    delivery: SendDelivery = SendDelivery.DELIVERED
    # What a non-succeeding send reports, in place of a harness's own words and mngr's kind.
    failure_reason: str = "The agent could not be reached."
    failure_kind: str = "unknown"
    press_succeeds: bool = True
    # The refusal a compaction request raises, in place of mngr's; None for one that succeeds.
    compaction_failure: SendFailure | None = None

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        self.sent.append((str(agent_id), message))
        self.taken_back_checks.append(is_taken_back)
        return self.delivery if self.succeeds else SendFailure(reason=self.failure_reason, kind=self.failure_kind)

    def press_key_chord_to_agent(self, agent_id: AgentId, key: str, known_locations: Sequence[AgentMatch]) -> bool:
        self.pressed.append((str(agent_id), key))
        return self.press_succeeds

    def press_key_reporting_failure(
        self, agent_id: AgentId, key: str, known_locations: Sequence[AgentMatch]
    ) -> SendFailure | None:
        self.pressed.append((str(agent_id), key))
        return None if self.press_succeeds else SendFailure(reason=self.failure_reason, kind=self.failure_kind)

    def request_compaction(self, agent_id: AgentId, instructions: str | None) -> None:
        self.compactions.append((str(agent_id), instructions))
        if self.compaction_failure is not None:
            raise SendFailedError(self.compaction_failure.reason, self.compaction_failure.kind)


class SummaryWritingMngrMessenger(RecordingMngrMessenger):
    """A recording messenger whose agent "writes" the handoff summary it is asked for at once.

    The runner's summarizing phase waits for the file the request names; with this messenger it
    appears on the send, so a fake switch reaches its create in a poll rather than after the idle
    grace period.
    """

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        write_summary_for_request(message)
        return super().send_to_agent(agent_id, message, known_locations, is_resent_when_unsure, is_taken_back)


class HookedSendMngrMessenger(RecordingMngrMessenger):
    """A recording messenger that runs each of ``during_send`` with the message while its send is in flight."""

    during_send: list[Callable[[str], None]] = []

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        for run in self.during_send:
            run(message)
        return super().send_to_agent(agent_id, message, known_locations, is_resent_when_unsure, is_taken_back)


def scripted_send_mngr_messenger(
    failure_kinds: Sequence[SendFailureKind], sent: list[str], failure_reason: str = "no evidence of submission"
) -> MngrMessenger:
    """A real `MngrMessenger` over a fake mngr: each send fails with the next of ``failure_kinds``, and once they run
    out every send is delivered.

    So the messenger's own repeats run against mngr's answers, unlike `RecordingMngrMessenger`, which replaces them.
    ``sent`` records each message mngr was asked to type. The agent is found by its id wherever it is looked for.
    """
    remaining = list(failure_kinds)

    def discover(agent_id: AgentId, _mngr_ctx: MngrContext) -> Sequence[AgentMatch]:
        return (
            AgentMatch(
                agent_id=agent_id,
                agent_name=AgentName("scripted"),
                host_id=HostId.generate(),
                host_name=HostName("localhost"),
                provider_name=ProviderInstanceName("local"),
            ),
        )

    def send(matches: Sequence[AgentMatch], message: str, _mngr_ctx: MngrContext) -> MessageResult:
        sent.append(message)
        if remaining:
            kind = remaining.pop(0)
            return MessageResult(failures=[AgentSendFailure(agent_name="scripted", reason=failure_reason, kind=kind)])
        return MessageResult(successful_agents=[str(match.agent_id) for match in matches])

    return MngrMessenger(discover=discover, send=send)


class VanishedAgentMngrMessenger(RecordingMngrMessenger):
    """A recording messenger whose agent is destroyed before the send reaches it.

    The real messenger's fallback discovery then raises, as mngr's does for an id it no longer
    lists.
    """

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        super().send_to_agent(agent_id, message, known_locations, is_resent_when_unsure, is_taken_back)
        raise AgentIdNotFoundError(f"No agent(s) found matching: {agent_id}")


def read_create_defaults_type(path: Path) -> str | None:
    """The `commands.create.type` the workspace's local mngr settings name, or None when they name none."""
    if not path.exists():
        return None
    raw = tomllib.loads(path.read_text())
    create = raw.get("commands", {}).get("create", {})
    agent_type = create.get(TYPE_KEY) if isinstance(create, dict) else None
    return agent_type if isinstance(agent_type, str) and agent_type else None


class RecordedGatewayRequest(FrozenModel):
    """One request a ``RecordingGateway`` received."""

    path: str = Field(description="The request's path")
    headers: dict[str, str] = Field(description="The request's headers")
    body: Any = Field(description="The request's JSON body")


class RecordingGateway:
    """A stand-in latchkey gateway that records every POST under ``/minds-api-proxy/`` and answers each with
    one status."""

    def __init__(self, status: int) -> None:
        self.received: list[RecordedGatewayRequest] = []
        self.status = status
        self.application = Flask("recording-gateway")
        self.application.add_url_rule(
            "/minds-api-proxy/<path:rest>", view_func=self._accept, methods=["POST"], endpoint="minds_api_proxy"
        )

    def _accept(self, rest: str) -> tuple[str, int]:
        self.received.append(
            RecordedGatewayRequest(
                path=request.path, headers=dict(request.headers), body=request.get_json(force=True, silent=True)
            )
        )
        return json.dumps({"ok": True}), self.status


def build_temporary_secret_request_store() -> SecretRequestStore:
    """A store rooted in a fresh temporary directory, laid out like the workspace's data/."""
    root = Path(tempfile.mkdtemp(prefix="chat-secret-requests-"))
    return SecretRequestStore(
        requests_directory=root / "state" / "secret-requests", secrets_directory=root / "data" / ".secrets"
    )


def build_test_state(
    *,
    config: Config | None = None,
    agent_manager: AgentManager | None = None,
    claude_auth_service: ClaudeAuthService | None = None,
    auth_flows: AuthFlowService | None = None,
    latchkey_http_client: httpx.Client | None = None,
    http_client: httpx.Client | None = None,
    is_secondary: bool = False,
    shell: ShellLayoutInterface | None = None,
    secret_requests: SecretRequestStore | None = None,
    chat_namer: ChatNamer | None = None,
    authors: AuthorStore | None = None,
    mentions: MentionStore | None = None,
) -> ChatAppState:
    """Build a `ChatAppState` for tests, injecting fakes where provided.

    Every collaborator left unset gets a cheap default production instance;
    pass one to substitute a fake. The agent manager is built but never started,
    so no `mngr observe` pipeline is spawned. The state's broadcaster is derived
    from the agent manager, so injecting `agent_manager` (often built with a fake
    `MngrMessenger`) repoints the broadcaster too.
    """
    manager = agent_manager if agent_manager is not None else AgentManager.build(WebSocketBroadcaster())
    event_queues = AgentEventQueues()
    # Match production: a secondary chat feeds no tray and makes no Lounge (the multiplayer spec, section 11).
    tray_feed = None if is_secondary else TrayFeed(shell=shell if shell is not None else DisconnectedShell())
    lounge = None if is_secondary else LoungeKeeper(agent_manager=manager)
    state = ChatAppState(
        # Never the production probe: it shells out to whatever claude/codex/agy/pi this
        # machine happens to have, over the network, from any test that reaches a sign-in
        # route. UNKNOWN is the honest stand-in -- "the check could not run" -- and a test
        # that cares about the verdict injects its own service.
        auth_flows=auth_flows
        if auth_flows is not None
        else AuthFlowService.create(probe=lambda *_args: SignedIn.UNKNOWN),
        config=config if config is not None else Config(),
        provider_names=None,
        include_filters=(),
        exclude_filters=(),
        agent_manager=manager,
        event_queues=event_queues,
        claude_auth_service=claude_auth_service if claude_auth_service is not None else ClaudeAuthService(),
        http_client=http_client if http_client is not None else httpx.Client(follow_redirects=False, timeout=30.0),
        latchkey_http_client=latchkey_http_client if latchkey_http_client is not None else httpx.Client(timeout=30.0),
        is_secondary=is_secondary,
        shell=shell if shell is not None else DisconnectedShell(),
        # Never the production directories: a test that files a request must not write
        # under this package's own data/. A test that reads the files back injects a store
        # rooted in its tmp_path.
        secret_requests=secret_requests if secret_requests is not None else build_temporary_secret_request_store(),
        chat_namer=chat_namer,
        # Never this package's own data/: a test that reads the annotations back injects a store under its tmp_path.
        authors=authors if authors is not None else AuthorStore(root=Path(tempfile.mkdtemp(prefix="chat-authors-"))),
        roster=RosterClient(shell=shell if shell is not None else DisconnectedShell()),
        mentions=mentions
        if mentions is not None
        else MentionStore(root=Path(tempfile.mkdtemp(prefix="chat-mentions-"))),
        # The tray's feed goes to the shell given (a fake records it); a disconnected one drops it.
        tray_feed=tray_feed,
        lounge=lounge,
    )
    if tray_feed is not None:
        manager.set_chats_updated_listener(tray_feed.report_chats)
    manager.set_author_annotations_reader(state.authors.annotations)
    # Match production: eviction drops a destroyed agent's transcripts, the release a stopped chat's
    # that nobody is streaming, and removing a chat's active agent ends the chat's streams.
    manager.set_watcher_eviction_callback(state.stop_and_remove_watcher)
    manager.set_unviewed_transcript_release(state.release_unviewed_stopped_transcripts)
    manager.set_session_watcher_check(state.has_watcher)
    manager.set_chat_stream_ender(state.event_queues.end_streams)
    # Match production: route the codex ledger's live user-turns onto the event fan-out.
    manager.set_transcript_broadcaster(state.stream_agent_events)
    manager.set_switch_publisher(
        lambda chat_id, retiring_seq, append_successor: publish_switch(state, chat_id, retiring_seq, append_successor)
    )
    return state


class FakeFinishedProcess:
    """Minimal stand-in for a `FinishedProcess` returned by `command_runner`.

    The real subprocess runner produces an object with `stdout`, `stderr`,
    and `returncode`; this class exposes just those three so tests can
    drive every branch the `claude_auth` callers care about.
    """

    def __init__(self, stdout: str = "", stderr: str = "", returncode: int = 0) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class FakePexpectProcess:
    """Scripted stand-in for a `pexpect.spawn` in the PTY auth flows.

    `expect_script` is a sequence of `(return_index, output_chunk)` pairs:
    each `expect()` call consumes the next entry (the final entry repeats
    once the script is exhausted), returns `return_index`, and exposes
    `output_chunk` through `before`/`after` the way pexpect does after a
    match (index 0: chunk in `after`) or a non-match (chunk in `before`).
    The return indexes are positions in the pattern list the production
    code passes to `expect`, so a test scripting e.g. the token pump must
    use that pump's pattern order.

    `read_nonblocking` (used by the production drain loop after a trigger
    match) yields `drain_chunks` one call at a time and then raises
    `pexpect.EOF`, so drains terminate immediately instead of spinning
    against their wall-clock deadline.
    """

    def __init__(
        self,
        expect_script: Sequence[tuple[int, str]],
        drain_chunks: Sequence[str] = (),
        is_alive: bool = True,
        exitstatus: int | None = 0,
    ) -> None:
        assert expect_script, "expect_script must have at least one entry"
        # What pexpect reports once the process has exited: its exit code, or None if a signal ended it.
        self.exitstatus = exitstatus
        self._script = list(expect_script)
        # Scriptable so the "the CLI has exited" arms are reachable from tests.
        self._is_alive = is_alive
        self._call_idx = 0
        self._drain_chunks = list(drain_chunks)
        self.sendline_calls: list[str] = []
        self.send_calls: list[str] = []
        self.terminate_calls = 0
        self.close_calls = 0
        self.timeout: float | None = None
        self.before = ""
        self.after: str = ""

    def expect(self, _patterns: object, timeout: float | None = None) -> int:
        entry_idx = min(self._call_idx, len(self._script) - 1)
        self._call_idx += 1
        return_index, chunk = self._script[entry_idx]
        if return_index == 0:
            self.before = ""
            self.after = chunk
        else:
            self.before = chunk
            self.after = ""
        return return_index

    def read_nonblocking(self, size: int = 65536, timeout: float | None = None) -> str:
        if self._drain_chunks:
            return self._drain_chunks.pop(0)
        raise pexpect.EOF("fake stream exhausted")

    def sendline(self, s: str) -> None:
        self.sendline_calls.append(s)

    def send(self, s: str) -> None:
        self.send_calls.append(s)

    def isalive(self) -> bool:
        return self._is_alive

    def print_output(self, chunk: str) -> None:
        """Have the scripted CLI print ``chunk``, for the next drain to read."""
        self._drain_chunks.append(chunk)

    def exit(self, exitstatus: int | None = None) -> None:
        """Let the scripted CLI finish. `terminate` does not: the production teardown calls
        it on paths where the process was already gone, so it cannot mean "now exited"."""
        self._is_alive = False
        if exitstatus is not None:
            self.exitstatus = exitstatus

    def terminate(self, force: bool = False) -> None:
        self.terminate_calls += 1

    def close(self) -> None:
        self.close_calls += 1


def wait_until_true(predicate: Callable[[], bool], timeout_seconds: float, what: str) -> None:
    """Poll ``predicate`` every 50ms until it holds; raises naming ``what`` never happened when the timeout passes."""
    wait_for(predicate, timeout=timeout_seconds, poll_interval=0.05, error_message=f"{what} never happened")


class ServedApp:
    """Handle to a Flask app served by a real Werkzeug listener in a background thread."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port

    @property
    def http_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def ws_url(self) -> str:
        return f"ws://{self.host}:{self.port}"


@contextmanager
def serve_app(app: Flask) -> Generator[ServedApp, None, None]:
    """Serve ``app`` on an ephemeral loopback port via a real threaded Werkzeug server.

    Used by the WebSocket/SSE tests, which the Flask test client cannot drive
    (flask-sock needs a real listener). The server runs in a daemon thread and
    is shut down on exit.

    The server listens once constructed, so a client may connect before the
    thread runs.
    """
    host = "127.0.0.1"
    # Bound to port 0 by the server itself: a port picked first and given back could be taken before the bind.
    server = make_threaded_server(host, 0, app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield ServedApp(host, server.port)
    finally:
        server.shutdown()
        thread.join(timeout=5.0)


class HandshakeDrainingWebSocketClient(simple_websocket.Client):
    """A ``simple_websocket`` client that also delivers frames read together with the handshake response.

    ``simple_websocket.Client.handshake`` (1.1.0) stops at the first protocol event, the accept. Frames the
    server sent right after accepting that arrive in the same socket read stay buffered in the protocol
    state, and the reader thread only processes buffered events once more bytes arrive, so a server that
    then goes quiet leaves them unread until ``receive`` times out.
    """

    def handshake(self) -> None:
        super().handshake()
        self.connected = self._handle_events()


def open_ws(served: ServedApp, path: str, subprotocols: list[str] | None = None) -> simple_websocket.Client:
    """Open a WebSocket client against a ``ServedApp`` at ``path``."""
    return HandshakeDrainingWebSocketClient(f"{served.ws_url}{path}", subprotocols=subprotocols)


def close_ws(ws: simple_websocket.Client) -> None:
    """Close a WebSocket client, tolerating an already-closed connection.

    A handler that finishes first (the ``/api/ws`` loop exiting on the broadcaster's
    shutdown sentinel) closes the socket server-side, so the client-side close races the client's
    background thread processing that server close. Depending on how far that
    thread has gotten, ``ws.close()`` raises either ``ConnectionClosed`` (the
    close was fully processed and ``connected`` is already False) or ``OSError``
    (EBADF: the thread tore down the socket fd between ``close()``'s
    ``connected`` check and its send of the close frame).
    """
    try:
        ws.close()
    except (simple_websocket.ConnectionClosed, OSError):
        pass


# The fixture chat's agent id and name. A real mngr id shape (32 hex), so the send path can type
# it as an AgentId.
FIXTURE_AGENT_ID: Final[str] = "agent-0e2e0e2e0e2e0e2e0e2e0e2e0e2e0e2e"
FIXTURE_AGENT_NAME: Final[str] = "test-agent"
FIXTURE_SESSION_ID: Final[str] = "e2e-session-001"

_FIXTURE_SESSION_EVENTS: Final[list[dict[str, Any]]] = [
    {
        "type": "user",
        "uuid": "uuid-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {"role": "user", "content": "Hello agent!"},
    },
    {
        "type": "assistant",
        "uuid": "uuid-2",
        "timestamp": "2026-01-01T00:00:01Z",
        "message": {
            "role": "assistant",
            "model": "claude-opus-4-6",
            "content": [{"type": "text", "text": "Hello! How can I help you?"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    },
]


def make_session_file(projects_dir: Path, session_id: str, events: Sequence[Mapping[str, Any]]) -> Path:
    """Write a claude session JSONL under a fixture config dir and return its path."""
    projects_dir.mkdir(parents=True, exist_ok=True)
    session_file = projects_dir / f"{session_id}.jsonl"
    with open(session_file, "w") as handle:
        for event in events:
            handle.write(json.dumps(event) + "\n")
    return session_file


ONE_PIXEL_PNG: Final[bytes] = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
)
ONE_PIXEL_PNG_DATA_URL: Final[str] = "data:image/png;base64," + base64.b64encode(ONE_PIXEL_PNG).decode()


def codex_image_generation_rollout_lines() -> list[dict[str, Any]]:
    """A codex rollout's ``exec`` that generates an image, and its result carrying ONE_PIXEL_PNG."""
    return [
        {
            "timestamp": "2026-11-25T22:00:10.589Z",
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "call_id": "c1",
                "name": "exec",
                "input": 'generatedImage(await tools.image_gen__imagegen({prompt:"a bicycle"}));',
            },
        },
        {
            "timestamp": "2026-11-25T22:00:23.225Z",
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call_output",
                "call_id": "c1",
                "output": [
                    {"type": "input_text", "text": "Script completed\n"},
                    {"type": "input_image", "image_url": ONE_PIXEL_PNG_DATA_URL},
                ],
            },
        },
    ]


def write_codex_rollout_without_marker(
    agent_state_dir: Path, lines: Sequence[Mapping[str, Any]], name: str = "rollout-2026-08-03T00-00-00-test.jsonl"
) -> Path:
    """Write a codex rollout but NOT the marker -- a web/CLI-only agent whose UserPromptSubmit hook never fired."""
    sessions_dir = codex_sessions_dir(agent_state_dir) / "2026" / "08" / "03"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    rollout = sessions_dir / name
    rollout.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return rollout


def write_codex_rollout(agent_state_dir: Path, lines: Sequence[Mapping[str, Any]]) -> Path:
    """Write a codex rollout plus the ``codex_transcript_path`` marker naming it, exactly as a live agent would."""
    rollout = write_codex_rollout_without_marker(agent_state_dir, lines)
    (agent_state_dir / "codex_transcript_path").write_text(str(rollout), encoding="utf-8")
    return rollout


def use_mngr_settings(settings: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point mngr's config loader at a project settings file holding ``settings``, with a host dir under tmp_path."""
    config_dir = tmp_path / ".mngr"
    config_dir.mkdir()
    (config_dir / "settings.toml").write_text("is_allowed_in_pytest = true\n" + settings)
    monkeypatch.setenv("MNGR_PROJECT_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path / "host"))


def write_workspace_with_a_user_built_app(repo_root: Path) -> None:
    """Lay out a workspace checkout at ``repo_root`` whose root project lists one app as its own (``chat``), beside
    a second app its user scaffolded (``todo-list``): each a package under ``system/apps/`` with a manifest."""
    repo_root.mkdir(parents=True, exist_ok=True)
    (repo_root / "pyproject.toml").write_text(
        '[project]\nname = "workspace"\nversion = "0.1.0"\n\n[tool.uv.workspace]\nmembers = ["system/apps/chat"]\n'
    )
    for package, name in (("chat", "chat"), ("todo_list", "todo-list")):
        manifest = f'name = "{name}"\ndisplay_name = "{name.title()}"\nicon = "icon.svg"\n'
        app_directory = write_app_manifest(repo_root, package, manifest, True).parent
        (app_directory / "pyproject.toml").write_text(f'[project]\nname = "{name}"\nversion = "0.1.0"\n')


def block_onboarding_markers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the onboarding markers at a file where their directory should be, so no marker can be read or set."""
    blocked = tmp_path / "blocked"
    blocked.write_text("")
    monkeypatch.setenv(MARKER_DIR_ENV, str(blocked))


def write_plain_app_registry(path: Path, *names: str) -> Path:
    """Write the app registry at ``path`` with one row per name, none of them ``system`` or ``internal``."""
    return write_registry(path, *(registry_row_toml(name, "http://localhost:5000") for name in names))


def utc_iso_seconds_ago(seconds: float = 0.0) -> str:
    """A UTC ISO timestamp this many seconds before now, as the hook files and transcript records carry."""
    return datetime.fromtimestamp(time.time() - seconds, tz=timezone.utc).isoformat()


def write_compacting_marker(state_dir: Path, trigger: str | None = "manual", started_seconds_ago: float = 0.0) -> Path:
    """Write the ``compacting`` marker mngr's Claude ``PreCompact`` hook writes; a None trigger leaves the field out."""
    payload: dict[str, str] = {"started_at": utc_iso_seconds_ago(started_seconds_ago)}
    if trigger is not None:
        payload["trigger"] = trigger
    marker = state_dir / COMPACTING_MARKER_FILENAME
    marker.write_text(json.dumps(payload))
    return marker


def write_last_compaction_record(state_dir: Path, trigger: str = "manual", ended_seconds_ago: float = 0.0) -> Path:
    """Write the ``last_compaction.json`` mngr's Claude ``PostCompact`` hook writes when a compaction finishes."""
    record = state_dir / LAST_COMPACTION_FILENAME
    record.write_text(json.dumps({"trigger": trigger, "ended_at": utc_iso_seconds_ago(ended_seconds_ago)}))
    return record


def compact_summary_record(uuid: str, timestamp: str) -> dict[str, Any]:
    """The transcript record Claude Code writes when a compaction finishes, shown as the compaction's chips."""
    return {
        "type": "user",
        "uuid": uuid,
        "timestamp": timestamp,
        "isCompactSummary": True,
        "message": {"role": "user", "content": [{"type": "text", "text": "The conversation so far, summarized."}]},
    }


def user_record(uuid: str, timestamp: str, content: str) -> dict[str, Any]:
    """A Claude Code transcript record of one user message holding ``content``."""
    return {"type": "user", "uuid": uuid, "timestamp": timestamp, "message": {"role": "user", "content": content}}


def assistant_record(uuid: str, timestamp: str, content: list[dict[str, Any]], stop_reason: str) -> dict[str, Any]:
    """A Claude Code transcript record of one assistant message holding ``content``."""
    return {
        "type": "assistant",
        "uuid": uuid,
        "timestamp": timestamp,
        "message": {
            "role": "assistant",
            "model": "claude-opus-4-6",
            "content": content,
            "stop_reason": stop_reason,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    }


def tool_call_record(
    uuid: str, timestamp: str, tool_use_id: str, name: str, tool_input: dict[str, Any]
) -> dict[str, Any]:
    """A Claude Code transcript record of the agent calling the tool ``name`` with ``tool_input``."""
    return assistant_record(
        uuid, timestamp, [{"type": "tool_use", "id": tool_use_id, "name": name, "input": tool_input}], "tool_use"
    )


def bash_call_record(uuid: str, timestamp: str, tool_use_id: str, command: str) -> dict[str, Any]:
    """A Claude Code transcript record of the agent calling Bash with ``command``."""
    return tool_call_record(uuid, timestamp, tool_use_id, "Bash", {"command": command})


def tool_result_record(uuid: str, timestamp: str, tool_use_id: str, output: str) -> dict[str, Any]:
    """A Claude Code transcript record of a tool call's ``output`` coming back."""
    return {
        "type": "user",
        "uuid": uuid,
        "timestamp": timestamp,
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": output}],
        },
    }


def make_agent_fixture(
    tmp_path: Path,
    agent_id: str = FIXTURE_AGENT_ID,
    agent_name: str = FIXTURE_AGENT_NAME,
    session_events: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[AgentInfo, Path]:
    """A fake agent state dir plus a claude config dir holding one session file; returns the agent and the file."""
    agent_state_dir = tmp_path / "agents" / agent_id
    agent_state_dir.mkdir(parents=True, exist_ok=True)
    claude_config_dir = tmp_path / "claude_config"
    projects_dir = claude_config_dir / "projects" / "test-project"
    # The watcher finds the transcript by the session id the agent's state dir records, under the
    # CLAUDE_CONFIG_DIR its env file names; without both it falls back to the real ~/.claude and
    # the fixture transcript never loads.
    (agent_state_dir / "claude_session_id_history").write_text(f"{FIXTURE_SESSION_ID}\n")
    (agent_state_dir / "env").write_text(f"CLAUDE_CONFIG_DIR={claude_config_dir}\n")
    # A running claude has finished starting: its SessionStart hook wrote this, so a send does not wait for it.
    (agent_state_dir / "session_started").touch()
    session_file = make_session_file(
        projects_dir, FIXTURE_SESSION_ID, session_events if session_events is not None else _FIXTURE_SESSION_EVENTS
    )
    agent_info = AgentInfo(
        id=agent_id,
        name=agent_name,
        state="RUNNING",
        agent_state_dir=agent_state_dir,
        claude_config_dir=claude_config_dir,
        work_dir=str(tmp_path / "work"),
    )
    return agent_info, session_file


class RunningWorkspace(FrozenModel):
    """Handle to a shell and a chat app served together, with the fixtures behind the chat."""

    model_config = {"arbitrary_types_allowed": True}

    shell_url: str = Field(description="The shell's loopback URL")
    chat_url: str = Field(description="The chat app's loopback URL, where its pages are framed from")
    agent_info: AgentInfo = Field(description="The fixture chat's agent")
    session_file: Path = Field(description="The fixture chat's session file, appended to for streaming tests")
    state_dir: Path = Field(description="The shell's state directory")
    chat_state: ChatAppState = Field(description="The chat app's state, for the manager behind its routes")
    shell_state: SystemInterfaceState = Field(description="The shell's state, for the broadcaster behind its clients")
    account_ids: tuple[str, ...] = Field(
        description="The signed-in accounts, the fixture chat's own first, then the additional ones in order"
    )


def make_chat_snapshot(chat_id: str, last_messaged_at: float | None = None, name: str = "Chat-1") -> ChatSnapshot:
    """A listed chat as the pages see it: one idle claude agent, for tests that reason over snapshots alone."""
    return ChatSnapshot(
        chat_id=ChatId(chat_id),
        kind=ChatKind.AGENT,
        title=name.replace("-", " "),
        name=name,
        project=None,
        status=ChatStatus.IDLE,
        labels={},
        agent_ids=(chat_id,),
        handoff=None,
        active_agent=ActiveAgentSnapshot(
            agent_id=chat_id,
            name=name,
            harness=HarnessType.CLAUDE,
            account_id=None,
            state="RUNNING",
            activity_state=ActivityState.IDLE,
            compaction_cause=None,
            running_tool_call=None,
            model_choice=None,
            queued_messages=(),
            shoulder_tap_available=False,
            is_connecting=False,
            is_waking_up=False,
            is_resending_after_sign_in=False,
            is_busy=False,
            background_tasks=(),
            is_interrupted=False,
        ),
        last_messaged_at=last_messaged_at,
        last_active_at=last_messaged_at,
    )


def seed_failed_chat(
    agent_manager: AgentManager,
    chat_id: ChatId,
    name: str,
    account_id: str = "acct-1",
    message: str = "",
    labels: Mapping[str, str] | None = None,
) -> ProvisionalChat:
    """Plant a provisional chat whose create failed, as the manager holds one after ``mngr create`` exits non-zero:
    what the page's "Try again" relaunches under its id."""
    proto = ProvisionalChat(
        chat_id=chat_id,
        name=name,
        account_id=account_id,
        message=message,
        labels=dict(labels or {}),
        phase=ProvisionalChatPhase.FAILED,
        error="mngr create exited with code 3",
    )
    with agent_manager._lock:
        agent_manager._provisional_chats[chat_id] = proto
    return proto


def seed_creating_chat(
    agent_manager: AgentManager, chat_id: ChatId, name: str, labels: Mapping[str, str] | None = None
) -> ProvisionalChat:
    """Plant a provisional chat whose create is still running, as the manager holds one from the moment a create is
    accepted until its agent is listed."""
    proto = ProvisionalChat(
        chat_id=chat_id,
        name=name,
        account_id="acct-1",
        labels=dict(labels or {}),
        phase=ProvisionalChatPhase.CREATING,
    )
    with agent_manager._lock:
        agent_manager._provisional_chats[chat_id] = proto
    return proto


def get_json(url: str) -> Any:
    """GET ``url`` and decode its JSON body, for assertions against a served app's API."""
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read())


def _is_serving_api(base_url: str) -> bool:
    try:
        urllib.request.urlopen(f"{base_url}/api/health", timeout=0.5)
        return True
    except urllib.error.HTTPError:
        return True
    except OSError:
        return False


# The name of the environment variable that has the fake ``mngr`` give each agent it creates a Claude session under
# that config dir, holding the message the create carried as the agent's first turn, and a reply to it.
FAKE_MNGR_CLAUDE_CONFIG_DIR_ENV: Final[str] = "FAKE_MNGR_CLAUDE_CONFIG_DIR"
# The fake ``mngr``'s own program for that: it runs outside the test's process, so it imports nothing of the chat
# app's, and writes a session where ``_claude_session_file`` finds it.
_CLAUDE_SESSION_WRITER: Final[str] = f"""
import json, os, sys, uuid
from datetime import datetime, timezone
argv = sys.argv[1:]
agent_id = argv[argv.index("--id") + 1]
state_dir = os.path.join(os.environ["MNGR_HOST_DIR"], "agents", agent_id)
os.makedirs(state_dir, exist_ok=True)
config_dir = os.environ["{FAKE_MNGR_CLAUDE_CONFIG_DIR_ENV}"]
with open(os.path.join(state_dir, "claude_session_id_history"), "w") as history:
    history.write("session-" + agent_id + "\\n")
with open(os.path.join(state_dir, "env"), "w") as env:
    env.write("CLAUDE_CONFIG_DIR=" + config_dir + "\\n")
open(os.path.join(state_dir, "session_started"), "w").close()
projects_dir = os.path.join(config_dir, "projects", "test-project")
os.makedirs(projects_dir, exist_ok=True)
with open(os.path.join(projects_dir, "session-" + agent_id + ".jsonl"), "w") as session:
    if "--message" in argv:
        now = datetime.now(timezone.utc).isoformat()
        message = argv[argv.index("--message") + 1]
        turn = {{"type": "user", "uuid": uuid.uuid4().hex, "timestamp": now, "message": {{"role": "user", "content": message}}}}
        reply = {{
            "type": "assistant",
            "uuid": uuid.uuid4().hex,
            "timestamp": now,
            "message": {{"role": "assistant", "content": [{{"type": "text", "text": "Done."}}], "stop_reason": "end_turn"}},
        }}
        session.write(json.dumps(turn) + "\\n" + json.dumps(reply) + "\\n")
"""


def claude_exchange_lines(text: str) -> str:
    """The lines Claude appends to its session file for a message it took and answered."""
    now = datetime.now(timezone.utc).isoformat()
    turn = {"type": "user", "uuid": uuid4().hex, "timestamp": now, "message": {"role": "user", "content": text}}
    reply = {
        "type": "assistant",
        "uuid": uuid4().hex,
        "timestamp": now,
        "message": {"role": "assistant", "content": [{"type": "text", "text": "Done."}], "stop_reason": "end_turn"},
    }
    return f"{json.dumps(turn)}\n{json.dumps(reply)}\n"


def _claude_session_file(agent_state_dir: Path) -> Path | None:
    """The session file of a Claude agent the fake ``mngr`` created, or None for an agent it gave none."""
    history = agent_state_dir / "claude_session_id_history"
    if not history.exists():
        return None
    session_id = history.read_text().split()[0]
    config_dir = read_claude_config_dir_from_env_file(agent_state_dir)
    return config_dir / "projects" / "test-project" / f"{session_id}.jsonl"


class SessionWritingMngrMessenger(RecordingMngrMessenger):
    """A recording messenger whose agent takes and answers every message it is sent: one the fake ``mngr`` gave a
    Claude session finds the message and a reply appended to it, as Claude records them."""

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = lambda: False,
    ) -> SendDelivery | SendFailure:
        delivery = super().send_to_agent(agent_id, message, known_locations, is_resent_when_unsure, is_taken_back)
        session_file = _claude_session_file(Path(os.environ["MNGR_HOST_DIR"]) / "agents" / str(agent_id))
        if session_file is not None and session_file.exists():
            with session_file.open("a") as session:
                session.write(claude_exchange_lines(message))
        return delivery


def _write_fake_binaries(tmp_path: Path) -> Path:
    """A fake logged-in ``claude`` and a fake ``mngr`` that accepts everything, for the paths that shell out."""
    fake_bin_dir = tmp_path / "fake-bin"
    fake_bin_dir.mkdir(exist_ok=True)
    fake_claude = fake_bin_dir / "claude"
    fake_claude.write_text(
        '#!/bin/sh\necho \'{"loggedIn": true, "authMethod": "claude.ai", "subscriptionType": "Max"}\'\n'
    )
    fake_claude.chmod(0o755)
    fake_mngr = fake_bin_dir / "mngr"
    # A create takes a beat, so a page opened on a chat being created is seen in that phase;
    # ``FAKE_MNGR_CREATE_RELEASE_FILE`` in the environment holds it until that file exists, and
    # ``FAKE_MNGR_CREATE_EXIT_CODE`` makes it fail with that status. With ``FAKE_MNGR_CLAUDE_CONFIG_DIR`` set, the
    # agent a create makes gets a Claude session holding the create's message. One that succeeds leaves the new
    # agent's state dir under the host dir, as mngr does, so the chat tracks the agent's activity from its first
    # listing.
    session_writer = fake_bin_dir / "write_claude_session.py"
    session_writer.write_text(_CLAUDE_SESSION_WRITER)
    writes_session = f'"{sys.executable}" -I "{session_writer}" "$@"'
    fake_mngr.write_text(
        '#!/bin/sh\ncase "$1" in create) sleep 2; '
        'if [ -n "$FAKE_MNGR_CREATE_RELEASE_FILE" ]; then '
        'while [ ! -e "$FAKE_MNGR_CREATE_RELEASE_FILE" ]; do sleep 0.1; done; fi; '
        f'if [ -n "${FAKE_MNGR_CLAUDE_CONFIG_DIR_ENV}" ]; then {writes_session}; fi; '
        'echo "create failed on purpose" >&2; '
        'if [ "${FAKE_MNGR_CREATE_EXIT_CODE:-0}" -ne 0 ]; then exit "$FAKE_MNGR_CREATE_EXIT_CODE"; fi; '
        'while [ $# -gt 0 ]; do if [ "$1" = "--id" ]; then mkdir -p "$MNGR_HOST_DIR/agents/$2"; fi; shift; done; '
        "exit 0 ;; esac\nexit 0\n"
    )
    fake_mngr.chmod(0o755)
    return fake_bin_dir


@contextmanager
def running_workspace(
    tmp_path: Path,
    session_events: Sequence[Mapping[str, Any]] | None = None,
    additional_agents: Sequence[tuple[str, str]] = (),
    is_account_signed_in: bool = True,
    additional_accounts: Sequence[tuple[str, str]] = (),
    messenger: MngrMessenger | None = None,
    background_tasks_root: Path | None = None,
    # Further registry rows beside the chat's, for apps a test serves itself.
    extra_rows: Sequence[str] = (),
    is_first_listing_running: bool = False,
    is_chat_pinned: bool = False,
    # The chat row's message handlers, each as ``(type, path)``, for a test that has the shell relay one to the chat.
    chat_message_handlers: Sequence[tuple[str, str]] = (),
) -> Generator[RunningWorkspace, None, None]:
    """Serve the shell and this chat app together, the way a workspace runs them, over fakes.

    The chat app lists the fixture agent (plus any ``additional_agents``, bare state dirs with
    a manager entry) from a patched discovery and a never-started manager, so no ``mngr observe``
    runs; the shell reads a registry holding the chat row at the chat's own URL. With
    ``is_account_signed_in`` (the default) a signed-in account exists, which the fixture chat
    is bound to, so a create starts at once; without one a create is refused, and the chat
    root offers the provider chooser instead. ``additional_accounts`` sign further
    accounts in (a chat switches harness to one of them); ``messenger`` replaces the recording
    messenger the manager sends through. The chat's layout client is the served shell, so a route that asks the
    shell for a window lands it there. ``background_tasks_root`` is where the chat reads its chats'
    background-task markers, and the agents' runner and hooks write them (``CHAT_BACKGROUND_TASKS_DIR``);
    without it the chat reads none. ``is_first_listing_running`` serves a brand-new workspace whose first read of the
    agent list has not finished: the chat lists no agent until the test hands it a listing
    (``AgentManager._adopt_initial_listing``). ``is_chat_pinned`` registers the chat with its ``[pin]`` as
    ``app.toml`` declares it, so every desktop holds one chat root window, minimized until something shows it.
    ``chat_message_handlers`` registers the chat for those message types, which the shell then posts to it.
    """
    # Held until the servers adopt them: the setup below binds and connects in this process, and a port picked and
    # given back could be handed to any of those.
    with listening_loopback_socket() as shell_listener, listening_loopback_socket() as chat_listener:
        shell_port = shell_listener.getsockname()[1]
        chat_port = chat_listener.getsockname()[1]
        shell_url = f"http://127.0.0.1:{shell_port}"
        chat_url = f"http://127.0.0.1:{chat_port}"
        # The work dir every agent reports, and the one a create runs in.
        (tmp_path / "work").mkdir(exist_ok=True)
        agent_info, session_file = make_agent_fixture(tmp_path, session_events=session_events)
        extra_infos: list[AgentInfo] = []
        for extra_id, extra_name in additional_agents:
            extra_state_dir = tmp_path / "agents" / extra_id
            extra_state_dir.mkdir(parents=True, exist_ok=True)
            (extra_state_dir / "session_started").touch()
            extra_infos.append(
                AgentInfo(
                    id=extra_id,
                    name=extra_name,
                    state="RUNNING",
                    agent_state_dir=extra_state_dir,
                    claude_config_dir=agent_info.claude_config_dir,
                )
            )
        agents = [agent_info, *extra_infos]
        fake_bin_dir = _write_fake_binaries(tmp_path)

        registry_path = tmp_path / "registry" / "apps.toml"
        # The chat's row as ``forward_port.py`` writes it from ``system/apps/chat/app.toml``: the chat list at ``/`` and
        # the POST launch paths onto the intake route (post-launch-paths plan section 7.1; the multiplayer spec,
        # section 7.5, for the mention into the Lounge).
        write_registry(
            registry_path,
            registry_row_toml(
                "chat",
                chat_url,
                is_critical=True,
                is_system=True,
                default_shortcuts=[("root", "focus")],
                display_name="Chat",
                launch_paths=(
                    ("root", "Chat", "/"),
                    ("main", "Send to main chat", "/api/chats/intake"),
                    ("new", "New Chat", "/api/chats/intake"),
                    ("send", "Send to chat...", "/api/chats/intake"),
                    ("draft", "Draft into chat", "/api/chats/intake"),
                    ("lounge", "Mention in the Lounge", "/api/chats/intake"),
                    ("app-chat", "Chat about this app", "/api/chats/intake"),
                ),
                launch_params={
                    "main": ("message",),
                    "new": ("account_id", "message"),
                    "send": ("message",),
                    "draft": ("message",),
                    "lounge": ("message",),
                    "app-chat": ("app", "app_display_name", "message"),
                },
                launch_text_params={"main": "message", "new": "message", "send": "message", "app-chat": "message"},
                launch_draft_params={"draft": "message"},
                launch_mention_params={"lounge": "message"},
                launch_app_params={"app-chat": ("app", "app_display_name")},
                launch_methods={
                    "main": "POST",
                    "new": "POST",
                    "send": "POST",
                    "draft": "POST",
                    "lounge": "POST",
                    "app-chat": "POST",
                },
                pin=("/", "avatar", "independent", "floating") if is_chat_pinned else None,
                message_handlers=chat_message_handlers,
                suggestion_settings_path="/api/settings/suggestions",
                cloud_connections_path="/api/cloud-connections",
                launch_presets={
                    "main": {"target": "main_chat"},
                    "new": {"target": "new_chat"},
                    "send": {"target": "chat_selector"},
                    "draft": {"target": "current_chat", "is_draft": "true"},
                    "lounge": {"target": "lounge", "is_draft": "true"},
                    "app-chat": {"target": "app_chat"},
                },
            ),
            *extra_rows,
        )

        with (
            patch.dict(
                os.environ,
                {
                    "MNGR_HOST_DIR": str(tmp_path),
                    "MNGR_AGENT_ID": "",
                    "MNGR_AGENT_WORK_DIR": str(tmp_path / "work"),
                    "PATH": f"{fake_bin_dir}:{os.environ.get('PATH', '')}",
                    "MINDS_ACCOUNTS_ROOT": str(tmp_path / "accounts"),
                    # Committing the account below rewrites the workspace's create defaults beside
                    # mngr's project config, which the writer finds through this; without it they
                    # land in the .mngr of whatever directory the suite runs from.
                    "MNGR_PROJECT_CONFIG_DIR": str(tmp_path / "project-config"),
                    "MINDS_APPS_FILE": str(registry_path),
                    "MINDS_WORKSPACE_SERVER_URL": shell_url,
                    **(
                        {}
                        if background_tasks_root is None
                        else {"CHAT_BACKGROUND_TASKS_DIR": str(background_tasks_root)}
                    ),
                },
            ),
            patch("imbue.chat.server.discover_agents", return_value=agents),
        ):
            # A signed-in account is what a new chat launches on; without one a create is refused and
            # the chat root offers the provider chooser instead of minting a chat.
            account_ids: list[str] = []
            if is_account_signed_in:
                account_id, _ = mint_account_dir()
                commit_account(account_id, "anthropic", "Anthropic")
                account_ids.append(account_id)
            for lane_id, display in additional_accounts:
                extra_account_id, _ = mint_account_dir()
                commit_account(extra_account_id, lane_id, display)
                account_ids.append(extra_account_id)

            manager = AgentManager.build(
                WebSocketBroadcaster(),
                messenger=messenger if messenger is not None else RecordingMngrMessenger(),
                chat_files_root=tmp_path / "chats",
                # The successor's prompt template is cwd-relative in production (the repo root); the
                # suite runs from the chat package, so it is named outright.
                prompt_template_path=CONTINUE_CHAT_TEMPLATE_PATH,
                background_tasks=None
                if background_tasks_root is None
                else BackgroundTaskReader(root=background_tasks_root),
            )
            if not is_first_listing_running:
                # The agents carry the signed-in account's label, as a chat the app created would, so the
                # page's provider row names it.
                agent_labels = {"account": account_ids[0]} if is_account_signed_in else {}
                with manager._lock:
                    for info in agents:
                        manager._agents[info.id] = AgentStateItem(
                            id=info.id,
                            name=info.name,
                            state="RUNNING",
                            labels=agent_labels,
                            work_dir=str(tmp_path / "work"),
                        )
                for info in agents:
                    manager._ensure_activity_tracking(info.id)
                manager.note_agent_list_known()
            chat_state = build_test_state(
                config=Config(chat_host="127.0.0.1", chat_port=chat_port),
                agent_manager=manager,
                shell=build_chat_shell_client(shell_url),
            )
            chat_app = create_application(chat_state)
            chat_server = make_threaded_server_on(chat_listener, chat_app)
            chat_thread = threading.Thread(target=chat_server.serve_forever, daemon=True)
            chat_thread.start()

            state_dir = tmp_path / "shell-state"
            shell_state = build_shell_test_state(
                config=ShellConfig(system_interface_host="127.0.0.1", system_interface_port=shell_port),
                shell_state_directory=state_dir,
            )
            shell_app = create_shell_application(shell_state)
            shell_server = make_shell_server_on(shell_listener, shell_app)
            shell_thread = threading.Thread(target=shell_server.serve_forever, daemon=True)
            shell_thread.start()
            try:
                for url in (shell_url, chat_url):
                    wait_for(
                        lambda url=url: _is_serving_api(url),
                        timeout=10.0,
                        poll_interval=0.1,
                        error_message=f"the server at {url} did not come up",
                    )
                # Started only once the apps are serving: the first liveness probe must find the chat answering.
                shell_state.shell.start()
                try:
                    yield RunningWorkspace(
                        shell_url=shell_url,
                        chat_url=chat_url,
                        agent_info=agent_info,
                        session_file=session_file,
                        state_dir=state_dir,
                        chat_state=chat_state,
                        shell_state=shell_state,
                        account_ids=tuple(account_ids),
                    )
                finally:
                    shell_state.shell.stop()
            finally:
                shell_server.shutdown()
                shell_thread.join(timeout=5.0)
                chat_server.shutdown()
                chat_thread.join(timeout=5.0)
                chat_state.shutdown()


def genuine_user_turn(text: str, event_id: str) -> dict[str, Any]:
    """The transcript event a harness writes for a message its agent took: a user turn carrying ``text``."""
    return {
        "event_id": event_id,
        "type": "user_message",
        "role": "user",
        "content": text,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def turns_of_first_messages(argv_log: Path, agent_id: str) -> list[dict[str, Any]]:
    """What an agent a stand-in ``mngr`` created wrote for the message its create carried: a user turn carrying it.
    The message is the create's last argument, and the stand-ins log each call's arguments on one line in
    ``argv_log``."""
    lines = argv_log.read_text().splitlines() if argv_log.exists() else []
    for line in lines:
        argv = line.split()
        if argv[:1] == ["create"] and argv[argv.index("--id") + 1] == agent_id and " --message " in line:
            return [genuine_user_turn(line.split(" --message ", 1)[1], f"turn-first-{agent_id}")]
    return []


class EventsReader(ListTranscriptReader):
    """A transcript double whose events carry the fields the summary freshness rule reads."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        super().__init__([str(event["event_id"]) for event in events])
        self._full_events = events

    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        return list(self._full_events)


class FakeHandoffWorkspace(MutableModel):
    """The manager's side of a handoff, in memory: the record, the tracked agents, the sends, the mngr log.

    Every ``HandoffDeps`` callable is bound to a method here, so a test reads what the runner
    did off one object.
    """

    model_config = {"arbitrary_types_allowed": True}

    tmp_path: Path
    chat_id: ChatId
    store: InMemoryChatRecordStore = Field(default_factory=InMemoryChatRecordStore)
    agents: dict[str, AgentStateItem] = Field(default_factory=dict)
    activity_by_agent: dict[str, ActivityState | None] = Field(default_factory=dict)
    events_by_agent: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    delivered: list[tuple[str, str, str]] = Field(default_factory=list)
    applied: list[tuple[str, ModelPick]] = Field(default_factory=list)
    launch_fast_applied: list[tuple[ChatId, str]] = Field(default_factory=list)
    # Every deliver and apply in the order they happened, so a test can assert the pick landed
    # before the successor's first message.
    steps: list[str] = Field(default_factory=list)
    # Each switch published, as its chat and the retiring agent's seq, once its append has run.
    published_switches: list[tuple[str, int]] = Field(default_factory=list)
    drained: list[str] = Field(default_factory=list)
    stopped: list[str] = Field(default_factory=list)
    drain_block: str = ""
    # What ``deliver`` does with the summary request: write the file, or nothing.
    is_summary_written_on_request: bool = True
    # Whether the summary request is refused (the agent is blocked on a dialog, say); every other
    # send lands, so the successor's prompt can still be read off ``delivered``.
    is_summary_request_refused: bool = False
    is_model_apply_refused: bool = False
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    mngr_log: Path
    fail_dir: Path
    clock: float = 0.0
    # Each held send reported as never landing, as ``(chat_id, message_id, detail, kind)``.
    undelivered: list[tuple[str, str, str, str]] = Field(default_factory=list)

    def record(self) -> ChatRecord:
        record = self.store.read(self.chat_id)
        assert record is not None
        return record

    def read_record(self, chat_id: ChatId) -> ChatRecord | None:
        return self.store.read(chat_id)

    def _require(self, chat_id: ChatId, handoff_id: str) -> ChatRecord:
        record = self.store.read(chat_id)
        if record is None or record.handoff is None or record.handoff.handoff_id != handoff_id:
            raise HandoffCancelledError("not this handoff")
        return record

    def update_record(self, chat_id: ChatId, handoff_id: str, apply: Callable[[ChatRecord], ChatRecord]) -> ChatRecord:
        with self._lock:
            updated = apply(self._require(chat_id, handoff_id))
            self.store.write(updated)
            return updated

    def take_next_held_send(self, chat_id: ChatId, handoff_id: str) -> HeldSend | None:
        with self._lock:
            record = self._require(chat_id, handoff_id)
            handoff = record.handoff
            assert handoff is not None
            if handoff.held_sends:
                self.store.write(
                    record.model_copy_update(
                        to_update(record.field_ref().handoff, handoff.with_oldest_held_send_delivered())
                    )
                )
                return handoff.held_sends[0]
            self.store.write(record.model_copy_update(to_update(record.field_ref().handoff, None)))
            return None

    def get_agent_state(self, agent_id: str) -> AgentStateItem | None:
        state = self.agents.get(agent_id)
        if state is None:
            return None
        return state.model_copy_update(
            to_update(state.field_ref().activity_state, self.activity_by_agent.get(agent_id))
        )

    def get_agent_info(self, agent_id: str) -> AgentInfo | None:
        state = self.agents.get(agent_id)
        if state is None:
            return None
        return AgentInfo(
            id=agent_id,
            name=state.name,
            state=state.state,
            agent_state_dir=self.tmp_path / "agents" / agent_id,
            claude_config_dir=self.tmp_path / "claude",
            labels=state.labels,
            harness=state.harness,
        )

    def deliver(self, agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        if self.is_summary_request_refused and text.startswith(HANDOFF_SUMMARY_COMMAND):
            raise SendFailedError("the agent is in shell mode", kind="INPUT_BLOCKED")
        self.delivered.append((agent_info.id, text, message_id))
        self.steps.append(f"deliver:{message_id}")
        if self.is_summary_written_on_request:
            write_summary_for_request(text)
        return SendOutcome.OK

    def apply_model(self, agent_info: AgentInfo, pick: ModelPick) -> None:
        if self.is_model_apply_refused:
            raise ModelApplyError(f"Unknown model '{pick.model_id}'")
        self.applied.append((agent_info.id, pick))
        self.steps.append("apply")

    def apply_launch_fast_mode(self, chat_id: ChatId, agent_info: AgentInfo) -> None:
        self.launch_fast_applied.append((chat_id, agent_info.id))

    def delivered_prompt(self, handoff_id: str = "h-1") -> str:
        """The handoff prompt the successor received, the one send under the prompt's own id."""
        texts = [text for _agent, text, message_id in self.delivered if message_id == prompt_message_id(handoff_id)]
        assert len(texts) == 1, texts
        return texts[0]

    def drain_to_composer(self, agent_info: AgentInfo) -> str:
        self.drained.append(agent_info.id)
        return self.drain_block

    def ensure_watcher(self, agent_info: AgentInfo) -> EventsReader:
        return EventsReader(self.events_by_agent.get(agent_info.id, []))

    def stop_agent(self, agent_info: AgentInfo) -> None:
        self.stopped.append(agent_info.id)
        state = self.agents[agent_info.id]
        self.agents[agent_info.id] = state.model_copy_update(to_update(state.field_ref().state, "STOPPED"))

    def destroy_agent(self, agent_id: str) -> None:
        # Logged in the fake mngr's own line shape, so a test reads the whole switch off one log.
        with self.mngr_log.open("a") as log:
            log.write(f"destroy {agent_id} --force\n")
        self.agents.pop(agent_id, None)

    def note_agent_renamed(self, agent_id: str, name: str, labels: Mapping[str, str]) -> None:
        state = self.agents[agent_id]
        self.agents[agent_id] = state.model_copy_update(
            to_update(state.field_ref().name, name), to_update(state.field_ref().labels, {**state.labels, **labels})
        )

    def note_agent_created(self, agent_state: AgentStateItem) -> None:
        self.agents[agent_state.id] = agent_state

    def build_create_command(self, spec: SuccessorCreateSpec) -> list[str]:
        return _build_chat_create_command(
            str(self.tmp_path / "fake-mngr"),
            spec.name,
            spec.chat_id,
            spec.agent_id,
            {},
            spec.harness,
            (),
            spec.project_id,
            _account_binding_args(spec.harness, spec.account_id, self.tmp_path / "agents" / spec.agent_id),
            extra_labels=spec.extra_labels,
            create_template=spec.create_template,
            recurrence=spec.recurrence,
            work_dir=spec.work_dir,
        )

    def publish_switch(self, chat_id: ChatId, retiring_seq: int, append_successor: Callable[[], object]) -> None:
        append_successor()
        self.published_switches.append((str(chat_id), retiring_seq))

    def monotonic(self) -> float:
        return self.clock

    def report_undelivered(self, chat_id: ChatId, message_id: str, detail: str, kind: str) -> None:
        self.undelivered.append((str(chat_id), message_id, detail, kind))

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def argv_lines(self) -> list[str]:
        return self.mngr_log.read_text().splitlines() if self.mngr_log.exists() else []


def write_failing_mngr_binary(tmp_path: Path) -> tuple[Path, Path]:
    """A stand-in ``mngr`` that logs its argv; ``create`` fails while ``fail-create`` exists in the
    fail dir and refuses the id once while ``dup-once`` does."""
    log = tmp_path / "mngr-argv.log"
    fail_dir = tmp_path / "fail"
    fail_dir.mkdir()
    script = tmp_path / "fake-mngr"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        f'if [ "$1" = "rename" ] && [ -f "{fail_dir}/fail-rename" ]; then echo "host lock held" >&2; exit 3; fi\n'
        'if [ "$1" = "create" ]; then\n'
        f'  if [ -f "{fail_dir}/fail-create" ]; then echo "No provider account is signed in" >&2; exit 3; fi\n'
        f'  if [ -f "{fail_dir}/dup-once" ]; then rm "{fail_dir}/dup-once"; '
        'echo "DuplicateAgentIdOnHostError: an agent with that id exists" >&2; exit 1; fi\n'
        "fi\n"
        "exit 0\n"
    )
    script.chmod(0o755)
    return log, fail_dir


class DiskFullStream(io.BytesIO):
    """A stream whose every read fails as a write to a full disk does, for an upload's copy into storage."""

    def read(self, size: int | None = -1) -> bytes:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

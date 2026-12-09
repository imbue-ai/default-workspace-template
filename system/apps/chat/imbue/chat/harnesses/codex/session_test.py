"""Unit tests for :class:`CodexHarnessSession.send`'s outcome mapping.

The endpoint (and through it the frontend) trusts OK to mean the daemon ACCEPTED the
message, so the mapping is pinned over a REAL ledger and live connection driven by a
scripted transport: an accepted submit is OK; a transport that died under the submit --
the aliveness check is a background poll, so it can lag the closure -- is NOT_READY (the
endpoint's revive-retry loop rebuilds the connection and re-submits with the same
``message_id``); any other daemon refusal raises ``SendFailedError``, whose error
response is what restores the text to the composer.
"""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from typing import NoReturn

import pytest

from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.harnesses.codex.ledger import MessageState
from imbue.chat.harnesses.codex.live_connection import CodexLiveConnection
from imbue.chat.harnesses.codex.model import SubscribedCodexClient
from imbue.chat.harnesses.codex.session import CodexHarnessSession
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps
from imbue.chat.harnesses.session_watcher import StreamedReply
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_codex.app_server_client import CodexAppServerClient
from imbue.mngr_codex.app_server_client import TransportClosedError


class _ScriptedTransport:
    """An in-memory transport: per-method scripted results/errors, a per-method closed-write
    failure, and ``TimeoutError`` on an empty inbound queue (which keeps the connection's
    background reader idling without ever marking the connection dead). Setting ``closed``
    makes every read raise ``TransportClosedError``, as a dead daemon's socket does."""

    def __init__(self) -> None:
        self._inbound: deque[str] = deque()
        self._results: dict[str, Mapping[str, Any]] = {}
        self._errors: dict[str, tuple[int, str]] = {}
        self.closed_write_methods: set[str] = set()
        self.closed = False

    def respond_result(self, method: str, result: Mapping[str, Any]) -> None:
        self._results[method] = result

    def respond_error(self, method: str, code: int, message: str) -> None:
        self._errors[method] = (code, message)

    def send(self, message: str) -> None:
        request = json.loads(message)
        method = request.get("method")
        if method in self.closed_write_methods:
            raise TransportClosedError("scripted: connection closed under the write")
        if "id" not in request:
            return
        error = self._errors.get(method)
        if error is not None:
            code, text = error
            self._inbound.append(
                json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {"code": code, "message": text}})
            )
            return
        self._inbound.append(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": self._results[method]}))

    def receive(self, timeout: float | None) -> str:
        if self.closed:
            raise TransportClosedError("scripted: transport closed")
        if not self._inbound:
            raise TimeoutError("no frame")
        return self._inbound.popleft()

    def push(self, frame: Mapping[str, Any]) -> None:
        self._inbound.append(json.dumps(frame))

    def close(self) -> None:
        pass


def _opener(transport: _ScriptedTransport) -> Callable[[Path], SubscribedCodexClient]:
    """An opener handing out a thread-bound client over ``transport``, with fixed open-step durations."""
    transport.respond_result("thread/read", {"thread": {"id": "thread-1", "status": {"type": "idle"}, "turns": []}})
    transport.respond_result("model/list", {"data": []})

    def open_client(_state_dir: Path) -> SubscribedCodexClient:
        client = CodexAppServerClient(transport=transport)
        client.thread_id = "thread-1"
        return SubscribedCodexClient(
            client=client, connect_seconds=0.001, initialize_seconds=0.002, thread_resume_seconds=0.003
        )

    return open_client


def _deps(state_dir: Path) -> SessionDeps:
    def unused(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("unused")

    return SessionDeps(
        harness=HarnessType.CODEX,
        state_dir=state_dir,
        model_state_path=state_dir / "model_state.json",
        send_to_harness=lambda text, is_resent_when_unsure: SendOutcome.OK,
        notify_agents_changed=lambda: None,
        is_harness_starting_up=lambda: False,
        is_tracked=lambda: True,
        on_queue_snapshot=lambda snapshot: None,
        on_user_turn=lambda event: None,
        recompute_activity=lambda: None,
        clear_queue_state=lambda: None,
        catalog_options=lambda: (),
        build_interrupter=unused,
        build_shoulder_tap=lambda agent_info: None,
        read_lifecycle_state=lambda: None,
        press_key_reporting_failure=lambda key: None,
    )


def _session_over(transport: _ScriptedTransport, state_dir: Path) -> tuple[CodexHarnessSession, CodexLiveConnection]:
    """A codex session whose live connection runs a REAL ledger over ``transport``."""
    deps = _deps(state_dir)
    connection = CodexLiveConnection.build(
        state_dir,
        on_queue_snapshot=deps.on_queue_snapshot,
        on_user_turn=deps.on_user_turn,
        model_state_path=deps.model_state_path,
        open_client=_opener(transport),
    )
    assert connection is not None
    session = CodexHarnessSession.build(deps)
    session._connection = connection
    return session, connection


def test_send_is_ok_when_the_daemon_accepts(tmp_path: Path) -> None:
    transport = _ScriptedTransport()
    transport.respond_result("turn/start", {"turn": {"id": "turn-1", "status": "inProgress"}})
    session, connection = _session_over(transport, tmp_path)
    try:
        assert session.send("hello", "m1") is SendOutcome.OK
        assert connection.ledger.state_of("m1") == MessageState.SENDING
    finally:
        connection.stop()


def test_send_is_not_ready_when_the_transport_died_under_the_submit(tmp_path: Path) -> None:
    """The stuck-Sending race: the connection's transport closes, the aliveness poll has not
    noticed yet, and the submit itself hits the dead socket. That is the same daemon-unreachable
    condition a failed connection build reports, so it must be the same retryable NOT_READY --
    never an OK that leaves the frontend waiting on a message the daemon never saw -- and the
    unaccepted message must leave no ledger entry behind."""
    transport = _ScriptedTransport()
    transport.closed_write_methods.add("turn/start")
    session, connection = _session_over(transport, tmp_path)
    try:
        assert session.send("hello", "m2") is SendOutcome.NOT_READY
        assert connection.ledger.state_of("m2") is None
        assert connection.ledger.reconcile_returned() == ""
    finally:
        connection.stop()


def test_send_raises_send_failed_on_a_daemon_refusal(tmp_path: Path) -> None:
    """A protocol-level refusal is not retryable-not-ready: it surfaces as ``SendFailedError``
    carrying the daemon's own words, which the endpoint's error response shows while restoring
    the text to the composer."""
    transport = _ScriptedTransport()
    transport.respond_error("turn/start", -32600, "model not available")
    session, connection = _session_over(transport, tmp_path)
    try:
        with pytest.raises(SendFailedError, match="model not available"):
            session.send("hello", "m3")
        assert connection.ledger.state_of("m3") is None
    finally:
        connection.stop()


def test_the_streamed_reply_is_the_live_connections_and_none_once_it_is_gone(tmp_path: Path) -> None:
    transport = _ScriptedTransport()
    session, connection = _session_over(transport, tmp_path)
    transport.push(
        {
            "jsonrpc": "2.0",
            "method": "item/agentMessage/delta",
            "params": {"threadId": "thread-1", "itemId": "msg-1", "delta": "Tides rise"},
        }
    )
    wait_for(lambda: session.read_streamed_reply() == StreamedReply(message_id="msg-1", text="Tides rise"))

    session.on_lifecycle_dead()
    assert session.read_streamed_reply() is None


_BUILT_LINE = re.compile(
    r"^INFO codex session: built live connection for (?P<state_dir>\S+) \((?P<reason>[^)]*)\) in \d+\.\d{3}s: "
    r"connect=0\.001s initialize=0\.002s thread/resume=0\.003s thread/read=\d+\.\d{3}s model/list=\d+\.\d{3}s$"
)


def _built_lines(records: list[str]) -> list[re.Match[str]]:
    return [match for record in records if (match := _BUILT_LINE.match(record)) is not None]


def test_a_rebuild_after_the_transport_closed_logs_its_reason_and_step_timings(
    tmp_path: Path, loguru_records: list[str]
) -> None:
    """A send after the daemon's socket closed rebuilds the connection inside ``ensure_live``; that
    wait must be attributable, so the build logs why it happened and how long each step took."""
    first_transport = _ScriptedTransport()
    second_transport = _ScriptedTransport()
    second_transport.respond_result("turn/start", {"turn": {"id": "turn-1", "status": "inProgress"}})
    openers = iter((_opener(first_transport), _opener(second_transport)))
    session = CodexHarnessSession.build(_deps(tmp_path), open_client=lambda state_dir: next(openers)(state_dir))
    try:
        session.ensure_live()
        assert [match["reason"] for match in _built_lines(loguru_records)] == ["first connection"]

        first_transport.closed = True
        wait_for(lambda: session.is_starting_up())
        assert session.send("hello", "m4") is SendOutcome.OK

        built = _built_lines(loguru_records)
        assert [match["reason"] for match in built] == [
            "first connection",
            "previous connection ended: transport closed",
        ]
        assert built[1]["state_dir"] == str(tmp_path)
    finally:
        session.close()


def test_a_send_over_a_live_connection_logs_nothing(tmp_path: Path, loguru_records: list[str]) -> None:
    transport = _ScriptedTransport()
    transport.respond_result("turn/start", {"turn": {"id": "turn-1", "status": "inProgress"}})
    session, connection = _session_over(transport, tmp_path)
    try:
        assert session.send("hello", "m5") is SendOutcome.OK
        assert [record for record in loguru_records if not record.startswith("DEBUG")] == []
    finally:
        connection.stop()

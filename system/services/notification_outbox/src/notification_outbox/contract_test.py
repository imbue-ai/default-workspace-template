"""The outbox against the workspace's inbox app itself: the app's contract cases replayed with each sender call
posted by the outbox's own inbox client, and notifications sent through the library and the service delivered to it.

A failure here means the outbox and the inbox app no longer agree on the contract: where the outbox posts, what it
posts, or what it makes of the app's answers. The sender would then retry what the app refused for good, drop what
the app would take, or never reach the app at all."""

import json
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any
from typing import Final
from typing import TypeGuard

import pytest
from flask import Flask
from inbox_app.contract_cases import CallSide
from inbox_app.contract_cases import ContractAnswer
from inbox_app.contract_cases import ContractRequest
from inbox_app.contract_cases import ContractSequence
from inbox_app.contract_cases import HttpMethod
from inbox_app.contract_cases import load_contract_cases
from inbox_app.contract_cases import replay_sequence

from notification_outbox.drainer import DRAIN_DEADLINE_SECONDS
from notification_outbox.drainer import OutboxDrainer
from notification_outbox.inbox_client import InboxAnswer
from notification_outbox.inbox_client import InboxOperation
from notification_outbox.store import OutboxStore
from notification_outbox.testing import FakeClock
from notification_outbox.testing import InboxAppTransport
from notification_outbox.testing import inbox_client_over
from notification_outbox.testing import listed_entries
from notification_outbox.testing import real_inbox_app
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import SocketOutboxClient
from notification_sender.sender import Notification
from notification_sender.sender import report_chat_read
from notification_sender.sender import send_notification
from notification_sender.testing import RecordingHttpClient

_CASES_PATH: Final[Path] = Path(__file__).resolve().parents[4] / "apps" / "inbox" / "contract" / "v1" / "cases.json"
CASES = load_contract_cases(_CASES_PATH)

# The routes the outbox posts to, by the last segment of their path.
_OUTBOX_OPERATIONS: Final[frozenset[str]] = frozenset({"entries", "chat-reads"})
# What the outbox makes of each status the app answers a sender's call with: the app's README, "What a sender does
# with each answer".
_ANSWER_BY_STATUS: Final[Mapping[int, InboxAnswer]] = {
    200: InboxAnswer.ACCEPTED,
    400: InboxAnswer.REFUSED,
    422: InboxAnswer.REFUSED,
    429: InboxAnswer.CAP_REACHED,
    404: InboxAnswer.NO_INBOX,
}


def _is_posted_by_the_outbox(
    body: Any, side: CallSide, method: HttpMethod, version: str, operation: str
) -> TypeGuard[dict[str, Any]]:
    """Whether a call is one the outbox makes: a sender's POST to a v1 route it posts to, carrying a JSON object,
    which is all it ever posts. The rest (the owner's calls, views, which no sender reports yet, another version or
    route, and a body that is no object) go to the app directly, so the inbox holds what the sequence expects."""
    return (
        isinstance(body, dict)
        and side is CallSide.SENDER
        and method is HttpMethod.POST
        and version == "v1"
        and operation in _OUTBOX_OPERATIONS
    )


def test_the_cases_have_the_outbox_meet_every_answer_it_acts_on() -> None:
    # Breaks: the replay below stops posting the cases through the outbox's client, so how it reads each answer the
    # app gives goes unchecked.
    statuses = {
        call.status
        for sequence in CASES.sequences
        for call in sequence.calls
        if _is_posted_by_the_outbox(call.body, call.side, call.method, call.version, call.operation)
    }

    assert statuses >= {200, 400, 422, 429}


@pytest.mark.parametrize("sequence", CASES.sequences, ids=lambda sequence: sequence.name)
def test_the_outbox_and_the_app_answer_the_contract_case(
    sequence: ContractSequence, tmp_path: Path, fake_clock: FakeClock
) -> None:
    # Breaks: the outbox posts to a path the app does not serve, changes a body on the way, or reads an answer the
    # app gives otherwise than the contract says.
    app = real_inbox_app(tmp_path / "inbox", sequence.settings)
    transport = InboxAppTransport(app)
    inbox_client = inbox_client_over(transport, fake_clock)
    app_client = app.test_client()

    def send(request: ContractRequest) -> ContractAnswer:
        body = None if request.body_text is None else json.loads(request.body_text)
        if _is_posted_by_the_outbox(body, request.side, request.method, request.version, request.operation):
            reply = inbox_client.post(InboxOperation(request.operation), body, DRAIN_DEADLINE_SECONDS)
            response = transport.last_response
            assert response is not None, f"the outbox's client reached no app: {reply}"
            expected_answer = _ANSWER_BY_STATUS.get(response.status_code)
            assert (reply.answer, reply.status) == (expected_answer, response.status_code), (
                f"{request.method} {request.app_path} answered {response.status_code}: {response.text}"
            )
            return ContractAnswer(status=response.status_code, body=response.json())
        answered = app_client.open(
            request.app_path,
            method=request.method,
            query_string=request.query,
            data=request.body_text,
            content_type=None if request.body_text is None else "application/json",
            headers=request.headers,
        )
        return ContractAnswer(status=answered.status_code, body=answered.get_json(silent=True))

    replay_sequence(sequence, send, is_through_shell=False)


# Through the library and the service, to the app.

_CHAT_ID: Final[str] = "chat-5f1c"


def _notification(notification_id: str, sent_at: datetime) -> Notification:
    return Notification(
        notification_id=notification_id,
        chat_id=_CHAT_ID,
        title="Build finished",
        message="All 31 checks passed.",
        destination={"kind": "chat", "chat_id": _CHAT_ID},
        sent_at=sent_at,
        watched_by=(),
    )


def _outbox(socket_path: Path, workspace_root: Path) -> SocketOutboxClient:
    return SocketOutboxClient(socket_path, workspace_root)


def _send(notification: Notification, socket_path: Path, workspace_root: Path) -> InboxOutcome:
    """Send ``notification`` through the library, with no way to the desktop, answering its inbox copy's outcome."""
    result = send_notification(
        notification, desktop=None, outbox=_outbox(socket_path, workspace_root), http=RecordingHttpClient()
    )
    return result.inbox


def test_a_notification_sent_through_the_library_and_the_service_is_listed_by_the_app(
    real_inbox_socket_path: Path,
    workspace_root: Path,
    inbox_app: Flask,
    outbox_store: OutboxStore,
    fake_clock: FakeClock,
) -> None:
    # Breaks: a notification never reaches the inbox app, or reaches it under another id or with other text.
    outcome = _send(_notification("msg-5f1c01", fake_clock.now()), real_inbox_socket_path, workspace_root)

    assert outcome is InboxOutcome.ACCEPTED
    assert [
        (entry["notification_id"], entry["chat_id"], entry["title"], entry["message"])
        for entry in listed_entries(inbox_app)
    ] == [("msg-5f1c01", _CHAT_ID, "Build finished", "All 31 checks passed.")]
    assert outbox_store.list_pending() == []


def test_the_same_id_sent_twice_is_not_new_to_the_app_and_leaves_the_outbox_empty(
    real_inbox_socket_path: Path,
    workspace_root: Path,
    inbox_app: Flask,
    inbox_app_transport: InboxAppTransport,
    outbox_store: OutboxStore,
    fake_clock: FakeClock,
) -> None:
    # Breaks: a notification sent again (a retried send) is listed twice, or kept in the outbox and retried.
    notification = _notification("msg-5f1c02", fake_clock.now())

    first = _send(notification, real_inbox_socket_path, workspace_root)
    assert inbox_app_transport.last_response is not None
    assert inbox_app_transport.last_response.json()["is_new"] is True
    second = _send(notification, real_inbox_socket_path, workspace_root)

    assert (first, second) == (InboxOutcome.ACCEPTED, InboxOutcome.ACCEPTED)
    assert inbox_app_transport.last_response is not None
    assert inbox_app_transport.last_response.json()["is_new"] is False
    assert [entry["notification_id"] for entry in listed_entries(inbox_app)] == ["msg-5f1c02"]
    assert outbox_store.list_pending() == []


def test_a_chat_read_through_the_library_views_the_apps_entry_of_that_chat(
    real_inbox_socket_path: Path, workspace_root: Path, inbox_app: Flask, fake_clock: FakeClock
) -> None:
    # Breaks: a chat the owner looked at stays unviewed in the inbox, so every client keeps showing its notification.
    sent_at = fake_clock.now()
    _send(_notification("msg-5f1c03", sent_at), real_inbox_socket_path, workspace_root)
    assert [entry["viewed_at"] for entry in listed_entries(inbox_app)] == [None]

    result = report_chat_read(
        _CHAT_ID,
        sent_at + timedelta(minutes=1),
        desktop=None,
        outbox=_outbox(real_inbox_socket_path, workspace_root),
        http=RecordingHttpClient(),
    )

    assert result.inbox is InboxOutcome.ACCEPTED
    [entry] = listed_entries(inbox_app)
    assert entry["notification_id"] == "msg-5f1c03"
    assert entry["viewed_at"] is not None


def test_an_add_the_app_cannot_be_reached_for_waits_in_the_outbox_and_is_delivered_once_it_can(
    real_inbox_socket_path: Path,
    workspace_root: Path,
    inbox_app: Flask,
    inbox_app_transport: InboxAppTransport,
    outbox_store: OutboxStore,
    real_inbox_drainer: OutboxDrainer,
    fake_clock: FakeClock,
) -> None:
    # Breaks: a notification sent while the inbox app is down or restarting is lost instead of delivered later.
    inbox_app_transport.is_refusing_connections = True

    outcome = _send(_notification("msg-5f1c04", fake_clock.now()), real_inbox_socket_path, workspace_root)

    assert outcome is InboxOutcome.QUEUED
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-5f1c04"]
    assert listed_entries(inbox_app) == []

    inbox_app_transport.is_refusing_connections = False
    # The first wait after the app could not be reached.
    fake_clock.advance(timedelta(seconds=15))
    real_inbox_drainer.drain_due()

    assert [entry["notification_id"] for entry in listed_entries(inbox_app)] == ["msg-5f1c04"]
    assert outbox_store.list_pending() == []

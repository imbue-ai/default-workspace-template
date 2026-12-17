"""The workspace route that carries the owner's notification calls to the inbox app, and the status naming it."""

import os
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from typing import Final

import httpx
import pytest
from flask import Flask
from flask import request
from flask.testing import FlaskClient
from flask.typing import ResponseReturnValue
from inbox_app.contract_cases import CallSide
from inbox_app.contract_cases import ContractAnswer
from inbox_app.contract_cases import ContractCases
from inbox_app.contract_cases import ContractRequest
from inbox_app.contract_cases import ContractSequence
from inbox_app.contract_cases import format_settings_toml
from inbox_app.contract_cases import load_contract_cases
from inbox_app.contract_cases import replay_sequence
from inbox_app.server import SETTINGS_FILE_NAME

from imbue.app_sdk.app_testing import CROSS_SITE_FETCH_HEADERS
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import RequestIdentity
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.shell.notifications import INBOX_CONNECT_TIMEOUT_SECONDS
from imbue.system_interface.shell.notifications import InboxUnavailableError
from imbue.system_interface.shell.notifications import pass_to_inbox
from imbue.system_interface.shell.testing import build_inventory
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import shell_application
from imbue.system_interface.shell.testing import write_two_app_registry
from imbue.system_interface.testing import find_free_port
from imbue.system_interface.testing import serve_app
from imbue.system_interface.workspace_routes import NOTIFICATIONS_ROUTE
from imbue.system_interface.workspace_routes import STATUS_ROUTE
from imbue.system_interface.workspace_routes import WORKSPACE_ROUTE_RULES
from imbue.system_interface.workspace_routes import workspace_route_rule
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_READ_OPERATION = "notifications.read"
_WRITE_OPERATION = "notifications.write"
# How long the hung stand-in holds a call before it gives up, should a test fail before releasing it.
_HUNG_INBOX_LIMIT_SECONDS = 30.0
_OWNER = RequestIdentity(owner=True, user_id="user-owner-9c21", email="owner@example.com")
_OWNER_FROM_WEB_CLIENT = RequestIdentity(
    owner=True, user_id="user-owner-9c21", email="owner@example.com", is_from_web_client=True
)
# A workspace's share address, which is where the web client's page reaches the shell through the gateway.
_SHARE_BASE_URL = "https://shell-5f3c.ws.example"
_LISTING = {"entries": [], "dismissals": [], "removals": [], "next_cursor": "", "has_more": False, "is_reset": False}


def _notifications_route(version: str, operation: str) -> str:
    return NOTIFICATIONS_ROUTE.replace("{version}", version).replace("{operation}", operation)


def _inbox_answering(body: object, status: int, received: list[dict[str, Any]]) -> Flask:
    """A stand-in for the inbox app: it records the method, path, query string, JSON body and identity header of
    every call under ``/api/notifications/``, and answers ``body`` under ``status`` (a string as plain text)."""
    app = Flask("inbox-stand-in")

    def take(rest: str) -> ResponseReturnValue:
        received.append(
            {
                "method": request.method,
                "path": request.path,
                "query": request.query_string.decode(),
                # Read as JSON only under a JSON content type, as an app that does not force the parse reads it.
                "json": request.get_json(silent=True),
                "identity": request.headers.get(IDENTITY_HEADER),
            }
        )
        if isinstance(body, str):
            return body, status, {"Content-Type": "text/plain"}
        return app.json.response(body), status

    app.add_url_rule("/api/notifications/<path:rest>", view_func=take, methods=["GET", "POST"], endpoint="take")
    return app


def _shell_over_inbox(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, inbox_url: str | None, is_preview: bool = False
) -> Flask:
    """The shell over a registry that holds an app named ``inbox`` at ``inbox_url``, or none when it is None."""
    extra_rows = (
        () if inbox_url is None else (registry_row_toml("inbox", inbox_url, is_internal=True, is_system=True),)
    )
    inventory = build_inventory(write_two_app_registry(tmp_path, *extra_rows), broadcaster)
    return shell_application(tmp_path, inventory, broadcaster, is_preview=is_preview)


def test_the_status_names_both_notification_operations_and_a_preview_names_neither(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    live = _shell_over_inbox(tmp_path / "live", broadcaster, None).test_client().get(STATUS_ROUTE)
    preview = (
        _shell_over_inbox(tmp_path / "preview", broadcaster, None, is_preview=True).test_client().get(STATUS_ROUTE)
    )

    assert {_READ_OPERATION, _WRITE_OPERATION} <= set(live.get_json()["operations"])
    assert preview.get_json()["operations"] == []


def test_a_listing_is_carried_to_the_inbox_with_its_query_and_its_answer_carried_back(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_inbox_answering(_LISTING, 200, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.get(f"{_notifications_route('v1', 'entries')}?after=x&limit=5")

    assert (response.status_code, response.get_json()) == (200, _LISTING)
    assert [(call["method"], call["path"], call["query"]) for call in received] == [
        ("GET", "/api/notifications/v1/entries", "after=x&limit=5")
    ]


def test_a_dismissal_is_carried_to_the_inbox_with_its_body_as_json(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    dismissal = {"notification_ids": ["msg-1", "req-2"]}
    with serve_app(_inbox_answering({"viewed_count": 1, "dismissed_count": 1}, 200, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.post(_notifications_route("v1", "dismiss"), json=dismissal)

    assert (response.status_code, response.get_json()) == (200, {"viewed_count": 1, "dismissed_count": 1})
    assert [(call["method"], call["path"], call["json"]) for call in received] == [
        ("POST", "/api/notifications/v1/dismiss", dismissal)
    ]


def test_the_identity_header_is_carried_as_it_came_and_none_is_carried_when_none_came(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_inbox_answering(_LISTING, 200, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        client.get(_notifications_route("v1", "entries"), headers=identity_headers(_OWNER))
        client.get(_notifications_route("v1", "entries"))

    assert [call["identity"] for call in received] == [_OWNER.model_dump_json(), None]


@pytest.mark.parametrize(
    "not_found",
    [
        {"detail": "No such route.", "code": "NOT_FOUND"},
        # A route a user's change broke, answered by the web framework's own page.
        "<h1>Not Found</h1>",
    ],
    ids=["the-inboxs-json-404", "a-404-page"],
)
def test_a_version_the_inbox_does_not_serve_is_carried_untouched_and_its_404_answered_as_no_inbox(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, not_found: object
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_inbox_answering(not_found, 404, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.get(_notifications_route("v7", "anything"))

    assert [call["path"] for call in received] == ["/api/notifications/v7/anything"]
    assert response.status_code == 409
    assert response.get_json()["code"] == "NO_INBOX"


@pytest.mark.parametrize(
    ("refusal", "status"),
    [
        ({"detail": "Only the workspace's owner may read its notifications.", "code": "OWNER_ONLY"}, 403),
        ({"detail": "limit must be 1 to 200", "code": "INVALID_REQUEST"}, 400),
        ({"detail": "The request body is over 256 KiB.", "code": "TOO_LARGE"}, 413),
        ({"detail": "The inbox could not read its state."}, 500),
    ],
)
def test_the_inboxs_other_refusals_are_answered_as_it_answered_them(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, refusal: dict[str, str], status: int
) -> None:
    with serve_app(_inbox_answering(refusal, status, [])) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.get(_notifications_route("v1", "entries"), headers=identity_headers(_OWNER))

    assert (response.status_code, response.get_json()) == (status, refusal)


def test_a_workspace_with_no_app_named_inbox_has_no_inbox(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> None:
    client = _shell_over_inbox(tmp_path, broadcaster, None).test_client()

    for response in (
        client.get(_notifications_route("v1", "entries")),
        client.post(_notifications_route("v1", "dismiss-all"), json={"listed_through": ""}),
    ):
        assert response.status_code == 409
        assert response.get_json()["code"] == "NO_INBOX"


def test_a_preview_shell_carries_no_call_to_the_live_inbox(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_inbox_answering(_LISTING, 200, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url, is_preview=True).test_client()

        responses = (
            client.get(_notifications_route("v1", "entries"), headers=identity_headers(_OWNER)),
            client.post(_notifications_route("v1", "dismiss"), json={"notification_ids": ["msg-1"]}),
        )

    assert [(response.status_code, response.get_json()["code"]) for response in responses] == [
        (403, "PREVIEW"),
        (403, "PREVIEW"),
    ]
    assert received == []


def test_an_inbox_that_is_not_running_is_unavailable_at_once(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, closed_port: int
) -> None:
    client = _shell_over_inbox(tmp_path, broadcaster, f"http://127.0.0.1:{closed_port}").test_client()

    started = time.monotonic()
    response = client.get(_notifications_route("v1", "entries"))

    assert time.monotonic() - started < INBOX_CONNECT_TIMEOUT_SECONDS
    assert response.status_code == 503
    assert response.get_json() == {
        "detail": "The inbox app is not running, or did not answer.",
        "code": "INBOX_UNAVAILABLE",
    }


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ("starting", 200),
        ("Internal Server Error", 500),
        (["msg-1"], 200),
    ],
    ids=["plain-text", "plain-text-error", "json-not-an-object"],
)
def test_an_answer_that_is_no_json_object_reads_as_an_inbox_that_is_unavailable(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, body: object, status: int
) -> None:
    with serve_app(_inbox_answering(body, status, [])) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.get(_notifications_route("v1", "entries"))

    assert (response.status_code, response.get_json()["code"]) == (503, "INBOX_UNAVAILABLE")


def _inbox_that_never_answers(released: threading.Event) -> Flask:
    """A stand-in for an inbox app that has hung: it takes the connection and answers nothing until ``released``."""
    app = Flask("hung-inbox")

    def hang(rest: str) -> ResponseReturnValue:
        released.wait(timeout=_HUNG_INBOX_LIMIT_SECONDS)
        return app.json.response(_LISTING), 200

    app.add_url_rule("/api/notifications/<path:rest>", view_func=hang, methods=["GET"], endpoint="hang")
    return app


def test_an_inbox_that_does_not_answer_in_time_is_unavailable(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    released = threading.Event()
    with serve_app(_inbox_that_never_answers(released)) as served:
        row = registry_row_toml("inbox", served.http_url, is_internal=True, is_system=True)
        entries = build_inventory(write_two_app_registry(tmp_path, row), broadcaster).entries()
        started = time.monotonic()
        try:
            with pytest.raises(InboxUnavailableError):
                pass_to_inbox(entries, "GET", "v1", "entries", b"", b"", None, answer_timeout_seconds=0.5)
            elapsed = time.monotonic() - started
        finally:
            released.set()

    assert 0.5 <= elapsed < 3.0


def test_the_web_clients_page_is_admitted_to_the_route_from_the_share_address(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_inbox_answering(_LISTING, 200, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.get(
            _notifications_route("v1", "entries"),
            headers={**CROSS_SITE_FETCH_HEADERS, **identity_headers(_OWNER_FROM_WEB_CLIENT)},
            base_url=_SHARE_BASE_URL,
        )

    assert workspace_route_rule(NOTIFICATIONS_ROUTE) in WORKSPACE_ROUTE_RULES
    assert (response.status_code, response.get_json()) == (200, _LISTING)
    assert [call["identity"] for call in received] == [_OWNER_FROM_WEB_CLIENT.model_dump_json()]


def test_an_identity_header_that_does_not_parse_is_refused_and_the_inbox_is_not_asked(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_inbox_answering(_LISTING, 200, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.get(_notifications_route("v1", "entries"), headers={IDENTITY_HEADER: "{not json"})

    assert response.status_code == 400
    assert received == []


@pytest.mark.parametrize(
    ("operation_in_the_route", "operation"),
    [
        ("a%20b%3Fafter=x%23y", "a b?after=x#y"),
        ("%2E%2E", ".."),
    ],
)
def test_the_operation_reaches_the_inbox_as_one_path_segment(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, operation_in_the_route: str, operation: str
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_inbox_answering(_LISTING, 200, received)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()

        response = client.get(_notifications_route("v1", operation_in_the_route))

    assert response.status_code == 200
    assert [(call["path"], call["query"]) for call in received] == [(f"/api/notifications/v1/{operation}", "")]


@pytest.mark.timeout(30)
def test_the_route_gives_an_inbox_that_has_hung_ten_seconds_before_it_is_unavailable(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    released = threading.Event()
    with serve_app(_inbox_that_never_answers(released)) as served:
        client = _shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()
        started = time.monotonic()
        try:
            response = client.get(_notifications_route("v1", "entries"))
            elapsed = time.monotonic() - started
        finally:
            released.set()

    assert (response.status_code, response.get_json()["code"]) == (503, "INBOX_UNAVAILABLE")
    # Long enough for an inbox busy with a large listing, and well within a client's 15-second poll.
    assert 10.0 <= elapsed < 14.0


# The inbox's contract cases, replayed against the real inbox app with the owner's calls through the route.

_INBOX_APP_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[3] / "inbox"
_INBOX_APP_PROGRAM: Final[Path] = Path(sys.executable).parent / "inbox-app"
_INBOX_START_LIMIT_SECONDS: Final[float] = 15.0
_INBOX_STOP_LIMIT_SECONDS: Final[float] = 5.0
_SENDER_CALL_TIMEOUT_SECONDS: Final[float] = 5.0
_CONTRACT_CASES: Final[ContractCases] = load_contract_cases(_INBOX_APP_DIRECTORY / "contract" / "v1" / "cases.json")


def _is_inbox_healthy(inbox_url: str) -> bool:
    try:
        return httpx.get(f"{inbox_url}/api/health", timeout=0.5).status_code == 200
    except httpx.HTTPError:
        return False


@contextmanager
def _running_inbox_app(data_directory: Path, log_path: Path) -> Generator[str, None, None]:
    """Run the inbox app's own program over ``data_directory`` on a free loopback port until the block ends, its
    output in ``log_path``; yields its URL."""
    port = find_free_port()
    inbox_url = f"http://127.0.0.1:{port}"
    environment = {
        **os.environ,
        "INBOX_APP_HOST": "127.0.0.1",
        "INBOX_APP_PORT": str(port),
        "INBOX_DATA_DIR": str(data_directory),
    }
    with log_path.open("w") as log:
        process = subprocess.Popen([str(_INBOX_APP_PROGRAM)], env=environment, stdout=log, stderr=subprocess.STDOUT)
    try:
        wait_for(
            lambda: _is_inbox_healthy(inbox_url),
            timeout=_INBOX_START_LIMIT_SECONDS,
            poll_interval=0.05,
            error_message=f"The inbox app did not come up at {inbox_url}; its output is in {log_path}",
        )
        yield inbox_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=_INBOX_STOP_LIMIT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=_INBOX_STOP_LIMIT_SECONDS)


def _send_owner_calls_through_the_shell(call: ContractRequest, inbox_url: str, shell: FlaskClient) -> ContractAnswer:
    """Send one contract call: a sender's to the inbox app itself, as a program inside the workspace sends it, and
    an owner's to the shell's route, as each client sends it."""
    content_type = None if call.body_text is None else "application/json"
    if call.side is CallSide.SENDER:
        response = httpx.request(
            call.method,
            f"{inbox_url}{call.app_path}",
            params=call.query,
            content=call.body_text,
            headers={**call.headers, **({} if content_type is None else {"Content-Type": content_type})},
            timeout=_SENDER_CALL_TIMEOUT_SECONDS,
        )
        is_json = response.headers.get("Content-Type", "").startswith("application/json")
        return ContractAnswer(status=response.status_code, body=response.json() if is_json else None)
    shell_response = shell.open(
        _notifications_route(call.version, call.operation),
        method=call.method,
        query_string=call.query,
        data=call.body_text,
        content_type=content_type,
        headers=call.headers,
    )
    return ContractAnswer(status=shell_response.status_code, body=shell_response.get_json(silent=True))


@pytest.mark.parametrize("sequence", _CONTRACT_CASES.sequences, ids=lambda sequence: sequence.name)
def test_the_inbox_app_answers_the_contract_case_with_the_owners_calls_through_the_route(
    sequence: ContractSequence, tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    data_directory = tmp_path / "inbox-data"
    data_directory.mkdir()
    if sequence.settings:
        (data_directory / SETTINGS_FILE_NAME).write_text(format_settings_toml(sequence.settings))
    with _running_inbox_app(data_directory, tmp_path / "inbox-app.log") as inbox_url:
        shell = _shell_over_inbox(tmp_path / "shell", broadcaster, inbox_url).test_client()

        replay_sequence(
            sequence,
            lambda call: _send_owner_calls_through_the_shell(call, inbox_url, shell),
            is_through_shell=True,
        )


def test_an_add_sent_through_the_route_is_refused_as_from_outside_the_workspace_and_adds_nothing(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """Every call a client sends the shell carries the identity header its proxy stamped, so a sender's call sent
    through the route is refused: the route gives nobody outside the workspace a way to add a notification."""
    add = {
        "notification_id": "msg-through-the-shell",
        "chat_id": "chat-1",
        "title": "Build finished",
        "message": "The release build passed.",
        "destination": {"app": "chat", "chat_id": "chat-1"},
        "sent_at": "2025-06-01T10:00:00Z",
        "is_watched": False,
    }
    data_directory = tmp_path / "inbox-data"
    data_directory.mkdir()
    with _running_inbox_app(data_directory, tmp_path / "inbox-app.log") as inbox_url:
        shell = _shell_over_inbox(tmp_path / "shell", broadcaster, inbox_url).test_client()

        refused = shell.post(_notifications_route("v1", "entries"), json=add, headers=identity_headers(_OWNER))
        listing = shell.get(_notifications_route("v1", "entries"), headers=identity_headers(_OWNER))
        # The same add from inside the workspace is taken, and as new: the refusal was the header's, and kept nothing.
        added_inside = httpx.post(f"{inbox_url}/api/notifications/v1/entries", json=add, timeout=5.0)

    assert refused.status_code == 403
    assert refused.get_json()["code"] == "IN_WORKSPACE_ONLY"
    assert (listing.status_code, listing.get_json()["entries"]) == (200, [])
    assert (added_inside.status_code, added_inside.json()["is_new"]) == (200, True)

"""The workspace route that takes a message for a chat from the owner's client and passes it to the chat app."""

from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask import request
from flask.typing import ResponseReturnValue

from imbue.app_sdk.app_testing import CROSS_SITE_FETCH_HEADERS
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import RequestIdentity
from imbue.system_interface.shell.testing import build_inventory
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import shell_application
from imbue.system_interface.shell.testing import write_two_app_registry
from imbue.system_interface.testing import serve_app
from imbue.system_interface.workspace_routes import CHAT_MESSAGE_ROUTE
from imbue.system_interface.workspace_routes import WORKSPACE_ROUTE_RULES
from imbue.system_interface.workspace_routes import workspace_route_rule
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_OWNER = RequestIdentity(owner=True, user_id="user-owner-9c21", email="owner@example.com")
_OWNER_FROM_WEB_CLIENT = RequestIdentity(
    owner=True, user_id="user-owner-9c21", email="owner@example.com", is_from_web_client=True
)
# A grant of the whole workspace admits a visitor and a visiting agent to every other workspace route.
_GRANTEE_FROM_WEB_CLIENT = RequestIdentity(
    owner=False, user_id="user-visitor-0001", email="visitor@example.com", is_from_web_client=True
)
_GRANTEE = RequestIdentity(owner=False, user_id="user-visitor-0001", email="visitor@example.com")
_VISITING_AGENT = RequestIdentity(owner=False, agent_id="grant-51c0", agent_name="scout", granter="user-owner-9c21")
# A workspace's share address, which is where the web client's page reaches the shell through the gateway.
_SHARE_BASE_URL = "https://shell-5f3c.ws.example"
_CHAT_ID = "agent-0f3a9c1e"
_VERDICT = {"message": "You may use GitHub now.", "message_id": "permission-req-77-granted"}


def _message_route(chat_id: str = _CHAT_ID) -> str:
    return CHAT_MESSAGE_ROUTE.replace("{chat_id}", chat_id)


_SEND_PATH = "/api/conversations/{chat_id}/say"


def _chat_app_answering(body: object, status: int, received: list[dict[str, Any]]) -> Flask:
    """An app that holds the workspace's chats, as far as the path it declares for a message goes: it records the
    chat, the body and the identity header of every send, and answers ``body`` under ``status``."""
    app = Flask("chat-holder")

    def send(chat_id: str) -> ResponseReturnValue:
        received.append(
            {
                "chat_id": chat_id,
                "body": request.get_json(force=True),
                "identity": request.headers.get(IDENTITY_HEADER),
            }
        )
        if isinstance(body, str):
            return body, status, {"Content-Type": "text/html"}
        return app.json.response(body), status

    app.add_url_rule("/api/conversations/<chat_id>/say", view_func=send, methods=["POST"], endpoint="send")
    return app


def _shell_over_chat_app(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, chat_app_url: str, is_preview: bool = False
) -> Flask:
    """The shell over a registry that holds, at ``chat_app_url``, an app that takes a message for a chat, named for
    nothing the shell knows."""
    chat_row = registry_row_toml("assistant", chat_app_url, is_system=True, chat_message_path=_SEND_PATH)
    inventory = build_inventory(write_two_app_registry(tmp_path, chat_row), broadcaster)
    return shell_application(tmp_path, inventory, broadcaster, is_preview=is_preview)


def test_the_message_route_is_one_the_web_clients_page_may_call() -> None:
    assert workspace_route_rule(CHAT_MESSAGE_ROUTE) == "/api/workspace/chats/<chat_id>/message"
    assert workspace_route_rule(CHAT_MESSAGE_ROUTE) in WORKSPACE_ROUTE_RULES


def test_the_owners_message_is_passed_to_the_chat_app_and_its_answer_passed_back(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_chat_app_answering({"status": "ok"}, 200, received)) as served:
        client = _shell_over_chat_app(tmp_path, broadcaster, served.http_url).test_client()

        from_the_web_client = client.post(
            _message_route(),
            headers={**CROSS_SITE_FETCH_HEADERS, **identity_headers(_OWNER_FROM_WEB_CLIENT)},
            base_url=_SHARE_BASE_URL,
            json=_VERDICT,
        )
        through_the_forward = client.post(_message_route(), headers=identity_headers(_OWNER), json=_VERDICT)
        from_inside_the_workspace = client.post(_message_route(), json=_VERDICT)

    for response in (from_the_web_client, through_the_forward, from_inside_the_workspace):
        assert (response.status_code, response.get_json()) == (200, {"status": "ok"})
    # The chat app is sent the two fields and no other, at the chat the path named, and reads who sent it as the
    # shell did.
    assert received == [
        {"chat_id": _CHAT_ID, "body": _VERDICT, "identity": _OWNER_FROM_WEB_CLIENT.model_dump_json()},
        {"chat_id": _CHAT_ID, "body": _VERDICT, "identity": _OWNER.model_dump_json()},
        {"chat_id": _CHAT_ID, "body": _VERDICT, "identity": None},
    ]


def test_a_message_the_chat_app_holds_is_answered_as_the_chat_app_answered_it(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    held = {"status": "held", "phase": None}
    with serve_app(_chat_app_answering(held, 202, [])) as served:
        client = _shell_over_chat_app(tmp_path, broadcaster, served.http_url).test_client()

        response = client.post(_message_route(), headers=identity_headers(_OWNER), json=_VERDICT)

    assert (response.status_code, response.get_json()) == (202, held)


@pytest.mark.parametrize(
    ("chat_id_in_the_route", "chat_id"),
    [
        ("a%20chat%3Fis_repeat=true%23x", "a chat?is_repeat=true#x"),
        ("%2E%2E", ".."),
    ],
)
def test_the_chat_id_reaches_the_chat_app_as_one_path_segment(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, chat_id_in_the_route: str, chat_id: str
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_chat_app_answering({"status": "ok"}, 200, received)) as served:
        client = _shell_over_chat_app(tmp_path, broadcaster, served.http_url).test_client()

        response = client.post(_message_route(chat_id_in_the_route), json=_VERDICT)

    assert response.status_code == 200
    assert [send["chat_id"] for send in received] == [chat_id]


@pytest.mark.parametrize(
    ("requester", "is_from_the_web_client"),
    [
        (_GRANTEE, False),
        (_GRANTEE_FROM_WEB_CLIENT, True),
        (_VISITING_AGENT, False),
    ],
    ids=["a-visitor", "a-visitor-on-the-web-client", "a-visiting-agent"],
)
def test_anyone_but_the_owner_is_refused_and_the_chat_app_is_not_asked(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, requester: RequestIdentity, is_from_the_web_client: bool
) -> None:
    received: list[dict[str, Any]] = []
    fetch_headers = CROSS_SITE_FETCH_HEADERS if is_from_the_web_client else {}
    with serve_app(_chat_app_answering({"status": "ok"}, 200, received)) as served:
        client = _shell_over_chat_app(tmp_path, broadcaster, served.http_url).test_client()

        response = client.post(
            _message_route(),
            headers={**fetch_headers, **identity_headers(requester)},
            base_url=_SHARE_BASE_URL,
            json=_VERDICT,
        )

    assert response.status_code == 403
    assert response.get_json()["code"] == "OWNER_ONLY"
    assert received == []


@pytest.mark.parametrize(
    ("refusal", "status"),
    [
        ({"detail": "Chat not found: agent-0f3a9c1e"}, 404),
        ({"detail": "This chat's account is signed out.", "kind": "signed_out"}, 409),
        ({"detail": "Couldn't confirm your message arrived.", "kind": "submission_unconfirmed"}, 500),
        ({"detail": "The message is still on its way."}, 503),
        ({"detail": "the request body must be a JSON object"}, 400),
    ],
)
def test_the_chat_apps_refusal_is_passed_back_under_its_status_with_every_field(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, refusal: dict[str, str], status: int
) -> None:
    with serve_app(_chat_app_answering(refusal, status, [])) as served:
        client = _shell_over_chat_app(tmp_path, broadcaster, served.http_url).test_client()

        response = client.post(_message_route(), headers=identity_headers(_OWNER), json=_VERDICT)

    assert (response.status_code, response.get_json()) == (status, refusal)


def test_a_chat_app_that_is_not_running_is_unavailable(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, closed_port: int
) -> None:
    client = _shell_over_chat_app(tmp_path, broadcaster, f"http://127.0.0.1:{closed_port}").test_client()

    response = client.post(_message_route(), headers=identity_headers(_OWNER), json=_VERDICT)

    assert response.status_code == 503
    assert response.get_json() == {
        "detail": "The chat app is not running, or did not answer.",
        "code": "CHAT_UNAVAILABLE",
    }


def test_a_workspace_none_of_whose_apps_takes_a_message_for_a_chat_is_unavailable(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    inventory = build_inventory(write_two_app_registry(tmp_path), broadcaster)
    client = shell_application(tmp_path, inventory, broadcaster).test_client()

    response = client.post(_message_route(), headers=identity_headers(_OWNER), json=_VERDICT)

    assert (response.status_code, response.get_json()["code"]) == (503, "CHAT_UNAVAILABLE")


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ("<html>starting</html>", 200),
        ([], 200),
        # Neither an answer to a send nor a refusal of one.
        ({}, 200),
        ({"status": 7}, 200),
        ({"status": "ok"}, 404),
        ({"detail": "I'm a teapot"}, 418),
        ({"status": "ok"}, 201),
    ],
)
def test_an_answer_that_is_no_answer_to_a_message_reads_as_a_chat_app_that_is_unavailable(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, body: object, status: int
) -> None:
    with serve_app(_chat_app_answering(body, status, [])) as served:
        client = _shell_over_chat_app(tmp_path, broadcaster, served.http_url).test_client()

        response = client.post(_message_route(), headers=identity_headers(_OWNER), json=_VERDICT)

    assert (response.status_code, response.get_json()["code"]) == (503, "CHAT_UNAVAILABLE")


@pytest.mark.parametrize(
    "body",
    [
        {"message": "no id"},
        {"message_id": "permission-req-77-granted"},
        {**_VERDICT, "is_repeat": True},
        {**_VERDICT, "client_id": "client-1"},
        {"message": 7, "message_id": "permission-req-77-granted"},
    ],
)
def test_a_body_that_is_not_a_message_and_its_id_is_refused_before_the_chat_app_is_asked(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, body: dict[str, Any]
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_chat_app_answering({"status": "ok"}, 200, received)) as served:
        client = _shell_over_chat_app(tmp_path, broadcaster, served.http_url).test_client()

        response = client.post(_message_route(), headers=identity_headers(_OWNER), json=body)

    assert (response.status_code, response.get_json()["code"]) == (400, "INVALID_REQUEST")
    assert received == []


def test_a_preview_shell_sends_no_message_to_the_live_workspaces_chats(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(_chat_app_answering({"status": "ok"}, 200, received)) as served:
        preview = _shell_over_chat_app(tmp_path, broadcaster, served.http_url, is_preview=True)

        response = preview.test_client().post(_message_route(), headers=identity_headers(_OWNER), json=_VERDICT)

    assert (response.status_code, response.get_json()["code"]) == (403, "PREVIEW")
    assert received == []

"""The embedder-message relay (desktop contracts.md section 5.6): the shell posts a message from the Imbue Studio chrome to
every app whose row registered its type, over real loopback servers standing in for the apps."""

import queue
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask import jsonify
from flask.testing import FlaskClient

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.server import create_application
from imbue.system_interface.shell.app_lifecycle import WAKE_BUDGET_COUNT
from imbue.system_interface.shell.liveness import probe_all_app_liveness
from imbue.system_interface.shell.testing import TEST_FILES_URL
from imbue.system_interface.shell.testing import build_inventory
from imbue.system_interface.shell.testing import drain_messages
from imbue.system_interface.shell.testing import files_registry_row
from imbue.system_interface.shell.testing import message_handling_app
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import shell_application
from imbue.system_interface.shell.testing import write_registry
from imbue.system_interface.shell.testing import write_two_app_registry
from imbue.system_interface.testing import FakeSupervisorServer
from imbue.system_interface.testing import build_test_state
from imbue.system_interface.testing import find_free_port
from imbue.system_interface.testing import serve_app
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_FOCUS_CHAT = "minds:focus-chat"
_HANDLER_PATH = "/api/focus-chat"


def _relay_client(tmp_path: Path, broadcaster: WebSocketBroadcaster, *rows: str) -> FlaskClient:
    inventory = build_inventory(write_two_app_registry(tmp_path, *rows), broadcaster)
    return shell_application(tmp_path, inventory, broadcaster).test_client()


def _relay(client: FlaskClient, body: dict[str, Any]) -> Any:
    return client.post("/api/embedder-messages", json=body)


def _delivered(app: str, status: int) -> dict[str, object]:
    """A posted message's delivery as the relay answers it: taken, with no page shown."""
    return {
        "app": app,
        "status": status,
        "detail": "",
        "shown": None,
        "has_no_desktop_window": None,
        "window_id": None,
    }


def test_a_message_is_posted_to_every_app_that_registered_its_type_with_the_client_and_the_payload(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    focus_received: list[dict[str, Any]] = []
    other_received: list[dict[str, Any]] = []
    with (
        serve_app(message_handling_app(focus_received, _HANDLER_PATH, 200)) as focus_app,
        serve_app(message_handling_app(other_received, "/api/closed", 200)) as other_app,
    ):
        client = _relay_client(
            tmp_path,
            broadcaster,
            registry_row_toml("buddy", focus_app.http_url, message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]),
            registry_row_toml("pal", other_app.http_url, message_handlers=[("minds:close-active-tab", "/api/closed")]),
        )

        relayed = _relay(client, {"type": _FOCUS_CHAT, "client_id": "c1", "payload": {"chatId": "agent-1"}})

    assert relayed.status_code == 200
    assert relayed.get_json() == {
        "type": _FOCUS_CHAT,
        "deliveries": [_delivered("buddy", 200)],
        "detail": None,
    }
    assert focus_received == [{"type": _FOCUS_CHAT, "client_id": "c1", "chatId": "agent-1"}]
    assert other_received == []


@pytest.mark.parametrize(
    "identity_header", [None, '{"owner": false, "user_id": "user-bob-4471", "email": "bob@example.com"}']
)
def test_a_relayed_message_carries_the_relaying_pages_identity_to_the_app(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, identity_header: str | None
) -> None:
    """The app hears who sent the message, as the page's own request said: a visitor's click is a visitor's, and a
    request that carried no identity (the owner, from inside the workspace) reaches the app with none."""
    received: list[dict[str, Any]] = []
    identities: list[str | None] = []
    with serve_app(message_handling_app(received, _HANDLER_PATH, 200, identities)) as focus_app:
        client = _relay_client(
            tmp_path,
            broadcaster,
            registry_row_toml("buddy", focus_app.http_url, message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]),
        )

        relayed = client.post(
            "/api/embedder-messages",
            json={"type": _FOCUS_CHAT, "client_id": "c1", "payload": {"chatId": "agent-1"}},
            headers={} if identity_header is None else {IDENTITY_HEADER: identity_header},
        )

    assert relayed.status_code == 200
    assert identities == [identity_header]


def test_a_relay_whose_identity_header_does_not_parse_is_a_400_and_posted_nowhere(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(message_handling_app(received, _HANDLER_PATH, 200)) as focus_app:
        client = _relay_client(
            tmp_path,
            broadcaster,
            registry_row_toml("buddy", focus_app.http_url, message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]),
        )

        relayed = client.post(
            "/api/embedder-messages",
            json={"type": _FOCUS_CHAT, "client_id": "c1", "payload": {"chatId": "agent-1"}},
            headers={IDENTITY_HEADER: "not json"},
        )

    assert relayed.status_code == 400
    assert received == []


def test_a_message_no_app_registered_is_refused_and_posted_nowhere(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(message_handling_app(received, _HANDLER_PATH, 200)) as focus_app:
        client = _relay_client(
            tmp_path,
            broadcaster,
            registry_row_toml("buddy", focus_app.http_url, message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]),
        )

        refused = _relay(client, {"type": "minds:close-active-tab", "client_id": "c1", "payload": {}})

    assert refused.status_code == 404
    assert "minds:close-active-tab" in refused.get_json()["detail"]
    assert received == []


def test_an_app_that_refuses_or_cannot_be_reached_is_reported_and_the_others_still_get_the_message(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    taken: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    with (
        serve_app(message_handling_app(taken, _HANDLER_PATH, 204)) as taking_app,
        serve_app(message_handling_app(refused, _HANDLER_PATH, 500)) as refusing_app,
    ):
        client = _relay_client(
            tmp_path,
            broadcaster,
            registry_row_toml(
                "down", f"http://127.0.0.1:{find_free_port()}", message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]
            ),
            registry_row_toml("refusing", refusing_app.http_url, message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]),
            registry_row_toml("taking", taking_app.http_url, message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]),
        )

        relayed = _relay(client, {"type": _FOCUS_CHAT, "client_id": "c1", "payload": {"chatId": "agent-1"}})

    assert relayed.status_code == 502
    assert "down did not take it" in relayed.get_json()["detail"]
    assert "refusing did not take it" in relayed.get_json()["detail"]
    assert "taking" not in relayed.get_json()["detail"]
    deliveries = {delivery["app"]: delivery for delivery in relayed.get_json()["deliveries"]}
    assert set(deliveries) == {"down", "refusing", "taking"}
    assert deliveries["down"]["status"] is None and deliveries["down"]["detail"] != ""
    assert deliveries["refusing"]["status"] == 500
    assert (deliveries["taking"]["status"], deliveries["taking"]["detail"]) == (204, "")
    assert len(taken) == 1 and len(refused) == 1


def test_a_relay_body_the_shell_cannot_forward_is_a_400(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> None:
    client = _relay_client(
        tmp_path,
        broadcaster,
        registry_row_toml("buddy", "http://127.0.0.1:1", message_handlers=[(_FOCUS_CHAT, _HANDLER_PATH)]),
    )
    for body, fragment in (
        ({"type": "focus-chat", "client_id": "c1", "payload": {}}, "message type"),
        ({"type": _FOCUS_CHAT, "client_id": "not a client", "payload": {}}, "client id"),
        ({"type": _FOCUS_CHAT, "client_id": "c1", "payload": {"client_id": "c2"}}, "client_id"),
        ({"type": _FOCUS_CHAT, "client_id": "c1", "payload": {"type": "minds:other"}}, "type"),
    ):
        answer = _relay(client, body)
        assert answer.status_code == 400, body
        assert fragment in answer.get_json()["detail"], body


_OPEN_FILE = "open:file"
_VIEWER_ROW_NAME = "viewer"
_VIEWER_SHOW = "{path}?view"
_VIEWER_SHOWING = ("{path}", "{path}/", "{path}/?view")
_CLIENT_ID = "c-show-5f2a"


def _viewer_row(is_reloaded_when_raised: bool) -> str:
    return registry_row_toml(
        _VIEWER_ROW_NAME,
        "http://127.0.0.1:1",
        shown_message_handlers=[(_OPEN_FILE, _VIEWER_SHOW, _VIEWER_SHOWING)],
        reloaded_when_raised_types=[_OPEN_FILE] if is_reloaded_when_raised else [],
    )


def _arrived_client(tmp_path: Path, broadcaster: WebSocketBroadcaster, *rows: str) -> FlaskClient:
    """A relay client over ``rows`` whose client ``_CLIENT_ID`` has arrived, so the shell knows its desktop."""
    client = _relay_client(tmp_path, broadcaster, *rows)
    assert client.post(f"/api/browsers/{_CLIENT_ID}/arrive").status_code == 200
    return client


def _viewer_windows(client: FlaskClient) -> list[dict[str, Any]]:
    (desktop,) = client.get("/api/desktops").get_json()["desktops"]
    return [window for window in desktop["windows"] if window["app"] == _VIEWER_ROW_NAME]


def test_a_show_handler_opens_the_page_it_builds_from_the_message_and_raises_it_the_second_time(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    client = _arrived_client(tmp_path, broadcaster, _viewer_row(is_reloaded_when_raised=False))
    body = {"type": _OPEN_FILE, "client_id": _CLIENT_ID, "payload": {"path": "/home/user/my notes/a?b#c é.md"}}

    first = _relay(client, {**body, "sender": "chat"})
    second = _relay(client, body)

    page = "/home/user/my%20notes/a%3Fb%23c%20%C3%A9.md?view"
    (window,) = _viewer_windows(client)
    assert window["path"] == page
    assert first.status_code == 200
    assert first.get_json() == {
        "type": _OPEN_FILE,
        "deliveries": [
            {
                "app": _VIEWER_ROW_NAME,
                "status": 200,
                "detail": "",
                "shown": "opened",
                "has_no_desktop_window": False,
                "window_id": window["id"],
            }
        ],
        "detail": None,
    }
    assert second.get_json()["deliveries"][0]["shown"] == "raised"
    assert second.get_json()["deliveries"][0]["window_id"] == window["id"]


def _refreshes(page_queue: "queue.Queue[str | None]") -> list[tuple[Any, Any]]:
    """The ``refresh`` layout ops a page received since the last read, as ``(args, target_client_id)``."""
    return [
        (message["args"], message["target_client_id"])
        for message in drain_messages(page_queue)
        if message["type"] == "layout_op" and message["op"] == "refresh"
    ]


@pytest.mark.parametrize("is_reloaded_when_raised", [True, False])
def test_a_show_handler_refreshes_the_window_it_raises_only_when_it_reloads_when_raised_and_never_one_it_opens(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, is_reloaded_when_raised: bool
) -> None:
    client = _arrived_client(tmp_path, broadcaster, _viewer_row(is_reloaded_when_raised=is_reloaded_when_raised))
    page_queue = broadcaster.register()
    broadcaster.set_client_info(page_queue, _CLIENT_ID, "home")
    body = {"type": _OPEN_FILE, "client_id": _CLIENT_ID, "payload": {"path": "/data/ad.png"}}

    opened = _relay(client, body)
    refreshed_on_open = _refreshes(page_queue)
    raised = _relay(client, body)

    (window,) = _viewer_windows(client)
    assert opened.get_json()["deliveries"][0]["shown"] == "opened"
    assert raised.get_json()["deliveries"][0]["shown"] == "raised"
    assert refreshed_on_open == []
    assert _refreshes(page_queue) == ([({"window": window["id"]}, _CLIENT_ID)] if is_reloaded_when_raised else [])


def test_a_files_link_reloads_the_file_window_it_raises_and_only_raises_a_folder_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """Files' own ``open:file`` handler: a link reloads the window it raises at a file's view page (the handler's
    ``show`` page) and only raises a folder window (at one of its ``showing`` pages)."""
    registry = write_registry(tmp_path / "apps.toml", files_registry_row(TEST_FILES_URL))
    client = shell_application(tmp_path, build_inventory(registry, broadcaster), broadcaster).test_client()
    assert client.post(f"/api/browsers/{_CLIENT_ID}/arrive").status_code == 200
    page_queue = broadcaster.register()
    broadcaster.set_client_info(page_queue, _CLIENT_ID, "home")
    opened_folder = client.post(
        "/api/desktops/home/windows",
        json={"app": "files", "path": "/data/x-ad/", "client_id": _CLIENT_ID, "if_present": "new"},
    )
    assert opened_folder.status_code == 201

    relayed = [
        _relay(client, {"type": _OPEN_FILE, "client_id": _CLIENT_ID, "payload": {"path": path}})
        for path in ("/data/x-ad/ad.png", "/data/x-ad/ad.png", "/data/x-ad")
    ]

    (desktop,) = client.get("/api/desktops").get_json()["desktops"]
    window_ids = {window["path"]: window["id"] for window in desktop["windows"] if window["app"] == "files"}
    assert [answer.get_json()["deliveries"][0]["shown"] for answer in relayed] == ["opened", "raised", "raised"]
    assert set(window_ids) == {"/data/x-ad/", "/data/x-ad/ad.png?view"}
    assert _refreshes(page_queue) == [({"window": window_ids["/data/x-ad/ad.png?view"]}, _CLIENT_ID)]


def test_a_show_for_a_client_with_only_pop_outs_open_says_the_page_waits_for_a_desktop_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A link clicked in a pop-out after the main window closed: the page is put on the client's desktop, which no
    window shows, and the delivery says so, so the pop-out's page can tell the user."""
    client = _arrived_client(tmp_path, broadcaster, _viewer_row(is_reloaded_when_raised=False))
    broadcaster.set_pop_out_info(broadcaster.register(), _CLIENT_ID)

    alone = _relay(client, {"type": _OPEN_FILE, "client_id": _CLIENT_ID, "payload": {"path": "/x.md"}})
    broadcaster.set_client_info(broadcaster.register(), _CLIENT_ID, "home")
    with_desktop = _relay(client, {"type": _OPEN_FILE, "client_id": _CLIENT_ID, "payload": {"path": "/y.md"}})

    assert alone.status_code == 200
    assert alone.get_json()["deliveries"][0]["has_no_desktop_window"] is True
    assert with_desktop.get_json()["deliveries"][0]["has_no_desktop_window"] is False


def test_a_window_on_a_showing_page_counts_as_already_showing_the_message(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    client = _arrived_client(tmp_path, broadcaster, _viewer_row(is_reloaded_when_raised=False))
    opened = client.post(
        "/api/desktops/home/windows",
        json={"app": _VIEWER_ROW_NAME, "path": "/data/q4/", "client_id": _CLIENT_ID, "if_present": "new"},
    )
    assert opened.status_code == 201

    relayed = _relay(client, {"type": _OPEN_FILE, "client_id": _CLIENT_ID, "payload": {"path": "/data/q4"}})

    assert relayed.get_json()["deliveries"][0]["shown"] == "raised"
    assert [window["path"] for window in _viewer_windows(client)] == ["/data/q4/"]


def test_a_payload_that_cannot_fill_a_show_handler_is_that_handlers_refusal_and_a_path_handler_still_gets_it(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    received: list[dict[str, Any]] = []
    with serve_app(message_handling_app(received, "/api/files-opened", 200)) as logging_app:
        client = _arrived_client(
            tmp_path,
            broadcaster,
            _viewer_row(is_reloaded_when_raised=False),
            registry_row_toml("logger", logging_app.http_url, message_handlers=[(_OPEN_FILE, "/api/files-opened")]),
        )

        relayed = _relay(client, {"type": _OPEN_FILE, "client_id": _CLIENT_ID, "payload": {"file": "/x.md"}})

    assert relayed.status_code == 502
    deliveries = {delivery["app"]: delivery for delivery in relayed.get_json()["deliveries"]}
    assert deliveries["logger"] == _delivered("logger", 200)
    assert deliveries[_VIEWER_ROW_NAME]["status"] is None
    assert "'path' field is missing" in deliveries[_VIEWER_ROW_NAME]["detail"]
    assert f"{_VIEWER_ROW_NAME} did not take it" in relayed.get_json()["detail"]
    assert received == [{"type": _OPEN_FILE, "client_id": _CLIENT_ID, "file": "/x.md"}]
    assert _viewer_windows(client) == []


def test_a_show_for_a_client_the_shell_does_not_know_is_reported_as_the_apps_failed_delivery(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    client = _relay_client(tmp_path, broadcaster, _viewer_row(is_reloaded_when_raised=False))

    relayed = _relay(client, {"type": _OPEN_FILE, "client_id": "c-never-arrived", "payload": {"path": "/x.md"}})

    assert relayed.status_code == 502
    (delivery,) = relayed.get_json()["deliveries"]
    assert delivery["status"] is None and "c-never-arrived" in delivery["detail"]


def test_a_sender_that_is_not_an_app_name_is_a_400(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> None:
    client = _relay_client(tmp_path, broadcaster, _viewer_row(is_reloaded_when_raised=False))

    answer = _relay(client, {"type": _OPEN_FILE, "client_id": "c1", "payload": {"path": "/x"}, "sender": "Not An App"})

    assert answer.status_code == 400


def test_an_app_that_refuses_with_a_json_detail_is_reported_in_its_own_words(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    refusing = Flask("refusing")
    refusing.add_url_rule(
        "/api/open-url",
        view_func=lambda: (jsonify({"detail": "Chromium is not installed yet"}), 503),
        methods=["POST"],
    )
    with serve_app(refusing) as refusing_app:
        client = _relay_client(
            tmp_path,
            broadcaster,
            registry_row_toml("browser", refusing_app.http_url, message_handlers=[("open:url", "/api/open-url")]),
        )

        relayed = _relay(client, {"type": "open:url", "client_id": "c1", "payload": {"url": "http://localhost:3000/"}})

    assert relayed.status_code == 502
    assert relayed.get_json()["deliveries"] == [
        {
            "app": "browser",
            "status": 503,
            "detail": "Chromium is not installed yet",
            "shown": None,
            "has_no_desktop_window": None,
            "window_id": None,
        }
    ]
    assert relayed.get_json()["detail"] == "browser did not take it: Chromium is not installed yet"


_SHOW_CHECKLIST = "onboarding:show-checklist"
_CHECKLIST_ROW_NAME = "items"


def _shell_over_a_stopped_checklist_app(
    tmp_path: Path,
    broadcaster: WebSocketBroadcaster,
    fake_supervisor: FakeSupervisorServer,
    port: int,
    is_lifecycle_enabled: bool,
) -> Flask:
    """A shell whose one app shows its page for the checklist's message and is a stoppable program that
    supervisord says is stopped, registered on ``port``; ``_CLIENT_ID`` has arrived. ``is_lifecycle_enabled`` is
    whether the shell owns the live workspace's apps, and so may start one."""
    fake_supervisor.statename_by_program[_CHECKLIST_ROW_NAME] = "STOPPED"
    registry_path = write_registry(
        tmp_path / "apps.toml",
        registry_row_toml(
            _CHECKLIST_ROW_NAME,
            f"http://127.0.0.1:{port}",
            program=_CHECKLIST_ROW_NAME,
            shown_message_handlers=[(_SHOW_CHECKLIST, "/", ())],
        ),
    )
    state = build_test_state(
        broadcaster=broadcaster,
        shell_state_directory=tmp_path / "state",
        inventory=build_inventory(registry_path, broadcaster, prober=probe_all_app_liveness),
        repo_root=tmp_path / "repo",
        static_directory=tmp_path / "static",
        is_lifecycle_enabled=is_lifecycle_enabled,
    )
    application = create_application(state)
    assert application.test_client().post(f"/api/browsers/{_CLIENT_ID}/arrive").status_code == 200
    return application


def _checklist_windows(client: FlaskClient) -> list[dict[str, Any]]:
    (desktop,) = client.get("/api/desktops").get_json()["desktops"]
    return [window for window in desktop["windows"] if window["app"] == _CHECKLIST_ROW_NAME]


def _show_checklist_body(is_app_started_first: bool) -> dict[str, Any]:
    return {
        "type": _SHOW_CHECKLIST,
        "client_id": _CLIENT_ID,
        "payload": {},
        "sender": "system_interface",
        "is_app_started_first": is_app_started_first,
    }


def test_a_relay_that_asks_for_it_starts_a_stopped_app_and_shows_its_page_only_once_the_app_answers(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, fake_supervisor: FakeSupervisorServer, closed_port: int
) -> None:
    """The window of a page nobody asked for by hand never opens on the loading page a stopped app's parked port
    answers with: the app is started, and the window opens once the app's port accepts a connection."""
    application = _shell_over_a_stopped_checklist_app(
        tmp_path, broadcaster, fake_supervisor, closed_port, is_lifecycle_enabled=True
    )
    client = application.test_client()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    with ThreadPoolExecutor(max_workers=1) as executor:
        relaying = executor.submit(_relay, application.test_client(), _show_checklist_body(is_app_started_first=True))
        try:
            wait_for(
                lambda: fake_supervisor.statename_by_program[_CHECKLIST_ROW_NAME] == "RUNNING",
                timeout=5.0,
                poll_interval=0.02,
                error_message="the relay did not start the stopped app",
            )
            windows_before_the_app_answers = _checklist_windows(client)
            listener.bind(("127.0.0.1", closed_port))
            listener.listen(1)
            answer = relaying.result(timeout=10.0)
        finally:
            listener.close()

    assert windows_before_the_app_answers == []
    (window,) = _checklist_windows(client)
    assert answer.status_code == 200
    assert answer.get_json()["deliveries"] == [
        {
            "app": _CHECKLIST_ROW_NAME,
            "status": 200,
            "detail": "",
            "shown": "opened",
            "has_no_desktop_window": False,
            "window_id": window["id"],
        }
    ]


@pytest.mark.parametrize(
    ("is_app_started_first", "is_lifecycle_enabled"),
    [
        pytest.param(False, True, id="a-relay-that-does-not-ask"),
        pytest.param(True, False, id="a-shell-that-does-not-own-the-live-apps"),
    ],
)
def test_a_stopped_apps_page_is_shown_at_once_and_the_app_left_stopped_unless_the_relay_asks_a_shell_that_owns_it(
    tmp_path: Path,
    broadcaster: WebSocketBroadcaster,
    fake_supervisor: FakeSupervisorServer,
    closed_port: int,
    is_app_started_first: bool,
    is_lifecycle_enabled: bool,
) -> None:
    """A message a click sent (a link to a file, say) keeps its answer at once: the window opens, and the window's
    own request is what starts the app."""
    application = _shell_over_a_stopped_checklist_app(
        tmp_path, broadcaster, fake_supervisor, closed_port, is_lifecycle_enabled=is_lifecycle_enabled
    )
    client = application.test_client()

    answer = _relay(client, _show_checklist_body(is_app_started_first=is_app_started_first))

    assert answer.status_code == 200
    assert answer.get_json()["deliveries"][0]["shown"] == "opened"
    assert len(_checklist_windows(client)) == 1
    assert fake_supervisor.statename_by_program[_CHECKLIST_ROW_NAME] == "STOPPED"


def test_a_page_whose_stopped_app_cannot_be_brought_up_is_shown_all_the_same(
    tmp_path: Path,
    broadcaster: WebSocketBroadcaster,
    fake_supervisor: FakeSupervisorServer,
    closed_port: int,
    loguru_records: list[str],
) -> None:
    """The page is offered once, so a window on the loading (or could-not-start) page beats no window: here the
    app's wake budget is spent, so the shell does not start it and has nothing to wait for."""
    application = _shell_over_a_stopped_checklist_app(
        tmp_path, broadcaster, fake_supervisor, closed_port, is_lifecycle_enabled=True
    )
    client = application.test_client()
    for _ in range(WAKE_BUDGET_COUNT):
        assert client.post(f"/api/apps/{_CHECKLIST_ROW_NAME}/start").status_code == 200
        assert client.post(f"/api/apps/{_CHECKLIST_ROW_NAME}/stop").status_code == 200

    answer = _relay(client, _show_checklist_body(is_app_started_first=True))

    assert answer.status_code == 200
    assert answer.get_json()["deliveries"][0]["shown"] == "opened"
    assert len(_checklist_windows(client)) == 1
    assert fake_supervisor.statename_by_program[_CHECKLIST_ROW_NAME] == "STOPPED"
    assert [record for record in loguru_records if "Gave up waiting for items" in record] != []

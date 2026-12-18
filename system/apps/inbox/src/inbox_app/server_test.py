import errno
import json
import threading
import tomllib
from datetime import timedelta
from pathlib import Path
from typing import Final

import pytest
from flask import Flask
from flask.testing import FlaskClient
from werkzeug.serving import BaseWSGIServer
from werkzeug.serving import make_server

from imbue.app_sdk.app_testing import OWNER_IDENTITY_HEADERS
from imbue.app_sdk.app_testing import assert_api_schema_describes_app
from imbue.app_sdk.app_testing import assert_request_guard_refuses_unknown_provenance
from imbue.app_sdk.identity import IDENTITY_HEADER
from inbox_app.contract_cases import CallIdentity
from inbox_app.contract_cases import IDENTITY_HEADER_VALUE_BY_IDENTITY
from inbox_app.server import DATA_DIR_ENV_VAR
from inbox_app.server import DEFAULT_DATA_DIR
from inbox_app.server import HOST_ENV_VAR
from inbox_app.server import InboxSweeper
from inbox_app.server import PORT_ENV_VAR
from inbox_app.server import bind_then_start_sweeping
from inbox_app.server import create_app
from inbox_app.store import InboxStorageError
from inbox_app.store import InboxStore
from inbox_app.testing import MovableClock
from inbox_app.testing import RecordingFileWriter

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "app.toml"
ENTRIES_PATH = "/api/notifications/v1/entries"
CHAT_READS_PATH = "/api/notifications/v1/chat-reads"
VIEWS_PATH = "/api/notifications/v1/views"
DISMISS_PATH = "/api/notifications/v1/dismiss"
DISMISS_ALL_PATH = "/api/notifications/v1/dismiss-all"


class _AnyText:
    """Equal to any non-empty string: a refusal's detail, whose words are not the contract."""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, str) and other != ""


ANY_TEXT: Final = _AnyText()


def _add_body(notification_id: str = "msg-1") -> dict[str, object]:
    return {
        "notification_id": notification_id,
        "chat_id": "chat-1",
        "title": "Build finished",
        "message": "The release build passed.",
        "destination": {"app": "chat", "chat_id": "chat-1"},
        "sent_at": "2026-12-17T09:00:00Z",
        "is_watched": False,
    }


def test_an_add_from_inside_the_workspace_is_stored(client: FlaskClient) -> None:
    response = client.post(ENTRIES_PATH, json=_add_body())

    assert response.status_code == 200, response.data
    assert response.get_json() == {"is_new": True, "is_viewed": False}


@pytest.mark.parametrize("content_type", [None, "text/plain"])
def test_an_add_is_read_as_json_whatever_content_type_it_names(client: FlaskClient, content_type: str | None) -> None:
    # A sender's script or curl may post JSON without naming it as JSON.
    response = client.post(ENTRIES_PATH, data=json.dumps(_add_body()), content_type=content_type)

    assert response.status_code == 200, response.data
    assert response.get_json() == {"is_new": True, "is_viewed": False}


def test_an_add_through_a_proxy_is_refused_even_for_the_owner(client: FlaskClient) -> None:
    response = client.post(ENTRIES_PATH, json=_add_body(), headers=OWNER_IDENTITY_HEADERS)

    assert response.status_code == 403, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "IN_WORKSPACE_ONLY"}
    assert client.get(ENTRIES_PATH).get_json()["entries"] == []


def _headers(identity: CallIdentity) -> dict[str, str]:
    header_value = IDENTITY_HEADER_VALUE_BY_IDENTITY[identity]
    return {} if header_value is None else {IDENTITY_HEADER: header_value}


@pytest.mark.parametrize("identity", [CallIdentity.OWNER, CallIdentity.NONE])
def test_the_owner_lists_through_a_proxy_and_from_inside(client: FlaskClient, identity: CallIdentity) -> None:
    client.post(ENTRIES_PATH, json=_add_body())

    response = client.get(ENTRIES_PATH, headers=_headers(identity))

    assert response.status_code == 200, response.data
    assert [entry["notification_id"] for entry in response.get_json()["entries"]] == ["msg-1"]


@pytest.mark.parametrize("identity", [CallIdentity.VISITOR, CallIdentity.VISITING_AGENT])
def test_a_visitor_and_a_visiting_agent_may_not_list(client: FlaskClient, identity: CallIdentity) -> None:
    client.post(ENTRIES_PATH, json=_add_body())

    response = client.get(ENTRIES_PATH, headers=_headers(identity))

    assert response.status_code == 403, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "OWNER_ONLY"}


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ({"notification_id": ".starts-with-a-dot"}, 400, "INVALID_REQUEST"),
        ({"sent_at": "2026-12-17T09:00:00"}, 400, "INVALID_REQUEST"),
        ({"message": ""}, 400, "INVALID_REQUEST"),
        ({"is_watched": "no"}, 400, "INVALID_REQUEST"),
        ({"title": "t" * 201}, 422, "OVER_LIMIT"),
        ({"message": "m" * 2001}, 422, "OVER_LIMIT"),
        ({"destination": {f"key-{index}": "v" for index in range(11)}}, 422, "OVER_LIMIT"),
    ],
)
def test_an_add_breaking_the_contract_is_refused_under_its_code(
    client: FlaskClient, change: dict[str, object], status: int, code: str
) -> None:
    response = client.post(ENTRIES_PATH, json={**_add_body(), **change})

    assert response.status_code == status, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": code}
    assert client.get(ENTRIES_PATH).get_json()["entries"] == []


def test_an_add_missing_a_member_is_refused(client: FlaskClient) -> None:
    body = _add_body()
    del body["chat_id"]

    response = client.post(ENTRIES_PATH, json=body)

    assert response.status_code == 400, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "INVALID_REQUEST"}


def test_an_add_over_the_daily_cap_is_refused_with_the_cap(client: FlaskClient, inbox_directory: Path) -> None:
    inbox_directory.mkdir()
    (inbox_directory / "settings.toml").write_text("daily_add_cap = 1\n")
    assert client.post(ENTRIES_PATH, json=_add_body("msg-1")).status_code == 200

    response = client.post(ENTRIES_PATH, json=_add_body("msg-2"))

    assert response.status_code == 429, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "CAP_REACHED", "limit": 1}
    # A repeated id is recognised before the cap.
    assert client.post(ENTRIES_PATH, json=_add_body("msg-1")).get_json() == {"is_new": False, "is_viewed": False}


@pytest.mark.parametrize("body", [b"{not json", b"[]", b'"a string"', b"null", b""])
def test_a_body_that_is_not_one_json_object_is_refused(client: FlaskClient, body: bytes) -> None:
    response = client.post(ENTRIES_PATH, data=body, content_type="application/json")

    assert response.status_code == 400, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "INVALID_REQUEST"}


def _add_body_of_bytes(size: int) -> bytes:
    """A valid add, padded to ``size`` bytes with a member the app does not know."""
    body = json.dumps({**_add_body(), "padding": ""}).encode()
    padded = body[:-2] + b"x" * (size - len(body)) + body[-2:]
    assert len(padded) == size
    return padded


def test_a_body_of_exactly_256_kib_is_not_refused_as_too_large(client: FlaskClient) -> None:
    # 256 KiB is 262,144 bytes, the most a body may hold.
    response = client.post(ENTRIES_PATH, data=_add_body_of_bytes(262_144), content_type="application/json")

    assert response.status_code != 413, response.data


def test_a_body_over_256_kib_is_refused_as_too_large(client: FlaskClient) -> None:
    # One byte over 256 KiB, whatever it holds.
    response = client.post(ENTRIES_PATH, data=_add_body_of_bytes(262_145), content_type="application/json")

    assert response.status_code == 413, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "TOO_LARGE"}
    assert client.get(ENTRIES_PATH).get_json()["entries"] == []


def test_the_largest_entry_fits_however_it_is_escaped(client: FlaskClient) -> None:
    # Every size at its limit, in emoji, which json.dumps by default writes as two \u escapes (12 bytes) each.
    emoji = "\U0001f600"
    body = {
        **_add_body(f"m{'x' * 127}"),
        "chat_id": f"c{'x' * 127}",
        "title": emoji * 200,
        "message": emoji * 2000,
        "destination": {f"{index}{emoji * 99}": emoji * 1000 for index in range(10)},
    }
    encoded = json.dumps(body).encode()
    assert len(encoded) > 150_000

    response = client.post(ENTRIES_PATH, data=encoded, content_type="application/json")

    assert response.status_code == 200, response.data
    assert response.get_json() == {"is_new": True, "is_viewed": False}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/notifications/v2/entries"),
        ("POST", "/api/notifications/v2/entries"),
        ("POST", "/api/notifications/v1/other"),
        ("GET", "/api/notifications/v1"),
        ("GET", "/api/notifications/"),
        # An operation the version serves on another method is no operation of it either.
        ("GET", "/api/notifications/v1/chat-reads"),
        ("DELETE", "/api/notifications/v1/entries"),
    ],
)
def test_a_version_or_operation_not_served_answers_a_json_404(client: FlaskClient, method: str, path: str) -> None:
    response = client.open(path, method=method, json={})

    assert response.status_code == 404, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "NOT_FOUND"}


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=x", "after=nope"])
def test_a_listing_query_out_of_the_contract_is_refused(client: FlaskClient, query: str) -> None:
    response = client.get(f"{ENTRIES_PATH}?{query}")

    assert response.status_code == 400, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "INVALID_REQUEST"}


def test_a_chat_read_views_what_was_sent_at_or_before_the_look(client: FlaskClient) -> None:
    client.post(ENTRIES_PATH, json={**_add_body("msg-1"), "sent_at": "2026-12-17T09:00:00Z"})
    client.post(ENTRIES_PATH, json={**_add_body("msg-2"), "sent_at": "2026-12-17T09:30:00Z"})

    response = client.post(CHAT_READS_PATH, json={"chat_id": "chat-1", "looked_at": "2026-12-17T09:00:00+00:00"})

    assert response.status_code == 200, response.data
    assert response.get_json() == {"viewed_count": 1}
    viewed_at_by_id = {
        entry["notification_id"]: entry["viewed_at"] for entry in client.get(ENTRIES_PATH).get_json()["entries"]
    }
    assert viewed_at_by_id == {"msg-1": "2026-12-17T10:00:00.000000Z", "msg-2": None}


def test_a_view_before_the_add_stores_the_entry_viewed(client: FlaskClient) -> None:
    response = client.post(VIEWS_PATH, json={"notification_id": "msg-1"})

    assert response.status_code == 200, response.data
    assert response.get_json() == {"viewed_count": 0}
    assert client.post(ENTRIES_PATH, json=_add_body("msg-1")).get_json() == {"is_new": True, "is_viewed": True}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (CHAT_READS_PATH, {"chat_id": "", "looked_at": "2026-12-17T09:00:00Z"}),
        (CHAT_READS_PATH, {"chat_id": "chat-1", "looked_at": "2026-12-17T09:00:00"}),
        (VIEWS_PATH, {"notification_id": ".x"}),
        (VIEWS_PATH, {}),
        (VIEWS_PATH, []),
    ],
)
def test_a_report_breaking_the_contract_is_refused(client: FlaskClient, path: str, body: object) -> None:
    response = client.post(path, json=body)

    assert response.status_code == 400, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "INVALID_REQUEST"}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (CHAT_READS_PATH, {"chat_id": "chat-1", "looked_at": "2026-12-17T09:00:00Z"}),
        (VIEWS_PATH, {"notification_id": "msg-1"}),
    ],
)
def test_a_report_through_a_proxy_is_refused(client: FlaskClient, path: str, body: object) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))

    response = client.post(path, json=body, headers=OWNER_IDENTITY_HEADERS)

    assert response.status_code == 403, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "IN_WORKSPACE_ONLY"}
    assert client.get(ENTRIES_PATH).get_json()["entries"][0]["viewed_at"] is None


def test_the_owner_dismisses_by_id_ignoring_members_it_does_not_know(client: FlaskClient) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))

    response = client.post(
        DISMISS_PATH,
        json={"notification_ids": ["msg-1", "request-7", "msg-1"], "from_a_later_revision": True},
        headers=OWNER_IDENTITY_HEADERS,
    )

    assert response.status_code == 200, response.data
    assert response.get_json() == {"viewed_count": 1, "dismissed_count": 1}
    listing = client.get(ENTRIES_PATH).get_json()
    assert listing["entries"][0]["viewed_at"] == "2026-12-17T10:00:00.000000Z"
    assert listing["dismissals"] == [{"notification_id": "request-7", "dismissed_at": "2026-12-17T10:00:00.000000Z"}]


@pytest.mark.parametrize(
    "body",
    [{"notification_ids": []}, {"notification_ids": [f"m-{index}" for index in range(201)]}, {}],
)
def test_a_dismissal_naming_no_ids_or_too_many_is_refused(client: FlaskClient, body: object) -> None:
    response = client.post(DISMISS_PATH, json=body)

    assert response.status_code == 400, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "INVALID_REQUEST"}


def test_one_bad_id_refuses_the_whole_dismissal(client: FlaskClient) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))

    response = client.post(DISMISS_PATH, json={"notification_ids": ["msg-1", ".bad"]})

    assert response.status_code == 400, response.data
    assert client.get(ENTRIES_PATH).get_json()["entries"][0]["viewed_at"] is None


def test_dismiss_all_views_only_what_the_listing_named(client: FlaskClient) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))
    listed_through = client.get(ENTRIES_PATH).get_json()["next_cursor"]
    client.post(ENTRIES_PATH, json=_add_body("msg-2"))

    response = client.post(
        DISMISS_ALL_PATH, json={"listed_through": listed_through, "unknown": 1}, headers=OWNER_IDENTITY_HEADERS
    )

    assert response.status_code == 200, response.data
    assert response.get_json() == {"viewed_count": 1, "is_reset": False}
    viewed_at_by_id = {
        entry["notification_id"]: entry["viewed_at"] for entry in client.get(ENTRIES_PATH).get_json()["entries"]
    }
    assert viewed_at_by_id == {"msg-1": "2026-12-17T10:00:00.000000Z", "msg-2": None}


@pytest.mark.parametrize("body", [{"listed_through": "nope"}, {"listed_through": 3}, {}])
def test_dismiss_all_through_a_cursor_this_app_did_not_write_is_refused(client: FlaskClient, body: object) -> None:
    response = client.post(DISMISS_ALL_PATH, json=body)

    assert response.status_code == 400, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "INVALID_REQUEST"}


@pytest.mark.parametrize(
    ("path", "body"),
    [(DISMISS_PATH, {"notification_ids": ["msg-1"]}), (DISMISS_ALL_PATH, {"listed_through": ""})],
)
@pytest.mark.parametrize("identity", [CallIdentity.VISITOR, CallIdentity.VISITING_AGENT])
def test_a_visitor_and_a_visiting_agent_may_not_dismiss(
    client: FlaskClient, path: str, body: object, identity: CallIdentity
) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))

    response = client.post(path, json=body, headers=_headers(identity))

    assert response.status_code == 403, response.data
    assert response.get_json() == {"detail": ANY_TEXT, "code": "OWNER_ONLY"}
    assert client.get(ENTRIES_PATH).get_json()["entries"][0]["viewed_at"] is None


def test_a_write_that_fails_answers_storage_failed_and_sending_again_finishes(
    recording_client: FlaskClient, file_writer: RecordingFileWriter
) -> None:
    file_writer.writes_before_failure = 0

    failed = recording_client.post(ENTRIES_PATH, json=_add_body("msg-1"))

    assert failed.status_code == 500, failed.data
    assert failed.get_json() == {"detail": ANY_TEXT, "code": "STORAGE_FAILED"}
    assert recording_client.post(ENTRIES_PATH, json=_add_body("msg-1")).get_json() == {
        "is_new": True,
        "is_viewed": False,
    }


def test_a_listing_never_writes_even_past_retention(
    recording_client: FlaskClient, file_writer: RecordingFileWriter, clock: MovableClock
) -> None:
    recording_client.post(ENTRIES_PATH, json=_add_body("msg-1"))
    written_before = list(file_writer.written_paths)
    clock.advance(timedelta(days=31))

    listing = recording_client.get(ENTRIES_PATH).get_json()

    assert [entry["notification_id"] for entry in listing["entries"]] == ["msg-1"]
    assert file_writer.written_paths == written_before


def test_health_reports_whether_the_sweeper_is_alive(store: InboxStore) -> None:
    sweeper = InboxSweeper(sweep=store.sweep, interval_seconds=3600)
    health_client = create_app(store, sweeper).test_client()
    assert health_client.get("/api/health").get_json() == {"status": "ok", "sweeper_alive": False}

    sweeper.start()
    try:
        assert health_client.get("/api/health").get_json() == {"status": "ok", "sweeper_alive": True}
    finally:
        sweeper.stop()

    assert health_client.get("/api/health").get_json() == {"status": "ok", "sweeper_alive": False}


class _SweepBugError(Exception):
    """A fault in a sweep that is not a failed write, which the sweeper does not survive."""


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_sweeper_stopped_by_an_unexpected_error_says_so_and_reports_itself_dead(
    store: InboxStore, log_lines: list[str]
) -> None:
    def sweep() -> None:
        raise _SweepBugError("a fault in the sweep")

    sweeper = InboxSweeper(sweep=sweep, interval_seconds=3600)
    health_client = create_app(store, sweeper).test_client()
    sweeper.start()
    pause = threading.Event()
    for _ in range(500):
        if not sweeper.is_alive:
            break
        pause.wait(0.01)

    assert health_client.get("/api/health").get_json() == {"status": "ok", "sweeper_alive": False}
    assert any(line.startswith("ERROR") and "sweeper" in line for line in log_lines)
    sweeper.stop()


def test_a_stopped_sweeper_logs_no_error(store: InboxStore, log_lines: list[str]) -> None:
    sweeper = InboxSweeper(sweep=store.sweep, interval_seconds=3600)
    sweeper.start()
    sweeper.stop()

    assert not any(line.startswith("ERROR") for line in log_lines)


def test_an_app_that_cannot_bind_its_port_never_sweeps(
    client: FlaskClient, store: InboxStore, clock: MovableClock
) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))
    clock.advance(timedelta(days=31))
    sweeper = InboxSweeper(sweep=store.sweep, interval_seconds=3600)

    def bind_a_port_taken(app: Flask) -> BaseWSGIServer:
        raise OSError(errno.EADDRINUSE, "Address already in use")

    with pytest.raises(OSError):
        bind_then_start_sweeping(create_app(store, sweeper), sweeper, bind_a_port_taken)
    sweeper.stop()

    # The expired entry is still there: a second copy of the app that could not bind left the data alone.
    assert [entry["notification_id"] for entry in client.get(ENTRIES_PATH).get_json()["entries"]] == ["msg-1"]


def test_an_app_that_binds_its_port_then_sweeps(client: FlaskClient, store: InboxStore, clock: MovableClock) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))
    clock.advance(timedelta(days=31))
    sweeper = InboxSweeper(sweep=store.sweep, interval_seconds=3600)

    server = bind_then_start_sweeping(
        create_app(store, sweeper), sweeper, lambda app: make_server("127.0.0.1", 0, app, threaded=True)
    )
    try:
        assert sweeper.is_alive
    finally:
        sweeper.stop()
        server.server_close()

    assert client.get(ENTRIES_PATH).get_json()["removals"] == ["msg-1"]


def test_the_sweeper_sweeps_once_as_it_starts(client: FlaskClient, store: InboxStore, clock: MovableClock) -> None:
    client.post(ENTRIES_PATH, json=_add_body("msg-1"))
    clock.advance(timedelta(days=31))
    sweeper = InboxSweeper(sweep=store.sweep, interval_seconds=3600)

    sweeper.start()
    # Stopping waits for the thread, which sweeps before it first waits.
    sweeper.stop()

    listing = client.get(ENTRIES_PATH).get_json()
    assert listing["entries"] == []
    assert listing["removals"] == ["msg-1"]


def test_the_sweeper_sweeps_again_every_interval() -> None:
    sweeps: list[int] = []
    third_sweep = threading.Event()

    def sweep() -> None:
        sweeps.append(1)
        if len(sweeps) == 3:
            third_sweep.set()

    sweeper = InboxSweeper(sweep=sweep, interval_seconds=0.01)
    sweeper.start()
    try:
        assert third_sweep.wait(timeout=5)
    finally:
        sweeper.stop()


def test_a_sweep_that_fails_to_write_is_tried_again_at_the_next_interval() -> None:
    second_sweep = threading.Event()
    sweeps: list[int] = []

    def sweep() -> None:
        sweeps.append(1)
        if len(sweeps) == 1:
            raise InboxStorageError("cannot write the inbox's files (Permission denied)")
        second_sweep.set()

    sweeper = InboxSweeper(sweep=sweep, interval_seconds=0.01)
    sweeper.start()
    try:
        assert second_sweep.wait(timeout=5)
    finally:
        sweeper.stop()


def test_a_refusal_is_logged_by_its_code_and_never_its_detail(client: FlaskClient, log_lines: list[str]) -> None:
    response = client.post(ENTRIES_PATH, json={**_add_body(), "is_watched": "SECRET-VALUE"})
    detail = response.get_json()["detail"]

    assert any("INVALID_REQUEST" in line for line in log_lines)
    assert not any(detail in line for line in log_lines)
    assert not any("SECRET-VALUE" in line for line in log_lines)


def test_no_route_logs_a_title_message_or_destination(client: FlaskClient, log_lines: list[str]) -> None:
    body = {
        **_add_body("msg-1"),
        "title": "SECRET-TITLE",
        "message": "SECRET-MESSAGE",
        "destination": {"SECRET-KEY": "SECRET-VALUE"},
    }
    client.post(ENTRIES_PATH, json=body)
    client.post(ENTRIES_PATH, json=body)
    client.post(ENTRIES_PATH, json={**body, "notification_id": "msg-2", "title": "t" * 201})
    client.post(VIEWS_PATH, json={"notification_id": "msg-1"})
    client.get(ENTRIES_PATH)
    client.post(DISMISS_PATH, json={"notification_ids": ["msg-1"]})

    assert log_lines
    assert not any("SECRET" in line for line in log_lines)


def test_the_api_document_describes_every_route(client: FlaskClient) -> None:
    assert_api_schema_describes_app(client, MANIFEST_PATH)


def test_the_api_document_names_the_six_operations_and_their_models(client: FlaskClient) -> None:
    document = client.get("/api/schema").get_json()

    def models(method: str, path: str) -> tuple[str | None, str]:
        operation = document["paths"][path][method]
        request_body = operation.get("requestBody")
        request_model = None if request_body is None else request_body["content"]["application/json"]["schema"]["$ref"]
        return request_model, operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]

    schemas = "#/components/schemas/"
    assert models("post", ENTRIES_PATH) == (f"{schemas}AddRequest", f"{schemas}AddAnswer")
    assert models("get", ENTRIES_PATH) == (None, f"{schemas}ListAnswer")
    assert models("post", CHAT_READS_PATH) == (f"{schemas}ChatReadRequest", f"{schemas}ViewedCountAnswer")
    assert models("post", VIEWS_PATH) == (f"{schemas}ViewRequest", f"{schemas}ViewedCountAnswer")
    assert models("post", DISMISS_PATH) == (f"{schemas}DismissRequest", f"{schemas}DismissAnswer")
    assert models("post", DISMISS_ALL_PATH) == (f"{schemas}DismissAllRequest", f"{schemas}DismissAllAnswer")
    cap_refusal = document["paths"][ENTRIES_PATH]["post"]["responses"]["429"]
    assert cap_refusal["content"]["application/json"]["schema"]["$ref"] == f"{schemas}CapReachedRefusal"


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_the_request_guard_is_ahead_of_the_routes(client: FlaskClient, method: str) -> None:
    if method == "GET":
        assert_request_guard_refuses_unknown_provenance(client, "GET", ENTRIES_PATH)
    else:
        assert_request_guard_refuses_unknown_provenance(
            client, "POST", DISMISS_PATH, json={"notification_ids": ["msg-1"]}
        )


def test_an_unreadable_identity_header_is_the_request_guards_400(client: FlaskClient) -> None:
    for response in (
        client.get(ENTRIES_PATH, headers={IDENTITY_HEADER: "{"}),
        client.post(ENTRIES_PATH, json=_add_body(), headers={IDENTITY_HEADER: "{"}),
    ):
        assert response.status_code == 400, response.data
    assert client.get(ENTRIES_PATH).get_json()["entries"] == []


def test_the_manifest_previews_the_app_through_the_variables_it_reads() -> None:
    manifest = tomllib.loads((Path(__file__).resolve().parents[2] / "app.toml").read_text())
    preview = manifest["preview"]

    assert preview["env"] == {PORT_ENV_VAR: "{port:main}", HOST_ENV_VAR: "{host}", DATA_DIR_ENV_VAR: "{copy:data}"}
    assert preview["copies"] == {"data": str(DEFAULT_DATA_DIR)}

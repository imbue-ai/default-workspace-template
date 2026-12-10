"""The owner gate over the service's routes: a share admits a visitor to this origin, so every route that acts on
the Screen outside the lease refuses an identity whose ``owner`` is false, while the viewer's routes, where the
lease arbitrates (a visitor in control pastes, drops files and cancels a held page), keep answering one and a
header-less (loopback) request keeps reading as the owner; and the request guard ahead of it, which refuses a page
of another origin and a header-less request under a Host that is not loopback."""

import io
import json
from pathlib import Path
from typing import Final

import pytest
from flask import Flask
from flask.testing import FlaskClient

from app_manifest.failure_pages import PAGE_KIT_STYLESHEET_ROUTE
from app_manifest.registry import APP_CONTRACT_ROUTE
from app_manifest.registry import CONTEXT_MENU_ROUTE
from imbue.app_sdk.api_schema import DEFAULT_API_SCHEMA_PATH
from imbue.app_sdk.app_testing import CROSS_SITE_FETCH_HEADERS
from imbue.app_sdk.app_testing import REBOUND_BASE_URL
from imbue.app_sdk.app_testing import assert_api_schema_describes_app
from imbue.app_sdk.app_testing import assert_request_guard_refuses_unknown_provenance
from imbue.app_sdk.identity import OTHER_ORIGIN_REFUSAL
from imbue.app_sdk.identity import UNTRUSTED_LOOPBACK_REFUSAL
from mock_chromium_test import FakeCdpConnector
from mock_messenger_test import RecordingLauncher
from mock_neko_test import FakeNeko
from mock_window_tools_test import FakeWindowTools
from screen.browser_routes import CANCEL_PENDING_URL_RULE
from screen.data_types import XWindow
from screen.desktop_files import MAX_DROP_BYTES
from screen.primitives import FILE_MANAGER_COMMAND
from screen.primitives import LAUNCH_BROWSER_PATH
from screen.primitives import XWindowId
from screen.proxy import NEKO_PROXY_PREFIX
from screen.service import ScreenService
from screen.watch import STOPPED_NOTIFICATION_PATH
from testing import start_browser
from testing import start_service_stack
from workspace_layout.testing import LoopbackShell

_OWNER: Final[dict[str, str]] = {
    "X-Imbue-Identity": json.dumps({"owner": True, "user_id": "u1", "email": "josh@imbue.com"})
}
_VISITOR: Final[dict[str, str]] = {
    "X-Imbue-Identity": json.dumps({"owner": False, "user_id": "u2", "email": "mia@example.com"})
}
_AGENT: Final[dict[str, str]] = {"X-Mngr-Agent-Id": "chat-a", "X-Mngr-Agent-Name": "Alice"}
_PNG_HEADER: Final[bytes] = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

# Every route a visitor may not call, as (method, the rule, a path under it). The gate answers before the view
# runs, so no request needs a body or a running Screen.
_OWNER_ONLY_REQUESTS: Final[tuple[tuple[str, str, str], ...]] = (
    ("POST", "/api/run", "/api/run"),
    ("POST", "/api/control/acquire", "/api/control/acquire"),
    ("POST", "/api/control/release", "/api/control/release"),
    ("POST", "/api/control/handoff", "/api/control/handoff"),
    ("GET", "/api/screenshot", "/api/screenshot"),
    ("GET", "/api/windows", "/api/windows"),
    ("POST", "/api/windows/<window_id>/activate", "/api/windows/0x03600001/activate"),
    ("POST", LAUNCH_BROWSER_PATH, LAUNCH_BROWSER_PATH),
    ("POST", "/api/open-url", "/api/open-url"),
    ("GET", "/browsers", "/browsers"),
    ("POST", "/browsers", "/browsers"),
    ("DELETE", "/browsers/<raw_name>", "/browsers/browser-1"),
    ("POST", "/browsers/<raw_name>/stop", "/browsers/browser-1/stop"),
    ("POST", "/browsers/<raw_name>/start", "/browsers/browser-1/start"),
    ("POST", "/browsers/<raw_name>/close-tab", "/browsers/browser-1/close-tab"),
    ("GET", "/browsers/<raw_name>/attach", "/browsers/browser-1/attach"),
    ("POST", "/browsers/<raw_name>/acquire", "/browsers/browser-1/acquire"),
    ("POST", "/browsers/<raw_name>/release", "/browsers/browser-1/release"),
    ("POST", "/browsers/<raw_name>/handoff", "/browsers/browser-1/handoff"),
)

# The rules a visitor may call: the viewer's, where the lease arbitrates (the watcher's notification gates itself
# on loopback).
_OPEN_RULES: Final[frozenset[str]] = frozenset(
    {
        "/",
        "/assets/<path:filename>",
        "/_static/fonts/<name>",
        APP_CONTRACT_ROUTE,
        CONTEXT_MENU_ROUTE,
        PAGE_KIT_STYLESHEET_ROUTE,
        DEFAULT_API_SCHEMA_PATH,
        "/health",
        "/api/state",
        "/api/start",
        "/api/connect-info",
        "/api/ws",
        "/api/session",
        "/api/control/take",
        "/api/control/return",
        "/api/screen-size",
        "/api/input-seen",
        "/api/clipboard/image",
        "/api/drop",
        CANCEL_PENDING_URL_RULE,
        STOPPED_NOTIFICATION_PATH,
        f"{NEKO_PROXY_PREFIX}/<path:upstream_path>",
        f"{NEKO_PROXY_PREFIX}/api/ws",
    }
)


def _session(client: FlaskClient, headers: dict[str, str]) -> dict:
    answer = client.post("/api/session", headers=headers)
    assert answer.status_code == 200, answer.get_json()
    return answer.get_json()


def _controlling_session(client: FlaskClient, headers: dict[str, str]) -> dict:
    """A new session for ``headers`` that has taken control of the Screen."""
    session = _session(client, headers)
    taken = client.post("/api/control/take", json={"session_id": session["session_id"]}, headers=headers)
    assert taken.status_code == 200, taken.get_json()
    return session


def test_the_app_describes_its_api_the_way_its_manifest_says(client: FlaskClient) -> None:
    assert_api_schema_describes_app(client, Path(__file__).resolve().parent / "app.toml")


def test_every_route_is_either_the_owners_or_open_to_a_visitor(app: Flask) -> None:
    rules = frozenset(rule.rule for rule in app.url_map.iter_rules())
    owner_only_rules = frozenset(rule for _, rule, _ in _OWNER_ONLY_REQUESTS)
    assert rules == _OPEN_RULES | owner_only_rules


@pytest.mark.parametrize(("method", "path"), [(method, path) for method, _, path in _OWNER_ONLY_REQUESTS])
def test_a_visitor_is_refused_on_an_owner_route(client: FlaskClient, method: str, path: str) -> None:
    answer = client.open(path, method=method, headers={**_VISITOR, **_AGENT})
    assert answer.status_code == 403
    body = answer.get_json()
    assert body["detail"] == "this route is the workspace owner's"


@pytest.mark.parametrize(("method", "path"), [(method, path) for method, _, path in _OWNER_ONLY_REQUESTS])
def test_the_owner_and_a_header_less_caller_pass_the_gate(client: FlaskClient, method: str, path: str) -> None:
    assert client.open(path, method=method, headers=_OWNER).status_code != 403
    assert client.open(path, method=method).status_code != 403


@pytest.mark.parametrize(("method", "path"), [(method, path) for method, _, path in _OWNER_ONLY_REQUESTS])
def test_a_page_of_another_origin_on_the_workspaces_own_browser_is_refused(
    client: FlaskClient, method: str, path: str
) -> None:
    """The browser on the Screen is on loopback too: a page it shows reaches the service as an in-container caller
    would, so one its browser marks as another origin's is refused before any gate reads it, and so is a header-less
    request under a Host that is not loopback (a rebound name)."""
    cross_site = client.open(path, method=method, headers=CROSS_SITE_FETCH_HEADERS)
    assert cross_site.status_code == 403
    assert cross_site.get_json()["detail"] == OTHER_ORIGIN_REFUSAL
    rebound = client.open(path, method=method, base_url=REBOUND_BASE_URL)
    assert rebound.status_code == 403
    assert rebound.get_json()["detail"] == UNTRUSTED_LOOPBACK_REFUSAL


def test_the_viewers_own_requests_and_the_shells_frame_pass_the_request_guard(client: FlaskClient) -> None:
    own_origin = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors"}
    assert client.get("/api/state", headers={**_OWNER, **own_origin}).status_code == 200
    framed = client.get("/", headers={**_OWNER, "Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate"})
    assert framed.status_code == 200
    assert_request_guard_refuses_unknown_provenance(client, "GET", "/api/state")


def test_a_present_identity_header_that_does_not_parse_is_refused_rather_than_read_as_the_owner(
    client: FlaskClient,
) -> None:
    refused = client.post("/api/session", headers={"X-Imbue-Identity": "{not json"})
    assert refused.status_code == 400
    assert "X-Imbue-Identity" in refused.get_json()["detail"]
    assert (
        client.post("/api/run", json={"command": ["xterm"]}, headers={"X-Imbue-Identity": "[false]"}).status_code
        == 400
    )


def test_a_visitor_uses_the_viewer_and_takes_control_through_the_lease(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    assert client.get("/", headers=_VISITOR).status_code == 200
    assert client.get("/health", headers=_VISITOR).status_code == 200
    assert client.get("/api/state", headers=_VISITOR).status_code == 200
    assert client.get("/api/connect-info", headers=_VISITOR).status_code == 200
    assert client.post("/api/start", headers=_VISITOR).status_code == 200
    start_service_stack(service)
    session = _session(client, _VISITOR)
    assert session["is_owner"] is False
    taken = client.post("/api/control/take", json={"session_id": session["session_id"]}, headers=_VISITOR)
    assert taken.status_code == 200
    assert taken.get_json()["controller"] == "human"
    assert (
        client.post("/api/input-seen", json={"session_id": session["session_id"]}, headers=_VISITOR).status_code == 204
    )
    sized = client.post(
        "/api/screen-size", json={"width": 1024, "height": 768, "session_id": session["session_id"]}, headers=_VISITOR
    )
    assert sized.get_json()["applied"] is True
    assert "size:1024x768" in fake_neko.calls
    returned = client.post("/api/control/return", json={"session_id": session["session_id"]}, headers=_VISITOR)
    assert returned.status_code == 200
    assert returned.get_json()["controller"] == "nobody"


def test_a_visitor_may_not_act_as_the_owners_session(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    owner = _session(client, _OWNER)
    visitor = _session(client, _VISITOR)
    assert (
        client.post("/api/control/take", json={"session_id": owner["session_id"]}, headers=_OWNER).status_code == 200
    )
    # The owner's id is in the state document every viewer reads.
    assert client.get("/api/state", headers=_VISITOR).get_json()["control"]["human_session_id"] == owner["session_id"]
    for path, body in (
        ("/api/control/return", {"session_id": owner["session_id"]}),
        ("/api/control/take", {"session_id": owner["session_id"]}),
        ("/api/input-seen", {"session_id": owner["session_id"]}),
        ("/api/screen-size", {"width": 1024, "height": 768, "session_id": owner["session_id"]}),
    ):
        refused = client.post(path, json=body, headers=_VISITOR)
        assert refused.status_code == 403, path
        assert refused.get_json()["detail"] == "this route is the workspace owner's"
    control = client.get("/api/state", headers=_VISITOR).get_json()["control"]
    assert control["controller"] == "human"
    assert control["human_session_id"] == owner["session_id"]
    assert not any(call.startswith("size:") for call in fake_neko.calls)
    # A visitor's own session and an unknown one are unaffected.
    assert (
        client.post("/api/input-seen", json={"session_id": visitor["session_id"]}, headers=_VISITOR).status_code == 204
    )
    assert client.post("/api/input-seen", json={"session_id": "no-such"}, headers=_VISITOR).status_code == 404


def _drop(client: FlaskClient, headers: dict[str, str], session_id: str, *files: tuple[str, bytes]):
    return client.post(
        "/api/drop",
        data={"session_id": session_id, "files": [(io.BytesIO(content), name) for name, content in files]},
        content_type="multipart/form-data",
        headers=headers,
    )


def test_a_visitor_in_control_drops_files_into_the_desktop_folder(client: FlaskClient, service: ScreenService) -> None:
    start_service_stack(service)
    visitor = _controlling_session(client, _VISITOR)
    answer = _drop(client, _VISITOR, visitor["session_id"], ("notes.txt", b"hello"), ("notes.txt", b"again"))
    assert answer.status_code == 200, answer.get_json()
    assert answer.get_json() == {"directory": str(service.desktop_dir), "saved": ["notes.txt", "notes-1.txt"]}
    assert (service.desktop_dir / "notes.txt").read_bytes() == b"hello"
    assert (service.desktop_dir / "notes-1.txt").read_bytes() == b"again"
    # The folder's icons are off, so the drop shows the folder in a file manager window on the Screen.
    assert isinstance(service.launcher, RecordingLauncher)
    assert service.launcher.commands == [(FILE_MANAGER_COMMAND, str(service.desktop_dir))]


def test_a_drop_raises_the_file_manager_window_already_showing_the_folder(
    client: FlaskClient, service: ScreenService
) -> None:
    start_service_stack(service)
    assert isinstance(service.window_tools, FakeWindowTools)
    service.window_tools.windows.append(
        XWindow(
            id=XWindowId("0x03a00007"),
            desktop=0,
            pid=4242,
            x=0,
            y=0,
            width=800,
            height=600,
            window_class="thunar.Thunar",
            title=f"{service.desktop_dir.name} - File Manager",
        )
    )
    owner = _controlling_session(client, {})
    assert _drop(client, {}, owner["session_id"], ("notes.txt", b"hello")).status_code == 200
    assert service.window_tools.activated == ["0x03a00007"]
    assert isinstance(service.launcher, RecordingLauncher)
    assert service.launcher.commands == []


def test_a_drop_lands_even_when_the_file_manager_cannot_be_opened(client: FlaskClient, service: ScreenService) -> None:
    start_service_stack(service)
    visitor = _controlling_session(client, _VISITOR)
    assert isinstance(service.launcher, RecordingLauncher)
    service.launcher.failure = "no thunar"
    answer = _drop(client, _VISITOR, visitor["session_id"], ("notes.txt", b"hello"))
    assert answer.status_code == 200, answer.get_json()
    assert answer.get_json() == {"directory": str(service.desktop_dir), "saved": ["notes.txt"]}
    assert (service.desktop_dir / "notes.txt").read_bytes() == b"hello"


def test_a_drop_needs_the_controlling_session_and_refuses_the_owners_session_to_a_visitor(
    client: FlaskClient, service: ScreenService
) -> None:
    start_service_stack(service)
    owner = _session(client, _OWNER)
    visitor = _session(client, _VISITOR)
    assert (
        client.post("/api/control/take", json={"session_id": owner["session_id"]}, headers=_OWNER).status_code == 200
    )
    as_owner = _drop(client, _VISITOR, owner["session_id"], ("notes.txt", b"hello"))
    assert as_owner.status_code == 403
    assert as_owner.get_json()["detail"] == "this route is the workspace owner's"
    not_controlling = _drop(client, _VISITOR, visitor["session_id"], ("notes.txt", b"hello"))
    assert not_controlling.status_code == 403
    assert not_controlling.get_json()["detail"] == "only the session in control of the Screen may do this"
    no_session = client.post(
        "/api/drop", data={"files": [(io.BytesIO(b"x"), "a.txt")]}, content_type="multipart/form-data"
    )
    assert no_session.status_code == 400
    assert list(service.desktop_dir.iterdir()) == []


def test_a_drop_refuses_bad_names_empty_drops_and_oversize_bodies(client: FlaskClient, service: ScreenService) -> None:
    assert _drop(client, _OWNER, "s1", ("a.txt", b"x")).status_code == 409
    start_service_stack(service)
    owner = _controlling_session(client, _OWNER)
    for bad_name in ("../escape.txt", "dir/file.txt", ".hidden"):
        refused = _drop(client, _OWNER, owner["session_id"], (bad_name, b"x"))
        assert refused.status_code == 400, bad_name
        assert "invalid file name" in refused.get_json()["detail"]
    empty = client.post(
        "/api/drop", data={"session_id": owner["session_id"]}, content_type="multipart/form-data", headers=_OWNER
    )
    assert empty.status_code == 400
    too_large = client.post(
        "/api/drop",
        data={"session_id": owner["session_id"], "files": [(io.BytesIO(b"x"), "a.txt")]},
        content_type="multipart/form-data",
        headers=_OWNER,
        environ_overrides={"CONTENT_LENGTH": str(MAX_DROP_BYTES + 1)},
    )
    assert too_large.status_code == 413
    assert too_large.get_json()["detail"] == f"the body is over the {MAX_DROP_BYTES} byte cap"
    # A chunked body names no Content-Length; the cap holds on the stream itself, before the files are spooled.
    chunked = client.post(
        "/api/drop",
        data={"session_id": owner["session_id"], "files": [(io.BytesIO(b"x" * (MAX_DROP_BYTES + 1)), "a.bin")]},
        content_type="multipart/form-data",
        headers=_OWNER,
        environ_overrides={"HTTP_TRANSFER_ENCODING": "chunked", "wsgi.input_terminated": True},
    )
    assert chunked.status_code == 413
    assert list(service.desktop_dir.iterdir()) == []


def test_a_form_past_werkzeugs_own_limits_is_refused_in_the_routes_shape(client: FlaskClient) -> None:
    """A route with no body cap of its own still answers a 413 as JSON when werkzeug refuses the form it reads
    (here more field bytes than the form parser keeps in memory), without naming a cap it does not have."""
    too_many_field_bytes = client.post(
        "/api/control/take",
        data={"session_id": "s" * 600_000},
        content_type="application/x-www-form-urlencoded",
        headers=_OWNER,
    )
    assert too_many_field_bytes.status_code == 413
    assert too_many_field_bytes.get_json()["detail"] == "the body is too large to parse"


def _paste(client: FlaskClient, headers: dict[str, str], session_id: str):
    return client.post(
        "/api/clipboard/image",
        data={"session_id": session_id, "image": (io.BytesIO(_PNG_HEADER), "clip", "image/png")},
        content_type="multipart/form-data",
        headers=headers,
    )


def _hold_a_page(client: FlaskClient, service: ScreenService) -> str:
    """A browser with a page held for the human while an agent drives; answers the browser's name."""
    name = start_browser(client, service)
    assert client.post(f"/browsers/{name}/acquire", json={}, headers=_AGENT).get_json()["ok"] is True
    held = client.post("/api/open-url", json={"client_id": "c-link", "url": "http://localhost:3000/"})
    assert held.status_code == 200, held.get_json()
    assert client.get("/api/state").get_json()["chromium"]["pending_url"] == "http://localhost:3000/"
    return name


def test_a_visitor_in_control_pastes_an_image_and_may_cancel_a_held_page(
    client: FlaskClient, service: ScreenService, fake_xclip: Path, loopback_shell: LoopbackShell
) -> None:
    name = start_browser(client, service)
    visitor = _controlling_session(client, _VISITOR)
    pasted = _paste(client, _VISITOR, visitor["session_id"])
    assert pasted.status_code == 204, pasted.get_json()
    assert (fake_xclip.parent / "xclip-record" / "set.bytes").read_bytes() == _PNG_HEADER
    # A page is held only while an agent drives, so a human in control finds none to drop; the verb is theirs anyway.
    cancelled = client.post(
        f"/browsers/{name}/pending-url/cancel", json={"session_id": visitor["session_id"]}, headers=_VISITOR
    )
    assert cancelled.status_code == 200, cancelled.get_json()
    assert cancelled.get_json() == {"cancelled": False}


def test_a_visitor_who_does_not_control_gets_the_lease_refusal(
    client: FlaskClient,
    service: ScreenService,
    fake_xclip: Path,
    fake_cdp_connector: FakeCdpConnector,
    loopback_shell: LoopbackShell,
) -> None:
    name = _hold_a_page(client, service)
    visitor = _session(client, _VISITOR)
    owner = _session(client, _OWNER)
    refused_paste = _paste(client, _VISITOR, visitor["session_id"])
    assert refused_paste.status_code == 403
    assert refused_paste.get_json()["detail"] == "only the session in control of the Screen may do this"
    assert not (fake_xclip.parent / "xclip-record" / "set.bytes").exists()
    for body, query in (
        ({"session_id": visitor["session_id"]}, ""),
        ({}, f"?session_id={visitor['session_id']}"),
        ({}, ""),
    ):
        refused_cancel = client.post(f"/browsers/{name}/pending-url/cancel{query}", json=body, headers=_VISITOR)
        assert refused_cancel.status_code == 403, (body, query)
        assert refused_cancel.get_json()["detail"] == "only the session in control of the Screen may do this"
    # Naming the owner's session is the owner-gate refusal, as on every viewer route.
    as_owner = client.post(
        f"/browsers/{name}/pending-url/cancel", json={"session_id": owner["session_id"]}, headers=_VISITOR
    )
    assert as_owner.status_code == 403
    assert as_owner.get_json()["detail"] == "this route is the workspace owner's"
    assert _paste(client, _VISITOR, owner["session_id"]).get_json()["detail"] == "this route is the workspace owner's"
    assert client.get("/api/state").get_json()["chromium"]["pending_url"] == "http://localhost:3000/"
    assert fake_cdp_connector.clients[0].created == []


def test_the_owner_cancels_a_held_page_with_or_without_a_session(
    client: FlaskClient, service: ScreenService, loopback_shell: LoopbackShell
) -> None:
    name = _hold_a_page(client, service)
    # A header-less caller (an agent or the shell over loopback) carries no session and still may.
    assert client.post(f"/browsers/{name}/pending-url/cancel").get_json() == {"cancelled": True}
    assert (
        client.post("/api/open-url", json={"client_id": "c-link", "url": "http://localhost:3000/"}).status_code == 200
    )
    # The owner's own viewer names its session, which does not control while the agent drives.
    owner = _session(client, _OWNER)
    with_session = client.post(
        f"/browsers/{name}/pending-url/cancel", json={"session_id": owner["session_id"]}, headers=_OWNER
    )
    assert with_session.get_json() == {"cancelled": True}
    assert (
        client.post("/api/open-url", json={"client_id": "c-link", "url": "http://localhost:3000/"}).status_code == 200
    )
    by_query = client.post(f"/browsers/{name}/pending-url/cancel?session_id={owner['session_id']}", headers=_OWNER)
    assert by_query.get_json() == {"cancelled": True}
    # A paste, unlike the cancel, is the controller's alone: the owner's session is not in control.
    refused_paste = _paste(client, _OWNER, owner["session_id"])
    assert refused_paste.status_code == 403
    assert refused_paste.get_json()["detail"] == "only the session in control of the Screen may do this"


def test_a_size_report_with_no_session_is_the_owners_alone(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    refused = client.post("/api/screen-size", json={"width": 1024, "height": 768}, headers=_VISITOR)
    assert refused.status_code == 403
    assert not any(call.startswith("size:") for call in fake_neko.calls)
    applied = client.post("/api/screen-size", json={"width": 1024, "height": 768}, headers=_OWNER)
    assert applied.get_json()["applied"] is True
    assert client.post("/api/screen-size", json={"width": 1280, "height": 720}).get_json()["applied"] is True
    assert "size:1280x720" in fake_neko.calls

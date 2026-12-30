"""Tests for the shell's HTTP routes (desktop contracts.md sections 5, 6, and 8) over a test state and the two-app registry."""

import errno
import json
import os
import queue
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import simple_websocket
from app_manifest.manifest import WindowOpensAt
from app_manifest.manifest import WindowSettings
from app_manifest.primitives import AppName
from app_manifest.testing import write_app_manifest
from app_manifest.testing import write_repo_file
from disk_headroom.full import DISK_FULL_HTTP_STATUS
from disk_headroom.full import DISK_FULL_MESSAGE
from flask import Flask
from flask.testing import FlaskClient
from onboarding_activity.markers import Marker
from onboarding_activity.markers import is_marked
from onboarding_activity.markers import mark
from workspace_layout.ops import OpRequester
from workspace_layout.ops import PLACEABLE_STATES
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import LayoutOp
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import Desktop
from workspace_layout.records import StoredWindowPath
from workspace_layout.records import Window
from workspace_themes.contract import BUILTIN_THEMES_DIRECTORY
from workspace_themes.testing import write_standard_theme
from workspace_themes.testing import write_test_theme

from imbue.app_sdk.identity import ANONYMOUS_OWNER
from imbue.app_sdk.identity import RequestIdentity
from imbue.imbue_common.model_update import to_update
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.app_context import state_of
from imbue.system_interface.shell.app_lifecycle import WAKE_BUDGET_COUNT
from imbue.system_interface.shell.app_theming import AppThemingStore
from imbue.system_interface.shell.clients import client_id_of_browser
from imbue.system_interface.shell.desktop_document import BackdropSize
from imbue.system_interface.shell.desktop_document import open_frame
from imbue.system_interface.shell.desktops import DESKTOPS_FILENAME
from imbue.system_interface.shell.desktops import DESKTOP_GLYPH_COLORS
from imbue.system_interface.shell.desktops import DesktopStore
from imbue.system_interface.shell.desktops import SHORTCUT_NAMES_FILENAME
from imbue.system_interface.shell.errors import APP_UNAVAILABLE_SENTENCE
from imbue.system_interface.shell.errors import DESKTOP_GONE_SENTENCE
from imbue.system_interface.shell.errors import LAST_DESKTOP_SENTENCE
from imbue.system_interface.shell.errors import LaunchUnavailableError
from imbue.system_interface.shell.errors import OUT_OF_SPACE_SENTENCE
from imbue.system_interface.shell.errors import RefusalKind
from imbue.system_interface.shell.errors import WINDOW_GONE_SENTENCE
from imbue.system_interface.shell.inventory import AppInventory
from imbue.system_interface.shell.launches import LaunchPost
from imbue.system_interface.shell.launches import LaunchPostOutcome
from imbue.system_interface.shell.liveness import probe_all_app_liveness
from imbue.system_interface.shell.onboarding_facts import LOG_OWNER_ARRIVAL_FILENAME
from imbue.system_interface.shell.onboarding_facts import ONBOARDING_FACTS_FILENAME
from imbue.system_interface.shell.onboarding_facts import OwnerArrival
from imbue.system_interface.shell.primitives import BrowserId
from imbue.system_interface.shell.primitives import GLYPH_COUNT
from imbue.system_interface.shell.route_helpers import resolve_client
from imbue.system_interface.shell.shortcuts import SHORTCUTS_FILENAME
from imbue.system_interface.shell.state import ShellState
from imbue.system_interface.shell.state_files import state_write_error
from imbue.system_interface.shell.testing import FakeLivenessProber
from imbue.system_interface.shell.testing import TEST_NOW
from imbue.system_interface.shell.testing import build_inventory
from imbue.system_interface.shell.testing import client_report
from imbue.system_interface.shell.testing import drain_messages
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import message_handling_app
from imbue.system_interface.shell.testing import message_report
from imbue.system_interface.shell.testing import read_stub_update_self_calls
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import shell_application
from imbue.system_interface.shell.testing import write_registry
from imbue.system_interface.shell.testing import write_rollback_point
from imbue.system_interface.shell.testing import write_stub_update_self_script
from imbue.system_interface.shell.testing import write_two_app_registry
from imbue.system_interface.shell.wallpapers import BUNDLED_WALLPAPERS_DIRNAME
from imbue.system_interface.shell.window_paths import WINDOW_PATHS_DIRNAME
from imbue.system_interface.testing import FakeSupervisorServer
from imbue.system_interface.testing import close_ws
from imbue.system_interface.testing import open_ws
from imbue.system_interface.testing import serve_app
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_NOT_LOOPBACK = {"REMOTE_ADDR": "10.0.0.7"}
# A page's request as a proxy delivers it: the identity header stamped, which is what admits a request from anywhere
# but loopback (imbue.app_sdk.identity).
_PAGE_HEADERS = identity_headers(ANONYMOUS_OWNER)
_BOB_IDENTITY = RequestIdentity(owner=False, user_id="user-bob-4471", email="bob@example.com")
_TERMINAL_REQUESTER = {"app": "terminal", "marker": "terminal-7"}
_WS_RECEIVE_TIMEOUT = 15.0
# How many messages a socket test reads past while it waits for one of a type: more than a connect sends.
_MOST_MESSAGES_READ_PAST = 20


def _shell(app: Flask) -> ShellState:
    return state_of(app).shell


def _heard_revision(app: Flask, client_id: str) -> int:
    """The desktop revision a window of the client has heard once it read the client's record."""
    record = _shell(app).clients.get_client(client_id)
    return record.desktop_revision if record is not None else 0


def _register_client(app: Flask, client_id: str, desktop_id: str = "home") -> "queue.Queue[str | None]":
    """A connected window of ``client_id`` on ``desktop_id``, recorded the way its ``client_state`` report records it."""
    client_queue = _shell(app).broadcaster.register()
    _shell(app).broadcaster.set_client_info(client_queue, client_id, desktop_id)
    _shell(app).record_client_report(client_report(client_id, desktop_id, _heard_revision(app, client_id)))
    return client_queue


def _record_client(app: Flask, client_id: str, desktop_id: str = "home") -> None:
    """A client the shell has a record of but that is not connected."""
    _shell(app).clients.record_report(
        client_report(client_id, desktop_id, _heard_revision(app, client_id)), TEST_NOW, is_redirected=False
    )


def _open_window(client: FlaskClient, app_name: str, path: str, client_id: str = "c1", **extra: Any) -> Any:
    return client.post(
        "/api/desktops/home/windows", json={"app": app_name, "path": path, "client_id": client_id, **extra}
    )


def _placements(client: FlaskClient, client_id: str, desktop_id: str = "home") -> list[dict[str, Any]]:
    return client.get(f"/api/placements/{desktop_id}?client={client_id}").get_json()["placements"]


def _desktop_windows(client: FlaskClient) -> list[dict[str, Any]]:
    (home,) = client.get("/api/desktops").get_json()["desktops"]
    return home["windows"]


def _op(client: FlaskClient, op: str, args: dict[str, Any], requester: dict[str, str] | None) -> Any:
    """Post an op the way ``workspace-layout`` does."""
    return client.post("/api/layout/broadcast", json={"op": op, "args": args, "requester": requester})


# Section 6: the client-activity report


def test_every_window_open_is_recorded_in_the_client_activity_log(client: FlaskClient, app: Flask) -> None:
    """Section 6: a ``window_opened`` per open, naming the app and the window but never the path, whether a client
    opened it, an op with a requester did, or an op opened it unplaced with nobody connected."""
    _register_client(app, "c1", "home")
    first = _open_window(client, "files", "/private/folder/").get_json()["window"]["id"]
    # A focus re-open of the same page answers the existing window; it is recorded as such.
    again = _open_window(client, "files", "/private/folder/", if_present="focus").get_json()
    assert again["is_new"] is False and again["window"]["id"] == first
    by_op = _op(client, "open", {"app": "terminal", "client": "c1"}, {"app": "chat", "marker": "agent-1"})
    assert by_op.status_code == 200

    events = [event for event in _shell(app).activity.read_events() if event["type"] == "window_opened"]
    assert [
        (
            event["client_id"],
            event["desktop_id"],
            event["app"],
            event["window_id"],
            event["is_new"],
            event["requester"],
        )
        for event in events
    ] == [
        ("c1", "home", "files", first, True, ""),
        ("c1", "home", "files", first, False, ""),
        ("c1", "home", "terminal", by_op.get_json()["window_id"], True, "chat:agent-1"),
    ]
    assert all("path" not in event and "title" not in event for event in events)
    assert all(event["source"] == "client_activity" and event["event_id"] for event in events)


def _heartbeat_with_input(client: FlaskClient, client_id: str | None, input_windows: Any) -> Any:
    body: dict[str, Any] = {"input_age_seconds": 2.0, "input_windows": input_windows}
    if client_id is not None:
        body["client_id"] = client_id
    return client.post("/api/presence/heartbeat", json=body, headers=identity_headers(_BOB_IDENTITY))


def _window_input_events(app: Flask) -> list[tuple[str, str, str, str, str]]:
    return [
        (event["client_id"], event["desktop_id"], event["app"], event["window_id"], event["kind"])
        for event in _shell(app).activity.read_events()
        if event["type"] == "window_input"
    ]


def test_a_heartbeats_input_reports_are_recorded_as_window_input_events(client: FlaskClient, app: Flask) -> None:
    """Section 6.3 of the app-usage-signals spec: each reported window becomes one ``window_input`` with the
    desktop's app and desktop; a window that is gone keeps the reported app when it is registered and takes the
    client's active desktop; a report of an unregistered app is dropped; a window reported with both kinds in one
    heartbeat is written once, as input; and a second heartbeat inside the minute writes nothing more."""
    _register_client(app, "c1", "home")
    files_window = _open_window(client, "files", "/private/folder/").get_json()["window"]["id"]
    gone_window = "win-0123456789abcdef"
    first = _heartbeat_with_input(
        client,
        "c1",
        [
            {"window_id": files_window, "app": "wrong-name", "kind": "focus"},
            {"window_id": files_window, "app": "files"},
            {"window_id": gone_window, "app": "terminal", "kind": "focus"},
            {"window_id": "win-fedcba9876543210", "app": "never-registered"},
        ],
    )
    assert first.status_code == 200 and first.get_json()["participant"] == "user:user-bob-4471"
    assert _window_input_events(app) == [
        ("c1", "home", "files", files_window, "input"),
        ("c1", "home", "terminal", gone_window, "focus"),
    ]

    again = _heartbeat_with_input(client, "c1", [{"window_id": files_window, "app": "files"}])
    assert again.status_code == 200
    assert len(_window_input_events(app)) == 2
    assert all("path" not in event for event in _shell(app).activity.read_events())


def test_a_heartbeat_is_never_refused_for_its_input_reports(client: FlaskClient, app: Flask) -> None:
    """A refused heartbeat would record no presence and the page keeps its reports across a failed send, so a page
    from before the reports (no client id), a client id off the rule, a field off its shape, and an entry off its
    shape each record presence and drop the reports, never the heartbeat."""
    _register_client(app, "c1", "home")
    window_id = _open_window(client, "files", "/").get_json()["window"]["id"]
    for client_id, input_windows in (
        (None, [{"window_id": window_id, "app": "files"}]),
        ("not/a/client", [{"window_id": window_id, "app": "files"}]),
        ("c1", "not-a-list"),
        ("c1", [{"window_id": "not-a-window", "app": "files"}, "not-an-object", {"app": "files"}]),
        ("c1", [{"window_id": window_id, "app": "files", "kind": "unknown"}]),
    ):
        response = _heartbeat_with_input(client, client_id, input_windows)
        assert response.status_code == 200, (client_id, input_windows, response.get_json())
    assert _window_input_events(app) == []
    (user,) = client.get("/api/presence").get_json()["users"]
    assert user["user_id"] == "user-bob-4471" and user["last_input_at"] is not None


def test_a_heartbeat_is_not_refused_when_the_desktops_cannot_be_read_for_its_input_reports(
    client: FlaskClient, app: Flask
) -> None:
    """A desktops record the shell cannot bring up to date (here, a directory where the file goes, so the seeding
    write fails) drops the reports with a warning: presence is recorded and the heartbeat answered as before."""
    _register_client(app, "c1", "home")
    desktops_path = _shell(app).desktops.state_directory / DESKTOPS_FILENAME
    desktops_path.unlink()
    desktops_path.mkdir()

    response = _heartbeat_with_input(client, "c1", [{"window_id": "win-0123456789abcdef", "app": "files"}])

    assert response.status_code == 200, response.get_json()
    assert _window_input_events(app) == []
    (user,) = client.get("/api/presence").get_json()["users"]
    assert user["user_id"] == "user-bob-4471"


def test_an_unplaced_op_open_is_recorded_with_no_client(client: FlaskClient, app: Flask) -> None:
    opened = _op(client, "open", {"app": "files"}, {"app": "chat", "marker": ""})
    assert opened.status_code == 200 and opened.get_json()["client_id"] is None

    (event,) = [event for event in _shell(app).activity.read_events() if event["type"] == "window_opened"]
    assert (event["client_id"], event["app"], event["is_new"], event["requester"]) == ("", "files", True, "chat")


def _events_of(app: Flask, *event_types: str) -> list[dict[str, Any]]:
    """The log's events of the given types, without the envelope's time and id."""
    return [
        {key: value for key, value in event.items() if key not in ("timestamp", "event_id", "source")}
        for event in _shell(app).activity.read_events()
        if event["type"] in event_types
    ]


def test_every_window_close_is_recorded_with_the_client_that_asked_when_one_did(
    client: FlaskClient, app: Flask, fake_supervisor: FakeSupervisorServer
) -> None:
    """Section 6: a ``window_closed`` per close, naming the app and the window but never the path: a client's own
    close names it, an op's the client it targets and its requester, and a body-less close, one naming a client the
    shell has never seen, an app quit and a deleted desktop none."""
    fake_supervisor.statename_by_program["terminal"] = "RUNNING"
    _register_client(app, "c1", "home")
    by_page = _open_window(client, "files", "/private/folder/").get_json()["window"]["id"]
    by_op = _open_window(client, "files", "/other/").get_json()["window"]["id"]
    by_script = _open_window(client, "files", "/third/").get_json()["window"]["id"]
    by_stranger = _open_window(client, "files", "/fourth/").get_json()["window"]["id"]
    by_quit = _open_window(client, "terminal", "/").get_json()["window"]["id"]
    work = client.post("/api/desktops", json={"name": "Work"}).get_json()["id"]
    with_desktop = client.post(
        f"/api/desktops/{work}/windows", json={"app": "files", "path": "/work/", "client_id": "c1"}
    ).get_json()["window"]["id"]

    assert client.post(f"/api/desktops/home/windows/{by_page}/close", json={"client_id": "c1"}).status_code == 204
    # A second close of the same window closes nothing and records nothing.
    assert client.post(f"/api/desktops/home/windows/{by_page}/close", json={"client_id": "c1"}).status_code == 204
    assert _op(client, "close", {"window": by_op, "client": "c1"}, _TERMINAL_REQUESTER).status_code == 200
    assert client.post(f"/api/desktops/home/windows/{by_script}/close").status_code == 204
    stranger = {"client_id": "a-client-nobody-arrived-as"}
    assert client.post(f"/api/desktops/home/windows/{by_stranger}/close", json=stranger).status_code == 204
    _shell(app).quit_app("terminal")
    assert fake_supervisor.statename_by_program["terminal"] == "STOPPED"
    assert client.post(f"/api/desktops/{work}/delete").status_code == 200

    assert [
        (event["client_id"], event["desktop_id"], event["app"], event["window_id"], event["requester"])
        for event in _events_of(app, "window_closed")
    ] == [
        ("c1", "home", "files", by_page, ""),
        ("c1", "home", "files", by_op, "terminal:terminal-7"),
        ("", "home", "files", by_script, ""),
        ("", "home", "files", by_stranger, ""),
        ("", "home", "terminal", by_quit, ""),
        ("", work, "files", with_desktop, ""),
    ]
    assert all("path" not in event and "title" not in event for event in _events_of(app, "window_closed"))


def test_a_close_naming_a_client_off_its_rule_is_refused_and_closes_nothing(client: FlaskClient, app: Flask) -> None:
    window = _open_window(client, "files", "/").get_json()["window"]["id"]

    refused = client.post(f"/api/desktops/home/windows/{window}/close", json={"client_id": "not a client id"})

    assert refused.status_code == 400
    assert [entry["id"] for entry in _desktop_windows(client)] == [window]
    assert _events_of(app, "window_closed") == []


_TOUR_REPORTS: list[dict[str, Any]] = [
    {"kind": "tour_started", "client_id": "c1", "trigger": "launcher", "card_id": "agent"},
    {"kind": "tour_card_shown", "client_id": "c1", "card_id": "agent", "card_index": 0, "card_count": 10},
    {"kind": "tour_paused", "client_id": "c1", "card_id": "agent", "resume_card_id": "workspace"},
    {
        "kind": "tour_ended",
        "client_id": "c1",
        "outcome": "completed",
        "card_id": "done",
        "card_index": 9,
        "card_count": 10,
    },
    {"kind": "checklist_item_clicked", "client_id": "c1", "app": "files", "item_id": "new_chat", "is_done": True},
    {
        "kind": "getting_started_action",
        "client_id": "c1",
        "app": "files",
        "action_kind": "start_tile",
        "action_key": "build-app",
    },
    {
        "kind": "getting_started_action",
        "client_id": "c1",
        "app": "files",
        "action_kind": "template_repository_opened",
        "action_key": "pantry",
    },
]


def test_each_onboarding_report_is_written_as_an_event_of_its_kind(client: FlaskClient, app: Flask) -> None:
    """Section 6: the report's ``kind`` is the event's ``type``, and its fields are the event's."""
    _register_client(app, "c1", "home")
    for report in _TOUR_REPORTS:
        assert client.post("/api/onboarding-activity", json=report).status_code == 204

    assert _events_of(app, *(report["kind"] for report in _TOUR_REPORTS)) == [
        {"type": report["kind"], **{key: value for key, value in report.items() if key != "kind"}}
        for report in _TOUR_REPORTS
    ]


@pytest.mark.parametrize(
    "report",
    [
        pytest.param({"kind": "tour_begun", "client_id": "c1"}, id="a kind this shell does not know"),
        pytest.param(
            {"kind": "tour_started", "client_id": "c1", "trigger": "because I felt like it", "card_id": "agent"},
            id="a trigger outside the set",
        ),
        pytest.param(
            {"kind": "tour_started", "client_id": "c1", "trigger": "auto", "card_id": "The agent, and what it does"},
            id="a card id that is a sentence",
        ),
        pytest.param(
            {"kind": "tour_card_shown", "client_id": "c1", "card_id": "agent", "card_index": 0, "card_count": 5000},
            id="a card count out of range",
        ),
        pytest.param(
            {"kind": "checklist_item_clicked", "client_id": "c1", "app": "files", "item_id": "my own", "is_done": 1},
            id="an item the checklist does not have",
        ),
        pytest.param(
            {"kind": "checklist_item_done", "client_id": "c1", "app": "files", "item_id": "tour"},
            id="a done item, which no page reports",
        ),
        pytest.param(
            {
                "kind": "getting_started_action",
                "client_id": "c1",
                "app": "files",
                "action_kind": "start_tile",
                "action_key": "Help me build an app that tracks my spending",
            },
            id="a prompt as the key",
        ),
        pytest.param(
            {
                "kind": "getting_started_action",
                "client_id": "c1",
                "app": "files",
                "action_kind": "template_repository_opened",
                "action_key": "https://github.com/someone/pantry",
            },
            id="a repository's address as the key",
        ),
        pytest.param(
            {
                "kind": "getting_started_action",
                "client_id": "c1",
                "app": "files",
                "action_kind": "start_tile",
                "action_key": "build-app",
                "text": "what I searched for",
            },
            id="a field the report does not have",
        ),
        pytest.param(
            {"kind": "tour_paused", "client_id": "c 1", "card_id": "agent", "resume_card_id": "workspace"},
            id="a client id off its rule",
        ),
    ],
)
def test_an_onboarding_report_with_anything_outside_its_fixed_sets_is_refused_and_writes_nothing(
    client: FlaskClient, app: Flask, report: dict[str, Any]
) -> None:
    assert client.post("/api/onboarding-activity", json=report).status_code == 400
    assert _shell(app).activity.read_events() == []


def test_an_onboarding_report_from_a_visitor_an_unknown_client_or_an_unregistered_app_writes_nothing(
    client: FlaskClient, app: Flask
) -> None:
    _register_client(app, "c1", "home")
    visitors = client.post("/api/onboarding-activity", json=_TOUR_REPORTS[0], headers=identity_headers(_BOB_IDENTITY))
    assert visitors.status_code == 403

    # A client the shell has never seen, and an app that is not registered, are dropped rather than refused.
    unknown_client = {**_TOUR_REPORTS[0], "client_id": "a-client-nobody-arrived-as"}
    assert client.post("/api/onboarding-activity", json=unknown_client).status_code == 204
    for page_report in _TOUR_REPORTS[4:]:
        unregistered = {**page_report, "app": "no-such-app"}
        assert client.post("/api/onboarding-activity", json=unregistered).status_code == 204

    assert _shell(app).activity.read_events() == []


def test_the_owners_first_arrival_is_written_once_and_a_visitors_never(client: FlaskClient, app: Flask) -> None:
    """Section 6: one ``owner_arrived`` per workspace, naming the first client the owner's page loaded in; a
    visitor's arrival before it, and every arrival after it, writes none."""
    # A new workspace: its first boot left the mark.
    _shell(app).state_directory.mkdir(parents=True, exist_ok=True)
    (_shell(app).state_directory / LOG_OWNER_ARRIVAL_FILENAME).touch()
    _arrive(client, "bob-laptop", _BOB)
    assert _events_of(app, "owner_arrived") == []

    owners_client_id = _arrive(client, "owner-laptop", None)["client_id"]
    _arrive(client, "owner-laptop", None)
    _arrive(client, "owner-phone", _OWNER)
    _arrive(client, "alice-laptop", _ALICE)

    assert _events_of(app, "owner_arrived") == [{"type": "owner_arrived", "client_id": owners_client_id}]


def test_a_workspace_that_began_before_owner_arrivals_were_logged_never_writes_one(
    client: FlaskClient, app: Flask
) -> None:
    """Section 6: a workspace whose first boot left no ``log_owner_arrival`` (one an update brought to this build)
    writes no ``owner_arrived``, and its owner's first arrival settles that, so a mark that turns up later does not
    change it."""
    _arrive(client, "owner-laptop", None)
    (_shell(app).state_directory / LOG_OWNER_ARRIVAL_FILENAME).touch()
    _arrive(client, "owner-phone", _OWNER)

    assert _events_of(app, "owner_arrived") == []
    assert _shell(app).onboarding_facts.read().owner_arrival == OwnerArrival.NEVER_WRITTEN


def test_a_message_and_each_window_event_say_whether_their_client_is_the_owners(
    client: FlaskClient, app: Flask
) -> None:
    """Section 6: ``is_owner`` is true for the owner's client, false for a signed-in visitor's, and null for an
    event that names no client; a message's is the reporting app's word, null when it gave none."""
    owners = _arrive(client, "owner-laptop", None)["client_id"]
    bobs = _arrive(client, "bob-laptop", _BOB)["client_id"]
    bobs_desktop = _shell(app).active_desktop_of_client(bobs)
    by_owner = _open_window(client, "files", "/one/", client_id=owners).get_json()["window"]["id"]
    by_bob = client.post(
        f"/api/desktops/{bobs_desktop}/windows", json={"app": "files", "path": "/two/", "client_id": bobs}
    ).get_json()["window"]["id"]
    by_nobody = _op(client, "open", {"app": "files", "path": "/three/"}, None).get_json()["window_id"]
    for client_id, window_id in ((owners, by_owner), (bobs, by_bob)):
        assert _heartbeat_with_input(client, client_id, [{"window_id": window_id, "app": "files"}]).status_code == 200
    assert client.post(f"/api/desktops/home/windows/{by_owner}/close", json={"client_id": owners}).status_code == 204
    assert (
        client.post(f"/api/desktops/{bobs_desktop}/windows/{by_bob}/close", json={"client_id": bobs}).status_code
        == 204
    )
    assert client.post(f"/api/desktops/home/windows/{by_nobody}/close").status_code == 204
    for is_owner in (True, False, None):
        report = message_report(owners, "home", "chat", "agent-1", "hello", is_owner=is_owner)
        assert client.post("/api/client-activity", json=report.model_dump(mode="json")).status_code == 204
    older_senders = {name: value for name, value in report.model_dump(mode="json").items() if name != "is_owner"}
    assert client.post("/api/client-activity", json=older_senders).status_code == 204

    def owner_flags(event_type: str) -> list[tuple[str, bool | None]]:
        return [(event["client_id"], event["is_owner"]) for event in _events_of(app, event_type)]

    assert owner_flags("window_opened") == [(owners, True), (bobs, False), ("", None)]
    assert owner_flags("window_input") == [(owners, True), (bobs, False)]
    assert owner_flags("window_closed") == [(owners, True), (bobs, False), ("", None)]
    assert owner_flags("message") == [(owners, True), (owners, False), (owners, None), (owners, None)]


def _item_done(item_id: str) -> dict[str, str]:
    """A ``checklist_item_done`` as the shell writes it: the item, the checklist's app, and no client."""
    return {"type": "checklist_item_done", "client_id": "", "app": "onboarding-checklist", "item_id": item_id}


def _write_user_built_app(repo_root: Path, package: str, name: str) -> None:
    """A package under ``repo_root`` that its user scaffolded: one the root project does not list, with a manifest."""
    write_repo_file(repo_root, "pyproject.toml", '[project]\nname = "workspace"\nversion = "0.1.0"\n')
    write_repo_file(
        repo_root, f"system/apps/{package}/pyproject.toml", f'[project]\nname = "{name}"\nversion = "0.1.0"\n'
    )
    write_app_manifest(repo_root, package, f'name = "{name}"\ndisplay_name = "{name}"\nicon = "icon.svg"\n', True)


def test_an_onboarding_item_and_a_user_built_app_are_each_written_once_when_first_found(
    client: FlaskClient, app: Flask, tmp_path: Path
) -> None:
    """Section 6: a ``checklist_item_done`` for each onboarding item the first time the shell finds it done, and a
    ``user_app_built`` for each app the user built the first time the registry holds it as an app a person can
    open; a later look writes neither again."""
    shell = _shell(app)
    shell.record_onboarding_facts()
    assert _events_of(app, "checklist_item_done", "user_app_built") == []

    mark(Marker.SECOND_CHAT_STARTED)
    shell.record_onboarding_facts()
    shell.record_onboarding_facts()
    new_chat_done = _item_done("new_chat")
    assert _events_of(app, "checklist_item_done", "user_app_built") == [new_chat_done]

    # The app is on disk and registered while it is still a UI sketch, which is not yet an app a person can open.
    _write_user_built_app(tmp_path / "repo", "todo_list", "todo-list")
    write_two_app_registry(tmp_path, registry_row_toml("todo-list", "http://localhost:8123", is_internal=True))
    shell.inventory.reload_registry()
    assert _events_of(app, "checklist_item_done", "user_app_built") == [new_chat_done]

    # The registry change itself has the shell look: nothing else is called here.
    write_two_app_registry(tmp_path, registry_row_toml("todo-list", "http://localhost:8123"))
    shell.inventory.reload_registry()
    assert _events_of(app, "checklist_item_done", "user_app_built") == [
        new_chat_done,
        {"type": "user_app_built", "app": "todo-list"},
        _item_done("build_app"),
    ]

    # The app unregistered and registered again, and an arrival, find nothing new.
    write_two_app_registry(tmp_path)
    shell.inventory.reload_registry()
    write_two_app_registry(tmp_path, registry_row_toml("todo-list", "http://localhost:8123"))
    shell.inventory.reload_registry()
    _arrive(client, "owner-laptop", None)
    assert len(_events_of(app, "checklist_item_done", "user_app_built")) == 3
    assert json.loads((tmp_path / "state" / ONBOARDING_FACTS_FILENAME).read_text()) == {
        "version": 1,
        "done_item_ids": ["new_chat", "build_app"],
        "built_app_names": ["todo-list"],
        "owner_arrival": "never_written",
    }


def test_a_started_shell_writes_an_item_done_when_its_marker_is_set_and_one_found_done_as_a_client_arrives(
    client: FlaskClient, app: Flask
) -> None:
    """The shell watches the marker directory, so an item whose marker another program sets is written without
    anything asking the shell; and an arrival looks too, which covers a marker the watch did not see."""
    shell = _shell(app)
    mark(Marker.PERMISSION_REQUEST_FILED)
    _arrive(client, "owner-laptop", None)
    connect_data_done = _item_done("connect_data")
    assert _events_of(app, "checklist_item_done") == [connect_data_done]

    shell.start()
    try:
        mark(Marker.SECOND_CHAT_STARTED)
        wait_for(
            lambda: len(_events_of(app, "checklist_item_done")) == 2,
            timeout=10.0,
            error_message="the item was never written as done after its marker was set",
        )
    finally:
        shell.stop()

    assert _events_of(app, "checklist_item_done") == [
        connect_data_done,
        _item_done("new_chat"),
    ]


def test_each_provider_report_is_written_as_an_event_and_only_from_loopback(client: FlaskClient, app: Flask) -> None:
    """Section 6: the chat app's reports of the provider accounts, as counts and a lane; the provider page is left
    connected when an account is, skipped otherwise. A client the shell has never seen is not named."""
    _register_client(app, "c1", "home")
    signed_in = {"account_seq": 3, "credential_kind": "subscription"}
    reports: list[dict[str, Any]] = [
        {"kind": "provider_step_shown", "client_id": "c1", "account_count": 0},
        {"kind": "provider_connected", "lane": "anthropic", "is_new_account": True, "account_count": 1, **signed_in},
        {"kind": "provider_connected", "lane": "anthropic", "is_new_account": False, "account_count": 1, **signed_in},
        {"kind": "provider_step_done", "client_id": "c1", "account_count": 1},
        {"kind": "provider_disconnected", "lane": "anthropic", "account_count": 0, **signed_in},
        # A chat app from before the account's seq and credential kind were reported.
        {"kind": "provider_connected", "lane": "openai", "is_new_account": True, "account_count": 1},
        {"kind": "provider_step_done", "client_id": "a-client-nobody-arrived-as", "account_count": 0},
    ]
    for report in reports:
        assert client.post("/api/provider-activity", json=report).status_code == 204
    assert client.post("/api/provider-activity", json=reports[0], environ_base=_NOT_LOOPBACK).status_code == 403

    assert _events_of(
        app, "provider_step_shown", "provider_connected", "provider_step_done", "provider_disconnected"
    ) == [
        {"type": "provider_step_shown", "client_id": "c1", "connected_account_count": 0},
        {"type": "provider_connected", "lane": "anthropic", "is_new_account": True, "account_count": 1, **signed_in},
        {"type": "provider_connected", "lane": "anthropic", "is_new_account": False, "account_count": 1, **signed_in},
        {"type": "provider_step_done", "client_id": "c1", "outcome": "connected", "connected_account_count": 1},
        {"type": "provider_disconnected", "lane": "anthropic", "account_count": 0, **signed_in},
        {
            "type": "provider_connected",
            "lane": "openai",
            "is_new_account": True,
            "account_count": 1,
            "account_seq": 0,
            "credential_kind": "unknown",
        },
        {"type": "provider_step_done", "client_id": "", "outcome": "skipped", "connected_account_count": 0},
    ]


@pytest.mark.parametrize(
    "report",
    [
        pytest.param({"kind": "provider_renamed", "account_count": 1}, id="a kind this shell does not know"),
        pytest.param({"kind": "provider_connected", "account_count": 1}, id="a sign-in with no lane"),
        pytest.param(
            {"kind": "provider_connected", "lane": "my-own-provider", "account_count": 1}, id="a lane outside the set"
        ),
        pytest.param(
            {"kind": "provider_connected", "lane": "openai", "account_count": 1, "display": "someone@example.com"},
            id="an account's name",
        ),
        pytest.param({"kind": "provider_step_done", "account_count": -1}, id="a negative count"),
        pytest.param(
            {"kind": "provider_connected", "lane": "openai", "account_count": 1, "credential_kind": "oauth"},
            id="a credential kind outside the set",
        ),
        pytest.param(
            {"kind": "provider_connected", "lane": "openai", "account_count": 1, "account_seq": -1},
            id="a negative seq",
        ),
    ],
)
def test_a_provider_report_with_anything_outside_its_fixed_sets_is_refused_and_writes_nothing(
    client: FlaskClient, app: Flask, report: dict[str, Any]
) -> None:
    assert client.post("/api/provider-activity", json=report).status_code == 400
    assert _shell(app).activity.read_events() == []


def test_a_first_chat_pick_is_written_by_its_id_and_only_from_loopback(client: FlaskClient, app: Flask) -> None:
    """Section 6: the chat app's report of a suggestion picked in the first conversation, by the suggestion's id. A
    client the shell has never seen is not named, and a report that says nothing of the sender is written as
    ``null``."""
    _register_client(app, "c1", "home")
    reports: list[dict[str, Any]] = [
        {"suggestion_id": "start-learn", "client_id": "c1", "is_owner": True},
        {"suggestion_id": "idea-3", "client_id": "a-client-nobody-arrived-as", "is_owner": False},
        {"suggestion_id": "something-else"},
    ]
    for report in reports:
        assert client.post("/api/first-chat-activity", json=report).status_code == 204
    assert client.post("/api/first-chat-activity", json=reports[0], environ_base=_NOT_LOOPBACK).status_code == 403

    assert _events_of(app, "first_chat_suggestion_clicked") == [
        {"type": "first_chat_suggestion_clicked", "client_id": "c1", "suggestion_id": "start-learn", "is_owner": True},
        {"type": "first_chat_suggestion_clicked", "client_id": "", "suggestion_id": "idea-3", "is_owner": False},
        {
            "type": "first_chat_suggestion_clicked",
            "client_id": "",
            "suggestion_id": "something-else",
            "is_owner": None,
        },
    ]


@pytest.mark.parametrize(
    "report",
    [
        pytest.param({"suggestion_id": "Get ideas for what to make"}, id="the suggestion's words"),
        pytest.param({"suggestion_id": "generated-1"}, id="a generated next-step suggestion"),
        pytest.param({"suggestion_id": "build_app"}, id="a new-chat suggestion"),
        pytest.param({"suggestion_id": "idea-0"}, id="an idea before the first"),
        pytest.param({"client_id": "c1"}, id="no suggestion"),
        pytest.param({"suggestion_id": "show-ideas", "label": "Show me some ideas"}, id="the label beside the id"),
    ],
)
def test_a_first_chat_report_outside_the_fixed_set_is_refused_and_writes_nothing(
    client: FlaskClient, app: Flask, report: dict[str, Any]
) -> None:
    assert client.post("/api/first-chat-activity", json=report).status_code == 400
    assert _shell(app).activity.read_events() == []


def test_a_log_that_cannot_be_written_fails_no_close_and_no_report(client: FlaskClient, app: Flask) -> None:
    """The log is a record beside what happened: with a directory where its file goes, a window still closes and
    the onboarding and provider reports are still answered."""
    _register_client(app, "c1", "home")
    activity = _shell(app).activity
    activity.events_path.mkdir(parents=True)
    window = _open_window(client, "files", "/").get_json()["window"]["id"]

    assert client.post(f"/api/desktops/home/windows/{window}/close", json={"client_id": "c1"}).status_code == 204
    assert _desktop_windows(client) == []
    assert client.post("/api/onboarding-activity", json=_TOUR_REPORTS[0]).status_code == 204
    connected = {"kind": "provider_connected", "lane": "anthropic", "is_new_account": True, "account_count": 1}
    assert client.post("/api/provider-activity", json=connected).status_code == 204

    activity.events_path.rmdir()
    assert activity.read_events() == []


def test_client_activity_is_appended_with_its_desktop(client: FlaskClient, app: Flask) -> None:
    message = {
        "client_id": "c1",
        "desktop_id": "home",
        "kind": "message",
        "app": "chat",
        "key": "agent-1",
        "text": "hi",
    }
    assert client.post("/api/client-activity", json=message).status_code == 204
    assert client.post("/api/client-activity", json={**message, "kind": "view_switch"}).status_code == 400
    # A report is what the shell's pages send; a view and a device kind are refused.
    assert (
        client.post(
            "/api/client-activity",
            json={
                "client_id": "c1",
                "device_kind": "desktop",
                "view_id": "everything",
                "kind": "message",
                "app": "chat",
                "key": "agent-1",
            },
        ).status_code
        == 400
    )
    assert client.post("/api/client-activity", json=message, environ_base=_NOT_LOOPBACK).status_code == 403
    events = _shell(app).activity.read_events()
    assert [(event["type"], event["client_id"], event["desktop_id"]) for event in events] == [
        ("message", "c1", "home")
    ]
    assert events[0]["key"] == "agent-1" and events[0]["text"] == "hi"


# The tray's feed (the multiplayer spec, sections 6.4 and 6.5)


def _bubble_body(speaker: str) -> dict[str, Any]:
    return {
        "speaker": speaker,
        "chat_id": "agent-00000000000000000000000000000042",
        "chat_title": "Lounge",
        "text": "hi all",
        "message_id": "m-1",
        "mentions": ["user:user-josh-0001"],
        "kind": "message",
    }


def test_a_bubble_reaches_every_window_but_the_speakers_own_clients(
    client: FlaskClient, app: Flask, broadcaster: WebSocketBroadcaster
) -> None:
    """Bob's laptop arrived as Bob and the owner's as the owner (unshared, so under the synthetic key); Bob's bubble
    is sent to the owner's window and to a window that has not registered yet, and not to Bob's own."""
    bob_client_id = _arrive(client, "bob-laptop", _BOB_IDENTITY)["client_id"]
    _arrive(client, "owner-laptop", None)
    bobs = broadcaster.register()
    broadcaster.set_client_info(bobs, bob_client_id, "home")
    owners = broadcaster.register()
    broadcaster.set_client_info(owners, "owner-laptop", "home")
    unregistered = broadcaster.register()

    assert client.post("/api/bubbles", json=_bubble_body("user:user-bob-4471")).status_code == 204

    assert drain_messages(bobs) == []
    assert drain_messages(owners) == [{"type": "bubble", **_bubble_body("user:user-bob-4471")}]
    assert drain_messages(unregistered) == [{"type": "bubble", **_bubble_body("user:user-bob-4471")}]
    assert (
        client.post("/api/bubbles", json=_bubble_body("user:user-bob-4471"), environ_base=_NOT_LOOPBACK).status_code
        == 403
    )
    assert client.post("/api/bubbles", json={"speaker": "user:x"}).status_code == 400
    shouted = {**_bubble_body("user:user-bob-4471"), "kind": "shout"}
    assert client.post("/api/bubbles", json=shouted).status_code == 400


def test_the_chats_activity_is_kept_and_broadcast(
    client: FlaskClient, app: Flask, broadcaster: WebSocketBroadcaster
) -> None:
    window = broadcaster.register()
    report = {
        "chats": [
            {"chat_id": "agent-1", "title": "Main chat", "status": "working", "kind": "agent"},
            {"chat_id": "agent-2", "title": "Lounge", "status": "idle", "kind": "room"},
        ]
    }

    assert client.post("/api/chats-activity", json=report).status_code == 204

    assert drain_messages(window) == [{"type": "chats_activity", **report}]
    kept = state_of(app).shell.chats_activity.current()
    assert kept is not None and kept.model_dump(mode="json") == report
    assert client.post("/api/chats-activity", json=report, environ_base=_NOT_LOOPBACK).status_code == 403
    napping = {"chats": [{"chat_id": "x", "title": "", "status": "napping", "kind": "agent"}]}
    assert client.post("/api/chats-activity", json=napping).status_code == 400


# Section 5: stop and start


def test_a_preview_shell_refuses_only_the_verbs_that_reach_the_live_workspace(
    tmp_path: Path,
    broadcaster: WebSocketBroadcaster,
    fake_supervisor: FakeSupervisorServer,
) -> None:
    """Stop and start act on supervisord, which a preview shares with the live shell, and the copied registry
    names the live app of every sibling not previewed, so a preview refuses them and the embedder-message relay
    with a detail naming itself, touching no program and posting to no app. Opening a window edits the preview's
    own state copy, so it goes through, and the document says which kind of shell answered."""
    fake_supervisor.statename_by_program["files"] = "RUNNING"
    received: list[dict[str, Any]] = []
    with serve_app(message_handling_app(received, "/api/focus-chat", 200)) as handling_app:
        registry_path = write_two_app_registry(
            tmp_path,
            registry_row_toml("plain", "http://localhost:1", program="plain"),
            registry_row_toml(
                "buddy", handling_app.http_url, message_handlers=[("minds:focus-chat", "/api/focus-chat")]
            ),
        )
        inventory = build_inventory(registry_path, broadcaster, prober=probe_all_app_liveness)
        application = shell_application(tmp_path, inventory, broadcaster, is_preview=True)
        client = application.test_client()

        refusals = [
            client.post("/api/apps/plain/stop"),
            client.post("/api/apps/plain/start"),
            client.post("/api/apps/plain/quit"),
            client.post(
                "/api/embedder-messages",
                json={"type": "minds:focus-chat", "client_id": "c1", "payload": {"chatId": "agent-1"}},
            ),
        ]
    assert [refusal.status_code for refusal in refusals] == [403, 403, 403, 403]
    assert all("preview" in refusal.get_json()["detail"] for refusal in refusals)
    assert all(refusal.get_json()["routine"] is True for refusal in refusals)
    assert fake_supervisor.statename_by_program.get("plain") is None
    assert received == []
    _register_client(application, "c1", "home")
    assert _open_window(client, "terminal", "/new").status_code == 201
    assert client.get("/api/inventory").get_json()["is_preview"] is True


def test_stop_and_start_drive_the_supervised_program(
    tmp_path: Path,
    broadcaster: WebSocketBroadcaster,
    fake_supervisor: FakeSupervisorServer,
) -> None:
    fake_supervisor.statename_by_program["files"] = "RUNNING"
    fake_supervisor.statename_by_program["system_interface"] = "RUNNING"
    registry_path = write_two_app_registry(
        tmp_path,
        registry_row_toml(
            "system_interface",
            "http://localhost:8000",
            program="system_interface",
            is_critical=True,
        ),
        registry_row_toml("chat", "http://localhost:8000", program="system_interface"),
        registry_row_toml(
            "plain",
            "http://localhost:1",
        ),
    )
    inventory = build_inventory(registry_path, broadcaster, prober=probe_all_app_liveness)
    client = shell_application(tmp_path, inventory, broadcaster).test_client()

    stopped = client.post("/api/apps/files/stop")
    assert stopped.status_code == 200 and stopped.get_json() == {
        "name": "files",
        "is_running": False,
    }
    assert fake_supervisor.statename_by_program["files"] == "STOPPED"
    started = client.post("/api/apps/files/start")
    assert started.status_code == 200 and started.get_json() == {
        "name": "files",
        "is_running": True,
    }

    assert client.post("/api/apps/system_interface/stop").status_code == 400
    assert client.post("/api/apps/chat/stop").status_code == 400
    assert client.post("/api/apps/plain/stop").status_code == 400
    assert client.post("/api/apps/unknown/stop").status_code == 404


def test_a_start_past_the_wake_budget_is_a_502(client: FlaskClient, fake_supervisor: FakeSupervisorServer) -> None:
    """A start is a wake, and the budget counts wakes the app did not come up from: with no sweep to see the app
    RUNNING, the count past the budget is refused without asking supervisord."""
    fake_supervisor.statename_by_program["files"] = "STOPPED"
    for _ in range(WAKE_BUDGET_COUNT):
        assert client.post("/api/apps/files/start").status_code == 200
        assert fake_supervisor.statename_by_program["files"] == "RUNNING"
        fake_supervisor.statename_by_program["files"] = "STOPPED"

    refused = client.post("/api/apps/files/start")

    assert refused.status_code == 502
    assert "could not be started" in refused.get_json()["detail"]
    assert fake_supervisor.statename_by_program["files"] == "STOPPED"


def test_quit_closes_every_window_of_the_app_on_every_desktop_and_stops_it(
    tmp_path: Path,
    broadcaster: WebSocketBroadcaster,
    fake_supervisor: FakeSupervisorServer,
) -> None:
    fake_supervisor.statename_by_program["files"] = "RUNNING"
    fake_supervisor.statename_by_program["terminal"] = "RUNNING"
    registry_path = write_two_app_registry(
        tmp_path, registry_row_toml("chat", "http://localhost:8000", program="chat", is_critical=True)
    )
    inventory = build_inventory(registry_path, broadcaster, prober=probe_all_app_liveness)
    application = shell_application(tmp_path, inventory, broadcaster)
    client = application.test_client()
    _register_client(application, "c1", "home")
    assert client.post("/api/desktops", json={"name": "Work", "color": "#123456", "glyph": 1}).status_code == 201
    assert _open_window(client, "files", "/a/").status_code == 201
    assert _open_window(client, "files", "/b/").status_code == 201
    assert (
        client.post("/api/desktops/work/windows", json={"app": "files", "path": "/c/", "client_id": "c1"}).status_code
        == 201
    )
    assert _open_window(client, "terminal", "/?session=terminal-1").status_code == 201

    quit_answer = client.post("/api/apps/files/quit")

    assert quit_answer.status_code == 200 and quit_answer.get_json() == {"name": "files", "is_running": False}
    assert fake_supervisor.statename_by_program["files"] == "STOPPED"
    desktops = client.get("/api/desktops").get_json()["desktops"]
    assert [[window["app"] for window in desktop["windows"]] for desktop in desktops] == [["terminal"], []]
    # Quitting an app with no windows still stops it; a critical app is refused.
    fake_supervisor.statename_by_program["files"] = "RUNNING"
    assert client.post("/api/apps/files/quit").status_code == 200
    assert fake_supervisor.statename_by_program["files"] == "STOPPED"
    assert client.post("/api/apps/chat/quit").status_code == 400
    assert client.post("/api/apps/unknown/quit").status_code == 404


def test_an_unreachable_supervisord_is_a_502(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINDS_SUPERVISOR_SOCKET", str(tmp_path / "missing.sock"))
    client = shell_application(
        tmp_path,
        build_inventory(write_two_app_registry(tmp_path), broadcaster),
        broadcaster,
    ).test_client()
    assert client.post("/api/apps/files/stop").status_code == 502


# Section 5.5: clients and the inventory


def test_clients_and_the_inventory_document_are_served(client: FlaskClient, app: Flask) -> None:
    _register_client(app, "c1", "home")
    _record_client(app, "c2", "home")
    window = _open_window(client, "terminal", "/?session=terminal-1").get_json()["window"]

    clients = client.get("/api/clients").get_json()["clients"]
    assert [(entry["id"], entry["is_connected"], entry["active_desktop"], entry["entries"]) for entry in clients] == [
        ("c1", True, "home", {}),
        ("c2", False, "home", {}),
    ]

    document = client.get("/api/inventory").get_json()
    assert set(document) == {"is_preview", "workspace_name", "desktops", "shortcuts", "apps", "clients"}
    assert document["is_preview"] is False
    assert [desktop["id"] for desktop in document["desktops"]] == ["home"]
    assert [window["id"] for window in document["desktops"][0]["windows"]] == [window["id"]]
    assert {entry["name"]: entry["launch_paths"] for entry in document["apps"]} == {
        "terminal": [
            {
                "id": "new",
                "label": "New terminal",
                "path": "/new",
                "method": "GET",
                "params": ["workdir"],
                "presets": {},
                "text_param": None,
                "draft_param": None,
                "mention_param": None,
                "app_params": None,
            }
        ],
        "files": [
            {
                "id": "open",
                "label": "Files",
                "path": "/",
                "method": "GET",
                "params": [],
                "presets": {},
                "text_param": None,
                "draft_param": None,
                "mention_param": None,
                "app_params": None,
            }
        ],
    }
    by_id = {entry["id"]: entry for entry in document["clients"]}
    assert by_id["c1"]["active_desktop"] == "home" and by_id["c1"]["shown"] == [window["id"]]
    assert by_id["c1"]["is_connected"] is True
    # A recorded client with no layout of its own has nothing shown.
    assert by_id["c2"]["active_desktop"] == "home" and by_id["c2"]["shown"] == []
    assert by_id["c2"]["is_connected"] is False


def test_a_client_stored_on_a_desktop_that_does_not_exist_is_listed_on_the_first_one(
    client: FlaskClient, app: Flask
) -> None:
    """A record naming a desktop nothing holds (a deleted one, or a view a version-1 clients file recorded) reads
    as the first desktop from both client listings, so neither names a desktop a reader cannot find."""
    _record_client(app, "c-old", "everything")

    (listed,) = client.get("/api/clients").get_json()["clients"]
    (in_inventory,) = client.get("/api/inventory").get_json()["clients"]

    assert (listed["id"], listed["active_desktop"]) == ("c-old", "home")
    assert (in_inventory["id"], in_inventory["active_desktop"]) == ("c-old", "home")


# Section 8: the op route


def _record_shown(client: FlaskClient, client_id: str, window_id: str | None) -> Any:
    # From an address other than loopback, through a proxy: the phone's own page posts it.
    return client.post(
        f"/api/clients/{client_id}/shown",
        json={"window_id": window_id},
        headers=_PAGE_HEADERS,
        environ_base=_NOT_LOOPBACK,
    )


def test_a_client_records_what_its_phone_layout_shows_and_the_inventory_carries_it(
    client: FlaskClient, app: Flask
) -> None:
    _register_client(app, "c1", "home")
    _record_client(app, "c2", "home")
    first = _open_window(client, "terminal", "/?session=terminal-1").get_json()["window"]["id"]
    second = _open_window(client, "files", "/notes/").get_json()["window"]["id"]

    assert _record_shown(client, "c1", first).status_code == 200
    assert _record_shown(client, "c1", None).status_code == 200
    answer = _record_shown(client, "c1", second)

    assert answer.status_code == 200
    record = answer.get_json()
    assert set(record) == {
        "id",
        "active_desktop",
        "last_seen",
        "is_connected",
        "user_id",
        "participant",
        "entries",
        "shown_history",
        "desktop_revision",
        "viewport",
    }
    assert (record["id"], record["is_connected"], record["shown_history"]) == ("c1", True, [first, "home", second])
    document = client.get("/api/inventory").get_json()
    assert document["workspace_name"] == "Workspace"
    by_id = {entry["id"]: entry for entry in document["clients"]}
    assert by_id["c1"]["shown_history"] == [first, "home", second]
    assert by_id["c2"]["shown_history"] == []
    listed = {entry["id"]: entry for entry in client.get("/api/clients").get_json()["clients"]}
    assert listed["c1"]["shown_history"] == [first, "home", second]


def test_a_client_records_its_backdrop_size_and_the_listing_and_the_inventory_carry_it(
    client: FlaskClient, app: Flask
) -> None:
    """``POST /api/clients/<id>/viewport`` (the multiplayer spec, section 8.3): the desktop layout's backdrop size,
    kept on the record through the client's later reports; an unknown client is a 404, and a size that is not two
    positive numbers a 400."""
    _register_client(app, "c1", "home")
    _record_client(app, "c2", "home")

    answer = client.post(
        "/api/clients/c1/viewport",
        json={"width": 1440, "height": 823.5},
        headers=_PAGE_HEADERS,
        environ_base=_NOT_LOOPBACK,
    )
    assert answer.status_code == 200
    assert answer.get_json()["viewport"] == {"width": 1440.0, "height": 823.5}
    listed = {entry["id"]: entry for entry in client.get("/api/clients").get_json()["clients"]}
    assert listed["c1"]["viewport"] == {"width": 1440.0, "height": 823.5}
    assert listed["c2"]["viewport"] is None
    by_id = {entry["id"]: entry for entry in client.get("/api/inventory").get_json()["clients"]}
    assert by_id["c1"]["viewport"] == {"width": 1440.0, "height": 823.5}
    # A later report of the client keeps the size it reported.
    _register_client(app, "c1", "home")
    recorded = _shell(app).clients.get_client("c1")
    assert recorded is not None and recorded.viewport is not None
    assert (recorded.viewport.width, recorded.viewport.height) == (1440.0, 823.5)

    assert client.post("/api/clients/nobody/viewport", json={"width": 10, "height": 10}).status_code == 404
    assert client.post("/api/clients/c1/viewport", json={"width": 0, "height": 10}).status_code == 400
    assert client.post("/api/clients/c1/viewport", json={"width": 10}).status_code == 400
    recorded_after = _shell(app).clients.get_client("c1")
    assert recorded_after is not None and recorded_after.viewport == recorded.viewport


def test_recording_a_window_no_desktop_holds_or_an_unknown_client_is_a_404_and_records_nothing(
    client: FlaskClient, app: Flask
) -> None:
    _register_client(app, "c1", "home")
    window = _open_window(client, "terminal", "/?session=terminal-1").get_json()["window"]["id"]
    client.post(f"/api/desktops/home/windows/{window}/close")

    assert _record_shown(client, "c1", window).status_code == 404
    assert _record_shown(client, "c1", "win-00000000000000ff").status_code == 404
    assert _record_shown(client, "nobody", None).status_code == 404
    assert _record_shown(client, "c1", "not-a-window").status_code == 400
    assert client.post("/api/clients/c1/shown", json={}).status_code == 400
    recorded = _shell(app).clients.get_client("c1")
    assert recorded is not None and recorded.shown_history == ()


def test_the_owners_phone_layout_report_sets_the_marker_and_a_visitors_does_not(
    client: FlaskClient, app: Flask
) -> None:
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")

    visitors = client.post(
        "/api/clients/c2/shown",
        json={"window_id": None},
        headers=identity_headers(_BOB_IDENTITY),
        environ_base=_NOT_LOOPBACK,
    )

    assert visitors.status_code == 200
    assert not is_marked(Marker.PHONE_LAYOUT_USED)

    # A report the shell refuses records nothing, the owner's included.
    assert _record_shown(client, "c1", "win-00000000000000ff").status_code == 404
    assert not is_marked(Marker.PHONE_LAYOUT_USED)

    assert _record_shown(client, "c1", None).status_code == 200

    assert is_marked(Marker.PHONE_LAYOUT_USED)
    assert not is_marked(Marker.TOUR_FINISHED)


def test_every_way_a_window_closes_drops_it_from_every_clients_shown_history(
    client: FlaskClient, app: Flask, fake_supervisor: FakeSupervisorServer
) -> None:
    """A window leaves the histories by the close route, the close op, its app's quit, and its desktop's deletion;
    the rest of each history stays in its order."""
    fake_supervisor.statename_by_program["files"] = "RUNNING"
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    assert client.post("/api/desktops", json={"name": "Work", "color": "#123456", "glyph": 1}).status_code == 201
    by_route = _open_window(client, "terminal", "/?session=terminal-1").get_json()["window"]["id"]
    by_op = _open_window(client, "terminal", "/?session=terminal-2").get_json()["window"]["id"]
    by_quit = _open_window(client, "files", "/notes/").get_json()["window"]["id"]
    on_work = client.post(
        "/api/desktops/work/windows", json={"app": "terminal", "path": "/?session=terminal-3", "client_id": "c1"}
    ).get_json()["window"]["id"]
    kept = _open_window(client, "terminal", "/?session=terminal-4").get_json()["window"]["id"]
    for client_id in ("c1", "c2"):
        for window_id in (kept, by_route, by_op, None, by_quit, on_work):
            assert _record_shown(client, client_id, window_id).status_code == 200

    assert client.post(f"/api/desktops/home/windows/{by_route}/close").status_code == 204
    assert _op(client, "close", {"window": by_op, "client": "c1"}, None).status_code == 200
    assert client.post("/api/apps/files/quit").status_code == 200
    assert client.post("/api/desktops/work/delete").status_code == 200

    histories = {record.id: record.shown_history for record in _shell(app).clients.list_clients()}
    assert histories == {"c1": (kept, "home"), "c2": (kept, "home")}


def test_a_window_opened_minimized_is_placed_out_of_sight_for_its_client_and_nowhere_else(
    client: FlaskClient, app: Flask
) -> None:
    """The phone opens with ``minimized``: the window exists for everyone, the opening client holds it minimized on top
    of its stack, and every other client's layout is left without it, so it reads as minimized there too."""
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    laptops_window = _open_window(client, "terminal", "/?session=terminal-1", client_id="c2").get_json()["window"][
        "id"
    ]

    opened = _open_window(client, "files", "/notes/", client_id="c1", minimized=True)

    assert opened.status_code == 201
    window_id = opened.get_json()["window"]["id"]
    assert [window["id"] for window in _desktop_windows(client)] == [laptops_window, window_id]
    assert [(placement["window_id"], placement["is_minimized"]) for placement in _placements(client, "c1")] == [
        (window_id, True)
    ]
    assert [placement["window_id"] for placement in _placements(client, "c2")] == [laptops_window]
    shown = {entry["id"]: entry["shown"] for entry in client.get("/api/inventory").get_json()["clients"]}
    assert shown == {"c1": [], "c2": [laptops_window]}


def test_the_op_route_validates_its_input(client: FlaskClient) -> None:
    assert _op(client, "context", {}, _TERMINAL_REQUESTER).status_code == 200
    assert client.post("/api/layout/broadcast", json={"op": "context"}, environ_base=_NOT_LOOPBACK).status_code == 403
    assert _op(client, "explode", {}, _TERMINAL_REQUESTER).status_code == 400
    for retired in ("inspect", "views", "split", "move", "rename", "delete", "replace-url"):
        assert _op(client, retired, {}, _TERMINAL_REQUESTER).status_code == 400, retired
    assert client.post("/api/layout/broadcast", json={"op": "open", "args": []}).status_code == 400
    assert client.post("/api/layout/broadcast", data="{", content_type="application/json").status_code == 400
    # A requester that is not ``{app, marker}`` is refused, not dropped: dropped, the op would lose its
    # attribution and ``self`` would be reported as unset although the caller sent one.
    for malformed in ("app:chat?instance=agent-1", "chat:agent-1", 7, 0, False, [], {"app": "Bad Name"}):
        refused = client.post("/api/layout/broadcast", json={"op": "context", "requester": malformed})
        assert refused.status_code == 400, malformed
        assert "requester" in refused.get_json()["detail"]


def test_context_summarizes_every_client_from_the_log_and_the_live_registrations(
    client: FlaskClient, app: Flask
) -> None:
    shell = _shell(app)
    _register_client(app, "c1", "home")
    shell.activity.append_message(message_report("c1", "home", "chat", "agent-1", "hello"))
    # A second client that has connected and done nothing else: it has no event in the log.
    _register_client(app, "c9", "home")

    context = _op(client, "context", {}, _TERMINAL_REQUESTER).get_json()["clients"]
    assert [entry["client_id"] for entry in context] == ["c1", "c9"]
    assert context[0]["is_connected"] is True and context[0]["active_desktop"] == "home"
    assert (context[0]["recent_messages"][0]["app"], context[0]["recent_messages"][0]["key"]) == ("chat", "agent-1")
    assert context[1] == {
        "client_id": "c9",
        "active_desktop": "home",
        "last_seen": "",
        "is_connected": True,
        "recent_messages": [],
    }


def test_an_op_is_attributed_to_the_client_that_last_messaged_the_requesting_agent(
    client: FlaskClient, app: Flask
) -> None:
    """With several clients connected, the requester's own client is the one that last messaged its chat; an
    explicit ``client`` outranks that, and with neither there is no client to apply the op to."""
    shell = _shell(app)
    _register_client(app, "c1", "home")
    _register_client(app, "c7", "home")
    requester = {"app": "chat", "marker": "agent-1"}

    # An open settles on nobody with two clients and no message: it lands unplaced (see the unplaced test); a
    # per-client verb is refused outright.
    assert _op(client, "open", {"app": "files"}, requester).get_json()["client_id"] is None
    assert _op(client, "focus", {"window": "files"}, requester).status_code == 412

    shell.activity.append_message(message_report("c7", "home", "chat", "agent-1", "hello"))
    attributed = _op(client, "open", {"app": "files"}, requester)
    assert attributed.status_code == 200 and attributed.get_json()["client_id"] == "c7"
    assert _op(client, "open", {"app": "files"}, {"app": "chat", "marker": "agent-2"}).get_json()["client_id"] is None
    explicit = _op(client, "open", {"app": "files", "client": "c1"}, requester)
    assert explicit.status_code == 200 and explicit.get_json()["client_id"] == "c1"
    # A client id names a layout file, so one outside the id's alphabet is refused before any read.
    assert _op(client, "open", {"app": "files", "client": "../c1"}, requester).status_code == 400
    assert _op(client, "open", {"app": "files", "client": "ghost"}, requester).status_code == 404


def test_an_op_goes_to_the_one_connected_client_once_the_messaging_client_has_gone(
    client: FlaskClient, app: Flask
) -> None:
    """A user who messages a chat from one browser and then carries on in another (a phone's Safari tab and its
    home-screen app are two clients) sees the agent's window in the one they are using: the messaging client is
    passed over while it is not connected and one other client is, and targeted when no client, or several others,
    are connected."""
    shell = _shell(app)
    requester = {"app": "chat", "marker": "agent-1"}
    messaging_window = _register_client(app, "c7", "home")
    shell.activity.append_message(message_report("c7", "home", "chat", "agent-1", "build me a calculator"))
    shell.broadcaster.unregister(messaging_window)

    assert _op(client, "open", {"app": "files"}, requester).get_json()["client_id"] == "c7"

    _register_client(app, "c1", "home")
    assert _op(client, "open", {"app": "files"}, requester).get_json()["client_id"] == "c1"

    _register_client(app, "c2", "home")
    assert _op(client, "open", {"app": "files"}, requester).get_json()["client_id"] == "c7"


def test_a_gone_messaging_client_keeps_its_op_from_another_users_connected_client(
    client: FlaskClient, app: Flask
) -> None:
    """The owner messages a chat and leaves while a visitor is the only one connected: the visitor's screen is not
    where the owner is looking, so the op stays with the owner's client."""
    shell = _shell(app)
    requester = {"app": "chat", "marker": "agent-1"}
    owner_window = _register_client(app, "c7", "home")
    shell.activity.append_message(message_report("c7", "home", "chat", "agent-1", "build me a calculator"))
    shell.broadcaster.unregister(owner_window)
    _register_client(app, _arrive(client, "c-alice", _ALICE)["client_id"], "alice")

    assert _op(client, "open", {"app": "files"}, requester).get_json()["client_id"] == "c7"


def test_a_bare_app_requester_is_attributed_to_no_client(app: Flask) -> None:
    """A requester that names an app and no marker has no client that last messaged it: the log is not
    searched under a made-up key."""
    shell = _shell(app)
    _register_client(app, "c7", "home")
    shell.activity.append_message(message_report("c7", "home", "files", "None", "hello"))
    _register_client(app, "c1", "home")

    assert resolve_client(shell, None, OpRequester(app=AppName("files"), marker="")) is None


# Pinned windows (pinned-taskbar-entries plan sections 3.2 and 4.5)


def _pinned_shell(
    tmp_path: Path,
    broadcaster: WebSocketBroadcaster,
    *extra_rows: str,
    pin: tuple[str, str, str, str] = ("/", "plain", "linked", "bar"),
) -> Flask:
    """The shell over the two-app registry plus a ``buddy`` app pinned as ``pin`` (path, style, scope, default
    mode) and ``extra_rows``."""
    registry_path = write_two_app_registry(
        tmp_path, registry_row_toml("buddy", "http://localhost:7002", pin=pin), *extra_rows
    )
    return shell_application(tmp_path, build_inventory(registry_path, broadcaster), broadcaster)


def test_every_desktop_holds_one_pinned_window_per_pinned_app_and_a_new_desktop_is_born_with_one(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    # A connected window that has read nothing yet: the route's read below is the first, and reconciles.
    client_queue = _shell(app).broadcaster.register()
    _shell(app).broadcaster.set_client_info(client_queue, "c1", "home")

    (home,) = client.get("/api/desktops").get_json()["desktops"]
    (pinned,) = home["windows"]
    assert (pinned["app"], pinned["path"], pinned["is_pinned"], pinned["scope"]) == ("buddy", "/", True, "linked")
    assert pinned["title"] == ""
    # The owner's shortcuts the read seeded and the reconcile that created the window were each announced once,
    # after the read; a second read announces nothing.
    assert [message["type"] for message in drain_messages(client_queue)] == ["shortcuts_updated", "desktops_updated"]
    assert client.get("/api/desktops").get_json()["desktops"][0]["windows"] == [pinned]
    assert drain_messages(client_queue) == []
    # The inventory's app carries the pin.
    by_name = {entry["name"]: entry for entry in client.get("/api/inventory").get_json()["apps"]}
    assert by_name["buddy"]["pin"] == {"path": "/", "style": "plain", "scope": "linked", "default_mode": "bar"}
    assert by_name["files"]["pin"] is None

    created = client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4}).get_json()
    (born,) = created["windows"]
    assert born["app"] == "buddy" and born["is_pinned"] is True and born["id"] != pinned["id"]
    # An open at the home path with the default focus behaviour finds the pinned window.
    focused = _open_window(client, "buddy", "/")
    assert focused.status_code == 200 and focused.get_json() == {
        "window": pinned,
        "is_new": False,
        "has_no_desktop_window": False,
    }


def test_a_pinned_window_is_refused_a_close_by_the_route_and_by_the_op(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    (pinned,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]

    refused = client.post(f"/api/desktops/home/windows/{pinned['id']}/close")
    assert refused.status_code == 409 and "minimize" in refused.get_json()["detail"]
    op_refused = _op(client, "close", {"window": pinned["id"]}, _TERMINAL_REQUESTER)
    assert op_refused.status_code == 400 and "minimize" in op_refused.get_json()["detail"]
    assert [window["id"] for window in _desktop_windows(client)] == [pinned["id"]]
    # Minimizing is what the op offers instead, and an ordinary window still closes.
    minimized = _op(client, "minimize", {"window": pinned["id"]}, _TERMINAL_REQUESTER)
    assert minimized.get_json()["layout"]["placements"][-1]["is_minimized"] is True
    ordinary = _open_window(client, "buddy", "/?doc=2", if_present="new").get_json()["window"]
    assert client.post(f"/api/desktops/home/windows/{ordinary['id']}/close").status_code == 204


def test_an_app_registered_later_is_reconciled_on_the_next_read_and_a_withdrawn_pin_frees_its_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    registry_path = write_two_app_registry(tmp_path)
    inventory = build_inventory(registry_path, broadcaster)
    client = shell_application(tmp_path, inventory, broadcaster).test_client()
    assert client.get("/api/desktops").get_json()["desktops"][0]["windows"] == []

    write_two_app_registry(
        tmp_path, registry_row_toml("buddy", "http://localhost:7002", pin=("/", "plain", "linked", "bar"))
    )
    inventory.reload_registry()
    (pinned,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]
    assert pinned["app"] == "buddy" and pinned["is_pinned"] is True

    write_two_app_registry(tmp_path, registry_row_toml("buddy", "http://localhost:7002"))
    inventory.reload_registry()
    (freed,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]
    assert freed["id"] == pinned["id"] and freed["is_pinned"] is False
    assert client.post(f"/api/desktops/home/windows/{freed['id']}/close").status_code == 204


def test_pinned_names_the_requesters_pinned_window_for_navigate_and_restore(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """``pinned`` in a window argument is the requesting app's pinned window on the desktop, whatever path the client
    sees it at: a chat's auto-open navigates it for one client and restores it; an app with no pin gets a 404 and an
    op with no requester a 400."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    (pinned,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]
    requester = {"app": "buddy", "marker": ""}
    navigated = client.post(
        "/api/layout/broadcast",
        json={
            "op": "navigate",
            "args": {"window": "pinned", "path": "/?doc=7", "client": "c1"},
            "requester": requester,
        },
    )
    assert navigated.status_code == 200
    assert navigated.get_json()["window_id"] == pinned["id"]
    assert client.get("/api/placements/home?client=c1").get_json()["window_paths"][pinned["id"]]["path"] == "/?doc=7"
    restored = client.post(
        "/api/layout/broadcast",
        json={"op": "restore", "args": {"window": "pinned", "client": "c1"}, "requester": requester},
    )
    assert restored.status_code == 200
    (placement,) = client.get("/api/placements/home?client=c1").get_json()["placements"]
    assert (placement["window_id"], placement["is_minimized"]) == (pinned["id"], False)
    assert (
        client.post(
            "/api/layout/broadcast",
            json={
                "op": "restore",
                "args": {"window": "pinned", "client": "c1"},
                "requester": {"app": "files", "marker": ""},
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/layout/broadcast",
            json={"op": "restore", "args": {"window": "pinned", "client": "c1"}, "requester": None},
        ).status_code
        == 400
    )


def test_a_pinned_window_first_shows_at_the_pinned_frame_and_a_restore_writes_it_there(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A client that never placed the pinned window reads it at the pinned frame, minimized, below every stored
    placement; an agent's restore then writes that frame into the client's layout."""
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    (pinned,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]
    (placement,) = client.get("/api/placements/home?client=c1").get_json()["placements"]
    assert placement["window_id"] == pinned["id"]
    assert placement["is_minimized"] is True
    assert placement["frame"] == {"x": 0.05, "y": 0.05, "width": 0.9, "height": 0.9}
    answer = client.post(
        "/api/layout/broadcast",
        json={"op": "restore", "args": {"window": pinned["id"], "client": "c1"}, "requester": None},
    )
    assert answer.status_code == 200
    (written,) = client.get("/api/placements/home?client=c1").get_json()["placements"]
    assert written["is_minimized"] is False
    assert written["frame"] == {"x": 0.05, "y": 0.05, "width": 0.9, "height": 0.9}


def test_a_pinned_window_first_shows_centred_at_its_largest_size_on_a_large_backdrop(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """Each client reads the pinned window it never placed at the pinned frame for the backdrop it reported: one
    with room to spare centred at the largest size, one without at the pinned frame; an agent's restore then writes
    the frame that client read."""
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    assert client.post("/api/clients/c1/viewport", json={"width": 2800, "height": 2000}).status_code == 200
    assert client.post("/api/clients/c2/viewport", json={"width": 1200, "height": 708}).status_code == 200
    (pinned,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]
    centred = {"x": 0.25, "y": 0.25, "width": 0.5, "height": 0.5}
    (large,) = client.get("/api/placements/home?client=c1").get_json()["placements"]
    assert (large["frame"], large["is_minimized"]) == (centred, True)
    (small,) = client.get("/api/placements/home?client=c2").get_json()["placements"]
    assert small["frame"] == {"x": 0.05, "y": 0.05, "width": 0.9, "height": 0.9}
    answer = client.post(
        "/api/layout/broadcast",
        json={"op": "restore", "args": {"window": pinned["id"], "client": "c1"}, "requester": None},
    )
    assert answer.status_code == 200
    (written,) = client.get("/api/placements/home?client=c1").get_json()["placements"]
    assert (written["frame"], written["is_minimized"]) == (centred, False)


_CORNER_PANEL = WindowSettings(opens_at=WindowOpensAt.BOTTOM_LEFT, open_width=260, open_height=220)


def test_a_window_whose_app_declares_its_open_frame_opens_and_first_shows_there_for_each_clients_backdrop(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """Desktop contracts.md sections 4.2 and 5: an open places the window at its app's open frame for the opening
    client's backdrop; a client that never placed it reads it there for its own backdrop, minimized, and an agent's
    restore writes that frame; a client that reported no backdrop reads no placement for it."""
    registry_path = write_two_app_registry(
        tmp_path, registry_row_toml("panel", "http://localhost:7003", window=_CORNER_PANEL)
    )
    app = shell_application(tmp_path, build_inventory(registry_path, broadcaster), broadcaster)
    client = app.test_client()
    for client_id in ("c1", "c2", "c3"):
        _register_client(app, client_id, "home")
    assert client.post("/api/clients/c1/viewport", json={"width": 1000, "height": 800}).status_code == 200
    assert client.post("/api/clients/c2/viewport", json={"width": 1280, "height": 672}).status_code == 200

    window_id = _open_window(client, "panel", "/").get_json()["window"]["id"]

    c1_corner = open_frame(_CORNER_PANEL, BackdropSize(width=1000, height=800), 0).model_dump(mode="json")
    c2_corner = open_frame(_CORNER_PANEL, BackdropSize(width=1280, height=672), 0).model_dump(mode="json")
    (opened,) = _placements(client, "c1")
    assert (opened["window_id"], opened["frame"], opened["is_minimized"]) == (window_id, c1_corner, False)
    (first_read,) = _placements(client, "c2")
    assert (first_read["frame"], first_read["is_minimized"]) == (c2_corner, True)
    assert _op(client, "restore", {"window": window_id, "client": "c2"}, None).status_code == 200
    (written,) = _placements(client, "c2")
    assert (written["frame"], written["is_minimized"]) == (c2_corner, False)
    assert _placements(client, "c3") == []


def test_an_independent_window_keeps_a_path_per_client_and_its_shared_path_stays_the_home_path(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A report on an independent window is stored for the reporting client alone, announced to that client with
    a shell-minted save id, and answered as that client sees the window; the shared record keeps the home path
    and an empty title, another client sees its own path (or the home path), and ``navigate`` moves one client."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    first_queue = _register_client(app, "c1", "home")
    second_queue = _register_client(app, "c2", "home")
    (pinned,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]
    assert pinned["scope"] == "independent"
    drain_messages(first_queue)
    drain_messages(second_queue)

    located = client.post(
        f"/api/desktops/home/windows/{pinned['id']}/location",
        json={"client_id": "c1", "path": "/?doc=1", "title": "First"},
    )
    assert located.status_code == 200
    assert (located.get_json()["path"], located.get_json()["title"]) == ("/?doc=1", "First")
    shared = client.get("/api/desktops").get_json()["desktops"][0]["windows"][0]
    assert (shared["path"], shared["title"]) == ("/", "")
    # What each client shows rides beside the shared record, for a reader of the shell's windows.
    assert pinned["client_paths"] == {}
    assert shared["client_paths"] == {"c1": "/?doc=1"}
    assert located.get_json()["client_paths"] == {"c1": "/?doc=1"}
    # The reporting client's windows are told through placements_updated naming that client (which, as with every
    # layout write, every window hears and only that client's apply); the shared desktops are not re-announced.
    announced = drain_messages(first_queue)
    assert [(message["type"], message["client_id"]) for message in announced] == [("placements_updated", "c1")]
    assert announced[0]["save_id"].startswith("save-")
    assert [(message["type"], message["client_id"]) for message in drain_messages(second_queue)] == [
        ("placements_updated", "c1")
    ]
    layout = client.get("/api/placements/home?client=c1").get_json()
    assert layout["window_paths"] == {pinned["id"]: {"path": "/?doc=1", "title": "First"}}
    assert layout["updated_at"] is None
    assert client.get("/api/placements/home?client=c2").get_json()["window_paths"] == {}
    # The same report again is silent.
    client.post(
        f"/api/desktops/home/windows/{pinned['id']}/location",
        json={"client_id": "c1", "path": "/?doc=1", "title": "First"},
    )
    assert drain_messages(first_queue) == []
    # A report without a client is refused.
    assert (
        client.post(
            f"/api/desktops/home/windows/{pinned['id']}/location", json={"path": "/x", "title": ""}
        ).status_code
        == 400
    )

    # ``navigate`` writes the target client's path and keeps its title; the other client is untouched.
    navigated = _op(client, "navigate", {"window": pinned["id"], "path": "/?doc=2", "client": "c1"}, None)
    assert navigated.status_code == 200
    assert navigated.get_json()["layout"]["window_paths"] == {pinned["id"]: {"path": "/?doc=2", "title": "First"}}
    assert navigated.get_json()["desktop"]["windows"][0]["path"] == "/"
    assert [message["type"] for message in drain_messages(first_queue)] == ["placements_updated"]
    assert client.get("/api/placements/home?client=c2").get_json()["window_paths"] == {}
    drain_messages(second_queue)
    # A linked window still moves for everyone through the same route.
    linked = _open_window(client, "terminal", "/?session=t1").get_json()["window"]
    client.post(
        f"/api/desktops/home/windows/{linked['id']}/location",
        json={"client_id": "c2", "path": "/?session=t2", "title": "Two"},
    )
    assert [window["path"] for window in _desktop_windows(client)] == ["/", "/?session=t2"]
    assert "desktops_updated" in [message["type"] for message in drain_messages(first_queue)]

    # ``self`` looks for the requester's marker in the window's path as the target client sees it: c1's own
    # path carries it, c2's (the home path) does not.
    requester = {"app": "buddy", "marker": "2"}
    focused = _op(client, "focus", {"window": "self", "client": "c1"}, requester)
    assert focused.status_code == 200 and focused.get_json()["window_id"] == pinned["id"]
    assert _op(client, "focus", {"window": "self", "client": "c2"}, requester).status_code == 404
    drain_messages(first_queue)
    assert _op(client, "refresh", {"window": "self", "client": "c1"}, requester).status_code == 200
    (refresh,) = [message for message in drain_messages(first_queue) if message["type"] == "layout_op"]
    assert (refresh["args"], refresh["target_client_id"]) == ({"window": pinned["id"]}, "c1")


def test_a_clients_stored_paths_on_other_desktops_survive_a_report(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A client's window-paths file spans every desktop: a report on one desktop's independent pinned window keeps
    the same client's stored path for another desktop's, and each layout answers its own desktop's entry."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    (home_pinned,) = client.get("/api/desktops").get_json()["desktops"][0]["windows"]
    created = client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4}).get_json()
    (research_pinned,) = created["windows"]

    for desktop_id, window_id, doc in (("home", home_pinned["id"], 1), ("research", research_pinned["id"], 2)):
        client.post(
            f"/api/desktops/{desktop_id}/windows/{window_id}/location",
            json={"client_id": "c1", "path": f"/?doc={doc}", "title": f"Doc {doc}"},
        )
    assert client.get("/api/placements/home?client=c1").get_json()["window_paths"] == {
        home_pinned["id"]: {"path": "/?doc=1", "title": "Doc 1"}
    }
    assert client.get("/api/placements/research?client=c1").get_json()["window_paths"] == {
        research_pinned["id"]: {"path": "/?doc=2", "title": "Doc 2"}
    }


def test_a_clients_entry_presentation_is_written_announced_to_that_client_and_checked_against_the_pin(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "avatar", "linked", "floating"))
    client = app.test_client()
    first_queue = _register_client(app, "c1", "home")
    second_queue = _register_client(app, "c2", "home")
    drain_messages(first_queue)
    drain_messages(second_queue)

    written = client.post(
        "/api/clients/c1/entries/buddy",
        json={"mode": "floating", "style": "avatar", "position": {"x": 0.25, "y": 0.5}},
    )
    assert written.status_code == 200
    assert written.get_json()["entries"] == {
        "buddy": {"mode": "floating", "style": "avatar", "position": {"x": 0.25, "y": 0.5}, "is_window_shown": True}
    }
    assert written.get_json()["is_connected"] is True
    assert drain_messages(first_queue) == [
        {
            "type": "client_entries_changed",
            "client_id": "c1",
            "entries": {
                "buddy": {
                    "mode": "floating",
                    "style": "avatar",
                    "position": {"x": 0.25, "y": 0.5},
                    "is_window_shown": True,
                }
            },
        }
    ]
    assert drain_messages(second_queue) == []
    listed = {entry["id"]: entry for entry in client.get("/api/clients").get_json()["clients"]}
    assert "buddy" in listed["c1"]["entries"] and listed["c2"]["entries"] == {}
    # The plain style is always on offer; a style the pin does not declare, an unpinned app, an unknown app, a
    # position outside the backdrop, and an unknown client are refused.
    plain = client.post("/api/clients/c1/entries/buddy", json={"mode": "bar", "style": "plain", "position": None})
    assert plain.status_code == 200 and plain.get_json()["entries"]["buddy"]["mode"] == "bar"
    assert (
        client.post(
            "/api/clients/c1/entries/buddy", json={"mode": "bar", "style": "dot", "position": None}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/clients/c1/entries/files", json={"mode": "bar", "style": "plain", "position": None}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/clients/c1/entries/nope", json={"mode": "bar", "style": "plain", "position": None}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/clients/c1/entries/buddy",
            json={"mode": "floating", "style": "plain", "position": {"x": 1.5, "y": 0}},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/clients/ghost/entries/buddy", json={"mode": "bar", "style": "plain", "position": None}
        ).status_code
        == 404
    )


# The desktop routes (desktop contracts.md section 5)


# The standard set the two-app registry seeds the workspace owner with, as the routes answer it.
_TERMINAL_SHORTCUT = {
    "target": {"kind": "launch", "app": "terminal", "launch": "new"},
    "mode": "new",
    "cell": {"column": 0, "row": 0},
    "app_display_name": "Terminal",
    "launch_label": "New terminal",
}
_FILES_SHORTCUT = {
    "target": {"kind": "launch", "app": "files", "launch": "open"},
    "mode": "focus",
    "cell": {"column": 1, "row": 0},
    "app_display_name": "Files",
    "launch_label": "Files",
}


def _as_request(shortcut: dict[str, Any]) -> dict[str, Any]:
    """The body a shortcut is set with: its target, mode, and cell, without the names only an answer carries."""
    return {key: shortcut[key] for key in ("target", "mode", "cell")}


def test_the_default_desktop_and_the_owners_shortcuts_are_seeded_from_the_registry_on_the_first_read(
    client: FlaskClient,
) -> None:
    desktops = client.get("/api/desktops").get_json()["desktops"]
    assert [desktop["id"] for desktop in desktops] == ["home"]
    (home,) = desktops
    assert home["name"] == "Home" and home["wallpaper"] is None and "sharing" not in home
    assert home["windows"] == []
    # A desktop carries no shortcuts: they are its owner's, answered by the shortcut routes.
    assert "shortcuts" not in home
    assert client.get("/api/shortcuts/me").get_json() == {
        "person": "owner",
        "shortcuts": [_TERMINAL_SHORTCUT, _FILES_SHORTCUT],
    }


def test_desktops_are_created_settled_papered_and_deleted(client: FlaskClient, app: Flask) -> None:
    shell = _shell(app)
    client_queue = _register_client(app, "c1", "home")
    created = client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    assert created.status_code == 201
    assert created.get_json()["id"] == "research" and "shortcuts" not in created.get_json()
    assert client.post("/api/desktops", json={"name": "research!", "color": "#12B5A5", "glyph": 4}).status_code == 409
    assert client.post("/api/desktops", json={"name": "Bad", "color": "red", "glyph": 4}).status_code == 400
    assert client.post("/api/desktops", json={"name": "Bad", "glyph": GLYPH_COUNT}).status_code == 400
    settled = client.post(
        "/api/desktops/research/settings", json={"name": "Research 2", "color": "#222222", "glyph": 2}
    )
    assert settled.status_code == 200 and settled.get_json()["name"] == "Research 2"
    # The desktops phase renames alone (the multiplayer spec, S7): the colour and glyph stay as written.
    renamed = client.post("/api/desktops/research/settings", json={"name": "Research 3"})
    assert renamed.status_code == 200
    assert (renamed.get_json()["name"], renamed.get_json()["color"], renamed.get_json()["glyph"]) == (
        "Research 3",
        "#222222",
        2,
    )
    # A create with no colour or glyph takes the next free glyph and its colour, and the owner's desktop no owner.
    plain = client.post("/api/desktops", json={"name": "Plain"})
    assert plain.status_code == 201
    assert (plain.get_json()["glyph"], plain.get_json()["owner"]) == (1, None)
    assert plain.get_json()["color"] == DESKTOP_GLYPH_COLORS[1]
    assert client.post("/api/desktops/plain/delete").status_code == 200
    assert (
        client.post("/api/desktops/missing/settings", json={"name": "x", "color": "#222222", "glyph": 2}).status_code
        == 404
    )

    # A desktop's own theme rides on its wire record; null wears the workspace's default.
    themes_root = shell.repo_root / BUILTIN_THEMES_DIRECTORY
    write_standard_theme(shell.repo_root)
    write_test_theme(themes_root, "mac-classic", '[data-part="window-frame"] { border: 1px solid #000000; }\n')
    assert settled.get_json()["theme"] is None
    drain_messages(client_queue)
    themed = client.post("/api/desktops/research/theme", json={"theme": "mac-classic"})
    assert themed.status_code == 200 and themed.get_json()["theme"] == "mac-classic"
    # Every window hears it, so each one showing the desktop re-themes.
    updates = [message for message in drain_messages(client_queue) if message["type"] == "desktops_updated"]
    assert updates and {desktop["id"]: desktop for desktop in updates[-1]["desktops"]}["research"]["theme"] == (
        "mac-classic"
    )
    listed = {desktop["id"]: desktop for desktop in client.get("/api/desktops").get_json()["desktops"]}
    assert listed["research"]["theme"] == "mac-classic"
    assert client.post("/api/desktops/research/theme", json={"theme": "beos"}).status_code == 400
    assert client.post("/api/desktops/research/theme", json={"theme": None}).get_json()["theme"] is None
    assert client.post("/api/desktops/missing/theme", json={"theme": "standard"}).status_code == 404

    # A wallpaper must exist to be set; file wallpapers are whatever sits in the wallpapers directory.
    unknown = client.post("/api/desktops/research/wallpaper", json={"wallpaper": {"kind": "bundled", "name": "nope"}})
    assert unknown.status_code == 404
    shell.wallpaper_files_directory.mkdir(parents=True)
    (shell.wallpaper_files_directory / "mine.png").write_bytes(b"png")
    bundled_directory = state_of(app).static_directory / BUNDLED_WALLPAPERS_DIRNAME
    bundled_directory.mkdir(parents=True)
    (bundled_directory / "dawn.png").write_bytes(b"png")
    # The bundled wallpapers beside the frontend bundle come first, then the wallpapers directory's files.
    assert client.get("/api/wallpapers").get_json() == {
        "wallpapers": [
            {"kind": "bundled", "name": "dawn", "url": "/wallpapers/bundled/dawn"},
            {"kind": "file", "name": "mine", "url": "/wallpapers/file/mine"},
        ]
    }
    papered = client.post("/api/desktops/research/wallpaper", json={"wallpaper": {"kind": "file", "name": "mine"}})
    assert papered.status_code == 200 and papered.get_json()["wallpaper"] == {"kind": "file", "name": "mine"}
    assert client.get("/wallpapers/file/mine").status_code == 200
    assert client.get("/wallpapers/bundled/dawn").status_code == 200
    missing = client.get("/wallpapers/file/nope")
    assert missing.status_code == 404 and "nope" in missing.get_json()["detail"]
    assert client.get("/wallpapers/odd/mine").status_code == 404
    assert client.post("/api/desktops/research/wallpaper", json={"wallpaper": None}).get_json()["wallpaper"] is None

    # Deleting a desktop moves the clients on it to the fallback; the last desktop is refused.
    shell.set_client_active_desktop(ClientId("c1"), DesktopId("research"))
    deleted = client.post("/api/desktops/research/delete")
    assert deleted.status_code == 200 and deleted.get_json() == {"fallback_desktop_id": "home"}
    recorded = shell.clients.get_client("c1")
    assert recorded is not None and recorded.active_desktop == "home"
    assert client.post("/api/desktops/research/delete").status_code == 404
    assert client.post("/api/desktops/home/delete").status_code == 409
    types = [message["type"] for message in drain_messages(client_queue)]
    assert "desktops_updated" in types and "active_desktop_changed" in types


# The shortcut routes (the per-person desktop icons plan): the requester's own list


def _own_shortcuts(client: FlaskClient, identity: RequestIdentity | None) -> dict[str, Any]:
    """What ``GET /api/shortcuts/me`` answers the requester: the workspace owner for no identity."""
    response = client.get("/api/shortcuts/me", headers={} if identity is None else identity_headers(identity))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def test_the_requesters_own_shortcuts_are_set_moved_and_removed(client: FlaskClient, app: Flask) -> None:
    client_queue = _register_client(app, "c1", "home")
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    drain_messages(client_queue)

    # A launch path the app does not declare is refused; set replaces in place; move displaces.
    bad_shortcut = {
        "target": {"kind": "launch", "app": "terminal", "launch": "open"},
        "mode": "new",
        "cell": {"column": 1, "row": 1},
    }
    assert client.post("/api/shortcuts/me", json=bad_shortcut).status_code == 400
    assert client.post("/api/shortcuts/me/move", json={"app": "files", "launch": "open"}).status_code == 400
    assert client.post("/api/shortcuts/me/remove", json={"app": "files"}).status_code == 400
    assert drain_messages(client_queue) == []
    flipped = client.post(
        "/api/shortcuts/me",
        json={
            "target": {"kind": "launch", "app": "terminal", "launch": "new"},
            "mode": "focus",
            "cell": {"column": 2, "row": 2},
        },
    )
    assert flipped.status_code == 200
    moved_terminal = {**_TERMINAL_SHORTCUT, "mode": "focus", "cell": {"column": 2, "row": 2}}
    assert flipped.get_json() == {"person": "owner", "shortcuts": [moved_terminal, _FILES_SHORTCUT]}
    moved = client.post(
        "/api/shortcuts/me/move", json={"app": "files", "launch": "open", "cell": {"column": 2, "row": 2}}
    )
    assert moved.get_json()["person"] == "owner"
    assert {entry["target"]["app"]: entry["cell"] for entry in moved.get_json()["shortcuts"]} == {
        "files": {"column": 2, "row": 2},
        "terminal": {"column": 1, "row": 2},
    }
    removed = client.post("/api/shortcuts/me/remove", json={"app": "files", "launch": "open"})
    assert removed.status_code == 200
    assert [entry["target"]["app"] for entry in removed.get_json()["shortcuts"]] == ["terminal"]
    assert _own_shortcuts(client, None) == removed.get_json()
    # Each edit told every window every person's shortcuts; no desktop changed, so none was announced.
    told = drain_messages(client_queue)
    assert [message["type"] for message in told] == ["shortcuts_updated"] * 3
    assert told[-1]["shortcuts"] == {"owner": removed.get_json()["shortcuts"]}
    # An edit that changes nothing answers the list and tells nobody.
    again = client.post("/api/shortcuts/me/remove", json={"app": "files", "launch": "open"})
    assert again.status_code == 200 and again.get_json() == removed.get_json()
    assert drain_messages(client_queue) == []
    # The list is the person's, not a desktop's: no desktop holds one, on any listing.
    assert all("shortcuts" not in desktop for desktop in client.get("/api/desktops").get_json()["desktops"])


def test_the_shortcut_routes_act_on_the_requester_and_on_nobody_else(client: FlaskClient, app: Flask) -> None:
    """The owner and a visiting user each read and edit their own list through the same four routes."""
    client_queue = _register_client(app, "c-owner", "home")
    _arrive(client, "alice-laptop", _ALICE)
    alice = identity_headers(_ALICE)
    seeded = [_TERMINAL_SHORTCUT, _FILES_SHORTCUT]
    assert _own_shortcuts(client, None) == {"person": "owner", "shortcuts": seeded}
    assert _own_shortcuts(client, _ALICE) == {"person": "user:user-alice", "shortcuts": seeded}
    drain_messages(client_queue)

    newer_files = {**_FILES_SHORTCUT, "mode": "new", "cell": {"column": 4, "row": 3}}
    set_by_alice = client.post("/api/shortcuts/me", json=_as_request(newer_files), headers=alice)
    moved_by_alice = client.post(
        "/api/shortcuts/me/move",
        json={"app": "terminal", "launch": "new", "cell": {"column": 4, "row": 3}},
        headers=alice,
    )
    removed_by_owner = client.post("/api/shortcuts/me/remove", json={"app": "terminal", "launch": "new"})

    assert set_by_alice.get_json() == {"person": "user:user-alice", "shortcuts": [_TERMINAL_SHORTCUT, newer_files]}
    alices = moved_by_alice.get_json()["shortcuts"]
    assert moved_by_alice.get_json()["person"] == "user:user-alice"
    assert {entry["target"]["app"]: entry["cell"] for entry in alices} == {
        "terminal": {"column": 4, "row": 3},
        "files": {"column": 3, "row": 3},
    }
    assert removed_by_owner.get_json() == {"person": "owner", "shortcuts": [_FILES_SHORTCUT]}
    assert _own_shortcuts(client, _ALICE) == {"person": "user:user-alice", "shortcuts": alices}
    assert _own_shortcuts(client, None) == {"person": "owner", "shortcuts": [_FILES_SHORTCUT]}
    # Every window is told every person's list after each edit, so a viewer of her desktop follows hers live.
    told = [message for message in drain_messages(client_queue) if message["type"] == "shortcuts_updated"]
    assert [sorted(message["shortcuts"]) for message in told] == [["owner", "user:user-alice"]] * 3
    assert told[-1]["shortcuts"] == {"owner": [_FILES_SHORTCUT], "user:user-alice": alices}
    # The workspace owner is one person under either of their keys.
    assert _own_shortcuts(client, _OWNER) == {"person": "owner", "shortcuts": [_FILES_SHORTCUT]}
    restored = client.post("/api/shortcuts/me", json=_as_request(_TERMINAL_SHORTCUT), headers=identity_headers(_OWNER))
    assert restored.get_json() == {"person": "owner", "shortcuts": [_FILES_SHORTCUT, _TERMINAL_SHORTCUT]}
    assert _own_shortcuts(client, None) == restored.get_json()
    assert sorted(_shell(app).shortcuts.list_shortcuts()) == ["owner", "user:user-alice"]


def test_a_requester_with_no_list_is_answered_the_owners_and_their_first_edit_starts_their_own(
    client: FlaskClient,
) -> None:
    """A visiting user who has changed nothing holds no list (arriving gives them none) and is answered what their
    backdrop draws, the workspace owner's shortcuts as they stand at each read; an edit from that state writes their
    own list and leaves the owner's as it was, and the owner's later changes no longer reach them."""
    bob = identity_headers(_BOB)
    seeded = [_TERMINAL_SHORTCUT, _FILES_SHORTCUT]
    _arrive(client, "bob-laptop", _BOB)
    assert _own_shortcuts(client, _BOB) == {"person": "user:user-bob", "shortcuts": seeded}
    assert set(client.get("/api/inventory").get_json()["shortcuts"]) == {"owner"}
    # He follows the owner's changes while he has none of his own.
    moved_files = {**_FILES_SHORTCUT, "cell": {"column": 5, "row": 2}}
    moved_by_owner = client.post(
        "/api/shortcuts/me/move", json={"app": "files", "launch": "open", "cell": moved_files["cell"]}
    )
    assert moved_by_owner.get_json() == {"person": "owner", "shortcuts": [_TERMINAL_SHORTCUT, moved_files]}
    assert _own_shortcuts(client, _BOB) == {"person": "user:user-bob", "shortcuts": [_TERMINAL_SHORTCUT, moved_files]}
    assert set(client.get("/api/inventory").get_json()["shortcuts"]) == {"owner"}

    removed = client.post("/api/shortcuts/me/remove", json={"app": "terminal", "launch": "new"}, headers=bob)

    assert removed.get_json() == {"person": "user:user-bob", "shortcuts": [moved_files]}
    assert _own_shortcuts(client, _BOB) == removed.get_json()
    assert _own_shortcuts(client, None) == moved_by_owner.get_json()
    assert set(client.get("/api/inventory").get_json()["shortcuts"]) == {"owner", "user:user-bob"}
    # From then on his list is his own, whatever the owner does to theirs.
    removed_by_owner = client.post("/api/shortcuts/me/remove", json={"app": "files", "launch": "open"})
    assert removed_by_owner.get_json() == {"person": "owner", "shortcuts": [_TERMINAL_SHORTCUT]}
    assert _own_shortcuts(client, _BOB) == removed.get_json()


def test_the_per_desktop_shortcut_routes_are_gone(client: FlaskClient) -> None:
    """A page left open across the update cannot edit shortcuts until it is reloaded: the routes it calls answer as
    any path the shell has no route for does, and change nothing."""
    before = _own_shortcuts(client, None)
    shortcut = _as_request({**_FILES_SHORTCUT, "mode": "new"})

    assert client.post("/api/desktops/home/shortcuts", json=shortcut).status_code == 405
    moved = client.post(
        "/api/desktops/home/shortcuts/move", json={"app": "files", "launch": "open", "cell": {"column": 3, "row": 1}}
    )
    assert moved.status_code == 405
    removed = client.post("/api/desktops/home/shortcuts/remove", json={"app": "files", "launch": "open"})
    assert removed.status_code == 405
    assert client.post("/api/definitely-not-a-route", json=shortcut).status_code == 405
    assert client.get("/api/desktops/home/shortcuts").status_code == 404

    assert _own_shortcuts(client, None) == before


def test_the_inventory_carries_every_persons_shortcuts_and_none_on_a_desktop(client: FlaskClient, app: Flask) -> None:
    _register_client(app, "c-owner", "home")
    _arrive(client, "alice-laptop", _ALICE)
    client.post(
        "/api/shortcuts/me/remove", json={"app": "terminal", "launch": "new"}, headers=identity_headers(_ALICE)
    )

    document = client.get("/api/inventory").get_json()
    by_op = _op(client, "desktops", {}, None).get_json()

    expected = {"owner": [_TERMINAL_SHORTCUT, _FILES_SHORTCUT], "user:user-alice": [_FILES_SHORTCUT]}
    assert document["shortcuts"] == expected and by_op["shortcuts"] == expected
    assert [desktop["id"] for desktop in document["desktops"]] == ["home", "alice"]
    assert all("shortcuts" not in desktop for desktop in (*document["desktops"], *by_op["desktops"]))


def _receive_until(ws: simple_websocket.Client, message_type: str) -> dict[str, Any]:
    """The next message of ``message_type`` the socket delivers, the ones before it read past."""
    for _ in range(_MOST_MESSAGES_READ_PAST):
        raw = ws.receive(timeout=_WS_RECEIVE_TIMEOUT)
        assert raw is not None, f"the socket delivered no {message_type}"
        message = json.loads(raw)
        if message["type"] == message_type:
            return message
    raise AssertionError(f"no {message_type} among the socket's next {_MOST_MESSAGES_READ_PAST} messages")


@pytest.mark.flaky
@pytest.mark.timeout(15)
def test_a_window_is_sent_every_persons_shortcuts_when_it_connects_and_after_each_edit(
    client: FlaskClient, app: Flask
) -> None:
    """A viewer of somebody else's desktop draws that person's shortcuts, so a window takes every list with its
    first load, right after the desktops, and again after any change. A visitor's arrival changes no list (they are
    shown the owner's until they change theirs), so it sends none."""
    _arrive(client, "alice-laptop", _ALICE)
    alices_edit = client.post(
        "/api/shortcuts/me/remove", json={"app": "terminal", "launch": "new"}, headers=identity_headers(_ALICE)
    )
    seeded = [_TERMINAL_SHORTCUT, _FILES_SHORTCUT]
    with serve_app(app) as served:
        ws = open_ws(served, "/api/ws")
        try:
            first_load = [json.loads(ws.receive(timeout=_WS_RECEIVE_TIMEOUT)) for _ in range(3)]
            _receive_until(ws, "resource_gauge_changed")
            _arrive(client, "bob-laptop", _BOB)
            bobs_edit = client.post(
                "/api/shortcuts/me/remove", json={"app": "files", "launch": "open"}, headers=identity_headers(_BOB)
            )
            # The first shortcuts the window is sent after its load: Bob's arrival, before his edit, sent none.
            after_edit = _receive_until(ws, "shortcuts_updated")
        finally:
            close_ws(ws)

    assert alices_edit.status_code == 200 and bobs_edit.status_code == 200
    assert [message["type"] for message in first_load] == ["apps_updated", "desktops_updated", "shortcuts_updated"]
    assert all("shortcuts" not in desktop for desktop in first_load[1]["desktops"])
    assert first_load[2] == {
        "type": "shortcuts_updated",
        "shortcuts": {"owner": seeded, "user:user-alice": [_FILES_SHORTCUT]},
    }
    assert after_edit == {
        "type": "shortcuts_updated",
        "shortcuts": {"owner": seeded, "user:user-alice": [_FILES_SHORTCUT], "user:user-bob": [_TERMINAL_SHORTCUT]},
    }


def test_file_wallpapers_are_served_from_a_relative_configured_directory(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The listing and the serve route read one relative wallpapers directory as the same place.

    The shipped default is relative to the workspace root, which is also where the supervised
    server is run from -- so the listing finds those files by walking the working directory,
    while the serve route hands the same path to a sender that resolves it against the package
    instead. Every file wallpaper on offer must be one the serve route also finds.
    """
    inventory = build_inventory(write_two_app_registry(tmp_path), broadcaster)
    relative_directory = Path("data/.apps/system_interface/wallpapers")
    application = shell_application(tmp_path, inventory, broadcaster, wallpaper_files_directory=relative_directory)
    files_directory = tmp_path / "repo" / relative_directory
    files_directory.mkdir(parents=True)
    (files_directory / "dusk.png").write_bytes(b"png-bytes")
    monkeypatch.chdir(tmp_path / "repo")
    client = application.test_client()

    assert client.get("/api/wallpapers").get_json() == {
        "wallpapers": [{"kind": "file", "name": "dusk", "url": "/wallpapers/file/dusk"}]
    }
    served = client.get("/wallpapers/file/dusk")
    assert served.status_code == 200 and served.data == b"png-bytes"


def test_windows_open_focus_locate_and_close_across_clients(client: FlaskClient, app: Flask) -> None:
    first_queue = _register_client(app, "c1", "home")
    second_queue = _register_client(app, "c2", "home")

    opened = _open_window(client, "terminal", "/new?workdir=%2Ftmp")
    assert opened.status_code == 201 and opened.get_json()["is_new"] is True
    window = opened.get_json()["window"]
    assert window["app"] == "terminal" and window["path"] == "/new?workdir=%2Ftmp"
    assert window["title"] == "" and "is_settling" not in window
    (placed,) = _placements(client, "c1")
    assert placed["window_id"] == window["id"] and placed["is_minimized"] is False and placed["state"] == "NORMAL"
    assert placed["frame"] == {"x": 0.05, "y": 0.06, "width": 0.6, "height": 0.7}
    assert _placements(client, "c2") == []
    # The opener hears of the window before the placement that arranges it. The open was this shell's first read of
    # the desktops, which seeded the owner's shortcuts and announced them first.
    announced = [
        message["type"] for message in drain_messages(first_queue) if message["type"] != "active_desktop_changed"
    ]
    assert announced == ["shortcuts_updated", "desktops_updated", "placements_updated"]

    # The same app at the same path is answered rather than opened, and raised in the requesting client's layout.
    focused = _open_window(client, "terminal", "/new?workdir=%2Ftmp", client_id="c2")
    assert focused.status_code == 200 and focused.get_json() == {
        "window": window,
        "is_new": False,
        "has_no_desktop_window": False,
    }
    (restored,) = _placements(client, "c2")
    assert restored["window_id"] == window["id"] and restored["is_minimized"] is False
    another = _open_window(client, "terminal", "/new?workdir=%2Ftmp", if_present="new")
    assert another.status_code == 201 and another.get_json()["window"]["id"] != window["id"]
    assert [placement["frame"]["x"] for placement in _placements(client, "c1")] == [0.05, 0.08]

    assert _open_window(client, "nope", "/").status_code == 400
    assert _open_window(client, "terminal", "//evil").status_code == 400
    assert (
        client.post(
            "/api/desktops/nowhere/windows", json={"app": "terminal", "path": "/", "client_id": "c1"}
        ).status_code
        == 404
    )

    # A location report replaces the path and title, and is silent when it changes nothing.
    located = client.post(
        f"/api/desktops/home/windows/{window['id']}/location",
        json={"client_id": "c1", "path": "/?session=terminal-1", "title": "  Build log  "},
    )
    assert located.status_code == 200
    assert located.get_json()["title"] == "Build log" and located.get_json()["path"] == "/?session=terminal-1"
    drain_messages(first_queue)
    again = client.post(
        f"/api/desktops/home/windows/{window['id']}/location",
        json={"client_id": "c1", "path": "/?session=terminal-1", "title": "Build log"},
    )
    assert again.status_code == 200 and drain_messages(first_queue) == []
    assert (
        client.post(
            "/api/desktops/home/windows/win-00000000000000ff/location",
            json={"client_id": "c1", "path": "/", "title": ""},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/desktops/home/windows/{window['id']}/location", json={"client_id": "c1", "path": "x", "title": ""}
        ).status_code
        == 400
    )

    # A close takes the window off the desktop and out of every client's layout, once.
    drain_messages(second_queue)
    assert client.post(f"/api/desktops/home/windows/{window['id']}/close").status_code == 204
    assert [entry["id"] for entry in _desktop_windows(client)] == [another.get_json()["window"]["id"]]
    assert [placement["window_id"] for placement in _placements(client, "c1")] == [another.get_json()["window"]["id"]]
    assert _placements(client, "c2") == []
    messages = drain_messages(second_queue)
    assert "desktops_updated" in [message["type"] for message in messages]
    assert {message["client_id"] for message in messages if message["type"] == "placements_updated"} == {"c1", "c2"}
    assert client.post(f"/api/desktops/home/windows/{window['id']}/close").status_code == 204
    assert drain_messages(second_queue) == []


def test_placements_are_saved_per_client_and_a_stale_save_is_refused(client: FlaskClient, app: Flask) -> None:
    client_queue = _register_client(app, "c2", "home")
    window = _open_window(client, "terminal", "/?session=terminal-1").get_json()["window"]
    assert client.get("/api/placements/home?client=c2").get_json() == {
        "version": 1,
        "updated_at": None,
        "placements": [],
        "window_paths": {},
    }
    assert client.get("/api/placements/home").status_code == 400
    assert client.get("/api/placements/nowhere?client=c2").status_code == 404
    drain_messages(client_queue)

    body = {
        "client_id": "c2",
        "save_id": "save-0000000000000001",
        "placements": [
            {
                "window_id": window["id"],
                "frame": {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5},
                "state": "FULLSCREEN",
                "is_minimized": False,
            },
            {
                "window_id": "win-00000000000000ff",
                "frame": {"x": 0, "y": 0, "width": 0.5, "height": 0.5},
                "state": "NORMAL",
                "is_minimized": True,
            },
        ],
    }
    saved = client.post("/api/placements/home", json=body)
    assert saved.status_code == 200 and saved.get_json()["updated_at"] is not None
    stored = client.get("/api/placements/home?client=c2").get_json()
    assert [placement["window_id"] for placement in stored["placements"]] == [window["id"]]
    assert stored["placements"][0]["state"] == "FULLSCREEN" and stored["updated_at"] == saved.get_json()["updated_at"]
    assert [message for message in drain_messages(client_queue) if message["type"] == "placements_updated"] == [
        {"type": "placements_updated", "desktop_id": "home", "client_id": "c2", "save_id": "save-0000000000000001"}
    ]
    unchanged = client.post(
        "/api/placements/home",
        json={**body, "save_id": "save-0000000000000002", "base_updated_at": stored["updated_at"]},
    )
    assert unchanged.status_code == 200 and unchanged.get_json() == {"updated_at": None}
    assert client.post("/api/placements/home", json={**body, "placements": []}).status_code == 409
    fresh = client.post(
        "/api/placements/home",
        json={**body, "save_id": "save-0000000000000003", "base_updated_at": stored["updated_at"], "placements": []},
    )
    assert fresh.status_code == 200 and client.get("/api/placements/home?client=c2").get_json()["placements"] == []
    # A frame may hang off a side of the backdrop, where a drag leaves a window.
    hanging_frame = {"x": 0.8, "y": 0, "width": 0.5, "height": 0.5}
    hanging = client.post(
        "/api/placements/home",
        json={
            **body,
            "save_id": "save-0000000000000004",
            "base_updated_at": fresh.get_json()["updated_at"],
            "placements": [{**body["placements"][0], "frame": hanging_frame}],
        },
    )
    assert hanging.status_code == 200
    assert client.get("/api/placements/home?client=c2").get_json()["placements"][0]["frame"] == hanging_frame
    bad_frame = {
        **body,
        "placements": [{**body["placements"][0], "frame": {"x": 1.2, "y": 0, "width": 0.5, "height": 0.5}}],
    }
    assert (
        client.post(
            "/api/placements/home", json={**bad_frame, "base_updated_at": hanging.get_json()["updated_at"]}
        ).status_code
        == 400
    )


# Section 8: the verbs of the op route


@pytest.mark.parametrize("op", list(LayoutOp), ids=lambda op: op.value)
def test_an_op_refuses_an_argument_it_does_not_take_unless_it_reads_none(
    client: FlaskClient, app: Flask, op: LayoutOp
) -> None:
    _register_client(app, "c1", "home")

    answered = _op(client, op.value, {"no_such_argument": 1}, _TERMINAL_REQUESTER)

    is_refused_for_the_argument = answered.status_code == 400 and "no_such_argument" in answered.get_json()["detail"]
    assert is_refused_for_the_argument is (op not in (LayoutOp.CONTEXT, LayoutOp.DESKTOPS, LayoutOp.LIST))


def test_ops_open_and_edit_windows_in_the_target_clients_layout(client: FlaskClient, app: Flask) -> None:
    client_queue = _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER

    listed = _op(client, "desktops", {}, requester)
    assert listed.status_code == 200 and [desktop["id"] for desktop in listed.get_json()["desktops"]] == ["home"]
    # The read ops answer the whole inventory document, apps and clients included.
    assert set(listed.get_json()) == {"ok", "is_preview", "workspace_name", "desktops", "shortcuts", "apps", "clients"}
    assert all("shortcuts" not in desktop for desktop in listed.get_json()["desktops"])
    assert [entry["id"] for entry in listed.get_json()["clients"]] == ["c1"]

    # An open at a launch path with params, and one at an explicit path.
    opened = _op(client, "open", {"app": "terminal", "params": {"workdir": "/tmp"}}, requester)
    assert opened.status_code == 200 and opened.get_json()["desktop_id"] == "home"
    first_id = opened.get_json()["window_id"]
    (first,) = opened.get_json()["desktop"]["windows"]
    assert first["path"] == "/new?workdir=%2Ftmp"
    assert [placement["window_id"] for placement in opened.get_json()["layout"]["placements"]] == [first_id]
    second_id = _op(client, "open", {"app": "terminal", "path": "/?session=terminal-7"}, requester).get_json()[
        "window_id"
    ]
    assert [window["path"] for window in _desktop_windows(client)] == ["/new?workdir=%2Ftmp", "/?session=terminal-7"]
    assert _op(client, "open", {"app": "terminal", "path": "/x", "launch": "new"}, requester).status_code == 400
    # A param the launch path does not declare is refused before anything opens.
    assert _op(client, "open", {"app": "terminal", "params": {"nope": "1"}}, requester).status_code == 400

    # The window verbs, named by id, by app (the most recently focused window of it), and by ``self``.
    focused = _op(client, "focus", {"window": first_id}, requester)
    assert [placement["window_id"] for placement in focused.get_json()["layout"]["placements"]] == [
        second_id,
        first_id,
    ]
    minimized = _op(client, "minimize", {"window": "terminal"}, requester)
    assert minimized.get_json()["window_id"] == first_id
    assert minimized.get_json()["layout"]["placements"][-1]["is_minimized"] is True
    placed = _op(client, "place", {"window": first_id, "state": "SNAPPED_LEFT"}, requester).get_json()
    assert placed["layout"]["placements"][-1]["state"] == "SNAPPED_LEFT"
    assert placed["layout"]["placements"][-1]["is_minimized"] is False
    framed = _op(
        client, "place", {"window": first_id, "frame": {"x": 0.1, "y": 0.2, "width": 0.5, "height": 0.5}}, requester
    ).get_json()
    assert framed["layout"]["placements"][-1]["state"] == "NORMAL"
    assert framed["layout"]["placements"][-1]["frame"] == {"x": 0.1, "y": 0.2, "width": 0.5, "height": 0.5}
    maximized = _op(client, "maximize", {"window": first_id}, requester).get_json()
    assert maximized["layout"]["placements"][-1]["state"] == "MAXIMIZED"
    fullscreen = _op(client, "place", {"window": first_id, "state": "FULLSCREEN"}, requester).get_json()
    assert fullscreen["layout"]["placements"][-1]["state"] == "FULLSCREEN"
    assert fullscreen["layout"]["placements"][-1]["frame"] == framed["layout"]["placements"][-1]["frame"]
    restored = _op(client, "restore", {"window": first_id}, requester).get_json()
    assert restored["layout"]["placements"][-1]["state"] == "NORMAL"
    navigated = _op(client, "navigate", {"window": first_id, "path": "/?session=terminal-9"}, requester).get_json()
    assert [window["path"] for window in navigated["desktop"]["windows"]] == [
        "/?session=terminal-9",
        "/?session=terminal-7",
    ]
    assert _op(client, "place", {"window": first_id}, requester).status_code == 400
    assert _op(client, "place", {"window": first_id, "zone": "left"}, requester).status_code == 400
    assert _op(client, "place", {"window": first_id, "state": "NORMAL"}, requester).status_code == 400
    assert _op(client, "place", {"window": first_id, "frame": "0.1,0.2,0.5,0.5"}, requester).status_code == 400
    assert _op(client, "focus", {"window": "files"}, requester).status_code == 404
    refused = _op(client, "open", {"app": "chat:alice"}, requester)
    assert refused.status_code == 400 and "invalid app name 'chat:alice'" in refused.get_json()["detail"]

    # A refresh of one window goes to the target client; a refresh of a whole app and the interface reload to
    # every window.
    drain_messages(client_queue)
    assert _op(client, "refresh", {"window": first_id}, requester).get_json()["target_client_id"] == "c1"
    assert _op(client, "refresh", {"app": "terminal"}, requester).get_json()["target_client_id"] is None
    assert _op(client, "reload_system_interface", {}, None).get_json()["target_client_id"] is None
    ops = [message for message in drain_messages(client_queue) if message["type"] == "layout_op"]
    assert [(message["op"], message["args"]) for message in ops] == [
        ("refresh", {"window": first_id}),
        ("refresh", {"app": "terminal"}),
        ("reload_system_interface", {}),
    ]
    assert [message["target_client_id"] for message in ops] == ["c1", None, None]
    assert ops[0]["requester"] == "terminal:terminal-7" and ops[2]["requester"] == ""

    # ``self`` is the requester's window: the one whose path carries its marker.
    closed = _op(client, "close", {"window": "self"}, requester)
    assert closed.status_code == 200 and closed.get_json()["window_id"] == second_id
    assert [window["id"] for window in _desktop_windows(client)] == [first_id]
    assert _op(client, "close", {"window": "self"}, requester).status_code == 404
    assert _op(client, "close", {"window": "self"}, None).status_code == 400


def test_an_op_lands_with_no_browser_connected_on_a_recorded_client(client: FlaskClient, app: Flask) -> None:
    """A client the shell has a record of is a target once named, so an agent arranges a desktop for a browser
    that is not connected; the write is announced for whenever it connects."""
    _record_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER

    assert _op(client, "focus", {"window": "files"}, requester).status_code == 412
    opened = _op(client, "open", {"app": "files", "client": "c1"}, requester)
    assert opened.status_code == 200
    assert [placement["window_id"] for placement in _placements(client, "c1")] == [opened.get_json()["window_id"]]


def test_an_op_targets_the_named_desktop_and_load_switches_the_client(client: FlaskClient, app: Flask) -> None:
    """``--desktop`` edits that desktop and switches the client to it; ``load`` switches alone."""
    shell = _shell(app)
    client_queue = _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    drain_messages(client_queue)
    registered = shell.clients.get_client("c1")
    assert registered is not None

    on_research = _op(client, "open", {"app": "files", "desktop": "Research"}, requester)
    assert on_research.status_code == 200 and on_research.get_json()["desktop_id"] == "research"
    recorded = shell.clients.get_client("c1")
    assert recorded is not None and recorded.active_desktop == "research"
    # The op's move is announced at a newer revision, so the client's windows take it, and names no report.
    assert recorded.desktop_revision == registered.desktop_revision + 1
    assert [
        (message["desktop_id"], message["revision"], message["report_id"])
        for message in drain_messages(client_queue)
        if message["type"] == "active_desktop_changed"
    ] == [("research", recorded.desktop_revision, None)]
    loaded = _op(client, "load", {"desktop": "home"}, requester)
    assert loaded.status_code == 200 and loaded.get_json()["desktop_id"] == "home"
    assert _op(client, "load", {"desktop": "Nowhere"}, requester).status_code == 404
    assert _op(client, "load", {}, requester).status_code == 400


def test_a_shortcut_is_answered_with_what_its_app_and_launch_path_are_called_kept_beside_the_lists(
    client: FlaskClient, tmp_path: Path
) -> None:
    """A window still showing a shortcut whose app has since left the app list names it by these; they live in a
    file of their own, and the lists as stored carry none of them."""
    # The seeded shortcuts carry their names from the first read.
    listed = client.get("/api/shortcuts/me").get_json()
    assert [(shortcut["app_display_name"], shortcut["launch_label"]) for shortcut in listed["shortcuts"]] == [
        ("Terminal", "New terminal"),
        ("Files", "Files"),
    ]
    answer = client.post(
        "/api/shortcuts/me",
        json={
            "target": {"kind": "launch", "app": "terminal", "launch": "new"},
            "mode": "new",
            "cell": {"column": 3, "row": 0},
        },
    )
    assert answer.status_code == 200
    (terminal,) = [shortcut for shortcut in answer.get_json()["shortcuts"] if shortcut["target"]["app"] == "terminal"]
    assert (terminal["app_display_name"], terminal["launch_label"], terminal["cell"]) == (
        "Terminal",
        "New terminal",
        {"column": 3, "row": 0},
    )

    (shortcuts_file,) = tmp_path.rglob(SHORTCUTS_FILENAME)
    stored = [shortcut for held in json.loads(shortcuts_file.read_text())["people"].values() for shortcut in held]
    assert len(stored) == 2
    for shortcut in stored:
        assert set(shortcut) == {"target", "mode", "cell"}
    (names_file,) = tmp_path.rglob(SHORTCUT_NAMES_FILENAME)
    assert [(names["app"], names["launch"]) for names in json.loads(names_file.read_text())["shortcuts"]] == [
        ("files", "open"),
        ("terminal", "new"),
    ]


def test_the_wallpaper_op_edits_the_target_desktop(client: FlaskClient, app: Flask) -> None:
    _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER

    assert _op(client, "wallpaper", {"wallpaper": {"kind": "bundled", "name": "nope"}}, requester).status_code == 404
    papered = _op(client, "wallpaper", {"wallpaper": None}, requester).get_json()
    assert papered["desktop"]["wallpaper"] is None and "shortcuts" not in papered["desktop"]


def test_shortcut_ops_edit_the_list_of_the_person_behind_the_target_client(client: FlaskClient, app: Flask) -> None:
    """The four shortcut ops answer the person's shortcuts as they stand after the op, and nothing of a desktop."""
    client_queue = _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER

    listed = _op(client, "shortcuts", {}, requester)
    assert listed.status_code == 200
    assert listed.get_json() == {
        "ok": True,
        "client_id": "c1",
        "person": "owner",
        "shortcuts": [_TERMINAL_SHORTCUT, _FILES_SHORTCUT],
    }
    drain_messages(client_queue)
    added = _op(client, "shortcut_set", {"app": "files", "launch": "open", "mode": "new"}, requester).get_json()
    assert set(added) == {"ok", "client_id", "person", "shortcuts"}
    assert (added["client_id"], added["person"]) == ("c1", "owner")
    assert [entry["target"]["app"] for entry in added["shortcuts"]] == ["terminal", "files"]
    assert added["shortcuts"][0] == _TERMINAL_SHORTCUT and added["shortcuts"][1]["mode"] == "new"
    # A shortcut the person does not hold lands at the next free cell when the op names none.
    _op(client, "shortcut_remove", {"app": "files", "launch": "open"}, requester)
    placed = _op(client, "shortcut_set", {"app": "files", "launch": "open", "mode": "focus"}, requester).get_json()
    assert placed["shortcuts"] == [_TERMINAL_SHORTCUT, _FILES_SHORTCUT]
    moved = _op(
        client, "shortcut_move", {"app": "files", "launch": "open", "cell": {"column": 3, "row": 1}}, requester
    ).get_json()
    assert moved["shortcuts"][1]["cell"] == {"column": 3, "row": 1}
    assert _op(client, "shortcut_move", {"app": "files", "launch": "open"}, requester).status_code == 400
    assert _op(client, "shortcut_set", {"app": "terminal", "launch": "open"}, requester).status_code == 400
    removed = _op(client, "shortcut_remove", {"app": "files", "launch": "open"}, requester).get_json()
    assert [entry["target"]["app"] for entry in removed["shortcuts"]] == ["terminal"]
    # Each edit told every window every person's shortcuts, and no op touched a desktop.
    told = drain_messages(client_queue)
    assert [message["type"] for message in told] == ["shortcuts_updated"] * 5
    assert told[-1]["shortcuts"] == {"owner": [_TERMINAL_SHORTCUT]}
    assert client.get("/api/shortcuts/me").get_json()["shortcuts"] == [_TERMINAL_SHORTCUT]


def test_a_shortcut_op_aimed_at_a_visitors_client_edits_that_visitors_list(client: FlaskClient, app: Flask) -> None:
    """``--client`` picks the person, connected or not: a visiting user's client edits their list and leaves the
    owner's alone, and a client with no person on record counts as the workspace owner's."""
    _register_client(app, "c-owner", "home")
    alices_client_id = _arrive(client, "alice-laptop", _ALICE)["client_id"]
    assert alices_client_id not in _shell(app).broadcaster.connected_client_ids()

    listed = _op(client, "shortcuts", {"client": alices_client_id}, None).get_json()
    assert (listed["client_id"], listed["person"]) == (alices_client_id, "user:user-alice")
    assert listed["shortcuts"] == [_TERMINAL_SHORTCUT, _FILES_SHORTCUT]
    removed = _op(
        client, "shortcut_remove", {"app": "terminal", "launch": "new", "client": alices_client_id}, None
    ).get_json()

    assert (removed["person"], removed["shortcuts"]) == ("user:user-alice", [_FILES_SHORTCUT])
    assert _own_shortcuts(client, _ALICE) == {"person": "user:user-alice", "shortcuts": [_FILES_SHORTCUT]}
    assert _own_shortcuts(client, None)["shortcuts"] == [_TERMINAL_SHORTCUT, _FILES_SHORTCUT]
    # With no client named, the op falls to the one connected client: the owner's.
    by_default = _op(client, "shortcut_remove", {"app": "files", "launch": "open"}, None).get_json()
    assert (by_default["client_id"], by_default["person"]) == ("c-owner", "owner")
    assert by_default["shortcuts"] == [_TERMINAL_SHORTCUT]
    assert _own_shortcuts(client, _ALICE)["shortcuts"] == [_FILES_SHORTCUT]
    # A client that names no user (the owner's, or one from before the record kept one) is the owner's.
    _record_client(app, "c-old", "home")
    assert _op(client, "shortcuts", {"client": "c-old"}, None).get_json()["person"] == "owner"
    assert _op(client, "shortcuts", {"client": "ghost"}, None).status_code == 404


def test_a_shortcut_op_names_the_person_a_request_from_that_client_would(client: FlaskClient, app: Flask) -> None:
    """An op aimed at a client and that client's own request edit the same list: a visiting agent's client is the
    agent's, not the workspace owner's, and the owner's client is the owner's under either of the owner's keys."""
    agent = RequestIdentity(owner=False, agent_id="agent-1")
    signed_in_owner = RequestIdentity(owner=True, user_id="user-owner", email="owner@example.com")
    agents_client_id = _arrive(client, "agent-browser", agent)["client_id"]
    owners_client_id = _arrive(client, "owner-laptop", signed_in_owner)["client_id"]

    for identity, client_id, person in (
        (agent, agents_client_id, "agent:agent-1"),
        (signed_in_owner, owners_client_id, "owner"),
    ):
        assert _own_shortcuts(client, identity)["person"] == person
        assert _op(client, "shortcuts", {"client": client_id}, None).get_json()["person"] == person

    removed = _op(
        client, "shortcut_remove", {"app": "terminal", "launch": "new", "client": agents_client_id}, None
    ).get_json()
    assert (removed["person"], removed["shortcuts"]) == ("agent:agent-1", [_FILES_SHORTCUT])
    assert _own_shortcuts(client, agent)["shortcuts"] == [_FILES_SHORTCUT]
    assert _own_shortcuts(client, None)["shortcuts"] == [_TERMINAL_SHORTCUT, _FILES_SHORTCUT]


@pytest.mark.parametrize(
    ("op", "args"),
    [
        ("shortcuts", {}),
        ("shortcut_set", {"app": "files", "launch": "open", "mode": "new"}),
        ("shortcut_move", {"app": "files", "launch": "open", "cell": {"column": 3, "row": 1}}),
        ("shortcut_remove", {"app": "files", "launch": "open"}),
    ],
)
def test_a_shortcut_op_takes_no_desktop_and_switches_nobody(
    client: FlaskClient, app: Flask, op: str, args: dict[str, Any]
) -> None:
    """A person holds one list whatever desktop they are on, so the op refuses a ``desktop`` and leaves the client
    on the desktop it was on."""
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    client_queue = _register_client(app, "c1", "research")
    drain_messages(client_queue)
    before = _own_shortcuts(client, None)

    refused = _op(client, op, {**args, "desktop": "home", "client": "c1"}, None)

    assert refused.status_code == 400 and "desktop" in refused.get_json()["detail"]
    assert _own_shortcuts(client, None) == before
    applied = _op(client, op, {**args, "client": "c1"}, None)
    assert applied.status_code == 200
    assert set(applied.get_json()) == {"ok", "client_id", "person", "shortcuts"}
    assert _shell(app).active_desktop_of_client("c1") == "research"
    assert "active_desktop_changed" not in {message["type"] for message in drain_messages(client_queue)}


def test_a_shortcut_op_with_no_client_to_target_is_a_412(client: FlaskClient) -> None:
    refused = _op(client, "shortcuts", {}, None)
    assert refused.status_code == 412 and "--client" in refused.get_json()["detail"]


def test_an_op_with_no_client_to_target_is_a_412(client: FlaskClient) -> None:
    refused = _op(client, "minimize", {"window": "terminal"}, None)
    assert refused.status_code == 412 and "--client" in refused.get_json()["detail"]
    assert _op(client, "open", {"app": "terminal", "client": "ghost"}, None).status_code == 404
    # An argument the op itself needs is reported before any client is looked for.
    assert _op(client, "load", {}, None).status_code == 400


def test_an_open_with_no_client_to_target_lands_unplaced_on_the_desktop(client: FlaskClient, app: Flask) -> None:
    """An agent with nobody connected still opens its window (desktop contracts.md section 8): it is written on
    the named desktop, else the first, with no placement, so every client sees it minimized, and a second open at
    the path answers the same window rather than another."""
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    work = client.post("/api/desktops", json={"name": "Work", "color": "#123456", "glyph": 1}).get_json()

    opened = _op(client, "open", {"app": "terminal", "path": "/?session=terminal-1", "desktop": "Work"}, None)
    again = _op(client, "open", {"app": "terminal", "path": "/?session=terminal-1", "desktop": "Work"}, None)
    on_first = _op(client, "open", {"app": "files"}, None)

    assert opened.status_code == 200
    answer = opened.get_json()
    assert (answer["client_id"], answer["layout"], answer["desktop_id"]) == (None, None, work["id"])
    assert [window["id"] for window in answer["desktop"]["windows"]] == [answer["window_id"]]
    assert again.get_json()["window_id"] == answer["window_id"]
    assert on_first.get_json()["desktop_id"] == "home"
    # Nobody's layout holds it: it reads as minimized for both clients, and neither was switched to Work.
    assert _placements(client, "c1", work["id"]) == [] and _placements(client, "c2", work["id"]) == []
    assert sorted(
        (record["id"], record["active_desktop"]) for record in client.get("/api/clients").get_json()["clients"]
    ) == [("c1", "home"), ("c2", "home")]


def test_an_open_asked_for_minimized_places_the_window_out_of_sight_and_leaves_a_found_one_alone(
    client: FlaskClient, app: Flask
) -> None:
    _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER

    opened = _op(client, "open", {"app": "terminal", "path": "/?session=terminal-1", "minimized": True}, requester)
    window_id = opened.get_json()["window_id"]
    assert [(placement["window_id"], placement["is_minimized"]) for placement in _placements(client, "c1")] == [
        (window_id, True)
    ]

    # Restored by hand, then found again by a minimized open: it stays where the user put it.
    _op(client, "restore", {"window": window_id}, requester)
    found = _op(client, "open", {"app": "terminal", "path": "/?session=terminal-1", "minimized": True}, requester)
    assert found.get_json()["window_id"] == window_id
    assert [placement["is_minimized"] for placement in _placements(client, "c1")] == [False]
    # A plain open of the same path raises it as before.
    _op(client, "minimize", {"window": window_id}, requester)
    _op(client, "open", {"app": "terminal", "path": "/?session=terminal-1"}, requester)
    assert [placement["is_minimized"] for placement in _placements(client, "c1")] == [False]


def _layout_ops(client_queue: "queue.Queue[str | None]") -> list[tuple[Any, Any, Any, Any]]:
    return [
        (message["op"], message["args"], message["target_client_id"], message["requester"])
        for message in drain_messages(client_queue)
        if message["type"] == "layout_op"
    ]


def test_a_targeted_open_or_focus_names_the_window_to_its_client_alone(client: FlaskClient, app: Flask) -> None:
    """A phone shows one window at a time, so an op that puts a window in front of a client tells that client which;
    an open asked for minimized puts nothing in front, and an open with no client to target tells nobody."""
    target_queue = _register_client(app, "c1", "home")
    other_queue = _register_client(app, "c2", "home")
    requester = _TERMINAL_REQUESTER
    drain_messages(target_queue)
    drain_messages(other_queue)

    opened = _op(client, "open", {"app": "terminal", "path": "/?session=terminal-1", "client": "c1"}, requester)
    second = _op(client, "open", {"app": "files", "path": "/notes/", "client": "c1"}, requester)
    focused = _op(client, "focus", {"window": opened.get_json()["window_id"], "client": "c1"}, requester)

    first_id, second_id = opened.get_json()["window_id"], second.get_json()["window_id"]
    assert focused.status_code == 200
    assert _layout_ops(target_queue) == [
        ("open", {"window": first_id}, "c1", "terminal:terminal-7"),
        ("open", {"window": second_id}, "c1", "terminal:terminal-7"),
        ("focus", {"window": first_id}, "c1", "terminal:terminal-7"),
    ]
    assert _layout_ops(other_queue) == []

    minimized = _op(
        client, "open", {"app": "files", "path": "/minimized/", "client": "c1", "minimized": True}, requester
    )
    unplaced = _op(client, "open", {"app": "files", "path": "/unplaced/"}, None)
    assert minimized.status_code == 200 and unplaced.status_code == 200
    assert unplaced.get_json()["client_id"] is None
    assert _layout_ops(target_queue) == [] and _layout_ops(other_queue) == []


@pytest.mark.parametrize("op", ["focus", "open"])
def test_an_op_on_another_desktop_switches_the_client_before_naming_the_window(
    client: FlaskClient, app: Flask, op: str
) -> None:
    """A phone shows the window an op names among its active desktop's, so the switch must reach it first."""
    client_queue = _register_client(app, "c1", "home")
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    window_id = _window_id_at(client, "terminal", "/?session=t1", desktop_id="research")
    drain_messages(client_queue)
    names_window = {"window": window_id} if op == "focus" else {"app": "files", "path": "/notes/"}

    applied = _op(client, op, {**names_window, "desktop": "research", "client": "c1"}, None)

    assert applied.status_code == 200
    types = [
        message["type"] if message["type"] != "layout_op" else message["op"]
        for message in drain_messages(client_queue)
        if message["type"] in ("active_desktop_changed", "layout_op")
    ]
    assert types == ["active_desktop_changed", op]


def test_an_open_asked_to_sit_beside_a_window_with_room_leaves_that_window_alone(
    client: FlaskClient, app: Flask
) -> None:
    _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER
    anchor = _open_window(client, "terminal", "/?session=terminal-7").get_json()["window"]["id"]
    anchor_frame = {"x": 0.05, "y": 0.1, "width": 0.4, "height": 0.7}
    _op(client, "place", {"window": anchor, "frame": {"x": 0.05, "y": 0.1, "width": 0.4, "height": 0.7}}, requester)

    opened = _op(client, "open", {"app": "files", "path": "/notes/", "beside": anchor}, requester)
    assert opened.status_code == 200
    window_id = opened.get_json()["window_id"]

    placements = _placements(client, "c1")
    by_window = {placement["window_id"]: placement for placement in placements}
    # The anchor had the room beside it, so nothing about it moved.
    assert by_window[anchor]["frame"] == anchor_frame
    assert by_window[anchor]["state"] == "NORMAL"
    # The opened window sits against it, at its height and its place down the backdrop.
    assert by_window[window_id]["frame"] == {"x": 0.45, "y": 0.1, "width": 0.5, "height": 0.7}
    assert [by_window[anchor]["is_minimized"], by_window[window_id]["is_minimized"]] == [False, False]
    assert [placement["window_id"] for placement in placements][-1] == window_id


def test_an_open_beside_a_window_with_no_room_moves_that_window_across_only(client: FlaskClient, app: Flask) -> None:
    _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER
    anchor = _open_window(client, "terminal", "/?session=terminal-7").get_json()["window"]["id"]
    # Mid-backdrop, with less than half of it free on either side.
    _op(client, "place", {"window": anchor, "frame": {"x": 0.2, "y": 0.15, "width": 0.4, "height": 0.5}}, requester)

    window_id = _op(client, "open", {"app": "files", "path": "/notes/", "beside": anchor}, requester).get_json()[
        "window_id"
    ]

    by_window = {placement["window_id"]: placement for placement in _placements(client, "c1")}
    # Left by the 0.1 it was short by, at the width and the height it already had -- not to the edge.
    # Approximate, since the move is a subtraction of fractions rather than a figure that was typed.
    assert by_window[anchor]["frame"] == pytest.approx({"x": 0.1, "y": 0.15, "width": 0.4, "height": 0.5})
    assert by_window[window_id]["frame"] == pytest.approx({"x": 0.5, "y": 0.15, "width": 0.5, "height": 0.5})


def test_an_open_beside_a_snapped_window_leaves_the_snap_as_it_is(client: FlaskClient, app: Flask) -> None:
    """A window already filling the half it would be paired into is where the pairing wants it: it keeps its
    state, rather than being rewritten as the same rectangle in normal."""
    _register_client(app, "c1", "home")
    requester = _TERMINAL_REQUESTER
    anchor = _open_window(client, "terminal", "/?session=terminal-7").get_json()["window"]["id"]
    _op(client, "place", {"window": anchor, "state": "SNAPPED_LEFT"}, requester)

    window_id = _op(client, "open", {"app": "files", "path": "/notes/", "beside": anchor}, requester).get_json()[
        "window_id"
    ]

    by_window = {placement["window_id"]: placement for placement in _placements(client, "c1")}
    assert by_window[anchor]["state"] == "SNAPPED_LEFT"
    assert by_window[window_id]["frame"] == {"x": 0.5, "y": 0.0, "width": 0.5, "height": 1.0}


@pytest.mark.parametrize("requester", [_TERMINAL_REQUESTER, {"app": "terminal"}, None])
def test_an_open_beside_a_window_the_desktop_does_not_have_still_opens_it(
    client: FlaskClient, app: Flask, requester: dict[str, str] | None
) -> None:
    """The pairing is the open's courtesy: a chat the user closed, and an op from nobody's chat (no requester, or
    one with no marker, which is what ``self`` is resolved from), cost the open its placement, not its window."""
    _register_client(app, "c1", "home")
    opened = _op(client, "open", {"app": "files", "path": "/notes/", "beside": "self"}, requester)
    assert opened.status_code == 200
    (placement,) = _placements(client, "c1")
    assert placement["window_id"] == opened.get_json()["window_id"]
    assert (placement["state"], placement["is_minimized"]) == ("NORMAL", False)


def test_an_open_whose_beside_is_no_window_or_fights_minimized_is_refused_before_it_opens(
    client: FlaskClient, app: Flask
) -> None:
    """A ``beside`` the window rule refuses is the caller's mistake, not a window that is simply not there, and a
    ``beside`` asked for alongside ``minimized`` is two places at once: either is refused rather than half applied,
    so nothing is left on the desktop to wonder about."""
    _register_client(app, "c1", "home")
    refused = _op(client, "open", {"app": "files", "path": "/notes/", "beside": "Not A Window"}, _TERMINAL_REQUESTER)
    assert refused.status_code == 400 and "window" in refused.get_json()["detail"]
    both = _op(client, "open", {"app": "files", "beside": "self", "minimized": True}, _TERMINAL_REQUESTER)
    assert both.status_code == 400 and "not both" in both.get_json()["detail"]
    assert _desktop_windows(client) == []


def test_a_whole_app_refresh_reaches_every_client_and_needs_no_target(client: FlaskClient, app: Flask) -> None:
    first_queue = _register_client(app, "c1", "home")
    second_queue = _register_client(app, "c2", "home")
    window_id = _open_window(client, "terminal", "/?session=terminal-1").get_json()["window"]["id"]
    drain_messages(first_queue)
    drain_messages(second_queue)

    # With two clients connected and none named, a whole-app refresh still goes out to both, while a
    # one-window refresh cannot tell which client's page it means.
    everywhere = _op(client, "refresh", {"app": "terminal"}, None)
    assert everywhere.status_code == 200 and everywhere.get_json()["target_client_id"] is None
    assert _op(client, "refresh", {"window": window_id}, None).status_code == 412
    for client_queue in (first_queue, second_queue):
        ops = [message for message in drain_messages(client_queue) if message["type"] == "layout_op"]
        assert [(message["args"], message["target_client_id"]) for message in ops] == [({"app": "terminal"}, None)]


@pytest.mark.parametrize(
    ("op", "args", "fragment"),
    [
        ("shortcut_set", {"app": "files", "launch": "open", "mode": "bogus"}, "mode"),
        ("shortcut_set", {"app": "files", "launch": "", "mode": "new"}, "launch"),
        ("shortcut_set", {"app": "files", "mode": "new"}, "launch"),
        ("shortcut_remove", {"app": "files", "launch": "Not Valid"}, "launch"),
        ("open", {"app": "terminal", "launch": "Not Valid"}, "launch"),
        ("wallpaper", {"wallpaper": {"kind": "nope", "name": "x"}}, "wallpaper"),
        ("wallpaper", {"wallpaper": {"kind": "bundled"}}, "wallpaper"),
    ],
)
def test_a_malformed_op_argument_is_a_400_naming_the_argument(
    client: FlaskClient, app: Flask, op: str, args: dict[str, Any], fragment: str
) -> None:
    _register_client(app, "c1", "home")
    refused = _op(client, op, args, _TERMINAL_REQUESTER)
    assert refused.status_code == 400
    assert fragment in refused.get_json()["detail"]


def test_every_app_record_the_browser_reads_carries_the_message_handlers_its_row_registers(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The inventory document and the socket's ``apps_updated`` both carry each app's ``message_handlers``, so the
    shell page knows which messages from the Imbue Studio chrome to relay."""
    registry_path = write_two_app_registry(
        tmp_path,
        registry_row_toml(
            "buddy",
            "http://localhost:7002",
            message_handlers=[("minds:focus-chat", "/api/focus-chat")],
            shown_message_handlers=[("open:file", "{path}?view", ("{path}/",))],
        ),
    )
    client_queue = broadcaster.register()
    inventory = build_inventory(registry_path, broadcaster)
    client = shell_application(tmp_path, inventory, broadcaster).test_client()

    expected = {
        "terminal": [],
        "files": [],
        "buddy": [
            {
                "type": "minds:focus-chat",
                "path": "/api/focus-chat",
                "show": None,
                "showing": [],
                "reload_when_raised": False,
            },
            {
                "type": "open:file",
                "path": None,
                "show": "{path}?view",
                "showing": ["{path}/"],
                "reload_when_raised": False,
            },
        ],
    }
    listed = client.get("/api/inventory").get_json()["apps"]
    assert {app["name"]: app["message_handlers"] for app in listed} == expected
    (pushed,) = [message for message in drain_messages(client_queue) if message["type"] == "apps_updated"]
    assert {app["name"]: app["message_handlers"] for app in pushed["apps"]} == expected


# Section 8: the show op

# What the show tests ask ``buddy`` to show, the one other path that already counts as showing it, and the page
# whose windows the show may point at it.
_SHOW_PATH = "/?doc=agent-1"
_SHOWING_PATH = "/agent-1"
_REPOINTABLE_PAGE = "/"
_BUDDY_REQUESTER = {"app": "buddy", "marker": ""}


def _show(client: FlaskClient, client_id: str = "c1", repoint: tuple[str, ...] = (_REPOINTABLE_PAGE,)) -> Any:
    return _op(
        client,
        "show",
        {
            "app": "buddy",
            "path": _SHOW_PATH,
            "showing": [_SHOWING_PATH],
            "repoint": list(repoint),
            "client": client_id,
        },
        _BUDDY_REQUESTER,
    )


def _window_id_at(
    client: FlaskClient, app_name: str, path: str, client_id: str = "c1", desktop_id: str = "home"
) -> str:
    """Open a window of ``app_name`` at ``path`` for ``client_id``, shown on top of its stack, and answer its id."""
    opened = client.post(
        f"/api/desktops/{desktop_id}/windows",
        json={"app": app_name, "path": path, "client_id": client_id, "if_present": "new"},
    )
    assert opened.status_code == 201
    return opened.get_json()["window"]["id"]


def _placement_of(client: FlaskClient, window_id: str, client_id: str = "c1", desktop_id: str = "home") -> Any:
    return next(
        placement for placement in _placements(client, client_id, desktop_id) if placement["window_id"] == window_id
    )


def _paths_by_window(client: FlaskClient) -> dict[str, str]:
    return {window["id"]: window["path"] for window in _desktop_windows(client)}


def test_show_raises_the_frontmost_window_already_showing_the_path_on_the_active_desktop(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A window of the app at the path, or at a path that counts as showing it, is raised as it stands: the one
    nearest the top of this client's stack wins, whatever order the windows were opened in."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    at_path = _window_id_at(client, "buddy", _SHOW_PATH)
    at_showing_path = _window_id_at(client, "buddy", _SHOWING_PATH)
    assert _op(client, "focus", {"window": at_path, "client": "c1"}, None).status_code == 200
    _window_id_at(client, "terminal", "/?session=t1")
    paths_before = _paths_by_window(client)

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"], answer["desktop_id"]) == ("raised", at_path, "home")
    assert answer["layout"]["placements"][-1]["window_id"] == at_path
    assert _placement_of(client, at_showing_path)["is_minimized"] is False
    assert _paths_by_window(client) == paths_before
    assert _show_messages(client_queue) == [({"window": at_path, "is_detached": False}, "c1", "buddy")]


def test_show_switches_the_client_to_another_desktop_already_showing_the_path(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A window already showing it on another desktop beats a window here that could be pointed at it: the client
    is switched to that desktop and the window raised there, and nothing on the active desktop moves."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    elsewhere = _window_id_at(client, "buddy", _SHOWING_PATH, desktop_id="research")
    assert (
        _op(client, "minimize", {"window": elsewhere, "client": "c1", "desktop": "research"}, None).status_code == 200
    )
    assert _op(client, "load", {"desktop": "home", "client": "c1"}, None).status_code == 200
    # On the active desktop, the pinned window is shown at the root, which step two could have repointed.
    assert _op(client, "restore", {"window": "pinned", "client": "c1"}, _BUDDY_REQUESTER).status_code == 200
    drain_messages(client_queue)

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"], answer["desktop_id"]) == ("raised", elsewhere, "research")
    recorded = _shell(app).clients.get_client("c1")
    assert recorded is not None and recorded.active_desktop == "research"
    messages = drain_messages(client_queue)
    assert "active_desktop_changed" in [message["type"] for message in messages]
    assert [message["args"] for message in messages if message["type"] == "layout_op"] == [
        {"window": elsewhere, "is_detached": False}
    ]
    assert _placement_of(client, elsewhere, desktop_id="research")["is_minimized"] is False
    assert client.get("/api/placements/home?client=c1").get_json()["window_paths"] == {}


def test_show_navigates_the_frontmost_shown_window_on_a_repointable_page_and_never_another_page(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """With nothing showing it, the frontmost shown window of the app whose page (its path before ``?``) is one the
    show names in ``repoint`` is pointed at the path and raised; a window on another page of the app is never
    repointed, even when it is on top, and a lower window on a repointable page is left alone."""
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    lower_same_page = _window_id_at(client, "buddy", "/?doc=agent-4")
    frontmost_same_page = _window_id_at(client, "buddy", "/?doc=agent-2")
    other_page = _window_id_at(client, "buddy", "/agent-3")

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"]) == ("navigated", frontmost_same_page)
    paths = _paths_by_window(client)
    assert (paths[frontmost_same_page], paths[lower_same_page], paths[other_page]) == (
        _SHOW_PATH,
        "/?doc=agent-4",
        "/agent-3",
    )
    assert answer["layout"]["placements"][-1]["window_id"] == frontmost_same_page


def test_show_passes_over_minimized_windows_on_a_repointable_page_for_the_pinned_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A minimized window is not on screen, so it is not repointed: the app's pinned window on this desktop is
    pointed at the path for this client alone and restored."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    minimized = _window_id_at(client, "buddy", "/?doc=agent-2")
    assert _op(client, "minimize", {"window": minimized, "client": "c1"}, None).status_code == 200
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"]) == ("pinned", pinned_id)
    assert answer["layout"]["window_paths"][pinned_id]["path"] == _SHOW_PATH
    assert _placement_of(client, pinned_id)["is_minimized"] is False
    assert _placement_of(client, minimized)["is_minimized"] is True
    assert _paths_by_window(client)[minimized] == "/?doc=agent-2"
    assert client.get("/api/placements/home?client=c2").get_json()["window_paths"] == {}


def test_show_repoints_a_window_on_any_page_the_show_names_whatever_page_the_path_is_on(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The pages a show may repoint are the ones it names, not the page its path is on: a shown window of the app on
    a named page is pointed at the path, though that page is not the path's own."""
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    on_named_page = _window_id_at(client, "buddy", "/list?sort=recent")

    shown = _show(client, repoint=("/list",))

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"]) == ("navigated", on_named_page)
    assert _paths_by_window(client)[on_named_page] == _SHOW_PATH


def test_show_with_no_repointable_page_leaves_a_shown_window_on_the_paths_own_page_for_the_pinned_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A show that names no page to repoint repoints no window, even one shown on top at the path's own page with
    only its query string differing: the shell reads nothing into a query string, so the pinned window takes it."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    same_page = _window_id_at(client, "buddy", "/?doc=agent-2")
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])

    shown = _show(client, repoint=())

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"]) == ("pinned", pinned_id)
    assert answer["layout"]["window_paths"][pinned_id]["path"] == _SHOW_PATH
    assert _paths_by_window(client)[same_page] == "/?doc=agent-2"
    assert answer["layout"]["placements"][-1]["window_id"] == pinned_id


def test_show_reads_an_independent_window_at_the_path_its_client_sees(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The pinned window already at the path for one client is raised for that client; for another client, whose
    view of it is still the home path, it is the pinned window pointed at the path."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    navigated = _op(client, "navigate", {"window": "pinned", "path": _SHOW_PATH, "client": "c1"}, _BUDDY_REQUESTER)
    assert navigated.status_code == 200

    assert _show(client, "c1").get_json()["shown"] == "raised"
    assert _show(client, "c2").get_json()["shown"] == "pinned"


def test_show_opens_a_window_at_the_path_when_the_app_has_no_pinned_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    app = shell_application(
        tmp_path,
        build_inventory(
            write_two_app_registry(tmp_path, registry_row_toml("buddy", "http://localhost:7002")), broadcaster
        ),
        broadcaster,
    )
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    minimized = _window_id_at(client, "buddy", "/?doc=agent-2")
    assert _op(client, "minimize", {"window": minimized, "client": "c1"}, None).status_code == 200

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert answer["shown"] == "opened"
    assert answer["window_id"] not in (None, minimized)
    assert _paths_by_window(client) == {minimized: "/?doc=agent-2", answer["window_id"]: _SHOW_PATH}
    on_top = answer["layout"]["placements"][-1]
    assert (on_top["window_id"], on_top["is_minimized"]) == (answer["window_id"], False)
    assert _show_messages(client_queue) == [({"window": answer["window_id"], "is_detached": False}, "c1", "buddy")]


# What a second show puts up while the first one's window is still unattended (contracts.md section 4.4a).
_LATER_SHOW_PATH = "/?doc=agent-9"


def _show_path(client: FlaskClient, path: str) -> Any:
    """An app's show of ``path`` for c1 that names no page to repoint, as the chat app's auto-open sends it."""
    return _op(client, "show", {"app": "buddy", "path": path, "client": "c1"}, _BUDDY_REQUESTER)


def _heartbeat_reporting(client: FlaskClient, report: dict[str, Any], seconds_ago: float) -> None:
    """A heartbeat of c1's page, its newest input ``seconds_ago``, reporting ``report`` of one window."""
    beat = client.post(
        "/api/presence/heartbeat",
        json={"input_age_seconds": seconds_ago, "client_id": "c1", "input_windows": [report]},
        headers=identity_headers(_BOB_IDENTITY),
    )
    assert beat.status_code == 200


def _clicked_in(client: FlaskClient, window_id: str, seconds_ago: float, is_window_dated: bool = True) -> None:
    """A heartbeat of c1's page reporting a click in ``window_id`` ``seconds_ago``; a page from before the per-window
    age (not ``is_window_dated``) dates it only by the heartbeat's own age."""
    report: dict[str, Any] = {"window_id": window_id, "app": "buddy", "kind": "input"}
    if is_window_dated:
        report["input_age_seconds"] = seconds_ago
    _heartbeat_reporting(client, report, seconds_ago)


def _save_c1_layout(client: FlaskClient, window_id: str, is_brought_forward: bool) -> None:
    """Save c1's layout as its page does after the person's gesture: ``window_id`` brought to the front, or else moved
    where it stands in the stack."""
    layout = client.get("/api/placements/home?client=c1").get_json()
    placement = next(placement for placement in layout["placements"] if placement["window_id"] == window_id)
    others = [placement for placement in layout["placements"] if placement["window_id"] != window_id]
    if is_brought_forward:
        placements = [*others, {**placement, "is_minimized": False}]
    else:
        moved = {**placement, "frame": {**placement["frame"], "x": placement["frame"]["x"] / 2 + 0.01}}
        placements = [moved if entry["window_id"] == window_id else entry for entry in layout["placements"]]
    saved = client.post(
        "/api/placements/home",
        json={
            "client_id": "c1",
            "save_id": "save-00000000000000bb",
            "base_updated_at": layout["updated_at"],
            "placements": placements,
        },
    )
    assert saved.status_code == 200 and saved.get_json()["updated_at"] is not None


# CLEANUP: drop the undated case with the shell's fallback for pages that send no per-window age (shell/state.py).
@pytest.mark.parametrize("is_window_dated", [True, False])
def test_a_show_never_repoints_the_window_an_earlier_show_put_up_until_the_person_clicks_in_it(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, is_window_dated: bool
) -> None:
    """An app's show puts its path in the pinned window; a second show while nobody has touched that window opens a
    window of its own rather than replacing what the first put up. A click in the pinned window from before the first
    show changes nothing; one after it does, and the next show takes the pinned window again. A page that dates no
    window's input is dated by its heartbeat's newest input instead."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])
    first = _show_path(client, _SHOW_PATH).get_json()
    assert (first["shown"], first["window_id"]) == ("pinned", pinned_id)

    second = _show_path(client, _LATER_SHOW_PATH).get_json()

    assert second["shown"] == "opened"
    assert second["window_id"] != pinned_id
    window_paths = second["layout"]["window_paths"]
    assert window_paths[pinned_id]["path"] == _SHOW_PATH
    assert _paths_by_window(client)[second["window_id"]] == _LATER_SHOW_PATH

    _clicked_in(client, pinned_id, seconds_ago=3600.0, is_window_dated=is_window_dated)
    third = _show_path(client, "/?doc=agent-10").get_json()
    assert third["shown"] == "opened"
    assert third["layout"]["window_paths"][pinned_id]["path"] == _SHOW_PATH

    _clicked_in(client, pinned_id, seconds_ago=0.0, is_window_dated=is_window_dated)
    fourth = _show_path(client, "/?doc=agent-11").get_json()
    assert (fourth["shown"], fourth["window_id"]) == ("pinned", pinned_id)
    assert fourth["layout"]["window_paths"][pinned_id]["path"] == "/?doc=agent-11"


def test_a_raise_for_an_app_holds_the_window_too_and_the_hold_outlives_a_restart_of_the_shell(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A show that only raises a window already showing its path has still put that path in front of the person:
    the window is held the same way, and the hold is on disk, so a shell restarted in between (an update restarts
    it) still opens a later show in a window of its own."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])
    navigated = _op(client, "navigate", {"window": "pinned", "path": _SHOW_PATH, "client": "c1"}, _BUDDY_REQUESTER)
    assert navigated.status_code == 200
    assert _show_path(client, _SHOW_PATH).get_json()["shown"] == "raised"

    restarted = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    restarted_client = restarted.test_client()
    _register_client(restarted, "c1", "home")
    later = _show_path(restarted_client, _LATER_SHOW_PATH).get_json()

    assert later["shown"] == "opened"
    assert later["layout"]["window_paths"][pinned_id]["path"] == _SHOW_PATH


def test_the_person_bringing_a_held_window_forward_releases_it_and_moving_it_where_it_stands_does_not(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The person bringing the held window to the front of their own layout (its taskbar entry, its chrome) has seen
    what the show put there: the next show takes the window again. Moving it without bringing it forward, as when it
    is in front already, releases nothing."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])
    assert _show_path(client, _SHOW_PATH).get_json()["shown"] == "pinned"

    _save_c1_layout(client, pinned_id, is_brought_forward=False)
    second = _show_path(client, _LATER_SHOW_PATH).get_json()
    assert second["shown"] == "opened"
    assert second["layout"]["window_paths"][pinned_id]["path"] == _SHOW_PATH

    _save_c1_layout(client, pinned_id, is_brought_forward=True)
    third = _show_path(client, "/?doc=agent-10").get_json()
    assert (third["shown"], third["window_id"]) == ("pinned", pinned_id)


@pytest.mark.parametrize("is_reached", [False, True])
def test_focus_landing_in_a_page_that_reports_no_input_releases_its_window_only_when_it_reached_it(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, is_reached: bool
) -> None:
    """A page that binds no contract only ever reports focus. Focus landing as the shell raised the window says
    nobody reached it, and the hold stays; focus landing with no raise or message of the shell's behind it is the
    person reaching the window, and releases it."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])
    assert _show_path(client, _SHOW_PATH).get_json()["shown"] == "pinned"
    report: dict[str, Any] = {"window_id": pinned_id, "app": "buddy", "kind": "focus"}
    if is_reached:
        report = {**report, "is_reached": True, "input_age_seconds": 0.0}

    _heartbeat_reporting(client, report, seconds_ago=0.0)
    later = _show_path(client, _LATER_SHOW_PATH).get_json()

    assert (later["shown"] == "pinned") is is_reached


@pytest.mark.parametrize("asked_by", ["own_page", "app_for_the_person"])
def test_a_show_the_person_asked_for_holds_no_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, asked_by: str
) -> None:
    """A shell page's show is the person's own click, and so is an app's show that says the person asked for it (the
    chat app's, for a notification they opened): what it puts in the pinned window counts as seen, and an app's show
    right after it takes the pinned window as before."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])
    if asked_by == "own_page":
        asked = client.post(
            "/api/clients/c1/show",
            json={"app": "buddy", "path": _SHOW_PATH},
            headers=_PAGE_HEADERS,
            environ_base=_NOT_LOOPBACK,
        )
    else:
        asked = _op(
            client,
            "show",
            {"app": "buddy", "path": _SHOW_PATH, "client": "c1", "is_asked_by_person": True},
            _BUDDY_REQUESTER,
        )
    assert asked.get_json()["shown"] == "pinned"

    later = _show_path(client, _LATER_SHOW_PATH).get_json()

    assert (later["shown"], later["window_id"]) == ("pinned", pinned_id)


def _pull_out(
    client: FlaskClient, window_id: str, client_id: str = "c1", desktop_id: str = "home", is_ghost_hidden: bool = False
) -> None:
    """Save the client's layout with ``window_id`` pulled out, as the desktop's page does once the chrome has it."""
    layout = client.get(f"/api/placements/{desktop_id}?client={client_id}").get_json()
    placements = [
        {**placement, "is_detached": True, "is_minimized": is_ghost_hidden}
        if placement["window_id"] == window_id
        else placement
        for placement in layout["placements"]
    ]
    saved = client.post(
        f"/api/placements/{desktop_id}",
        json={
            "client_id": client_id,
            "save_id": "save-00000000000000aa",
            "base_updated_at": layout["updated_at"],
            "placements": placements,
        },
    )
    assert saved.status_code == 200


def test_a_page_shows_a_path_for_its_own_client_through_the_show_route(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A shell page, which cannot reach the loopback op route, runs the same ``show`` for its own client: with nothing
    showing the path and no window on a repointable page, the pinned window is pointed at it for that client alone."""
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    pinned_id = next(window["id"] for window in _desktop_windows(client) if window["is_pinned"])
    drain_messages(client_queue)

    shown = client.post(
        "/api/clients/c1/show",
        json={"app": "buddy", "path": _SHOW_PATH, "repoint": [_REPOINTABLE_PAGE]},
        headers=_PAGE_HEADERS,
        environ_base=_NOT_LOOPBACK,
    )

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"], answer["client_id"]) == ("pinned", pinned_id, "c1")
    assert answer["layout"]["window_paths"][pinned_id]["path"] == _SHOW_PATH
    assert client.get("/api/placements/home?client=c2").get_json()["window_paths"] == {}
    assert len([window for window in _desktop_windows(client) if window["app"] == "buddy"]) == 1
    assert _show_messages(client_queue) == [({"window": pinned_id, "is_detached": False}, "c1", "")]


def test_the_show_route_refuses_a_repoint_entry_that_is_not_a_page(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    app = _pinned_shell(tmp_path, broadcaster, pin=("/", "plain", "independent", "bar"))
    client = app.test_client()
    _register_client(app, "c1", "home")
    paths_before = _paths_by_window(client)

    refused = client.post("/api/clients/c1/show", json={"app": "buddy", "path": _SHOW_PATH, "repoint": ["/?a=b"]})

    assert refused.status_code == 400
    assert _paths_by_window(client) == paths_before


def _show_messages(client_queue: "queue.Queue[str | None]") -> list[tuple[Any, Any, Any]]:
    return [(args, target, requester) for op, args, target, requester in _layout_ops(client_queue) if op == "show"]


def test_show_leaves_a_pulled_out_window_already_showing_the_path_out_and_asks_its_client_to_show_it(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A pulled-out window is on screen in a desktop window of the chrome's own, which only the client's page can
    bring forward: the layout is left as it stands (the window stays out, nothing is restacked) and the client alone
    is asked, as a ``show`` layout op naming the window, to show it."""
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    other_queue = _register_client(app, "c2", "home")
    pulled_out = _window_id_at(client, "buddy", _SHOW_PATH)
    _window_id_at(client, "terminal", "/?session=t1")
    _pull_out(client, pulled_out)
    placements_before = _placements(client, "c1")
    drain_messages(client_queue)
    drain_messages(other_queue)

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"], answer["desktop_id"]) == ("raised", pulled_out, "home")
    assert _placements(client, "c1") == placements_before
    assert _show_messages(client_queue) == [({"window": pulled_out, "is_detached": True}, "c1", "buddy")]
    assert _show_messages(other_queue) == []


def test_show_leaves_the_client_on_its_desktop_for_a_pulled_out_window_on_another(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A pulled-out window's desktop window is not the main window's desktop, so showing it switches nothing."""
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    elsewhere = _window_id_at(client, "buddy", _SHOWING_PATH, desktop_id="research")
    _pull_out(client, elsewhere, desktop_id="research")
    assert _op(client, "load", {"desktop": "home", "client": "c1"}, None).status_code == 200
    drain_messages(client_queue)

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"], answer["desktop_id"]) == ("raised", elsewhere, "research")
    recorded = _shell(app).clients.get_client("c1")
    assert recorded is not None and recorded.active_desktop == "home"
    assert _placement_of(client, elsewhere, desktop_id="research")["is_detached"] is True
    messages = drain_messages(client_queue)
    assert "active_desktop_changed" not in [message["type"] for message in messages]
    assert [message["args"] for message in messages if message["type"] == "layout_op"] == [
        {"window": elsewhere, "is_detached": True}
    ]


def test_show_repoints_a_pulled_out_window_with_its_ghost_hidden_and_leaves_it_out(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """A pulled-out window whose ghost is hidden is still on screen in the chrome's window, so it is repointed
    before the pinned window is: pointed at the path, left out, and shown there."""
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    pulled_out = _window_id_at(client, "buddy", "/?doc=agent-2")
    _pull_out(client, pulled_out, is_ghost_hidden=True)
    drain_messages(client_queue)

    shown = _show(client)

    assert shown.status_code == 200
    answer = shown.get_json()
    assert (answer["shown"], answer["window_id"]) == ("navigated", pulled_out)
    assert _paths_by_window(client)[pulled_out] == _SHOW_PATH
    placement = _placement_of(client, pulled_out)
    assert (placement["is_detached"], placement["is_minimized"]) == (True, True)
    assert _show_messages(client_queue) == [({"window": pulled_out, "is_detached": True}, "c1", "buddy")]


# Section 8: ops on a window the client popped out into its own window (plan-popped-out-layout-ops.md)


def _popped_out_on_research(client: FlaskClient, app: Flask) -> tuple["queue.Queue[str | None]", str]:
    """A connected client on home with a terminal window of the research desktop popped out: the client's queue, drained,
    and the window."""
    client_queue = _register_client(app, "c1", "home")
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    window_id = _window_id_at(client, "terminal", "/?session=t1", desktop_id="research")
    _window_id_at(client, "files", "/notes/", desktop_id="research")
    _pull_out(client, window_id, desktop_id="research")
    drain_messages(client_queue)
    return client_queue, window_id


_PLACEMENT_VERBS = [
    pytest.param("minimize", {}, id="minimize"),
    pytest.param("restore", {}, id="restore"),
    pytest.param("maximize", {}, id="maximize"),
    pytest.param("place", {"state": "SNAPPED_LEFT"}, id="place-state"),
    pytest.param("place", {"frame": {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5}}, id="place-frame"),
]


@pytest.mark.parametrize(("op", "extra"), _PLACEMENT_VERBS)
def test_a_placement_verb_on_a_popped_out_window_is_refused_and_changes_nothing(
    client: FlaskClient, app: Flask, op: str, extra: dict[str, Any]
) -> None:
    """The pop-out is the user's arrangement: without ``force`` the op is refused with 423, the layout file is left as
    it was, and the desktop switch ``args.desktop`` asks for is not made either."""
    client_queue, window_id = _popped_out_on_research(client, app)
    layout_file = _shell(app).state_directory / "placements" / "research" / "c1.json"
    stored_before = layout_file.read_text()

    refused = _op(client, op, {"window": window_id, "desktop": "research", "client": "c1", **extra}, None)

    assert refused.status_code == 423
    assert window_id in refused.get_json()["detail"] and "force" in refused.get_json()["detail"]
    assert layout_file.read_text() == stored_before
    assert _shell(app).active_desktop_of_client("c1") == "home"
    assert drain_messages(client_queue) == []


@pytest.mark.parametrize(
    ("op", "extra", "expected"),
    [
        pytest.param("minimize", {}, ("NORMAL", True), id="minimize"),
        pytest.param("restore", {}, ("NORMAL", False), id="restore"),
        pytest.param("maximize", {}, ("MAXIMIZED", False), id="maximize"),
        pytest.param("place", {"state": "SNAPPED_LEFT"}, ("SNAPPED_LEFT", False), id="place-state"),
    ],
)
def test_a_forced_placement_verb_brings_the_window_back_onto_its_own_desktop(
    client: FlaskClient, app: Flask, op: str, extra: dict[str, Any], expected: tuple[str, bool]
) -> None:
    """With ``force`` the op applies and the window is back on its desktop (a forced minimize puts it there out of
    sight rather than hiding only its ghost), the answer says it was brought back, and the client's desktop window
    keeps the desktop it shows."""
    client_queue, window_id = _popped_out_on_research(client, app)

    forced = _op(
        client, op, {"window": window_id, "desktop": "research", "client": "c1", "force": True, **extra}, None
    )

    assert forced.status_code == 200
    answer = forced.get_json()
    assert (answer["is_brought_back"], answer["is_raised_in_own_window"]) == (True, False)
    placement = _placement_of(client, window_id, desktop_id="research")
    assert (placement["is_detached"], placement["state"], placement["is_minimized"]) == (False, *expected)
    assert _shell(app).active_desktop_of_client("c1") == "home"
    assert "active_desktop_changed" not in [message["type"] for message in drain_messages(client_queue)]


_PANEL_ROW = registry_row_toml("panel", "http://localhost:7003", window=WindowSettings(can_maximize=False))


def _shell_with_a_panel_that_cannot_maximize(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> Flask:
    """The shell over the two-app registry plus a ``panel`` app declaring ``can_maximize = false``."""
    registry_path = write_two_app_registry(tmp_path, _PANEL_ROW)
    return shell_application(tmp_path, build_inventory(registry_path, broadcaster), broadcaster)


@pytest.mark.parametrize(
    ("op", "extra"),
    [
        pytest.param("maximize", {}, id="maximize"),
        *(pytest.param("place", {"state": state.value}, id=f"place-{state.value}") for state in PLACEABLE_STATES),
    ],
)
def test_an_op_setting_a_state_on_a_window_that_cannot_maximize_is_refused_and_changes_nothing(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, op: str, extra: dict[str, Any]
) -> None:
    """Desktop contracts.md section 10: the op is refused with 400, forced or not, the layout file is left as it was,
    and the client hears nothing."""
    app = _shell_with_a_panel_that_cannot_maximize(tmp_path, broadcaster)
    client = app.test_client()
    client_queue = _register_client(app, "c1", "home")
    window_id = _open_window(client, "panel", "/").get_json()["window"]["id"]
    layout_file = _shell(app).state_directory / "placements" / "home" / "c1.json"
    stored_before = layout_file.read_text()
    drain_messages(client_queue)

    refused = _op(client, op, {"window": window_id, "client": "c1", **extra}, None)
    forced = _op(client, op, {"window": window_id, "client": "c1", "force": True, **extra}, None)

    assert (refused.status_code, forced.status_code) == (400, 400)
    assert window_id in refused.get_json()["detail"] and "can_maximize = false" in refused.get_json()["detail"]
    assert layout_file.read_text() == stored_before
    assert drain_messages(client_queue) == []


def test_a_window_that_cannot_maximize_is_still_placed_at_a_frame_beside_windows_that_maximize(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    app = _shell_with_a_panel_that_cannot_maximize(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    panel_id = _open_window(client, "panel", "/").get_json()["window"]["id"]
    terminal_id = _open_window(client, "terminal", "/?session=t1").get_json()["window"]["id"]
    frame = {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4}

    placed = _op(client, "place", {"window": panel_id, "client": "c1", "frame": frame}, None)
    maximized = _op(client, "maximize", {"window": terminal_id, "client": "c1"}, None)

    assert (placed.status_code, maximized.status_code) == (200, 200)
    assert [
        (placement["window_id"], placement["state"], placement["frame"]) for placement in _placements(client, "c1")
    ][0] == (panel_id, "NORMAL", frame)
    assert _placement_of(client, terminal_id)["state"] == "MAXIMIZED"


def test_a_window_whose_app_left_the_registry_is_maximized_like_a_standard_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    app = _shell_with_a_panel_that_cannot_maximize(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    window_id = _open_window(client, "panel", "/").get_json()["window"]["id"]
    refused = _op(client, "maximize", {"window": window_id, "client": "c1"}, None)

    write_two_app_registry(tmp_path)
    _shell(app).inventory.reload_registry()
    maximized = _op(client, "maximize", {"window": window_id, "client": "c1"}, None)

    assert (refused.status_code, maximized.status_code) == (400, 200)
    assert _placement_of(client, window_id)["state"] == "MAXIMIZED"


@pytest.mark.parametrize(
    ("op", "args", "status"),
    [
        pytest.param("refresh", {"window": "win-00000000000000ff"}, 404, id="refresh-of-a-missing-window"),
        pytest.param(
            "wallpaper", {"wallpaper": {"kind": "bundled", "name": "nope"}}, 404, id="wallpaper-that-does-not-exist"
        ),
    ],
)
def test_an_op_that_fails_leaves_the_client_on_its_desktop(
    client: FlaskClient, app: Flask, op: str, args: dict[str, Any], status: int
) -> None:
    """``args.desktop`` switches the client only once the op has been applied."""
    _register_client(app, "c1", "home")
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})

    failed = _op(client, op, {**args, "desktop": "research", "client": "c1"}, None)

    assert failed.status_code == status
    assert _shell(app).active_desktop_of_client("c1") == "home"


@pytest.mark.parametrize(
    ("op", "is_minimized"),
    [pytest.param("minimize", True, id="minimize"), pytest.param("open", False, id="open-finding-it")],
)
def test_a_disconnected_clients_pulled_out_window_is_not_a_pop_out_and_comes_back(
    client: FlaskClient, app: Flask, op: str, is_minimized: bool
) -> None:
    """A client with no window connected has no pop-out on screen, only a record of one: the op applies without
    ``force``, and brings the window back, so the pop-out reopened at the client's next launch closes."""
    _register_client(app, "c1", "home")
    window_id = _window_id_at(client, "terminal", "/?session=t1")
    _pull_out(client, window_id)
    _shell(app).broadcaster.shutdown()

    names_window = {"window": window_id} if op == "minimize" else {"app": "terminal", "path": "/?session=t1"}
    applied = _op(client, op, {**names_window, "client": "c1"}, None)

    assert applied.status_code == 200
    assert (applied.get_json()["window_id"], applied.get_json()["is_brought_back"]) == (window_id, True)
    placement = _placement_of(client, window_id)
    assert (placement["is_detached"], placement["is_minimized"]) == (False, is_minimized)


def test_focus_raises_a_popped_out_window_in_its_own_window_and_leaves_it_out(client: FlaskClient, app: Flask) -> None:
    """``focus`` asks the client's windows to raise the pop-out, leaves the placement (its hidden ghost included) as
    it stands, and keeps the client on its desktop; ``force`` changes none of that."""
    client_queue, window_id = _popped_out_on_research(client, app)
    _pull_out(client, window_id, desktop_id="research", is_ghost_hidden=True)
    drain_messages(client_queue)
    placements_before = _placements(client, "c1", "research")

    for args in ({}, {"force": True}):
        focused = _op(client, "focus", {"window": window_id, "desktop": "research", "client": "c1", **args}, None)

        assert focused.status_code == 200
        answer = focused.get_json()
        assert (answer["is_raised_in_own_window"], answer["is_brought_back"]) == (True, False)
        assert _placements(client, "c1", "research") == placements_before
        assert _layout_ops(client_queue) == [("show", {"window": window_id, "is_detached": True}, "c1", "")]
    assert _shell(app).active_desktop_of_client("c1") == "home"


def test_an_open_that_finds_a_popped_out_window_at_the_path_raises_it_in_its_own_window(
    client: FlaskClient, app: Flask
) -> None:
    """A ``beside`` naming another popped-out window is not reported unpaired: the open opened nothing to pair."""
    client_queue = _register_client(app, "c1", "home")
    window_id = _window_id_at(client, "terminal", "/?session=t1")
    _pull_out(client, window_id)
    partner = _window_id_at(client, "files", "/notes/")
    _pull_out(client, partner)
    placements_before = _placements(client, "c1")
    drain_messages(client_queue)

    found = _op(client, "open", {"app": "terminal", "path": "/?session=t1", "beside": partner, "client": "c1"}, None)

    assert found.status_code == 200
    answer = found.get_json()
    assert (answer["window_id"], answer["is_raised_in_own_window"], answer["unpaired_beside"]) == (
        window_id,
        True,
        None,
    )
    assert _placements(client, "c1") == placements_before
    assert _layout_ops(client_queue) == [("show", {"window": window_id, "is_detached": True}, "c1", "")]
    # Asked for another window at the path, the open opens one: the pop-out is left alone.
    another = _op(
        client, "open", {"app": "terminal", "path": "/?session=t1", "client": "c1", "if_present": "new"}, None
    )
    assert another.get_json()["window_id"] != window_id
    assert _placement_of(client, window_id)["is_detached"] is True


def test_an_open_beside_a_popped_out_window_opens_unpaired_unless_forced(client: FlaskClient, app: Flask) -> None:
    """The pairing would pull the partner back onto the desktop: without ``force`` the window opens where a plain
    open puts it and the answer names the partner it did not pair with; with ``force`` the partner comes back and the
    two are paired."""
    _register_client(app, "c1", "home")
    anchor = _window_id_at(client, "terminal", "/?session=t1")
    _op(
        client,
        "place",
        {"window": anchor, "frame": {"x": 0.05, "y": 0.1, "width": 0.4, "height": 0.7}, "client": "c1"},
        None,
    )
    _pull_out(client, anchor)

    unpaired = _op(client, "open", {"app": "files", "path": "/notes/", "beside": anchor, "client": "c1"}, None)

    assert unpaired.status_code == 200
    answer = unpaired.get_json()
    assert (answer["unpaired_beside"], answer["is_brought_back"]) == (anchor, False)
    opened = _placement_of(client, answer["window_id"])
    assert (opened["frame"]["width"], opened["frame"]["height"]) == (0.6, 0.7)
    assert _placement_of(client, anchor)["is_detached"] is True

    forced = _op(
        client, "open", {"app": "files", "path": "/other/", "beside": anchor, "client": "c1", "force": True}, None
    )

    assert forced.status_code == 200
    answer = forced.get_json()
    assert (answer["unpaired_beside"], answer["is_brought_back"]) == (None, True)
    assert _placement_of(client, anchor)["is_detached"] is False
    assert _placement_of(client, answer["window_id"])["frame"] == {"x": 0.45, "y": 0.1, "width": 0.5, "height": 0.7}


def test_close_and_navigate_never_ask_about_a_popped_out_window(client: FlaskClient, app: Flask) -> None:
    _register_client(app, "c1", "home")
    window_id = _window_id_at(client, "terminal", "/?session=t1")
    _pull_out(client, window_id)

    navigated = _op(client, "navigate", {"window": window_id, "path": "/?session=t2", "client": "c1"}, None)
    assert navigated.status_code == 200
    assert _placement_of(client, window_id)["is_detached"] is True
    assert _op(client, "close", {"window": window_id, "client": "c1"}, None).status_code == 200
    assert _desktop_windows(client) == []


def test_an_op_that_shows_a_desktop_window_to_a_client_with_only_pop_outs_open_says_so(
    client: FlaskClient, app: Flask
) -> None:
    """The client is connected through a pop-out alone: the op is stored for its desktop window, and the answer says
    that no desktop window is open to show it yet."""
    _record_client(app, "c1", "home")
    pop_out_queue = _shell(app).broadcaster.register()
    _shell(app).broadcaster.set_pop_out_info(pop_out_queue, "c1")

    opened = _op(client, "open", {"app": "files", "path": "/notes/"}, None)

    assert opened.status_code == 200
    assert (opened.get_json()["client_id"], opened.get_json()["has_no_desktop_window"]) == ("c1", True)
    assert _placement_of(client, opened.get_json()["window_id"])["is_minimized"] is False
    _register_client(app, "c1", "home")
    focused = _op(client, "focus", {"window": opened.get_json()["window_id"], "client": "c1"}, None)
    assert focused.get_json()["has_no_desktop_window"] is False


def test_a_page_open_for_a_client_with_only_pop_outs_open_says_the_window_waits_for_a_desktop_window(
    client: FlaskClient, app: Flask
) -> None:
    """A link opened from a pop-out with the main window closed: the window is placed on the desktop, and the answer
    says no desktop window shows it, so the page can tell the user; a minimized open is out of sight anyway."""
    _record_client(app, "c1", "home")
    _shell(app).broadcaster.set_pop_out_info(_shell(app).broadcaster.register(), "c1")

    alone = _open_window(client, "files", "/notes/")
    minimized = _open_window(client, "files", "/later/", minimized=True)
    _register_client(app, "c1", "home")
    with_desktop = _open_window(client, "files", "/notes/")

    assert (alone.status_code, alone.get_json()["has_no_desktop_window"]) == (201, True)
    assert minimized.get_json()["has_no_desktop_window"] is False
    assert (with_desktop.status_code, with_desktop.get_json()["has_no_desktop_window"]) == (200, False)


def test_the_inventory_lists_every_clients_popped_out_windows_with_their_ghosts(
    client: FlaskClient, app: Flask
) -> None:
    _popped_out_on_research(client, app)
    hidden = _window_id_at(client, "files", "/hidden/")
    _pull_out(client, hidden, is_ghost_hidden=True)
    _record_client(app, "c2", "home")
    away = _window_id_at(client, "files", "/away/", client_id="c2")
    _pull_out(client, away, client_id="c2")

    clients = {entry["id"]: entry for entry in client.get("/api/inventory").get_json()["clients"]}

    research_window = next(
        placement["window_id"] for placement in _placements(client, "c1", "research") if placement["is_detached"]
    )
    assert clients["c1"]["popped_out"] == [
        {"window_id": hidden, "desktop_id": "home", "is_ghost_hidden": True},
        {"window_id": research_window, "desktop_id": "research", "is_ghost_hidden": False},
    ]
    assert clients["c2"]["is_connected"] is False
    assert clients["c2"]["popped_out"] == [{"window_id": away, "desktop_id": "home", "is_ghost_hidden": False}]


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        pytest.param({"path": _SHOW_PATH}, "app", id="no-app"),
        pytest.param({"app": "buddy"}, "path", id="no-path"),
        pytest.param({"app": "nobody", "path": _SHOW_PATH}, "nobody", id="unregistered-app"),
        pytest.param({"app": "buddy", "path": _SHOW_PATH, "showing": ["agent-1"]}, "agent-1", id="unrooted-showing"),
        pytest.param({"app": "buddy", "path": _SHOW_PATH, "repoint": ["list"]}, "list", id="unrooted-repoint"),
        pytest.param({"app": "buddy", "path": _SHOW_PATH, "repoint": ["/?doc=x"]}, "/?doc=x", id="repoint-query"),
        pytest.param({"app": "buddy", "path": _SHOW_PATH, "repoint": ["/#top"]}, "/#top", id="repoint-fragment"),
    ],
)
def test_a_show_without_an_app_and_paths_it_can_use_is_a_400(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, args: dict[str, Any], fragment: str
) -> None:
    app = _pinned_shell(tmp_path, broadcaster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    refused = _op(client, "show", {**args, "client": "c1"}, _BUDDY_REQUESTER)
    assert refused.status_code == 400
    assert fragment in refused.get_json()["detail"]


# The arrival (desktop plan section 3.10)

_ALICE = RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com")
_BOB = RequestIdentity(owner=False, user_id="user-bob", email="bob@example.com")
_OWNER = RequestIdentity(owner=True, user_id="user-owner", email="owner@example.com")


def test_a_client_arriving_under_a_user_id_that_could_not_name_a_file_is_refused(client: FlaskClient) -> None:
    headers = identity_headers(RequestIdentity(owner=False, user_id="bob smith/.."))

    response = client.post("/api/browsers/bob-laptop/arrive", headers=headers)

    assert response.status_code == 400
    assert response.get_json() == {"detail": "invalid user id 'bob smith/..'"}


def _arrive(client: FlaskClient, browser_id: str, identity: RequestIdentity | None) -> dict[str, Any]:
    headers = {} if identity is None else identity_headers(identity)
    response = client.post(f"/api/browsers/{browser_id}/arrive", headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _client_of(browser_id: str, identity: RequestIdentity) -> str:
    return str(client_id_of_browser(BrowserId(browser_id), identity))


def test_an_arrival_before_the_registry_is_read_lands_nowhere_and_records_nothing(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The default desktop is only created once the registry has been read, so until then there is no desktop to
    land on, none to seed a visitor's from, and no record to write."""
    unread = AppInventory(
        registry_path=write_two_app_registry(tmp_path), broadcaster=broadcaster, liveness_prober=FakeLivenessProber()
    )
    app = shell_application(tmp_path, unread, broadcaster)
    assert _arrive(app.test_client(), "c-early", _ALICE) == {
        "client_id": _client_of("c-early", _ALICE),
        "desktop_id": None,
        "created_desktop": None,
        "replaced_desktop_name": None,
    }
    assert _shell(app).clients.list_clients() == []
    assert _shell(app).users.list_users() == []
    assert _shell(app).list_desktops() == []


def test_the_owner_and_an_anonymous_client_arrive_on_their_recorded_desktop_or_the_first(
    client: FlaskClient, app: Flask
) -> None:
    assert _arrive(client, "c-new", None) == {
        "client_id": "c-new",
        "desktop_id": "home",
        "created_desktop": None,
        "replaced_desktop_name": None,
    }
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    _record_client(app, "c-owner", "research")
    assert _arrive(client, "c-owner", _OWNER)["desktop_id"] == "research"
    # Arriving makes no desktop and records no user for either of them, but the client is recorded on its landing.
    assert [desktop["id"] for desktop in client.get("/api/desktops").get_json()["desktops"]] == ["home", "research"]
    assert _shell(app).users.list_users() == []
    new_client = _shell(app).clients.get_client("c-new")
    assert new_client is not None and new_client.active_desktop == "home" and new_client.user_id is None


def test_one_browser_is_a_client_of_their_own_for_each_person_who_arrives_in_it(
    client: FlaskClient, app: Flask
) -> None:
    """A browser whose user switches accounts names itself by one id whoever is signed in. Each person's view
    there (the desktop they are on, their layouts) is a client of their own, so nobody lands where another left
    the browser."""
    shell = _shell(app)
    alices = _arrive(client, "c-shared", _ALICE)
    assert alices["desktop_id"] == "alice" and alices["client_id"] != "c-shared"
    opened = _open_window(client, "terminal", "/?session=terminal-1", client_id=alices["client_id"])
    assert opened.status_code == 201

    # The owner signs in on that browser: they land on the first desktop, not on the one made for her.
    owners = _arrive(client, "c-shared", _OWNER)
    assert owners["client_id"] == "c-shared" and owners["desktop_id"] == "home"
    # Before the workspace's proxies name an account for the owner, the owner is that same client.
    assert _arrive(client, "c-shared", None)["client_id"] == "c-shared"
    # Her layout of the desktop they both open is not the owner's.
    assert [placement["window_id"] for placement in _placements(client, alices["client_id"])] == [
        opened.get_json()["window"]["id"]
    ]
    assert _placements(client, "c-shared") == []

    # Each comes back to where they were in that browser, whoever used it in between.
    client.post("/api/desktops", json={"name": "Research", "color": "#12B5A5", "glyph": 4})
    _record_client(app, "c-shared", "research")
    _record_client(app, alices["client_id"], "home")
    assert _arrive(client, "c-shared", _ALICE)["desktop_id"] == "home"
    assert _arrive(client, "c-shared", _OWNER)["desktop_id"] == "research"
    alices_record = shell.clients.get_client(alices["client_id"])
    owners_record = shell.clients.get_client("c-shared")
    assert alices_record is not None and alices_record.participant == "user:user-alice"
    assert owners_record is not None and owners_record.user_id is None

    # Another visitor there is a third client, and hers in another browser a fourth.
    client_ids = {
        "c-shared",
        alices["client_id"],
        _arrive(client, "c-shared", _BOB)["client_id"],
        _arrive(client, "c-alice-phone", _ALICE)["client_id"],
    }
    assert len(client_ids) == 4


def test_a_page_learns_its_client_without_arriving(client: FlaskClient, app: Flask) -> None:
    """The lookup answers the client an arrival would, and records nothing: a page whose arrival failed still runs
    as the right client."""
    for identity in (_ALICE, _OWNER):
        looked_up = client.get("/api/browsers/c-laptop/client", headers=identity_headers(identity))
        assert looked_up.status_code == 200
        assert looked_up.get_json() == {"client_id": _client_of("c-laptop", identity)}
    assert client.get("/api/browsers/c-laptop/client").get_json() == {"client_id": "c-laptop"}
    assert _shell(app).clients.list_clients() == []
    assert _arrive(client, "c-laptop", _ALICE)["client_id"] == _client_of("c-laptop", _ALICE)
    refused = client.get("/api/browsers/c%20laptop/client")
    assert refused.status_code == 400 and refused.get_json() == {"detail": "invalid browser id 'c laptop'"}


def test_nobody_arrives_as_the_browser_another_persons_client_id_would_name(client: FlaskClient, app: Flask) -> None:
    """A client id is public (every page reads the clients), so sending a visitor's as a browser id must not hand
    the owner her record or move it: the shell refuses an id it derived wherever a browser id is read."""
    alices_client_id = _arrive(client, "c-laptop", _ALICE)["client_id"]
    _record_client(app, alices_client_id, "home")
    before = _shell(app).clients.get_client(alices_client_id)

    for identity in (_OWNER, _BOB, _ALICE):
        headers = identity_headers(identity)
        assert client.post(f"/api/browsers/{alices_client_id}/arrive", headers=headers).status_code == 400
        assert client.get(f"/api/browsers/{alices_client_id}/client", headers=headers).status_code == 400

    assert _shell(app).clients.list_clients() == [before]


_REPORTS_PATH = StoredWindowPath(path=WindowPath("/reports"), title=WindowTitle("Reports"))


def _record_shared_client_of_alice(client: FlaskClient, app: Flask, desktop_id: str) -> str:
    """A browser's one record as a shell from before per-person clients left it when Alice arrived last: under the
    browser's own id, naming her, with the layout and the window path she had there. Answers her window's id."""
    shell = _shell(app)
    shell.clients.record_arrival(
        ClientId("c-old"), UserId("user-alice"), ParticipantKey("user:user-alice"), DesktopId(desktop_id), TEST_NOW
    )
    window_id = _open_window(client, "files", "/", client_id="c-old").get_json()["window"]["id"]
    shell.window_paths.set_path(ClientId("c-old"), WindowId(window_id), _REPORTS_PATH, lambda: {WindowId(window_id)})
    return window_id


def _window_paths(app: Flask, client_id: str, window_id: str) -> dict[WindowId, StoredWindowPath]:
    return _shell(app).window_paths.read_paths(ClientId(client_id), {WindowId(window_id)})


def test_a_visitors_client_from_before_per_person_clients_is_still_hers_when_she_returns(
    client: FlaskClient, app: Flask
) -> None:
    _arrive(client, "c-alice-phone", _ALICE)
    window_id = _record_shared_client_of_alice(client, app, "home")

    arrival = _arrive(client, "c-old", _ALICE)

    # A returning client: she lands where that browser was, with the layout and the window path she had there.
    assert arrival["desktop_id"] == "home"
    assert [placement["window_id"] for placement in _placements(client, arrival["client_id"])] == [window_id]
    assert _window_paths(app, arrival["client_id"], window_id) == {window_id: _REPORTS_PATH}
    assert _shell(app).clients.get_client("c-old") is None


def test_the_owner_gets_a_client_of_their_own_in_a_browser_a_visitor_used_before_per_person_clients(
    client: FlaskClient, app: Flask
) -> None:
    _arrive(client, "c-alice-phone", _ALICE)
    window_id = _record_shared_client_of_alice(client, app, "alice")

    arrival = _arrive(client, "c-old", _OWNER)

    assert arrival["client_id"] == "c-old" and arrival["desktop_id"] == "home"
    assert _placements(client, "c-old") == []
    record = _shell(app).clients.get_client("c-old")
    assert record is not None and record.user_id is None
    # What the browser held is kept as her client of it, for when she signs in there again.
    alices_client_id = _client_of("c-old", _ALICE)
    assert [placement["window_id"] for placement in _placements(client, alices_client_id)] == [window_id]
    assert _window_paths(app, alices_client_id, window_id) == {window_id: _REPORTS_PATH}
    assert _window_paths(app, "c-old", window_id) == {}
    assert _arrive(client, "c-old", _ALICE)["desktop_id"] == "alice"


def test_a_visitors_newer_client_of_a_browser_is_kept_over_one_from_before_per_person_clients(
    client: FlaskClient, app: Flask
) -> None:
    """A workspace that went back to an older shell and came forward again holds both: her client of the browser,
    and the browser's one record the older shell wrote when she arrived in it."""
    alices_client_id = _arrive(client, "c-old", _ALICE)["client_id"]
    window_id = _record_shared_client_of_alice(client, app, "home")

    assert _arrive(client, "c-old", _ALICE) == {
        "client_id": alices_client_id,
        "desktop_id": "alice",
        "created_desktop": None,
        "replaced_desktop_name": None,
    }
    assert _placements(client, alices_client_id) == []
    assert _shell(app).clients.get_client("c-old") is None
    assert _placements(client, "c-old") == []
    assert _window_paths(app, "c-old", window_id) == {}


def test_a_visiting_user_gets_a_desktop_seeded_from_the_first_and_their_later_clients_land_on_it(
    client: FlaskClient, app: Flask
) -> None:
    shell = _shell(app)
    client_queue = _register_client(app, "c-owner", "home")
    opened = _open_window(client, "terminal", "/?session=terminal-1", client_id="c-owner").get_json()["window"]
    drain_messages(client_queue)

    arrival = _arrive(client, "c-alice-laptop", _ALICE)
    created = arrival["created_desktop"]
    assert arrival["desktop_id"] == "alice" and arrival["replaced_desktop_name"] is None
    # Named after her email's local part: the shell of this test can reach no connector for her profile.
    assert created["id"] == "alice" and created["name"] == "alice" and created["glyph"] == 1
    home = client.get("/api/desktops").get_json()["desktops"][0]
    # Her desktop carries no shortcuts, and arriving gave her no list of her own: she is answered the owner's.
    assert "shortcuts" not in created
    assert _own_shortcuts(client, _ALICE) == {
        "person": "user:user-alice",
        "shortcuts": _own_shortcuts(client, None)["shortcuts"],
    }
    assert sorted(shell.shortcuts.list_shortcuts()) == ["owner"]
    (copied,) = created["windows"]
    assert copied["id"] != opened["id"] and (copied["app"], copied["path"]) == ("terminal", "/?session=terminal-1")
    assert home["windows"] == [opened]
    # Everyone hears of the new desktop, and of no shortcuts, since nobody's changed; the client's record names the
    # user and the desktop.
    told_types = {message["type"] for message in drain_messages(client_queue)}
    assert "desktops_updated" in told_types and "shortcuts_updated" not in told_types
    laptop_client_id = arrival["client_id"]
    record = shell.clients.get_client(laptop_client_id)
    assert record is not None and record.user_id == "user-alice" and record.active_desktop == "alice"
    stored = shell.users.get_user(UserId("user-alice"))
    assert stored is not None and stored.desktop_id == "alice" and stored.display_name is None

    # A second client of the same user lands on the same desktop; nothing new is made.
    second = _arrive(client, "c-alice-phone", _ALICE)
    assert second == {
        "client_id": _client_of("c-alice-phone", _ALICE),
        "desktop_id": "alice",
        "created_desktop": None,
        "replaced_desktop_name": None,
    }
    # A returning client of hers keeps the desktop it moved to.
    _record_client(app, laptop_client_id, "home")
    assert _arrive(client, "c-alice-laptop", _ALICE)["desktop_id"] == "home"
    # Another user gets their own.
    bob = _arrive(client, "c-bob", _BOB)
    assert bob["desktop_id"] == "bob" and bob["created_desktop"]["glyph"] == 2
    # Her client of a browser Bob or the owner has used is a new one: it lands on her desktop, not where they were.
    assert _arrive(client, "c-bob", _ALICE)["desktop_id"] == "alice"
    _record_client(app, "c-shared", "home")
    assert _arrive(client, "c-shared", _ALICE)["desktop_id"] == "alice"
    assert [desktop["id"] for desktop in client.get("/api/desktops").get_json()["desktops"]] == [
        "home",
        "alice",
        "bob",
    ]


def test_viewing_a_desktop_reads_its_owners_newest_written_layout(client: FlaskClient, app: Flask) -> None:
    """``?of=owner`` on the placements read (the multiplayer spec, section 8.3): the desktop as its owner last
    arranged it -- the layout of the owner's most recently seen client that has written one, whoever asks; the
    workspace owner's clients fold under either of their keys; a desktop whose owner never wrote one answers the
    defaults."""
    _arrive(client, "c-owner-old", None)
    _arrive(client, "c-owner-new", None)
    alices_client_id = _arrive(client, "c-alice", _ALICE)["client_id"]
    window = _open_window(client, "terminal", "/?session=terminal-1", client_id="c-owner-old").get_json()["window"]
    placement = {
        "window_id": window["id"],
        "frame": {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5},
        "state": "NORMAL",
        "is_minimized": False,
    }
    # Opening the window wrote the opener's placement at once, so its save names that layout as its base.
    opened_stamp = client.get("/api/placements/home?client=c-owner-old").get_json()["updated_at"]
    old = client.post(
        "/api/placements/home",
        json={
            "client_id": "c-owner-old",
            "save_id": "save-00000000000000aa",
            "base_updated_at": opened_stamp,
            "placements": [placement],
        },
    )
    assert old.status_code == 200
    newer = client.post(
        "/api/placements/home",
        json={
            "client_id": "c-owner-new",
            "save_id": "save-00000000000000ab",
            "placements": [{**placement, "frame": {"x": 0.2, "y": 0.2, "width": 0.6, "height": 0.6}}],
        },
    )
    assert newer.status_code == 200
    _arrive(client, "c-owner-new", None)
    # Each of the owner's clients reported its own backdrop size; the viewer draws the chosen layout at its client's.
    assert client.post("/api/clients/c-owner-old/viewport", json={"width": 800, "height": 600}).status_code == 200
    assert client.post("/api/clients/c-owner-new/viewport", json={"width": 1920, "height": 1080}).status_code == 200

    # Alice's view of the owner's desktop is the owner's newest client's layout, not her own (which is unwritten).
    # The owner read names no client, as a viewing window sends it.
    viewed = client.get("/api/placements/home?of=owner", headers=identity_headers(_ALICE)).get_json()
    (viewed_placement,) = viewed["placements"]
    assert viewed_placement["frame"] == {"x": 0.2, "y": 0.2, "width": 0.6, "height": 0.6}
    assert viewed["updated_at"] == newer.get_json()["updated_at"]
    assert viewed["viewport"] == {"width": 1920.0, "height": 1080.0}
    # Her own read of the same desktop stays her own, untouched by the owner's.
    assert client.get(f"/api/placements/home?client={alices_client_id}").get_json()["placements"] == []
    # A desktop whose owner has written no layout answers the defaults a fresh client reads, and no size.
    assert client.get("/api/placements/alice?of=owner").get_json() == {
        "version": 1,
        "updated_at": None,
        "placements": [],
        "window_paths": {},
        "viewport": None,
    }


def test_a_visitors_desktops_carry_their_key_and_the_order_route_moves_only_the_requesters_own(
    client: FlaskClient, app: Flask
) -> None:
    """The desktop seeded for a visitor, and one they create, are written with their key; the owner's carry none
    (the multiplayer spec, section 8.1). The order route lists the requester's own desktops in the order given and
    leaves the others where they were (section 8.2), refusing an order that is not exactly their own."""
    seeded = _arrive(client, "c-alice", _ALICE)["created_desktop"]
    assert seeded["owner"] == "user:user-alice"
    made = client.post("/api/desktops", json={"name": "Alice's Lab"}, headers=identity_headers(_ALICE))
    assert made.status_code == 201 and made.get_json()["owner"] == "user:user-alice"
    owners = client.post("/api/desktops", json={"name": "Work"})
    assert owners.status_code == 201 and owners.get_json()["owner"] is None
    assert [desktop["id"] for desktop in client.get("/api/desktops").get_json()["desktops"]] == [
        "home",
        "alice",
        "alice-s-lab",
        "work",
    ]

    client_queue = _register_client(app, "c-owner", "home")
    reordered = client.post("/api/desktops/order", json={"desktop_ids": ["work", "home"]})
    assert reordered.status_code == 200
    assert [desktop["id"] for desktop in reordered.get_json()["desktops"]] == ["work", "alice", "alice-s-lab", "home"]
    assert "desktops_updated" in {message["type"] for message in drain_messages(client_queue)}
    assert [desktop["id"] for desktop in client.get("/api/inventory").get_json()["desktops"]] == [
        "work",
        "alice",
        "alice-s-lab",
        "home",
    ]
    alices = client.post(
        "/api/desktops/order", json={"desktop_ids": ["alice-s-lab", "alice"]}, headers=identity_headers(_ALICE)
    )
    assert alices.status_code == 200
    assert [desktop["id"] for desktop in alices.get_json()["desktops"]] == ["work", "alice-s-lab", "alice", "home"]
    # An order naming another's desktop, missing one of the requester's, or naming one twice is refused whole.
    for order in (["work", "home", "alice"], ["work"], ["work", "work"]):
        refused = client.post("/api/desktops/order", json={"desktop_ids": order})
        assert refused.status_code == 400, order
    assert [desktop["id"] for desktop in client.get("/api/desktops").get_json()["desktops"]] == [
        "work",
        "alice-s-lab",
        "alice",
        "home",
    ]


def test_a_visiting_users_deleted_desktop_is_seeded_again_with_the_old_name_reported(
    client: FlaskClient, app: Flask
) -> None:
    _arrive(client, "c-alice", _ALICE)
    # She renames her desktop and comes back once, so the shell knows it by the new name when it goes.
    renamed = client.post("/api/desktops/alice/settings", json={"name": "Alice's Lab", "color": "#16A34A", "glyph": 1})
    assert renamed.status_code == 200
    assert _arrive(client, "c-alice", _ALICE) == {
        "client_id": _client_of("c-alice", _ALICE),
        "desktop_id": "alice",
        "created_desktop": None,
        "replaced_desktop_name": None,
    }
    assert client.post("/api/desktops/alice/delete").status_code == 200
    again = _arrive(client, "c-alice", _ALICE)
    assert again["desktop_id"] == "alice" and again["replaced_desktop_name"] == "Alice's Lab"
    assert again["created_desktop"]["name"] == "alice"
    # A client of hers that had a record was moved along with her.
    record = _shell(app).clients.get_client(again["client_id"])
    assert record is not None and record.active_desktop == "alice"


def test_a_visitor_whose_recorded_desktop_id_now_names_the_owners_desktop_gets_one_of_their_own(
    client: FlaskClient, app: Flask
) -> None:
    # Her record still names "alice" after the owner deletes her desktop, and the owner's next desktop of that name
    # takes the id: landing her there would leave her viewing the owner's desktop with nowhere to stop viewing to.
    _arrive(client, "c-alice", _ALICE)
    assert client.post("/api/desktops/alice/delete").status_code == 200
    owners = client.post("/api/desktops", json={"name": "alice"})
    assert owners.status_code == 201 and owners.get_json()["id"] == "alice" and owners.get_json()["owner"] is None

    again = _arrive(client, "c-alice", _ALICE)

    owner_by_id = {desktop["id"]: desktop["owner"] for desktop in client.get("/api/desktops").get_json()["desktops"]}
    assert owner_by_id[again["desktop_id"]] == "user:user-alice"
    assert again["created_desktop"]["id"] == again["desktop_id"]
    assert again["replaced_desktop_name"] == "alice"
    assert owner_by_id["alice"] is None
    record = _shell(app).clients.get_client(again["client_id"])
    assert record is not None and record.active_desktop == again["desktop_id"]


# The update notice


def _repo_root(app: Flask) -> Path:
    return _shell(app).update_notice.repo_root


def test_the_pending_update_is_the_kept_rollback_point_or_null(client: FlaskClient, app: Flask) -> None:
    assert client.get("/api/updates/pending").get_json() == {"notice": None}
    write_rollback_point(_repo_root(app), apps=["terminal", "system_interface"], needs_system_services_restart=True)
    notice = client.get("/api/updates/pending").get_json()["notice"]
    assert notice["apps"] == ["terminal", "system_interface"]
    assert notice["needs_system_services_restart"] is True
    assert notice["progress"] is None and notice["outcome"] is None


def test_confirming_the_pending_update_closes_it_through_the_script(client: FlaskClient, app: Flask) -> None:
    write_stub_update_self_script(_repo_root(app))
    write_rollback_point(_repo_root(app))

    assert client.post("/api/updates/pending/confirm").status_code == 204

    assert [call["argv"] for call in read_stub_update_self_calls(_repo_root(app))] == [["confirm-last"]]
    assert client.get("/api/updates/pending").get_json() == {"notice": None}
    # Nothing left to confirm: a second click is told so rather than run the script again.
    refused = client.post("/api/updates/pending/confirm")
    assert refused.status_code == 409 and "no update notice" in refused.get_json()["detail"]


def test_a_failing_confirm_names_the_failure_and_keeps_the_notice(client: FlaskClient, app: Flask) -> None:
    write_stub_update_self_script(_repo_root(app), exit_code=1)
    write_rollback_point(_repo_root(app))
    failed = client.post("/api/updates/pending/confirm")
    assert failed.status_code == 500
    assert "told to fail" in failed.get_json()["detail"]
    assert client.get("/api/updates/pending").get_json()["notice"] is not None


@pytest.mark.timeout(30)
def test_rolling_back_the_pending_update_starts_the_script_and_answers_accepted(
    client: FlaskClient, app: Flask
) -> None:
    write_stub_update_self_script(_repo_root(app))
    write_rollback_point(_repo_root(app), apps=["terminal"])

    accepted = client.post("/api/updates/pending/rollback")

    assert accepted.status_code == 202
    wait_for(lambda: len(read_stub_update_self_calls(_repo_root(app))) == 1, timeout=10.0)
    assert read_stub_update_self_calls(_repo_root(app))[0]["argv"] == ["rollback-last"]


@pytest.mark.timeout(30)
def test_a_rollback_the_script_refuses_answers_conflict_with_the_scripts_reason(
    client: FlaskClient, app: Flask
) -> None:
    write_stub_update_self_script(_repo_root(app), exit_code=1)
    write_rollback_point(_repo_root(app), apps=["terminal"])

    refused = client.post("/api/updates/pending/rollback")

    assert refused.status_code == 409
    assert "told to fail" in refused.get_json()["detail"]
    assert client.get("/api/updates/pending").get_json()["notice"]["progress"] is None


def test_a_rollback_is_refused_while_one_runs_and_once_the_point_settled(client: FlaskClient, app: Flask) -> None:
    write_stub_update_self_script(_repo_root(app))
    assert client.post("/api/updates/pending/rollback").status_code == 409

    write_rollback_point(_repo_root(app), progress="Reverting the update")
    running = client.post("/api/updates/pending/rollback")
    assert running.status_code == 409 and "already running" in running.get_json()["detail"]

    write_rollback_point(_repo_root(app), outcome="Rolled back to the previous version.")
    settled = client.post("/api/updates/pending/rollback")
    assert settled.status_code == 409 and "already rolled back" in settled.get_json()["detail"]
    assert read_stub_update_self_calls(_repo_root(app)) == []


def test_a_preview_shell_reads_the_notice_but_refuses_to_close_or_roll_it_back(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The notice is live workspace state; a preview shows it (its page is the live shell's page, one app
    swapped) but the two verbs act on the live tree and its copies."""
    inventory = build_inventory(write_two_app_registry(tmp_path), broadcaster)
    application = shell_application(tmp_path, inventory, broadcaster, is_preview=True)
    write_stub_update_self_script(_repo_root(application))
    write_rollback_point(_repo_root(application))
    client = application.test_client()

    assert client.get("/api/updates/pending").get_json()["notice"]["apps"] == ["terminal"]
    for verb in ("confirm", "rollback"):
        refusal = client.post(f"/api/updates/pending/{verb}")
        assert refusal.status_code == 403 and "preview" in refusal.get_json()["detail"]
        assert refusal.get_json()["user_facing_message"] == refusal.get_json()["detail"]
    assert read_stub_update_self_calls(_repo_root(application)) == []
    assert client.get("/api/updates/pending").get_json()["notice"] is not None


# The launch route (post-launch-paths plan section 5.3)


class _RecordingLaunchPoster:
    """Answers the shell's POST launches from a queue of outcomes and keeps every post it was handed."""

    def __init__(self, outcomes: list[LaunchPostOutcome | LaunchUnavailableError]) -> None:
        self.outcomes = list(outcomes)
        self.posts: list[LaunchPost] = []

    def __call__(self, post: LaunchPost) -> LaunchPostOutcome:
        self.posts.append(post)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, LaunchUnavailableError):
            raise outcome
        return outcome


def _launching_shell(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, poster: _RecordingLaunchPoster, *extra_rows: str
) -> Flask:
    """The shell over the two-app registry plus a pinned ``buddy`` app declaring a POST launch path ``new`` at
    ``/api/intake`` with a preset, a declared param, and a text param, the way the chat's manifest does, and
    ``extra_rows``."""
    registry_path = write_two_app_registry(
        tmp_path,
        registry_row_toml(
            "buddy",
            "http://localhost:7002",
            display_name="Buddy",
            pin=("/", "plain", "independent", "bar"),
            launch_paths=(("root", "Buddy", "/"), ("new", "New buddy", "/api/intake")),
            launch_params={"new": ["message", "account_id"]},
            launch_text_params={"new": "message"},
            launch_methods={"new": "POST"},
            launch_presets={"new": {"target": "new_chat"}},
        ),
        *extra_rows,
    )
    return shell_application(tmp_path, build_inventory(registry_path, broadcaster), broadcaster, launch_poster=poster)


def _launch(client: FlaskClient, body: dict[str, Any]) -> Any:
    return client.post("/api/desktops/home/launch", json={"client_id": "c1", **body})


def test_a_get_launch_path_opens_a_window_at_its_path_with_the_params_as_the_query(
    client: FlaskClient, app: Flask
) -> None:
    _register_client(app, "c1", "home")

    opened = _launch(
        client, {"app": "terminal", "launch": "new", "params": {"workdir": "/tmp"}, "target": {"kind": "new"}}
    )
    assert opened.status_code == 201
    assert opened.get_json()["path"] == "/new?workdir=%2Ftmp" and opened.get_json()["is_new"] is True
    window = opened.get_json()["window"]
    assert (window["app"], window["path"]) == ("terminal", "/new?workdir=%2Ftmp")
    assert [placement["window_id"] for placement in _placements(client, "c1")] == [window["id"]]
    # ``focus`` answers the window already at that path; ``new`` opens another.
    focused = _launch(
        client, {"app": "terminal", "launch": "new", "params": {"workdir": "/tmp"}, "target": {"kind": "focus"}}
    )
    assert focused.status_code == 200 and focused.get_json()["window"]["id"] == window["id"]
    assert focused.get_json()["is_new"] is False
    another = _launch(
        client, {"app": "terminal", "launch": "new", "params": {"workdir": "/tmp"}, "target": {"kind": "new"}}
    )
    assert another.status_code == 201 and another.get_json()["window"]["id"] != window["id"]
    # The synthesized ``open`` of an app declaring no launch path is a GET at its root.
    files = _launch(client, {"app": "files", "launch": "open", "target": {"kind": "new"}})
    assert files.status_code == 201 and files.get_json()["path"] == "/"
    # A param the launch path does not declare, an unknown launch path, an unknown app, and a window target with
    # no window are refused.
    refused = _launch(client, {"app": "terminal", "launch": "new", "params": {"nope": "1"}, "target": {"kind": "new"}})
    assert refused.status_code == 400 and "declares no param 'nope'" in refused.get_json()["detail"]
    assert _launch(client, {"app": "terminal", "launch": "nope", "target": {"kind": "new"}}).status_code == 400
    assert _launch(client, {"app": "nope", "launch": "new", "target": {"kind": "new"}}).status_code == 400
    assert _launch(client, {"app": "terminal", "launch": "new", "target": {"kind": "window"}}).status_code == 400


def test_a_post_launch_path_is_posted_with_its_presets_params_and_envelope_and_lands_where_it_answers(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    poster = _RecordingLaunchPoster(
        [
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-1"}),
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-2"}),
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-2"}),
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-3"}),
        ]
    )
    app = _launching_shell(tmp_path, broadcaster, poster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    _register_client(app, "c2", "home")
    (pinned,) = _desktop_windows(client)

    # A new window: the post carries the preset, the param, and the client and desktop, but no window path.
    opened = _launch(client, {"app": "buddy", "launch": "new", "params": {"message": "hi"}, "target": {"kind": "new"}})
    assert opened.status_code == 201, opened.get_json()
    assert opened.get_json()["path"] == "/?chat=agent-1"
    assert (opened.get_json()["window"]["app"], opened.get_json()["window"]["path"]) == ("buddy", "/?chat=agent-1")
    (first_post,) = poster.posts
    assert first_post.url == "http://localhost:7002/api/intake" and first_post.app == "buddy"
    assert first_post.body == {"target": "new_chat", "message": "hi", "client_id": "c1", "desktop_id": "home"}

    # The pinned window as the target: this client's view of it is pointed at the answered path (the shared
    # record keeps the home path), and the post carries the window's path as this client saw it.
    navigated = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {"message": "again"},
            "target": {"kind": "window", "window_id": pinned["id"]},
        },
    )
    assert navigated.status_code == 200, navigated.get_json()
    assert navigated.get_json()["is_new"] is False and navigated.get_json()["path"] == "/?chat=agent-2"
    assert navigated.get_json()["window"]["id"] == pinned["id"]
    assert navigated.get_json()["window"]["path"] == "/?chat=agent-2"
    assert poster.posts[1].body == {
        "target": "new_chat",
        "message": "again",
        "client_id": "c1",
        "desktop_id": "home",
        "window_path": "/",
    }
    assert client.get("/api/placements/home?client=c1").get_json()["window_paths"] == {
        pinned["id"]: {"path": "/?chat=agent-2", "title": ""}
    }
    assert _desktop_windows(client)[0]["path"] == "/"
    assert client.get("/api/placements/home?client=c2").get_json()["window_paths"] == {}
    # Launched into again, the post carries where this client's page now is.
    _launch(
        client,
        {"app": "buddy", "launch": "new", "params": {}, "target": {"kind": "window", "window_id": pinned["id"]}},
    )
    assert poster.posts[2].body["window_path"] == "/?chat=agent-2"
    # A text that is not about the window's page is posted without it, and the window still follows the answer.
    withheld = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {},
            "target": {"kind": "window", "window_id": pinned["id"], "sends_window_path": False},
        },
    )
    assert withheld.status_code == 200, withheld.get_json()
    assert "window_path" not in poster.posts[3].body
    assert withheld.get_json()["window"]["path"] == "/?chat=agent-3"
    # Only a window target has a page to withhold.
    assert (
        _launch(
            client, {"app": "buddy", "launch": "new", "target": {"kind": "new", "sends_window_path": False}}
        ).status_code
        == 400
    )
    # A window of another app cannot be the target.
    terminal = _open_window(client, "terminal", "/?session=t1").get_json()["window"]
    assert (
        _launch(
            client, {"app": "buddy", "launch": "new", "target": {"kind": "window", "window_id": terminal["id"]}}
        ).status_code
        == 400
    )
    # Nothing was posted for the refused launches.
    assert len(poster.posts) == 4


def test_a_show_launch_puts_the_page_on_screen_by_the_show_rule_and_lays_it_out_beside_a_window(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The ``show`` target (the multiplayer spec, section 9.2): the page lands where the ``show`` op would put it (a
    window already at the path raised, else the app's pinned window navigated, else a new window), and when the
    target names a window, the shown window is snapped beside it, the shown one on top."""
    poster = _RecordingLaunchPoster(
        [
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-9"}),
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-9"}),
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-10"}),
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-11"}),
        ]
    )
    app = _launching_shell(tmp_path, broadcaster, poster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    (pinned,) = _desktop_windows(client)
    terminal = _open_window(client, "terminal", "/?session=t1").get_json()["window"]

    # Nothing shows the answered path yet: the pinned window is navigated there for this client. Never placed by
    # this client (so minimized at the pinned frame), it takes the right half and the terminal the left.
    shown = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {"message": "hi"},
            "target": {"kind": "show", "beside": terminal["id"]},
        },
    )
    assert shown.status_code == 200, shown.get_json()
    assert shown.get_json()["is_new"] is False
    assert (shown.get_json()["window"]["id"], shown.get_json()["window"]["path"]) == (pinned["id"], "/?chat=agent-9")
    assert poster.posts[0].body == {"target": "new_chat", "message": "hi", "client_id": "c1", "desktop_id": "home"}
    assert [
        (placement["window_id"], placement["state"], placement["is_minimized"])
        for placement in _placements(client, "c1")
    ] == [
        (terminal["id"], "SNAPPED_LEFT", False),
        (pinned["id"], "SNAPPED_RIGHT", False),
    ]

    # A window of the app already at the path is raised rather than navigated; the layout is made again from where
    # the windows stand, so nothing moves.
    raised = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {"message": "hi"},
            "target": {"kind": "show", "beside": terminal["id"]},
        },
    )
    assert raised.status_code == 200 and raised.get_json()["window"]["id"] == pinned["id"]
    assert [(placement["window_id"], placement["state"]) for placement in _placements(client, "c1")] == [
        (terminal["id"], "SNAPPED_LEFT"),
        (pinned["id"], "SNAPPED_RIGHT"),
    ]

    # Beside the pinned window itself (its own balloon): the show navigates that very window to the new page, so
    # there is nothing to lay it out beside and the placements stay.
    own = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {"message": "hi"},
            "target": {"kind": "show", "beside": pinned["id"]},
        },
    )
    assert own.status_code == 200, own.get_json()
    assert (own.get_json()["window"]["id"], own.get_json()["window"]["path"]) == (pinned["id"], "/?chat=agent-10")
    assert [(placement["window_id"], placement["state"]) for placement in _placements(client, "c1")] == [
        (terminal["id"], "SNAPPED_LEFT"),
        (pinned["id"], "SNAPPED_RIGHT"),
    ]

    # Beside a window pulled out into a window of the chrome's own: the pinned window is navigated as before, and
    # nothing is laid out, since snapping the pulled-out window would pull it back.
    _pull_out(client, terminal["id"])
    beside_pulled_out = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {"message": "hi"},
            "target": {"kind": "show", "beside": terminal["id"]},
        },
    )
    assert beside_pulled_out.status_code == 200, beside_pulled_out.get_json()
    assert beside_pulled_out.get_json()["window"]["path"] == "/?chat=agent-11"
    assert [
        (placement["window_id"], placement["state"], placement["is_detached"])
        for placement in _placements(client, "c1")
    ] == [
        (terminal["id"], "SNAPPED_LEFT", True),
        (pinned["id"], "SNAPPED_RIGHT", False),
    ]

    # An app with no pinned window and nothing at the path gets a new window, laid out beside none, and placed
    # minimized for the client when the launch says so (the phone), as an open is.
    opened = _launch(
        client,
        {
            "app": "terminal",
            "launch": "new",
            "params": {"workdir": "/tmp"},
            "target": {"kind": "show"},
            "minimized": True,
        },
    )
    assert opened.status_code == 201, opened.get_json()
    assert opened.get_json()["is_new"] is True and opened.get_json()["window"]["app"] == "terminal"
    (opened_placement,) = [
        placement
        for placement in _placements(client, "c1")
        if placement["window_id"] == opened.get_json()["window"]["id"]
    ]
    assert opened_placement["is_minimized"] is True

    # The window laid out beside must be on the desktop; only the show kind lays out beside one, and the show kind
    # points no named window at the page.
    assert (
        _launch(
            client, {"app": "buddy", "launch": "new", "target": {"kind": "show", "beside": "win-00000000000000ff"}}
        ).status_code
        == 404
    )
    assert (
        _launch(
            client, {"app": "buddy", "launch": "new", "target": {"kind": "new", "beside": pinned["id"]}}
        ).status_code
        == 400
    )
    assert (
        _launch(
            client, {"app": "buddy", "launch": "new", "target": {"kind": "show", "window_id": pinned["id"]}}
        ).status_code
        == 400
    )


def test_a_show_launch_leaves_a_window_that_cannot_maximize_at_its_own_frame_and_state(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """Desktop contracts.md section 10: laid out beside a window whose app declares ``can_maximize = false``, the
    shown window alone is snapped; shown beside another, such a window is raised where it stands and the other alone
    is snapped, to the half away from the shown window's centre."""
    poster = _RecordingLaunchPoster([LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-9"})])
    app = _launching_shell(tmp_path, broadcaster, poster, _PANEL_ROW)
    client = app.test_client()
    _register_client(app, "c1", "home")
    (pinned,) = _desktop_windows(client)
    panel = _open_window(client, "panel", "/").get_json()["window"]
    panel_frame = {"x": 0.05, "y": 0.1, "width": 0.3, "height": 0.6}
    _op(client, "place", {"window": panel["id"], "client": "c1", "frame": panel_frame}, None)

    beside_panel = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {"message": "hi"},
            "target": {"kind": "show", "beside": panel["id"]},
        },
    )
    assert beside_panel.status_code == 200, beside_panel.get_json()
    assert [
        (placement["window_id"], placement["state"], placement["frame"] == panel_frame)
        for placement in _placements(client, "c1")
    ] == [
        (panel["id"], "NORMAL", True),
        (pinned["id"], "SNAPPED_RIGHT", False),
    ]

    terminal = _open_window(client, "terminal", "/?session=t1").get_json()["window"]
    panel_shown = _launch(
        client, {"app": "panel", "launch": "open", "target": {"kind": "show", "beside": terminal["id"]}}
    )
    assert panel_shown.status_code == 200, panel_shown.get_json()
    assert panel_shown.get_json()["window"]["id"] == panel["id"]
    assert [
        (placement["window_id"], placement["state"], placement["frame"] == panel_frame)
        for placement in _placements(client, "c1")
    ] == [
        (pinned["id"], "SNAPPED_RIGHT", False),
        (terminal["id"], "SNAPPED_RIGHT", False),
        (panel["id"], "NORMAL", True),
    ]


def test_a_refused_post_launch_passes_on_the_apps_word_on_when_to_ask_again(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The chat's intake answers a refused send with a sentence that leaves the retry advice out and ``retry_advice``
    saying when to ask again; the shell passes it on beside the sentence, and drops a value it does not know."""
    poster = _RecordingLaunchPoster(
        [
            LaunchPostOutcome(
                status_code=503,
                body={
                    "detail": "agent list not read",
                    "user_facing_message": "Chat is still starting in this workspace.",
                    "routine": True,
                    "kind": "chat_starting",
                    "retry_advice": "soon",
                },
            ),
            LaunchPostOutcome(
                status_code=409,
                body={
                    "detail": "the agent did not take the message",
                    "user_facing_message": "Chat couldn't take this.",
                    "kind": "not_submitted",
                    "retry_advice": "now",
                },
            ),
            LaunchPostOutcome(
                status_code=500,
                body={"detail": "boom", "user_facing_message": "Chat couldn't take this.", "retry_advice": "later"},
            ),
        ]
    )
    app = _launching_shell(tmp_path, broadcaster, poster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    body = {"app": "buddy", "launch": "new", "params": {"message": "hi"}, "target": {"kind": "new"}}

    starting = _launch(client, body)
    assert starting.status_code == 502
    assert starting.get_json() == {
        "detail": "buddy answered the launch with 503: agent list not read",
        "user_facing_message": "Chat is still starting in this workspace.",
        "routine": True,
        "retry_advice": "soon",
    }
    not_taken = _launch(client, body)
    assert not_taken.status_code == 400
    assert not_taken.get_json() == {
        "detail": "buddy refused the launch: the agent did not take the message",
        "user_facing_message": "Chat couldn't take this.",
        "retry_advice": "now",
    }
    unknown = _launch(client, body)
    assert unknown.get_json() == {
        "detail": "buddy answered the launch with 500: boom",
        "user_facing_message": "Chat couldn't take this.",
    }


def test_a_post_launch_the_app_refuses_or_cannot_answer_is_passed_on_and_opens_nothing(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    starting = "Buddy is still starting. Try again in a few seconds."
    # Longer than the cap on a quoted detail: a sentence for people is passed on whole.
    deleted = "That chat was deleted. " + "Open the chat list to start a new one. " * 12
    poster = _RecordingLaunchPoster(
        [
            LaunchPostOutcome(status_code=400, body={"detail": "no account is signed in"}),
            LaunchPostOutcome(status_code=404, body=None),
            LaunchPostOutcome(status_code=500, body={"detail": "boom"}),
            LaunchPostOutcome(
                status_code=503,
                body={"detail": "agent list not read", "user_facing_message": starting, "routine": True},
            ),
            LaunchPostOutcome(status_code=409, body={"detail": "chat is gone", "user_facing_message": deleted}),
            LaunchPostOutcome(status_code=200, body={"nope": True}),
            LaunchPostOutcome(status_code=200, body={"path": "//evil"}),
            LaunchUnavailableError("buddy could not be reached for the launch: refused"),
        ]
    )
    app = _launching_shell(tmp_path, broadcaster, poster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    body = {"app": "buddy", "launch": "new", "params": {"message": "hi"}, "target": {"kind": "new"}}

    # The shell writes no sentence for people: the frontends word a failed launch, the app's reason behind it.
    refused = _launch(client, body)
    assert refused.status_code == 400
    assert refused.get_json() == {"detail": "buddy refused the launch: no account is signed in"}
    # A 4xx with no detail is not a refusal the app wrote (a missing route answers 404 as HTML): the app could
    # not be asked.
    unrouted = _launch(client, body)
    assert unrouted.status_code == 502
    assert unrouted.get_json() == {"detail": "buddy answered the launch with 404 and no reason"}
    failed = _launch(client, body)
    assert failed.status_code == 502
    assert failed.get_json() == {"detail": "buddy answered the launch with 500: boom"}
    # A sentence the app wrote for people, and its word that the refusal is routine, are passed on as written.
    waiting = _launch(client, body)
    assert waiting.status_code == 502
    assert waiting.get_json() == {
        "detail": "buddy answered the launch with 503: agent list not read",
        "user_facing_message": starting,
        "routine": True,
    }
    gone = _launch(client, body)
    assert gone.status_code == 400
    assert gone.get_json() == {
        "detail": "buddy refused the launch: chat is gone",
        "user_facing_message": deleted.strip(),
    }
    for expected in (
        "buddy answered the launch with no page path",
        "buddy answered the launch with a path that is not a window path",
        "buddy could not be reached for the launch: refused",
    ):
        no_page = _launch(client, body)
        assert no_page.status_code == 502
        assert set(no_page.get_json()) == {"detail"} and no_page.get_json()["detail"].startswith(expected)
    # Only the pinned window stands: nothing opened for any of them.
    assert len(_desktop_windows(client)) == 1


def test_a_send_the_app_took_is_not_failed_by_a_window_path_write_that_fails_after_it(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The app acts on a POST launch (a chat may already be started), so a shell write that then fails does not
    answer the launch as failed, which would invite a second one: a send into the pinned window whose path for this
    client cannot be written (a file where its directory should be, which stops root too) is answered with the
    window at its new page and ``layout_saved`` false, and posted once."""
    poster = _RecordingLaunchPoster([LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-1"})])
    app = _launching_shell(tmp_path, broadcaster, poster)
    client = app.test_client()
    _register_client(app, "c1", "home")
    (pinned,) = _desktop_windows(client)
    window_paths = tmp_path / "state" / WINDOW_PATHS_DIRNAME
    shutil.rmtree(window_paths, ignore_errors=True)
    window_paths.write_text("a file where this client's window paths directory should be")

    sent = _launch(
        client,
        {
            "app": "buddy",
            "launch": "new",
            "params": {"message": "free up space"},
            "target": {"kind": "window", "window_id": pinned["id"]},
        },
    )

    assert sent.status_code == 200, sent.get_json()
    assert sent.get_json()["layout_saved"] is False and sent.get_json()["unsaved_kind"] == "not_saved"
    assert (sent.get_json()["window"]["id"], sent.get_json()["window"]["path"]) == (pinned["id"], "/?chat=agent-1")
    assert len(poster.posts) == 1


def test_a_refusal_for_something_this_window_held_says_it_is_gone_and_that_nothing_was_changed(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The desktop builds its requests from the apps and desktops it last heard of; what went in the meantime is
    refused before anything is written, in a sentence for people and a kind for the frontend to word with the name
    and label only it still holds. The developer's reason stays in ``detail``, which agents and the CLI read."""
    app = _launching_shell(tmp_path, broadcaster, _RecordingLaunchPoster([]))
    client = app.test_client()
    _register_client(app, "c1", "home")
    (pinned,) = _desktop_windows(client)
    gone_app = {"user_facing_message": APP_UNAVAILABLE_SENTENCE, "kind": "app_unavailable"}

    assert _open_window(client, "gone", "/").get_json() == {"detail": "No registered app named 'gone'", **gone_app}
    assert _launch(client, {"app": "gone", "launch": "new", "target": {"kind": "new"}}).get_json() == {
        "detail": "No registered app named 'gone'",
        **gone_app,
    }
    shortcut = {
        "target": {"kind": "launch", "app": "gone", "launch": "open"},
        "mode": "focus",
        "cell": {"column": 0, "row": 0},
    }
    assert client.post("/api/shortcuts/me", json=shortcut).get_json()["kind"] == "app_unavailable"
    quit_answer = client.post("/api/apps/gone/quit")
    assert quit_answer.status_code == 404 and quit_answer.get_json()["kind"] == "app_unavailable"

    gone_launch = _launch(client, {"app": "buddy", "launch": "old", "target": {"kind": "new"}})
    assert gone_launch.status_code == 400
    assert gone_launch.get_json() == {
        "detail": "App 'buddy' declares no launch path 'old'",
        "user_facing_message": "Buddy no longer offers that, so nothing was changed.",
        "kind": "launch_path_gone",
    }

    # A launch into a window that has gone, or that now shows another app.
    terminal = _open_window(client, "terminal", "/").get_json()["window"]
    for window_id in ("win-00000000000000ff", terminal["id"]):
        into_gone = _launch(
            client, {"app": "buddy", "launch": "new", "target": {"kind": "window", "window_id": window_id}}
        )
        assert into_gone.get_json()["user_facing_message"] == WINDOW_GONE_SENTENCE
        assert into_gone.get_json()["kind"] == "window_gone"
        # A stale view the window recovers from by reading again: a routine refusal, which owes no help.
        assert into_gone.get_json()["routine"] is True

    # A desktop that has gone, by its wallpaper: a shortcut is a person's and names no desktop.
    deleted = client.post("/api/desktops/research/wallpaper", json={"wallpaper": None})
    assert deleted.status_code == 404
    assert deleted.get_json() == {
        "detail": "Desktop 'research' not found",
        "user_facing_message": DESKTOP_GONE_SENTENCE,
        "routine": True,
        "kind": "desktop_gone",
    }

    only = client.post("/api/desktops/home/delete")
    assert only.status_code == 409 and only.get_json()["user_facing_message"] == LAST_DESKTOP_SENTENCE
    assert only.get_json()["routine"] is True
    # Nothing was opened, launched, or posted for any of them.
    assert [window["id"] for window in _desktop_windows(client)] == [pinned["id"], terminal["id"]]


def test_an_open_op_at_a_post_launch_path_posts_for_its_page_with_and_without_a_client(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    poster = _RecordingLaunchPoster(
        [
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-3"}),
            LaunchPostOutcome(status_code=200, body={"path": "/?chat=agent-4"}),
        ]
    )
    app = _launching_shell(tmp_path, broadcaster, poster)
    client = app.test_client()
    first_queue = _register_client(app, "c1", "home")

    opened = _op(client, "open", {"app": "buddy", "launch": "new", "params": {"message": "from an agent"}}, None)
    assert opened.status_code == 200, opened.get_json()
    assert poster.posts[0].body == {
        "target": "new_chat",
        "message": "from an agent",
        "client_id": "c1",
        "desktop_id": "home",
    }
    windows = {window["id"]: window["path"] for window in opened.get_json()["desktop"]["windows"]}
    assert windows[opened.get_json()["window_id"]] == "/?chat=agent-3"
    # With no client to target the open lands unplaced, and the post carries no envelope at all.
    _shell(app).broadcaster.unregister(first_queue)
    _register_client(app, "c2", "home")
    _register_client(app, "c3", "home")
    unplaced = _op(client, "open", {"app": "buddy", "launch": "new", "params": {"message": "later"}}, None)
    assert unplaced.status_code == 200, unplaced.get_json()
    assert unplaced.get_json()["client_id"] is None
    assert poster.posts[1].body == {"target": "new_chat", "message": "later"}


def test_the_theme_catalog_lists_every_theme_with_its_chrome_icons_and_problems(
    client: FlaskClient, app: Flask
) -> None:
    shell = _shell(app)
    themes_root = shell.repo_root / BUILTIN_THEMES_DIRECTORY
    write_standard_theme(shell.repo_root)
    write_test_theme(
        themes_root, "paper", '[data-part="title-bar"] { background: #ffffff; }\n', app_names_with_icons=("files",)
    )
    write_test_theme(themes_root, "broken", ".title-bar { color: red; }\n")

    catalog = client.get("/api/themes").get_json()

    assert catalog["default"] is None
    by_id = {theme["id"]: theme for theme in catalog["themes"]}
    assert [theme["id"] for theme in catalog["themes"]][0] == "standard"
    assert by_id["paper"]["available"] is True and by_id["paper"]["base"] == "standard"
    assert by_id["paper"]["chrome"] == {
        "title_align": "center",
        "leading": ["close", "title", "refresh", "menu"],
        "trailing": ["minimize", "maximize"],
    }
    assert set(by_id["paper"]["icons"]["apps"]) == {"files"}
    assert by_id["broken"]["available"] is False
    assert any(".title-bar is a class" in problem for problem in by_id["broken"]["problems"])
    assert by_id["broken"]["icons"] is None
    assert client.get("/api/themes/broken/icons/app.png").status_code == 404
    icon = client.get(by_id["paper"]["icons"]["apps"]["files"])
    assert icon.status_code == 200 and icon.data.startswith(b"\x89PNG")
    assert client.get(by_id["paper"]["icons"]["fallback_url"]).status_code == 200
    assert client.get("/api/themes/paper/icons/terminal.png").status_code == 404


def test_a_theme_icon_is_never_sniffed_and_an_svg_icon_runs_nothing(client: FlaskClient, app: Flask) -> None:
    shell = _shell(app)
    themes_root = shell.repo_root / BUILTIN_THEMES_DIRECTORY
    write_standard_theme(shell.repo_root)
    write_test_theme(themes_root, "paper", "", app_names_with_icons=("files",))
    outline = write_test_theme(themes_root, "outline", "")
    manifest_path = outline / "theme.toml"
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8").replace('format = "png"', 'format = "svg"'), encoding="utf-8"
    )
    for name in ("app", "files"):
        (outline / "icons" / f"{name}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32"/></svg>\n',
            encoding="utf-8",
        )

    png = client.get("/api/themes/paper/icons/files.png")
    svg = client.get("/api/themes/outline/icons/files.svg")

    assert png.status_code == 200 and svg.status_code == 200, (png.status_code, svg.status_code)
    assert png.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Security-Policy" not in png.headers
    assert svg.headers["X-Content-Type-Options"] == "nosniff"
    assert svg.headers["Content-Security-Policy"] == "default-src 'none'; style-src 'unsafe-inline'; sandbox"


def test_the_default_theme_is_set_broadcast_and_refused_when_unavailable(client: FlaskClient, app: Flask) -> None:
    shell = _shell(app)
    client_queue = _register_client(app, "c1", "home")
    write_standard_theme(shell.repo_root)
    write_test_theme(shell.repo_root / BUILTIN_THEMES_DIRECTORY, "paper", "")

    answered = client.post("/api/themes/default", json={"theme": "paper"})

    assert answered.status_code == 200 and answered.get_json() == {"default": "paper"}
    assert client.get("/api/themes").get_json()["default"] == "paper"
    changed = [message for message in drain_messages(client_queue) if message["type"] == "themes_changed"]
    assert changed and changed[-1]["catalog"]["default"] == "paper"
    assert client.post("/api/themes/default", json={"theme": "beos"}).status_code == 400
    assert client.post("/api/themes/default", json={"theme": None}).get_json() == {"default": None}


def test_a_workspace_colour_studio_announces_is_kept_served_and_broadcast(client: FlaskClient, app: Flask) -> None:
    shell = _shell(app)
    client_queue = _register_client(app, "c1", "home")
    write_standard_theme(shell.repo_root)
    write_test_theme(shell.repo_root / BUILTIN_THEMES_DIRECTORY, "paper", "")

    changed: list[dict[str, Any]] = []

    def has_heard_the_colour() -> bool:
        changed.extend(message for message in drain_messages(client_queue) if message["type"] == "themes_changed")
        return bool(changed) and changed[-1]["catalog"]["workspace_color"] == "3-0b292b"

    before = client.get("/api/themes").get_json()
    answered = client.post("/api/workspace-color/refresh", json={"hex": "#0B292B"})
    try:
        # The colour is kept before it is broadcast, so the kept colour alone does not say the broadcast was sent.
        wait_for(has_heard_the_colour, timeout=5.0, error_message="no window heard of the workspace colour")
    finally:
        # No label will come to say the colour here; end the rereads that wait for it.
        shell.workspace_color.stop()

    assert before["workspace_color"] == "3-default"
    assert {theme["id"]: theme["workspace_color"] for theme in before["themes"]} == {"standard": True, "paper": True}
    assert answered.status_code == 200 and answered.get_json() == {"is_started": True}
    assert changed and changed[-1]["catalog"]["workspace_color"] == "3-0b292b"
    assert shell.workspace_color.read().hex == "#0b292b"
    sheet = client.get("/_static/workspace_color.css?v=1-0b292b")
    assert sheet.status_code == 200 and "  --color-key-primary: #0b292b;\n" in sheet.get_data(as_text=True)


def test_a_theme_bundle_imports_its_chain_and_its_files_are_served_from_this_origin(
    client: FlaskClient, app: Flask
) -> None:
    shell = _shell(app)
    themes_root = shell.repo_root / BUILTIN_THEMES_DIRECTORY
    write_standard_theme(shell.repo_root)
    write_test_theme(themes_root, "paper", '[data-part="window"] { color: #000000; }\n')
    write_test_theme(themes_root, "dark-paper", '[data-part="window"] { color: #ffffff; }\n', base="paper")

    bundle = client.get("/_static/themes/dark-paper/theme.css")

    assert bundle.status_code == 200 and bundle.mimetype == "text/css"
    imports = [line for line in bundle.get_data(as_text=True).splitlines() if line.startswith("@import")]
    assert [line.split("?")[0] for line in imports] == [
        '@import url("../paper/parts.css',
        '@import url("../dark-paper/parts.css',
    ]
    assert bundle.headers["Cache-Control"] == "no-cache"
    revalidated = client.get("/_static/themes/dark-paper/theme.css", headers={"If-None-Match": bundle.headers["ETag"]})
    assert revalidated.status_code == 304
    assert client.get("/_static/themes/paper/parts.css").get_data(as_text=True).startswith("[data-part")
    assert client.get("/_static/themes/paper/theme.toml").status_code == 404
    assert client.get("/_static/themes/paper/../standard/theme.toml").status_code == 404
    assert client.get("/_static/themes/nowhere/theme.css").status_code == 404


def test_a_themeable_app_turns_its_theming_on_and_off(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> None:
    registry_path = write_registry(
        tmp_path / "apps.toml",
        registry_row_toml("notes", "http://localhost:7001", theming_mode="outside"),
        registry_row_toml("todo", "http://localhost:7002"),
        registry_row_toml("chat", "http://localhost:8010", theming_mode="parts"),
    )
    inventory = build_inventory(
        registry_path, broadcaster, theming_off=AppThemingStore(state_directory=tmp_path / "state").read
    )
    client = shell_application(tmp_path, inventory, broadcaster).test_client()

    def theming() -> dict[str, str | None]:
        return {app["name"]: app["theming"] for app in client.get("/api/inventory").get_json()["apps"]}

    # A themeable app has its theming on until the user turns it off; an app with no [theming] can be made themeable.
    assert theming() == {"notes": "on", "todo": "unthemed", "chat": None}
    assert client.post("/api/apps/notes/theming", json={"is_on": False}).get_json() == {"app": "notes", "is_on": False}
    assert theming()["notes"] == "off"
    assert client.post("/api/apps/notes/theming", json={"is_on": True}).status_code == 200
    assert theming()["notes"] == "on"
    for app in ("todo", "chat", "nowhere"):
        assert client.post(f"/api/apps/{app}/theming", json={"is_on": False}).status_code == 400


def test_the_tour_record_round_trips(client: FlaskClient) -> None:
    # A workspace the bootstrap did not mark new is not offered the tour or the checklist until something asks.
    unoffered = {"is_seen": True, "resume_card_id": None, "is_finished": False, "is_checklist_offered": True}
    assert client.get("/api/tour").get_json() == unoffered
    assert client.post("/api/tour", json={"is_seen": True}).get_json() == unoffered
    assert client.post("/api/tour", json={"is_seen": True, "resume_card_id": "connect"}).get_json() == {
        "is_seen": True,
        "resume_card_id": "connect",
        "is_finished": False,
        "is_checklist_offered": True,
    }
    assert client.get("/api/tour").get_json() == {
        "is_seen": True,
        "resume_card_id": "connect",
        "is_finished": False,
        "is_checklist_offered": True,
    }
    assert client.post("/api/tour", json={"is_seen": False, "is_checklist_offered": False}).get_json() == {
        "is_seen": False,
        "resume_card_id": None,
        "is_finished": False,
        "is_checklist_offered": False,
    }
    assert client.post("/api/tour", json={"is_seen": "not a flag"}).status_code == 400
    assert client.post("/api/tour", json={"is_seen": True, "is_finished": "not a flag"}).status_code == 400
    assert client.post("/api/tour", json={"is_seen": True, "is_checklist_offered": "not a flag"}).status_code == 400
    assert client.post("/api/tour", json={"is_seen": True, "resume_card_id": 3}).status_code == 400
    assert client.post("/api/tour", json={"is_seen": True, "resume_card_id": ""}).status_code == 400
    # The position a record held before it named its card is read from an older file, never taken from a page.
    assert client.post("/api/tour", json={"is_seen": True, "resume_index": 3}).status_code == 400


def test_a_tour_record_written_finished_sets_the_marker_the_rest_of_the_workspace_reads(client: FlaskClient) -> None:
    assert client.post("/api/tour", json={"is_seen": True, "resume_card_id": "workspace"}).status_code == 200
    assert not is_marked(Marker.TOUR_FINISHED)

    finished = client.post("/api/tour", json={"is_seen": True, "resume_card_id": None, "is_finished": True})

    expected = {"is_seen": True, "resume_card_id": None, "is_finished": True, "is_checklist_offered": True}
    assert finished.get_json() == expected
    assert client.get("/api/tour").get_json() == expected
    assert is_marked(Marker.TOUR_FINISHED)


def test_the_resource_gauge_settings_round_trip_and_are_the_owners_alone(client: FlaskClient) -> None:
    view = client.get("/api/resource-gauge").get_json()
    assert view["settings"] == {
        "visibility": "when_warning",
        "disk_warning_free_gb": 5.0,
        "memory_warning_percent": None,
        "cpu_warning_percent": 90,
    }
    assert set(view["readings"]) == {"cpu", "memory", "disk"}
    assert view["alerts"] == []
    assert view["recent_stops"] == []
    chosen = {
        "visibility": "always",
        "disk_warning_free_gb": 2.0,
        "memory_warning_percent": 95,
        "cpu_warning_percent": None,
    }
    assert client.post("/api/resource-gauge/settings", json=chosen).get_json()["settings"] == chosen
    assert client.get("/api/resource-gauge").get_json()["settings"] == chosen
    assert client.post("/api/resource-gauge/settings", json={"disk_warning_free_gb": 0}).status_code == 400
    assert client.post("/api/resource-gauge/settings", json={"visibility": "sometimes"}).status_code == 400
    visitor = identity_headers(_BOB_IDENTITY)
    refused = client.post("/api/resource-gauge/settings", json={"visibility": "when_warning"}, headers=visitor)
    assert refused.status_code == 403
    assert client.get("/api/resource-gauge", headers=visitor).get_json()["settings"] == chosen


class _DesktopStoreOnAFullDisk(DesktopStore):
    """Reads the desktops as the real store does; writing a new desktop finds the disk full, raised as a state file
    write raises it (the store's error, from the OS error)."""

    def create_desktop(
        self,
        name: str,
        color: str,
        glyph: int,
        windows: Sequence[Window],
        owner: ParticipantKey | None,
    ) -> Desktop:
        full = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        raise state_write_error(self.state_directory / DESKTOPS_FILENAME, full) from full


def test_a_change_a_full_disk_refused_answers_the_disk_full_status_with_the_shells_out_of_space_wording(
    client: FlaskClient, app: Flask
) -> None:
    """Every caller still reads a full disk as the disk-full status and line; the shell's own frontend also gets the
    sentence and kind it words a full disk by, and offers to free up space with."""
    shell = _shell(app)
    state_of(app).shell = shell.model_copy_update(
        to_update(shell.field_ref().desktops, _DesktopStoreOnAFullDisk(state_directory=shell.desktops.state_directory))
    )

    answered = client.post("/api/desktops", json={"name": "Work", "color": "#123456", "glyph": 1})

    assert answered.status_code == DISK_FULL_HTTP_STATUS
    assert answered.get_json() == {
        "detail": DISK_FULL_MESSAGE,
        "user_facing_message": OUT_OF_SPACE_SENTENCE,
        "kind": RefusalKind.OUT_OF_SPACE.value,
    }

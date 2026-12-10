"""Importing another workspace's desktops through ``POST /api/desktops/import``, and one browser of each person taking
up the arrangement it carried for them."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from app_manifest.manifest import LocationScope
from app_manifest.manifest import ShortcutMode
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from flask import Flask
from flask.testing import FlaskClient
from workspace_layout.desktop_import import CarriedArrangement
from workspace_layout.desktop_import import DesktopImportBody
from workspace_layout.desktop_import import ImportedVisitor
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowState
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import Frame
from workspace_layout.records import GridCell
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import StoredWindowPath
from workspace_layout.records import WindowPlacement

from imbue.app_sdk.identity import RequestIdentity
from imbue.imbue_common.model_update import to_update
from imbue.system_interface.app_context import state_of
from imbue.system_interface.shell.carried_arrangements import CarriedArrangementStore
from imbue.system_interface.shell.state import ShellState
from imbue.system_interface.shell.testing import TEST_NOW
from imbue.system_interface.shell.testing import build_inventory
from imbue.system_interface.shell.testing import builtin_chat_row_toml
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import shell_application
from imbue.system_interface.shell.testing import window_record
from imbue.system_interface.shell.testing import write_two_app_registry
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_OWNER = RequestIdentity(owner=True, user_id="user-owner-5521", email="owner@example.com")
_ALICE = RequestIdentity(owner=False, user_id="user-alice-5521", email="alice@example.com")
_BOB = RequestIdentity(owner=False, user_id="user-bob-5521", email="bob@example.com")
_ALICE_KEY = ParticipantKey("user:user-alice-5521")

_WORK_TERMINAL = WindowId("win-00000000000a5521")
_WORK_FILES = WindowId("win-00000000000b5521")
_WORK_CHAT = WindowId("win-00000000000c5521")
_ALICE_FILES = WindowId("win-00000000000d5521")
_ALICE_CHAT = WindowId("win-00000000000e5521")
# A window of the owner's arrangement whose app did not come across, so the import does not hold it.
_LEFT_BEHIND = WindowId("win-0000000000105521")


@pytest.fixture
def app(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> Flask:
    """The shell over the two-app registry and the chat, whose pinned window is independent."""
    inventory = build_inventory(write_two_app_registry(tmp_path, builtin_chat_row_toml()), broadcaster)
    return shell_application(tmp_path, inventory, broadcaster)


def _shell(app: Flask) -> ShellState:
    return state_of(app).shell


def _arrive(client: FlaskClient, browser_id: str, identity: RequestIdentity) -> dict[str, Any]:
    response = client.post(f"/api/browsers/{browser_id}/arrive", headers=identity_headers(identity))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _layout(client: FlaskClient, desktop_id: str, client_id: str) -> dict[str, Any]:
    response = client.get(f"/api/placements/{desktop_id}?client={client_id}")
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _window_ids_placed(layout: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return [
        (placement["window_id"], placement["state"], placement["is_minimized"]) for placement in layout["placements"]
    ]


def _placement(window_id: WindowId, state: WindowState, is_minimized: bool) -> WindowPlacement:
    return WindowPlacement(
        window_id=window_id,
        frame=Frame(x=0.1, y=0.2, width=0.5, height=0.6),
        state=state,
        is_minimized=is_minimized,
        is_detached=False,
    )


def _chat_window(window_id: WindowId) -> Any:
    return window_record(window_id, "chat", "/", is_pinned=True, scope=LocationScope.INDEPENDENT)


def _imported_body() -> DesktopImportBody:
    """The owner's ``Work`` desktop (a terminal, the files, and the chat's pinned window, with the terminal's shortcut
    alone on it) and the one the other workspace made for Alice, with each person's arrangement of them."""
    work = Desktop(
        id=DesktopId("work"),
        name="Work",
        color="#16A34A",
        glyph=1,
        wallpaper=None,
        shortcuts=(
            DesktopShortcut(
                target=ShortcutTarget(app=AppName("terminal"), launch=LaunchPathId("new")),
                mode=ShortcutMode.FOCUS,
                cell=GridCell(column=0, row=2),
            ),
        ),
        windows=(
            window_record(_WORK_TERMINAL, "terminal", "/?session=terminal-3"),
            window_record(_WORK_FILES, "files", "/home/user/workspace/data/"),
            _chat_window(_WORK_CHAT),
        ),
    )
    alices = Desktop(
        id=DesktopId("alice"),
        name="Alice",
        color="#F0603A",
        glyph=0,
        wallpaper=None,
        shortcuts=(),
        windows=(window_record(_ALICE_FILES, "files", "/"), _chat_window(_ALICE_CHAT)),
        owner=_ALICE_KEY,
    )
    owners = CarriedArrangement(
        participant=ParticipantKey("owner"),
        active_desktop=DesktopId("work"),
        layout_by_desktop_id={
            DesktopId("work"): DesktopLayout(
                version=1,
                updated_at=TEST_NOW,
                placements=(
                    _placement(_WORK_FILES, WindowState.NORMAL, is_minimized=True),
                    _placement(_WORK_TERMINAL, WindowState.MAXIMIZED, is_minimized=False),
                    _placement(_WORK_CHAT, WindowState.SNAPPED_LEFT, is_minimized=False),
                    _placement(_LEFT_BEHIND, WindowState.NORMAL, is_minimized=False),
                ),
            ),
            DesktopId("left-behind"): DesktopLayout(version=1, updated_at=TEST_NOW, placements=()),
        },
        window_path_by_window_id={
            _WORK_CHAT: StoredWindowPath(path=WindowPath("/?chat=agent-5521"), title=WindowTitle("Planning")),
            _WORK_FILES: StoredWindowPath(path=WindowPath("/elsewhere/"), title=WindowTitle("")),
        },
    )
    alices_arrangement = CarriedArrangement(
        participant=_ALICE_KEY,
        active_desktop=DesktopId("alice"),
        layout_by_desktop_id={
            DesktopId("alice"): DesktopLayout(
                version=1,
                updated_at=TEST_NOW,
                placements=(
                    _placement(_ALICE_CHAT, WindowState.NORMAL, is_minimized=True),
                    _placement(_ALICE_FILES, WindowState.SNAPPED_RIGHT, is_minimized=False),
                ),
            )
        },
        window_path_by_window_id={},
    )
    return DesktopImportBody(
        desktops=(work, alices),
        default_theme="not-installed-5521",
        theme_by_desktop_id={DesktopId("work"): "also-not-installed-5521"},
        offered_shortcut_targets=(
            ShortcutTarget(app=AppName("terminal"), launch=LaunchPathId("new")),
            ShortcutTarget(app=AppName("files"), launch=LaunchPathId("open")),
        ),
        visitors=(
            ImportedVisitor(
                user_id=UserId("user-alice-5521"),
                desktop_id=DesktopId("alice"),
                email="alice@example.com",
                display_name="Alice",
                last_seen=TEST_NOW,
            ),
        ),
        arrangements=(owners, alices_arrangement),
    )


_WORK_ARRANGED = [
    (str(_WORK_FILES), "NORMAL", True),
    (str(_WORK_TERMINAL), "MAXIMIZED", False),
    (str(_WORK_CHAT), "SNAPPED_LEFT", False),
]
_ALICE_ARRANGED = [(str(_ALICE_CHAT), "NORMAL", True), (str(_ALICE_FILES), "SNAPPED_RIGHT", False)]


def _is_unarranged(layout: dict[str, Any], arranged_window: WindowId) -> bool:
    """Whether a client's layout is a new client's rather than the carried one: the window the carried arrangement
    placed is not placed, and no carried path is held."""
    return str(arranged_window) not in {window_id for window_id, _, _ in _window_ids_placed(layout)} and (
        layout["window_paths"] == {}
    )


def test_an_import_replaces_the_desktops_and_one_browser_of_each_person_starts_from_their_arrangement(
    client: FlaskClient, app: Flask
) -> None:
    current = _arrive(client, "b-current-5521", _OWNER)["client_id"]
    assert [desktop["id"] for desktop in client.get("/api/desktops").get_json()["desktops"]] == ["home"]

    response = client.post("/api/desktops/import", json=_imported_body().model_dump(mode="json"))

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["desktop_ids"] == ["work", "alice"]
    assert response.get_json()["rearranged_client_ids"] == [current]
    assert response.get_json()["uninstalled_themes"] == [
        {"desktop_id": None, "theme": "not-installed-5521"},
        {"desktop_id": "work", "theme": "also-not-installed-5521"},
    ]
    desktops = {desktop["id"]: desktop for desktop in client.get("/api/desktops").get_json()["desktops"]}
    assert list(desktops) == ["work", "alice"]
    assert desktops["alice"]["owner"] == str(_ALICE_KEY)
    assert desktops["work"]["theme"] is None
    # The files' default shortcut, which the owner had taken off Work, stays off; the chat, which the other
    # workspace never had, gets its own.
    assert [shortcut["target"]["app"] for shortcut in desktops["work"]["shortcuts"]] == ["terminal", "chat"]

    # The browser the owner is in now takes up their arrangement, and moves to the desktop they were last on; what
    # of it named a window or desktop the import does not hold, or a path for a window that keeps one path, is gone.
    current_record = _shell(app).clients.get_client(current)
    assert current_record is not None and current_record.active_desktop == "work"
    current_layout = _layout(client, "work", current)
    assert _window_ids_placed(current_layout) == _WORK_ARRANGED
    assert {window_id: stored["path"] for window_id, stored in current_layout["window_paths"].items()} == {
        str(_WORK_CHAT): "/?chat=agent-5521"
    }

    # The owner's arrangement went to that browser alone: another of theirs, arriving later, starts as a new one.
    phone = _arrive(client, "b-phone-5521", _OWNER)
    assert _is_unarranged(_layout(client, "work", phone["client_id"]), _WORK_TERMINAL)

    # Alice had no browser here: her first lands on the desktop that was made for her there, arranged as she had it,
    # and none is made anew; her second starts as a new one.
    alices = _arrive(client, "b-alice-5521", _ALICE)
    assert alices["desktop_id"] == "alice" and alices["created_desktop"] is None
    assert _window_ids_placed(_layout(client, "alice", alices["client_id"])) == _ALICE_ARRANGED
    alices_laptop = _arrive(client, "b-alice-laptop-5521", _ALICE)
    assert alices_laptop["desktop_id"] == "alice"
    assert _is_unarranged(_layout(client, "alice", alices_laptop["client_id"]), _ALICE_FILES)

    # Bob had no arrangement there: he is seeded a desktop as any new visitor is, from nothing carried.
    bobs = _arrive(client, "b-bob-5521", _BOB)
    assert bobs["created_desktop"] is not None
    assert all(
        placement[2] for placement in _window_ids_placed(_layout(client, bobs["desktop_id"], bobs["client_id"]))
    )


def test_only_the_browser_a_person_was_seen_on_last_takes_up_their_arrangement_at_the_import(
    client: FlaskClient, app: Flask
) -> None:
    """With two of the owner's browsers open, rearranging both at once would look as if layouts were kept in step."""
    laptop = _arrive(client, "b-laptop-5521", _OWNER)["client_id"]
    phone = _arrive(client, "b-phone-5521", _OWNER)["client_id"]

    response = client.post("/api/desktops/import", json=_imported_body().model_dump(mode="json"))

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["rearranged_client_ids"] == [phone]
    assert _window_ids_placed(_layout(client, "work", phone)) == _WORK_ARRANGED
    assert _is_unarranged(_layout(client, "work", laptop), _WORK_TERMINAL)
    # Alice had no browser here, so hers is still carried for her first.
    alices = _arrive(client, "b-alice-5521", _ALICE)
    assert _window_ids_placed(_layout(client, "alice", alices["client_id"])) == _ALICE_ARRANGED


def test_a_browser_takes_up_its_arrangement_only_on_its_first_arrival(client: FlaskClient, app: Flask) -> None:
    """Once a browser has its own layout, arriving again keeps it rather than putting the carried one back."""
    assert client.post("/api/desktops/import", json=_imported_body().model_dump(mode="json")).status_code == 200
    phone = _arrive(client, "b-phone-5521", _OWNER)["client_id"]
    own_layout = DesktopLayout(
        version=1,
        updated_at=None,
        placements=(_placement(_WORK_TERMINAL, WindowState.NORMAL, is_minimized=True),),
    )
    _shell(app).placements.write_layout("work", phone, own_layout, TEST_NOW + timedelta(minutes=5))

    _arrive(client, "b-phone-5521", _OWNER)

    placed = {
        window_id: (state, is_minimized)
        for window_id, state, is_minimized in _window_ids_placed(_layout(client, "work", phone))
    }
    assert placed[str(_WORK_TERMINAL)] == ("NORMAL", True)
    assert str(_WORK_FILES) not in placed


def test_each_carried_arrangement_is_taken_up_once_and_none_once_their_time_has_passed(tmp_path: Path) -> None:
    store = CarriedArrangementStore(state_directory=tmp_path)
    store.replace(_imported_body().arrangements, TEST_NOW)
    before = TEST_NOW - timedelta(seconds=1)

    taken = store.take(_ALICE_KEY, before)
    assert taken is not None and taken.participant == _ALICE_KEY
    assert store.take(_ALICE_KEY, before) is None
    assert store.delete_if_expired(before) is False
    assert store.take(ParticipantKey("owner"), TEST_NOW) is None
    assert store.delete_if_expired(TEST_NOW) is True
    assert not (tmp_path / "carried_arrangements.json").exists()


def test_the_file_goes_once_the_last_arrangement_is_taken_up(tmp_path: Path) -> None:
    store = CarriedArrangementStore(state_directory=tmp_path)
    store.replace(_imported_body().arrangements, TEST_NOW)

    assert store.take(ParticipantKey("owner"), TEST_NOW - timedelta(seconds=1)) is not None
    assert (tmp_path / "carried_arrangements.json").exists()
    assert store.take(_ALICE_KEY, TEST_NOW - timedelta(seconds=1)) is not None
    assert not (tmp_path / "carried_arrangements.json").exists()


def _with_first_desktop(body: DesktopImportBody, desktop: Desktop) -> DesktopImportBody:
    return body.model_copy_update(to_update(body.field_ref().desktops, (desktop, *body.desktops[1:])))


def _with_window_on_work(app_name: str) -> DesktopImportBody:
    body = _imported_body()
    work = body.desktops[0]
    stray = window_record(WindowId("win-00000000000f5521"), app_name, "/")
    return _with_first_desktop(
        body, work.model_copy_update(to_update(work.field_ref().windows, (*work.windows, stray)))
    )


def _with_shortcut_on_work(launch: str) -> DesktopImportBody:
    body = _imported_body()
    work = body.desktops[0]
    shortcut = DesktopShortcut(
        target=ShortcutTarget(app=AppName("terminal"), launch=LaunchPathId(launch)),
        mode=ShortcutMode.NEW,
        cell=GridCell(column=3, row=3),
    )
    return _with_first_desktop(
        body, work.model_copy_update(to_update(work.field_ref().shortcuts, (*work.shortcuts, shortcut)))
    )


def _with_alices_desktop_unowned() -> DesktopImportBody:
    body = _imported_body()
    alices = body.desktops[1]
    return body.model_copy_update(
        to_update(
            body.field_ref().desktops,
            (body.desktops[0], alices.model_copy_update(to_update(alices.field_ref().owner, None))),
        )
    )


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (_with_window_on_work("retired-app"), "shows 'retired-app', which no app here registers"),
        (_with_shortcut_on_work("missing"), "runs terminal/missing, which no app here declares"),
        (_with_alices_desktop_unowned(), "desktop 'alice' is not owned by them"),
    ],
)
def test_an_import_naming_what_this_workspace_does_not_hold_is_refused_and_changes_nothing(
    client: FlaskClient, app: Flask, tmp_path: Path, body: DesktopImportBody, reason: str
) -> None:
    current = _arrive(client, "b-current-5521", _OWNER)["client_id"]

    response = client.post("/api/desktops/import", json=body.model_dump(mode="json"))

    assert response.status_code == 400
    assert reason in response.get_json()["detail"]
    assert [desktop["id"] for desktop in client.get("/api/desktops").get_json()["desktops"]] == ["home"]
    assert _shell(app).users.list_users() == []
    assert not (tmp_path / "state" / "carried_arrangements.json").exists()
    record = _shell(app).clients.get_client(current)
    assert record is not None and record.active_desktop == "home"


def test_only_the_owner_imports_desktops(client: FlaskClient) -> None:
    response = client.post(
        "/api/desktops/import", json=_imported_body().model_dump(mode="json"), headers=identity_headers(_ALICE)
    )

    assert response.status_code == 403
    assert [desktop["id"] for desktop in client.get("/api/desktops").get_json()["desktops"]] == ["home"]

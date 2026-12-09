"""restore-desktops' reading and planning, from an old workspace's shell state written by the shell's own stores to a
real shell taking the import and a person's new browser arriving in it."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from app_manifest.manifest import LocationScope, ShortcutMode
from app_manifest.primitives import AppName, LaunchPathId
from flask.testing import FlaskClient
from imbue.app_sdk.identity import RequestIdentity
from imbue.system_interface.shell.clients import ClientStore
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.desktop_export import DesktopExport, export_desktops
from imbue.system_interface.shell.placements import PlacementStore
from imbue.system_interface.shell.testing import (
    build_inventory,
    builtin_chat_row_toml,
    identity_headers,
    shell_application,
    window_record,
    write_desktops_file,
    write_two_app_registry,
)
from imbue.system_interface.shell.users import UserStore
from imbue.system_interface.shell.window_paths import WindowPathStore
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster
from workspace_layout.primitives import (
    ClientId,
    DesktopId,
    ParticipantKey,
    UserId,
    WindowId,
    WindowPath,
    WindowState,
    WindowTitle,
)
from workspace_layout.records import (
    Desktop,
    DesktopLayout,
    DesktopShortcut,
    Frame,
    GridCell,
    ShortcutTarget,
    StoredWindowPath,
    WindowPlacement,
)

from migrate_workspace_skill import migrate_workspace
from migrate_workspace_skill.chat_app_contract import remap_chat_window_path
from migrate_workspace_skill.desktop_restore import (
    LeftBehindKind,
    chat_ids_named_by,
    plan_desktop_import,
)

_SEEN = datetime(2026, 12, 8, 14, 35, tzinfo=timezone.utc)
_OWNER = RequestIdentity(
    owner=True, user_id="user-owner-3307", email="owner@example.com"
)
_ALICE = RequestIdentity(
    owner=False, user_id="user-alice-3307", email="alice@example.com"
)
_ALICE_KEY = ParticipantKey("user:user-alice-3307")

_PINNED_CHAT = WindowId("win-0000000000013307")
_PLANNING_CHAT = WindowId("win-0000000000023307")
_FORGOTTEN_CHAT = WindowId("win-0000000000033307")
_TERMINAL = WindowId("win-0000000000043307")
_RETIRED = WindowId("win-0000000000053307")
_ALICE_PINNED_CHAT = WindowId("win-0000000000063307")
_ALICE_FILES = WindowId("win-0000000000073307")

# The recreated chats' ids by their source's: the planning chat came over, the forgotten one did not.
_CREATED_BY_SOURCE = {
    "agent-old-pinned-3307": "agent-new-pinned-3307",
    "agent-old-planning-3307": "agent-new-planning-3307",
}


def _placement(window_id: WindowId, state: WindowState) -> WindowPlacement:
    return WindowPlacement(
        window_id=window_id,
        frame=Frame(x=0.2, y=0.1, width=0.5, height=0.7),
        state=state,
        is_minimized=False,
        is_detached=False,
    )


def _layout(saved_at: datetime, *placements: WindowPlacement) -> DesktopLayout:
    return DesktopLayout(version=1, updated_at=saved_at, placements=placements)


def _write_old_workspace(state_dir: Path) -> None:
    """The old workspace: the owner's ``Work & PRs`` and the desktop made for Alice, both written before desktops
    carried an owner; two of the owner's browsers (one from before it was shared, one after) and one of Alice's."""
    work = Desktop(
        id=DesktopId("work-prs"),
        name="Work & PRs",
        color="#16A34A",
        glyph=1,
        wallpaper=None,
        shortcuts=(
            DesktopShortcut(
                target=ShortcutTarget(
                    app=AppName("terminal"), launch=LaunchPathId("new")
                ),
                mode=ShortcutMode.FOCUS,
                cell=GridCell(column=0, row=1),
            ),
            DesktopShortcut(
                target=ShortcutTarget(
                    app=AppName("retired-app"), launch=LaunchPathId("open")
                ),
                mode=ShortcutMode.FOCUS,
                cell=GridCell(column=0, row=2),
            ),
        ),
        windows=(
            window_record(
                _PINNED_CHAT,
                "chat",
                "/",
                is_pinned=True,
                scope=LocationScope.INDEPENDENT,
            ),
            window_record(
                _PLANNING_CHAT,
                "chat",
                "/?chat=agent-old-planning-3307",
                title="Planning",
            ),
            window_record(
                _FORGOTTEN_CHAT,
                "chat",
                "/?chat=agent-old-forgotten-3307",
                title="Old idea",
            ),
            window_record(_TERMINAL, "terminal", "/?session=terminal-3"),
            window_record(_RETIRED, "retired-app", "/", title="Retired"),
        ),
    )
    alices = Desktop(
        id=DesktopId("alice"),
        name="Alice",
        color="#F0603A",
        glyph=0,
        wallpaper=None,
        shortcuts=(),
        windows=(
            window_record(
                _ALICE_PINNED_CHAT,
                "chat",
                "/",
                is_pinned=True,
                scope=LocationScope.INDEPENDENT,
            ),
            window_record(_ALICE_FILES, "files", "/home/user/workspace/data/"),
        ),
    )
    write_desktops_file(state_dir, work, alices)
    (state_dir / "default_shortcuts_offered.json").write_text(
        json.dumps(
            {
                "version": 2,
                "targets": [
                    {"kind": "launch", "app": "terminal", "launch": "new"},
                    {"kind": "launch", "app": "files", "launch": "open"},
                    {"kind": "launch", "app": "chat", "launch": "root"},
                ],
            }
        )
    )
    UserStore(state_directory=state_dir).record_user(
        UserRecord(
            user_id=UserId("user-alice-3307"),
            desktop_id=DesktopId("alice"),
            desktop_name="Alice",
            email="alice@example.com",
            display_name="Alice",
            last_seen=_SEEN,
        )
    )
    clients = ClientStore(state_directory=state_dir)
    placements = PlacementStore(state_directory=state_dir)
    # The owner's laptop from before the workspace was shared, last seen a while ago, with an older layout.
    clients.record_arrival(
        ClientId("c-old-laptop"),
        None,
        ParticipantKey("owner"),
        DesktopId("work-prs"),
        _SEEN - timedelta(days=20),
    )
    placements.write_layout(
        "work-prs",
        "c-old-laptop",
        _layout(_SEEN - timedelta(days=20), _placement(_TERMINAL, WindowState.NORMAL)),
        _SEEN - timedelta(days=20),
    )
    # The owner's Studio window after sharing, under their account's key, with the layout they had last.
    clients.record_arrival(
        ClientId("c-studio"),
        None,
        ParticipantKey("user:user-owner-3307"),
        DesktopId("work-prs"),
        _SEEN,
    )
    placements.write_layout(
        "work-prs",
        "c-studio",
        _layout(
            _SEEN,
            _placement(_PLANNING_CHAT, WindowState.SNAPPED_RIGHT),
            _placement(_TERMINAL, WindowState.MAXIMIZED),
            _placement(_RETIRED, WindowState.NORMAL),
        ),
        _SEEN,
    )
    WindowPathStore(state_directory=state_dir).replace_paths(
        ClientId("c-studio"),
        {
            _PINNED_CHAT: StoredWindowPath(
                path=WindowPath("/?chat=agent-old-pinned-3307"),
                title=WindowTitle("Main"),
            )
        },
    )
    clients.record_arrival(
        ClientId("c-alice"),
        UserId("user-alice-3307"),
        _ALICE_KEY,
        DesktopId("alice"),
        _SEEN,
    )
    placements.write_layout(
        "alice",
        "c-alice",
        _layout(_SEEN, _placement(_ALICE_FILES, WindowState.SNAPPED_LEFT)),
        _SEEN,
    )


def _export(state_dir: Path) -> DesktopExport:
    export = export_desktops(state_dir)
    assert export is not None
    return export


@pytest.fixture
def new_shell(tmp_path: Path) -> tuple[FlaskClient, dict[str, frozenset[str]]]:
    """This workspace's shell over the terminal, the files and the chat, and what each of its apps offers."""
    broadcaster = WebSocketBroadcaster()
    inventory = build_inventory(
        write_two_app_registry(tmp_path / "new", builtin_chat_row_toml()), broadcaster
    )
    client = shell_application(tmp_path / "new", inventory, broadcaster).test_client()
    apps = client.get("/api/inventory").get_json()["apps"]
    return client, {
        app["name"]: frozenset(path["id"] for path in app["launch_paths"])
        for app in apps
    }


def _placed(client: FlaskClient, desktop_id: str, client_id: str) -> dict[str, Any]:
    layout = client.get(f"/api/placements/{desktop_id}?client={client_id}").get_json()
    return {
        "states": {
            placement["window_id"]: placement["state"]
            for placement in layout["placements"]
        },
        "paths": {
            window_id: stored["path"]
            for window_id, stored in layout["window_paths"].items()
        },
    }


def test_an_old_workspaces_desktops_arrive_with_each_persons_arrangement_on_their_new_browsers(
    tmp_path: Path, new_shell: tuple[FlaskClient, dict[str, frozenset[str]]]
) -> None:
    client, launch_ids_by_app = new_shell
    old_state = tmp_path / "old"
    _write_old_workspace(old_state)

    plan = plan_desktop_import(
        _export(old_state), launch_ids_by_app, _CREATED_BY_SOURCE
    )
    response = client.post(
        "/api/desktops/import", json=plan.body.model_dump(mode="json")
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert [(entry.kind, entry.detail) for entry in plan.left_behind] == [
        (LeftBehindKind.WINDOW, "chat Old idea"),
        (LeftBehindKind.WINDOW, "retired-app Retired"),
        (LeftBehindKind.SHORTCUT, "retired-app open"),
    ]
    desktops = {
        desktop["id"]: desktop
        for desktop in client.get("/api/desktops").get_json()["desktops"]
    }
    assert list(desktops) == ["work-prs", "alice"]
    assert desktops["alice"]["owner"] == str(_ALICE_KEY)
    planning = next(
        window
        for window in desktops["work-prs"]["windows"]
        if window["id"] == _PLANNING_CHAT
    )
    assert planning["path"] == "/?chat=agent-new-planning-3307"

    # The owner's new browser takes the layout they saved last, from whichever of their browsers saved it.
    owners = client.post(
        "/api/browsers/b-new-laptop-3307/arrive", headers=identity_headers(_OWNER)
    ).get_json()
    assert owners["desktop_id"] == "work-prs"
    owners_placed = _placed(client, "work-prs", owners["client_id"])
    assert owners_placed["states"][_PLANNING_CHAT] == "SNAPPED_RIGHT"
    assert owners_placed["states"][_TERMINAL] == "MAXIMIZED"
    assert _RETIRED not in owners_placed["states"]
    assert owners_placed["paths"][_PINNED_CHAT] == "/?chat=agent-new-pinned-3307"

    alices = client.post(
        "/api/browsers/b-alice-3307/arrive", headers=identity_headers(_ALICE)
    ).get_json()
    assert alices["desktop_id"] == "alice" and alices["created_desktop"] is None
    assert (
        _placed(client, "alice", alices["client_id"])["states"][_ALICE_FILES]
        == "SNAPPED_LEFT"
    )


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/?chat=agent-old-planning-3307", "/?chat=agent-new-planning-3307"),
        (
            "/?chat=agent-old-planning-3307&view=terminal",
            "/?chat=agent-new-planning-3307&view=terminal",
        ),
        ("/", "/"),
        ("/?chat=agent-old-forgotten-3307", None),
        # A chat's own page, and a subagent view of it, land on the recreated chat's page.
        ("/agent-old-planning-3307", "/agent-new-planning-3307"),
        (
            "/agent-old-planning-3307.agent-old-planning-3307.session-9",
            "/agent-new-planning-3307",
        ),
        ("/agent-old-forgotten-3307", None),
    ],
)
def test_a_chat_path_follows_the_chat_recreated_from_the_one_it_named(
    path: str, expected: str | None
) -> None:
    assert remap_chat_window_path(path, _CREATED_BY_SOURCE) == expected


def test_the_chats_the_old_desktops_show_are_named_whether_a_window_or_a_persons_own_path_shows_them(
    tmp_path: Path,
) -> None:
    """What restore-desktops checks the recreated chats against: every chat a chat window shows, by its shared path
    or by the path one person left it at."""
    _write_old_workspace(tmp_path)

    assert chat_ids_named_by(_export(tmp_path)) == {
        "agent-old-planning-3307",
        "agent-old-forgotten-3307",
        "agent-old-pinned-3307",
    }


def test_the_listing_names_every_desktop_state_file_relative_to_the_state_dir(
    tmp_path: Path,
) -> None:
    for relative in [
        "desktops.json",
        "users.json",
        "placements/work-prs/c-studio.json",
        "window_paths/c-studio.json",
        "tour.json",
        "avatar_selection.json",
    ]:
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_text("{}")

    listed = subprocess.run(
        ["bash", "-c", migrate_workspace.desktop_state_listing_command(str(tmp_path))],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    missing = subprocess.run(
        [
            "bash",
            "-c",
            migrate_workspace.desktop_state_listing_command(str(tmp_path / "absent")),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert sorted(listed) == [
        "desktops.json",
        "placements/work-prs/c-studio.json",
        "users.json",
        "window_paths/c-studio.json",
    ]
    assert missing == ""

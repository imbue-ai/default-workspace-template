from datetime import timedelta
from pathlib import Path

from app_manifest.manifest import LocationScope
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowState
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import StoredWindowPath
from workspace_layout.records import WindowPlacement
from workspace_layout.state_names import VISITOR_DESKTOPS_ADOPTED_FILENAME

from imbue.system_interface.shell.clients import ClientStore
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.desktop_document import cascade_frame
from imbue.system_interface.shell.desktop_export import export_desktops
from imbue.system_interface.shell.placements import PlacementStore
from imbue.system_interface.shell.testing import TEST_NOW
from imbue.system_interface.shell.testing import window_record
from imbue.system_interface.shell.testing import write_desktops_file
from imbue.system_interface.shell.users import UserStore
from imbue.system_interface.shell.window_paths import WindowPathStore

_PINNED = WindowId("win-0000000000017741")
_TERMINAL = WindowId("win-0000000000027741")
_FILES = WindowId("win-0000000000037741")


def _desktop(desktop_id: str, *windows_and_scopes: tuple[WindowId, str, LocationScope]) -> Desktop:
    return Desktop(
        id=DesktopId(desktop_id),
        name=desktop_id.title(),
        color="#16A34A",
        glyph=1,
        wallpaper=None,
        shortcuts=(),
        windows=tuple(window_record(window_id, app, "/", scope=scope) for window_id, app, scope in windows_and_scopes),
    )


def _layout(window_id: WindowId, state: WindowState) -> DesktopLayout:
    placement = WindowPlacement(
        window_id=window_id, frame=cascade_frame(0), state=state, is_minimized=False, is_detached=False
    )
    return DesktopLayout(version=1, updated_at=None, placements=(placement,))


def _write_state(state_dir: Path) -> None:
    """The owner's ``work`` desktop, a visitor's ``alice`` desktop from before desktops carried an owner, and one
    visitor whose desktop is gone; the owner's laptop, their Studio window after sharing, and a visiting agent."""
    write_desktops_file(
        state_dir,
        _desktop(
            "work",
            (_PINNED, "chat", LocationScope.INDEPENDENT),
            (_TERMINAL, "terminal", LocationScope.LINKED),
        ),
        _desktop("alice", (_FILES, "files", LocationScope.LINKED)),
    )
    users = UserStore(state_directory=state_dir)
    for user_id, desktop_id in (("user-alice-7741", "alice"), ("user-gone-7741", "gone")):
        users.record_user(
            UserRecord(
                user_id=UserId(user_id),
                desktop_id=DesktopId(desktop_id),
                desktop_name=desktop_id.title(),
                email=None,
                display_name=None,
                last_seen=TEST_NOW,
            )
        )
    clients = ClientStore(state_directory=state_dir)
    placements = PlacementStore(state_directory=state_dir)
    paths = WindowPathStore(state_directory=state_dir)
    earlier, later = TEST_NOW - timedelta(days=3), TEST_NOW
    clients.record_arrival(ClientId("c-laptop"), None, ParticipantKey("owner"), DesktopId("alice"), earlier)
    placements.write_layout("work", "c-laptop", _layout(_TERMINAL, WindowState.MAXIMIZED), later)
    paths.replace_paths(
        ClientId("c-laptop"), {_PINNED: StoredWindowPath(path=WindowPath("/a"), title=WindowTitle(""))}
    )
    clients.record_arrival(
        ClientId("c-studio"), None, ParticipantKey("user:user-owner-7741"), DesktopId("work"), later
    )
    placements.write_layout("work", "c-studio", _layout(_TERMINAL, WindowState.NORMAL), earlier)
    paths.replace_paths(
        ClientId("c-studio"), {_PINNED: StoredWindowPath(path=WindowPath("/b"), title=WindowTitle(""))}
    )
    clients.record_arrival(ClientId("c-agent"), None, ParticipantKey("agent:grant-7741"), DesktopId("work"), later)
    placements.write_layout("work", "c-agent", _layout(_TERMINAL, WindowState.SNAPPED_LEFT), later + timedelta(days=1))


def test_an_export_carries_one_arrangement_per_person_from_all_of_their_clients(tmp_path: Path) -> None:
    _write_state(tmp_path)

    export = export_desktops(tmp_path)

    assert export is not None
    (owners,) = export.body.arrangements
    assert owners.participant == "owner"
    # The desktop the most recently seen client was on, the layout saved last from any client, and each path as the
    # most recently seen client to drive the window left it; the visiting agent's newer layout is nobody's.
    assert owners.active_desktop == "work"
    assert [placement.state for placement in owners.layout_by_desktop_id[DesktopId("work")].placements] == [
        WindowState.MAXIMIZED
    ]
    assert owners.window_path_by_window_id[_PINNED].path == "/b"


def test_an_export_gives_an_old_visitors_desktop_its_visitor_and_names_the_visitor_whose_desktop_is_gone(
    tmp_path: Path,
) -> None:
    _write_state(tmp_path)

    export = export_desktops(tmp_path)

    assert export is not None
    assert {str(desktop.id): desktop.owner for desktop in export.body.desktops} == {
        "work": None,
        "alice": "user:user-alice-7741",
    }
    assert [str(visitor.user_id) for visitor in export.body.visitors] == ["user-alice-7741"]
    assert [str(visitor.user_id) for visitor in export.visitors_without_desktop] == ["user-gone-7741"]


def test_a_shell_that_already_gave_its_visitors_their_desktops_is_read_as_it_left_them(tmp_path: Path) -> None:
    """Once a shell has run the fill-in, a desktop it left without an owner is the owner's, whatever an old visitor
    record names."""
    _write_state(tmp_path)
    (tmp_path / VISITOR_DESKTOPS_ADOPTED_FILENAME).write_text("{}")

    export = export_desktops(tmp_path)

    assert export is not None
    assert all(desktop.owner is None for desktop in export.body.desktops)
    assert export.body.visitors == ()


def test_a_state_directory_with_no_desktops_exports_nothing(tmp_path: Path) -> None:
    assert export_desktops(tmp_path / "absent") is None

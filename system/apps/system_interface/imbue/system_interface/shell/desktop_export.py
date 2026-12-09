"""A workspace's desktops as another workspace's desktop import takes them (``workspace_layout.desktop_import``),
read from a copy of its shell state directory.

The copy is read through this shell's own stores, so a state directory from an older shell reads as this one would read
it, and the arrangement each person carries is the one this shell would hand their next browser: the desktop their
most recently seen client was on, the layout of each desktop they saved last from any of their clients, and each
independent window's path as the most recently seen of their clients to drive it left it. Nothing is checked against
the importing workspace here; that is the importer's to do.
"""

from collections.abc import Mapping
from collections.abc import Sequence
from pathlib import Path

from app_manifest.manifest import LocationScope
from pydantic import Field
from workspace_layout.desktop_import import CarriedArrangement
from workspace_layout.desktop_import import DesktopImportBody
from workspace_layout.desktop_import import ImportedVisitor
from workspace_layout.desktop_import import arrangement_participant_of_client
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import WindowId
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import StoredWindowPath
from workspace_layout.state_names import VISITOR_DESKTOPS_ADOPTED_FILENAME

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.clients import ClientStore
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.desktops import DesktopStore
from imbue.system_interface.shell.ownership import visitor_desktop_owners
from imbue.system_interface.shell.ownership import with_visitor_owners
from imbue.system_interface.shell.placements import PlacementStore
from imbue.system_interface.shell.placements import StoredDesktopLayout
from imbue.system_interface.shell.users import UserStore
from imbue.system_interface.shell.window_paths import WindowPathStore


class DesktopExport(FrozenModel):
    """A workspace's desktops as an import body, and the visitors it has no desktop of theirs for."""

    body: DesktopImportBody = Field(description="The desktops, their visitors, and each person's arrangement")
    visitors_without_desktop: tuple[ImportedVisitor, ...] = Field(
        description="The visitors whose recorded desktop is gone or no longer theirs; a new one is made on arrival"
    )


@pure
def _is_saved_later(layout: DesktopLayout, other: DesktopLayout) -> bool:
    """Whether ``layout`` was saved after ``other``; one never saved is older than any saved."""
    if layout.updated_at is None:
        return False
    return other.updated_at is None or layout.updated_at > other.updated_at


@pure
def arrangement_of_clients(
    participant: ParticipantKey,
    clients: Sequence[ClientRecord],
    layouts: Sequence[StoredDesktopLayout],
    window_paths_by_client_id: Mapping[ClientId, Mapping[WindowId, StoredWindowPath]],
) -> CarriedArrangement:
    """One person's arrangement from all of their clients, given newest-seen first."""
    client_ids = {client.id for client in clients}
    newest_layout_by_desktop_id: dict[DesktopId, DesktopLayout] = {}
    for stored in layouts:
        if stored.client_id not in client_ids:
            continue
        kept = newest_layout_by_desktop_id.get(stored.desktop_id)
        if kept is None or _is_saved_later(stored.layout, kept):
            newest_layout_by_desktop_id[stored.desktop_id] = stored.layout
    window_paths: dict[WindowId, StoredWindowPath] = {}
    for client in reversed(clients):
        window_paths.update(window_paths_by_client_id.get(client.id, {}))
    return CarriedArrangement(
        participant=participant,
        active_desktop=clients[0].active_desktop if clients else None,
        layout_by_desktop_id=newest_layout_by_desktop_id,
        window_path_by_window_id=window_paths,
    )


@pure
def _imported_visitor(user: UserRecord) -> ImportedVisitor:
    return ImportedVisitor(
        user_id=user.user_id,
        desktop_id=user.desktop_id,
        email=user.email,
        display_name=user.display_name,
        last_seen=user.last_seen,
    )


@pure
def _sorted_targets(targets: frozenset[ShortcutTarget]) -> tuple[ShortcutTarget, ...]:
    ordered: list[ShortcutTarget] = sorted(targets, key=lambda target: (str(target.app), str(target.launch)))
    return tuple(ordered)


def _read_desktops(state_directory: Path, users: Sequence[UserRecord]) -> tuple[Desktop, ...]:
    """Every desktop, with each visitor's desktop from before desktops carried an owner given its visitor, as this
    shell's next start would have given it."""
    desktops = tuple(DesktopStore(state_directory=state_directory).list_desktops())
    if (state_directory / VISITOR_DESKTOPS_ADOPTED_FILENAME).is_file():
        return desktops
    return with_visitor_owners(desktops, visitor_desktop_owners(users))


def export_desktops(state_directory: Path) -> DesktopExport | None:
    """The desktops kept under ``state_directory`` as a desktop import takes them; None when it keeps none."""
    desktop_store = DesktopStore(state_directory=state_directory)
    users = UserStore(state_directory=state_directory).list_users()
    desktops = _read_desktops(state_directory, users)
    if not desktops:
        return None
    independent_window_ids = {
        window.id for desktop in desktops for window in desktop.windows if window.scope is LocationScope.INDEPENDENT
    }
    placements = PlacementStore(state_directory=state_directory)
    layouts = [layout for desktop in desktops for layout in placements.layouts_of_desktop(desktop.id)]
    window_paths_by_client_id = WindowPathStore(state_directory=state_directory).read_all_paths(independent_window_ids)

    clients_by_participant: dict[ParticipantKey, list[ClientRecord]] = {}
    for client in ClientStore(state_directory=state_directory).list_clients():
        participant = arrangement_participant_of_client(client)
        if participant is not None:
            clients_by_participant.setdefault(participant, []).append(client)

    owner_by_desktop_id = {desktop.id: desktop.owner for desktop in desktops}
    visitors = [
        user for user in users if owner_by_desktop_id.get(user.desktop_id) == ParticipantKey(f"user:{user.user_id}")
    ]
    themes = desktop_store.read_theme_choices()
    offered = desktop_store.read_offered_targets()
    body = DesktopImportBody(
        desktops=desktops,
        default_theme=str(themes.default) if themes.default is not None else None,
        theme_by_desktop_id={desktop_id: str(theme) for desktop_id, theme in themes.theme_by_desktop_id.items()},
        offered_shortcut_targets=_sorted_targets(offered) if offered is not None else None,
        visitors=tuple(_imported_visitor(user) for user in visitors),
        arrangements=tuple(
            arrangement_of_clients(participant, clients, layouts, window_paths_by_client_id)
            for participant, clients in clients_by_participant.items()
        ),
    )
    return DesktopExport(
        body=body,
        visitors_without_desktop=tuple(_imported_visitor(user) for user in users if user not in visitors),
    )

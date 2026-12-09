"""Bringing the source's desktops across: what ``restore-desktops`` reads off the source, and the import it makes of it.

The source's desktop state is the shell's own files (``data/.state/system_interface/``), read here through the
shell's own stores so every file version the shell still reads is read the same way. What comes out is the body of
the shell's desktop import (``workspace_layout.desktop_import``), with every window, shortcut and visitor that cannot
come across named, with why, rather than silently left behind. Each person's arrangement keeps only what came across.

It loads the shell, which an entry point may not pay for at import (``system/test_entry_point_import_cost.py``), so
only ``restore-desktops`` imports it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import auto
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app_manifest.manifest import LocationScope
from imbue.chat.chat_intakes import CHAT_QUERY_KEY, chat_id_selected_by_window_path
from imbue.chat.primitives import CHAT_APP_NAME
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.system_interface.shell.clients import ClientStore
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.desktops import (
    VISITOR_DESKTOPS_ADOPTED_FILENAME,
    DesktopStore,
)
from imbue.system_interface.shell.ownership import (
    visitor_desktop_owners,
    with_visitor_owners,
)
from imbue.system_interface.shell.placements import (
    PlacementStore,
    StoredDesktopLayout,
)
from imbue.system_interface.shell.users import UserStore
from imbue.system_interface.shell.window_paths import (
    WindowPathStore,
)
from pydantic import Field
from workspace_layout.desktop_import import (
    CarriedArrangement,
    DesktopImportBody,
    ImportedVisitor,
    arrangement_participant_of_client,
)
from workspace_layout.primitives import (
    ClientId,
    DesktopId,
    ParticipantKey,
    WindowId,
    WindowPath,
)
from workspace_layout.records import (
    ClientRecord,
    Desktop,
    DesktopLayout,
    ShortcutTarget,
    StoredWindowPath,
    Window,
)


class SourceDesktopState(FrozenModel):
    """The source's desktops as its shell kept them."""

    desktops: tuple[Desktop, ...] = Field(description="Every desktop, in display order")
    default_theme: str | None = Field(
        description="The workspace's default theme; None wears the standard one"
    )
    theme_by_desktop_id: dict[DesktopId, str] = Field(
        description="Each desktop that wears its own theme"
    )
    offered_targets: frozenset[ShortcutTarget] | None = Field(
        description="The default shortcuts recorded as offered; None with no readable record"
    )
    users: tuple[UserRecord, ...] = Field(
        description="The desktop made for each signed-in visitor"
    )
    clients: tuple[ClientRecord, ...] = Field(
        description="Every client, newest-seen first"
    )
    layouts: tuple[StoredDesktopLayout, ...] = Field(
        description="Every client's layout of every desktop"
    )
    window_paths_by_client_id: dict[ClientId, dict[WindowId, StoredWindowPath]] = Field(
        description="Each client's own path and title in each independent window"
    )


class LeftBehindKind(LowerCaseStrEnum):
    """What of the source's desktops did not come across."""

    WINDOW = auto()
    SHORTCUT = auto()
    VISITOR = auto()


class LeftBehind(FrozenModel):
    """Something of the source's desktops that does not come across, and why."""

    kind: LeftBehindKind = Field(description="What it is")
    desktop: str = Field(description="The name of the desktop it was on")
    detail: str = Field(description="Which one it is, as the user would recognise it")
    reason: str = Field(description="Why it does not come across")


class DesktopImportPlan(FrozenModel):
    """The import that brings the source's desktops here, and what it leaves behind."""

    body: DesktopImportBody = Field(
        description="The body of the shell's desktop import"
    )
    left_behind: tuple[LeftBehind, ...] = Field(
        description="Everything named as not coming across"
    )


def read_source_desktop_state(state_dir: Path) -> SourceDesktopState:
    """Read the source's desktop state, staged under ``state_dir``, through the shell's own stores.

    A source from before desktops carried an owner has its visitors' desktops given them here, as its own shell
    would have on its next start.
    """
    desktop_store = DesktopStore(state_directory=state_dir)
    users = tuple(UserStore(state_directory=state_dir).list_users())
    desktops = tuple(desktop_store.list_desktops())
    if not (state_dir / VISITOR_DESKTOPS_ADOPTED_FILENAME).is_file():
        desktops = with_visitor_owners(desktops, visitor_desktop_owners(users))
    themes = desktop_store.read_theme_choices()
    placements = PlacementStore(state_directory=state_dir)
    independent_window_ids = {
        window.id
        for desktop in desktops
        for window in desktop.windows
        if window.scope is LocationScope.INDEPENDENT
    }
    return SourceDesktopState(
        desktops=desktops,
        default_theme=str(themes.default) if themes.default is not None else None,
        theme_by_desktop_id={
            desktop_id: str(theme)
            for desktop_id, theme in themes.theme_by_desktop_id.items()
        },
        offered_targets=desktop_store.read_offered_targets(),
        users=users,
        clients=tuple(ClientStore(state_directory=state_dir).list_clients()),
        layouts=tuple(
            layout
            for desktop in desktops
            for layout in placements.layouts_of_desktop(desktop.id)
        ),
        window_paths_by_client_id=WindowPathStore(
            state_directory=state_dir
        ).read_all_paths(independent_window_ids),
    )


def remap_chat_path(
    path: str, created_agent_id_by_source_id: Mapping[str, str]
) -> str | None:
    """A chat window's path with the chat it names pointed at the chat recreated from it; the path unchanged when it
    names none, and None when the chat it names was not recreated.

    The root's ``?chat=`` keeps its place in the query; a chat's own page or one of its subagent views becomes the
    recreated chat's page, since a subagent view names the old agent and session."""
    source_id = chat_id_selected_by_window_path(path)
    if source_id is None:
        return path
    created_id = created_agent_id_by_source_id.get(str(source_id))
    if created_id is None:
        return None
    parts = urlsplit(path)
    query = parse_qsl(parts.query, keep_blank_values=True)
    if not any(key == CHAT_QUERY_KEY for key, _ in query):
        return urlunsplit(parts._replace(path=f"/{created_id}"))
    remapped = [
        (key, created_id if key == CHAT_QUERY_KEY else value) for key, value in query
    ]
    return urlunsplit(parts._replace(query=urlencode(remapped)))


def _carried_window(
    window: Window,
    desktop: Desktop,
    launch_ids_by_app: Mapping[str, frozenset[str]],
    created_agent_id_by_source_id: Mapping[str, str],
) -> Window | LeftBehind:
    if str(window.app) not in launch_ids_by_app:
        return LeftBehind(
            kind=LeftBehindKind.WINDOW,
            desktop=desktop.name,
            detail=f"{window.app} {window.title or window.path}",
            reason=f"no app named {window.app} is installed here",
        )
    if window.app != CHAT_APP_NAME:
        return window
    remapped = remap_chat_path(str(window.path), created_agent_id_by_source_id)
    if remapped is None:
        return LeftBehind(
            kind=LeftBehindKind.WINDOW,
            desktop=desktop.name,
            detail=f"chat {window.title or window.path}",
            reason="its chat was not brought over",
        )
    return window.model_copy_update(
        to_update(window.field_ref().path, WindowPath(remapped))
    )


def _carried_desktop(
    desktop: Desktop,
    launch_ids_by_app: Mapping[str, frozenset[str]],
    created_agent_id_by_source_id: Mapping[str, str],
) -> tuple[Desktop, list[LeftBehind]]:
    left_behind: list[LeftBehind] = []
    windows: list[Window] = []
    for window in desktop.windows:
        carried = _carried_window(
            window, desktop, launch_ids_by_app, created_agent_id_by_source_id
        )
        if isinstance(carried, LeftBehind):
            left_behind.append(carried)
        else:
            windows.append(carried)
    shortcuts = []
    for shortcut in desktop.shortcuts:
        app, launch = str(shortcut.target.app), str(shortcut.target.launch)
        if launch in launch_ids_by_app.get(app, frozenset()):
            shortcuts.append(shortcut)
        else:
            left_behind.append(
                LeftBehind(
                    kind=LeftBehindKind.SHORTCUT,
                    desktop=desktop.name,
                    detail=f"{app} {launch}",
                    reason=f"no app here offers {app}'s {launch}",
                )
            )
    carried = desktop.model_copy_update(
        to_update(desktop.field_ref().windows, tuple(windows)),
        to_update(desktop.field_ref().shortcuts, tuple(shortcuts)),
    )
    return carried, left_behind


def _layout_of_carried_windows(
    layout: DesktopLayout, window_ids: frozenset[WindowId]
) -> DesktopLayout:
    return layout.model_copy_update(
        to_update(
            layout.field_ref().placements,
            tuple(
                placement
                for placement in layout.placements
                if placement.window_id in window_ids
            ),
        )
    )


def _carried_arrangement(
    participant: ParticipantKey,
    clients: Sequence[ClientRecord],
    source: SourceDesktopState,
    desktops: Sequence[Desktop],
    created_agent_id_by_source_id: Mapping[str, str],
) -> CarriedArrangement:
    """One person's arrangement from all of their clients (newest-seen first): the desktop the newest was on, each
    desktop's most recently saved layout, and each independent window's path as the newest client to drive it left it.
    """
    client_ids = {client.id for client in clients}
    window_ids_by_desktop_id = {
        desktop.id: frozenset(window.id for window in desktop.windows)
        for desktop in desktops
    }
    independent = {
        window.id: window
        for desktop in desktops
        for window in desktop.windows
        if window.scope is LocationScope.INDEPENDENT
    }
    newest_layout_by_desktop_id: dict[DesktopId, DesktopLayout] = {}
    for stored in source.layouts:
        if (
            stored.client_id not in client_ids
            or stored.desktop_id not in window_ids_by_desktop_id
        ):
            continue
        kept = newest_layout_by_desktop_id.get(stored.desktop_id)
        if kept is None or _is_saved_later(stored.layout, kept):
            newest_layout_by_desktop_id[stored.desktop_id] = stored.layout
    window_paths: dict[WindowId, StoredWindowPath] = {}
    for client in reversed(clients):
        for window_id, stored_path in source.window_paths_by_client_id.get(
            client.id, {}
        ).items():
            window = independent.get(window_id)
            if window is None:
                continue
            remapped = (
                remap_chat_path(str(stored_path.path), created_agent_id_by_source_id)
                if window.app == CHAT_APP_NAME
                else str(stored_path.path)
            )
            if remapped is not None:
                window_paths[window_id] = stored_path.model_copy_update(
                    to_update(stored_path.field_ref().path, WindowPath(remapped))
                )
    newest_active = clients[0].active_desktop if clients else None
    return CarriedArrangement(
        participant=participant,
        active_desktop=newest_active
        if newest_active in window_ids_by_desktop_id
        else None,
        layout_by_desktop_id={
            desktop_id: _layout_of_carried_windows(
                layout, window_ids_by_desktop_id[desktop_id]
            )
            for desktop_id, layout in newest_layout_by_desktop_id.items()
        },
        window_path_by_window_id=window_paths,
    )


def _is_saved_later(layout: DesktopLayout, other: DesktopLayout) -> bool:
    """Whether ``layout`` was saved after ``other``; one never saved is older than any saved."""
    if layout.updated_at is None:
        return False
    return other.updated_at is None or layout.updated_at > other.updated_at


def _carried_visitors(
    users: Sequence[UserRecord], desktops: Sequence[Desktop]
) -> tuple[list[ImportedVisitor], list[LeftBehind]]:
    owner_by_desktop_id = {desktop.id: desktop.owner for desktop in desktops}
    visitors: list[ImportedVisitor] = []
    left_behind: list[LeftBehind] = []
    for user in users:
        if owner_by_desktop_id.get(user.desktop_id) != ParticipantKey(
            f"user:{user.user_id}"
        ):
            left_behind.append(
                LeftBehind(
                    kind=LeftBehindKind.VISITOR,
                    desktop=user.desktop_name,
                    detail=user.email or str(user.user_id),
                    reason="the desktop made for them is gone or no longer theirs; one is made anew when they arrive",
                )
            )
            continue
        visitors.append(
            ImportedVisitor(
                user_id=user.user_id,
                desktop_id=user.desktop_id,
                email=user.email,
                display_name=user.display_name,
                last_seen=user.last_seen,
            )
        )
    return visitors, left_behind


def _sorted_targets(targets: frozenset[ShortcutTarget]) -> tuple[ShortcutTarget, ...]:
    ordered: list[ShortcutTarget] = sorted(
        targets, key=lambda target: (str(target.app), str(target.launch))
    )
    return tuple(ordered)


def plan_desktop_import(
    source: SourceDesktopState,
    launch_ids_by_app: Mapping[str, frozenset[str]],
    created_agent_id_by_source_id: Mapping[str, str],
) -> DesktopImportPlan:
    """The import that brings ``source``'s desktops here.

    ``launch_ids_by_app`` is what this workspace registers (each app's launch path ids), and
    ``created_agent_id_by_source_id`` the recreated chats' ids by their source's. A window of an app not installed
    here, or of a chat that was not recreated, and a shortcut to a launch path no app here offers, are left behind
    and named; a terminal's window comes across at its session's name, which the terminal app starts afresh.
    """
    left_behind: list[LeftBehind] = []
    desktops: list[Desktop] = []
    for desktop in source.desktops:
        carried, dropped = _carried_desktop(
            desktop, launch_ids_by_app, created_agent_id_by_source_id
        )
        desktops.append(carried)
        left_behind.extend(dropped)

    clients_by_participant: dict[ParticipantKey, list[ClientRecord]] = {}
    for client in source.clients:
        participant = arrangement_participant_of_client(client)
        if participant is not None:
            clients_by_participant.setdefault(participant, []).append(client)
    arrangements = tuple(
        _carried_arrangement(
            participant, clients, source, desktops, created_agent_id_by_source_id
        )
        for participant, clients in clients_by_participant.items()
    )

    visitors, visitors_left_behind = _carried_visitors(source.users, desktops)
    left_behind.extend(visitors_left_behind)
    desktop_ids = {desktop.id for desktop in desktops}
    body = DesktopImportBody(
        desktops=tuple(desktops),
        default_theme=source.default_theme,
        theme_by_desktop_id={
            desktop_id: theme
            for desktop_id, theme in source.theme_by_desktop_id.items()
            if desktop_id in desktop_ids
        },
        offered_shortcut_targets=_sorted_targets(source.offered_targets)
        if source.offered_targets is not None
        else None,
        visitors=tuple(visitors),
        arrangements=arrangements,
    )
    return DesktopImportPlan(body=body, left_behind=tuple(left_behind))

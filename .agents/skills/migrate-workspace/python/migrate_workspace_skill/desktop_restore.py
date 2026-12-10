"""Bringing the source's desktops across: the import ``restore-desktops`` makes of them, and what it leaves behind.

The shell reads the source's staged state as an import (``export_desktops``); what is decided here is only what
belongs to a migration. A window or shortcut of an app not installed here does not come across, and a chat window
follows the chat recreated from the one it showed, or does not come across when that chat was not. Each is named,
with why, rather than silently left behind. The shell trims each person's arrangement to what the import holds.

It loads the shell and the chat app, which an entry point may not pay for at import
(``system/test_entry_point_import_cost.py``), so only ``restore-desktops`` imports it.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import auto

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.system_interface.shell.desktop_export import DesktopExport
from pydantic import Field
from workspace_layout.desktop_import import (
    CarriedArrangement,
    DesktopImportAnswer,
    DesktopImportBody,
)
from workspace_layout.primitives import WindowId, WindowPath
from workspace_layout.records import Desktop, StoredWindowPath, Window

from migrate_workspace_skill.chat_app_contract import (
    chat_id_named_by_window_path,
    is_chat_window_app,
    remap_chat_window_path,
)


class LeftBehindKind(LowerCaseStrEnum):
    """What of the source's desktops did not come across."""

    WINDOW = auto()
    SHORTCUT = auto()
    VISITOR = auto()
    THEME = auto()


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


def chat_ids_named_by(export: DesktopExport) -> frozenset[str]:
    """Every chat the source's chat windows show, in the windows themselves and in each person's own paths."""
    chat_windows = [
        window
        for desktop in export.body.desktops
        for window in desktop.windows
        if is_chat_window_app(str(window.app))
    ]
    chat_window_ids = {window.id for window in chat_windows}
    paths = [str(window.path) for window in chat_windows] + [
        str(stored.path)
        for arrangement in export.body.arrangements
        for window_id, stored in arrangement.window_path_by_window_id.items()
        if window_id in chat_window_ids
    ]
    named = (chat_id_named_by_window_path(path) for path in paths)
    return frozenset(chat_id for chat_id in named if chat_id is not None)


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
    if not is_chat_window_app(str(window.app)):
        return window
    remapped = remap_chat_window_path(str(window.path), created_agent_id_by_source_id)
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


def _arrangement_with_chats_followed(
    arrangement: CarriedArrangement,
    chat_window_ids: frozenset[WindowId],
    created_agent_id_by_source_id: Mapping[str, str],
) -> CarriedArrangement:
    """The arrangement with each of the person's own chat-window paths following the recreated chat; a path naming a
    chat that was not recreated is dropped, so that window opens at its own path."""
    paths: dict[WindowId, StoredWindowPath] = {}
    for window_id, stored in arrangement.window_path_by_window_id.items():
        if window_id not in chat_window_ids:
            paths[window_id] = stored
            continue
        remapped = remap_chat_window_path(
            str(stored.path), created_agent_id_by_source_id
        )
        if remapped is not None:
            paths[window_id] = stored.model_copy_update(
                to_update(stored.field_ref().path, WindowPath(remapped))
            )
    return arrangement.model_copy_update(
        to_update(arrangement.field_ref().window_path_by_window_id, paths)
    )


def plan_desktop_import(
    export: DesktopExport,
    launch_ids_by_app: Mapping[str, frozenset[str]],
    created_agent_id_by_source_id: Mapping[str, str],
) -> DesktopImportPlan:
    """The import that brings the source's exported desktops here.

    ``launch_ids_by_app`` is what this workspace registers (each app's launch path ids), and
    ``created_agent_id_by_source_id`` the recreated chats' ids by their source's. A terminal's window comes across at
    its session's name, which the terminal app starts afresh.
    """
    left_behind: list[LeftBehind] = []
    desktops: list[Desktop] = []
    for desktop in export.body.desktops:
        carried, dropped = _carried_desktop(
            desktop, launch_ids_by_app, created_agent_id_by_source_id
        )
        desktops.append(carried)
        left_behind.extend(dropped)
    chat_window_ids = frozenset(
        window.id
        for desktop in desktops
        for window in desktop.windows
        if is_chat_window_app(str(window.app))
    )
    arrangements = tuple(
        _arrangement_with_chats_followed(
            arrangement, chat_window_ids, created_agent_id_by_source_id
        )
        for arrangement in export.body.arrangements
    )
    left_behind.extend(
        LeftBehind(
            kind=LeftBehindKind.VISITOR,
            desktop="",
            detail=visitor.email or str(visitor.user_id),
            reason="the desktop made for them is gone or no longer theirs; one is made anew when they arrive",
        )
        for visitor in export.visitors_without_desktop
    )
    body = export.body.model_copy_update(
        to_update(export.body.field_ref().desktops, tuple(desktops)),
        to_update(export.body.field_ref().arrangements, arrangements),
    )
    return DesktopImportPlan(body=body, left_behind=tuple(left_behind))


def themes_left_behind(
    answer: DesktopImportAnswer, body: DesktopImportBody
) -> list[LeftBehind]:
    """The themes the import named that are not installed here, which the shell has each desktop wear the standard
    theme in place of."""
    name_by_desktop_id = {desktop.id: desktop.name for desktop in body.desktops}
    return [
        LeftBehind(
            kind=LeftBehindKind.THEME,
            desktop=name_by_desktop_id.get(theme.desktop_id, "")
            if theme.desktop_id is not None
            else "",
            detail=theme.theme
            if theme.desktop_id is not None
            else f"{theme.theme} (the workspace's default)",
            reason="that theme is not installed here, so the standard theme is worn instead",
        )
        for theme in answer.uninstalled_themes
    ]

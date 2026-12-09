"""What a desktop import must hold before the shell writes any of it (``workspace_layout.desktop_import``): every
reference inside it resolves, and every app and launch path it names is one this workspace registers."""

from collections import Counter
from collections.abc import Mapping
from collections.abc import Sequence

from app_manifest.manifest import LocationScope
from app_manifest.registry import RegistryRow
from workspace_layout.desktop_import import DesktopImportBody
from workspace_layout.desktop_import import ImportedVisitor
from workspace_layout.primitives import ParticipantKey
from workspace_themes.errors import InvalidThemeValueError
from workspace_themes.primitives import ThemeId

from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import effective_launch_paths


@pure
def _theme_problems(body: DesktopImportBody, desktop_ids: frozenset[str]) -> list[str]:
    problems: list[str] = []
    named_themes = [
        *([body.default_theme] if body.default_theme is not None else []),
        *body.theme_by_desktop_id.values(),
    ]
    for theme in named_themes:
        try:
            ThemeId(theme)
        except InvalidThemeValueError as e:
            problems.append(str(e))
    problems.extend(
        f"a theme is chosen for desktop {desktop_id!r}, which the import does not hold"
        for desktop_id in body.theme_by_desktop_id
        if desktop_id not in desktop_ids
    )
    return problems


@pure
def _registry_problems(body: DesktopImportBody, rows: Sequence[RegistryRow]) -> list[str]:
    launch_ids_by_app = {
        str(row.name): frozenset(str(launch_path.id) for launch_path in effective_launch_paths(row)) for row in rows
    }
    problems: list[str] = []
    for desktop in body.desktops:
        problems.extend(
            f"window {window.id} on desktop {desktop.id!r} shows {window.app!r}, which no app here registers"
            for window in desktop.windows
            if str(window.app) not in launch_ids_by_app
        )
        problems.extend(
            f"a shortcut on desktop {desktop.id!r} runs {shortcut.target.app}/{shortcut.target.launch}, which no app "
            "here declares"
            for shortcut in desktop.shortcuts
            if str(shortcut.target.launch) not in launch_ids_by_app.get(str(shortcut.target.app), frozenset())
        )
    return problems


@pure
def _arrangement_problems(body: DesktopImportBody, desktop_ids: frozenset[str]) -> list[str]:
    independent_window_ids = {
        window.id
        for desktop in body.desktops
        for window in desktop.windows
        if window.scope is LocationScope.INDEPENDENT
    }
    problems = [
        f"{participant} has more than one arrangement"
        for participant, count in Counter(arrangement.participant for arrangement in body.arrangements).items()
        if count > 1
    ]
    for arrangement in body.arrangements:
        if arrangement.active_desktop is not None and arrangement.active_desktop not in desktop_ids:
            problems.append(f"{arrangement.participant} was last on {arrangement.active_desktop!r}, not imported")
        problems.extend(
            f"{arrangement.participant} has a layout of {desktop_id!r}, not imported"
            for desktop_id in arrangement.layout_by_desktop_id
            if desktop_id not in desktop_ids
        )
        problems.extend(
            f"{arrangement.participant} has a path for {window_id}, which is no imported independent window"
            for window_id in arrangement.window_path_by_window_id
            if window_id not in independent_window_ids
        )
    return problems


@pure
def _visitor_problem(visitor: ImportedVisitor, owner_by_desktop_id: Mapping[str, ParticipantKey | None]) -> str | None:
    """What is wrong with a visitor's record: a desktop the import does not hold, or one it holds as someone else's."""
    if str(visitor.desktop_id) not in owner_by_desktop_id:
        return f"visitor {visitor.user_id}'s desktop {visitor.desktop_id!r} is not imported"
    if owner_by_desktop_id[str(visitor.desktop_id)] != ParticipantKey(f"user:{visitor.user_id}"):
        return f"visitor {visitor.user_id}'s desktop {visitor.desktop_id!r} is not owned by them"
    return None


@pure
def desktop_import_problems(body: DesktopImportBody, rows: Sequence[RegistryRow]) -> list[str]:
    """Everything wrong with ``body`` against the registry's ``rows``; empty when it can be written as it is."""
    desktop_ids = frozenset(str(desktop.id) for desktop in body.desktops)
    owner_by_desktop_id = {str(desktop.id): desktop.owner for desktop in body.desktops}
    problems = [
        f"desktop {desktop_id!r} appears more than once"
        for desktop_id, count in Counter(str(desktop.id) for desktop in body.desktops).items()
        if count > 1
    ]
    problems.extend(
        f"window {window_id} appears more than once"
        for window_id, count in Counter(window.id for desktop in body.desktops for window in desktop.windows).items()
        if count > 1
    )
    problems.extend(
        problem
        for problem in (_visitor_problem(visitor, owner_by_desktop_id) for visitor in body.visitors)
        if problem is not None
    )
    return [
        *problems,
        *_theme_problems(body, desktop_ids),
        *_registry_problems(body, rows),
        *_arrangement_problems(body, desktop_ids),
    ]

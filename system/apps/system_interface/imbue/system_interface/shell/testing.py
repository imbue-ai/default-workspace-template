"""Test helpers for the shell subpackage: registry rows and files, an inventory over them, desktop records, and
people's shortcuts."""

import json
import os
import queue
import shutil
import subprocess
import sys
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any
from typing import Final

from app_manifest.manifest import LocationScope
from app_manifest.manifest import ShortcutMode
from app_manifest.manifest import WindowSettings
from app_manifest.manifest import load_manifest
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.registry import RegistryRow
from app_manifest.registry import SHELL_APP_CONTRACT_PATH
from app_manifest.registry import read_registry
from flask import Flask
from flask import request
from loguru import logger
from workspace_layout.ops import ClientActivityReport
from workspace_layout.primitives import ClientActivityKind
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowState
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import GridCell
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import Window
from workspace_layout.records import WindowPlacement

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import RequestIdentity
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.server import create_application
from imbue.system_interface.shell.data_types import ClientStateReport
from imbue.system_interface.shell.data_types import DesktopsDocument
from imbue.system_interface.shell.desktop_document import DESKTOPS_FILE_VERSION
from imbue.system_interface.shell.desktop_document import cascade_frame
from imbue.system_interface.shell.desktop_document import default_shortcut_targets
from imbue.system_interface.shell.desktops import DESKTOPS_FILENAME
from imbue.system_interface.shell.inventory import AppInventory
from imbue.system_interface.shell.launches import LaunchPoster
from imbue.system_interface.shell.primitives import PageId
from imbue.system_interface.shell.shortcuts import DEFAULT_SHORTCUTS_OFFERED_FILENAME
from imbue.system_interface.shell.shortcuts import DEFAULT_SHORTCUTS_OFFERED_FILE_VERSION
from imbue.system_interface.shell.shortcuts import SHORTCUTS_FILENAME
from imbue.system_interface.shell.shortcuts import SHORTCUTS_FILE_VERSION
from imbue.system_interface.shell.state_files import write_json_atomic
from imbue.system_interface.shell.update_notice import LAST_GOOD_RECORD_REL
from imbue.system_interface.shell.update_notice import UPDATE_SELF_SCRIPT_REL
from imbue.system_interface.testing import build_test_state
from imbue.system_interface.testing import find_free_port
from imbue.system_interface.testing import is_server_answering
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

# The one clock the shell tests stamp records with.
TEST_NOW: Final[datetime] = datetime(2026, 9, 4, tzinfo=timezone.utc)
# The page the shell tests' ``client_state`` reports come from, unless a test names another.
TEST_PAGE_ID: Final[str] = "page-00000000000000ff"
# The URL of the supervised ``terminal`` row of ``write_two_app_registry``, which declares a launch path.
TEST_TERMINAL_URL: Final[str] = "http://localhost:7681"
# The URL of the ``files`` row of ``write_two_app_registry``, which declares none.
TEST_FILES_URL: Final[str] = "http://localhost:7000"
# Where the ``terminal`` row of ``write_two_app_registry`` asks to be told a window of its closed.
TEST_TERMINAL_WINDOW_CLOSED_PATH: Final[str] = "/api/window-closed"


def registry_row_toml(
    name: str,
    url: str,
    program: str | None = None,
    is_critical: bool = False,
    is_internal: bool = False,
    is_system: bool = False,
    # Each default shortcut as ``(launch, mode)``.
    default_shortcuts: Sequence[tuple[str, str]] = (),
    display_name: str | None = None,
    label: str = "",
    launcher_rank: int | None = None,
    # Each launch path as ``(id, label, path)``; ``launch_params`` names each one's param names by id,
    # ``launch_text_params`` the param of each that takes typed text, ``launch_draft_params`` the param of each
    # that takes drafted text, ``launch_mention_params`` the param of each that takes a mention of a person,
    # ``launch_app_params`` the ``(name, display_name)`` params of each that is about an app, ``launch_methods``
    # the method of each that is not a GET, and ``launch_presets`` the presets of each that declares any.
    launch_paths: Sequence[tuple[str, str, str]] = (),
    launch_params: Mapping[str, Sequence[str]] | None = None,
    launch_text_params: Mapping[str, str] | None = None,
    launch_draft_params: Mapping[str, str] | None = None,
    launch_mention_params: Mapping[str, str] | None = None,
    launch_app_params: Mapping[str, tuple[str, str]] | None = None,
    launch_methods: Mapping[str, str] | None = None,
    launch_presets: Mapping[str, Mapping[str, str]] | None = None,
    # The ``[pin]`` table as ``(path, style, scope, default_mode)``.
    pin: tuple[str, str, str, str] | None = None,
    window: WindowSettings | None = None,
    window_closed_path: str | None = None,
    suggestion_settings_path: str | None = None,
    cloud_connections_path: str | None = None,
    chat_message_path: str | None = None,
    first_run_provider_step_path: str | None = None,
    # The SVG markup the app registered as its icon; it may hold double quotes, and no single quote.
    icon: str | None = None,
    stop_when_no_windows: bool = False,
    uses_microphone: bool = False,
    seeds_shortcuts: bool = True,
    # Each message handler as ``(type, path)``.
    message_handlers: Sequence[tuple[str, str]] = (),
    # Each ``show`` message handler as ``(type, show, showing)``.
    shown_message_handlers: Sequence[tuple[str, str, Sequence[str]]] = (),
    # The types of the ``show`` message handlers that declare ``reload_when_raised``.
    reloaded_when_raised_types: Sequence[str] = (),
    theming_mode: str | None = None,
) -> str:
    """One ``[[apps]]`` row as ``forward_port.py`` writes it, with the manifest-derived keys the shell reads."""
    lines = [
        "[[apps]]",
        f'name = "{name}"',
        f'url = "{url}"',
        f'label = "{label}"',
        f'display_name = "{display_name if display_name is not None else name.capitalize()}"',
        f"critical = {'true' if is_critical else 'false'}",
        f"internal = {'true' if is_internal else 'false'}",
        f"system = {'true' if is_system else 'false'}",
        f"stop_when_no_windows = {'true' if stop_when_no_windows else 'false'}",
        f"uses_microphone = {'true' if uses_microphone else 'false'}",
    ]
    if not seeds_shortcuts:
        lines.append("seeds_shortcuts = false")
    if program is not None:
        lines.append(f'program = "{program}"')
    if launcher_rank is not None:
        lines.append(f"launcher_rank = {launcher_rank}")
    if default_shortcuts:
        shortcuts = ", ".join(f'{{ launch = "{launch}", mode = "{mode}" }}' for launch, mode in default_shortcuts)
        lines.append(f"default_shortcuts = [{shortcuts}]")
    if pin is not None:
        path, style, scope, default_mode = pin
        lines.append(
            f'pin = {{ path = "{path}", style = "{style}", scope = "{scope}", default_mode = "{default_mode}" }}'
        )
    if window is not None:
        settings = ", ".join(
            f"{key} = {json.dumps(value)}" for key, value in window.model_dump(mode="json", exclude_none=True).items()
        )
        lines.append(f"window = {{ {settings} }}")
    if window_closed_path is not None:
        lines.append(f'window_closed_path = "{window_closed_path}"')
    if suggestion_settings_path is not None:
        lines.append(f'suggestion_settings_path = "{suggestion_settings_path}"')
    if cloud_connections_path is not None:
        lines.append(f'cloud_connections_path = "{cloud_connections_path}"')
    if chat_message_path is not None:
        lines.append(f'chat_message_path = "{chat_message_path}"')
    if first_run_provider_step_path is not None:
        lines.append(f'first_run_provider_step_path = "{first_run_provider_step_path}"')
    if icon is not None:
        lines.append(f"icon = '{icon}'")
    if theming_mode is not None:
        lines.append(f'theming_mode = "{theming_mode}"')
    if message_handlers or shown_message_handlers:
        handlers = [f'{{ type = "{kind}", path = "{path}" }}' for kind, path in message_handlers]
        for kind, show, showing in shown_message_handlers:
            pages = ", ".join(f'"{page}"' for page in showing)
            reload = ", reload_when_raised = true" if kind in reloaded_when_raised_types else ""
            handlers.append(f'{{ type = "{kind}", show = "{show}", showing = [{pages}]{reload} }}')
        lines.append(f"message_handlers = [{', '.join(handlers)}]")
    for launch_id, launch_label, launch_path in launch_paths:
        lines.append("[[apps.launch_paths]]")
        lines.append(f'id = "{launch_id}"')
        lines.append(f'label = "{launch_label}"')
        lines.append(f'path = "{launch_path}"')
        params = (launch_params or {}).get(launch_id, ())
        if params:
            lines.append("params = [" + ", ".join(f'"{param}"' for param in params) + "]")
        text_param = (launch_text_params or {}).get(launch_id)
        if text_param is not None:
            lines.append(f'text_param = "{text_param}"')
        draft_param = (launch_draft_params or {}).get(launch_id)
        if draft_param is not None:
            lines.append(f'draft_param = "{draft_param}"')
        mention_param = (launch_mention_params or {}).get(launch_id)
        if mention_param is not None:
            lines.append(f'mention_param = "{mention_param}"')
        app_params = (launch_app_params or {}).get(launch_id)
        if app_params is not None:
            lines.append(f'app_params = {{ name = "{app_params[0]}", display_name = "{app_params[1]}" }}')
        method = (launch_methods or {}).get(launch_id)
        if method is not None:
            lines.append(f'method = "{method}"')
        presets = (launch_presets or {}).get(launch_id)
        if presets:
            lines.append("presets = {" + ", ".join(f'{name} = "{value}"' for name, value in presets.items()) + "}")
    return "\n".join(lines) + "\n"


def write_registry(path: Path, *rows: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(rows))
    return path


def write_two_app_registry(tmp_path: Path, *extra_rows: str) -> Path:
    """``apps.toml`` under ``tmp_path`` with a supervised ``terminal`` row declaring a ``new`` launch path, a
    ``files`` row declaring none, and ``extra_rows``."""
    return write_registry(
        tmp_path / "apps.toml",
        registry_row_toml(
            "terminal",
            TEST_TERMINAL_URL,
            program="terminal",
            default_shortcuts=[("new", "new")],
            launch_paths=[("new", "New terminal", "/new")],
            launch_params={"new": ["workdir"]},
            window_closed_path=TEST_TERMINAL_WINDOW_CLOSED_PATH,
        ),
        registry_row_toml("files", TEST_FILES_URL, program="files", default_shortcuts=[("open", "focus")]),
        *extra_rows,
    )


# The apps the built-in rows seed the standard set of shortcuts with, in launcher order: without the chat, and with it.
BUILTIN_SHORTCUT_APPS_BEFORE_CHAT: Final[tuple[str, ...]] = ("getting-started", "files", "browser", "terminal")
BUILTIN_SHORTCUT_APPS_WITH_CHAT: Final[tuple[str, ...]] = ("chat", *BUILTIN_SHORTCUT_APPS_BEFORE_CHAT)


def builtin_rows_toml_before_chat() -> tuple[str, ...]:
    """The rows of the built-in apps that register before the chat, shaped as their manifests make them: the shell
    (internal), Getting Started, Files, the browser, and the terminal."""
    return (
        registry_row_toml("system_interface", "http://localhost:8000", is_internal=True, is_critical=True),
        registry_row_toml(
            "getting-started",
            "http://localhost:7400",
            is_system=True,
            display_name="Getting Started",
            launcher_rank=15,
            default_shortcuts=[("open", "focus")],
        ),
        registry_row_toml(
            "files",
            TEST_FILES_URL,
            display_name="Files",
            launcher_rank=20,
            default_shortcuts=[("new", "new")],
            launch_paths=[("new", "Files", "/home/user/workspace/")],
        ),
        registry_row_toml(
            "browser",
            "http://localhost:7500",
            is_system=True,
            launcher_rank=30,
            default_shortcuts=[("new", "focus")],
            launch_paths=[("new", "Browser", "/new")],
            launch_methods={"new": "POST"},
        ),
        registry_row_toml(
            "terminal",
            TEST_TERMINAL_URL,
            is_critical=True,
            is_system=True,
            launcher_rank=40,
            default_shortcuts=[("new", "new")],
            launch_paths=[("new", "Terminal", "/new")],
            launch_methods={"new": "POST"},
        ),
    )


def builtin_chat_row_toml() -> str:
    """The chat's row, shaped as its manifest makes it: ranked first, its default shortcut the chat list, pinned."""
    return registry_row_toml(
        "chat",
        "http://localhost:7800",
        is_critical=True,
        is_system=True,
        launcher_rank=10,
        default_shortcuts=[("root", "focus")],
        launch_paths=[("root", "Chat", "/"), ("new", "New Chat", "/api/chats/intake")],
        launch_methods={"new": "POST"},
        pin=("/", "avatar", "independent", "floating"),
        suggestion_settings_path="/api/settings/suggestions",
        cloud_connections_path="/api/cloud-connections",
    )


def builtin_registry_rows(directory: Path) -> tuple[list[RegistryRow], list[RegistryRow]]:
    """The built-in apps' rows, read from registries written under ``directory``: without the chat, and with it
    registered last."""
    before_chat = read_registry(write_registry(directory / "before_chat.toml", *builtin_rows_toml_before_chat()))
    with_chat = read_registry(
        write_registry(directory / "with_chat.toml", *builtin_rows_toml_before_chat(), builtin_chat_row_toml())
    )
    return before_chat, with_chat


def screen_row_toml(default_shortcuts: Sequence[tuple[str, str]]) -> str:
    """The Screen's row with its two launch paths (``screen`` at ``/`` and the POST ``browser``) and the given default
    shortcuts, each ``(launch, mode)``."""
    return registry_row_toml(
        "screen",
        "http://localhost:7600",
        program="screen",
        launcher_rank=30,
        default_shortcuts=default_shortcuts,
        launch_paths=[("screen", "Screen", "/"), ("browser", "Browser", "/launch/browser")],
        launch_methods={"browser": "POST"},
    )


def shortcut_at(
    app: str, launch: str, column: int, row: int, mode: ShortcutMode = ShortcutMode.FOCUS
) -> DesktopShortcut:
    return DesktopShortcut(
        target=ShortcutTarget(app=AppName(app), launch=LaunchPathId(launch)),
        mode=mode,
        cell=GridCell(column=column, row=row),
    )


def shortcut_apps_of(shortcuts: Sequence[DesktopShortcut]) -> tuple[str, ...]:
    return tuple(str(shortcut.target.app) for shortcut in shortcuts)


def targets_and_cells(shortcuts: Sequence[DesktopShortcut]) -> list[tuple[str, str, int, int]]:
    return [
        (str(shortcut.target.app), str(shortcut.target.launch), shortcut.cell.column, shortcut.cell.row)
        for shortcut in shortcuts
    ]


def write_desktops_file(state_directory: Path, *desktops: Desktop) -> None:
    """``desktops.json`` holding ``desktops`` and nothing of a shell from before per-person shortcuts: no desktop
    carries a list of its own."""
    write_json_atomic(
        state_directory / DESKTOPS_FILENAME,
        DesktopsDocument(version=DESKTOPS_FILE_VERSION, desktops=desktops).model_dump(mode="json"),
    )


def write_desktops_file_from_before_per_person_shortcuts(
    state_directory: Path, *desktops_and_shortcuts: tuple[Desktop, Sequence[DesktopShortcut]]
) -> None:
    """``desktops.json`` as a shell from before per-person shortcuts wrote it: each desktop with a list of its own."""
    document = DesktopsDocument(
        version=DESKTOPS_FILE_VERSION, desktops=tuple(desktop for desktop, _ in desktops_and_shortcuts)
    ).model_dump(mode="json")
    for stored, (_, shortcuts) in zip(document["desktops"], desktops_and_shortcuts, strict=True):
        stored["shortcuts"] = [shortcut.model_dump(mode="json") for shortcut in shortcuts]
    write_json_atomic(state_directory / DESKTOPS_FILENAME, document)


def write_shortcuts_file(state_directory: Path, lists: Mapping[str, Sequence[DesktopShortcut]]) -> None:
    """``shortcuts.json`` holding each person's list, by person key."""
    write_json_atomic(
        state_directory / SHORTCUTS_FILENAME,
        {
            "version": SHORTCUTS_FILE_VERSION,
            "people": {
                person: [shortcut.model_dump(mode="json") for shortcut in shortcuts]
                for person, shortcuts in lists.items()
            },
        },
    )


def read_shortcuts_file(state_directory: Path) -> dict[str, tuple[DesktopShortcut, ...]]:
    """Each person's list as ``shortcuts.json`` holds it, by person key, after checking it is the current version
    and holds nothing else."""
    raw = json.loads((state_directory / SHORTCUTS_FILENAME).read_text())
    assert set(raw) == {"version", "people"} and raw["version"] == SHORTCUTS_FILE_VERSION
    return {
        person: tuple(DesktopShortcut.model_validate(shortcut) for shortcut in shortcuts)
        for person, shortcuts in raw["people"].items()
    }


def user_key(user_id: str) -> ParticipantKey:
    """The key a signed-in visitor's desktops and shortcuts are kept under."""
    return ParticipantKey(f"user:{user_id}")


def read_default_shortcuts_offered(state_directory: Path) -> dict[str, Any]:
    return json.loads((state_directory / DEFAULT_SHORTCUTS_OFFERED_FILENAME).read_text())


def offered_targets_recorded(state_directory: Path) -> list[tuple[str, str]]:
    """The ``(app, launch)`` of every target ``default_shortcuts_offered.json`` records, in its order, after checking
    it is the current version."""
    record = read_default_shortcuts_offered(state_directory)
    assert record["version"] == DEFAULT_SHORTCUTS_OFFERED_FILE_VERSION
    return [(target["app"], target["launch"]) for target in record["targets"]]


def default_target_pairs(rows: Sequence[RegistryRow]) -> list[tuple[str, str]]:
    """The ``(app, launch)`` of every default shortcut ``rows`` seed the standard set with, sorted as the record keeps
    them."""
    return sorted((str(target.app), str(target.launch)) for target in default_shortcut_targets(rows))


# The ``desktops.json`` a released shell reads: its version, and its keys at the top and per desktop. A shell from
# before per-person shortcuts refuses a desktop without ``shortcuts`` and one with a key it does not know.
_RELEASED_DESKTOPS_FILE_VERSION: Final[int] = 1
_RELEASED_DESKTOPS_FILE_KEYS: Final[frozenset[str]] = frozenset({"version", "desktops"})
_RELEASED_DESKTOP_KEYS: Final[frozenset[str]] = frozenset(
    {"id", "name", "color", "glyph", "wallpaper", "shortcuts", "windows", "owner"}
)


def _desktops_file_in_its_released_shape(state_directory: Path) -> dict[str, Any]:
    """The raw ``desktops.json``, after checking it is the version and has exactly the keys a released shell reads,
    each desktop's ``shortcuts`` a list of shortcuts."""
    raw = json.loads((state_directory / DESKTOPS_FILENAME).read_text())
    assert set(raw) == _RELEASED_DESKTOPS_FILE_KEYS and raw["version"] == _RELEASED_DESKTOPS_FILE_VERSION
    for desktop in raw["desktops"]:
        assert set(desktop) == _RELEASED_DESKTOP_KEYS
        assert isinstance(desktop["shortcuts"], list)
        for shortcut in desktop["shortcuts"]:
            DesktopShortcut.model_validate(shortcut)
    return raw


def read_desktops_file_in_its_released_shape(state_directory: Path) -> tuple[Desktop, ...]:
    """The desktops ``desktops.json`` holds, after checking a released shell reads the file (its version, exactly its
    keys, and a list of shortcuts on every desktop). The desktops are answered as this shell reads them: without the
    lists, which are a person's now."""
    raw = _desktops_file_in_its_released_shape(state_directory)
    without_lists = [
        {key: value for key, value in desktop.items() if key != "shortcuts"} for desktop in raw["desktops"]
    ]
    return DesktopsDocument.model_validate({**raw, "desktops": without_lists}).desktops


def shortcuts_kept_in_desktops_file(state_directory: Path) -> dict[str, tuple[DesktopShortcut, ...]]:
    """The list ``desktops.json`` keeps on each desktop for a shell from before per-person shortcuts, by desktop id,
    after checking that shell reads the file."""
    raw = _desktops_file_in_its_released_shape(state_directory)
    return {
        desktop["id"]: tuple(DesktopShortcut.model_validate(shortcut) for shortcut in desktop["shortcuts"])
        for desktop in raw["desktops"]
    }


def shell_application(
    tmp_path: Path,
    inventory: AppInventory,
    broadcaster: WebSocketBroadcaster,
    is_preview: bool = False,
    wallpaper_files_directory: Path | None = None,
    launch_poster: LaunchPoster | None = None,
) -> Flask:
    """The shell app over ``inventory``, its state under ``tmp_path/state`` and the update notice's workspace at
    ``tmp_path/repo``, sharing the inventory's broadcaster as in production.

    Its bundle directory is ``tmp_path / "static"``, empty until a test fills it, so no route answer depends
    on whether the frontend has been built in the checkout. ``wallpaper_files_directory`` is where the
    workspace's own wallpapers are read from, absolute by default; a relative one names a place under
    ``tmp_path/repo``, as the shipped default names one under the workspace root.
    """
    state = build_test_state(
        broadcaster=broadcaster,
        shell_state_directory=tmp_path / "state",
        inventory=inventory,
        is_preview=is_preview,
        repo_root=tmp_path / "repo",
        static_directory=tmp_path / "static",
        wallpaper_files_directory=wallpaper_files_directory,
        launch_poster=launch_poster,
    )
    return create_application(state)


class FakeLivenessProber:
    """Answers the liveness sweep from a table; every app not in it counts as running."""

    def __init__(self) -> None:
        self.is_running_by_name: dict[str, bool] = {}
        self.call_count = 0

    def __call__(self, rows: Sequence[tuple[str, str, str]]) -> dict[str, bool]:
        self.call_count += 1
        return {name: self.is_running_by_name.get(name, True) for name, _program, _url in rows}


def build_inventory(
    registry_path: Path,
    broadcaster: WebSocketBroadcaster,
    prober: Callable[[Sequence[tuple[str, str, str]]], dict[str, bool]] | None = None,
    share_domain_path: Path | None = None,
    theming_off: Callable[[], frozenset[AppName]] | None = None,
) -> AppInventory:
    """An inventory that has read the registry and probed liveness once, with no watcher or sweep running."""
    inventory = AppInventory(
        registry_path=registry_path,
        broadcaster=broadcaster,
        liveness_prober=prober if prober is not None else FakeLivenessProber(),
        share_domain_path=share_domain_path,
        theming_off=theming_off if theming_off is not None else frozenset,
    )
    inventory.reload_registry()
    inventory.refresh_liveness()
    return inventory


def recording_app(received: list[dict[str, Any]]) -> Flask:
    """An app that appends every JSON body posted to ``/api/window-closed`` to ``received`` and answers 204."""
    app = Flask("recording")

    def take() -> tuple[str, int]:
        received.append(request.get_json(force=True))
        return "", 204

    app.add_url_rule(TEST_TERMINAL_WINDOW_CLOSED_PATH, view_func=take, methods=["POST"], endpoint="take")
    return app


def message_handling_app(received: list[dict[str, Any]], path: str, status: int) -> Flask:
    """An app that appends every JSON body posted to ``path`` to ``received`` and answers ``status``."""
    app = Flask("message-handling")

    def take() -> tuple[str, int]:
        received.append(request.get_json(force=True))
        return "{}", status

    app.add_url_rule(path, view_func=take, methods=["POST"], endpoint="take")
    return app


def suggestion_settings_app(settings: dict[str, Any], received: list[dict[str, Any]], path: str) -> Flask:
    """An app that holds ``settings``, the workspace's suggestion switches among them, as the app that declares a
    ``suggestion_settings_path`` does: ``GET path`` answers them, and ``PUT path`` sets the ones its body names,
    appends the body to ``received``, and answers them."""
    app = Flask("suggestion-settings")

    def read() -> tuple[dict[str, Any], int]:
        return {"settings": dict(settings)}, 200

    def change() -> tuple[dict[str, Any], int]:
        body = request.get_json(force=True)
        received.append(body)
        settings.update(body)
        return {"settings": dict(settings)}, 200

    app.add_url_rule(path, view_func=read, methods=["GET"], endpoint="read")
    app.add_url_rule(path, view_func=change, methods=["PUT"], endpoint="change")
    return app


def cloud_connections_app(setting: dict[str, Any], received: list[dict[str, Any]], path: str) -> Flask:
    """An app that holds whether the workspace's agents load their accounts' cloud connections, as the app that
    declares a ``cloud_connections_path`` does: ``GET path`` answers ``setting``, and ``PUT path`` sets
    ``is_enabled`` from its body, appends the body to ``received``, and answers the setting."""
    app = Flask("cloud-connections")

    def read() -> tuple[dict[str, Any], int]:
        return dict(setting), 200

    def change() -> tuple[dict[str, Any], int]:
        body = request.get_json(force=True)
        received.append(body)
        setting["is_enabled"] = body["is_enabled"]
        return dict(setting), 200

    app.add_url_rule(path, view_func=read, methods=["GET"], endpoint="read")
    app.add_url_rule(path, view_func=change, methods=["PUT"], endpoint="change")
    return app


def first_run_provider_step_app(answer: Any, asked: list[str], path: str, status: int = 200) -> Flask:
    """An app that answers whether the first run's provider page is still owed, as the app that declares a
    ``first_run_provider_step_path`` does: ``GET path`` appends the path to ``asked`` and answers ``answer`` as JSON
    under ``status``."""
    app = Flask("first-run-provider-step")

    def read() -> tuple[str, int, dict[str, str]]:
        asked.append(path)
        return json.dumps(answer), status, {"Content-Type": "application/json"}

    app.add_url_rule(path, view_func=read, methods=["GET"], endpoint="read")
    return app


def identity_headers(identity: RequestIdentity) -> dict[str, str]:
    """The ``X-Imbue-Identity`` header a share gateway stamps on a request, as a test client sends it."""
    return {IDENTITY_HEADER: identity.model_dump_json()}


def drain_messages(client_queue: "queue.Queue[str | None]") -> list[dict[str, Any]]:
    """Every message a registered fake client has been sent so far, parsed."""
    messages: list[dict[str, Any]] = []
    while not client_queue.empty():
        raw = client_queue.get_nowait()
        if raw is not None:
            messages.append(json.loads(raw))
    return messages


def window_record(
    window_id: WindowId,
    app: str,
    path: str,
    is_pinned: bool = False,
    scope: LocationScope = LocationScope.LINKED,
    title: str = "",
) -> Window:
    """A window record with a fixed opening time and an empty title."""
    return Window(
        id=window_id,
        app=AppName(app),
        path=WindowPath(path),
        title=WindowTitle(title),
        opened_at=TEST_NOW,
        is_pinned=is_pinned,
        scope=scope,
    )


def placement_record(
    window_id: WindowId,
    is_minimized: bool = False,
    state: WindowState = WindowState.NORMAL,
    is_detached: bool = False,
) -> WindowPlacement:
    """A placement at the first cascade frame; shown, normal, and on the desktop unless told otherwise."""
    return WindowPlacement(
        window_id=window_id, frame=cascade_frame(0), state=state, is_minimized=is_minimized, is_detached=is_detached
    )


def desktop_with_windows(*windows: Window) -> Desktop:
    """The ``home`` desktop holding ``windows``."""
    return Desktop(
        id=DesktopId("home"),
        name="Home",
        color="#2f6b4f",
        glyph=0,
        wallpaper=None,
        windows=windows,
    )


# The update notice

# Where the stub update-self script records each call it took.
STUB_UPDATE_SELF_CALLS_REL: Final[str] = "data/.state/update-apply/stub-calls.jsonl"

# A stand-in for ``update_self.py`` that records its argv, working directory, and session id, closes
# the record on ``confirm-last`` and writes the first progress on ``rollback-last`` the way the real
# script does (then holds for a moment, as a real rollback would), and exits as told. Written under
# the test's workspace root so the shell finds it where it finds the real one.
_STUB_UPDATE_SELF_SCRIPT = """\
import json
import os
import sys
import threading
from pathlib import Path

root = Path(__file__).resolve().parents[4]
record = root / "data/.state/update-apply/last-good.json"
with (root / "{calls_rel}").open("a") as calls:
    calls.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "sid": os.getsid(0)}}) + "\\n")
if {exit_code} != 0:
    sys.exit("the stub was told to fail")
if sys.argv[1:] == ["confirm-last"]:
    record.unlink(missing_ok=True)
if sys.argv[1:] == ["rollback-last"]:
    current = json.loads(record.read_text())
    current["progress"] = "Reverting the update"
    scratch = record.with_name(record.name + ".tmp")
    scratch.write_text(json.dumps(current))
    os.replace(scratch, record)
    threading.Event().wait({rollback_hold_seconds})
sys.exit(0)
"""


def write_rollback_point(
    repo_root: Path,
    *,
    apps: Sequence[str] = ("terminal",),
    programs: Sequence[str] | None = None,
    needs_system_services_restart: bool = False,
    progress: str | None = None,
    outcome: str | None = None,
    applied_at: float = 1_780_000_000.0,
) -> Path:
    """The record an apply run with ``--keep-rollback-point`` leaves, in the apply's own shape (its extra
    fields included), under ``repo_root``; ``applied_at`` is when the apply ran, in epoch seconds."""
    path = repo_root / LAST_GOOD_RECORD_REL
    write_json_atomic(
        path,
        {
            "merge_sha": "abc1234abc1234abc1234abc1234abc1234abc12",
            "rollback_to": "def5678def5678def5678def5678def5678def56",
            "applied_at": applied_at,
            "driven_by": "mngr/update-widgets",
            "snapshots": [
                {"name": "bundle", "source": "system/x", "copy": "data/.state/update-apply/snapshots/bundle"}
            ],
            "programs": list(programs) if programs is not None else list(apps),
            "apps": list(apps),
            "needs_system_services_restart": needs_system_services_restart,
            "progress": progress,
            "outcome": outcome,
        },
    )
    return path


def write_stub_update_self_script(repo_root: Path, exit_code: int = 0, rollback_hold_seconds: float = 0.0) -> Path:
    path = repo_root / UPDATE_SELF_SCRIPT_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        _STUB_UPDATE_SELF_SCRIPT.format(
            calls_rel=STUB_UPDATE_SELF_CALLS_REL, exit_code=exit_code, rollback_hold_seconds=rollback_hold_seconds
        )
    )
    return path


def read_stub_update_self_calls(repo_root: Path) -> list[dict[str, Any]]:
    path = repo_root / STUB_UPDATE_SELF_CALLS_REL
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


# Files (``system/apps/files``): its server, serving the Files frontend's build.
FILES_APP_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[4] / "files"
_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[6]
# The workspace's own path, where Files' "not found" page imports the shell's app contract module from: Files serves
# the filesystem root, so the module's path there is its URL.
_WORKSPACE_ROOT: Final[PurePosixPath] = PurePosixPath("/home/user/workspace")


@contextmanager
def running_files(root: Path) -> Generator[str, None, None]:
    """Run Files over ``root`` as it runs over ``/``, unregistered and with no gateway, with the shell's built app
    contract module at its workspace path under ``root``; yields its loopback URL."""
    served_contract = root / _WORKSPACE_ROOT.relative_to("/") / SHELL_APP_CONTRACT_PATH
    served_contract.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_REPO_ROOT / SHELL_APP_CONTRACT_PATH, served_contract)
    port = find_free_port()
    url = f"http://127.0.0.1:{port}"
    command = [sys.executable, "-m", "files_app.main", "--port", str(port), "--no-register"]
    command += ["--static-dir", str(FILES_APP_DIRECTORY / "static"), "--root", str(root)]
    environment = {key: value for key, value in os.environ.items() if not key.startswith("LATCHKEY_")}
    process = subprocess.Popen(command, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(
            lambda: is_server_answering(url),
            timeout=10.0,
            poll_interval=0.1,
            error_message=f"Files did not come up at {url}",
        )
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            logger.warning("Files at {} did not stop on SIGTERM; killing it", url)
            process.kill()
            process.wait(timeout=5.0)


def files_registry_row(url: str) -> str:
    """Files' registry row at ``url``, with the message handlers its own manifest declares."""
    manifest = load_manifest(FILES_APP_DIRECTORY / "app.toml")
    return registry_row_toml(
        str(manifest.name),
        url,
        display_name=str(manifest.display_name),
        launch_paths=(("new", "Files", "/"),),
        message_handlers=[
            (str(handler.type), str(handler.path)) for handler in manifest.message_handlers if handler.path is not None
        ],
        shown_message_handlers=[
            (str(handler.type), str(handler.show), [str(page) for page in handler.showing])
            for handler in manifest.message_handlers
            if handler.show is not None
        ],
        reloaded_when_raised_types=[
            str(handler.type) for handler in manifest.message_handlers if handler.reload_when_raised
        ],
    )


def message_report(
    client_id: str, desktop_id: str, app: str, key: str, text: str, is_owner: bool | None = None
) -> ClientActivityReport:
    """A client-activity report of a message a client sent to an app's page, saying whether its sender is the
    owner only when ``is_owner`` is given."""
    return ClientActivityReport(
        client_id=ClientId(client_id),
        desktop_id=DesktopId(desktop_id),
        kind=ClientActivityKind.MESSAGE,
        app=app,
        key=key,
        text=text,
        is_owner=is_owner,
    )


def client_report(
    client_id: str, desktop_id: str, revision: int = 0, page_id: str = TEST_PAGE_ID
) -> ClientStateReport:
    """A window's ``client_state`` report moving ``client_id`` onto ``desktop_id``, made at ``revision``."""
    return ClientStateReport(
        client_id=ClientId(client_id), active_desktop=DesktopId(desktop_id), page_id=PageId(page_id), revision=revision
    )

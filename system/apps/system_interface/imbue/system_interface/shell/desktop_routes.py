"""The desktop's routes (desktop-interface contracts.md sections 5 and 8): desktops, windows, placements, wallpapers,
and the verbs of the op route."""

from collections.abc import Callable
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import Any
from typing import Literal
from typing import assert_never

from app_manifest.manifest import ShortcutMode
from app_manifest.manifest import describe_validation_error
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from flask import Flask
from flask import request
from flask import send_file
from flask.typing import ResponseReturnValue
from loguru import logger
from pydantic import Field
from pydantic import ValidationError
from workspace_layout.answers import ContextAnswer
from workspace_layout.answers import DesktopOpAnswer
from workspace_layout.answers import DesktopsListing
from workspace_layout.answers import InventoryClient
from workspace_layout.answers import InventoryDocument
from workspace_layout.answers import InventoryOpAnswer
from workspace_layout.answers import LayoutOpMessage
from workspace_layout.answers import LayoutOpMessageArgs
from workspace_layout.answers import OpenAnswer
from workspace_layout.answers import PersonShortcuts
from workspace_layout.answers import PoppedOutWindow
from workspace_layout.answers import ShortcutsOpAnswer
from workspace_layout.answers import ShowAnswer
from workspace_layout.answers import TransientOpAnswer
from workspace_layout.ops import ContextBody
from workspace_layout.ops import InventoryBody
from workspace_layout.ops import LoadBody
from workspace_layout.ops import NavigateArgs
from workspace_layout.ops import NavigateBody
from workspace_layout.ops import OpBody
from workspace_layout.ops import OpRequester
from workspace_layout.ops import OpTarget
from workspace_layout.ops import OpenArgs
from workspace_layout.ops import OpenBody
from workspace_layout.ops import PlaceArgs
from workspace_layout.ops import PlaceBody
from workspace_layout.ops import RefreshAppBody
from workspace_layout.ops import RefreshWindowArgs
from workspace_layout.ops import RefreshWindowBody
from workspace_layout.ops import ReloadSystemInterfaceBody
from workspace_layout.ops import ShortcutMoveBody
from workspace_layout.ops import ShortcutRemoveBody
from workspace_layout.ops import ShortcutSetBody
from workspace_layout.ops import ShortcutsBody
from workspace_layout.ops import ShowArgs
from workspace_layout.ops import ShowBody
from workspace_layout.ops import WallpaperBody
from workspace_layout.ops import WindowArgs
from workspace_layout.ops import WindowOp
from workspace_layout.ops import WindowOpBody
from workspace_layout.ops import parse_window_reference
from workspace_layout.ops import requester_spelling
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import IfPresent
from workspace_layout.primitives import LayoutOp
from workspace_layout.primitives import ShowOutcome
from workspace_layout.primitives import SpecialWindow
from workspace_layout.primitives import WallpaperKind
from workspace_layout.primitives import WallpaperName
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPage
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowState
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import DesktopLayoutView
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import Frame
from workspace_layout.records import GridCell
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import Viewport
from workspace_layout.records import Wallpaper
from workspace_layout.records import Window
from workspace_layout.shell_url import DESKTOPS_ROUTE
from workspace_layout.shell_url import OWN_SHORTCUTS_ROUTE

from imbue.app_sdk.errors import InvalidRequestBodyError
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure
from imbue.system_interface.app_context import get_state
from imbue.system_interface.presence import utc_now
from imbue.system_interface.shell.api_models import BrowserClientResponse
from imbue.system_interface.shell.api_models import ClientArrivalResponse
from imbue.system_interface.shell.api_models import DesktopDeletedResponse
from imbue.system_interface.shell.api_models import LaunchResponse
from imbue.system_interface.shell.api_models import OwnerLayoutView
from imbue.system_interface.shell.api_models import PlacementsSavedResponse
from imbue.system_interface.shell.api_models import WindowOpenedResponse
from imbue.system_interface.shell.client_activity import summarize_client_activity
from imbue.system_interface.shell.clients import client_id_of_browser
from imbue.system_interface.shell.clients import client_view
from imbue.system_interface.shell.data_types import BrowserArrivalOutcome
from imbue.system_interface.shell.data_types import LaunchRequest
from imbue.system_interface.shell.data_types import PageShowRequest
from imbue.system_interface.shell.data_types import PlacementsSaveRequest
from imbue.system_interface.shell.data_types import WindowCloseRequest
from imbue.system_interface.shell.data_types import WindowLocationReport
from imbue.system_interface.shell.data_types import WindowOpenRequest
from imbue.system_interface.shell.data_types import desktop_layout_view
from imbue.system_interface.shell.data_types import effective_launch_paths
from imbue.system_interface.shell.desktop_document import backdrop_frame_of
from imbue.system_interface.shell.desktop_document import default_launch_path_id
from imbue.system_interface.shell.desktop_document import effective_placements
from imbue.system_interface.shell.desktop_document import find_window_at
from imbue.system_interface.shell.desktop_document import frame_for_state
from imbue.system_interface.shell.desktop_document import most_recently_focused_window_of_app
from imbue.system_interface.shell.desktop_document import next_shortcut_cell
from imbue.system_interface.shell.desktop_document import paired_frames
from imbue.system_interface.shell.desktop_document import path_carries_marker
from imbue.system_interface.shell.desktop_document import placement_of
from imbue.system_interface.shell.desktop_document import require_window
from imbue.system_interface.shell.desktop_document import with_shortcut
from imbue.system_interface.shell.desktop_document import with_shortcut_moved
from imbue.system_interface.shell.desktop_document import with_window_frame
from imbue.system_interface.shell.desktop_document import with_window_minimized
from imbue.system_interface.shell.desktop_document import with_window_minimized_on_desktop
from imbue.system_interface.shell.desktop_document import with_window_raised
from imbue.system_interface.shell.desktop_document import with_window_restored
from imbue.system_interface.shell.desktop_document import with_window_state
from imbue.system_interface.shell.desktop_document import without_shortcut
from imbue.system_interface.shell.desktops import find_desktop_by_name_or_id
from imbue.system_interface.shell.desktops import resolve_active_desktop
from imbue.system_interface.shell.errors import DesktopNotFoundError
from imbue.system_interface.shell.errors import LayoutOpError
from imbue.system_interface.shell.errors import NoRequesterWindowError
from imbue.system_interface.shell.errors import WallpaperNotFoundError
from imbue.system_interface.shell.errors import WindowNotFoundError
from imbue.system_interface.shell.errors import WindowPoppedOutError
from imbue.system_interface.shell.ownership import owners_clients_newest_first
from imbue.system_interface.shell.ownership import shortcut_holder_of
from imbue.system_interface.shell.ownership import shortcut_holder_of_client
from imbue.system_interface.shell.primitives import BrowserId
from imbue.system_interface.shell.route_helpers import HTTP_CREATED
from imbue.system_interface.shell.route_helpers import HTTP_NOT_FOUND
from imbue.system_interface.shell.route_helpers import HTTP_NO_CONTENT
from imbue.system_interface.shell.route_helpers import detail_response
from imbue.system_interface.shell.route_helpers import request_identity
from imbue.system_interface.shell.route_helpers import require_client
from imbue.system_interface.shell.route_helpers import resolve_client
from imbue.system_interface.shell.state import ShellState
from imbue.system_interface.shell.theme_routes import ThemeChoiceRequest
from imbue.system_interface.shell.theme_routes import require_available_theme
from imbue.system_interface.shell.wallpapers import BUNDLED_WALLPAPERS_DIRNAME
from imbue.system_interface.shell.wallpapers import WALLPAPER_ROUTE_PREFIX
from imbue.system_interface.shell.wallpapers import WallpaperDirectories
from imbue.system_interface.shell.wallpapers import WallpapersListing
from imbue.system_interface.shell.wallpapers import list_wallpapers
from imbue.system_interface.shell.wallpapers import resolve_wallpaper_file


class DesktopMetadataRequest(FrozenModel):
    """The body of desktop create: the name, and the colour and glyph the record keeps though the page no longer
    draws or sends them (the multiplayer spec, section 8.1); an agent may still choose them, and the shell picks
    them when they are absent."""

    name: str = Field(description="The display name")
    color: str | None = Field(default=None, description="'#RRGGBB'; absent takes the chosen glyph's colour")
    glyph: int | None = Field(default=None, description="The glyph index; absent takes the next free glyph")


class DesktopSettingsRequest(FrozenModel):
    """The body of desktop settings: the name, and the colour and glyph the record keeps though the page no longer
    draws or sends them (the multiplayer spec, section 8.1); absent, each stays as written."""

    name: str = Field(description="The display name")
    color: str | None = Field(default=None, description="'#RRGGBB'; absent keeps the colour as written")
    glyph: int | None = Field(default=None, description="The glyph index; absent keeps the glyph as written")


class DesktopOrderRequest(FrozenModel):
    """The body of ``POST /api/desktops/order`` (the multiplayer spec, section 8.2): the requester's own desktops in
    the order they are to be listed in."""

    desktop_ids: tuple[DesktopId, ...] = Field(description="Every desktop of the requester's, once each, in order")


class DesktopWallpaperRequest(FrozenModel):
    """The body of the wallpaper route."""

    wallpaper: Wallpaper | None = Field(description="The wallpaper reference, or null for the theme's default")


class ShortcutSetRequest(FrozenModel):
    """The body of the shortcut set route."""

    target: ShortcutTarget = Field(description="The launch path the shortcut runs")
    mode: ShortcutMode = Field(description="focus or new")
    cell: GridCell = Field(description="The cell it sits in")


class ShortcutMoveRequest(FrozenModel):
    """The body of the shortcut move route."""

    app: AppName = Field(description="The app")
    launch: LaunchPathId = Field(description="The launch path id")
    cell: GridCell = Field(description="The cell to move to")


class ShortcutRemoveRequest(FrozenModel):
    """The body of the shortcut remove route."""

    app: AppName = Field(description="The app")
    launch: LaunchPathId = Field(description="The launch path id")


def _shell() -> ShellState:
    return get_state().shell


def wallpaper_directories() -> WallpaperDirectories:
    return WallpaperDirectories(
        bundled=get_state().static_directory / BUNDLED_WALLPAPERS_DIRNAME, files=_shell().wallpaper_files_directory
    )


def _validated_target(shell: ShellState, target: ShortcutTarget) -> ShortcutTarget:
    """A shortcut target whose launch path the app declares (or the synthesized ``open``); a 400 otherwise."""
    shell.require_launch_path(shell.require_app_entry(str(target.app)), target.launch)
    return target


def _existing_wallpaper(wallpaper: Wallpaper | None) -> Wallpaper | None:
    """The wallpaper reference when an image file backs it (or None for the default); a 404 otherwise."""
    if wallpaper is not None and resolve_wallpaper_file(wallpaper, wallpaper_directories()) is None:
        raise WallpaperNotFoundError(f"No {wallpaper.kind.value} wallpaper named {str(wallpaper.name)!r}")
    return wallpaper


# Section 5.2: desktops


def list_desktops() -> ResponseReturnValue:
    """Every desktop of the workspace, with its windows."""
    shell = _shell()
    return model_response(DesktopsListing(desktops=tuple(shell.desktop_views(shell.list_desktops()))))


def create_desktop() -> ResponseReturnValue:
    """Add a desktop with a name, owned by the requester (none for the workspace owner's); its colour and glyph are
    the shell's to pick unless given."""
    body = parse_request_body(DesktopMetadataRequest)
    shell = _shell()
    desktop = shell.create_desktop(body.name, body.color, body.glyph, request_identity())
    return model_response(shell.desktop_view(desktop), HTTP_CREATED)


def update_desktop_settings(desktop_id: str) -> ResponseReturnValue:
    """Rename a desktop (and change its colour or glyph, when a caller still sends them)."""
    body = parse_request_body(DesktopSettingsRequest)
    shell = _shell()
    desktop = shell.desktops.update_settings(desktop_id, body.name, body.color, body.glyph)
    shell.broadcast_desktops_updated()
    return model_response(shell.desktop_view(desktop))


def reorder_desktops() -> ResponseReturnValue:
    """Put the requester's own desktops in the order given (every one of theirs, once each); the other desktops keep
    their places. The order is how every listing and ``desktops_updated`` lists them."""
    body = parse_request_body(DesktopOrderRequest)
    shell = _shell()
    reordered = shell.reorder_desktops(body.desktop_ids, request_identity())
    return model_response(DesktopsListing(desktops=tuple(shell.desktop_views(reordered))))


def set_desktop_wallpaper(desktop_id: str) -> ResponseReturnValue:
    """Set a desktop's wallpaper to a bundled or uploaded image, or back to the default."""
    body = parse_request_body(DesktopWallpaperRequest)
    shell = _shell()
    desktop = shell.desktops.set_wallpaper(desktop_id, _existing_wallpaper(body.wallpaper))
    shell.broadcast_desktops_updated()
    return model_response(shell.desktop_view(desktop))


def set_desktop_theme(desktop_id: str) -> ResponseReturnValue:
    """Set the theme one desktop wears, and answer the desktop; null wears the workspace's default."""
    body = parse_request_body(ThemeChoiceRequest)
    shell = _shell()
    desktop = shell.desktops.set_theme(desktop_id, require_available_theme(shell.themes.load(), body.theme))
    shell.broadcast_desktops_updated()
    return model_response(shell.desktop_view(desktop))


def delete_desktop(desktop_id: str) -> ResponseReturnValue:
    """Remove a desktop and answer the one its clients fall back to; the last desktop cannot be removed."""
    outcome = _shell().delete_desktop(desktop_id)
    return model_response(DesktopDeletedResponse(fallback_desktop_id=str(outcome.fallback_desktop_id)))


# The per-person desktop icons plan: shortcuts are the requester's own, whatever desktop they are on


def list_own_shortcuts() -> ResponseReturnValue:
    """The requester's own shortcuts: the list every desktop of theirs draws on its backdrop. A requester with none
    on file is answered the workspace owner's, which is what their backdrop draws."""
    shell = _shell()
    person = shortcut_holder_of(request_identity())
    return model_response(PersonShortcuts(person=person, shortcuts=shell.shortcut_views(shell.shortcuts_of(person))))


def set_own_shortcut() -> ResponseReturnValue:
    """Put a shortcut to an app's launch path in a cell of the requester's grid, replacing their shortcut to the same
    launch path when they hold one."""
    body = parse_request_body(ShortcutSetRequest)
    shell = _shell()
    person = shortcut_holder_of(request_identity())
    shortcut = DesktopShortcut(target=_validated_target(shell, body.target), mode=body.mode, cell=body.cell)
    edited = shell.edit_shortcuts(person, lambda shortcuts: with_shortcut(shortcuts, shortcut))
    return model_response(PersonShortcuts(person=person, shortcuts=shell.shortcut_views(edited)))


def move_own_shortcut() -> ResponseReturnValue:
    """Move one of the requester's shortcuts to another cell; a shortcut already there moves to the nearest free
    one."""
    body = parse_request_body(ShortcutMoveRequest)
    shell = _shell()
    person = shortcut_holder_of(request_identity())
    edited = shell.edit_shortcuts(
        person, lambda shortcuts: with_shortcut_moved(shortcuts, body.app, body.launch, body.cell)
    )
    return model_response(PersonShortcuts(person=person, shortcuts=shell.shortcut_views(edited)))


def remove_own_shortcut() -> ResponseReturnValue:
    """Take a shortcut off the requester's list, and so off every desktop of theirs."""
    body = parse_request_body(ShortcutRemoveRequest)
    shell = _shell()
    person = shortcut_holder_of(request_identity())
    edited = shell.edit_shortcuts(person, lambda shortcuts: without_shortcut(shortcuts, body.app, body.launch))
    return model_response(PersonShortcuts(person=person, shortcuts=shell.shortcut_views(edited)))


# Section 5.3: windows


def open_window(desktop_id: str) -> ResponseReturnValue:
    """Open a window of an app at a path on a desktop, or answer the one already at that path; 201 when it is new."""
    body = parse_request_body(WindowOpenRequest)
    shell = _shell()
    outcome = shell.open_window(desktop_id, body, None)
    return model_response(
        WindowOpenedResponse(
            window=shell.window_view(outcome.window),
            is_new=outcome.is_new,
            has_no_desktop_window=not body.minimized and _has_no_desktop_window(shell, body.client_id),
        ),
        HTTP_CREATED if outcome.is_new else 200,
    )


def _parse_window_close() -> WindowCloseRequest:
    """The close's body, read here rather than by ``parse_request_body`` because a caller that names no client (a
    script) may post none at all; anything else is refused as the helper refuses it."""
    if not request.get_data():
        return WindowCloseRequest()
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        raise InvalidRequestBodyError("the request body must be a JSON object")
    try:
        return WindowCloseRequest.model_validate(body)
    except ValidationError as e:
        raise InvalidRequestBodyError(describe_validation_error(e)) from e


def close_window(desktop_id: str, window_id: str) -> ResponseReturnValue:
    """Close a window on every client, for the client the body names when it names one."""
    _shell().close_window(desktop_id, WindowId(window_id), _parse_window_close().client_id, None)
    return "", HTTP_NO_CONTENT


def report_window_location(desktop_id: str, window_id: str) -> ResponseReturnValue:
    """Record where a window's page is now (its path and title), as the page reports it through the app contract."""
    body = parse_request_body(WindowLocationReport)
    window = _shell().report_window_location(desktop_id, WindowId(window_id), body.client_id, body.path, body.title)
    return model_response(_shell().window_view(window))


def launch(desktop_id: str) -> ResponseReturnValue:
    """``POST /api/desktops/<id>/launch`` (post-launch-paths plan section 5.3): run a launch path for a client and
    answer the window showing its page, the page's path, whether the window was opened, and whether the shell could
    record where it is."""
    body = parse_request_body(LaunchRequest)
    outcome = _shell().launch(desktop_id, body)
    return model_response(
        LaunchResponse(
            window=_shell().window_view(outcome.window),
            path=str(outcome.path),
            is_new=outcome.is_new,
            layout_saved=outcome.unsaved is None,
            unsaved_kind=None if outcome.unsaved is None else outcome.unsaved.value,
        ),
        HTTP_CREATED if outcome.is_new else 200,
    )


def show_page(client_id: str) -> ResponseReturnValue:
    """``POST /api/clients/<client_id>/show``: the ``show`` op (section 8) for a client's own page, which cannot reach
    the loopback op route, answered as the op answers it."""
    body = parse_request_body(PageShowRequest)
    shell = _shell()
    arguments = ShowArgs(
        app=body.app, path=body.path, showing=body.showing, repoint=body.repoint, client=ClientId(client_id)
    )
    return _show(shell, arguments, _resolve_target(shell, arguments, None), None, is_for_attention=False)


# Section 5.4: placements


def _layout_view(shell: ShellState, desktop: Desktop, client_id: ClientId) -> DesktopLayoutView:
    """The client's layout of the desktop with its stored paths for the desktop's independent windows."""
    return desktop_layout_view(
        shell.read_desktop_layout(desktop, client_id), shell.read_window_paths(desktop, client_id)
    )


def get_placements(desktop_id: str) -> ResponseReturnValue:
    """Where one client (``?client=``) has placed a desktop's windows: frames, order, minimized and popped-out
    state. With ``?of=owner``, the desktop as its owner last arranged it instead (the multiplayer spec, section
    8.3): the layout of the owner's most recently seen client that has written one, which is what a window viewing
    a desktop that is not the viewer's own shows."""
    shell = _shell()
    desktop = shell.get_desktop(desktop_id)
    # The owner view names no client: a viewing window asks for the desktop's owner's layout, not its own.
    if request.args.get("of") == "owner":
        return model_response(_owner_layout_view(shell, desktop))
    client_id = ClientId(request.args.get("client", ""))
    return model_response(_layout_view(shell, desktop, client_id))


def _owner_layout_view(shell: ShellState, desktop: Desktop) -> OwnerLayoutView:
    """The desktop as its owner last arranged it: the newest-seen client of the desktop's owner with a written
    layout, with the backdrop size that client reported; with none written, the defaults every client starts from
    (each window minimized) and no size."""
    owner_key = get_state().roster.owner_key(utc_now())
    for client in owners_clients_newest_first(desktop, owner_key, shell.clients.list_clients()):
        view = _layout_view(shell, desktop, client.id)
        if view.updated_at is not None:
            return _owner_layout_of(view, client.viewport)
    return _owner_layout_of(_layout_view(shell, desktop, ClientId("nobody")), None)


@pure
def _owner_layout_of(view: DesktopLayoutView, viewport: Viewport | None) -> OwnerLayoutView:
    """A client's layout view with the backdrop size that client reported beside it."""
    return OwnerLayoutView.model_validate({**dict(view), "viewport": viewport})


def save_placements(desktop_id: str) -> ResponseReturnValue:
    """Save one client's placement of a desktop's windows; a stale save (an older layout) is refused."""
    body = parse_request_body(PlacementsSaveRequest)
    saved = _shell().save_browser_placements(desktop_id, body)
    # The stamp is spelled as the read route spells it, so the window compares like with like.
    return model_response(
        PlacementsSavedResponse(
            updated_at=desktop_layout_view(saved, {}).model_dump(mode="json")["updated_at"]
            if saved is not None
            else None
        )
    )


# Section 5.5: the arrival, wallpapers, and the inventory document


def arrival_answer(shell: ShellState, outcome: BrowserArrivalOutcome) -> ClientArrivalResponse:
    """The answer of ``POST /api/browsers/<browser_id>/arrive`` (desktop contracts.md section 5.5); no landing (no
    desktop yet) answers the client and three nulls."""
    landing = outcome.landing
    if landing is None:
        return ClientArrivalResponse(
            client_id=str(outcome.client_id), desktop_id=None, created_desktop=None, replaced_desktop_name=None
        )
    return ClientArrivalResponse(
        client_id=str(outcome.client_id),
        desktop_id=str(landing.desktop_id),
        created_desktop=(shell.desktop_view(landing.created_desktop) if landing.created_desktop is not None else None),
        replaced_desktop_name=landing.replaced_desktop_name,
    )


def arrive_browser(browser_id: str) -> ResponseReturnValue:
    """A shell page has loaded in the browser ``browser_id``: name the client it is for the requester, and settle
    the desktop that client lands on."""
    shell = _shell()
    return model_response(arrival_answer(shell, shell.arrive_browser(BrowserId(browser_id), request_identity())))


def client_of_browser(browser_id: str) -> ResponseReturnValue:
    """The client the browser ``browser_id`` is for the requester. It reads and writes nothing, so a page can learn
    its client while the shell's state cannot be written and its arrival fails."""
    client_id = client_id_of_browser(BrowserId(browser_id), request_identity())
    return model_response(BrowserClientResponse(client_id=str(client_id)))


def list_wallpapers_route() -> ResponseReturnValue:
    """The wallpapers a desktop can wear: the bundled ones and the images in the workspace's wallpaper folder."""
    return model_response(WallpapersListing(wallpapers=tuple(list_wallpapers(wallpaper_directories()))))


def serve_wallpaper(kind: str, name: str) -> ResponseReturnValue:
    """One wallpaper image, bundled or from the wallpaper folder."""
    try:
        wallpaper = Wallpaper(kind=WallpaperKind(kind), name=WallpaperName(name))
    except ValueError as e:
        logger.debug("Refused a wallpaper request for kind {!r} and name {!r}: {}", kind, name, e)
        return detail_response(f"No wallpaper of kind {kind!r} named {name!r}", HTTP_NOT_FOUND)
    path = resolve_wallpaper_file(wallpaper, wallpaper_directories())
    if path is None:
        return detail_response(f"No {wallpaper.kind.value} wallpaper named {str(wallpaper.name)!r}", HTTP_NOT_FOUND)
    return send_file(path)


@pure
def _shown_window_ids(desktop: Desktop, layout: DesktopLayout) -> tuple[WindowId, ...]:
    return tuple(
        placement.window_id for placement in effective_placements(layout, desktop) if not placement.is_minimized
    )


@pure
def _with_active_desktop(record: ClientRecord, active: DesktopId | None) -> ClientRecord:
    return record.model_copy_update(to_update(record.field_ref().active_desktop, active))


@pure
def _popped_out_windows(desktop: Desktop, layout: DesktopLayout) -> tuple[PoppedOutWindow, ...]:
    """The client's popped-out windows of one desktop, each with whether it is also minimized."""
    return tuple(
        PoppedOutWindow(window_id=placement.window_id, desktop_id=desktop.id, is_ghost_hidden=placement.is_minimized)
        for placement in effective_placements(layout, desktop)
        if placement.is_detached
    )


def inventory_clients(shell: ShellState, desktops: Sequence[Desktop]) -> list[InventoryClient]:
    """Every known client with ``shown``, the windows of its active desktop that its layout does not minimize, and
    ``popped_out``, the windows its layouts of every desktop say it popped out into their own windows: the client
    objects of the inventory document and the clients listing alike."""
    connected = shell.broadcaster.connected_client_ids()
    clients: list[InventoryClient] = []
    for record in shell.clients.list_clients():
        active = resolve_active_desktop(record, desktops)
        shown: tuple[WindowId, ...] = ()
        popped_out: list[PoppedOutWindow] = []
        for desktop in desktops:
            layout = shell.placements.read_layout(
                desktop.id, str(record.id), {window.id for window in desktop.windows}
            )
            if desktop.id == active:
                shown = _shown_window_ids(desktop, layout)
            popped_out.extend(_popped_out_windows(desktop, layout))
        view = client_view(_with_active_desktop(record, active), str(record.id) in connected)
        clients.append(InventoryClient.model_validate({**dict(view), "shown": shown, "popped_out": tuple(popped_out)}))
    return clients


def inventory_document(shell: ShellState) -> InventoryDocument:
    """The one document of desktop contracts.md section 5.5: whether a preview shell answered, the workspace's name,
    every desktop, every app, and every known client as ``inventory_clients`` answers them."""
    desktops = shell.list_desktops()
    return InventoryDocument(
        is_preview=get_state().is_preview,
        workspace_name=get_state().workspace_name.resolve(),
        desktops=tuple(shell.desktop_views(desktops)),
        shortcuts=shell.shortcut_views_by_person(shell.list_shortcuts()),
        apps=tuple(shell.inventory.views()),
        clients=tuple(inventory_clients(shell, desktops)),
    )


def register_desktop_routes(application: Flask) -> None:
    """Register the desktop interface's routes on ``application`` (the error handlers are the shell's)."""
    application.add_url_rule(DESKTOPS_ROUTE, view_func=list_desktops, methods=["GET"], endpoint="list_desktops")
    application.add_url_rule(DESKTOPS_ROUTE, view_func=create_desktop, methods=["POST"], endpoint="create_desktop")
    application.add_url_rule(
        f"{DESKTOPS_ROUTE}/order", view_func=reorder_desktops, methods=["POST"], endpoint="reorder_desktops"
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/settings",
        view_func=update_desktop_settings,
        methods=["POST"],
        endpoint="update_desktop_settings",
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/wallpaper",
        view_func=set_desktop_wallpaper,
        methods=["POST"],
        endpoint="set_desktop_wallpaper",
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/theme", view_func=set_desktop_theme, methods=["POST"], endpoint="set_desktop_theme"
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/delete", view_func=delete_desktop, methods=["POST"], endpoint="delete_desktop"
    )
    application.add_url_rule(
        OWN_SHORTCUTS_ROUTE, view_func=list_own_shortcuts, methods=["GET"], endpoint="list_own_shortcuts"
    )
    application.add_url_rule(
        OWN_SHORTCUTS_ROUTE, view_func=set_own_shortcut, methods=["POST"], endpoint="set_own_shortcut"
    )
    application.add_url_rule(
        f"{OWN_SHORTCUTS_ROUTE}/move", view_func=move_own_shortcut, methods=["POST"], endpoint="move_own_shortcut"
    )
    application.add_url_rule(
        f"{OWN_SHORTCUTS_ROUTE}/remove",
        view_func=remove_own_shortcut,
        methods=["POST"],
        endpoint="remove_own_shortcut",
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/windows", view_func=open_window, methods=["POST"], endpoint="open_window"
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/launch", view_func=launch, methods=["POST"], endpoint="launch"
    )
    application.add_url_rule(
        "/api/clients/<client_id>/show", view_func=show_page, methods=["POST"], endpoint="show_page"
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/windows/<window_id>/close",
        view_func=close_window,
        methods=["POST"],
        endpoint="close_window",
    )
    application.add_url_rule(
        "/api/desktops/<desktop_id>/windows/<window_id>/location",
        view_func=report_window_location,
        methods=["POST"],
        endpoint="report_window_location",
    )
    application.add_url_rule(
        "/api/placements/<desktop_id>", view_func=get_placements, methods=["GET"], endpoint="get_placements"
    )
    application.add_url_rule(
        "/api/placements/<desktop_id>", view_func=save_placements, methods=["POST"], endpoint="save_placements"
    )
    application.add_url_rule(
        "/api/browsers/<browser_id>/arrive", view_func=arrive_browser, methods=["POST"], endpoint="arrive_browser"
    )
    application.add_url_rule(
        "/api/browsers/<browser_id>/client", view_func=client_of_browser, methods=["GET"], endpoint="client_of_browser"
    )
    application.add_url_rule(
        "/api/wallpapers", view_func=list_wallpapers_route, methods=["GET"], endpoint="list_wallpapers_route"
    )
    application.add_url_rule(
        f"{WALLPAPER_ROUTE_PREFIX}/<kind>/<name>",
        view_func=serve_wallpaper,
        methods=["GET"],
        endpoint="serve_wallpaper",
    )


# Section 8: the desktop verbs of the op route


class _DesktopOpTarget(FrozenModel):
    """What a desktop op acts on once its target is settled: the client, and the desktop it edits."""

    client_id: ClientId = Field(description="The one client the op targets")
    desktop: Desktop = Field(description="The desktop the op edits (the client's active one, or ``args.desktop``)")
    is_switch_asked: bool = Field(
        default=False,
        description="Whether ``args.desktop`` names a desktop other than the client's active one, which the op "
        "switches the client to once it has been applied",
    )


class _PopOutNotes(FrozenModel):
    """What an op's answer says about the target client's popped-out windows (plan-popped-out-layout-ops.md)."""

    is_raised_in_own_window: bool = Field(
        default=False, description="The window was popped out, so its own window was raised and it stayed out"
    )
    is_brought_back: bool = Field(
        default=False,
        description="The op brought a pulled-out window back onto the desktop (forced, or for a client that is not "
        "connected)",
    )
    unpaired_beside: WindowId | None = Field(
        default=None, description="The popped-out window an ``open --beside`` named, which the open did not pair with"
    )
    has_no_desktop_window: bool = Field(
        default=False,
        description="The client's only open windows are pop-outs, so the window the op shows on the desktop is "
        "stored for when a desktop window opens",
    )


def _resolve_target(shell: ShellState, arguments: OpTarget, requester: OpRequester | None) -> _DesktopOpTarget:
    """The client and desktop an op targets: ``args.desktop`` (by name or id), else the client's active desktop by the
    rule of desktop contracts.md section 4.3. The switch ``args.desktop`` asks for is left to ``_switch_as_asked``,
    once the op has been applied, so an op refused on the way leaves the client where it was."""
    client_id = require_client(shell, arguments.client, requester)
    desktops = shell.list_desktops()
    if arguments.desktop is not None:
        desktop = find_desktop_by_name_or_id(desktops, arguments.desktop)
        if desktop is None:
            raise DesktopNotFoundError(arguments.desktop)
        is_switch_asked = shell.active_desktop_of_client(client_id) != desktop.id
        return _DesktopOpTarget(client_id=client_id, desktop=desktop, is_switch_asked=is_switch_asked)
    active = shell.active_desktop_of_client(client_id)
    if active is None:
        raise LayoutOpError("there is no desktop to edit yet")
    return _DesktopOpTarget(client_id=client_id, desktop=shell.get_desktop(active))


def _switch_as_asked(shell: ShellState, target: _DesktopOpTarget) -> None:
    """Switch the client to the desktop ``args.desktop`` named, when it named another than the client's active one."""
    if target.is_switch_asked:
        shell.set_client_active_desktop(target.client_id, target.desktop.id)


def _is_detached_while_connected(shell: ShellState, client_id: ClientId, is_detached: bool) -> bool:
    """Whether the client has a window popped out into its own window: its own placement is detached, and the client
    is connected. A disconnected client's placement is only a record, which the pop-out reopened at its next launch
    reconciles with whatever an op made of it."""
    return is_detached and str(client_id) in shell.broadcaster.connected_client_ids()


def _has_no_desktop_window(shell: ShellState, client_id: ClientId) -> bool:
    """Whether the client is connected only through pop-outs: a window shown on its desktop waits for a desktop
    window to open."""
    client = str(client_id)
    return client in shell.broadcaster.connected_client_ids() and client not in (
        shell.broadcaster.desktop_connected_client_ids()
    )


def _raise_in_own_window(
    shell: ShellState, window_id: WindowId, client_id: ClientId, requester: OpRequester | None
) -> None:
    """Ask the client's windows to raise a popped-out window's own desktop window, leaving its placement as it stands:
    only the client's pages can bring that window forward, and raising the placement would pull the window back onto
    the desktop instead."""
    _announce_window_op(shell, LayoutOp.SHOW, window_id, client_id, requester, is_detached=True)


def _resolve_window(
    desktop: Desktop,
    seen_windows: Sequence[Window],
    layout: DesktopLayout,
    raw: str,
    requester: OpRequester | None,
) -> Window:
    """The window an op names, as the shared record: a window id, ``self`` (the requester's app's window whose path,
    as the target client sees it in ``seen_windows``, carries its marker), ``pinned`` (the requester's app's pinned
    window on the desktop), or an app name (that app's most recently focused window in this client's layout)."""
    reference = parse_window_reference(raw)
    match reference:
        case SpecialWindow.PINNED:
            if requester is None:
                raise NoRequesterWindowError(
                    "'pinned' names the requester's app's pinned window, but this op carried no requester"
                )
            pinned = next(
                (window for window in desktop.windows if window.is_pinned and window.app == requester.app), None
            )
            if pinned is None:
                raise WindowNotFoundError(f"pinned ({requester.app} has no pinned window on desktop {desktop.id})")
            return pinned
        case SpecialWindow.SELF:
            if requester is None or not requester.marker:
                raise NoRequesterWindowError(
                    "'self' names the requester's own window, but this op carried no requester with a marker"
                )
            own = next(
                (
                    window
                    for window in seen_windows
                    if window.app == requester.app and path_carries_marker(window.path, requester.marker)
                ),
                None,
            )
            if own is None:
                raise WindowNotFoundError(
                    f"self ({requester.app} carrying {requester.marker!r} on desktop {desktop.id})"
                )
            return require_window(desktop, own.id)
        case WindowId():
            return require_window(desktop, reference)
        case AppName():
            window = most_recently_focused_window_of_app(layout, desktop, reference)
            if window is None:
                raise WindowNotFoundError(f"{reference} (no window of it on desktop {desktop.id})")
            return window
        case _:
            assert_never(reference)


class _OpenTarget(FrozenModel):
    """What an ``open`` op opens: the app and the page path, resolved from an explicit path or a launch path."""

    app: AppName = Field(description="The app")
    path: WindowPath = Field(description="The explicit path, or the page the launch path resolved to")


def _open_target(
    shell: ShellState, arguments: OpenArgs, client_id: ClientId | None, desktop_id: DesktopId | None
) -> _OpenTarget:
    """What an ``open`` op opens: an explicit path, else the page of the launch path it names (the app's default, or
    its first), resolved as the launch route resolves one (a GET launch path with its params as the query, a POST one
    asked for its page with the client and its desktop as the envelope, or no envelope for an open with no client)."""
    entry = shell.require_app_entry(str(arguments.app))
    if arguments.path is not None:
        return _OpenTarget(app=arguments.app, path=arguments.path)
    default_launch = default_launch_path_id(entry.row)
    offered = effective_launch_paths(entry.row)
    launch_id = (
        arguments.launch
        if arguments.launch is not None
        else (default_launch if default_launch is not None else offered[0].id)
    )
    launch_path = shell.require_launch_path(entry, launch_id)
    return _OpenTarget(
        app=arguments.app,
        path=shell.launch_destination(entry, launch_path, arguments.params, client_id, desktop_id, None),
    )


def _open_request(
    shell: ShellState, arguments: OpenArgs, client_id: ClientId, desktop_id: DesktopId
) -> WindowOpenRequest:
    target = _open_target(shell, arguments, client_id, desktop_id)
    return WindowOpenRequest(
        app=target.app,
        path=target.path,
        client_id=client_id,
        if_present=arguments.if_present,
        minimized=arguments.minimized,
    )


def _open_unplaced(shell: ShellState, arguments: OpenArgs, requester: OpRequester | None) -> ResponseReturnValue:
    """An ``open`` with no client to target (desktop contracts.md section 8): the window is written on the named
    desktop, else the first, with no placement, so it shows minimized for every client rather than being refused."""
    desktops = shell.list_desktops()
    if arguments.desktop is not None:
        desktop = find_desktop_by_name_or_id(desktops, arguments.desktop)
        if desktop is None:
            raise DesktopNotFoundError(arguments.desktop)
    elif desktops:
        desktop = desktops[0]
    else:
        raise LayoutOpError("there is no desktop to open on yet")
    target = _open_target(shell, arguments, None, None)
    outcome = shell.open_window_unplaced(desktop.id, target.app, target.path, arguments.if_present, requester)
    logger.info(
        "layout op=open requester={} desktop={} client=none args={}", requester, desktop.id, _logged(arguments)
    )
    answer = OpenAnswer(
        desktop_id=desktop.id,
        client_id=None,
        desktop=shell.desktop_view(shell.get_desktop(desktop.id)),
        layout=None,
        window_id=outcome.window.id,
    )
    return model_response(answer)


def _answer_document(
    shell: ShellState, target: _DesktopOpTarget, window_id: WindowId | None, notes: _PopOutNotes
) -> DesktopOpAnswer:
    desktop = shell.get_desktop(target.desktop.id)
    return DesktopOpAnswer(
        desktop_id=desktop.id,
        client_id=target.client_id,
        desktop=shell.desktop_view(desktop),
        layout=_layout_view(shell, desktop, target.client_id),
        window_id=window_id,
        is_raised_in_own_window=notes.is_raised_in_own_window,
        is_brought_back=notes.is_brought_back,
        unpaired_beside=notes.unpaired_beside,
        has_no_desktop_window=notes.has_no_desktop_window,
    )


@pure
def _logged(arguments: FrozenModel) -> dict[str, Any]:
    """An op's arguments as the log line records them: the ones the caller sent."""
    return arguments.model_dump(mode="json", exclude_unset=True)


def _applied(
    shell: ShellState, body: OpBody, target: _DesktopOpTarget, window_id: WindowId | None, notes: _PopOutNotes
) -> ResponseReturnValue:
    """Answer a document op the shell has applied, with the desktop and the target client's layout of it."""
    logger.info(
        "layout op={} requester={} desktop={} client={} args={}",
        body.op,
        body.requester,
        target.desktop.id,
        target.client_id,
        _logged(body.args),
    )
    return model_response(_answer_document(shell, target, window_id, notes))


_ShortcutBody = ShortcutsBody | ShortcutSetBody | ShortcutMoveBody | ShortcutRemoveBody


def _op_shortcuts(shell: ShellState, body: _ShortcutBody, requester: OpRequester | None) -> ResponseReturnValue:
    """A shortcut op: read or edit the shortcuts of the person behind the target client (the per-person desktop
    icons plan), whatever desktop that client is on, and answer the list as it stands after it."""
    client_id = require_client(shell, body.args.client, requester)
    person = shortcut_holder_of_client(shell.clients.get_client(client_id))
    # Each case names its arguments apart: an edit reads them from a lambda, where a name the cases shared would
    # stand for any case's arguments.
    match body:
        case ShortcutsBody():
            shortcuts = shell.shortcuts_of(person)
        case ShortcutSetBody(args=set_arguments):
            shortcut_target = _validated_target(
                shell, ShortcutTarget(app=set_arguments.app, launch=set_arguments.launch)
            )
            shortcuts = shell.edit_shortcuts(
                person,
                lambda held: with_shortcut(
                    held,
                    DesktopShortcut(
                        target=shortcut_target,
                        mode=set_arguments.mode,
                        cell=set_arguments.cell if set_arguments.cell is not None else next_shortcut_cell(held),
                    ),
                ),
            )
        case ShortcutMoveBody(args=move_arguments):
            shortcuts = shell.edit_shortcuts(
                person,
                lambda held: with_shortcut_moved(held, move_arguments.app, move_arguments.launch, move_arguments.cell),
            )
        case ShortcutRemoveBody(args=remove_arguments):
            shortcuts = shell.edit_shortcuts(
                person, lambda held: without_shortcut(held, remove_arguments.app, remove_arguments.launch)
            )
        case _:
            assert_never(body)
    logger.info(
        "layout op={} requester={} person={} client={} args={}",
        body.op,
        requester,
        person,
        client_id,
        _logged(body.args),
    )
    return model_response(
        ShortcutsOpAnswer(client_id=client_id, person=person, shortcuts=shell.shortcut_views(shortcuts))
    )


class _NamedWindow(FrozenModel):
    """The window an op names on its target, and the desktop's windows as the target client sees them."""

    window: Window = Field(description="The window, as the shared record")
    seen_windows: tuple[Window, ...] = Field(description="The desktop's windows as the target client sees them")


def _named_window(
    shell: ShellState, target: _DesktopOpTarget, raw: str, requester: OpRequester | None
) -> _NamedWindow:
    desktop = target.desktop
    layout = shell.read_desktop_layout(desktop, target.client_id)
    seen_windows = shell.windows_for_client(desktop, target.client_id)
    window = _resolve_window(desktop, seen_windows, layout, raw, requester)
    return _NamedWindow(window=window, seen_windows=seen_windows)


_LayoutEdit = Callable[[DesktopLayout], DesktopLayout]


def _is_detached(shell: ShellState, target: _DesktopOpTarget, window_id: WindowId) -> bool:
    return placement_of(shell.read_desktop_layout(target.desktop, target.client_id), window_id).is_detached


def _move_placement(
    shell: ShellState,
    op: LayoutOp,
    target: _DesktopOpTarget,
    window_id: WindowId,
    is_detached: bool,
    edit: _LayoutEdit,
    is_forced: bool,
) -> _PopOutNotes:
    """Write an edit that changes where a window sits, refusing it for a window the client has popped out unless the
    op is forced. A pulled-out window the edit does move (forced, or the client's while it is not connected) comes
    back onto the desktop, and the answer says so."""
    if _is_detached_while_connected(shell, target.client_id, is_detached) and not is_forced:
        raise WindowPoppedOutError(str(op), str(window_id))
    shell.edit_desktop_layout(target.desktop, target.client_id, edit)
    return _PopOutNotes(is_brought_back=is_detached)


@pure
def _minimize_edit(window_id: WindowId, is_detached: bool) -> _LayoutEdit:
    """The edit ``minimize`` makes. A pulled-out window it takes out of sight comes back onto the desktop minimized,
    since minimizing it where it stands would leave its own window up."""
    if is_detached:
        return lambda current: with_window_minimized_on_desktop(current, window_id)
    return lambda current: with_window_minimized(current, window_id)


def _state_edit(shell: ShellState, window: Window, state: WindowState) -> _LayoutEdit:
    """The edit that snaps, maximizes, or fills the screen with a window. Raises LayoutOpError for a window whose app
    declares ``can_maximize = false`` (desktop contracts.md section 10)."""
    if not shell.is_window_maximizable(window):
        raise LayoutOpError(
            f"window {window.id} cannot be maximized, snapped, or made fullscreen: its app {str(window.app)!r} "
            "declares can_maximize = false; place it at a frame instead"
        )
    return lambda current: with_window_state(current, window.id, state)


def _op_window(
    shell: ShellState, op: WindowOp, arguments: WindowArgs, target: _DesktopOpTarget, requester: OpRequester | None
) -> tuple[WindowId, _PopOutNotes]:
    """Apply one of the window verbs, refusing to move a window the client has popped out unless the op is forced
    (``focus`` raises the pop-out instead, and ``close`` never asks)."""
    desktop = target.desktop
    window = _named_window(shell, target, arguments.window, requester).window
    is_detached = _is_detached(shell, target, window.id)
    match op:
        case LayoutOp.FOCUS:
            if _is_detached_while_connected(shell, target.client_id, is_detached):
                _raise_in_own_window(shell, window.id, target.client_id, requester)
                return window.id, _PopOutNotes(is_raised_in_own_window=True)
            shell.edit_desktop_layout(
                desktop, target.client_id, lambda current: with_window_raised(current, window.id)
            )
            return window.id, _PopOutNotes(is_brought_back=is_detached)
        case LayoutOp.MINIMIZE:
            edit = _minimize_edit(window.id, is_detached)
            return window.id, _move_placement(shell, op, target, window.id, is_detached, edit, arguments.force)
        case LayoutOp.RESTORE:
            return window.id, _move_placement(
                shell,
                op,
                target,
                window.id,
                is_detached,
                lambda current: with_window_restored(current, window.id),
                arguments.force,
            )
        case LayoutOp.MAXIMIZE:
            return window.id, _move_placement(
                shell,
                op,
                target,
                window.id,
                is_detached,
                _state_edit(shell, window, WindowState.MAXIMIZED),
                arguments.force,
            )
        case LayoutOp.CLOSE:
            if window.is_pinned:
                raise LayoutOpError(f"window {window.id} is pinned and cannot be closed; minimize it instead")
            shell.close_window(desktop.id, window.id, target.client_id, requester)
            return window.id, _PopOutNotes()
        case _:
            assert_never(op)


def _place_edit(shell: ShellState, arguments: PlaceArgs, window: Window) -> _LayoutEdit:
    state = arguments.state
    frame = arguments.frame
    if state is not None:
        return _state_edit(shell, window, state)
    if frame is not None:
        return lambda current: with_window_frame(current, window.id, frame)
    raise LayoutOpError("place takes a state or a frame")


def _place(
    shell: ShellState, arguments: PlaceArgs, target: _DesktopOpTarget, requester: OpRequester | None
) -> tuple[WindowId, _PopOutNotes]:
    window = _named_window(shell, target, arguments.window, requester).window
    edit = _place_edit(shell, arguments, window)
    is_detached = _is_detached(shell, target, window.id)
    return window.id, _move_placement(shell, LayoutOp.PLACE, target, window.id, is_detached, edit, arguments.force)


def _after_window_op(
    shell: ShellState,
    op: WindowOp | Literal[LayoutOp.PLACE],
    target: _DesktopOpTarget,
    window_id: WindowId,
    notes: _PopOutNotes,
    requester: OpRequester | None,
) -> _PopOutNotes:
    """Finish a window verb once its edit is written: switch the client as ``args.desktop`` asked, announce a focus,
    and say whether the window waits for a desktop window. A window raised in its own window, or brought back from
    it, stays on its own desktop: the client's desktop window keeps the desktop it shows."""
    if not notes.is_raised_in_own_window and not notes.is_brought_back:
        _switch_as_asked(shell, target)
    if notes.is_raised_in_own_window:
        return notes
    match op:
        case LayoutOp.MINIMIZE | LayoutOp.CLOSE:
            return notes
        case LayoutOp.FOCUS:
            # After the switch, so a phone looks the window up among the desktop it is moved to.
            _announce_window_op(shell, LayoutOp.FOCUS, window_id, target.client_id, requester)
        case LayoutOp.RESTORE | LayoutOp.MAXIMIZE | LayoutOp.PLACE:
            pass
        case _:
            assert_never(op)
    return notes.model_copy_update(
        to_update(notes.field_ref().has_no_desktop_window, _has_no_desktop_window(shell, target.client_id))
    )


def _navigate(
    shell: ShellState, arguments: NavigateArgs, target: _DesktopOpTarget, requester: OpRequester | None
) -> WindowId:
    named = _named_window(shell, target, arguments.window, requester)
    # As if the target client's page had reported it: an independent window moves for that client alone.
    seen = next(candidate for candidate in named.seen_windows if candidate.id == named.window.id)
    shell.report_window_location(target.desktop.id, named.window.id, target.client_id, arguments.path, seen.title)
    return named.window.id


class ShowResult(FrozenModel):
    """What a ``show`` did: the client and desktop the page is on, the window showing it, and which way it went."""

    shown_on: _DesktopOpTarget = Field(description="The client, and the desktop the page is shown on")
    window_id: WindowId = Field(description="The window that shows the page")
    outcome: ShowOutcome = Field(description="Raised, navigated, pinned, or opened")
    is_raised_in_own_window: bool = Field(
        description="The window was popped out, so its own window was raised and it stayed out"
    )
    has_no_desktop_window: bool = Field(
        description="The client's only open windows are pop-outs, so the page shown on the desktop waits for a "
        "desktop window to open"
    )
    raised_at: WindowPath | None = Field(
        description="For a raise, the path the raised window was at as the client sees it; None otherwise"
    )


def _show_page(
    shell: ShellState,
    app: AppName,
    path: WindowPath,
    showing: AbstractSet[WindowPath],
    repoint: AbstractSet[WindowPage],
    target: _DesktopOpTarget,
    requester: OpRequester | None,
    is_for_attention: bool,
) -> ShowResult:
    """Put the path of the app on the target client's screen, choosing the window by the rule ``choose_show_target``
    spells; ``is_for_attention`` when an app or an agent put it there for the person to see, rather than the person's
    own click asking for it."""
    client_id = target.client_id
    shown = shell.show_window(
        client_id,
        target.desktop,
        app,
        path,
        showing=showing,
        repoint=repoint,
        is_every_desktop_searched=True,
        is_minimized=False,
        requester=requester,
        is_for_attention=is_for_attention,
    )
    desktop = shown.desktop
    # Switched after the raise, so the layout the client fetches on arriving already has the window on top; a window
    # raised in its own window leaves the client where ``args.desktop`` put it.
    if not shown.is_raised_in_own_window and desktop.id != target.desktop.id:
        shell.set_client_active_desktop(client_id, desktop.id)
    else:
        _switch_as_asked(shell, target)
    _announce_window_op(
        shell, LayoutOp.SHOW, shown.window_id, client_id, requester, is_detached=shown.is_raised_in_own_window
    )
    logger.info(
        "layout op={} requester={} desktop={} client={} app={} path={} shown={}",
        LayoutOp.SHOW,
        requester,
        desktop.id,
        client_id,
        app,
        path,
        shown.outcome.value,
    )
    return ShowResult(
        shown_on=_DesktopOpTarget(client_id=client_id, desktop=desktop),
        window_id=shown.window_id,
        outcome=shown.outcome,
        is_raised_in_own_window=shown.is_raised_in_own_window,
        has_no_desktop_window=not shown.is_raised_in_own_window and _has_no_desktop_window(shell, client_id),
        raised_at=shown.raised_at,
    )


def _show(
    shell: ShellState,
    arguments: ShowArgs,
    target: _DesktopOpTarget,
    requester: OpRequester | None,
    is_for_attention: bool,
) -> ResponseReturnValue:
    """The ``show`` op: put the path of the app on the target client's screen and answer which way it went."""
    result = _show_page(
        shell,
        arguments.app,
        arguments.path,
        set(arguments.showing),
        set(arguments.repoint),
        target,
        requester,
        is_for_attention,
    )
    notes = _PopOutNotes(
        is_raised_in_own_window=result.is_raised_in_own_window, has_no_desktop_window=result.has_no_desktop_window
    )
    answer = ShowAnswer.model_validate(
        {
            **dict(_answer_document(shell, result.shown_on, result.window_id, notes)),
            "window_id": result.window_id,
            "shown": result.outcome,
        }
    )
    return model_response(answer)


def show_page_for_client(
    shell: ShellState,
    app: AppName,
    page: WindowPath,
    showing: Sequence[WindowPath],
    client_id: ClientId,
    requester: OpRequester,
    is_reloaded_when_raised: bool,
) -> ShowResult:
    """The ``show`` op as a message handler's delivery runs it (desktop contracts.md section 5.6): a page of the
    declaring app, for the client whose page sent the message, on that client's active desktop, repointing nothing;
    a window it raises at ``page`` itself (not at a ``showing`` page) is refreshed on that client when the handler
    asks for it.

    Raises the op's own errors (a ShellError) when the page cannot be shown.
    """
    target = _resolve_target(shell, OpTarget(client=client_id), requester)
    result = _show_page(shell, app, page, set(showing), set(), target, requester, is_for_attention=False)
    if is_reloaded_when_raised and result.raised_at == page:
        _announce_window_refresh(shell, result.window_id, client_id, requester)
    return result


def _beside_anchor(
    shell: ShellState, arguments: OpenArgs, target: _DesktopOpTarget, requester: OpRequester | None
) -> Window | None:
    """The window an ``open``'s ``beside`` names, resolved before the window is opened; None when it names none.

    The pairing is the open's courtesy, not its point: an open whose ``beside`` names no window on this desktop --
    a chat the user closed, an op from nobody's chat -- still opens its window, where it would have landed. A
    spelling that is no window at all never gets here: the op's arguments refuse it.
    """
    if arguments.beside is None:
        return None
    try:
        return _named_window(shell, target, arguments.beside, requester).window
    except (WindowNotFoundError, NoRequesterWindowError):
        logger.info(
            "open beside={} matched no window on desktop {}; leaving the window as placed",
            arguments.beside,
            target.desktop.id,
        )
        return None


@pure
def _with_pair_placed(
    layout: DesktopLayout,
    anchor_id: WindowId,
    anchor_frame: Frame | None,
    is_anchor_hidden: bool,
    window_id: WindowId,
    opened: Frame,
) -> DesktopLayout:
    """The layout with a paired window at ``opened`` and on top, and its anchor at ``anchor_frame`` when the rule
    moved it (None when it did not)."""
    if anchor_frame is not None:
        placed = with_window_frame(layout, anchor_id, anchor_frame)
    elif is_anchor_hidden:
        # Where it stands is where it belongs, but it is not on screen to stand there.
        placed = with_window_raised(layout, anchor_id)
    else:
        # Not touched at all, so its state survives: a window already snapped stays snapped rather than
        # being rewritten as the same rectangle in normal.
        placed = layout
    return with_window_frame(placed, window_id, opened)


def _pair_beside(shell: ShellState, target: _DesktopOpTarget, anchor: Window | None, window_id: WindowId) -> None:
    """Lay the window an ``open`` landed on beside ``anchor``, for the target client alone, at the frames
    ``paired_frames`` gives: the opened one against the anchor and on top of the stack, and the anchor wherever the
    rule leaves it, which is usually exactly where it was. An ``open`` that answered the anchor itself has nothing
    to pair it with. An anchor out of sight (minimized, or pulled out, which only a forced open pairs with) is
    shown where it stands."""
    if anchor is None or anchor.id == window_id:
        return
    # The desktop as the open left it: an edit reads the layout against the windows its desktop holds, and the
    # snapshot the op started from is one window short.
    desktop = shell.get_desktop(target.desktop.id)
    placement = placement_of(shell.read_desktop_layout(desktop, target.client_id), anchor.id)
    standing = backdrop_frame_of(frame_for_state(placement.frame, placement.state))
    kept, opened = paired_frames(standing)
    is_anchor_hidden = placement.is_minimized or placement.is_detached
    shell.edit_desktop_layout(
        desktop,
        target.client_id,
        lambda current: _with_pair_placed(
            current, anchor.id, kept if kept != standing else None, is_anchor_hidden, window_id, opened
        ),
    )


def _open(
    shell: ShellState, arguments: OpenArgs, target: _DesktopOpTarget, requester: OpRequester | None
) -> tuple[WindowId, _PopOutNotes]:
    """The ``open`` op for a settled client: a window found at the path that the client has popped out is raised in
    its own window rather than pulled back; a ``beside`` naming a popped-out window opens the window unpaired unless
    the open is forced, which brings that window back to pair with."""
    anchor = _beside_anchor(shell, arguments, target, requester)
    layout = shell.read_desktop_layout(target.desktop, target.client_id)
    unpaired_beside: WindowId | None = None
    is_anchor_detached = anchor is not None and placement_of(layout, anchor.id).is_detached
    if (
        anchor is not None
        and _is_detached_while_connected(shell, target.client_id, is_anchor_detached)
        and not arguments.force
    ):
        unpaired_beside = anchor.id
        anchor = None
    request = _open_request(shell, arguments, target.client_id, target.desktop.id)
    found = (
        find_window_at(target.desktop, request.app, request.path)
        if request.if_present is IfPresent.FOCUS and not arguments.minimized
        else None
    )
    is_found_detached = found is not None and placement_of(layout, found.id).is_detached
    if found is not None and _is_detached_while_connected(shell, target.client_id, is_found_detached):
        _raise_in_own_window(shell, found.id, target.client_id, requester)
        return found.id, _PopOutNotes(is_raised_in_own_window=True)
    window_id = shell.open_window(target.desktop.id, request, requester).window.id
    _pair_beside(shell, target, anchor, window_id)
    _switch_as_asked(shell, target)
    if not arguments.minimized:
        _announce_window_op(shell, LayoutOp.OPEN, window_id, target.client_id, requester)
    return window_id, _PopOutNotes(
        is_brought_back=is_found_detached or (anchor is not None and anchor.id != window_id and is_anchor_detached),
        unpaired_beside=unpaired_beside,
        has_no_desktop_window=not arguments.minimized and _has_no_desktop_window(shell, target.client_id),
    )


def _op_context(shell: ShellState, requester: OpRequester | None) -> ResponseReturnValue:
    clients = summarize_client_activity(shell.activity.read_events(), shell.broadcaster.get_connected_client_infos())
    logger.info("layout op=context requester={} clients={}", requester, len(clients))
    return model_response(ContextAnswer(clients=tuple(clients)))


def dispatch_desktop_op(shell: ShellState, body: OpBody) -> ResponseReturnValue:
    """Apply one verb of the op route (desktop contracts.md section 8): ``context`` answers the clients' recent
    activity, the inventory ops the inventory document, a whole-app ``refresh`` and the interface reload reach every
    client; the rest resolve their client and desktop, edit the files, and answer the resulting state."""
    requester = body.requester
    match body:
        case ContextBody():
            return _op_context(shell, requester)
        case InventoryBody():
            document = inventory_document(shell)
            logger.info("layout op={} requester={} desktops={}", body.op, requester, len(document.desktops))
            return model_response(InventoryOpAnswer.model_validate(dict(document)))
        case ReloadSystemInterfaceBody():
            return _reload_system_interface(shell, requester)
        case RefreshAppBody(args=arguments):
            return _refresh_app(shell, arguments.app, requester)
        case RefreshWindowBody(args=arguments):
            target = _resolve_target(shell, arguments, requester)
            refreshed = _refresh_window(shell, arguments, target, requester)
            _switch_as_asked(shell, target)
            return refreshed
        case OpenBody(args=arguments):
            # An open is the one client-scoped op that still means something with no client: the window is shared.
            if resolve_client(shell, arguments.client, requester) is None:
                return _open_unplaced(shell, arguments, requester)
            target = _resolve_target(shell, arguments, requester)
            window_id, notes = _open(shell, arguments, target, requester)
            return _applied(shell, body, target, window_id, notes)
        case LoadBody(args=arguments):
            target = _resolve_target(shell, arguments, requester)
            _switch_as_asked(shell, target)
            return _applied(shell, body, target, None, _PopOutNotes())
        case ShowBody(args=arguments):
            return _show(
                shell,
                arguments,
                _resolve_target(shell, arguments, requester),
                requester,
                is_for_attention=not arguments.is_asked_by_person,
            )
        case WindowOpBody(args=arguments):
            target = _resolve_target(shell, arguments, requester)
            window_id, notes = _op_window(shell, body.op, arguments, target, requester)
            notes = _after_window_op(shell, body.op, target, window_id, notes, requester)
            return _applied(shell, body, target, window_id, notes)
        case PlaceBody(args=arguments):
            target = _resolve_target(shell, arguments, requester)
            window_id, notes = _place(shell, arguments, target, requester)
            notes = _after_window_op(shell, body.op, target, window_id, notes, requester)
            return _applied(shell, body, target, window_id, notes)
        case NavigateBody(args=arguments):
            target = _resolve_target(shell, arguments, requester)
            window_id = _navigate(shell, arguments, target, requester)
            _switch_as_asked(shell, target)
            return _applied(shell, body, target, window_id, _PopOutNotes())
        case ShortcutsBody() | ShortcutSetBody() | ShortcutMoveBody() | ShortcutRemoveBody():
            return _op_shortcuts(shell, body, requester)
        case WallpaperBody(args=arguments):
            target = _resolve_target(shell, arguments, requester)
            shell.desktops.set_wallpaper(target.desktop.id, _existing_wallpaper(arguments.wallpaper))
            shell.broadcast_desktops_updated()
            _switch_as_asked(shell, target)
            return _applied(shell, body, target, None, _PopOutNotes())
        case _:
            assert_never(body)


def _announce_window_op(
    shell: ShellState,
    op: LayoutOp,
    window_id: WindowId,
    client_id: ClientId,
    requester: OpRequester | None,
    is_detached: bool | None = None,
) -> None:
    """Tell the target client's windows which window an op put in front of it, so a page that shows one window at a
    time (the phone layout) can switch to it, and, on a ``show`` naming a pulled-out window, the desktop's page and
    that window's solo page ask the embedder to raise its own desktop window; the op's own edit has already been
    written."""
    shell.broadcaster.broadcast_layout_op(
        LayoutOpMessage(
            op=op,
            args=LayoutOpMessageArgs(window=window_id, is_detached=is_detached),
            requester=requester_spelling(requester),
            target_client_id=client_id,
        )
    )


def _transient_answer(target_client_id: ClientId | None) -> ResponseReturnValue:
    return model_response(TransientOpAnswer(target_client_id=target_client_id))


def _reload_system_interface(shell: ShellState, requester: OpRequester | None) -> ResponseReturnValue:
    """The transient interface reload: every window of the shell, on every client."""
    shell.broadcaster.broadcast_layout_op(
        LayoutOpMessage(
            op=LayoutOp.RELOAD_SYSTEM_INTERFACE,
            args=LayoutOpMessageArgs(),
            requester=requester_spelling(requester),
            target_client_id=None,
        )
    )
    logger.info("layout op={} requester={} (every client)", LayoutOp.RELOAD_SYSTEM_INTERFACE, requester)
    return _transient_answer(None)


def _refresh_app(shell: ShellState, app: AppName, requester: OpRequester | None) -> ResponseReturnValue:
    """The transient whole-app ``refresh``: every page of the app on every client, so no client is targeted."""
    shell.require_app_entry(str(app))
    shell.broadcaster.broadcast_layout_op(
        LayoutOpMessage(
            op=LayoutOp.REFRESH,
            args=LayoutOpMessageArgs(app=app),
            requester=requester_spelling(requester),
            target_client_id=None,
        )
    )
    logger.info("layout op=refresh requester={} app={} (every client)", requester, app)
    return _transient_answer(None)


def _refresh_window(
    shell: ShellState, arguments: RefreshWindowArgs, target: _DesktopOpTarget, requester: OpRequester | None
) -> ResponseReturnValue:
    """The transient one-window ``refresh``: the window's page on the target client."""
    window = _named_window(shell, target, arguments.window, requester).window
    _announce_window_refresh(shell, window.id, target.client_id, requester)
    return _transient_answer(target.client_id)


def _announce_window_refresh(
    shell: ShellState, window_id: WindowId, client_id: ClientId, requester: OpRequester | None
) -> None:
    """Tell the client's pages to reload the window's page."""
    shell.broadcaster.broadcast_layout_op(
        LayoutOpMessage(
            op=LayoutOp.REFRESH,
            args=LayoutOpMessageArgs(window=window_id),
            requester=requester_spelling(requester),
            target_client_id=client_id,
        )
    )
    logger.info("layout op=refresh requester={} window={} client={}", requester, window_id, client_id)

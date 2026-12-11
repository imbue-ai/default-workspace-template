"""The pure editor over the desktop model (desktop-interface plan section 5.3, contracts.md section 10).

Pure functions over the frozen ``Desktop``, ``Window``, ``DesktopLayout``, and ``WindowPlacement`` records that
both the routes and the agent ops use: open, close, focus, minimize, restore, maximize, snap, place, detach,
reattach, and the shortcut edits, plus the geometry rules (cascade, the open frame, fit, snap zones, un-snap, the
grid, the nearest free cell, reading order, and the render-time placement of shortcuts). Every rule the frontend also
applies is written once here and once in TypeScript against the same constants and the shared vectors in
``docs/system/blueprint/desktop-interface/geometry_vectors.json``, which ``desktop_document_test.py`` runs.
"""

import math
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Final
from typing import assert_never
from urllib.parse import parse_qsl
from urllib.parse import urlsplit

from app_manifest.manifest import DefaultShortcut
from app_manifest.manifest import LocationScope
from app_manifest.manifest import ShortcutMode
from app_manifest.manifest import WindowOpensAt
from app_manifest.manifest import WindowSettings
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.registry import RegistryLaunchPath
from app_manifest.registry import RegistryRow
from pydantic import Field
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import ShowOutcome
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPage
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowState
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import Frame
from workspace_layout.records import GridCell
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import Window
from workspace_layout.records import WindowPlacement

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import AppPin
from imbue.system_interface.shell.data_types import ClientDesktopView
from imbue.system_interface.shell.data_types import DesktopChangeOutcome
from imbue.system_interface.shell.data_types import ShowChoice
from imbue.system_interface.shell.data_types import effective_launch_paths
from imbue.system_interface.shell.errors import GridSearchExhaustedError
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.errors import WindowNotFoundError
from imbue.system_interface.shell.primitives import mint_window_id

# The cascade rule (fixed, in fractions): window ``n`` of a client's desktop steps from the origin, cycling.
CASCADE_ORIGIN_X: Final[float] = 0.05
CASCADE_ORIGIN_Y: Final[float] = 0.06
CASCADE_STEP_X: Final[float] = 0.03
CASCADE_STEP_Y: Final[float] = 0.04
CASCADE_WIDTH: Final[float] = 0.6
CASCADE_HEIGHT: Final[float] = 0.7
CASCADE_CYCLE: Final[int] = 6

# Where a pinned window first shows (pinned-taskbar-entries plan section 4.3): most of the backdrop, a margin in on
# every side, so the welcome chat is what a new workspace opens on. On a large backdrop it is shrunk about its centre
# to at most a size in pixels, so the chat opens as a window there rather than filling the screen.
PINNED_WINDOW_FRAME: Final[Frame] = Frame(x=0.05, y=0.05, width=0.9, height=0.9)
PINNED_WINDOW_MAX_WIDTH_PIXELS: Final[float] = 1400.0
PINNED_WINDOW_MAX_HEIGHT_PIXELS: Final[float] = 1000.0

# How far in from the backdrop's edges a window whose app declares a corner to open in (``opens_at``) first shows.
OPEN_CORNER_INSET_PIXELS: Final[float] = 16.0

# The snap frames (fixed).
SNAPPED_LEFT_FRAME: Final[Frame] = Frame(x=0.0, y=0.0, width=0.5, height=1.0)
SNAPPED_RIGHT_FRAME: Final[Frame] = Frame(x=0.5, y=0.0, width=0.5, height=1.0)
MAXIMIZED_FRAME: Final[Frame] = Frame(x=0.0, y=0.0, width=1.0, height=1.0)


class Viewport(FrozenModel):
    """The whole viewport, the backdrop plus the taskbar's band below it: what a FULLSCREEN window renders at (the
    Screen spec, section 12). No frame in fractions of the backdrop reaches past the backdrop, so the viewport is its
    own value rather than a frame."""


VIEWPORT: Final[Viewport] = Viewport()

# How wide a window opened beside another is, and the width its anchor has to be under for the two to
# fit side by side at all.
PAIRED_WIDTH: Final[float] = 0.5
# Fractions divided and added back rarely land on the figure they came from; a gap this much under the
# width it has to hold is the width it has to hold.
_PAIRING_TOLERANCE: Final[float] = 1e-6

# The shell seeds a new desktop's shortcuts and places a shortcut added by an agent without knowing any
# backdrop, so it lays them out in reading order over a grid this many columns wide: one row along the
# top edge, wrapping only past a width (8 * 96 + 16 = 784px) no backdrop worth laying a full row out on
# is under. A stored cell past the last column a real backdrop holds is re-packed where it is drawn
# (``grid.ts`` ``placeShortcuts``), so a narrow backdrop still shows every shortcut.
SEED_GRID_COLUMNS: Final[int] = 8

DESKTOPS_FILE_VERSION: Final[int] = 1
PLACEMENTS_FILE_VERSION: Final[int] = 1


class BackdropSize(FrozenModel):
    """The backdrop in pixels: the viewport less the taskbar."""

    width: float = Field(description="Pixels")
    height: float = Field(description="Pixels")


class PixelRect(FrozenModel):
    """A rendered window rectangle in backdrop pixels."""

    x: float = Field(description="Pixels from the backdrop's left")
    y: float = Field(description="Pixels from the backdrop's top")
    width: float = Field(description="Pixels")
    height: float = Field(description="Pixels")


class FitMetrics(FrozenModel):
    """The theme metrics the fit rule reads (desktop contracts.md section 11)."""

    window_min_width: float = Field(description="Pixels a window is never rendered narrower than")
    window_min_height: float = Field(description="Pixels a window is never rendered shorter than")
    title_min_visible: float = Field(description="Pixels of the title bar that stay inside horizontally")
    title_bar_height: float = Field(description="Pixels; the whole title bar stays inside vertically")
    taskbar_height: float = Field(
        description="Pixels of the taskbar's band below the backdrop, which the viewport adds"
    )


class GridMetrics(FrozenModel):
    """The theme metrics the grid rule reads."""

    cell_width: float = Field(description="Pixels")
    cell_height: float = Field(description="Pixels")
    inset: float = Field(description="Pixels from the backdrop's top-left to the grid origin")


class GridDimensions(FrozenModel):
    """How many cells the backdrop holds."""

    columns: int = Field(ge=1, description="At least one")
    rows: int = Field(ge=1, description="At least one")


class PlacedShortcut(FrozenModel):
    """A shortcut with the cell it is drawn in, which may differ from its stored cell."""

    shortcut: DesktopShortcut = Field(description="The shortcut as stored")
    cell: GridCell = Field(description="The cell it draws in on this grid")


# Geometry: frames


@pure
def clamp_frame_into_unit_square(x: float, y: float, width: float, height: float) -> Frame:
    """The frame shifted (and, past the square's size, shrunk) so that it lies wholly inside the unit square."""
    clamped_width = min(max(width, 0.0), 1.0)
    clamped_height = min(max(height, 0.0), 1.0)
    clamped_x = min(max(x, 0.0), 1.0 - clamped_width)
    clamped_y = min(max(y, 0.0), 1.0 - clamped_height)
    return Frame(x=clamped_x, y=clamped_y, width=clamped_width, height=clamped_height)


@pure
def cascade_frame(placed_count: int) -> Frame:
    """The frame the ``placed_count``-th window a client places on a desktop opens at (zero-based, cycling)."""
    step = placed_count % CASCADE_CYCLE
    return clamp_frame_into_unit_square(
        CASCADE_ORIGIN_X + CASCADE_STEP_X * step,
        CASCADE_ORIGIN_Y + CASCADE_STEP_Y * step,
        CASCADE_WIDTH,
        CASCADE_HEIGHT,
    )


@pure
def frame_for_state(placement_frame: Frame, state: WindowState) -> Frame | Viewport:
    """The frame a window renders at: its own when normal, the fixed half or whole of the backdrop when snapped or
    maximized, and the whole viewport when fullscreen."""
    match state:
        case WindowState.NORMAL:
            return placement_frame
        case WindowState.SNAPPED_LEFT:
            return SNAPPED_LEFT_FRAME
        case WindowState.SNAPPED_RIGHT:
            return SNAPPED_RIGHT_FRAME
        case WindowState.MAXIMIZED:
            return MAXIMIZED_FRAME
        case WindowState.FULLSCREEN:
            return VIEWPORT
        case _ as unreachable:
            assert_never(unreachable)


@pure
def backdrop_frame_of(state_frame: Frame | Viewport) -> Frame:
    """The part of the backdrop a rendered frame covers: a fullscreen window covers all of it (and the taskbar too,
    which the backdrop's fractions cannot say); what a rule over backdrop frames, such as pairing, reads a window as."""
    if isinstance(state_frame, Viewport):
        return MAXIMIZED_FRAME
    return state_frame


@pure
def paired_frames(anchor: Frame) -> tuple[Frame, Frame]:
    """Where a window opened beside ``anchor`` goes, and where that leaves the anchor.

    The anchor keeps the shape its owner gave it wherever it can: it is only ever moved across, only
    when neither side of it has ``PAIRED_WIDTH`` to spare, and then by the least that opens that much
    on one side -- not to the edge, which is a long way to travel for room that was a nudge away. Its
    height and where it sits down the backdrop are never touched, and the opened window takes both, so
    the two read as a pair without the anchor having to become a shape nobody chose. An anchor wider
    than ``PAIRED_WIDTH`` is the one that must give, since no moving opens that much beside it.

    The opened window sits against the anchor rather than against the far edge: adjacent, the two read
    as one arrangement, where a gap between them would read as two windows that happen to be up.
    """
    beside = PAIRED_WIDTH
    if anchor.width > beside + _PAIRING_TOLERANCE:
        return (
            Frame(x=0.0, y=anchor.y, width=beside, height=anchor.height),
            Frame(x=beside, y=anchor.y, width=beside, height=anchor.height),
        )
    room_to_the_right = 1.0 - (anchor.x + anchor.width)
    if room_to_the_right >= beside - _PAIRING_TOLERANCE:
        return anchor, Frame(x=anchor.x + anchor.width, y=anchor.y, width=beside, height=anchor.height)
    if anchor.x >= beside - _PAIRING_TOLERANCE:
        return anchor, Frame(x=anchor.x - beside, y=anchor.y, width=beside, height=anchor.height)
    # Neither side has the room. Opening it on the right costs the anchor the ``beside - room_to_the_right``
    # it is short by, and on the left the ``beside - anchor.x`` it is short by, so the nearer side to open
    # is the one that already has more of the room. A tie goes right, where the pair reads in order.
    if anchor.x <= room_to_the_right:
        return (
            Frame(x=beside - anchor.width, y=anchor.y, width=anchor.width, height=anchor.height),
            Frame(x=beside, y=anchor.y, width=beside, height=anchor.height),
        )
    return (
        Frame(x=beside, y=anchor.y, width=anchor.width, height=anchor.height),
        Frame(x=0.0, y=anchor.y, width=beside, height=anchor.height),
    )


@pure
def fit_frame_to_backdrop(frame: Frame, backdrop: BackdropSize, metrics: FitMetrics) -> PixelRect:
    """The fit rule (render only): fractions to pixels, the minimum size enforced, the title bar nudged into view."""
    width = max(frame.width * backdrop.width, metrics.window_min_width)
    height = max(frame.height * backdrop.height, metrics.window_min_height)
    scaled_x = frame.x * backdrop.width
    scaled_y = frame.y * backdrop.height
    # Horizontally at least the minimum visible title width stays inside, on either side.
    visible = min(metrics.title_min_visible, width)
    x = min(max(scaled_x, visible - width), backdrop.width - visible)
    # Vertically the whole title bar stays inside, and the top edge is never above the backdrop's.
    y = max(min(scaled_y, backdrop.height - metrics.title_bar_height), 0.0)
    return PixelRect(x=x, y=y, width=width, height=height)


@pure
def viewport_rect(backdrop: BackdropSize, taskbar_height: float) -> PixelRect:
    """The viewport in backdrop pixels: the backdrop from its top-left corner, plus the taskbar's band below it."""
    return PixelRect(x=0.0, y=0.0, width=backdrop.width, height=backdrop.height + taskbar_height)


@pure
def fit_state_frame(state_frame: Frame | Viewport, backdrop: BackdropSize, metrics: FitMetrics) -> PixelRect:
    """The rectangle a rendered frame takes: the fit rule for a frame, the viewport as it is for the viewport."""
    if isinstance(state_frame, Viewport):
        return viewport_rect(backdrop, metrics.taskbar_height)
    return fit_frame_to_backdrop(state_frame, backdrop, metrics)


@pure
def snap_zone_for_release(
    pointer_x: float, pointer_y: float, backdrop: BackdropSize, threshold: float
) -> WindowState | None:
    """The state a drag released at the pointer snaps to, or None outside every zone; the top edge wins a corner."""
    if pointer_y <= threshold:
        return WindowState.MAXIMIZED
    if pointer_x <= threshold:
        return WindowState.SNAPPED_LEFT
    if pointer_x >= backdrop.width - threshold:
        return WindowState.SNAPPED_RIGHT
    return None


@pure
def unsnap_frame(
    kept_frame: Frame, pointer_x: float, pointer_y: float, grab_fraction: float, grab_offset_y: float
) -> Frame:
    """The un-snap rule: the kept frame's size, hung so the pointer (in fractions of the backdrop) sits at
    ``grab_fraction`` across the title bar and ``grab_offset_y`` below the window's top, then clamped."""
    return clamp_frame_into_unit_square(
        pointer_x - grab_fraction * kept_frame.width,
        pointer_y - grab_offset_y,
        kept_frame.width,
        kept_frame.height,
    )


# Geometry: the grid


@pure
def grid_dimensions(backdrop: BackdropSize, metrics: GridMetrics) -> GridDimensions:
    return GridDimensions(
        columns=max(1, math.floor((backdrop.width - metrics.inset) / metrics.cell_width)),
        rows=max(1, math.floor((backdrop.height - metrics.inset) / metrics.cell_height)),
    )


@pure
def reading_order_cell(index: int, columns: int) -> GridCell:
    return GridCell(column=index % columns, row=index // columns)


@pure
def _clamp_cell_into_grid(cell: GridCell, dimensions: GridDimensions) -> GridCell:
    return GridCell(column=min(cell.column, dimensions.columns - 1), row=min(cell.row, dimensions.rows - 1))


@pure
def _is_cell_inside_grid(cell: GridCell, dimensions: GridDimensions) -> bool:
    return cell.column < dimensions.columns and cell.row < dimensions.rows


@pure
def _cell_distance(first: GridCell, second: GridCell) -> float:
    return math.hypot(first.column - second.column, first.row - second.row)


@pure
def _nearness_key(cell: GridCell, target: GridCell) -> tuple[float, int, int]:
    """Sorts cells by Euclidean distance from the target, ties by lower column then lower row."""
    return (_cell_distance(cell, target), cell.column, cell.row)


@pure
def _nearest_of(candidates: Sequence[GridCell], target: GridCell) -> GridCell | None:
    """The candidate at the least Euclidean distance from the target, ties by lower column then lower row."""
    if not candidates:
        return None
    return min(candidates, key=lambda cell: _nearness_key(cell, target))


@pure
def nearest_free_cell(
    target: GridCell, occupied: AbstractSet[GridCell], dimensions: GridDimensions | None
) -> GridCell:
    """The nearest free cell to the target clamped into the grid (ties by lower column then lower row).

    With dimensions the search is over the grid, and a grid with no free cell answers the clamped target
    itself; without dimensions (the shell placing a shortcut with no backdrop in sight) the grid is
    unbounded below and to the right, so a free cell always exists within a few rings of the target.
    """
    if dimensions is not None:
        clamped = _clamp_cell_into_grid(target, dimensions)
        free = [
            GridCell(column=column, row=row)
            for column in range(dimensions.columns)
            for row in range(dimensions.rows)
            if GridCell(column=column, row=row) not in occupied
        ]
        nearest = _nearest_of(free, clamped)
        return nearest if nearest is not None else clamped
    if target not in occupied:
        return target
    # The search widens a square around the target one ring at a time. A square one wider than the number of
    # occupied cells cannot be fully occupied, so a candidate turns up within that many rings; and since every
    # cell outside a square of radius R lies at least R + 1 away, the best candidate is final once the square
    # has grown past its distance, which takes at most sqrt(2) times as many rings again.
    best: GridCell | None = None
    for radius in range(1, 2 * (len(occupied) + 2)):
        square = [
            GridCell(column=column, row=row)
            for column in range(max(0, target.column - radius), target.column + radius + 1)
            for row in range(max(0, target.row - radius), target.row + radius + 1)
            if GridCell(column=column, row=row) not in occupied
        ]
        nearest = _nearest_of(square, target)
        if nearest is not None and (best is None or _nearness_key(nearest, target) < _nearness_key(best, target)):
            best = nearest
        if best is not None and radius + 1 > _cell_distance(best, target):
            return best
    raise GridSearchExhaustedError("the unbounded grid always holds a free cell")


@pure
def _first_free_cell_in_reading_order(occupied: AbstractSet[GridCell], columns: int) -> GridCell:
    index = 0
    while reading_order_cell(index, columns) in occupied:
        index += 1
    return reading_order_cell(index, columns)


@pure
def place_shortcuts(shortcuts: Sequence[DesktopShortcut], dimensions: GridDimensions) -> list[PlacedShortcut]:
    """The render-time placement: every shortcut whose stored cell is inside the grid and unclaimed takes it,
    in shortcut order; every other shortcut takes the nearest free cell to its clamped stored cell, in order."""
    claimed: set[GridCell] = set()
    placed_by_index: dict[int, GridCell] = {}
    for index, shortcut in enumerate(shortcuts):
        if _is_cell_inside_grid(shortcut.cell, dimensions) and shortcut.cell not in claimed:
            claimed.add(shortcut.cell)
            placed_by_index[index] = shortcut.cell
    for index, shortcut in enumerate(shortcuts):
        if index in placed_by_index:
            continue
        cell = nearest_free_cell(shortcut.cell, claimed, dimensions)
        claimed.add(cell)
        placed_by_index[index] = cell
    return [PlacedShortcut(shortcut=shortcut, cell=placed_by_index[index]) for index, shortcut in enumerate(shortcuts)]


# Desktops: windows


@pure
def find_window(desktop: Desktop, window_id: WindowId) -> Window | None:
    return next((window for window in desktop.windows if window.id == window_id), None)


@pure
def require_window(desktop: Desktop, window_id: WindowId) -> Window:
    window = find_window(desktop, window_id)
    if window is None:
        raise WindowNotFoundError(str(window_id))
    return window


@pure
def find_window_at(desktop: Desktop, app: AppName, path: WindowPath) -> Window | None:
    """The window of ``app`` at exactly ``path`` on the desktop, in opening order, or None."""
    return next((window for window in desktop.windows if window.app == app and window.path == path), None)


@pure
def with_window_opened(desktop: Desktop, window: Window) -> Desktop:
    return desktop.model_copy_update(to_update(desktop.field_ref().windows, (*desktop.windows, window)))


@pure
def without_window(desktop: Desktop, window_id: WindowId) -> Desktop:
    return desktop.model_copy_update(
        to_update(desktop.field_ref().windows, tuple(window for window in desktop.windows if window.id != window_id))
    )


@pure
def with_window_location(desktop: Desktop, window_id: WindowId, path: WindowPath, title: WindowTitle) -> Desktop:
    """The desktop with the window's path and title replaced; the same object when nothing changes."""
    window = require_window(desktop, window_id)
    if window.path == path and window.title == title:
        return desktop
    updated = window.model_copy_update(
        to_update(window.field_ref().path, path),
        to_update(window.field_ref().title, title),
    )
    return desktop.model_copy_update(
        to_update(
            desktop.field_ref().windows,
            tuple(updated if candidate.id == window_id else candidate for candidate in desktop.windows),
        )
    )


# Desktops: pinned windows (pinned-taskbar-entries plan section 3.2)


@pure
def pinned_apps(rows: Sequence[RegistryRow]) -> tuple[AppPin, ...]:
    """The pinned apps: every registered, non-internal app whose row carries a pin, in registry order."""
    return tuple(AppPin(app=row.name, pin=row.pin) for row in rows if row.pin is not None and not row.internal)


def pinned_window(app_pin: AppPin, now: datetime) -> Window:
    """The record an ensure creates: the pin's home path, an empty title, pinned, with the pin's scope."""
    return Window(
        id=mint_window_id(),
        app=app_pin.app,
        path=WindowPath(str(app_pin.pin.path)),
        title=WindowTitle(""),
        opened_at=now,
        is_pinned=True,
        scope=app_pin.pin.scope,
    )


@pure
def _as_pinned(window: Window, app_pin: AppPin) -> Window:
    """The window adopted as the app's pinned window: marked, given the pin's scope, and, when independent, its
    shared path and title set to the home path and nothing (each client keeps its own from then on; the shared
    record carries the home path at all times)."""
    scope = app_pin.pin.scope
    is_independent = scope is LocationScope.INDEPENDENT
    path = WindowPath(str(app_pin.pin.path)) if is_independent else window.path
    title = WindowTitle("") if is_independent else window.title
    if window.is_pinned and window.scope is scope and window.path == path and window.title == title:
        return window
    return window.model_copy_update(
        to_update(window.field_ref().is_pinned, True),
        to_update(window.field_ref().scope, scope),
        to_update(window.field_ref().path, path),
        to_update(window.field_ref().title, title),
    )


def _with_pinned_window_ensured(desktop: Desktop, app_pin: AppPin, now: datetime) -> Desktop:
    """The desktop holding the app's pinned window: the one already marked, else the earliest-opened window of the
    app at the home path adopted, else a new one (minted here, so not pure)."""
    home_path = WindowPath(str(app_pin.pin.path))
    marked = next((window for window in desktop.windows if window.app == app_pin.app and window.is_pinned), None)
    adoptable = marked if marked is not None else find_window_at(desktop, app_pin.app, home_path)
    if adoptable is None:
        return with_window_opened(desktop, pinned_window(app_pin, now))
    adopted = _as_pinned(adoptable, app_pin)
    if adopted is adoptable:
        return desktop
    return desktop.model_copy_update(
        to_update(
            desktop.field_ref().windows,
            tuple(adopted if candidate.id == adoptable.id else candidate for candidate in desktop.windows),
        )
    )


def with_pinned_windows_ensured(desktop: Desktop, pins: Sequence[AppPin], now: datetime) -> DesktopChangeOutcome:
    """The desktop holding exactly one pinned window per pinned app, adopting or creating as needed, and whether that
    changed it. Not pure: a window the desktop lacks is minted here."""
    ensured = desktop
    for app_pin in pins:
        ensured = _with_pinned_window_ensured(ensured, app_pin, now)
    return DesktopChangeOutcome(desktop=ensured, is_written=ensured is not desktop)


@pure
def without_pin_marks(desktop: Desktop, pinned_app_names: AbstractSet[AppName]) -> Desktop:
    """The desktop with every pinned window of an app no longer pinned turned back into an ordinary window; the same
    object when none is."""
    if not any(window.is_pinned and window.app not in pinned_app_names for window in desktop.windows):
        return desktop
    return desktop.model_copy_update(
        to_update(
            desktop.field_ref().windows,
            tuple(
                window.model_copy_update(to_update(window.field_ref().is_pinned, False))
                if window.is_pinned and window.app not in pinned_app_names
                else window
                for window in desktop.windows
            ),
        )
    )


@pure
def path_carries_marker(path: WindowPath, marker: str) -> bool:
    """Whether a path holds ``marker`` as one of its segments or as a query parameter's value (what ``self`` matches)."""
    split = urlsplit(str(path))
    if marker in split.path.split("/"):
        return True
    return any(value == marker for _name, value in parse_qsl(split.query, keep_blank_values=True))


# Desktops: shortcuts


@pure
def _is_same_target(shortcut: DesktopShortcut, app: AppName, launch: LaunchPathId) -> bool:
    return shortcut.target.app == app and shortcut.target.launch == launch


@pure
def _find_shortcut(desktop: Desktop, app: AppName, launch: LaunchPathId) -> DesktopShortcut | None:
    return next((shortcut for shortcut in desktop.shortcuts if _is_same_target(shortcut, app, launch)), None)


@pure
def _occupied_cells(shortcuts: Sequence[DesktopShortcut]) -> set[GridCell]:
    return {shortcut.cell for shortcut in shortcuts}


@pure
def with_shortcut(desktop: Desktop, shortcut: DesktopShortcut) -> Desktop:
    """The desktop with the shortcut, replacing the entry for the same (app, launch) in place or appending it."""
    existing = _find_shortcut(desktop, shortcut.target.app, shortcut.target.launch)
    if existing is None:
        shortcuts = (*desktop.shortcuts, shortcut)
    else:
        shortcuts = tuple(shortcut if candidate is existing else candidate for candidate in desktop.shortcuts)
    return desktop.model_copy_update(to_update(desktop.field_ref().shortcuts, shortcuts))


@pure
def without_shortcut(desktop: Desktop, app: AppName, launch: LaunchPathId) -> Desktop:
    return desktop.model_copy_update(
        to_update(
            desktop.field_ref().shortcuts,
            tuple(shortcut for shortcut in desktop.shortcuts if not _is_same_target(shortcut, app, launch)),
        )
    )


@pure
def with_shortcut_moved(desktop: Desktop, app: AppName, launch: LaunchPathId, cell: GridCell) -> Desktop:
    """The desktop with the shortcut in ``cell``; a shortcut already there moves to the nearest free cell."""
    moved = _find_shortcut(desktop, app, launch)
    if moved is None:
        return desktop
    occupant = next(
        (shortcut for shortcut in desktop.shortcuts if shortcut.cell == cell and shortcut is not moved), None
    )
    others = tuple(shortcut for shortcut in desktop.shortcuts if shortcut is not moved and shortcut is not occupant)
    displaced_cell = nearest_free_cell(cell, _occupied_cells(others) | {cell}, None) if occupant is not None else None
    shortcuts: list[DesktopShortcut] = []
    for shortcut in desktop.shortcuts:
        if shortcut is moved:
            shortcuts.append(shortcut.model_copy_update(to_update(shortcut.field_ref().cell, cell)))
        elif shortcut is occupant and displaced_cell is not None:
            shortcuts.append(shortcut.model_copy_update(to_update(shortcut.field_ref().cell, displaced_cell)))
        else:
            shortcuts.append(shortcut)
    return desktop.model_copy_update(to_update(desktop.field_ref().shortcuts, tuple(shortcuts)))


@pure
def next_shortcut_cell(desktop: Desktop) -> GridCell:
    """Where a shortcut added with no cell goes: the first free cell in reading order over the seeding grid."""
    return _first_free_cell_in_reading_order(_occupied_cells(desktop.shortcuts), SEED_GRID_COLUMNS)


@pure
def with_shortcuts_shared(desktops: Sequence[Desktop], leader_id: DesktopId | None) -> tuple[Desktop, ...]:
    """The desktops with each owner's desktops holding the same shortcuts, since one person's desktops all show the
    same shortcuts in the same cells and another person's are their own: the leader's for the leader's owner, and
    each other owner's first desktop's for theirs. A desktop that already holds them is the same object, so a caller
    can tell whether anything changed."""
    leader_by_owner: dict[ParticipantKey | None, Desktop] = {}
    for desktop in desktops:
        leader_by_owner.setdefault(desktop.owner, desktop)
    leader = next((desktop for desktop in desktops if desktop.id == leader_id), None)
    if leader is not None:
        leader_by_owner[leader.owner] = leader
    return tuple(
        desktop
        if desktop.shortcuts == leader_by_owner[desktop.owner].shortcuts
        else desktop.model_copy_update(
            to_update(desktop.field_ref().shortcuts, leader_by_owner[desktop.owner].shortcuts)
        )
        for desktop in desktops
    )


@pure
def first_desktop_of(desktops: Sequence[Desktop], owner: ParticipantKey | None) -> Desktop | None:
    """The owner's first desktop in display order; None when they have none."""
    return next((desktop for desktop in desktops if desktop.owner == owner), None)


@pure
def default_launch_path_id(row: RegistryRow) -> LaunchPathId | None:
    """The launch path an app's first offered default shortcut names; None when it declares none it offers."""
    offered = {launch_path.id for launch_path in effective_launch_paths(row)}
    return next((shortcut.launch for shortcut in row.default_shortcuts if shortcut.launch in offered), None)


@pure
def desktop_seeded_from(
    source: Desktop,
    desktop_id: DesktopId,
    name: str,
    color: str,
    glyph: int,
    # One fresh id per window of ``source``, in that order.
    window_ids: Sequence[WindowId],
    opened_at: datetime,
    # Whose desktop it is: the visitor it is seeded for (the multiplayer spec, section 8.1).
    owner: ParticipantKey | None,
) -> Desktop:
    """A new desktop holding the source's shortcuts, wallpaper, and a window at each of its windows' paths (desktop
    plan section 3.10): the same pages, as new windows, so closing one closes nothing of the source's. A pinned
    window comes over pinned, with its scope, so the pinned-window ensure that runs on every read finds it and mints
    no second one."""
    if len(window_ids) != len(source.windows):
        raise InvalidShellValueError(f"seeding needs {len(source.windows)} window id(s), got {len(window_ids)}")
    return Desktop(
        id=desktop_id,
        name=name,
        color=color,
        glyph=glyph,
        wallpaper=source.wallpaper,
        shortcuts=source.shortcuts,
        owner=owner,
        windows=tuple(
            Window(
                id=window_id,
                app=window.app,
                path=window.path,
                title=window.title,
                opened_at=opened_at,
                is_pinned=window.is_pinned,
                scope=window.scope,
            )
            for window, window_id in zip(source.windows, window_ids, strict=True)
        ),
    )


@pure
def launcher_order(rows: Sequence[RegistryRow]) -> tuple[RegistryRow, ...]:
    """The rows in the order the workspace lists their apps: every row declaring a ``launcher_rank``, lowest first
    and registry order breaking a tie, then every row declaring none, in registry order. The launcher orders its
    rows this way in the frontend (``model/launch.ts``); the desktop seeds its shortcuts in it too, so one manifest
    key decides where an app sits in both and neither depends on the order the apps happened to register in."""
    ranked = [(row.launcher_rank, row) for row in rows if row.launcher_rank is not None]
    return (
        *(row for _, row in sorted(ranked, key=lambda entry: entry[0])),
        *(row for row in rows if row.launcher_rank is None),
    )


@pure
def _takes_text_mention_or_app(launch_path: RegistryLaunchPath) -> bool:
    """Whether the launch path needs something filled in: typed or drafted text, a mention of a person, or an app."""
    return (
        launch_path.text_param is not None
        or launch_path.draft_param is not None
        or launch_path.mention_param is not None
        or launch_path.app_params is not None
    )


@pure
def _default_shortcut_choices(row: RegistryRow) -> tuple[DefaultShortcut, ...]:
    """The shortcuts an app is given on a desktop: each of its declared ``default_shortcuts`` that names a launch path
    it offers, whether or not that path takes text; else, for a supervised app (one whose row names a ``program``)
    that declares none, its first launch path that takes no typed or drafted text, no mention, and no app, or its
    first launch path when every one takes one, focusing. A manifest-less row with no program (a preview, an isolated
    test server) gets none, and neither does an internal app."""
    if row.internal:
        return ()
    offered = effective_launch_paths(row)
    if row.default_shortcuts:
        offered_ids = {path.id for path in offered}
        return tuple(shortcut for shortcut in row.default_shortcuts if shortcut.launch in offered_ids)
    if row.program is None:
        return ()
    first = next((path for path in offered if not _takes_text_mention_or_app(path)), offered[0])
    return (DefaultShortcut(launch=first.id, mode=ShortcutMode.FOCUS),)


@pure
def _laid_out_in_reading_order(shortcuts: Sequence[DesktopShortcut]) -> tuple[DesktopShortcut, ...]:
    return tuple(
        shortcut.model_copy_update(to_update(shortcut.field_ref().cell, reading_order_cell(index, SEED_GRID_COLUMNS)))
        for index, shortcut in enumerate(shortcuts)
    )


@pure
def seed_desktop_shortcuts(rows: Sequence[RegistryRow]) -> tuple[DesktopShortcut, ...]:
    """A new desktop's shortcuts: the default shortcuts (``_default_shortcut_choices``) of every app but one whose
    manifest keeps them off the desktop (``seeds_shortcuts = false``: the launcher lists the app, and the user adds
    its shortcut there), in launcher order and each app's own order, laid out in reading order from the grid
    origin."""
    return _laid_out_in_reading_order(
        [
            DesktopShortcut(
                target=ShortcutTarget(app=row.name, launch=choice.launch),
                mode=choice.mode,
                cell=GridCell(column=0, row=0),
            )
            for row in launcher_order(rows)
            if row.seeds_shortcuts
            for choice in _default_shortcut_choices(row)
        ]
    )


@pure
def default_shortcut_targets(rows: Sequence[RegistryRow]) -> frozenset[ShortcutTarget]:
    """The targets a desktop is seeded with a shortcut of (``_default_shortcut_choices``)."""
    return frozenset(shortcut.target for shortcut in seed_desktop_shortcuts(rows))


@pure
def first_default_shortcut_targets(
    rows: Sequence[RegistryRow], apps: AbstractSet[AppName]
) -> frozenset[ShortcutTarget]:
    """The first default shortcut target of each registered app in ``apps``: the one shortcut an app was offered
    before an app could have several."""
    targets: set[ShortcutTarget] = set()
    for row in rows:
        choices = _default_shortcut_choices(row) if row.name in apps else ()
        if choices:
            targets.add(ShortcutTarget(app=row.name, launch=choices[0].launch))
    return frozenset(targets)


@pure
def shortcut_targets_on(desktops: Sequence[Desktop]) -> frozenset[ShortcutTarget]:
    return frozenset(shortcut.target for desktop in desktops for shortcut in desktop.shortcuts)


@pure
def default_shortcut_targets_on(desktop: Desktop, rows: Sequence[RegistryRow]) -> frozenset[ShortcutTarget]:
    """The default shortcut targets the desktop holds a shortcut of."""
    return default_shortcut_targets(rows) & shortcut_targets_on((desktop,))


@pure
def without_shortcuts_of_unregistered_apps(desktop: Desktop, rows: Sequence[RegistryRow]) -> Desktop:
    """The desktop without the shortcuts of every app no row registers, since nothing runs them (an app a release
    retired, whose row the update removed, or a torn-down preview). The same object when it holds none."""
    registered = {row.name for row in rows}
    kept = tuple(shortcut for shortcut in desktop.shortcuts if shortcut.target.app in registered)
    if len(kept) == len(desktop.shortcuts):
        return desktop
    return desktop.model_copy_update(to_update(desktop.field_ref().shortcuts, kept))


@pure
def with_default_shortcuts_offered(
    desktop: Desktop, rows: Sequence[RegistryRow], offered: AbstractSet[ShortcutTarget]
) -> Desktop:
    """The desktop holding every default shortcut of the registered apps whose target is not in ``offered`` (desktop
    plan section 3.2): none is added for a target the desktop already holds; a desktop whose shortcuts are exactly the
    seed of the offered targets is seeded again from every registered app, so it stands in launcher order however late
    each app registered; any other desktop gets each missing shortcut, in launcher order, at the next free cell in
    reading order, with nothing it holds moved. The same object when nothing is missing."""
    seeded = seed_desktop_shortcuts(rows)
    missing = [
        shortcut
        for shortcut in seeded
        if shortcut.target not in offered
        and _find_shortcut(desktop, shortcut.target.app, shortcut.target.launch) is None
    ]
    if not missing:
        return desktop
    if desktop.shortcuts == _laid_out_in_reading_order(
        [shortcut for shortcut in seeded if shortcut.target in offered]
    ):
        return desktop.model_copy_update(to_update(desktop.field_ref().shortcuts, seeded))
    extended = desktop
    for shortcut in missing:
        extended = with_shortcut(
            extended, shortcut.model_copy_update(to_update(shortcut.field_ref().cell, next_shortcut_cell(extended)))
        )
    return extended


# Layouts: placements


@pure
def default_placement(window_id: WindowId, stored_count: int) -> WindowPlacement:
    """What a window with no placement reads as: the cascade frame at the bottom of the stack, minimized."""
    return WindowPlacement(
        window_id=window_id, frame=cascade_frame(stored_count), state=WindowState.NORMAL, is_minimized=True
    )


@pure
def _fraction_capped_at_pixels(fraction: float, backdrop_length: float, max_pixels: float) -> float:
    if fraction * backdrop_length <= max_pixels:
        return fraction
    return max_pixels / backdrop_length


@pure
def pinned_window_frame(backdrop: BackdropSize | None) -> Frame:
    """Where a pinned window a client has never placed first shows on the client's backdrop: the pinned frame shrunk
    about its centre to at most the pinned window's largest size, or the pinned frame itself while the backdrop's
    size is unknown."""
    if backdrop is None:
        return PINNED_WINDOW_FRAME
    width = _fraction_capped_at_pixels(PINNED_WINDOW_FRAME.width, backdrop.width, PINNED_WINDOW_MAX_WIDTH_PIXELS)
    height = _fraction_capped_at_pixels(PINNED_WINDOW_FRAME.height, backdrop.height, PINNED_WINDOW_MAX_HEIGHT_PIXELS)
    return Frame(
        x=PINNED_WINDOW_FRAME.x + (PINNED_WINDOW_FRAME.width - width) / 2,
        y=PINNED_WINDOW_FRAME.y + (PINNED_WINDOW_FRAME.height - height) / 2,
        width=width,
        height=height,
    )


@pure
def with_pinned_windows_placed(
    layout: DesktopLayout, desktop: Desktop, backdrop: BackdropSize | None
) -> DesktopLayout:
    """The layout with a placement for each pinned window the client has never placed: at the pinned frame for the
    client's backdrop, normal, minimized, at the bottom of the stack in opening order. What a client's layout reads
    as, so the first restore of a pinned window lands there rather than at the cascade; the same object when every
    pinned window is placed."""
    placed = {placement.window_id for placement in layout.placements}
    frame = pinned_window_frame(backdrop)
    missing = tuple(
        WindowPlacement(window_id=window.id, frame=frame, state=WindowState.NORMAL, is_minimized=True)
        for window in desktop.windows
        if window.is_pinned and window.id not in placed
    )
    if not missing:
        return layout
    return layout.model_copy_update(to_update(layout.field_ref().placements, (*missing, *layout.placements)))


@pure
def is_open_frame_declared(settings: WindowSettings) -> bool:
    return (
        settings.opens_at is not WindowOpensAt.CASCADE
        or settings.open_width is not None
        or settings.open_height is not None
    )


@pure
def open_frame(settings: WindowSettings, backdrop: BackdropSize | None, placed_count: int) -> Frame:
    """Where a window of an app with ``settings`` first shows on a client's backdrop, ``placed_count`` windows
    already placed there: the cascade frame, at the width and height the app declares in pixels (each at most the
    backdrop's), and in the corner it declares, ``OPEN_CORNER_INSET_PIXELS`` in from the backdrop's edges. The cascade
    frame itself while the backdrop's size is unknown, since a size in pixels means nothing without it."""
    cascade = cascade_frame(placed_count)
    if backdrop is None or not is_open_frame_declared(settings):
        return cascade
    width = cascade.width if settings.open_width is None else min(settings.open_width / backdrop.width, 1.0)
    height = cascade.height if settings.open_height is None else min(settings.open_height / backdrop.height, 1.0)
    match settings.opens_at:
        case WindowOpensAt.CASCADE:
            return clamp_frame_into_unit_square(cascade.x, cascade.y, width, height)
        case WindowOpensAt.BOTTOM_LEFT:
            return clamp_frame_into_unit_square(
                OPEN_CORNER_INSET_PIXELS / backdrop.width,
                1.0 - height - OPEN_CORNER_INSET_PIXELS / backdrop.height,
                width,
                height,
            )
        case _ as unreachable:
            assert_never(unreachable)


@pure
def with_declared_windows_placed(
    layout: DesktopLayout,
    desktop: Desktop,
    backdrop: BackdropSize | None,
    settings_by_app: Mapping[AppName, WindowSettings],
) -> DesktopLayout:
    """The layout with a placement for each window the client has never placed whose app declares where or at what
    size its windows first show, but a pinned one, whose first frame is the pinned frame: at its ``open_frame`` for
    the client's backdrop, normal, minimized, at the bottom of the stack in opening order. What a client's layout
    reads as, so the first restore of such a window lands where its app says rather than at the cascade; the same
    object when there is none, and while the backdrop's size is unknown."""
    if backdrop is None:
        return layout
    placed = {placement.window_id for placement in layout.placements}
    missing: list[WindowPlacement] = []
    for window in desktop.windows:
        settings = settings_by_app.get(window.app)
        if window.is_pinned or window.id in placed or settings is None or not is_open_frame_declared(settings):
            continue
        frame = open_frame(settings, backdrop, len(layout.placements))
        missing.append(WindowPlacement(window_id=window.id, frame=frame, state=WindowState.NORMAL, is_minimized=True))
    if not missing:
        return layout
    return layout.model_copy_update(to_update(layout.field_ref().placements, (*missing, *layout.placements)))


@pure
def opened_placement(
    window_id: WindowId,
    placed_count: int,
    is_minimized: bool,
    settings: WindowSettings,
    backdrop: BackdropSize | None,
) -> WindowPlacement:
    """The placement an open writes for the requesting client: at the window's ``open_frame``, normal, shown unless
    the open asked for it minimized (an agent surfacing something without pulling it over the user's work)."""
    return WindowPlacement(
        window_id=window_id,
        frame=open_frame(settings, backdrop, placed_count),
        state=WindowState.NORMAL,
        is_minimized=is_minimized,
    )


@pure
def drop_stale_placements(layout: DesktopLayout, live_window_ids: AbstractSet[WindowId]) -> DesktopLayout:
    """The layout without every placement naming a window the desktop no longer holds; the same object when none does."""
    kept = tuple(placement for placement in layout.placements if placement.window_id in live_window_ids)
    if len(kept) == len(layout.placements):
        return layout
    return layout.model_copy_update(to_update(layout.field_ref().placements, kept))


@pure
def effective_placements(layout: DesktopLayout, desktop: Desktop) -> tuple[WindowPlacement, ...]:
    """Every window of the desktop placed: the stored placements in their order (stale ones dropped), with the
    windows the layout lacks read as the default placement at the start of the list, in opening order."""
    live_ids = {window.id for window in desktop.windows}
    stored = tuple(placement for placement in layout.placements if placement.window_id in live_ids)
    stored_ids = {placement.window_id for placement in stored}
    missing = tuple(
        default_placement(window.id, len(stored)) for window in desktop.windows if window.id not in stored_ids
    )
    return (*missing, *stored)


@pure
def is_placement_shown(placement: WindowPlacement) -> bool:
    """Whether a placement is on the desktop's screen: neither minimized nor pulled out."""
    return not placement.is_minimized and not placement.is_detached


@pure
def is_placement_on_screen(placement: WindowPlacement) -> bool:
    """Whether the window is on the client's screen somewhere: on the desktop, or pulled out (its desktop window is
    on screen whether or not it is also minimized)."""
    return placement.is_detached or not placement.is_minimized


@pure
def focused_window_id(placements: Sequence[WindowPlacement]) -> WindowId | None:
    """The last placement that is shown (neither minimized nor pulled out); None when the backdrop has focus."""
    return next((placement.window_id for placement in reversed(placements) if is_placement_shown(placement)), None)


@pure
def most_recently_focused_window_of_app(layout: DesktopLayout, desktop: Desktop, app: AppName) -> Window | None:
    """The window of ``app`` nearest the top of this client's stack, minimized or not, or None."""
    windows_by_id = {window.id: window for window in desktop.windows}
    for placement in reversed(effective_placements(layout, desktop)):
        window = windows_by_id.get(placement.window_id)
        if window is not None and window.app == app:
            return window
    return None


@pure
def stacked_windows(view: ClientDesktopView) -> list[tuple[Window, WindowPlacement]]:
    """The desktop's windows as the client sees them, frontmost first in the client's stack, each with its placement."""
    seen_by_id = {window.id: window for window in view.seen_windows}
    return [
        (seen_by_id[placement.window_id], placement)
        for placement in reversed(effective_placements(view.layout, view.desktop))
        if placement.window_id in seen_by_id
    ]


@pure
def page_of_path(path: str) -> str:
    """The page a path is at: the path without its query string or fragment."""
    return urlsplit(path).path


@pure
def choose_show_target(
    active: ClientDesktopView,
    others: Sequence[ClientDesktopView],
    app: AppName,
    path: WindowPath,
    showing: AbstractSet[WindowPath],
    repoint: AbstractSet[WindowPage],
) -> ShowChoice:
    """Where a ``show`` op puts ``path`` for one client (desktop contracts.md section 8): a window of ``app`` already at
    ``path`` or a path in ``showing``, on the client's active desktop before its ``others`` and frontmost first; else
    the frontmost on-screen window of ``app`` on the active desktop whose page is in ``repoint``; else the app's pinned
    window on the active desktop; else a new window there."""
    shown_paths = {path, *showing}
    for view in (active, *others):
        for window, _placement in stacked_windows(view):
            if window.app == app and window.path in shown_paths:
                return ShowChoice(outcome=ShowOutcome.RAISED, desktop_id=view.desktop.id, window=window)
    repointable = next(
        (
            window
            for window, placement in stacked_windows(active)
            if window.app == app and is_placement_on_screen(placement) and page_of_path(window.path) in repoint
        ),
        None,
    )
    if repointable is not None:
        return ShowChoice(outcome=ShowOutcome.NAVIGATED, desktop_id=active.desktop.id, window=repointable)
    pinned = next((window for window in active.seen_windows if window.app == app and window.is_pinned), None)
    if pinned is not None:
        return ShowChoice(outcome=ShowOutcome.PINNED, desktop_id=active.desktop.id, window=pinned)
    return ShowChoice(outcome=ShowOutcome.OPENED, desktop_id=active.desktop.id, window=None)


@pure
def placement_of(layout: DesktopLayout, window_id: WindowId) -> WindowPlacement:
    """The window's stored placement, else its default."""
    stored = next((placement for placement in layout.placements if placement.window_id == window_id), None)
    return stored if stored is not None else default_placement(window_id, len(layout.placements))


@pure
def _with_placement_on_top(layout: DesktopLayout, placement: WindowPlacement) -> DesktopLayout:
    others = tuple(candidate for candidate in layout.placements if candidate.window_id != placement.window_id)
    return layout.model_copy_update(to_update(layout.field_ref().placements, (*others, placement)))


@pure
def _with_placement_in_place(layout: DesktopLayout, placement: WindowPlacement) -> DesktopLayout:
    """The layout with the placement replacing its window's entry where it stands, or appended when there is none."""
    if not any(candidate.window_id == placement.window_id for candidate in layout.placements):
        return layout.model_copy_update(to_update(layout.field_ref().placements, (*layout.placements, placement)))
    return layout.model_copy_update(
        to_update(
            layout.field_ref().placements,
            tuple(
                placement if candidate.window_id == placement.window_id else candidate
                for candidate in layout.placements
            ),
        )
    )


@pure
def with_window_placed_on_open(
    layout: DesktopLayout,
    window_id: WindowId,
    is_minimized: bool,
    settings: WindowSettings,
    backdrop: BackdropSize | None,
) -> DesktopLayout:
    """The layout with a just-opened window on top of the stack, at its ``open_frame`` for the windows placed before
    it (a placement the layout read with for it does not count), shown or minimized."""
    placed_before = sum(1 for placement in layout.placements if placement.window_id != window_id)
    return _with_placement_on_top(layout, opened_placement(window_id, placed_before, is_minimized, settings, backdrop))


# Every verb that shows a window on the desktop brings a pulled-out one back: the desktop is where it is
# being shown.


@pure
def with_window_raised(layout: DesktopLayout, window_id: WindowId) -> DesktopLayout:
    """Focus: the window restored (un-minimized) and moved to the top of the stack."""
    current = placement_of(layout, window_id)
    return _with_placement_on_top(
        layout,
        current.model_copy_update(
            to_update(current.field_ref().is_minimized, False),
            to_update(current.field_ref().is_detached, False),
        ),
    )


@pure
def with_window_minimized(layout: DesktopLayout, window_id: WindowId) -> DesktopLayout:
    """Minimize: the window out of sight where it stands in the stack. A pulled-out window stays out."""
    current = placement_of(layout, window_id)
    return _with_placement_in_place(
        layout,
        current.model_copy_update(to_update(current.field_ref().is_minimized, True)),
    )


@pure
def with_window_minimized_on_desktop(layout: DesktopLayout, window_id: WindowId) -> DesktopLayout:
    """Minimize onto the desktop: out of sight where it stands in the stack, and no longer pulled out, so a pulled-out
    window goes out of sight with its own desktop window rather than keeping it."""
    current = placement_of(layout, window_id)
    return _with_placement_in_place(
        layout,
        current.model_copy_update(
            to_update(current.field_ref().is_minimized, True),
            to_update(current.field_ref().is_detached, False),
        ),
    )


@pure
def with_window_restored(layout: DesktopLayout, window_id: WindowId) -> DesktopLayout:
    """Restore: the window shown at its own frame, normal, on top of the stack."""
    current = placement_of(layout, window_id)
    return _with_placement_on_top(
        layout,
        current.model_copy_update(
            to_update(current.field_ref().is_minimized, False),
            to_update(current.field_ref().is_detached, False),
            to_update(current.field_ref().state, WindowState.NORMAL),
        ),
    )


@pure
def with_window_state(layout: DesktopLayout, window_id: WindowId, state: WindowState) -> DesktopLayout:
    """Maximize or snap: the state set with the frame untouched, the window shown and raised."""
    current = placement_of(layout, window_id)
    return _with_placement_on_top(
        layout,
        current.model_copy_update(
            to_update(current.field_ref().is_minimized, False),
            to_update(current.field_ref().is_detached, False),
            to_update(current.field_ref().state, state),
        ),
    )


@pure
def with_windows_side_by_side(
    layout: DesktopLayout, shown_id: WindowId, beside_id: WindowId, unsnappable_ids: AbstractSet[WindowId]
) -> DesktopLayout:
    """The two windows snapped to the backdrop's halves, the shown one on top (the multiplayer spec, section 9.2):
    the shown window takes the half its frame's centre is already on (the right when it is minimized or has never
    been placed), and the window it is laid out beside takes the other. A window in ``unsnappable_ids`` (its app
    declares ``can_maximize = false``) keeps its frame and state, and the other still takes its half."""
    is_placed = any(placement.window_id == shown_id for placement in layout.placements)
    shown = placement_of(layout, shown_id)
    is_shown_right = not is_placed or shown.is_minimized or shown.frame.x + shown.frame.width / 2 >= 0.5
    shown_state = WindowState.SNAPPED_RIGHT if is_shown_right else WindowState.SNAPPED_LEFT
    beside_state = WindowState.SNAPPED_LEFT if is_shown_right else WindowState.SNAPPED_RIGHT
    beside_laid_out = layout if beside_id in unsnappable_ids else with_window_state(layout, beside_id, beside_state)
    if shown_id in unsnappable_ids:
        return with_window_raised(beside_laid_out, shown_id)
    return with_window_state(beside_laid_out, shown_id, shown_state)


@pure
def with_window_frame(layout: DesktopLayout, window_id: WindowId, frame: Frame) -> DesktopLayout:
    """Place at a frame: the frame set with the state normal, the window shown and raised."""
    current = placement_of(layout, window_id)
    return _with_placement_on_top(
        layout,
        current.model_copy_update(
            to_update(current.field_ref().is_minimized, False),
            to_update(current.field_ref().is_detached, False),
            to_update(current.field_ref().state, WindowState.NORMAL),
            to_update(current.field_ref().frame, frame),
        ),
    )


@pure
def with_window_detached(layout: DesktopLayout, window_id: WindowId) -> DesktopLayout:
    """Pull out: the window shown in a desktop window of the chrome's own, where it stands in the stack, its frame
    kept so a later return lands where the drag began."""
    current = placement_of(layout, window_id)
    return _with_placement_in_place(
        layout,
        current.model_copy_update(
            to_update(current.field_ref().is_minimized, False),
            to_update(current.field_ref().is_detached, True),
        ),
    )


@pure
def with_window_reattached(layout: DesktopLayout, window_id: WindowId, frame: Frame | None) -> DesktopLayout:
    """Bring back: the window shown on the desktop again, normal, on top of the stack, at ``frame`` when a drop back
    onto the desktop named one, else at its kept frame. A ``Frame`` lies inside the unit square by construction;
    the frontend, which takes the drop as raw fractions, clamps it into the square first."""
    current = placement_of(layout, window_id)
    return _with_placement_on_top(
        layout,
        current.model_copy_update(
            to_update(current.field_ref().is_minimized, False),
            to_update(current.field_ref().is_detached, False),
            to_update(current.field_ref().state, WindowState.NORMAL),
            to_update(current.field_ref().frame, current.frame if frame is None else frame),
        ),
    )


@pure
def without_placement(layout: DesktopLayout, window_id: WindowId) -> DesktopLayout:
    """The layout without the window's placement; the same object when it has none."""
    if not any(candidate.window_id == window_id for candidate in layout.placements):
        return layout
    return layout.model_copy_update(
        to_update(
            layout.field_ref().placements,
            tuple(candidate for candidate in layout.placements if candidate.window_id != window_id),
        )
    )


@pure
def is_same_layout(first: DesktopLayout, second: DesktopLayout) -> bool:
    """Whether two layouts place the same windows the same way (the stamp aside)."""
    return first.placements == second.placements

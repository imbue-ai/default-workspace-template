"""Tests for the pure desktop editor: the shared geometry vectors, and the verbs over desktops and layouts."""

import json
from collections.abc import Set as AbstractSet
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from app_manifest.manifest import EntryMode
from app_manifest.manifest import LocationScope
from app_manifest.manifest import Pin
from app_manifest.manifest import PinStyle
from app_manifest.manifest import ShortcutMode
from app_manifest.manifest import WindowOpensAt
from app_manifest.manifest import WindowSettings
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.primitives import LaunchPathValue
from app_manifest.registry import read_registry
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import WallpaperKind
from workspace_layout.primitives import WallpaperName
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
from workspace_layout.records import Wallpaper
from workspace_layout.records import WindowPlacement

from imbue.imbue_common.model_update import to_update
from imbue.system_interface.shell.data_types import AppPin
from imbue.system_interface.shell.desktop_document import BackdropSize
from imbue.system_interface.shell.desktop_document import FitMetrics
from imbue.system_interface.shell.desktop_document import GridDimensions
from imbue.system_interface.shell.desktop_document import GridMetrics
from imbue.system_interface.shell.desktop_document import MAXIMIZED_FRAME
from imbue.system_interface.shell.desktop_document import PINNED_WINDOW_FRAME
from imbue.system_interface.shell.desktop_document import VIEWPORT
from imbue.system_interface.shell.desktop_document import backdrop_frame_of
from imbue.system_interface.shell.desktop_document import cascade_frame
from imbue.system_interface.shell.desktop_document import clamp_frame_into_unit_square
from imbue.system_interface.shell.desktop_document import default_launch_path_id
from imbue.system_interface.shell.desktop_document import default_shortcut_targets
from imbue.system_interface.shell.desktop_document import desktop_seeded_from
from imbue.system_interface.shell.desktop_document import effective_placements
from imbue.system_interface.shell.desktop_document import find_window_at
from imbue.system_interface.shell.desktop_document import first_default_shortcut_targets
from imbue.system_interface.shell.desktop_document import fit_frame_to_backdrop
from imbue.system_interface.shell.desktop_document import fit_state_frame
from imbue.system_interface.shell.desktop_document import focused_window_id
from imbue.system_interface.shell.desktop_document import frame_for_state
from imbue.system_interface.shell.desktop_document import grid_dimensions
from imbue.system_interface.shell.desktop_document import most_recently_focused_window_of_app
from imbue.system_interface.shell.desktop_document import nearest_free_cell
from imbue.system_interface.shell.desktop_document import next_shortcut_cell
from imbue.system_interface.shell.desktop_document import open_frame
from imbue.system_interface.shell.desktop_document import paired_frames
from imbue.system_interface.shell.desktop_document import path_carries_marker
from imbue.system_interface.shell.desktop_document import pinned_apps
from imbue.system_interface.shell.desktop_document import pinned_window_frame
from imbue.system_interface.shell.desktop_document import place_shortcuts
from imbue.system_interface.shell.desktop_document import reading_order_cell
from imbue.system_interface.shell.desktop_document import seed_shortcuts
from imbue.system_interface.shell.desktop_document import shortcut_targets_on
from imbue.system_interface.shell.desktop_document import snap_zone_for_release
from imbue.system_interface.shell.desktop_document import unsnap_frame
from imbue.system_interface.shell.desktop_document import viewport_rect
from imbue.system_interface.shell.desktop_document import with_declared_windows_placed
from imbue.system_interface.shell.desktop_document import with_default_shortcuts_offered
from imbue.system_interface.shell.desktop_document import with_pinned_windows_ensured
from imbue.system_interface.shell.desktop_document import with_pinned_windows_placed
from imbue.system_interface.shell.desktop_document import with_shortcut
from imbue.system_interface.shell.desktop_document import with_shortcut_moved
from imbue.system_interface.shell.desktop_document import with_window_detached
from imbue.system_interface.shell.desktop_document import with_window_frame
from imbue.system_interface.shell.desktop_document import with_window_location
from imbue.system_interface.shell.desktop_document import with_window_minimized
from imbue.system_interface.shell.desktop_document import with_window_placed_on_open
from imbue.system_interface.shell.desktop_document import with_window_raised
from imbue.system_interface.shell.desktop_document import with_window_reattached
from imbue.system_interface.shell.desktop_document import with_window_restored
from imbue.system_interface.shell.desktop_document import with_window_state
from imbue.system_interface.shell.desktop_document import with_windows_side_by_side
from imbue.system_interface.shell.desktop_document import without_pin_marks
from imbue.system_interface.shell.desktop_document import without_shortcut
from imbue.system_interface.shell.desktop_document import without_shortcuts_of_unregistered_apps
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.errors import WindowNotFoundError
from imbue.system_interface.shell.testing import BUILTIN_SHORTCUT_APPS_BEFORE_CHAT
from imbue.system_interface.shell.testing import TEST_NOW
from imbue.system_interface.shell.testing import builtin_chat_row_toml
from imbue.system_interface.shell.testing import builtin_registry_rows
from imbue.system_interface.shell.testing import desktop_with_windows
from imbue.system_interface.shell.testing import placement_record
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import screen_row_toml
from imbue.system_interface.shell.testing import shortcut_apps_of
from imbue.system_interface.shell.testing import shortcut_at
from imbue.system_interface.shell.testing import targets_and_cells
from imbue.system_interface.shell.testing import window_record
from imbue.system_interface.shell.testing import write_registry

_VECTORS_PATH = (
    Path(__file__).resolve().parents[6]
    / "docs"
    / "system"
    / "blueprint"
    / "desktop-interface"
    / "geometry_vectors.json"
)
_VECTORS: dict[str, Any] = json.loads(_VECTORS_PATH.read_text())

_WIN_1 = WindowId("win-0000000000000001")
_WIN_2 = WindowId("win-0000000000000002")
_WIN_3 = WindowId("win-0000000000000003")


def _frame(raw: dict[str, float]) -> Frame:
    return Frame(x=raw["x"], y=raw["y"], width=raw["width"], height=raw["height"])


def _cell(raw: dict[str, int]) -> GridCell:
    return GridCell(column=raw["column"], row=raw["row"])


def _assert_frames_close(actual: Frame, expected: Frame) -> None:
    assert actual.x == pytest.approx(expected.x)
    assert actual.y == pytest.approx(expected.y)
    assert actual.width == pytest.approx(expected.width)
    assert actual.height == pytest.approx(expected.height)


# The shared vectors


@pytest.mark.parametrize("case", _VECTORS["cascade"], ids=lambda case: f"n={case['placed_count']}")
def test_cascade_vectors(case: dict[str, Any]) -> None:
    _assert_frames_close(cascade_frame(case["placed_count"]), _frame(case["expected"]))


@pytest.mark.parametrize("case", _VECTORS["clamp_frame"])
def test_clamp_frame_vectors(case: dict[str, Any]) -> None:
    raw = case["frame"]
    _assert_frames_close(
        clamp_frame_into_unit_square(raw["x"], raw["y"], raw["width"], raw["height"]), _frame(case["expected"])
    )


@pytest.mark.parametrize("state_name", ["SNAPPED_LEFT", "SNAPPED_RIGHT", "MAXIMIZED"])
def test_snap_frame_vectors(state_name: str) -> None:
    placement_frame = Frame(x=0.1, y=0.1, width=0.3, height=0.3)
    assert frame_for_state(placement_frame, WindowState(state_name)) == _frame(_VECTORS["snap_frames"][state_name])
    assert frame_for_state(placement_frame, WindowState.NORMAL) == placement_frame


def test_the_fullscreen_frame_is_the_viewport_and_reads_as_the_whole_backdrop() -> None:
    assert _VECTORS["snap_frames"]["FULLSCREEN"] == "viewport"
    placement_frame = Frame(x=0.1, y=0.1, width=0.3, height=0.3)
    assert frame_for_state(placement_frame, WindowState.FULLSCREEN) is VIEWPORT
    assert backdrop_frame_of(VIEWPORT) == MAXIMIZED_FRAME
    assert backdrop_frame_of(placement_frame) == placement_frame


@pytest.mark.parametrize("case", _VECTORS["fullscreen"], ids=lambda case: case["name"])
def test_fullscreen_vectors(case: dict[str, Any]) -> None:
    metrics = FitMetrics.model_validate(_VECTORS["fit_metrics"])
    backdrop = BackdropSize.model_validate(case["backdrop"])
    assert viewport_rect(backdrop, metrics.taskbar_height).model_dump() == pytest.approx(case["expected"])
    assert fit_state_frame(VIEWPORT, backdrop, metrics).model_dump() == pytest.approx(case["expected"])
    # A frame goes through the fit rule unchanged by the viewport's existence.
    assert fit_state_frame(MAXIMIZED_FRAME, backdrop, metrics) == fit_frame_to_backdrop(
        MAXIMIZED_FRAME, backdrop, metrics
    )


@pytest.mark.parametrize(
    ("anchor", "expected_anchor", "expected_opened"),
    [
        # Room to the right of a window narrower than the pair's width: nothing about it changes, and the
        # opened window sits against it, taking its height and where it sits down the backdrop.
        ((0.05, 0.1, 0.4, 0.7), (0.05, 0.1, 0.4, 0.7), (0.45, 0.1, 0.5, 0.7)),
        # Room on the left only: the opened window goes there rather than move anything.
        ((0.5, 0.2, 0.5, 0.6), (0.5, 0.2, 0.5, 0.6), (0.0, 0.2, 0.5, 0.6)),
        # A window already snapped to the left half is exactly the first case, at the edge.
        ((0.0, 0.0, 0.5, 1.0), (0.0, 0.0, 0.5, 1.0), (0.5, 0.0, 0.5, 1.0)),
        # Neither side has the room, and the right is the nearer to open: the anchor goes left by the
        # 0.1 it is short by, not the 0.2 that would take it to the edge.
        ((0.2, 0.15, 0.4, 0.5), (0.1, 0.15, 0.4, 0.5), (0.5, 0.15, 0.5, 0.5)),
        # A chat only just short of the room: a nudge of 0.05, and nothing like a trip to the edge.
        ((0.17, 0.1, 0.38, 0.7), (0.12, 0.1, 0.38, 0.7), (0.5, 0.1, 0.5, 0.7)),
        # Neither side has the room, and the left is the nearer to open: the anchor goes right by 0.05.
        ((0.45, 0.15, 0.4, 0.5), (0.5, 0.15, 0.4, 0.5), (0.0, 0.15, 0.5, 0.5)),
        # A tie goes right, where the pair reads in order; here the least move is to the edge anyway.
        ((0.25, 0.0, 0.5, 1.0), (0.0, 0.0, 0.5, 1.0), (0.5, 0.0, 0.5, 1.0)),
        # Wider than the pair's width, so no amount of moving opens that much beside it: this is the one
        # anchor that is resized, and even then only across -- its height and its top are its own.
        ((0.1, 0.2, 0.8, 0.6), (0.0, 0.2, 0.5, 0.6), (0.5, 0.2, 0.5, 0.6)),
        # Maximized, as the state's frame reads: the same case.
        ((0.0, 0.0, 1.0, 1.0), (0.0, 0.0, 0.5, 1.0), (0.5, 0.0, 0.5, 1.0)),
        # Hanging off the left edge with room to its right: it stays where the person left it.
        ((-0.2, 0.1, 0.4, 0.7), (-0.2, 0.1, 0.4, 0.7), (0.2, 0.1, 0.5, 0.7)),
        # Hanging off the right edge, the room on its left: the same.
        ((0.8, 0.1, 0.4, 0.7), (0.8, 0.1, 0.4, 0.7), (0.3, 0.1, 0.5, 0.7)),
    ],
)
def test_pairing_moves_a_window_across_at_most_and_never_up_or_down(
    anchor: tuple[float, float, float, float],
    expected_anchor: tuple[float, float, float, float],
    expected_opened: tuple[float, float, float, float],
) -> None:
    def frame(values: tuple[float, float, float, float]) -> Frame:
        return Frame(x=values[0], y=values[1], width=values[2], height=values[3])

    kept, opened = paired_frames(frame(anchor))
    assert kept.model_dump() == pytest.approx(frame(expected_anchor).model_dump())
    assert opened.model_dump() == pytest.approx(frame(expected_opened).model_dump())
    # Whatever else the rule does, it never moves the anchor up or down or changes its height, and the
    # window it opens shares both.
    assert (kept.y, kept.height) == (anchor[1], anchor[3])
    assert (opened.y, opened.height) == (anchor[1], anchor[3])


@pytest.mark.parametrize("case", _VECTORS["fit"], ids=lambda case: case["name"])
def test_fit_vectors(case: dict[str, Any]) -> None:
    metrics = FitMetrics.model_validate(_VECTORS["fit_metrics"])
    fitted = fit_frame_to_backdrop(_frame(case["frame"]), BackdropSize.model_validate(case["backdrop"]), metrics)
    assert fitted.model_dump() == pytest.approx(case["expected"])


@pytest.mark.parametrize("case", _VECTORS["snap_zone"])
def test_snap_zone_vectors(case: dict[str, Any]) -> None:
    zone = snap_zone_for_release(
        case["pointer"]["x"],
        case["pointer"]["y"],
        BackdropSize.model_validate(case["backdrop"]),
        _VECTORS["snap_threshold"],
    )
    assert (zone.value if zone is not None else None) == case["expected"]


@pytest.mark.parametrize("case", _VECTORS["unsnap"], ids=lambda case: case["name"])
def test_unsnap_vectors(case: dict[str, Any]) -> None:
    unsnapped = unsnap_frame(
        _frame(case["kept_frame"]),
        case["pointer"]["x"],
        case["pointer"]["y"],
        case["grab_fraction"],
        case["grab_offset_y"],
    )
    _assert_frames_close(unsnapped, _frame(case["expected"]))


@pytest.mark.parametrize("case", _VECTORS["grid_dimensions"])
def test_grid_dimension_vectors(case: dict[str, Any]) -> None:
    metrics = GridMetrics.model_validate(_VECTORS["grid_metrics"])
    assert grid_dimensions(BackdropSize.model_validate(case["backdrop"]), metrics) == GridDimensions.model_validate(
        case["expected"]
    )


@pytest.mark.parametrize("case", _VECTORS["reading_order"])
def test_reading_order_vectors(case: dict[str, Any]) -> None:
    assert reading_order_cell(case["index"], case["columns"]) == _cell(case["expected"])


@pytest.mark.parametrize("case", _VECTORS["nearest_free_cell"], ids=lambda case: case["name"])
def test_nearest_free_cell_vectors(case: dict[str, Any]) -> None:
    found = nearest_free_cell(
        _cell(case["target"]),
        {_cell(raw) for raw in case["occupied"]},
        GridDimensions.model_validate(case["grid"]),
    )
    assert found == _cell(case["expected"])


@pytest.mark.parametrize("case", _VECTORS["shortcut_placement"], ids=lambda case: case["name"])
def test_shortcut_placement_vectors(case: dict[str, Any]) -> None:
    shortcuts = [
        DesktopShortcut(
            target=ShortcutTarget(app=AppName(f"app{index}"), launch=LaunchPathId("new")),
            mode=ShortcutMode.FOCUS,
            cell=_cell(raw),
        )
        for index, raw in enumerate(case["cells"])
    ]
    placed = place_shortcuts(shortcuts, GridDimensions.model_validate(case["grid"]))
    assert [entry.cell for entry in placed] == [_cell(raw) for raw in case["expected"]]
    assert [entry.shortcut for entry in placed] == shortcuts


def test_nearest_free_cell_without_a_grid_searches_the_unbounded_plane() -> None:
    occupied = {GridCell(column=0, row=0), GridCell(column=0, row=1), GridCell(column=1, row=0)}
    assert nearest_free_cell(GridCell(column=0, row=0), occupied, None) == GridCell(column=1, row=1)
    assert nearest_free_cell(GridCell(column=3, row=3), occupied, None) == GridCell(column=3, row=3)


def test_nearest_free_cell_without_a_grid_prefers_a_nearer_cell_outside_the_first_square_with_a_free_one() -> None:
    """With the 7x7 square around the target full but for a corner, the corner (distance 3*sqrt(2)) loses to the
    cells one column past the square's edge on the target's row (distance 4), the lower column winning the tie;
    with the 9x9 square full but for that corner, the corner wins over everything at distance 5 and beyond."""
    target = GridCell(column=10, row=10)
    corner = GridCell(column=13, row=13)
    seven_square = {
        GridCell(column=column, row=row)
        for column in range(7, 14)
        for row in range(7, 14)
        if not (column == 13 and row == 13)
    }
    assert nearest_free_cell(target, seven_square, None) == GridCell(column=6, row=10)
    nine_square = {
        GridCell(column=column, row=row)
        for column in range(6, 15)
        for row in range(6, 15)
        if not (column == 13 and row == 13)
    }
    assert nearest_free_cell(target, nine_square, None) == corner


# Desktops: windows


def test_a_window_is_found_by_app_and_exact_path_and_a_marker_in_a_segment_or_query_value() -> None:
    desktop = desktop_with_windows(
        window_record(_WIN_1, "chat", "/?chat=agent-1"), window_record(_WIN_2, "terminal", "/?session=terminal-3")
    )
    found = find_window_at(desktop, AppName("chat"), WindowPath("/?chat=agent-1"))
    assert found is not None and found.id == _WIN_1
    assert find_window_at(desktop, AppName("chat"), WindowPath("/?chat=agent-2")) is None
    assert path_carries_marker(WindowPath("/?chat=agent-1"), "agent-1")
    assert path_carries_marker(WindowPath("/agent-1.sub.1"), "agent-1") is False
    assert path_carries_marker(WindowPath("/agent-1"), "agent-1")
    assert path_carries_marker(WindowPath("/x/agent-1/y?other=z"), "agent-1")
    assert path_carries_marker(WindowPath("/?chat=agent-10"), "agent-1") is False


def test_a_location_report_replaces_the_path_and_title_only_when_something_changes() -> None:
    desktop = desktop_with_windows(window_record(_WIN_1, "chat", "/"))
    landed = with_window_location(desktop, _WIN_1, WindowPath("/?chat=agent-9"), WindowTitle("Plan"))
    assert landed.windows[0].path == "/?chat=agent-9"
    assert landed.windows[0].title == "Plan"
    assert with_window_location(landed, _WIN_1, WindowPath("/?chat=agent-9"), WindowTitle("Plan")) is landed
    with pytest.raises(WindowNotFoundError):
        with_window_location(desktop, _WIN_2, WindowPath("/"), WindowTitle(""))


# Desktops: pinned windows


def _pin(app: str, path: str = "/", scope: LocationScope = LocationScope.LINKED) -> AppPin:
    return AppPin(app=AppName(app), pin=Pin(path=LaunchPathValue(path), scope=scope))


def test_a_fresh_desktop_gets_one_pinned_window_per_pinned_app_and_a_second_ensure_changes_nothing() -> None:
    desktop = desktop_with_windows()
    ensured = with_pinned_windows_ensured(desktop, [_pin("chat"), _pin("notes", "/inbox")], TEST_NOW)
    assert ensured.is_written is True
    assert [
        (str(window.app), str(window.path), window.is_pinned, window.title) for window in ensured.desktop.windows
    ] == [
        ("chat", "/", True, ""),
        ("notes", "/inbox", True, ""),
    ]
    assert all(window.scope is LocationScope.LINKED for window in ensured.desktop.windows)
    again = with_pinned_windows_ensured(ensured.desktop, [_pin("chat"), _pin("notes", "/inbox")], TEST_NOW)
    assert again.is_written is False and again.desktop is ensured.desktop
    # No pins: nothing to ensure, and the same object answers.
    assert with_pinned_windows_ensured(desktop, [], TEST_NOW).desktop is desktop


def test_the_earliest_window_at_the_home_path_is_adopted_and_an_independent_pin_clears_its_shared_title() -> None:
    desktop = desktop_with_windows(
        window_record(_WIN_1, "chat", "/?chat=agent-1", title="Drifted"),
        window_record(_WIN_2, "chat", "/", title="Root"),
        window_record(_WIN_3, "chat", "/", title="Later root"),
    )
    linked = with_pinned_windows_ensured(desktop, [_pin("chat")], TEST_NOW).desktop
    assert [window.is_pinned for window in linked.windows] == [False, True, False]
    assert linked.windows[1].title == "Root" and linked.windows[1].scope is LocationScope.LINKED
    independent = with_pinned_windows_ensured(desktop, [_pin("chat", scope=LocationScope.INDEPENDENT)], TEST_NOW)
    adopted = independent.desktop.windows[1]
    assert adopted.id == _WIN_2 and adopted.is_pinned is True
    assert adopted.scope is LocationScope.INDEPENDENT and adopted.title == ""
    # A window at another path is not adopted: a pinned window is created beside it.
    drifted_only = desktop_with_windows(window_record(_WIN_1, "chat", "/?chat=agent-1"))
    created = with_pinned_windows_ensured(drifted_only, [_pin("chat")], TEST_NOW).desktop
    assert [(window.id == _WIN_1, window.is_pinned) for window in created.windows] == [(True, False), (False, True)]
    # A pin whose home path moved: the marked independent window's shared path follows it (that record carries
    # the home path at all times), while a marked linked window keeps the path it drifted to.
    moved = desktop_with_windows(
        window_record(_WIN_1, "chat", "/old", is_pinned=True, scope=LocationScope.INDEPENDENT),
        window_record(_WIN_2, "notes", "/?note=3", is_pinned=True),
    )
    pins = [_pin("chat", "/home", LocationScope.INDEPENDENT), _pin("notes", "/inbox")]
    followed = with_pinned_windows_ensured(moved, pins, TEST_NOW)
    assert followed.is_written is True
    assert [(str(window.path), window.is_pinned) for window in followed.desktop.windows] == [
        ("/home", True),
        ("/?note=3", True),
    ]


def test_a_withdrawn_pin_leaves_its_window_as_an_ordinary_one() -> None:
    desktop = with_pinned_windows_ensured(desktop_with_windows(), [_pin("chat"), _pin("notes")], TEST_NOW).desktop
    unmarked = without_pin_marks(desktop, {AppName("notes")})
    assert [(str(window.app), window.is_pinned) for window in unmarked.windows] == [("chat", False), ("notes", True)]
    assert without_pin_marks(unmarked, {AppName("notes")}) is unmarked
    # An ordinary window at the home path is adopted again when the pin returns.
    readopted = with_pinned_windows_ensured(unmarked, [_pin("chat"), _pin("notes")], TEST_NOW).desktop
    assert [window.is_pinned for window in readopted.windows] == [True, True] and len(readopted.windows) == 2


def test_a_pinned_window_the_client_never_placed_reads_at_the_pinned_frame_below_the_stack() -> None:
    pinned = window_record(WindowId("win-00000000000000ab"), "buddy", "/", is_pinned=True)
    ordinary = window_record(WindowId("win-00000000000000cd"), "docs", "/a")
    desktop = desktop_with_windows(ordinary, pinned)
    layout = DesktopLayout(version=1, updated_at=None, placements=(placement_record(ordinary.id),))
    placed = with_pinned_windows_placed(layout, desktop, None)
    assert [placement.window_id for placement in placed.placements] == [pinned.id, ordinary.id]
    assert placed.placements[0].frame == PINNED_WINDOW_FRAME
    assert placed.placements[0].is_minimized is True
    assert placed.placements[0].state is WindowState.NORMAL
    # Placed once (by hand, or by this rule then saved), the stored placement stands.
    assert with_pinned_windows_placed(placed, desktop, None) is placed
    # An ordinary window the client never placed keeps reading as the cascade.
    assert (
        with_pinned_windows_placed(
            DesktopLayout(version=1, updated_at=None, placements=()), desktop_with_windows(ordinary), None
        ).placements
        == ()
    )


def test_a_pinned_window_the_client_never_placed_reads_at_the_frame_for_the_clients_backdrop() -> None:
    pinned = window_record(WindowId("win-00000000000000ab"), "buddy", "/", is_pinned=True)
    desktop = desktop_with_windows(pinned)
    large = BackdropSize(width=2800, height=2000)
    placed = with_pinned_windows_placed(DesktopLayout(version=1, updated_at=None, placements=()), desktop, large)
    assert [placement.frame for placement in placed.placements] == [Frame(x=0.25, y=0.25, width=0.5, height=0.5)]


@pytest.mark.parametrize(
    ("backdrop", "expected_width", "expected_height"),
    [
        # Imbue Studio's default window: most of the backdrop, as the pinned frame.
        (BackdropSize(width=1200, height=708), 1080, 637.2),
        # A large screen: the largest size, centred.
        (BackdropSize(width=2560, height=1300), 1400, 1000),
        # Wide and short, then narrow and tall: each side is held to its own largest length.
        (BackdropSize(width=2560, height=900), 1400, 810),
        (BackdropSize(width=1000, height=1400), 900, 1000),
    ],
)
def test_a_pinned_window_first_shows_centred_at_most_of_the_backdrop_up_to_its_largest_size(
    backdrop: BackdropSize, expected_width: float, expected_height: float
) -> None:
    frame = pinned_window_frame(backdrop)
    assert frame.width * backdrop.width == pytest.approx(expected_width)
    assert frame.height * backdrop.height == pytest.approx(expected_height)
    assert frame.x == pytest.approx(1.0 - frame.x - frame.width)
    assert frame.y == pytest.approx(1.0 - frame.y - frame.height)


def test_the_pinned_frame_stands_unchanged_where_it_fits_and_while_the_backdrop_is_unknown() -> None:
    assert pinned_window_frame(BackdropSize(width=1280, height=672)) == PINNED_WINDOW_FRAME
    assert pinned_window_frame(None) == PINNED_WINDOW_FRAME


_CORNER_PANEL = WindowSettings(opens_at=WindowOpensAt.BOTTOM_LEFT, open_width=260, open_height=220)
_LAPTOP_BACKDROP = BackdropSize(width=1280, height=672)


@pytest.mark.parametrize("case", _VECTORS["open_frame"], ids=lambda case: case["name"])
def test_open_frame_vectors(case: dict[str, Any]) -> None:
    backdrop = None if case["backdrop"] is None else BackdropSize.model_validate(case["backdrop"])
    frame = open_frame(WindowSettings.model_validate(case["window"]), backdrop, case["placed_count"])
    _assert_frames_close(frame, _frame(case["expected"]))


def test_a_window_whose_app_declares_its_open_frame_reads_there_until_the_client_places_it() -> None:
    corner = window_record(WindowId("win-00000000000000ab"), "checklist", "/")
    ordinary = window_record(WindowId("win-00000000000000cd"), "docs", "/a")
    unregistered = window_record(WindowId("win-00000000000000ef"), "gone", "/")
    pinned = window_record(WindowId("win-0000000000000012"), "checklist", "/pinned", is_pinned=True)
    desktop = desktop_with_windows(ordinary, corner, unregistered, pinned)
    settings_by_app = {AppName("checklist"): _CORNER_PANEL, AppName("docs"): WindowSettings()}
    layout = DesktopLayout(version=1, updated_at=None, placements=(placement_record(ordinary.id),))

    placed = with_declared_windows_placed(layout, desktop, _LAPTOP_BACKDROP, settings_by_app)

    # A pinned window of the same app is left to the pinned frame (with_pinned_windows_placed).
    assert [placement.window_id for placement in placed.placements] == [corner.id, ordinary.id]
    assert placed.placements[0] == WindowPlacement(
        window_id=corner.id,
        frame=open_frame(_CORNER_PANEL, _LAPTOP_BACKDROP, 1),
        state=WindowState.NORMAL,
        is_minimized=True,
    )
    # Placed once (by hand, or by this rule then saved), the stored placement stands.
    assert with_declared_windows_placed(placed, desktop, _LAPTOP_BACKDROP, settings_by_app) is placed
    # Without the backdrop's size there is no frame in pixels to place it at, so it reads as the cascade.
    assert with_declared_windows_placed(layout, desktop, None, settings_by_app) is layout


def test_an_open_puts_the_window_where_its_app_declares_however_the_layout_read_it() -> None:
    layout = _layout(placement_record(_WIN_1), placement_record(_WIN_2))
    opened = with_window_placed_on_open(layout, _WIN_3, False, _CORNER_PANEL, _LAPTOP_BACKDROP)
    assert opened.placements[-1].window_id == _WIN_3
    assert opened.placements[-1].frame == open_frame(_CORNER_PANEL, _LAPTOP_BACKDROP, 2)
    assert opened.placements[-1].is_minimized is False
    # The placement the read gave the new window does not count as one placed before it.
    cascaded = WindowSettings(open_width=260)
    read_with_it = _layout(placement_record(_WIN_3, is_minimized=True), placement_record(_WIN_1))
    reopened = with_window_placed_on_open(read_with_it, _WIN_3, False, cascaded, _LAPTOP_BACKDROP)
    assert [placement.window_id for placement in reopened.placements] == [_WIN_1, _WIN_3]
    assert reopened.placements[-1].frame == open_frame(cascaded, _LAPTOP_BACKDROP, 1)


def test_the_pinned_apps_are_the_non_internal_rows_that_carry_a_pin(tmp_path: Path) -> None:
    rows = read_registry(
        write_registry(
            tmp_path / "apps.toml",
            registry_row_toml("chat", "http://localhost:1", pin=("/", "avatar", "independent", "floating")),
            registry_row_toml("hidden", "http://localhost:2", is_internal=True, pin=("/", "plain", "linked", "bar")),
            registry_row_toml("plain", "http://localhost:3"),
        )
    )
    (chat,) = pinned_apps(rows)
    assert str(chat.app) == "chat"
    assert (chat.pin.style, chat.pin.scope, chat.pin.default_mode) == (
        PinStyle.AVATAR,
        LocationScope.INDEPENDENT,
        EntryMode.FLOATING,
    )


# Shortcuts: one list per person


def test_setting_a_shortcut_replaces_the_same_target_in_place_and_appends_a_new_one() -> None:
    held = (shortcut_at("chat", "new", 0, 0), shortcut_at("files", "new", 1, 0))
    flipped = with_shortcut(held, shortcut_at("chat", "new", 0, 0, ShortcutMode.NEW))
    assert shortcut_apps_of(flipped) == ("chat", "files")
    assert flipped[0].mode is ShortcutMode.NEW
    added = with_shortcut(flipped, shortcut_at("terminal", "new", 2, 0))
    assert shortcut_apps_of(added) == ("chat", "files", "terminal")
    assert next_shortcut_cell(added) == GridCell(column=3, row=0)
    removed = without_shortcut(added, AppName("files"), LaunchPathId("new"))
    assert shortcut_apps_of(removed) == ("chat", "terminal")
    # Another launch path of an app the list holds is a shortcut of its own, and removing one leaves the other.
    both = with_shortcut(removed, shortcut_at("chat", "root", 3, 0))
    assert targets_and_cells(both) == [("chat", "new", 0, 0), ("terminal", "new", 2, 0), ("chat", "root", 3, 0)]
    assert targets_and_cells(without_shortcut(both, AppName("chat"), LaunchPathId("new"))) == [
        ("terminal", "new", 2, 0),
        ("chat", "root", 3, 0),
    ]
    # The edits answer a new list and leave the one they were given as it was.
    assert shortcut_apps_of(held) == ("chat", "files") and held[0].mode is ShortcutMode.FOCUS


def test_moving_a_shortcut_onto_an_occupied_cell_displaces_the_occupant_to_the_nearest_free_cell() -> None:
    held = (shortcut_at("chat", "new", 0, 0), shortcut_at("files", "new", 0, 1))
    moved = with_shortcut_moved(held, AppName("files"), LaunchPathId("new"), GridCell(column=0, row=0))
    assert {shortcut.target.app: shortcut.cell for shortcut in moved} == {
        "files": GridCell(column=0, row=0),
        "chat": GridCell(column=0, row=1),
    }
    assert shortcut_apps_of(moved) == ("chat", "files")
    assert with_shortcut_moved(held, AppName("nope"), LaunchPathId("new"), GridCell(column=3, row=3)) is held


def test_the_next_free_cell_is_the_first_in_reading_order_no_shortcut_holds() -> None:
    assert next_shortcut_cell(()) == GridCell(column=0, row=0)
    assert next_shortcut_cell((shortcut_at("chat", "new", 1, 0),)) == GridCell(column=0, row=0)
    assert next_shortcut_cell((shortcut_at("chat", "new", 0, 0), shortcut_at("files", "new", 2, 0))) == GridCell(
        column=1, row=0
    )


def test_the_standard_set_is_seeded_from_every_non_internal_default_shortcut_in_one_row(tmp_path: Path) -> None:
    rows = read_registry(
        write_registry(
            tmp_path / "apps.toml",
            # Registered last but ranked first, so the seed reads the rank rather than the registration order.
            registry_row_toml("files", "http://localhost:4", launcher_rank=20, default_shortcuts=[("open", "focus")]),
            registry_row_toml("hidden", "http://localhost:2", is_internal=True, default_shortcuts=[("open", "focus")]),
            registry_row_toml("plain", "http://localhost:3"),
            registry_row_toml(
                "chat",
                "http://localhost:1",
                launcher_rank=10,
                launch_paths=[("new", "New Chat", "/new")],
                default_shortcuts=[("new", "new")],
            ),
            # An app that declares no rank follows every ranked one.
            registry_row_toml("extra", "http://localhost:6", default_shortcuts=[("open", "focus")]),
            # A default shortcut naming a launch path the row does not declare seeds nothing.
            registry_row_toml("odd", "http://localhost:5", default_shortcuts=[("make", "focus")]),
        )
    )
    seeded = seed_shortcuts(rows)
    assert [(str(shortcut.target.app), str(shortcut.target.launch), shortcut.mode.value) for shortcut in seeded] == [
        ("chat", "new", "new"),
        ("files", "open", "focus"),
        ("extra", "open", "focus"),
    ]
    assert [shortcut.cell for shortcut in seeded] == [
        GridCell(column=0, row=0),
        GridCell(column=1, row=0),
        GridCell(column=2, row=0),
    ]
    # The same rule answers what a bare ``open`` op runs: the declared launch, or nothing for a launch path the
    # app does not offer and for an app with no default shortcut.
    assert {str(row.name): default_launch_path_id(row) for row in rows} == {
        "chat": "new",
        "hidden": "open",
        "plain": None,
        "files": "open",
        "extra": "open",
        "odd": None,
    }


def test_each_app_is_seeded_with_its_default_shortcut_preferring_one_taking_no_text(tmp_path: Path) -> None:
    rows = read_registry(
        write_registry(
            tmp_path / "apps.toml",
            # A user-built app: a manifest with no launch paths and no default shortcut.
            registry_row_toml("notes", "http://localhost:1", program="notes"),
            registry_row_toml(
                "recipes",
                "http://localhost:2",
                program="recipes",
                launch_paths=[("browse", "Browse", "/"), ("add", "Add a recipe", "/add")],
            ),
            # A preview frame or an isolated test server registers with no program.
            registry_row_toml("preview-1", "http://localhost:3"),
            registry_row_toml("terminal-pty", "http://localhost:4", program="terminal-pty", is_internal=True),
            # With no default declared, the first launch path taking no typed or drafted text and no mention is the
            # shortcut...
            registry_row_toml(
                "journal",
                "http://localhost:5",
                program="journal",
                launch_paths=[
                    ("write", "Write", "/write"),
                    ("draft", "Draft", "/draft"),
                    ("mention", "Mention", "/mention"),
                    ("read", "Read", "/"),
                ],
                launch_params={"write": ["entry"], "draft": ["entry"], "mention": ["entry"]},
                launch_text_params={"write": "entry"},
                launch_draft_params={"draft": "entry"},
                launch_mention_params={"mention": "entry"},
            ),
            # ...or the first launch path of all, when every one takes text.
            registry_row_toml(
                "asker",
                "http://localhost:6",
                program="asker",
                launch_paths=[("ask", "Ask", "/ask")],
                launch_params={"ask": ["question"]},
                launch_text_params={"ask": "question"},
            ),
            # A declared default shortcut stands even when its launch path takes text.
            registry_row_toml(
                "intake",
                "http://localhost:7",
                program="intake",
                default_shortcuts=[("send", "new")],
                launch_paths=[("send", "Send", "/send"), ("home", "Home", "/")],
                launch_params={"send": ["message"]},
                launch_text_params={"send": "message"},
            ),
        )
    )

    seeded = seed_shortcuts(rows)

    assert [(str(shortcut.target.app), str(shortcut.target.launch), shortcut.mode) for shortcut in seeded] == [
        ("notes", "open", ShortcutMode.FOCUS),
        ("recipes", "browse", ShortcutMode.FOCUS),
        ("journal", "read", ShortcutMode.FOCUS),
        ("asker", "ask", ShortcutMode.FOCUS),
        ("intake", "send", ShortcutMode.NEW),
    ]
    assert _pairs(default_shortcut_targets(rows)) == {
        ("notes", "open"),
        ("recipes", "browse"),
        ("journal", "read"),
        ("asker", "ask"),
        ("intake", "send"),
    }


def _pairs(targets: AbstractSet[ShortcutTarget]) -> set[tuple[str, str]]:
    return {(str(target.app), str(target.launch)) for target in targets}


def test_an_app_declaring_several_default_shortcuts_is_seeded_with_each_it_offers_in_its_order(
    tmp_path: Path,
) -> None:
    rows = read_registry(
        write_registry(
            tmp_path / "apps.toml",
            screen_row_toml([("screen", "focus"), ("missing", "new"), ("browser", "focus")]),
            registry_row_toml("notes", "http://localhost:1", program="notes", launcher_rank=40),
        )
    )

    seeded = seed_shortcuts(rows)

    assert [(str(shortcut.target.app), str(shortcut.target.launch), shortcut.cell.column) for shortcut in seeded] == [
        ("screen", "screen", 0),
        ("screen", "browser", 1),
        ("notes", "open", 2),
    ]
    (screen_row, _) = rows
    assert default_launch_path_id(screen_row) == "screen"
    # Before an app could declare several, the record offered each app its first one.
    assert _pairs(first_default_shortcut_targets(rows, {AppName("screen"), AppName("gone")})) == {("screen", "screen")}


def test_an_untouched_list_seeded_before_a_late_app_registered_is_seeded_again_in_launcher_order(
    tmp_path: Path,
) -> None:
    before_chat, with_chat = builtin_registry_rows(tmp_path)
    untouched = seed_shortcuts(before_chat)
    offered = default_shortcut_targets(before_chat)
    assert {str(target.app) for target in offered} == set(BUILTIN_SHORTCUT_APPS_BEFORE_CHAT)

    reconciled = with_default_shortcuts_offered(untouched, with_chat, offered)

    assert reconciled == seed_shortcuts(with_chat)
    assert targets_and_cells(reconciled) == [
        ("chat", "root", 0, 0),
        ("getting-started", "open", 1, 0),
        ("files", "new", 2, 0),
        ("browser", "new", 3, 0),
        ("terminal", "new", 4, 0),
    ]
    assert reconciled[0].mode is ShortcutMode.FOCUS


def test_a_touched_list_gets_a_late_apps_shortcut_at_the_next_free_cell_with_nothing_else_moved(
    tmp_path: Path,
) -> None:
    before_chat, with_chat = builtin_registry_rows(tmp_path)
    touched = with_shortcut_moved(
        seed_shortcuts(before_chat), AppName("getting-started"), LaunchPathId("open"), GridCell(column=0, row=2)
    )

    reconciled = with_default_shortcuts_offered(touched, with_chat, default_shortcut_targets(before_chat))

    assert reconciled[:-1] == touched
    (chat,) = (shortcut for shortcut in reconciled if shortcut.target.app == "chat")
    assert chat == reconciled[-1]
    assert (chat.target.launch, chat.mode, chat.cell) == ("root", ShortcutMode.FOCUS, next_shortcut_cell(touched))
    assert chat.cell == GridCell(column=0, row=0)


def test_a_late_apps_shortcut_is_not_added_where_its_target_already_is(tmp_path: Path) -> None:
    before_chat, with_chat = builtin_registry_rows(tmp_path)
    placed_by_hand = (*seed_shortcuts(before_chat), shortcut_at("chat", "root", 6, 3, ShortcutMode.FOCUS))

    reconciled = with_default_shortcuts_offered(placed_by_hand, with_chat, default_shortcut_targets(before_chat))

    assert reconciled is placed_by_hand


def test_an_offered_app_an_internal_app_and_an_app_without_a_usable_default_shortcut_are_never_added(
    tmp_path: Path,
) -> None:
    rows = read_registry(
        write_registry(
            tmp_path / "apps.toml",
            builtin_chat_row_toml(),
            registry_row_toml("hidden", "http://localhost:2", is_internal=True, default_shortcuts=[("open", "focus")]),
            registry_row_toml("plain", "http://localhost:3"),
            registry_row_toml("odd", "http://localhost:5", default_shortcuts=[("make", "focus")]),
        )
    )
    # The person removed the chat's shortcut after it was offered: an empty list the seed no longer matches.
    emptied: tuple[DesktopShortcut, ...] = ()

    chat_root = ShortcutTarget(app=AppName("chat"), launch=LaunchPathId("root"))
    assert with_default_shortcuts_offered(emptied, rows, {chat_root}) is emptied
    assert default_shortcut_targets(rows) == {chat_root}


def test_an_app_that_keeps_its_shortcuts_off_the_desktop_is_neither_seeded_nor_offered_and_keeps_its_launch(
    tmp_path: Path,
) -> None:
    rows = read_registry(
        write_registry(
            tmp_path / "apps.toml",
            builtin_chat_row_toml(),
            registry_row_toml(
                "checklist",
                "http://localhost:2",
                program="checklist",
                launcher_rank=16,
                default_shortcuts=[("open", "focus")],
                seeds_shortcuts=False,
            ),
            # The same app with no shortcut declared, which the shell would otherwise choose one for.
            registry_row_toml("bare", "http://localhost:3", program="bare", seeds_shortcuts=False),
        )
    )
    chat_root = ShortcutTarget(app=AppName("chat"), launch=LaunchPathId("root"))

    assert [shortcut.target for shortcut in seed_shortcuts(rows)] == [chat_root]
    assert default_shortcut_targets(rows) == {chat_root}
    seeded = seed_shortcuts(rows)
    assert with_default_shortcuts_offered(seeded, rows, {chat_root}) is seeded
    # A bare ``open`` op still runs the launch the app's shortcut names.
    assert default_launch_path_id(rows[1]) == "open"


def test_an_offered_apps_further_default_shortcut_is_added_at_the_next_free_cell(tmp_path: Path) -> None:
    """A workspace offered the Screen's one shortcut before the Screen declared a second gets only the second."""
    rows = read_registry(
        write_registry(tmp_path / "apps.toml", screen_row_toml([("screen", "focus"), ("browser", "focus")]))
    )
    held = (shortcut_at("chat", "new", 0, 0), shortcut_at("screen", "screen", 2, 1))

    reconciled = with_default_shortcuts_offered(
        held, rows, {ShortcutTarget(app=AppName("screen"), launch=LaunchPathId("screen"))}
    )

    assert targets_and_cells(reconciled) == [
        ("chat", "new", 0, 0),
        ("screen", "screen", 2, 1),
        ("screen", "browser", 1, 0),
    ]
    assert reconciled[-1].mode is ShortcutMode.FOCUS


def test_only_the_shortcuts_of_apps_no_row_registers_are_dropped(tmp_path: Path) -> None:
    _, with_chat = builtin_registry_rows(tmp_path)
    held = (shortcut_at("chat", "new", 0, 0), shortcut_at("retired", "new", 0, 1), shortcut_at("files", "new", 0, 2))

    kept = without_shortcuts_of_unregistered_apps(held, with_chat)

    assert targets_and_cells(kept) == [("chat", "new", 0, 0), ("files", "new", 0, 2)]
    assert without_shortcuts_of_unregistered_apps(kept, with_chat) is kept


def test_the_targets_on_several_lists_are_every_target_some_list_holds() -> None:
    owners = (shortcut_at("chat", "new", 0, 0), shortcut_at("files", "new", 1, 0))
    visitors = (shortcut_at("files", "new", 0, 0), shortcut_at("unregistered", "open", 2, 0))

    assert _pairs(shortcut_targets_on([owners, visitors, ()])) == {
        ("chat", "new"),
        ("files", "new"),
        ("unregistered", "open"),
    }
    assert shortcut_targets_on([]) == frozenset()


# Layouts


def _layout(*placements: WindowPlacement) -> DesktopLayout:
    return DesktopLayout(version=1, updated_at=None, placements=placements)


def test_windows_without_a_placement_read_as_minimized_at_the_bottom_and_stale_placements_are_dropped() -> None:
    desktop: Desktop = desktop_with_windows(
        window_record(_WIN_1, "chat", "/a"), window_record(_WIN_2, "files", "/b"), window_record(_WIN_3, "chat", "/c")
    )
    layout = _layout(
        placement_record(_WIN_3),
        placement_record(WindowId("win-00000000000000ff")),
        placement_record(_WIN_1, is_minimized=True),
    )
    effective = effective_placements(layout, desktop)
    assert [placement.window_id for placement in effective] == [_WIN_2, _WIN_3, _WIN_1]
    assert effective[0].is_minimized is True and effective[0].frame == cascade_frame(2)
    assert focused_window_id(effective) == _WIN_3
    recent = most_recently_focused_window_of_app(layout, desktop, AppName("chat"))
    assert recent is not None and recent.id == _WIN_1
    assert most_recently_focused_window_of_app(layout, desktop, AppName("browser")) is None


def test_the_verbs_edit_one_placement_and_the_stack() -> None:
    layout = _layout(placement_record(_WIN_1), placement_record(_WIN_2))
    opened = with_window_placed_on_open(layout, _WIN_3, False, WindowSettings(), None)
    assert [placement.window_id for placement in opened.placements] == [_WIN_1, _WIN_2, _WIN_3]
    assert opened.placements[-1].frame == cascade_frame(2) and opened.placements[-1].is_minimized is False
    raised = with_window_raised(opened, _WIN_1)
    assert [placement.window_id for placement in raised.placements] == [_WIN_2, _WIN_3, _WIN_1]
    minimized = with_window_minimized(raised, _WIN_1)
    assert [placement.window_id for placement in minimized.placements] == [_WIN_2, _WIN_3, _WIN_1]
    assert minimized.placements[-1].is_minimized is True
    assert focused_window_id(minimized.placements) == _WIN_3
    maximized = with_window_state(minimized, _WIN_2, WindowState.MAXIMIZED)
    assert maximized.placements[-1].window_id == _WIN_2 and maximized.placements[-1].state is WindowState.MAXIMIZED
    assert maximized.placements[-1].frame == cascade_frame(0)
    fullscreen = with_window_state(maximized, _WIN_2, WindowState.FULLSCREEN)
    assert fullscreen.placements[-1].state is WindowState.FULLSCREEN
    assert fullscreen.placements[-1].frame == cascade_frame(0)
    assert with_window_restored(fullscreen, _WIN_2).placements[-1].state is WindowState.NORMAL
    restored = with_window_restored(maximized, _WIN_1)
    assert restored.placements[-1].window_id == _WIN_1
    assert restored.placements[-1].is_minimized is False and restored.placements[-1].state is WindowState.NORMAL
    framed = with_window_frame(restored, _WIN_3, Frame(x=0.2, y=0.2, width=0.3, height=0.3))
    assert framed.placements[-1].window_id == _WIN_3 and framed.placements[-1].frame.x == 0.2
    # A window with no placement yet gets its default before the verb applies.
    absent = with_window_raised(_layout(), _WIN_1)
    assert absent.placements == (placement_record(_WIN_1),)


def test_a_pulled_out_window_stays_where_it_is_and_every_showing_verb_brings_it_back() -> None:
    layout = _layout(placement_record(_WIN_1), placement_record(_WIN_2), placement_record(_WIN_3))
    detached = with_window_detached(layout, _WIN_2)
    # Where it stood, its frame kept, shown but out: the ghost stands there and focus skips it.
    assert [placement.window_id for placement in detached.placements] == [_WIN_1, _WIN_2, _WIN_3]
    assert detached.placements[1].is_detached is True and detached.placements[1].is_minimized is False
    assert detached.placements[1].frame == cascade_frame(0)
    assert focused_window_id(with_window_detached(detached, _WIN_3).placements) == _WIN_1
    # Back at its kept frame, on top, normal.
    returned = with_window_reattached(detached, _WIN_2, None)
    assert returned.placements[-1].window_id == _WIN_2
    assert returned.placements[-1].is_detached is False and returned.placements[-1].state is WindowState.NORMAL
    assert returned.placements[-1].frame == cascade_frame(0)
    # Back where a drop back onto the desktop named.
    dropped = with_window_reattached(detached, _WIN_2, Frame(x=0.4, y=0.3, width=0.5, height=0.5))
    assert dropped.placements[-1].frame == Frame(x=0.4, y=0.3, width=0.5, height=0.5)
    # A drop that overhangs the backdrop lands wholly inside it.
    overhanging = with_window_reattached(detached, _WIN_2, Frame(x=0.8, y=0.7, width=0.5, height=0.5))
    assert overhanging.placements[-1].frame == Frame(x=0.5, y=0.5, width=0.5, height=0.5)
    # Every verb that shows the window on the desktop brings it back.
    assert with_window_raised(detached, _WIN_2).placements[-1].is_detached is False
    assert with_window_restored(detached, _WIN_2).placements[-1].is_detached is False
    assert with_window_state(detached, _WIN_2, WindowState.MAXIMIZED).placements[-1].is_detached is False
    assert with_window_frame(detached, _WIN_2, cascade_frame(3)).placements[-1].is_detached is False
    # Minimize shows nothing: the window stays out, and its ghost goes out of sight until detach shows it again.
    hidden = with_window_minimized(detached, _WIN_2)
    assert hidden.placements[1].is_detached is True and hidden.placements[1].is_minimized is True
    shown_again = with_window_detached(hidden, _WIN_2)
    assert shown_again.placements[1].is_detached is True and shown_again.placements[1].is_minimized is False
    returned_from_hidden = with_window_reattached(hidden, _WIN_2, None)
    assert returned_from_hidden.placements[-1].is_detached is False
    assert returned_from_hidden.placements[-1].is_minimized is False
    # A placement file without the key reads as attached.
    stored_without_key = WindowPlacement.model_validate(
        {"window_id": str(_WIN_1), "frame": cascade_frame(0).model_dump(), "state": "NORMAL", "is_minimized": False}
    )
    assert stored_without_key.is_detached is False


def test_a_desktop_seeded_from_another_copies_its_wallpaper_and_windows_as_new_windows() -> None:
    settled = window_record(WindowId("win-000000000000000a"), "terminal", "/?session=terminal-1")
    pinned = window_record(
        WindowId("win-000000000000000c"), "chat", "/", is_pinned=True, scope=LocationScope.INDEPENDENT
    )
    bare = desktop_with_windows(settled, pinned)
    source = bare.model_copy_update(
        to_update(bare.field_ref().wallpaper, Wallpaper(kind=WallpaperKind.BUNDLED, name=WallpaperName("dunes"))),
    )
    later = TEST_NOW + timedelta(hours=1)
    seeded = desktop_seeded_from(
        source,
        DesktopId("alice"),
        "Alice",
        "#16A34A",
        1,
        [WindowId("win-00000000000000ff"), WindowId("win-00000000000000fe")],
        later,
        ParticipantKey("user:user-alice"),
    )
    assert (seeded.id, seeded.name, seeded.color, seeded.glyph) == ("alice", "Alice", "#16A34A", 1)
    assert seeded.owner == "user:user-alice" and source.owner is None
    assert seeded.wallpaper == source.wallpaper
    copied, copied_pinned = seeded.windows
    assert (copied.id, copied.app, copied.path, copied.title) == ("win-00000000000000ff", "terminal", settled.path, "")
    assert copied.opened_at == later
    assert (copied.is_pinned, copied.scope) == (False, LocationScope.LINKED)
    # The pinned window comes over as the app's pinned window of the new desktop, so the ensure that runs on every
    # read finds it and mints no second one.
    assert (copied_pinned.id, copied_pinned.app, copied_pinned.is_pinned, copied_pinned.scope) == (
        "win-00000000000000fe",
        "chat",
        True,
        LocationScope.INDEPENDENT,
    )
    chat_pin = _pin("chat", scope=LocationScope.INDEPENDENT)
    ensured = with_pinned_windows_ensured(without_pin_marks(seeded, {AppName("chat")}), [chat_pin], later)
    assert ensured.desktop is seeded and ensured.is_written is False
    with pytest.raises(InvalidShellValueError):
        desktop_seeded_from(source, DesktopId("bob"), "Bob", "#16A34A", 1, [], later, None)


def _placed(window_id: WindowId, x: float, width: float, is_minimized: bool = False) -> WindowPlacement:
    return WindowPlacement(
        window_id=window_id,
        frame=Frame(x=x, y=0.1, width=width, height=0.5),
        state=WindowState.NORMAL,
        is_minimized=is_minimized,
    )


def test_side_by_side_snaps_the_shown_window_to_the_half_its_centre_is_on_and_puts_it_on_top() -> None:
    """The multiplayer spec, section 9.2: the shown window keeps the side its frame's centre is already on, the window
    it is laid out beside takes the other, and the shown one ends on top; a minimized or never-placed shown window
    counts as being on the right."""
    centred_left = _layout(_placed(_WIN_1, 0.1, 0.3), _placed(_WIN_2, 0.5, 0.4))
    laid = with_windows_side_by_side(centred_left, _WIN_1, _WIN_2, frozenset())
    assert [(placement.window_id, placement.state, placement.is_minimized) for placement in laid.placements] == [
        (_WIN_2, WindowState.SNAPPED_RIGHT, False),
        (_WIN_1, WindowState.SNAPPED_LEFT, False),
    ]
    assert laid.placements[-1].frame == centred_left.placements[0].frame

    centred_right = _layout(_placed(_WIN_2, 0.0, 0.2), _placed(_WIN_1, 0.4, 0.5))
    laid = with_windows_side_by_side(centred_right, _WIN_1, _WIN_2, frozenset())
    assert [(placement.window_id, placement.state) for placement in laid.placements] == [
        (_WIN_2, WindowState.SNAPPED_LEFT),
        (_WIN_1, WindowState.SNAPPED_RIGHT),
    ]

    minimized_on_the_left = _layout(_placed(_WIN_1, 0.0, 0.3, is_minimized=True), _placed(_WIN_2, 0.0, 0.3))
    laid = with_windows_side_by_side(minimized_on_the_left, _WIN_1, _WIN_2, frozenset())
    assert [(placement.window_id, placement.state, placement.is_minimized) for placement in laid.placements] == [
        (_WIN_2, WindowState.SNAPPED_LEFT, False),
        (_WIN_1, WindowState.SNAPPED_RIGHT, False),
    ]

    never_placed = _layout(_placed(_WIN_2, 0.6, 0.3))
    laid = with_windows_side_by_side(never_placed, _WIN_1, _WIN_2, frozenset())
    assert [(placement.window_id, placement.state) for placement in laid.placements] == [
        (_WIN_2, WindowState.SNAPPED_LEFT),
        (_WIN_1, WindowState.SNAPPED_RIGHT),
    ]


def test_side_by_side_leaves_a_window_that_cannot_be_snapped_at_its_own_frame_and_state() -> None:
    """A window whose app declares ``can_maximize = false`` is left where it is, and the other still takes its half:
    the half the shown window's centre is on when it is the one snapped, the other half when it is the one left."""
    shown, beside = _placed(_WIN_1, 0.1, 0.3), _placed(_WIN_2, 0.5, 0.4)
    layout = _layout(shown, beside)

    beside_left = with_windows_side_by_side(layout, _WIN_1, _WIN_2, frozenset({_WIN_2}))
    assert [(placement.window_id, placement.state, placement.frame) for placement in beside_left.placements] == [
        (_WIN_2, WindowState.NORMAL, beside.frame),
        (_WIN_1, WindowState.SNAPPED_LEFT, shown.frame),
    ]

    shown_left = with_windows_side_by_side(layout, _WIN_1, _WIN_2, frozenset({_WIN_1}))
    assert [(placement.window_id, placement.state, placement.frame) for placement in shown_left.placements] == [
        (_WIN_2, WindowState.SNAPPED_RIGHT, beside.frame),
        (_WIN_1, WindowState.NORMAL, shown.frame),
    ]

    minimized = _layout(_placed(_WIN_1, 0.1, 0.3, is_minimized=True), beside)
    both_left = with_windows_side_by_side(minimized, _WIN_1, _WIN_2, frozenset({_WIN_1, _WIN_2}))
    assert [(placement.window_id, placement.state, placement.is_minimized) for placement in both_left.placements] == [
        (_WIN_2, WindowState.NORMAL, False),
        (_WIN_1, WindowState.NORMAL, False),
    ]

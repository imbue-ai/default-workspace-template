"""Tests for graphics_report.py."""

import http.server
import socketserver
import threading
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import pytest

from workspace_scripts import graphics_report, verify_app
from workspace_scripts.graphics_report import (
    BUDGET_BYTES,
    GraphicsReport,
    GraphicsVerdict,
    LayerCost,
)

_MIB = 1024 * 1024


def _resource(size_mib: int, free_mib: int = 0) -> dict[str, Any]:
    return {
        "attrs": {
            "size": {"value": f"{size_mib * _MIB:x}"},
            "free_size": {"value": f"{free_mib * _MIB:x}"},
        }
    }


def _manager(limit_mib: int) -> dict[str, Any]:
    return {"attrs": {"hard_memory_limit": {"value": f"{limit_mib * _MIB:x}"}}}


def _memory_dump(allocators: dict[str, Any]) -> dict[str, Any]:
    return {"ph": "v", "pid": 7, "args": {"dumps": {"allocators": allocators}}}


def test_tile_memory_in_use_leaves_out_what_the_pool_keeps_for_reuse_and_the_browser_windows_own_pool() -> (
    None
):
    budget_mib = BUDGET_BYTES // _MIB
    dump = _memory_dump(
        {
            # The browser window's own compositor, which the forced budget does not reach.
            "cc/tile_manager_1": _manager(512),
            "cc/tile_memory/provider_1/resource_1": _resource(300),
            # The page's, part of it kept for reuse.
            "cc/tile_manager_2": _manager(budget_mib),
            "cc/tile_memory/provider_2/resource_1": _resource(15),
            "cc/tile_memory/provider_2/ResourcePool/resource_2": _resource(25, 25),
        }
    )

    assert graphics_report._tile_memory_in_use([dump], BUDGET_BYTES) == 15 * _MIB


def test_tile_memory_in_use_is_unknown_when_no_pool_runs_under_the_budget() -> None:
    dump = _memory_dump(
        {
            "cc/tile_manager_1": _manager(512),
            "cc/tile_memory/provider_1/resource_1": _resource(300),
        }
    )

    assert graphics_report._tile_memory_in_use([dump], BUDGET_BYTES) is None


def _layer(
    layer_id: int,
    name: str,
    visible_rect: list[int],
    drawn_bytes: int,
    raster_scale: float = 1.0,
) -> dict[str, Any]:
    return {
        "layer_id": layer_id,
        "layer_name": name,
        "draws_content": 1,
        "bounds": {"width": visible_rect[2], "height": visible_rect[3]},
        "visible_rect": visible_rect,
        "gpu_memory_usage": drawn_bytes,
        "raster_scales": {"contents_scale": [raster_scale, raster_scale]},
        "compositing_reason_ids": ["3DTransform"],
        "tilings": [{"num_tiles": 1}],
    }


def _frame(
    layers: list[dict[str, Any]],
    is_out_of_memory: bool = False,
    viewport: tuple[int, int] = (
        graphics_report.VIEWPORT_WIDTH,
        graphics_report.VIEWPORT_HEIGHT,
    ),
) -> dict[str, Any]:
    return {
        "name": "LayerTreeHostImpl:snapshot",
        "args": {
            "snapshot": {
                "device_viewport_size": {"width": viewport[0], "height": viewport[1]},
                "tile_manager_basic_state": {
                    "did_oom_on_last_assign": is_out_of_memory
                },
                "active_tiles": [
                    {"gpu_memory_usage": layer["gpu_memory_usage"]} for layer in layers
                ],
                "active_tree": {"layers": layers},
            }
        },
    }


def test_page_frames_are_read_from_the_pages_compositor_and_its_fullest_frame() -> None:
    document = "Scrolling background of LayoutView #document"
    wall = "LayoutBlockFlow DIV class='wall'"
    events = [
        # The browser window draws through a compositor of its own, traced beside the page's.
        _frame(
            [
                _layer(
                    1, "DesktopNativeWidgetAura - content window", [0, 0, 1440, 987], 99
                )
            ],
            viewport=(1440, 987),
        ),
        _frame(
            [
                _layer(1, document, [0, 0, 1440, 900], 4000),
                # Drawn at twice its size: four times the bytes of its visible part. Not yet named.
                _layer(2, "", [0, 0, 100, 50], 0, 2.0),
            ],
            is_out_of_memory=True,
        ),
        _frame(
            [
                _layer(1, document, [0, 0, 1440, 900], 1000),
                _layer(2, wall, [0, 0, 100, 50], 0, 2.0),
            ]
        ),
    ]

    frames = graphics_report._read_page_frames(events)

    assert frames is not None
    assert frames.is_out_of_memory
    assert frames.layers == (
        LayerCost(
            element=document,
            drawn_bytes=4000,
            visible_bytes=1440 * 900 * 4,
            width_px=1440,
            height_px=900,
            compositing_reasons=("3DTransform",),
        ),
        LayerCost(
            element=wall,
            drawn_bytes=0,
            visible_bytes=100 * 50 * 4 * 4,
            width_px=200,
            height_px=100,
            compositing_reasons=("3DTransform",),
        ),
    )


def test_page_frames_are_missing_when_only_the_browser_window_was_traced() -> None:
    events = [
        _frame([_layer(1, "DesktopNativeWidgetAura - content window", [0, 0, 9, 9], 9)])
    ]

    assert graphics_report._read_page_frames(events) is None


def test_a_page_drawn_at_another_size_than_the_reference_window_is_refused() -> None:
    events = [
        _frame(
            [
                _layer(
                    1, "Scrolling background of LayoutView #document", [0, 0, 9, 9], 9
                )
            ],
            viewport=(2880, 1800),
        )
    ]

    with pytest.raises(graphics_report.GraphicsMeasurementError, match="2880x1800"):
        graphics_report._read_page_frames(events)


@pytest.mark.parametrize(
    ("in_use_share", "logged_count", "is_out_of_memory_now", "verdict"),
    [
        (0.06, 0, False, GraphicsVerdict.FITS),
        (0.49, 0, False, GraphicsVerdict.FITS),
        (0.50, 0, False, GraphicsVerdict.CLOSE),
        # It ran out at some moment and recovered.
        (0.20, 3, False, GraphicsVerdict.CLOSE),
        # A page that stopped drawing logs few lines while it is measured, and is still out of memory.
        (0.80, 3, True, GraphicsVerdict.OVER),
        (0.80, 200, False, GraphicsVerdict.OVER),
    ],
)
def test_the_verdict_follows_running_out_of_memory_before_the_share_in_use(
    in_use_share: float,
    logged_count: int,
    is_out_of_memory_now: bool,
    verdict: GraphicsVerdict,
) -> None:
    assert (
        graphics_report._judge(
            int(in_use_share * BUDGET_BYTES),
            BUDGET_BYTES,
            logged_count,
            is_out_of_memory_now,
        )
        is verdict
    )


def _wall(name: str, visible_mib: int, drawn_mib: int = 1) -> LayerCost:
    return LayerCost(
        element=f"LayoutBlockFlow DIV class='{name}'",
        drawn_bytes=drawn_mib * _MIB,
        visible_bytes=visible_mib * _MIB,
        width_px=9500,
        height_px=1004,
        compositing_reasons=("3DTransform", "Transform3DSceneLeaf"),
    )


def test_a_report_over_the_budget_ranks_layers_by_what_their_visible_part_needs() -> (
    None
):
    report = GraphicsReport(
        verdict=GraphicsVerdict.OVER,
        in_use_bytes=104 * _MIB,
        budget_bytes=128 * _MIB,
        out_of_memory_count=210,
        layers=(
            _wall("wall right", 32),
            _wall("floor", 64),
            *(_wall(f"frame {index}", 1) for index in range(8)),
        ),
    )

    rendered = graphics_report.render_graphics_report(report)
    # Out of memory in the frames the report drew, with nothing logged while it ran.
    rendered_with_nothing_logged = graphics_report.render_graphics_report(
        report._replace(out_of_memory_count=0)
    )

    assert rendered == (
        "Graphics: OVER the tile-memory budget. The browser ran out of memory for what is on screen "
        "(210 times), so parts of the page will blink, go blank or show stale content.\n"
        "  Measured in a 1440x900 window: the share is what a full window takes of the smallest "
        "budget any screen gets.\n"
        "  Layers, by the share of the budget their visible part needs:\n"
        "     50%  LayoutBlockFlow DIV class='floor'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)\n"
        "     25%  LayoutBlockFlow DIV class='wall right'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)\n"
        "      1%  LayoutBlockFlow DIV class='frame 0'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)\n"
        "      1%  LayoutBlockFlow DIV class='frame 1'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)\n"
        "      1%  LayoutBlockFlow DIV class='frame 2'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)\n"
        "      1%  LayoutBlockFlow DIV class='frame 3'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)\n"
        "      3%  4 more layers\n"
        "  What uses it up and how to lower it: .agents/shared/references/apps/code/graphics.md"
    )
    assert rendered_with_nothing_logged.splitlines() == [
        "Graphics: OVER the tile-memory budget. The browser is out of memory for what is on screen, "
        "so parts of the page will blink, go blank or show stale content.",
        *rendered.splitlines()[1:],
    ]


def test_a_report_that_is_close_ranks_layers_by_what_they_hold_unless_the_page_ran_out_of_memory() -> (
    None
):
    close = GraphicsReport(
        verdict=GraphicsVerdict.CLOSE,
        in_use_bytes=96 * _MIB,
        budget_bytes=128 * _MIB,
        out_of_memory_count=0,
        layers=(
            _wall("starved", visible_mib=64, drawn_mib=32),
            _wall("held", visible_mib=32, drawn_mib=64),
        ),
    )
    starved = "LayoutBlockFlow DIV class='starved'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)"
    held = "LayoutBlockFlow DIV class='held'  9500x1004 px  (3DTransform, Transform3DSceneLeaf)"

    never_ran_out = graphics_report.render_graphics_report(close).splitlines()
    recovered = graphics_report.render_graphics_report(
        close._replace(out_of_memory_count=1)
    ).splitlines()

    assert never_ran_out[0] == (
        "Graphics: CLOSE to the tile-memory budget, using 75% of it."
    )
    assert never_ran_out[2:5] == [
        "  Layers, by the share of the budget they hold:",
        f"     50%  {held}",
        f"     25%  {starved}",
    ]
    assert recovered[0] == (
        "Graphics: CLOSE to the tile-memory budget, using 75% of it. The browser ran out of memory "
        "for what is on screen (1 time), then recovered."
    )
    assert recovered[2:5] == [
        "  Layers, by the share of the budget their visible part needs:",
        f"     50%  {starved}",
        f"     25%  {held}",
    ]


def test_a_report_that_fits_is_one_line_and_one_with_no_layers_says_they_were_not_read() -> (
    None
):
    fits = GraphicsReport(
        verdict=GraphicsVerdict.FITS,
        in_use_bytes=8 * _MIB,
        budget_bytes=128 * _MIB,
        out_of_memory_count=0,
        layers=(_wall("page", 8),),
    )
    over_without_layers = fits._replace(
        verdict=GraphicsVerdict.OVER, out_of_memory_count=40, layers=None
    )

    assert graphics_report.render_graphics_report(fits) == (
        "Graphics: fits the tile-memory budget, using 6% of it in 1 layer."
    )
    assert (
        "  The page drew too slowly for its layers to be read."
        in graphics_report.render_graphics_report(over_without_layers).splitlines()
    )


def test_measuring_is_refused_when_the_workspace_is_short_of_memory() -> None:
    with pytest.raises(
        graphics_report.GraphicsMeasurementError,
        match=r"900 MB of memory is free.*free-workspace-memory",
    ):
        with graphics_report.measuring_graphics(
            "http://127.0.0.1:9/", read_available_memory=lambda: 900 * _MIB
        ):
            pass


_PLAIN_PAGE = b"""<!doctype html><html><body><h1>Reading list</h1>
<table><tr><td>Dune</td><td>read</td></tr><tr><td>Emma</td><td>unread</td></tr></table>
</body></html>"""

# A corridor drawn the way that runs a page out of tile memory: long walls turned edge-on under
# perspective, each kept at full resolution along its whole length. Hidden until the button is pressed,
# and again once Escape is.
_CORRIDOR_PAGE = (
    b"""<!doctype html><html><head><style>
body { margin: 0; height: 100vh; overflow: hidden; background: #07070c; }
#stage { position: fixed; inset: 0; perspective: 850px; }
#stage[hidden] { display: none; }
#world { position: absolute; left: 50%; top: 50%; width: 0; height: 0; transform-style: preserve-3d; }
.wall { position: absolute; left: 0; top: 0; width: 9500px; height: 945px; transform-origin: 0 0;
  background: repeating-linear-gradient(90deg, #2a2440 0 80px, #3b3360 80px 160px); }
</style></head><body><button id="enter">Enter</button>
<div id="stage" hidden><div id="world">"""
    + b"".join(
        f'<div class="wall" style="transform: translate3d({offset}px, -472px, 0) rotateY(90deg)"></div>'.encode()
        for offset in (-720, -600, -480, 480, 600, 720)
    )
    + b"""</div></div>
<script>
const stage = document.getElementById("stage");
document.getElementById("enter").onclick = () => stage.hidden = false;
document.onkeydown = event => { if (event.key === "Escape") stage.hidden = true; };
</script>
</body></html>"""
)

# The corridor with its walls repainted on every frame, so it runs out of memory for as long as it is shown.
_ANIMATED_CORRIDOR_PAGE = _CORRIDOR_PAGE.replace(
    b"</style>",
    b"@keyframes slide { to { background-position: 160px 0; } }\n"
    b".wall { animation: slide 1s linear infinite; }\n</style>",
)


@contextmanager
def _serving(page: bytes) -> Generator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


def _plenty_of_memory() -> int:
    return 64 * 1024 * _MIB


@pytest.mark.browser
@pytest.mark.timeout(120, func_only=False)
def test_a_plain_page_fits_and_its_document_is_the_layer_holding_the_memory() -> None:
    with _serving(_PLAIN_PAGE) as url:
        with graphics_report.measuring_graphics(
            url, read_available_memory=_plenty_of_memory
        ) as measurement:
            report = measurement.report(run_seconds=1.0)

    assert report.verdict is GraphicsVerdict.FITS
    assert report.out_of_memory_count == 0
    assert 0 < report.in_use_bytes < BUDGET_BYTES // 4
    assert report.layers is not None
    assert "LayoutView #document" in report.layers[0].element


@pytest.mark.browser
@pytest.mark.timeout(120, func_only=False)
def test_a_page_that_does_not_load_cannot_be_measured() -> None:
    with _serving(_PLAIN_PAGE) as url:
        pass

    with pytest.raises(
        graphics_report.GraphicsMeasurementError, match="the page did not load"
    ):
        with graphics_report.measuring_graphics(
            url, read_available_memory=_plenty_of_memory
        ):
            pass


# This is also what holds the report to the browser's internals: the out-of-memory line it counts in
# the browser's log, and the shape of the frame snapshots it reads the layers from.
@pytest.mark.browser
@pytest.mark.timeout(120, func_only=False)
def test_each_state_a_script_drives_the_page_to_is_measured_on_its_own() -> None:
    with _serving(_CORRIDOR_PAGE) as url:
        with graphics_report.measuring_graphics(
            url, read_available_memory=_plenty_of_memory
        ) as measurement:
            as_loaded = measurement.report(run_seconds=1.0)
            measurement.page.click("#enter")
            in_the_corridor = measurement.report(run_seconds=2.0)
            measurement.page.keyboard.press("Escape")
            back_out = measurement.report(run_seconds=1.0)

    assert as_loaded.verdict is GraphicsVerdict.FITS
    assert in_the_corridor.verdict is GraphicsVerdict.OVER
    assert in_the_corridor.out_of_memory_count > 0
    assert in_the_corridor.layers is not None
    heaviest = max(in_the_corridor.layers, key=lambda layer: layer.visible_bytes)
    assert "class='wall'" in heaviest.element
    assert heaviest.visible_bytes > BUDGET_BYTES // 8
    assert back_out.verdict is not GraphicsVerdict.OVER
    assert back_out.in_use_bytes < BUDGET_BYTES // 4


@pytest.mark.browser
@pytest.mark.timeout(120, func_only=False)
def test_a_state_is_not_held_to_what_an_over_budget_state_logged_after_its_report() -> (
    None
):
    with _serving(_ANIMATED_CORRIDOR_PAGE) as url:
        with graphics_report.measuring_graphics(
            url, read_available_memory=_plenty_of_memory
        ) as measurement:
            measurement.page.click("#enter")
            in_the_corridor = measurement.report(run_seconds=1.0)
            # A script takes a while to drive the page on, and the corridor runs out of memory all that time.
            measurement.page.wait_for_timeout(1000)
            measurement.page.keyboard.press("Escape")
            back_out = measurement.report(run_seconds=1.0)

    assert in_the_corridor.verdict is GraphicsVerdict.OVER
    assert back_out.verdict is not GraphicsVerdict.OVER


@pytest.mark.browser
@pytest.mark.timeout(120, func_only=False)
def test_checking_an_app_with_graphics_prints_the_report_after_the_page_checks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with _serving(_PLAIN_PAGE) as url:
        verify_app.check_app(url, marker="Reading list", is_reporting_graphics=True)

    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith(f"OK: {url} responding (HTTP 200)")
    assert printed[-1].startswith("Graphics: fits the tile-memory budget, using ")

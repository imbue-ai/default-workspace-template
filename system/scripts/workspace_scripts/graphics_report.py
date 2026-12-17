"""Whether a page fits the smallest tile-memory budget a user's browser gives an app window.

A browser keeps each layer of a page as bitmap tiles and gives every window's compositor a fixed
budget for them; a page that asks for more stops being drawn in places. The budget follows the
user's screen and has a floor, and a full window takes the largest share of it on a 2x screen at
that floor: a 1440x900 window against 512 MB. This measures that share at a quarter of the pixels
against a quarter of the budget, which the workspace's software rendering can afford: the page runs
in a 1440x900 window at 1x with the budget forced to 128 MB.

``verify_app.py --graphics`` reports on a page as it loads. A state a page only reaches once it is
used is measured from a script, which drives the page first::

    with measuring_graphics("http://127.0.0.1:8080/") as measurement:
        measurement.page.click("#enter")
        print(render_graphics_report(measurement.report()))
"""

import base64
import json
import os
import re
import tempfile
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, NamedTuple

from oom_priority.meminfo import read_meminfo
from playwright.sync_api import CDPSession, Page, sync_playwright

from workspace_scripts.headless_fortress import (
    HEADLESS_LAUNCH_ARGS,
    fortress_executable_path,
)

_MIB: Final[int] = 1024 * 1024
VIEWPORT_WIDTH: Final[int] = 1440
VIEWPORT_HEIGHT: Final[int] = 900
BUDGET_BYTES: Final[int] = 128 * _MIB
DEFAULT_RUN_SECONDS: Final[float] = 5.0
# A run takes most of this for the browser itself, and the memory guard stops commands below its own line.
_REQUIRED_AVAILABLE_BYTES: Final[int] = 1536 * _MIB
_CLOSE_SHARE: Final[float] = 0.5
# A page that runs short for a moment, as its busiest frames pass, logs a few of these; one that
# stays short logs one for every frame it tries to draw.
_HANDFUL_OF_OUT_OF_MEMORY_LINES: Final[int] = 10
# What Chromium's tile manager logs each time a tile that is on screen cannot be given memory.
_OUT_OF_MEMORY_LOG_TEXT: Final[str] = "tile memory limits exceeded"
# The event that carries a frame's snapshot: the first in Fortress's Chromium, the second in the older
# one Playwright installs for itself, which a repository without the workspace image is tested against.
_FRAME_SNAPSHOT_EVENTS: Final[frozenset[str]] = frozenset(
    {"LayerTreeHostImpl:snapshot", "cc::LayerTreeHostImpl"}
)
_BYTES_PER_PIXEL: Final[int] = 4
_SHOWN_LAYER_COUNT: Final[int] = 6
_TRACE_TIMEOUT_SECONDS: Final[float] = 60.0
_GUIDANCE_PATH: Final[str] = ".agents/shared/references/apps/code/graphics.md"

_TILE_MANAGER_NAME: Final[re.Pattern[str]] = re.compile(r"cc/tile_manager_(-?\d+)$")
_TILE_RESOURCE_NAME: Final[re.Pattern[str]] = re.compile(
    r"cc/tile_memory/provider_(-?\d+)/(?:.*/)?resource_\d+$"
)

# A frame is what carries the compositor's snapshot, and a page that is not animating draws none.
_DRAW_A_FEW_FRAMES: Final[str] = """() => new Promise(done => {
  const dot = document.createElement("div");
  dot.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;pointer-events:none;background:#000";
  document.documentElement.appendChild(dot);
  let drawn = 0;
  (function draw() {
    dot.style.background = drawn % 2 ? "#000" : "#010101";
    if (++drawn < 8) requestAnimationFrame(draw); else { dot.remove(); done(drawn); }
  })();
})"""


class GraphicsMeasurementError(Exception):
    """The measurement could not be made, so there is nothing to report."""


class GraphicsVerdict(StrEnum):
    FITS = "fits"
    CLOSE = "close"
    OVER = "over"


class LayerCost(NamedTuple):
    """One layer of the page's fullest frame, and the tile memory it takes."""

    # The layer as the browser names it: the element's kind, tag, id and classes.
    element: str
    # What its tiles hold. A layer the budget starved holds less than it needs, down to nothing.
    drawn_bytes: int
    # What its visible part takes at the scale it is drawn at, whether or not it was given the memory.
    visible_bytes: int
    width_px: int
    height_px: int
    # Why the browser made it a layer of its own, in the browser's own terms.
    compositing_reasons: tuple[str, ...]


class GraphicsReport(NamedTuple):
    """How much of the tile-memory budget a page takes, and which layers take it."""

    verdict: GraphicsVerdict
    in_use_bytes: int
    budget_bytes: int
    # How often the browser logged that it could not give an on-screen tile memory: since the page loaded,
    # or since the report before this one on the same page (since this one was asked for, when that one
    # was over the budget).
    out_of_memory_count: int
    # None when the page drew too slowly for a frame to be read.
    layers: tuple[LayerCost, ...] | None


class _PageFrames(NamedTuple):
    is_out_of_memory: bool
    layers: tuple[LayerCost, ...]


def _hex_bytes(attribute: dict[str, Any] | None) -> int:
    return int(attribute["value"], 16) if attribute else 0


def _tile_memory_in_use(
    memory_dump_events: Sequence[dict[str, Any]], budget_bytes: int
) -> int | None:
    """Bytes held by tiles in the fullest pool that runs under the budget, or None when none does.

    A pool also keeps the tiles it has finished with, for reuse, and the budget is not charged for
    those. The browser window draws through a compositor of its own, whose pool the forced budget
    does not reach.
    """
    in_use_by_pool: dict[str, int] = {}
    for event in memory_dump_events:
        if event.get("ph") != "v":
            continue
        allocators = event["args"]["dumps"].get("allocators", {})
        for name, allocator in allocators.items():
            manager = _TILE_MANAGER_NAME.match(name)
            attributes = allocator.get("attrs", {})
            if (
                manager
                and _hex_bytes(attributes.get("hard_memory_limit")) == budget_bytes
            ):
                in_use_by_pool.setdefault(manager.group(1), 0)
        for name, allocator in allocators.items():
            resource = _TILE_RESOURCE_NAME.match(name)
            if resource and resource.group(1) in in_use_by_pool:
                attributes = allocator.get("attrs", {})
                in_use_by_pool[resource.group(1)] += _hex_bytes(
                    attributes.get("size")
                ) - _hex_bytes(attributes.get("free_size"))
    return max(in_use_by_pool.values(), default=None)


def _is_page_frame(snapshot: dict[str, Any]) -> bool:
    return any(
        (layer.get("layer_name") or "").startswith("Layout")
        or "LayoutView" in (layer.get("layer_name") or "")
        for layer in snapshot.get("active_tree", {}).get("layers", [])
    )


def _layer_cost(layer: dict[str, Any], element: str) -> LayerCost:
    scale_x, scale_y = (layer.get("raster_scales") or {}).get("contents_scale") or (
        1.0,
        1.0,
    )
    visible = layer.get("visible_rect") or (0, 0, 0, 0)
    bounds = layer.get("bounds", {})
    return LayerCost(
        element=element,
        drawn_bytes=layer.get("gpu_memory_usage", 0),
        visible_bytes=round(
            visible[2] * visible[3] * scale_x * scale_y * _BYTES_PER_PIXEL
        ),
        width_px=round(bounds.get("width", 0) * scale_x),
        height_px=round(bounds.get("height", 0) * scale_y),
        compositing_reasons=tuple(layer.get("compositing_reason_ids") or ()),
    )


def _read_page_frames(trace_events: Sequence[dict[str, Any]]) -> _PageFrames | None:
    """The page's frames among those traced, or None when the page drew none.

    Every compositor in the browser is traced: the browser window's own, and one for each embedded
    page from another site. The page's is the one drawing documents at the reference window's size.
    """
    snapshots = [
        event["args"]["snapshot"]
        for event in trace_events
        if event.get("name") in _FRAME_SNAPSHOT_EVENTS
        and event.get("args", {}).get("snapshot")
    ]
    page_snapshots = [snapshot for snapshot in snapshots if _is_page_frame(snapshot)]
    if not page_snapshots:
        return None
    sizes = [
        (
            snapshot.get("device_viewport_size", {}).get("width"),
            snapshot.get("device_viewport_size", {}).get("height"),
        )
        for snapshot in page_snapshots
    ]
    frames = [
        snapshot
        for snapshot, size in zip(page_snapshots, sizes, strict=True)
        if size == (VIEWPORT_WIDTH, VIEWPORT_HEIGHT)
    ]
    if not frames:
        seen = ", ".join(sorted({f"{width}x{height}" for width, height in sizes}))
        raise GraphicsMeasurementError(
            f"the browser drew the page at {seen}, not {VIEWPORT_WIDTH}x{VIEWPORT_HEIGHT}, "
            "so its share of the budget cannot be read"
        )

    def tile_bytes(snapshot: dict[str, Any]) -> int:
        return sum(
            tile.get("gpu_memory_usage", 0) for tile in snapshot.get("active_tiles", [])
        )

    # The browser names a layer only while it is being traced, and a layer that was already drawn
    # gets its name a few frames into the trace: so a name is taken from whichever frame has it.
    element_by_layer_id: dict[int, str] = {}
    for snapshot in frames:
        for layer in snapshot.get("active_tree", {}).get("layers", []):
            if layer.get("layer_name"):
                element_by_layer_id[layer.get("layer_id", -1)] = layer["layer_name"]

    fullest = max(frames, key=tile_bytes)
    return _PageFrames(
        is_out_of_memory=any(
            snapshot.get("tile_manager_basic_state", {}).get("did_oom_on_last_assign")
            for snapshot in frames
        ),
        layers=tuple(
            _layer_cost(layer, element_by_layer_id.get(layer.get("layer_id", -1), ""))
            for layer in fullest.get("active_tree", {}).get("layers", [])
            if layer.get("draws_content") and layer.get("tilings")
        ),
    )


def _judge(
    in_use_bytes: int,
    budget_bytes: int,
    out_of_memory_count: int,
    is_out_of_memory_now: bool,
) -> GraphicsVerdict:
    if is_out_of_memory_now or out_of_memory_count > _HANDFUL_OF_OUT_OF_MEMORY_LINES:
        return GraphicsVerdict.OVER
    if out_of_memory_count > 0 or in_use_bytes >= _CLOSE_SHARE * budget_bytes:
        return GraphicsVerdict.CLOSE
    return GraphicsVerdict.FITS


def _counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _layer_lines(
    layers: tuple[LayerCost, ...], budget_bytes: int, is_ranking_by_need: bool
) -> list[str]:
    def cost(layer: LayerCost) -> int:
        return layer.visible_bytes if is_ranking_by_need else layer.drawn_bytes

    ranked = sorted(layers, key=cost, reverse=True)
    lines = [
        f"  {cost(layer) / budget_bytes:>6.0%}  {layer.element}  {layer.width_px}x{layer.height_px} px"
        f"  ({', '.join(layer.compositing_reasons)})"
        for layer in ranked[:_SHOWN_LAYER_COUNT]
    ]
    rest = ranked[_SHOWN_LAYER_COUNT:]
    if rest:
        rest_share = sum(cost(layer) for layer in rest) / budget_bytes
        lines.append(f"  {rest_share:>6.0%}  {_counted(len(rest), 'more layer')}")
    return lines


def render_graphics_report(report: GraphicsReport) -> str:
    in_use = f"{report.in_use_bytes / report.budget_bytes:.0%}"
    if report.verdict is GraphicsVerdict.FITS:
        in_layers = (
            ""
            if report.layers is None
            else f" in {_counted(len(report.layers), 'layer')}"
        )
        return (
            f"Graphics: fits the tile-memory budget, using {in_use} of it{in_layers}."
        )

    ran_out = (
        "The browser ran out of memory for what is on screen "
        f"({_counted(report.out_of_memory_count, 'time')})"
    )
    if report.verdict is GraphicsVerdict.OVER:
        # A page that stopped drawing logs nothing more, and is still out of memory.
        out_of_memory = (
            ran_out
            if report.out_of_memory_count > 0
            else "The browser is out of memory for what is on screen"
        )
        headline = (
            f"Graphics: OVER the tile-memory budget. {out_of_memory}, so parts of the page will blink, "
            "go blank or show stale content."
        )
    elif report.out_of_memory_count > 0:
        headline = f"Graphics: CLOSE to the tile-memory budget, using {in_use} of it. {ran_out}, then recovered."
    else:
        headline = f"Graphics: CLOSE to the tile-memory budget, using {in_use} of it."
    lines = [
        headline,
        f"  Measured in a {VIEWPORT_WIDTH}x{VIEWPORT_HEIGHT} window: the share is what a full window takes "
        "of the smallest budget any screen gets.",
    ]
    if report.layers is None:
        lines.append("  The page drew too slowly for its layers to be read.")
    else:
        is_ranking_by_need = (
            report.verdict is GraphicsVerdict.OVER or report.out_of_memory_count > 0
        )
        lines.append(
            "  Layers, by the share of the budget their visible part needs:"
            if is_ranking_by_need
            else "  Layers, by the share of the budget they hold:"
        )
        lines.extend(
            _layer_lines(report.layers, report.budget_bytes, is_ranking_by_need)
        )
    lines.append(f"  What uses it up and how to lower it: {_GUIDANCE_PATH}")
    return "\n".join(lines)


def _trace(
    browser_cdp: CDPSession,
    page: Page,
    category: str,
    is_dumping_memory: bool,
    is_drawing_frames: bool,
) -> list[dict[str, Any]] | None:
    """One short trace of the whole browser in ``category``, or None when it did not finish in time."""
    completed: dict[str, Any] = {}
    browser_cdp.once("Tracing.tracingComplete", lambda event: completed.update(event))
    trace_config: dict[str, Any] = {"includedCategories": [category]}
    if is_dumping_memory:
        trace_config["memoryDumpConfig"] = {"triggers": []}
    browser_cdp.send(
        "Tracing.start",
        {"traceConfig": trace_config, "transferMode": "ReturnAsStream"},
    )
    if is_drawing_frames:
        page.evaluate(_DRAW_A_FEW_FRAMES)
    if is_dumping_memory:
        browser_cdp.send("Tracing.requestMemoryDump", {"levelOfDetail": "detailed"})
    browser_cdp.send("Tracing.end")
    poll_milliseconds = 50
    for _ in range(int(_TRACE_TIMEOUT_SECONDS * 1000 / poll_milliseconds)):
        if "stream" in completed:
            break
        # The completion event arrives only while Playwright is given the turn.
        page.wait_for_timeout(poll_milliseconds)
    else:
        return None
    chunks: list[bytes] = []
    while True:
        part = browser_cdp.send(
            "IO.read", {"handle": completed["stream"], "size": 4 * _MIB}
        )
        chunks.append(
            base64.b64decode(part["data"])
            if part.get("base64Encoded")
            else part["data"].encode()
        )
        if part.get("eof"):
            break
    browser_cdp.send("IO.close", {"handle": completed["stream"]})
    trace = json.loads(b"".join(chunks))
    return trace["traceEvents"] if isinstance(trace, dict) else trace


class GraphicsMeasurement:
    """A page open in a browser held to the reference budget, to drive and then report on."""

    def __init__(self, page: Page, browser_cdp: CDPSession, browser_log: Path) -> None:
        self.page = page
        self._browser_cdp = browser_cdp
        self._browser_log = browser_log
        self._reported_out_of_memory_lines = 0
        self._is_last_report_over = False

    def _logged_out_of_memory_lines(self) -> int:
        try:
            return self._browser_log.read_text(errors="replace").count(
                _OUT_OF_MEMORY_LOG_TEXT
            )
        except OSError as error:
            raise GraphicsMeasurementError(
                f"the browser's log could not be read: {error}"
            ) from error

    def report(self, run_seconds: float = DEFAULT_RUN_SECONDS) -> GraphicsReport:
        """Let the page run for ``run_seconds``, then say what it takes of the budget in the state it is in.

        A report counts the times the browser ran out of memory since the one before it, so a state is
        not held to what the page did on the way to an earlier one. After a report that was over the
        budget it counts from when it is asked for: that state went on running out of memory until the
        page was driven on.
        """
        if self._is_last_report_over:
            self._reported_out_of_memory_lines = self._logged_out_of_memory_lines()
        self.page.wait_for_timeout(run_seconds * 1000)
        memory_dump = _trace(
            self._browser_cdp,
            self.page,
            "disabled-by-default-memory-infra",
            is_dumping_memory=True,
            is_drawing_frames=False,
        )
        if memory_dump is None:
            raise GraphicsMeasurementError(
                f"the browser did not finish tracing its memory within {_TRACE_TIMEOUT_SECONDS:g} seconds"
            )
        in_use_bytes = _tile_memory_in_use(memory_dump, BUDGET_BYTES)
        if in_use_bytes is None:
            raise GraphicsMeasurementError(
                "the browser reported no tile memory held to the budget"
            )
        frame_trace = _trace(
            self._browser_cdp,
            self.page,
            "disabled-by-default-cc.debug",
            is_dumping_memory=False,
            is_drawing_frames=True,
        )
        frames = None if frame_trace is None else _read_page_frames(frame_trace)
        logged_out_of_memory_lines = self._logged_out_of_memory_lines()
        out_of_memory_count = (
            logged_out_of_memory_lines - self._reported_out_of_memory_lines
        )
        self._reported_out_of_memory_lines = logged_out_of_memory_lines
        verdict = _judge(
            in_use_bytes,
            BUDGET_BYTES,
            out_of_memory_count,
            is_out_of_memory_now=frames is not None and frames.is_out_of_memory,
        )
        self._is_last_report_over = verdict is GraphicsVerdict.OVER
        return GraphicsReport(
            verdict=verdict,
            in_use_bytes=in_use_bytes,
            budget_bytes=BUDGET_BYTES,
            out_of_memory_count=out_of_memory_count,
            layers=None if frames is None else frames.layers,
        )


def _read_available_memory() -> int | None:
    try:
        return read_meminfo()["available"]
    except OSError:
        # No /proc/meminfo: not a workspace, so there is no memory guard to stay clear of.
        return None


@contextmanager
def measuring_graphics(
    url: str,
    timeout_seconds: float = 30.0,
    read_available_memory: Callable[[], int | None] = _read_available_memory,
) -> Generator[GraphicsMeasurement]:
    """Open ``url`` in a browser held to the reference window and budget, for as long as the block runs."""
    available_bytes = read_available_memory()
    if available_bytes is not None and available_bytes < _REQUIRED_AVAILABLE_BYTES:
        raise GraphicsMeasurementError(
            f"{available_bytes // _MIB} MB of memory is free and measuring a page's graphics needs "
            f"{_REQUIRED_AVAILABLE_BYTES // _MIB} MB; the free-workspace-memory skill lists what could be stopped"
        )
    with tempfile.TemporaryDirectory(prefix="graphics_report_") as log_directory:
        browser_log = Path(log_directory) / "browser.log"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=fortress_executable_path(),
                args=[
                    *HEADLESS_LAUNCH_ARGS,
                    "--force-device-scale-factor=1",
                    f"--force-gpu-mem-available-mb={BUDGET_BYTES // _MIB}",
                    "--enable-logging",
                ],
                # Where Chromium writes its log, in Fortress and in Playwright's own headless build alike.
                env={**os.environ, "CHROME_LOG_FILE": str(browser_log)},
                headless=True,
            )
            try:
                page = browser.new_page(
                    viewport={"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
                    device_scale_factor=1,
                )
                page.goto(url, wait_until="load", timeout=timeout_seconds * 1000)
                yield GraphicsMeasurement(
                    page, browser.new_browser_cdp_session(), browser_log
                )
            finally:
                browser.close()

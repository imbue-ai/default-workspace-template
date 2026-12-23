/**
 * Frames (desktop-interface contracts.md section 10): the pure rules over a window's rectangle,
 * mirroring ``shell/desktop_document.py`` constant for constant. Both pass the shared vectors in
 * ``docs/system/blueprint/desktop-interface/geometry_vectors.json``. Nothing here reads the DOM.
 */

import type { Frame, WindowSettings, WindowState } from "../model/records";

// The cascade rule (fixed, in fractions): window ``n`` of a client's desktop steps from the origin, cycling.
export const CASCADE_ORIGIN_X = 0.05;
export const CASCADE_ORIGIN_Y = 0.06;
export const CASCADE_STEP_X = 0.03;
export const CASCADE_STEP_Y = 0.04;
export const CASCADE_WIDTH = 0.6;
export const CASCADE_HEIGHT = 0.7;
export const CASCADE_CYCLE = 6;

/** How far in from the backdrop's edges a window whose app declares a corner to open in (``opens_at``) first shows,
 *  as a fraction of each of the backdrop's dimensions: the onboarding prototype's checklist frame. */
export const OPEN_CORNER_INSET = 0.02;

export const SNAPPED_LEFT_FRAME: Frame = Object.freeze({ x: 0, y: 0, width: 0.5, height: 1 });
export const SNAPPED_RIGHT_FRAME: Frame = Object.freeze({ x: 0.5, y: 0, width: 0.5, height: 1 });
export const MAXIMIZED_FRAME: Frame = Object.freeze({ x: 0, y: 0, width: 1, height: 1 });

/** The whole viewport, the backdrop plus the taskbar's band below it: what a FULLSCREEN window renders at (the
 *  Screen spec, section 12). A frame in fractions of the backdrop is no bigger than the backdrop, so the viewport is
 *  its own value rather than a frame, spelled as the shared vectors spell it. */
export const VIEWPORT_FRAME = "viewport";
export type ViewportFrame = typeof VIEWPORT_FRAME;
/** What a window state renders at: a frame of the backdrop, or the viewport. */
export type StateFrame = Frame | ViewportFrame;

/** The states a drag released at an edge snaps to, each standing for a frame of the backdrop. */
export type SnapZone = "SNAPPED_LEFT" | "SNAPPED_RIGHT" | "MAXIMIZED";

// The rest of the halves and the quarters the size menu offers. Unlike the two side halves and
// the maximized frame, no window STATE stands for these -- a window placed in one is normal at
// that frame, so a drag moves it away as it would any other window.
export const TOP_HALF_FRAME: Frame = Object.freeze({ x: 0, y: 0, width: 1, height: 0.5 });
export const BOTTOM_HALF_FRAME: Frame = Object.freeze({ x: 0, y: 0.5, width: 1, height: 0.5 });
export const TOP_LEFT_QUARTER_FRAME: Frame = Object.freeze({ x: 0, y: 0, width: 0.5, height: 0.5 });
export const TOP_RIGHT_QUARTER_FRAME: Frame = Object.freeze({ x: 0.5, y: 0, width: 0.5, height: 0.5 });
export const BOTTOM_LEFT_QUARTER_FRAME: Frame = Object.freeze({ x: 0, y: 0.5, width: 0.5, height: 0.5 });
export const BOTTOM_RIGHT_QUARTER_FRAME: Frame = Object.freeze({ x: 0.5, y: 0.5, width: 0.5, height: 0.5 });

/** A size in pixels: the backdrop (the viewport less the taskbar), or a page's box. */
export interface PixelSize {
  readonly width: number;
  readonly height: number;
}

/** A rendered rectangle in backdrop pixels. */
export interface PixelRect {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

export interface PixelPoint {
  readonly x: number;
  readonly y: number;
}

/** The theme metrics the fit rule reads. */
export interface FitMetrics {
  readonly windowMinWidth: number;
  readonly windowMinHeight: number;
  readonly titleMinVisible: number;
  readonly titleBarHeight: number;
  /** The taskbar's band below the backdrop, which the viewport adds. */
  readonly taskbarHeight: number;
}

function clampNumber(value: number, low: number, high: number): number {
  return Math.min(Math.max(value, low), high);
}

/** The frame shifted (and, past the square's size, shrunk) so that it lies wholly inside the unit square. */
export function clampFrameIntoUnitSquare(x: number, y: number, width: number, height: number): Frame {
  const clampedWidth = clampNumber(width, 0, 1);
  const clampedHeight = clampNumber(height, 0, 1);
  return {
    x: clampNumber(x, 0, 1 - clampedWidth),
    y: clampNumber(y, 0, 1 - clampedHeight),
    width: clampedWidth,
    height: clampedHeight,
  };
}

/** The frame held to what a placement may keep (``workspace_layout.records.Frame``): no bigger than the unit square,
 *  its top edge inside the square, and no further off either side than its own width. */
export function clampFrameToReachUnitSquare(x: number, y: number, width: number, height: number): Frame {
  const clampedWidth = clampNumber(width, 0, 1);
  const clampedHeight = clampNumber(height, 0, 1);
  return {
    x: clampNumber(x, -clampedWidth, 1),
    y: clampNumber(y, 0, 1),
    width: clampedWidth,
    height: clampedHeight,
  };
}

/** The frame the ``placedCount``-th window a client places on a desktop opens at (zero-based, cycling). */
export function cascadeFrame(placedCount: number): Frame {
  const step = placedCount % CASCADE_CYCLE;
  return clampFrameIntoUnitSquare(
    CASCADE_ORIGIN_X + CASCADE_STEP_X * step,
    CASCADE_ORIGIN_Y + CASCADE_STEP_Y * step,
    CASCADE_WIDTH,
    CASCADE_HEIGHT,
  );
}

export function isOpenFrameDeclared(settings: WindowSettings): boolean {
  return settings.opens_at !== "cascade" || settings.open_width !== null || settings.open_height !== null;
}

/** Where a window of an app with ``settings`` first shows on a client's backdrop, ``placedCount`` windows already
 *  placed there: the cascade frame, at the width and height the app declares in pixels (each at most the
 *  backdrop's), and in the corner it declares, ``OPEN_CORNER_INSET`` of each of the backdrop's dimensions in from
 *  its edges. The cascade frame itself while the backdrop's size is unknown (null), since a size in pixels means
 *  nothing without it. */
export function openFrame(settings: WindowSettings, backdrop: PixelSize | null, placedCount: number): Frame {
  const cascade = cascadeFrame(placedCount);
  if (backdrop === null || !isOpenFrameDeclared(settings)) return cascade;
  const width = settings.open_width === null ? cascade.width : Math.min(settings.open_width / backdrop.width, 1);
  const height = settings.open_height === null ? cascade.height : Math.min(settings.open_height / backdrop.height, 1);
  switch (settings.opens_at) {
    case "cascade":
      return clampFrameIntoUnitSquare(cascade.x, cascade.y, width, height);
    case "bottom_left":
      return clampFrameIntoUnitSquare(OPEN_CORNER_INSET, 1 - height - OPEN_CORNER_INSET, width, height);
  }
}

/** The frame of the backdrop a snap zone stands for. */
export function snapFrame(zone: SnapZone): Frame {
  switch (zone) {
    case "SNAPPED_LEFT":
      return SNAPPED_LEFT_FRAME;
    case "SNAPPED_RIGHT":
      return SNAPPED_RIGHT_FRAME;
    case "MAXIMIZED":
      return MAXIMIZED_FRAME;
  }
}

/** The frame a window renders at: its own when normal, the fixed half or whole of the backdrop when snapped or
 *  maximized, and the whole viewport when fullscreen. */
export function frameForState(placementFrame: Frame, state: WindowState): StateFrame {
  switch (state) {
    case "NORMAL":
      return placementFrame;
    case "SNAPPED_LEFT":
    case "SNAPPED_RIGHT":
    case "MAXIMIZED":
      return snapFrame(state);
    case "FULLSCREEN":
      return VIEWPORT_FRAME;
  }
}

/** The part of the backdrop a rendered frame covers: a fullscreen window covers all of it (and the taskbar too,
 *  which the backdrop's fractions cannot say); what a rule over backdrop frames reads a window as. */
export function backdropFrameOf(stateFrame: StateFrame): Frame {
  return stateFrame === VIEWPORT_FRAME ? MAXIMIZED_FRAME : stateFrame;
}

/** The viewport in backdrop pixels: the backdrop from its top-left corner, plus the taskbar's band below it. */
export function viewportRect(backdrop: PixelSize, taskbarHeight: number): PixelRect {
  return { x: 0, y: 0, width: backdrop.width, height: backdrop.height + taskbarHeight };
}

/** The rectangle nudged into the backdrop: horizontally at least the minimum visible title width stays
 *  inside, on either side; vertically the whole title bar stays inside, and the top edge is never above
 *  the backdrop's. */
function clampRectIntoBackdrop(
  rect: PixelRect,
  backdrop: PixelSize,
  metrics: Pick<FitMetrics, "titleMinVisible" | "titleBarHeight">,
): PixelRect {
  const visible = Math.min(metrics.titleMinVisible, rect.width);
  const x = Math.min(Math.max(rect.x, visible - rect.width), backdrop.width - visible);
  const y = Math.max(Math.min(rect.y, backdrop.height - metrics.titleBarHeight), 0);
  return { x, y, width: rect.width, height: rect.height };
}

/** The fit rule (render only): fractions to pixels, the minimum size enforced, the title bar nudged into view. */
export function fitFrameToBackdrop(frame: Frame, backdrop: PixelSize, metrics: FitMetrics): PixelRect {
  const scaled: PixelRect = {
    x: frame.x * backdrop.width,
    y: frame.y * backdrop.height,
    width: Math.max(frame.width * backdrop.width, metrics.windowMinWidth),
    height: Math.max(frame.height * backdrop.height, metrics.windowMinHeight),
  };
  return clampRectIntoBackdrop(scaled, backdrop, metrics);
}

/** The rectangle a rendered frame takes: the fit rule for a frame, the viewport as it is for the viewport. */
export function fitStateFrame(stateFrame: StateFrame, backdrop: PixelSize, metrics: FitMetrics): PixelRect {
  if (stateFrame === VIEWPORT_FRAME) return viewportRect(backdrop, metrics.taskbarHeight);
  return fitFrameToBackdrop(stateFrame, backdrop, metrics);
}

/** The content fit (render only): ``rect``, a frame as the fit rule renders it, made ``height`` tall, at least the
 *  minimum window height and at most the backdrop's, its bottom edge kept, then nudged into the backdrop as the fit
 *  rule nudges any window. Browser only: what a window renders at whose page says how tall its content is. */
export function contentFittedRect(
  rect: PixelRect,
  height: number,
  backdrop: PixelSize,
  metrics: Pick<FitMetrics, "windowMinHeight" | "titleMinVisible" | "titleBarHeight">,
): PixelRect {
  const fittedHeight = clampNumber(height, metrics.windowMinHeight, backdrop.height);
  return clampRectIntoBackdrop(
    { ...rect, y: rect.y + rect.height - fittedHeight, height: fittedHeight },
    backdrop,
    metrics,
  );
}

/** The state a drag released at the pointer snaps to, or null outside every zone; the top edge wins a corner. */
export function snapZoneForRelease(pointer: PixelPoint, backdrop: PixelSize, threshold: number): SnapZone | null {
  if (pointer.y <= threshold) return "MAXIMIZED";
  if (pointer.x <= threshold) return "SNAPPED_LEFT";
  if (pointer.x >= backdrop.width - threshold) return "SNAPPED_RIGHT";
  return null;
}

/** The un-snap rule: the kept frame's size, hung so the pointer (in fractions of the backdrop) sits at
 *  ``grabFraction`` across the title bar and ``grabOffsetY`` below the window's top, then clamped. */
export function unsnapFrame(keptFrame: Frame, pointer: PixelPoint, grabFraction: number, grabOffsetY: number): Frame {
  return clampFrameIntoUnitSquare(
    pointer.x - grabFraction * keptFrame.width,
    pointer.y - grabOffsetY,
    keptFrame.width,
    keptFrame.height,
  );
}

/** A pixel rectangle over the backdrop as a frame in fractions, held only to what a placement may keep: a rectangle
 *  a move or a resize left hanging off the backdrop is kept where it was drawn. */
export function frameFromPixels(rect: PixelRect, backdrop: PixelSize): Frame {
  if (backdrop.width <= 0 || backdrop.height <= 0) return clampFrameIntoUnitSquare(0, 0, 1, 1);
  return clampFrameToReachUnitSquare(
    rect.x / backdrop.width,
    rect.y / backdrop.height,
    rect.width / backdrop.width,
    rect.height / backdrop.height,
  );
}

/** A frame in fractions of the whole viewport, as the embedding chrome measures a drop back onto the desktop,
 *  as a frame in fractions of the backdrop, which sits at ``backdrop`` within the viewport. */
export function frameFromViewportFractions(frame: Frame, viewport: PixelSize, backdrop: PixelRect): Frame {
  return frameFromPixels(
    {
      x: frame.x * viewport.width - backdrop.x,
      y: frame.y * viewport.height - backdrop.y,
      width: frame.width * viewport.width,
      height: frame.height * viewport.height,
    },
    backdrop,
  );
}

/** The frame's rectangle in backdrop pixels, with no fit applied. */
export function frameToPixels(frame: Frame, backdrop: PixelSize): PixelRect {
  return {
    x: frame.x * backdrop.width,
    y: frame.y * backdrop.height,
    width: frame.width * backdrop.width,
    height: frame.height * backdrop.height,
  };
}

export type ResizeEdge = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";

export const RESIZE_EDGES: readonly ResizeEdge[] = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];

/** Whether a string names one of the eight resize edges. */
export function isResizeEdge(value: string): value is ResizeEdge {
  return (RESIZE_EDGES as readonly string[]).includes(value);
}

/**
 * The rectangle a resize by ``edge`` reaches: the grabbed edges follow the pointer's delta and the others stay. A
 * grabbed edge stops where the window would be smaller than the minimum size or bigger than the backdrop, and where
 * the fit rule would move the window: the top edge at the backdrop's top and a title bar's height above its bottom,
 * a side edge where less than the minimum visible title width would be left inside.
 */
export function resizedRect(
  start: PixelRect,
  edge: ResizeEdge,
  delta: PixelPoint,
  backdrop: PixelSize,
  metrics: Pick<FitMetrics, "windowMinWidth" | "windowMinHeight" | "titleMinVisible" | "titleBarHeight">,
): PixelRect {
  const maxWidth = Math.max(backdrop.width, metrics.windowMinWidth, start.width);
  const maxHeight = Math.max(backdrop.height, metrics.windowMinHeight, start.height);
  // The fit rule keeps the minimum visible title width inside the backdrop, so a side edge stops that far in from
  // the backdrop's edge the window hangs off. A window narrower than that width lies wholly inside, so there its
  // side edges stop at the backdrop's own.
  const titleEdgeLeft = metrics.titleMinVisible;
  const titleEdgeRight = backdrop.width - metrics.titleMinVisible;
  let left = start.x;
  let right = start.x + start.width;
  let top = start.y;
  let bottom = start.y + start.height;
  if (edge.includes("e")) {
    right = clampNumber(
      right + delta.x,
      Math.max(left + metrics.windowMinWidth, left < 0 ? titleEdgeLeft : -Infinity),
      Math.min(left + maxWidth, left > titleEdgeRight ? backdrop.width : Infinity),
    );
  }
  if (edge.includes("w")) {
    left = clampNumber(
      left + delta.x,
      Math.max(right - maxWidth, right < titleEdgeLeft ? 0 : -Infinity),
      Math.min(right - metrics.windowMinWidth, right > backdrop.width ? titleEdgeRight : Infinity),
    );
  }
  if (edge.includes("s")) {
    bottom = clampNumber(bottom + delta.y, top + metrics.windowMinHeight, top + maxHeight);
  }
  if (edge.includes("n")) {
    top = clampNumber(
      top + delta.y,
      Math.max(bottom - maxHeight, 0),
      Math.min(bottom - metrics.windowMinHeight, backdrop.height - metrics.titleBarHeight),
    );
  }
  return { x: left, y: top, width: right - left, height: bottom - top };
}

/** The rectangle a move by ``delta`` reaches, clamped so at least ``titleMinVisible`` of the title bar
 *  stays inside horizontally and the top edge stays inside the backdrop. */
export function movedRect(
  start: PixelRect,
  delta: PixelPoint,
  backdrop: PixelSize,
  metrics: Pick<FitMetrics, "titleMinVisible" | "titleBarHeight">,
): PixelRect {
  return clampRectIntoBackdrop({ ...start, x: start.x + delta.x, y: start.y + delta.y }, backdrop, metrics);
}

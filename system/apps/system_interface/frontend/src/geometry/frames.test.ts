import { describe, expect, it } from "vitest";
import {
  contentFittedRect,
  fitFrameToBackdrop,
  frameForState,
  frameFromPixels,
  frameFromViewportFractions,
  frameToPixels,
  isResizeEdge,
  movedRect,
  resizedRect,
  type FitMetrics,
  type PixelRect,
} from "./frames";

const BACKDROP = { width: 1000, height: 800 };
const MINIMUM = { windowMinWidth: 320, windowMinHeight: 240 };
const MOVE_METRICS = { titleMinVisible: 120, titleBarHeight: 36 };
const FIT_METRICS = { ...MINIMUM, ...MOVE_METRICS, taskbarHeight: 48 };

/** The rectangle the fit rule draws a stored rectangle at, which a move or a resize must not differ from. */
function fitted(rect: PixelRect, metrics: FitMetrics = FIT_METRICS): PixelRect {
  return fitFrameToBackdrop(frameFromPixels(rect, BACKDROP), BACKDROP, metrics);
}

describe("frameForState", () => {
  it("answers the placement's own frame only when normal", () => {
    const own = { x: 0.1, y: 0.2, width: 0.3, height: 0.4 };
    expect(frameForState(own, "NORMAL")).toBe(own);
    expect(frameForState(own, "SNAPPED_LEFT")).toEqual({ x: 0, y: 0, width: 0.5, height: 1 });
    expect(frameForState(own, "SNAPPED_RIGHT")).toEqual({ x: 0.5, y: 0, width: 0.5, height: 1 });
    expect(frameForState(own, "MAXIMIZED")).toEqual({ x: 0, y: 0, width: 1, height: 1 });
  });
});

describe("pixels and fractions", () => {
  it("round-trip through the backdrop", () => {
    const frame = { x: 0.1, y: 0.25, width: 0.5, height: 0.5 };
    const rect = frameToPixels(frame, BACKDROP);
    expect(rect).toEqual({ x: 100, y: 200, width: 500, height: 400 });
    expect(frameFromPixels(rect, BACKDROP)).toEqual(frame);
  });

  it("keep a rectangle that hangs off a side or the bottom of the backdrop where it is", () => {
    expect(frameFromPixels({ x: -280, y: 100, width: 400, height: 300 }, BACKDROP)).toEqual({
      x: -0.28,
      y: 0.125,
      width: 0.4,
      height: 0.375,
    });
    expect(frameFromPixels({ x: 880, y: 764, width: 400, height: 300 }, BACKDROP)).toEqual({
      x: 0.88,
      y: 0.955,
      width: 0.4,
      height: 0.375,
    });
  });

  it("hold a rectangle's top edge inside the backdrop, its size to the backdrop's, and itself within reach", () => {
    expect(frameFromPixels({ x: 900, y: -50, width: 400, height: 400 }, BACKDROP).y).toBe(0);
    expect(frameFromPixels({ x: 100, y: 900, width: 400, height: 400 }, BACKDROP).y).toBe(1);
    expect(frameFromPixels({ x: -100, y: 0, width: 1400, height: 1000 }, BACKDROP)).toEqual({
      x: -0.1,
      y: 0,
      width: 1,
      height: 1,
    });
    expect(frameFromPixels({ x: -900, y: 0, width: 400, height: 400 }, BACKDROP).x).toBe(-0.4);
    expect(frameFromPixels({ x: 1500, y: 0, width: 400, height: 400 }, BACKDROP).x).toBe(1);
  });

  it("map a drop the chrome measured against the whole viewport onto the backdrop, keeping its pixel size", () => {
    // The chrome's surface is this page's viewport; the taskbar takes the bottom 48px of it.
    const viewport = { width: 1512, height: 852 };
    const backdrop = { x: 0, y: 0, width: 1512, height: 804 };
    const dropped = { x: 100, y: 120, width: 984, height: 356 };
    const frame = frameFromViewportFractions(
      {
        x: dropped.x / viewport.width,
        y: dropped.y / viewport.height,
        width: dropped.width / viewport.width,
        height: dropped.height / viewport.height,
      },
      viewport,
      backdrop,
    );
    const landed = frameToPixels(frame, backdrop);
    expect(landed.x).toBeCloseTo(dropped.x);
    expect(landed.y).toBeCloseTo(dropped.y);
    expect(landed.width).toBeCloseTo(dropped.width);
    expect(landed.height).toBeCloseTo(dropped.height);
  });

  it("offset a drop by where the backdrop sits in the viewport, and clamp one that overhangs it", () => {
    const viewport = { width: 1000, height: 900 };
    const backdrop = { x: 0, y: 100, width: 1000, height: 800 };
    expect(frameFromViewportFractions({ x: 0.1, y: 0.5, width: 0.5, height: 0.4 }, viewport, backdrop)).toEqual({
      x: 0.1,
      y: 0.4375,
      width: 0.5,
      height: 0.45,
    });
    expect(frameFromViewportFractions({ x: 0, y: 0, width: 0.5, height: 0.5 }, viewport, backdrop).y).toBe(0);
  });

  it("fills the square when the backdrop has no size yet", () => {
    expect(frameFromPixels({ x: 1, y: 1, width: 1, height: 1 }, { width: 0, height: 0 })).toEqual({
      x: 0,
      y: 0,
      width: 1,
      height: 1,
    });
  });
});

describe("resizedRect", () => {
  const start = { x: 100, y: 100, width: 400, height: 300 };
  const metrics = { ...MINIMUM, ...MOVE_METRICS };

  it("moves only the grabbed edges", () => {
    expect(resizedRect(start, "e", { x: 50, y: 999 }, BACKDROP, metrics)).toEqual({
      x: 100,
      y: 100,
      width: 450,
      height: 300,
    });
    expect(resizedRect(start, "s", { x: 999, y: 20 }, BACKDROP, metrics)).toEqual({
      x: 100,
      y: 100,
      width: 400,
      height: 320,
    });
    expect(resizedRect(start, "nw", { x: -10, y: -20 }, BACKDROP, metrics)).toEqual({
      x: 90,
      y: 80,
      width: 410,
      height: 320,
    });
    expect(resizedRect(start, "se", { x: 10, y: 20 }, BACKDROP, metrics)).toEqual({
      x: 100,
      y: 100,
      width: 410,
      height: 320,
    });
  });

  it("holds the minimum size from the anchored edge", () => {
    expect(resizedRect(start, "w", { x: 300, y: 0 }, BACKDROP, metrics)).toEqual({
      x: 180,
      y: 100,
      width: 320,
      height: 300,
    });
    expect(resizedRect(start, "n", { x: 0, y: 300 }, BACKDROP, metrics)).toEqual({
      x: 100,
      y: 160,
      width: 400,
      height: 240,
    });
  });

  it("lets an edge pass the backdrop's sides and bottom, and stays where the fit rule draws it", () => {
    const pastRight = resizedRect(start, "e", { x: 700, y: 0 }, BACKDROP, metrics);
    expect(pastRight).toEqual({ x: 100, y: 100, width: 1000, height: 300 });
    expect(fitted(pastRight)).toEqual(pastRight);
    const pastLeft = resizedRect(start, "w", { x: -300, y: 0 }, BACKDROP, metrics);
    expect(pastLeft).toEqual({ x: -200, y: 100, width: 700, height: 300 });
    expect(fitted(pastLeft)).toEqual(pastLeft);
    const pastBottom = resizedRect(start, "s", { x: 0, y: 600 }, BACKDROP, metrics);
    expect(pastBottom).toEqual({ x: 100, y: 100, width: 400, height: 800 });
    expect(fitted(pastBottom)).toEqual(pastBottom);
  });

  it("stops an edge at the backdrop's size, and the top edge at the backdrop's top", () => {
    expect(resizedRect(start, "e", { x: 5000, y: 0 }, BACKDROP, metrics).width).toBe(1000);
    expect(resizedRect(start, "w", { x: -5000, y: 0 }, BACKDROP, metrics)).toMatchObject({ x: -500, width: 1000 });
    expect(resizedRect(start, "s", { x: 0, y: 5000 }, BACKDROP, metrics).height).toBe(800);
    expect(resizedRect(start, "n", { x: 0, y: -500 }, BACKDROP, metrics)).toEqual({
      x: 100,
      y: 0,
      width: 400,
      height: 400,
    });
  });

  it("stops the top edge of a window whose bottom hangs off the backdrop a title bar's height above the bottom", () => {
    const hanging = { x: 100, y: 500, width: 400, height: 600 };
    const lowered = resizedRect(hanging, "n", { x: 0, y: 900 }, BACKDROP, metrics);
    expect(lowered).toEqual({ x: 100, y: 764, width: 400, height: 336 });
    expect(fitted(lowered)).toEqual(lowered);
  });

  it("stops a side edge of a window hanging off the other side where the minimum visible title would be lost", () => {
    const offLeft = { x: -280, y: 100, width: 400, height: 300 };
    const narrowed = resizedRect(offLeft, "e", { x: -500, y: 0 }, BACKDROP, metrics);
    expect(narrowed).toEqual({ x: -280, y: 100, width: 400, height: 300 });
    expect(fitted(narrowed)).toEqual(narrowed);
    const offRight = { x: 800, y: 100, width: 500, height: 300 };
    const pushed = resizedRect(offRight, "w", { x: 500, y: 0 }, BACKDROP, metrics);
    expect(pushed).toEqual({ x: 880, y: 100, width: 420, height: 300 });
    expect(fitted(pushed)).toEqual(pushed);
  });

  it("stops a side edge of a window narrower than the minimum visible title at the backdrop's own edge", () => {
    const narrow = { ...FIT_METRICS, windowMinWidth: 80 };
    const nearRight = { x: 890, y: 100, width: 90, height: 300 };
    const widenedRight = resizedRect(nearRight, "e", { x: 500, y: 0 }, BACKDROP, narrow);
    expect(widenedRight).toEqual({ x: 890, y: 100, width: 110, height: 300 });
    expect(fitted(widenedRight, narrow)).toEqual(widenedRight);
    const nearLeft = { x: 10, y: 100, width: 90, height: 300 };
    const widenedLeft = resizedRect(nearLeft, "w", { x: -500, y: 0 }, BACKDROP, narrow);
    expect(widenedLeft).toEqual({ x: 0, y: 100, width: 100, height: 300 });
    expect(fitted(widenedLeft, narrow)).toEqual(widenedLeft);
  });

  it("knows the eight edges and nothing else", () => {
    expect(isResizeEdge("ne")).toBe(true);
    expect(isResizeEdge("up")).toBe(false);
  });
});

describe("contentFittedRect", () => {
  const rect = { x: 100, y: 100, width: 400, height: 300 };
  const metrics = { ...MINIMUM, ...MOVE_METRICS };

  it("takes the height with the bottom edge kept, the left edge and the width left alone", () => {
    expect(contentFittedRect(rect, 260, BACKDROP, metrics)).toEqual({ x: 100, y: 140, width: 400, height: 260 });
    expect(contentFittedRect(rect, 340, BACKDROP, metrics)).toEqual({ x: 100, y: 60, width: 400, height: 340 });
  });

  it("holds the minimum window height, and the backdrop's height with the top edge at the backdrop's", () => {
    expect(contentFittedRect(rect, 100, BACKDROP, metrics)).toEqual({ x: 100, y: 160, width: 400, height: 240 });
    expect(contentFittedRect(rect, 5000, BACKDROP, metrics)).toEqual({ x: 100, y: 0, width: 400, height: 800 });
  });

  it("keeps the title bar inside the backdrop when the rendered bottom edge lies below it", () => {
    const overhanging = { x: 100, y: 760, width: 400, height: 300 };
    expect(contentFittedRect(overhanging, 250, BACKDROP, metrics)).toEqual({
      x: 100,
      y: 764,
      width: 400,
      height: 250,
    });
  });
});

describe("movedRect", () => {
  const start = { x: 100, y: 100, width: 400, height: 300 };

  it("reaches rectangles that are stored and drawn where the move left them", () => {
    for (const delta of [
      { x: -900, y: -500 },
      { x: 2000, y: 2000 },
      { x: -250, y: 450 },
    ]) {
      const moved = movedRect(start, delta, BACKDROP, MOVE_METRICS);
      const drawn = fitted(moved);
      expect(drawn.x).toBeCloseTo(moved.x, 6);
      expect(drawn.y).toBeCloseTo(moved.y, 6);
      expect(drawn.width).toBeCloseTo(moved.width, 6);
      expect(drawn.height).toBeCloseTo(moved.height, 6);
    }
  });

  it("follows the pointer", () => {
    expect(movedRect(start, { x: 30, y: -40 }, BACKDROP, MOVE_METRICS)).toEqual({
      x: 130,
      y: 60,
      width: 400,
      height: 300,
    });
  });

  it("keeps the minimum visible title inside on either side and never above the top", () => {
    expect(movedRect(start, { x: -900, y: -500 }, BACKDROP, MOVE_METRICS)).toEqual({
      x: -280,
      y: 0,
      width: 400,
      height: 300,
    });
    expect(movedRect(start, { x: 2000, y: 2000 }, BACKDROP, MOVE_METRICS)).toEqual({
      x: 880,
      y: 764,
      width: 400,
      height: 300,
    });
  });
});

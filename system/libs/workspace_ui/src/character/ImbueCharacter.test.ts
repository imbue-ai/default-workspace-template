// @vitest-environment jsdom
import "../testing/dom";
import { drawnBody, drawnShadow, paintCount } from "../testing/canvas";
import { mountView, unmountViews } from "../testing/mount";
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BODY_REACH, type Reach, readInk, SHADOW_REACH } from "./characterView";
import { IMBUE_CHARACTER_DESIGN_ID, ImbueCharacter, type ImbueCharacterAttrs } from "./ImbueCharacter";

/** A media query whose answer a test sets. */
function stubQuery(matches: boolean): {
  matches: boolean;
  listeners: Set<() => void>;
  addEventListener: (type: string, listener: () => void) => void;
  removeEventListener: (type: string, listener: () => void) => void;
} {
  const listeners = new Set<() => void>();
  return {
    matches,
    listeners,
    addEventListener: (_type, listener) => {
      listeners.add(listener);
    },
    removeEventListener: (_type, listener) => {
      listeners.delete(listener);
    },
  };
}

/** jsdom has no matching media, and the component asks about reduced motion
 *  at mount; each test says which answer it wants. What this returns changes
 *  the answer later, as the user changing the setting would. Every other query
 *  (the screen's pixel density) is its own, and never changes. */
function setReducedMotion(isReduced: boolean): (isNowReduced: boolean) => void {
  const query = stubQuery(isReduced);
  vi.stubGlobal(
    "matchMedia",
    vi.fn((media: string) => (media.includes("prefers-reduced-motion") ? query : stubQuery(false))),
  );
  return (isNowReduced) => {
    query.matches = isNowReduced;
    for (const listener of [...query.listeners]) listener();
  };
}

/** jsdom lays nothing out, so its ResizeObserver never reports; this one reports the width a test lays the character
 *  out at, as the browser's would. Stub it before mounting. */
function layOutAt(): (width: number) => void {
  const watched: { observer: ResizeObserver; callback: ResizeObserverCallback; targets: Element[] }[] = [];
  class ReportingResizeObserver {
    private readonly targets: Element[] = [];
    constructor(callback: ResizeObserverCallback) {
      watched.push({ observer: this as unknown as ResizeObserver, callback, targets: this.targets });
    }
    observe(target: Element): void {
      this.targets.push(target);
    }
    unobserve(): void {}
    disconnect(): void {
      this.targets.length = 0;
    }
  }
  vi.stubGlobal("ResizeObserver", ReportingResizeObserver);
  return (width) => {
    for (const { observer, callback, targets } of watched) {
      if (targets.length === 0) continue;
      const entries = targets.map((target) => ({ target, contentRect: { width, height: width } }));
      callback(entries as unknown as ResizeObserverEntry[], observer);
    }
  };
}

/** The backing store, in device pixels, a canvas covering `reach` needs at `pxPerRadius`. */
function backingFor(reach: Reach, pxPerRadius: number): { width: number; height: number } {
  return {
    width: Math.ceil((reach.right - reach.left) * pxPerRadius),
    height: Math.ceil((reach.bottom - reach.top) * pxPerRadius),
  };
}

function backingOf(canvas: Element | null): { width: number; height: number } {
  const { width, height } = canvas as HTMLCanvasElement;
  return { width, height };
}

/** Let the rAF loop run: the polyfill schedules on timers, and the rig reads a
 *  real clock, so both have to move. */
async function runFrames(count: number): Promise<void> {
  for (let i = 0; i < count; i++) {
    await vi.advanceTimersByTimeAsync(16);
  }
}

function render(overrides: Partial<ImbueCharacterAttrs> = {}): HTMLElement {
  return mountView(() => m(ImbueCharacter, { size: 120, mood: "idle", ...overrides }));
}

function bodyPath(root: HTMLElement): string {
  return drawnBody(root)?.d ?? "";
}

/** The box that takes a press: the element itself, since the canvases over it take none. */
function boxOf(root: HTMLElement): HTMLElement {
  return root.querySelector('[data-part="avatar"]') as HTMLElement;
}

/** The highest the body got off its resting spot over `count` frames, in the rig's units. */
async function highestOver(root: HTMLElement, count: number): Promise<number> {
  let highest = 0;
  for (let i = 0; i < count; i++) {
    await runFrames(1);
    highest = Math.max(highest, -(drawnBody(root)?.y ?? 0));
  }
  return highest;
}

beforeEach(() => {
  setReducedMotion(false);
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  unmountViews();
});

describe("the character", () => {
  it("draws a body", async () => {
    const root = render();
    await runFrames(2);
    expect(bodyPath(root).length).toBeGreaterThan(0);
  });

  it("keeps moving while it sits there", async () => {
    const root = render();
    await runFrames(2);
    const first = bodyPath(root);
    await runFrames(40);
    expect(bodyPath(root)).not.toEqual(first);
  });

  it("answers a press", async () => {
    const root = render();
    await runFrames(2);
    const untouched = bodyPath(root);
    boxOf(root).dispatchEvent(new window.PointerEvent("pointerdown", { pointerId: 1, bubbles: true }));
    await runFrames(3);
    expect(bodyPath(root)).not.toEqual(untouched);
  });

  it("casts a shadow unless told not to", async () => {
    const root = render();
    await runFrames(2);
    expect(root.querySelector("[data-character-shadow]")).not.toBeNull();
    unmountViews();

    const flat = render({ shadow: false });
    await runFrames(2);
    expect(flat.querySelector("[data-character-shadow]")).toBeNull();
  });

  it("sizes a shadow that comes after it was laid out", async () => {
    const reportWidth = layOutAt();
    let shadow = false;
    const root = mountView(() => m(ImbueCharacter, { size: 100, mood: "idle", shadow }));
    reportWidth(100);
    shadow = true;
    m.redraw.sync();
    await runFrames(2);
    // 100 CSS px across two radii, at one device pixel to a CSS pixel.
    expect(backingOf(root.querySelector("[data-character-shadow]"))).toEqual(backingFor(SHADOW_REACH, 50));
  });

  it("stops animating when it goes away", async () => {
    const root = render();
    await runFrames(2);
    const body = root.querySelector("[data-character-body]") as HTMLCanvasElement;
    const holder = document.createElement("div");
    unmountViews();
    holder.append(body);
    const parked = paintCount(holder);
    await runFrames(20);
    expect(paintCount(holder)).toEqual(parked);
  });

  it("holds its last frame while it is out of sight, and moves on once it is back", async () => {
    let isShown = true;
    const root = mountView(() => m(ImbueCharacter, { size: 120, mood: "idle", isShown }));
    await runFrames(2);
    isShown = false;
    m.redraw.sync();
    const held = paintCount(root);
    const heldPath = bodyPath(root);
    await runFrames(40);
    expect(paintCount(root)).toEqual(held);
    expect(bodyPath(root)).toEqual(heldPath);

    isShown = true;
    m.redraw.sync();
    await runFrames(40);
    expect(paintCount(root)).toBeGreaterThan(held + 20);
    expect(bodyPath(root)).not.toEqual(heldPath);
  });
});

describe("its canvases", () => {
  function canvasesOf(root: HTMLElement): { body: Element | null; shadow: Element | null } {
    return {
      body: root.querySelector("[data-character-body]"),
      shadow: root.querySelector("[data-character-shadow]"),
    };
  }

  it("carry the pixels its laid-out box needs on this screen, and more for a magnification", () => {
    const reportWidth = layOutAt();
    vi.stubGlobal("devicePixelRatio", 2);
    let magnification = 1;
    const root = mountView(() => m(ImbueCharacter, { size: 100, mood: "idle", magnification }));
    reportWidth(100);
    // 100 CSS px across two radii, at two device pixels to one.
    const { body, shadow } = canvasesOf(root);
    expect(backingOf(body)).toEqual(backingFor(BODY_REACH, 100));
    expect(backingOf(shadow)).toEqual(backingFor(SHADOW_REACH, 100));

    magnification = 1.5;
    m.redraw.sync();
    expect(backingOf(body)).toEqual(backingFor(BODY_REACH, 150));
    expect(backingOf(shadow)).toEqual(backingFor(SHADOW_REACH, 150));
  });

  it("refit when the screen's pixel density changes, and watch for the next change", () => {
    const reportWidth = layOutAt();
    const queries = new Map<string, ReturnType<typeof stubQuery>>();
    vi.stubGlobal(
      "matchMedia",
      vi.fn((media: string) => {
        const query = stubQuery(false);
        queries.set(media, query);
        return query;
      }),
    );
    vi.stubGlobal("devicePixelRatio", 1);
    const root = render({ size: 100 });
    reportWidth(100);
    const { body } = canvasesOf(root);
    expect(backingOf(body)).toEqual(backingFor(BODY_REACH, 50));

    // The window moved to a denser screen: the query for the old density stops matching.
    vi.stubGlobal("devicePixelRatio", 2);
    const was = queries.get("(resolution: 1dppx)");
    for (const listener of [...(was?.listeners ?? [])]) listener();
    expect(backingOf(body)).toEqual(backingFor(BODY_REACH, 100));
    expect(was?.listeners.size).toBe(0);
    expect(queries.get("(resolution: 2dppx)")?.listeners.size).toBe(1);
  });
});

describe("wearing the theme", () => {
  it("is the avatar part, drawn in the theme's avatar colours unless told a colour", () => {
    const themed = render();
    const box = boxOf(themed);
    expect(box.getAttribute("data-avatar-kind")).toBe("character");
    expect(box.getAttribute("role")).toBe("img");
    expect(box.getAttribute("aria-label")).toBe("imbue character");
    expect((themed.querySelector("[data-character-body]") as HTMLElement).style.color).toContain(
      "var(--desk-avatar-color",
    );
    expect((themed.querySelector("[data-character-shadow]") as HTMLElement).style.color).toContain(
      "var(--desk-avatar-shadow-color",
    );
    unmountViews();

    const told = render({ color: "#123456" });
    expect((told.querySelector("[data-character-body]") as HTMLElement).style.color).toBe("rgb(18, 52, 86)");
  });

  it("paints in the ink the page resolves, and again when the page's ink changes", async () => {
    const root = render();
    await runFrames(2);
    const body = root.querySelector("[data-character-body]") as HTMLCanvasElement;
    const shadow = root.querySelector("[data-character-shadow]") as HTMLCanvasElement;
    // jsdom resolves no custom property, so the page's resolved ink is set on the canvases directly, as a theme's
    // stylesheet arriving would leave it, and the transition's end is what reports it.
    body.style.color = "rgb(1, 2, 3)";
    shadow.style.color = "rgb(4, 5, 6)";
    body.dispatchEvent(new window.Event("transitionend"));
    expect(drawnBody(root)?.fill).toBe("rgb(1, 2, 3)");
    expect(drawnShadow(root)?.ink).toBe("rgb(4, 5, 6)");
    // The loop paints with it from then on, not with what it read at mount.
    await runFrames(3);
    expect(drawnBody(root)?.fill).toBe("rgb(1, 2, 3)");
  });

  it("paints in the page's ink once it is back from not being rendered, when no transition said it changed", async () => {
    const reportWidth = layOutAt();
    const root = render({ size: 100 });
    reportWidth(100);
    await runFrames(2);
    reportWidth(0);
    // A theme changed while nothing was rendered starts no transition.
    (root.querySelector("[data-character-body]") as HTMLElement).style.color = "rgb(7, 8, 9)";
    reportWidth(100);
    expect(drawnBody(root)?.fill).toBe("rgb(7, 8, 9)");
  });

  it("takes the hard edge a one-bit theme asks for, as the browser reports it", () => {
    const root = render();
    const canvases = {
      body: root.querySelector("[data-character-body]") as HTMLCanvasElement,
      shadow: root.querySelector("[data-character-shadow]") as HTMLCanvasElement,
    };
    // jsdom computes no `shape-rendering`; a browser serializes the theme's `crispEdges` in lowercase.
    const computed = (shapeRendering: string) => () => ({
      color: "rgb(0, 0, 0)",
      getPropertyValue: (name: string) => (name === "shape-rendering" ? shapeRendering : ""),
    });
    vi.stubGlobal("getComputedStyle", computed("crispedges"));
    expect(readInk(canvases).isCrisp).toBe(true);
    vi.stubGlobal("getComputedStyle", computed("auto"));
    expect(readInk(canvases).isCrisp).toBe(false);
  });
});

describe("the user arriving", () => {
  /** The lean the frame's transform is holding, in degrees. */
  function leanOf(root: HTMLElement): number {
    return drawnBody(root)?.tiltDeg ?? 0;
  }

  it("draws the character up, and slouches it back when the user leaves", async () => {
    let isAttending = false;
    const root = mountView(() => m(ImbueCharacter, { size: 120, mood: "idle", isAttending }));
    await runFrames(30);
    const slouched = leanOf(root);
    expect(slouched).toBeGreaterThan(0);

    isAttending = true;
    m.redraw.sync();
    await runFrames(60);
    const drawnUp = leanOf(root);
    expect(drawnUp).toBeLessThan(slouched);

    isAttending = false;
    m.redraw.sync();
    await runFrames(60);
    expect(leanOf(root)).toBeGreaterThan(drawnUp);
  });
});

describe("being chosen", () => {
  it("jumps as it appears when it has just been chosen", async () => {
    const root = render({ isArriving: true });
    expect(await highestOver(root, 45)).toBeGreaterThan(40);
  });

  it("stays on the floor when it appears any other way", async () => {
    // A page load, or its entry drawn somewhere else: only the float moves it.
    const root = render();
    expect(await highestOver(root, 45)).toBeLessThan(5);
  });

  it("does not jump when motion is reduced", async () => {
    setReducedMotion(true);
    const root = render({ isArriving: true });
    expect(await highestOver(root, 45)).toBeLessThan(5);
  });
});

describe("being told to move", () => {
  /** The least height the body's outline had over `count` frames, in the rig's units. */
  async function flattestOver(root: HTMLElement, count: number): Promise<number> {
    let flattest = Infinity;
    for (let i = 0; i < count; i++) {
      await runFrames(1);
      const ys = (bodyPath(root).match(/-?[\d.]+/g) ?? []).map(Number).filter((_, index) => index % 2 === 1);
      flattest = Math.min(flattest, Math.max(...ys) - Math.min(...ys));
    }
    return flattest;
  }

  function counted(counts: { jumpCount: number; landingCount: number }): HTMLElement {
    return mountView(() => m(ImbueCharacter, { size: 120, mood: "idle", ...counts }));
  }

  /** Mount it while motion is reduced, raise `raised` of its counts there, then let it move again. */
  function raisedWhileStill(raised: { jumpCount?: number; landingCount?: number }): HTMLElement {
    const changeReducedMotion = setReducedMotion(true);
    const counts = { jumpCount: 0, landingCount: 0 };
    const root = counted(counts);
    Object.assign(counts, raised);
    m.redraw.sync();
    changeReducedMotion(false);
    return root;
  }

  it("does not jump for the count it mounts with", async () => {
    const root = counted({ jumpCount: 3, landingCount: 2 });
    m.redraw.sync();
    expect(await highestOver(root, 45)).toBeLessThan(5);
  });

  it("does not land for the count it mounts with", async () => {
    // A landing squashes the body from its first frames, so the outline at rest is read off a character mounted
    // with no counts, over the same frames.
    const resting = await flattestOver(counted({ jumpCount: 0, landingCount: 0 }), 30);
    unmountViews();
    const root = counted({ jumpCount: 3, landingCount: 2 });
    m.redraw.sync();
    expect(await flattestOver(root, 30)).toBeGreaterThan(resting * 0.95);
  });

  it("jumps each time the jump count goes up", async () => {
    const counts = { jumpCount: 0, landingCount: 0 };
    const root = counted(counts);
    await runFrames(5);
    counts.jumpCount = 1;
    m.redraw.sync();
    expect(await highestOver(root, 45)).toBeGreaterThan(40);
    await runFrames(120);
    counts.jumpCount = 2;
    m.redraw.sync();
    expect(await highestOver(root, 45)).toBeGreaterThan(40);
  });

  it("squashes on the floor, without a hop, when the landing count goes up", async () => {
    const counts = { jumpCount: 0, landingCount: 0 };
    const root = counted(counts);
    const resting = await flattestOver(root, 5);
    counts.landingCount = 1;
    m.redraw.sync();
    expect(await flattestOver(root, 30)).toBeLessThan(resting * 0.92);
    expect(await highestOver(root, 45)).toBeLessThan(5);
  });

  it("does not jump once motion is allowed again for a jump asked for while it was reduced", async () => {
    expect(await highestOver(raisedWhileStill({ jumpCount: 1 }), 45)).toBeLessThan(5);
  });

  it("does not land once motion is allowed again for a landing asked for while it was reduced", async () => {
    const unasked = await flattestOver(raisedWhileStill({}), 30);
    unmountViews();
    expect(await flattestOver(raisedWhileStill({ landingCount: 1 }), 30)).toBeGreaterThan(unasked * 0.95);
  });
});

describe("a mouse resting on it", () => {
  /** Where the body is drawn, in the rig's units. */
  function placeOf(root: HTMLElement): { x: number; y: number } {
    const body = drawnBody(root);
    return { x: body?.x ?? 0, y: body?.y ?? 0 };
  }

  /** Mount it at 100px square, so a pixel is two of the rig's units. */
  function sized(): { root: HTMLElement; box: HTMLElement } {
    const root = render({ size: 100 });
    const box = boxOf(root);
    box.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 100 }) as DOMRect;
    return { root, box };
  }

  function pointer(box: HTMLElement, type: string, pointerType: string, x: number, y: number): void {
    box.dispatchEvent(new window.PointerEvent(type, { pointerId: 1, pointerType, clientX: x, clientY: y }));
  }

  it("nudges the body away from it, and lets go when it leaves", async () => {
    const { root, box } = sized();
    await runFrames(2);
    const rest = placeOf(root).x;
    // In from the right edge: the body moves left by about 2px, 4 units.
    pointer(box, "pointerenter", "mouse", 100, 50);
    await runFrames(60);
    expect(placeOf(root).x - rest).toBeLessThan(-3);
    expect(placeOf(root).x - rest).toBeGreaterThan(-5);

    pointer(box, "pointerleave", "mouse", 100, 50);
    await runFrames(60);
    expect(Math.abs(placeOf(root).x - rest)).toBeLessThan(0.5);
  });

  it("holds where the mouse came in, however it moves across", async () => {
    const { root, box } = sized();
    await runFrames(2);
    pointer(box, "pointerenter", "mouse", 100, 50);
    await runFrames(60);
    const held = placeOf(root);
    // Across to the left edge: still shied leftward from the right, where it came in.
    pointer(box, "pointermove", "mouse", 50, 50);
    pointer(box, "pointermove", "mouse", 0, 50);
    await runFrames(60);
    expect(placeOf(root).x).toBeCloseTo(held.x, 0);
  });

  it("is a mouse's alone: a finger does not hover", async () => {
    const { root, box } = sized();
    await runFrames(2);
    const rest = placeOf(root).x;
    pointer(box, "pointerenter", "touch", 100, 50);
    await runFrames(60);
    expect(Math.abs(placeOf(root).x - rest)).toBeLessThan(0.5);
  });
});

describe("reduced motion", () => {
  it("draws the character but holds it still", async () => {
    setReducedMotion(true);
    const root = render();
    await runFrames(2);
    const held = bodyPath(root);
    expect(held.length).toBeGreaterThan(0);
    await runFrames(40);
    expect(bodyPath(root)).toEqual(held);
  });

  it("does not answer a press", async () => {
    setReducedMotion(true);
    const root = render();
    await runFrames(2);
    const held = bodyPath(root);
    boxOf(root).dispatchEvent(new window.PointerEvent("pointerdown", { pointerId: 1, bubbles: true }));
    await runFrames(5);
    expect(bodyPath(root)).toEqual(held);
  });
});

describe("the design id", () => {
  it("is the one the avatar catalog lists", () => {
    // The shell's `LIVE_DESIGN_ID`; the two are matched by value, not by import.
    expect(IMBUE_CHARACTER_DESIGN_ID).toEqual("imbue-character");
  });
});

import { PHONE_MEDIA_QUERY } from "@imbue/workspace-ui/src/device_queries";
import { readFileSync } from "fs";
import { describe, expect, it, vi } from "vitest";
import { themeMetricsRecord } from "../testing/records";
import type { MediaQueryLike, ViewportSize, ViewportWatch } from "./metrics";
import {
  PHONE_ATTRIBUTE,
  TOUCH_ATTRIBUTE,
  ThemeMetricsError,
  applyRenderModes,
  currentRenderModes,
  followRenderModes,
  isHeightOnlyShrink,
  parsePixelLength,
  readThemeMetrics,
} from "./metrics";

const THEME_CSS = readFileSync(new URL("./default.css", import.meta.url).pathname, "utf-8");
/** The design system's tokens, which the theme file's defaults are written in. */
const SYSTEM_TOKENS_CSS = readFileSync(
  new URL("../../../../../libs/workspace_ui/src/tokens.css", import.meta.url).pathname,
  "utf-8",
);

/** A declaration's value in ``css``, or null. */
function declared(css: string, token: string): string | null {
  const match = new RegExp(`${token}:\\s*([^;]+);`).exec(css);
  return match === null ? null : match[1].trim();
}

/** A value with a reference to a system token (``var(--control-md)``) read through to the token's own value. */
function resolved(value: string): string {
  const reference = /^var\((--[a-z0-9-]+)\)$/.exec(value);
  if (reference === null) return value;
  const token = declared(SYSTEM_TOKENS_CSS, reference[1]);
  if (token === null) throw new Error(`no system token ${reference[1]}`);
  return resolved(token);
}

/** The value a token has in the `:root` block of the theme file, read through to a system token's value. */
function rootToken(token: string): string {
  const root = THEME_CSS.slice(THEME_CSS.indexOf(":root {"), THEME_CSS.indexOf("[data-touch]"));
  const value = declared(root, token);
  if (value === null) throw new Error(`no ${token} on :root`);
  return resolved(value);
}

/** The value a token has under the touch attribute, read through to a system token's value. */
function touchToken(token: string): string {
  const value = declared(THEME_CSS.slice(THEME_CSS.indexOf("[data-touch]")), token);
  if (value === null) throw new Error(`no ${token} under [data-touch]`);
  return resolved(value);
}

/** A computed style over a token table. */
function styleOf(tokens: Record<string, string>): { getPropertyValue: (name: string) => string } {
  return { getPropertyValue: (name: string) => tokens[name] ?? "" };
}

const CONTRACT_TOKENS: Record<string, string> = {
  "--desk-title-bar-height": "36px",
  "--desk-window-radius": "12px",
  "--desk-taskbar-height": "48px",
  "--desk-cell-width": "96px",
  "--desk-cell-height": "112px",
  "--desk-grid-inset": "16px",
  "--desk-window-min-width": "320px",
  "--desk-window-min-height": "240px",
  "--desk-title-min-visible": "120px",
  "--desk-snap-threshold": "16px",
  "--desk-unsnap-distance": "12px",
  "--desk-drag-threshold": "4px",
  "--desk-touch-target": "32px",
  "--desk-floating-entry-size": "56px",
  "--desk-floating-entry-inset-x": "16px",
  "--desk-floating-entry-inset-y": "12px",
  "--desk-overview-gap": "28px",
  "--desk-overview-tile-title": "28px",
  "--desk-overview-thumbnail-width": "200px",
};

/** The theme file's own defaults: the contract's metrics (the title bar at the system's control height, 36). */
const DEFAULT_TOKENS: Record<string, string> = CONTRACT_TOKENS;

describe("the theme file", () => {
  it("declares the contract's default metrics on :root", () => {
    for (const [token, value] of Object.entries(DEFAULT_TOKENS)) expect(rootToken(token), token).toBe(value);
    expect(rootToken("--desk-default-wallpaper")).toBe(
      'var(--workspace-wallpaper-image, url("/_static/desktop_wallpaper.svg"))',
    );
  });

  it("redeclares the touch values under their attribute", () => {
    expect(touchToken("--desk-title-bar-height")).toBe("44px");
    expect(touchToken("--desk-taskbar-height")).toBe("56px");
    expect(touchToken("--desk-drag-threshold")).toBe("8px");
    expect(touchToken("--desk-touch-target")).toBe("44px");
  });
});

describe("readThemeMetrics", () => {
  it("reads every metric off the computed tokens", () => {
    expect(readThemeMetrics(styleOf(CONTRACT_TOKENS))).toEqual(themeMetricsRecord());
  });

  it("refuses a missing or non-pixel token", () => {
    expect(() => readThemeMetrics(styleOf({ ...CONTRACT_TOKENS, "--desk-cell-width": "" }))).toThrow(
      ThemeMetricsError,
    );
    expect(() => parsePixelLength("--x", "2rem")).toThrow(ThemeMetricsError);
    expect(parsePixelLength("--x", " 12.5px ")).toBe(12.5);
  });
});

/** A media query a test flips by hand. */
function fakeQuery(
  matches: boolean,
): Omit<MediaQueryLike, "matches"> & { matches: boolean; flip: (matches: boolean) => void } {
  const listeners = new Set<() => void>();
  const query = {
    matches,
    addEventListener: (_type: "change", listener: () => void) => void listeners.add(listener),
    removeEventListener: (_type: "change", listener: () => void) => void listeners.delete(listener),
    flip: (next: boolean) => {
      query.matches = next;
      for (const listener of listeners) listener();
    },
  };
  return query;
}

/**
 * A page a test resizes by hand, the way a browser does: the new size first, then the resize, then the media
 * queries the size changed.
 */
function fakeViewport(size: ViewportSize): ViewportWatch & {
  resize: (next: ViewportSize, ...flips: [ReturnType<typeof fakeQuery>, boolean][]) => void;
  listenerCount: () => number;
} {
  const listeners = new Set<() => void>();
  let current = size;
  return {
    read: () => current,
    onResize: (listener) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    resize: (next, ...flips) => {
      current = next;
      for (const [query, matches] of flips) query.matches = matches;
      for (const listener of listeners) listener();
      for (const [query, matches] of flips) query.flip(matches);
    },
    listenerCount: () => listeners.size,
  };
}

/** A root element stub: the attributes stamped on it, and a style whose tokens follow them. */
function fakeRoot(): { element: HTMLElement; style: () => { getPropertyValue: (name: string) => string } } {
  const attributes = new Map<string, string>();
  const element = {
    setAttribute: (name: string, value: string) => void attributes.set(name, value),
    removeAttribute: (name: string) => void attributes.delete(name),
    hasAttribute: (name: string) => attributes.has(name),
  } as unknown as HTMLElement;
  return {
    element,
    style: () =>
      styleOf({
        ...CONTRACT_TOKENS,
        "--desk-taskbar-height": attributes.has(TOUCH_ATTRIBUTE) ? "56px" : "48px",
        "--desk-touch-target": attributes.has(TOUCH_ATTRIBUTE) ? "44px" : "32px",
      }),
  };
}

describe("followRenderModes", () => {
  it("stamps the attributes and re-reads the metrics on every change", () => {
    const phone = fakeQuery(false);
    const touch = fakeQuery(false);
    const root = fakeRoot();
    const onChange = vi.fn();
    const stop = followRenderModes(
      root.element,
      (query) => (query === PHONE_MEDIA_QUERY ? phone : touch),
      root.style,
      onChange,
    );
    expect(root.element.hasAttribute(PHONE_ATTRIBUTE)).toBe(false);
    expect(root.element.hasAttribute(TOUCH_ATTRIBUTE)).toBe(false);
    expect(onChange).toHaveBeenLastCalledWith(
      { isPhone: false, isTouch: false },
      expect.objectContaining({ taskbarHeight: 48, touchTarget: 32 }),
    );

    phone.flip(true);
    expect(root.element.hasAttribute(PHONE_ATTRIBUTE)).toBe(true);
    expect(onChange).toHaveBeenLastCalledWith({ isPhone: true, isTouch: false }, expect.any(Object));

    touch.flip(true);
    expect(root.element.hasAttribute(TOUCH_ATTRIBUTE)).toBe(true);
    expect(onChange).toHaveBeenLastCalledWith(
      { isPhone: true, isTouch: true },
      expect.objectContaining({ taskbarHeight: 56, touchTarget: 44 }),
    );

    stop();
    phone.flip(false);
    expect(onChange).toHaveBeenCalledTimes(3);
  });

  /** Follow a fake page that starts at ``size``, on a touchscreen unless ``isTouch`` is false. */
  function followPage(size: ViewportSize, isTouch = true) {
    const phone = fakeQuery(false);
    const touch = fakeQuery(isTouch);
    const root = fakeRoot();
    const onChange = vi.fn();
    const viewport = fakeViewport(size);
    const stop = followRenderModes(
      root.element,
      (query) => (query === PHONE_MEDIA_QUERY ? phone : touch),
      root.style,
      onChange,
      viewport,
    );
    const isPhone = (): boolean => root.element.hasAttribute(PHONE_ATTRIBUTE);
    return { phone, touch, onChange, viewport, stop, isPhone };
  }

  it("keeps the desktop when a touchscreen's soft keyboard shortens a desktop-sized page", () => {
    // An unfolded foldable in desktop-site mode: just under the phone's long side wide, and the keyboard takes the
    // page under the phone's short side tall, so the phone query matches for exactly as long as the keyboard is up.
    const page = followPage({ width: 980, height: 816 });
    expect(page.onChange).toHaveBeenCalledTimes(1);

    page.viewport.resize({ width: 980, height: 440 }, [page.phone, true]);
    expect(page.isPhone()).toBe(false);
    // The keyboard's suggestion strip coming and going moves the height again, under and over the keyboard's.
    page.viewport.resize({ width: 980, height: 400 });
    page.viewport.resize({ width: 980, height: 470 });
    expect(page.isPhone()).toBe(false);

    page.viewport.resize({ width: 980, height: 816 }, [page.phone, false]);
    expect(page.isPhone()).toBe(false);
    expect(page.onChange).toHaveBeenCalledTimes(1);
  });

  it("keeps the desktop for a keyboard that opens in steps", () => {
    const page = followPage({ width: 980, height: 816 });
    page.viewport.resize({ width: 980, height: 640 });
    page.viewport.resize({ width: 980, height: 440 }, [page.phone, true]);
    expect(page.isPhone()).toBe(false);
    expect(page.onChange).toHaveBeenCalledTimes(1);
  });

  it("measures the keyboard from the page's size after a turn that stayed desktop-sized", () => {
    // A foldable turned while desktop-sized: no query changes, but the width does, and the keyboard that follows
    // shrinks the new size, not the one the page loaded at.
    const page = followPage({ width: 884, height: 1000 });
    page.viewport.resize({ width: 1000, height: 830 });
    page.viewport.resize({ width: 1000, height: 420 }, [page.phone, true]);
    expect(page.isPhone()).toBe(false);
    expect(page.onChange).toHaveBeenCalledTimes(1);
  });

  it("becomes the phone when the page turns phone-sized, keyboard up or not", () => {
    const page = followPage({ width: 980, height: 816 });
    page.viewport.resize({ width: 980, height: 440 }, [page.phone, true]);
    expect(page.isPhone()).toBe(false);

    // Turned with the keyboard up: the query keeps matching, so only the resize can tell.
    page.viewport.resize({ width: 440, height: 900 });
    expect(page.isPhone()).toBe(true);
    expect(page.onChange).toHaveBeenLastCalledWith({ isPhone: true, isTouch: true }, expect.any(Object));

    const turned = followPage({ width: 980, height: 816 });
    turned.viewport.resize({ width: 816, height: 440 }, [turned.phone, true]);
    expect(turned.isPhone()).toBe(true);
  });

  it("still makes a phone of a mouse-driven window shrunk to phone height", () => {
    const page = followPage({ width: 980, height: 816 }, false);
    page.viewport.resize({ width: 980, height: 440 }, [page.phone, true]);
    expect(page.isPhone()).toBe(true);
    expect(page.onChange).toHaveBeenLastCalledWith({ isPhone: true, isTouch: false }, expect.any(Object));
  });

  it("a page that loads phone-sized is the phone, and leaves it when it grows", () => {
    const phone = fakeQuery(true);
    const root = fakeRoot();
    const viewport = fakeViewport({ width: 980, height: 440 });
    followRenderModes(
      root.element,
      (query) => (query === PHONE_MEDIA_QUERY ? phone : fakeQuery(true)),
      root.style,
      vi.fn(),
      viewport,
    );
    expect(root.element.hasAttribute(PHONE_ATTRIBUTE)).toBe(true);
    viewport.resize({ width: 980, height: 816 }, [phone, false]);
    expect(root.element.hasAttribute(PHONE_ATTRIBUTE)).toBe(false);
  });

  it("stops following resizes when told to", () => {
    const page = followPage({ width: 980, height: 816 });
    expect(page.viewport.listenerCount()).toBe(1);
    page.stop();
    expect(page.viewport.listenerCount()).toBe(0);
  });

  it("isHeightOnlyShrink is a shorter page at the same width, give or take a rounded pixel", () => {
    expect(isHeightOnlyShrink({ width: 980, height: 816 }, { width: 980, height: 440 })).toBe(true);
    expect(isHeightOnlyShrink({ width: 980, height: 816 }, { width: 981, height: 440 })).toBe(true);
    expect(isHeightOnlyShrink({ width: 980, height: 816 }, { width: 816, height: 440 })).toBe(false);
    expect(isHeightOnlyShrink({ width: 980, height: 440 }, { width: 980, height: 816 })).toBe(false);
  });

  it("applyRenderModes removes what no longer matches", () => {
    const root = fakeRoot();
    applyRenderModes(root.element, { isPhone: true, isTouch: true });
    applyRenderModes(root.element, { isPhone: false, isTouch: false });
    expect(root.element.hasAttribute(PHONE_ATTRIBUTE)).toBe(false);
    expect(root.element.hasAttribute(TOUCH_ATTRIBUTE)).toBe(false);
  });

  it("currentRenderModes reads back what applyRenderModes stamped", () => {
    const root = fakeRoot();
    applyRenderModes(root.element, { isPhone: true, isTouch: false });
    expect(currentRenderModes(root.element)).toEqual({ isPhone: true, isTouch: false });
    applyRenderModes(root.element, { isPhone: false, isTouch: true });
    expect(currentRenderModes(root.element)).toEqual({ isPhone: false, isTouch: true });
  });
});

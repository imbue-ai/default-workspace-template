import { PHONE_MEDIA_QUERY } from "@imbue/workspace-ui/src/device_queries";
import { readFileSync } from "fs";
import { describe, expect, it, vi } from "vitest";
import { themeMetricsRecord } from "../testing/records";
import type { MediaQueryLike } from "./metrics";
import {
  PHONE_ATTRIBUTE,
  TOUCH_ATTRIBUTE,
  ThemeMetricsError,
  applyRenderModes,
  currentRenderModes,
  followRenderModes,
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
  "--desk-compact-window-min-width": "200px",
  "--desk-compact-window-min-height": "120px",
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
function fakeQuery(matches: boolean): MediaQueryLike & { flip: (matches: boolean) => void } {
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

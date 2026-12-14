/**
 * The theme's metrics as behaviour reads them (desktop-interface plan section 6.6): every pixel
 * value the geometry and the gestures need is a token in ``theme/default.css`` (a workspace theme may
 * redeclare one), read from the root element's computed style once at boot and again whenever the
 * render mode or the desktop's theme changes, and
 * handed on as one frozen record. No metric is a literal in TypeScript (``test_project_ratchets``
 * holds that for the views and the reducers); the phone breakpoint is the one exception in the
 * other direction, a media query shared with the other apps (workspace-ui ``device_queries``) that
 * sets ``data-phone``.
 */

import { PHONE_MEDIA_QUERY, TOUCH_MEDIA_QUERY } from "@imbue/workspace-ui/src/device_queries";

export const PHONE_ATTRIBUTE = "data-phone";
export const TOUCH_ATTRIBUTE = "data-touch";

export interface ThemeMetrics {
  readonly titleBarHeight: number;
  readonly windowRadius: number;
  readonly taskbarHeight: number;
  readonly cellWidth: number;
  readonly cellHeight: number;
  readonly gridInset: number;
  readonly windowMinWidth: number;
  readonly windowMinHeight: number;
  /** The smaller minimum size of a window under the compact title bar. */
  readonly compactWindowMinWidth: number;
  readonly compactWindowMinHeight: number;
  readonly titleMinVisible: number;
  readonly snapThreshold: number;
  readonly unsnapDistance: number;
  readonly dragThreshold: number;
  readonly touchTarget: number;
  readonly floatingEntrySize: number;
  readonly floatingEntryInsetX: number;
  readonly floatingEntryInsetY: number;
  /** The overview (the multiplayer spec, section 8.2): the gap between its tiles, the strip a tile's title takes
   *  above the page, and the widest a desktop thumbnail is drawn. */
  readonly overviewGap: number;
  readonly overviewTileTitle: number;
  readonly overviewThumbnailWidth: number;
}

const TOKEN_BY_METRIC: Readonly<Record<keyof ThemeMetrics, string>> = {
  titleBarHeight: "--desk-title-bar-height",
  windowRadius: "--desk-window-radius",
  taskbarHeight: "--desk-taskbar-height",
  cellWidth: "--desk-cell-width",
  cellHeight: "--desk-cell-height",
  gridInset: "--desk-grid-inset",
  windowMinWidth: "--desk-window-min-width",
  windowMinHeight: "--desk-window-min-height",
  compactWindowMinWidth: "--desk-compact-window-min-width",
  compactWindowMinHeight: "--desk-compact-window-min-height",
  titleMinVisible: "--desk-title-min-visible",
  snapThreshold: "--desk-snap-threshold",
  unsnapDistance: "--desk-unsnap-distance",
  dragThreshold: "--desk-drag-threshold",
  touchTarget: "--desk-touch-target",
  floatingEntrySize: "--desk-floating-entry-size",
  floatingEntryInsetX: "--desk-floating-entry-inset-x",
  floatingEntryInsetY: "--desk-floating-entry-inset-y",
  overviewGap: "--desk-overview-gap",
  overviewTileTitle: "--desk-overview-tile-title",
  overviewThumbnailWidth: "--desk-overview-thumbnail-width",
};

/** Raised when a token the metrics need is missing from the computed style or is not a pixel length. */
export class ThemeMetricsError extends Error {}

/** The pixels a token's value names (``"36px"`` reads as 36). */
export function parsePixelLength(token: string, value: string): number {
  const match = /^\s*(-?\d+(?:\.\d+)?)px\s*$/.exec(value);
  if (match === null) {
    throw new ThemeMetricsError(`the theme token ${token} is not a pixel length: ${JSON.stringify(value)}`);
  }
  return Number.parseFloat(match[1]);
}

/** Read every metric off a computed style (the root element's), as one frozen record. */
export function readThemeMetrics(style: Pick<CSSStyleDeclaration, "getPropertyValue">): ThemeMetrics {
  const metrics: Partial<Record<keyof ThemeMetrics, number>> = {};
  for (const [metric, token] of Object.entries(TOKEN_BY_METRIC) as [keyof ThemeMetrics, string][]) {
    metrics[metric] = parsePixelLength(token, style.getPropertyValue(token));
  }
  return Object.freeze(metrics as Required<typeof metrics>) as ThemeMetrics;
}

/** The two render policies, as ``followRenderModes`` last decided them from the media queries. */
export interface RenderModes {
  /** The phone layout (a bar, a home grid, and one window at a time) instead of the desktop. */
  readonly isPhone: boolean;
  readonly isTouch: boolean;
}

/** The subset of ``MediaQueryList`` the render modes read, so a test can stand one in. */
export interface MediaQueryLike {
  readonly matches: boolean;
  addEventListener(type: "change", listener: () => void): void;
  removeEventListener(type: "change", listener: () => void): void;
}

export type MatchMedia = (query: string) => MediaQueryLike;

/** The render modes the root element carries now (as ``applyRenderModes`` last stamped them). */
export function currentRenderModes(root: Element): RenderModes {
  return { isPhone: root.hasAttribute(PHONE_ATTRIBUTE), isTouch: root.hasAttribute(TOUCH_ATTRIBUTE) };
}

/** Stamp the render modes onto the root element, which every style keys off. */
export function applyRenderModes(root: Element, modes: RenderModes): void {
  if (modes.isPhone) root.setAttribute(PHONE_ATTRIBUTE, "");
  else root.removeAttribute(PHONE_ATTRIBUTE);
  if (modes.isTouch) root.setAttribute(TOUCH_ATTRIBUTE, "");
  else root.removeAttribute(TOUCH_ATTRIBUTE);
}

/** The page's size as the media queries measure it, so a change in one dimension alone can be told from a turn. */
export interface ViewportSize {
  readonly width: number;
  readonly height: number;
}

/** The page's size, and its resizes: what tells a soft keyboard from a phone. */
export interface ViewportWatch {
  read(): ViewportSize;
  /** Call ``listener`` after every resize of the page; answers a function that stops. */
  onResize(listener: () => void): () => void;
}

/** Widths this close are the same width: the browser rounds the page's size to whole pixels. */
const SAME_WIDTH_TOLERANCE_PX = 2;

/**
 * Whether going from ``before`` to ``after`` is a soft keyboard taking the bottom of the page: the page got
 * shorter at the same width. A turn swaps both dimensions, a split screen or a resized window changes the width;
 * only a keyboard (or a browser bar) moves the height alone.
 */
export function isHeightOnlyShrink(before: ViewportSize, after: ViewportSize): boolean {
  return Math.abs(after.width - before.width) < SAME_WIDTH_TOLERANCE_PX && after.height < before.height;
}

/** The page's size as the window reports it: what ``followRenderModes`` watches on a real page. */
export const windowViewport: ViewportWatch = {
  read: () => ({ width: window.innerWidth, height: window.innerHeight }),
  onResize: (listener) => {
    window.addEventListener("resize", listener);
    return () => window.removeEventListener("resize", listener);
  },
};

/**
 * Follow the two media queries for the life of the page: the root element carries
 * ``data-phone`` and ``data-touch`` while each matches, and ``onChange`` is told the modes and
 * the metrics re-read under them after every change (and once, on subscribe). Answers a function
 * that stops following.
 *
 * One change is not followed: on a touchscreen, a desktop-sized page that the phone query starts matching
 * because it got shorter at the same width is a page whose soft keyboard came up (a browser that resizes the
 * layout viewport for it, such as Samsung Internet or Chrome's desktop-site mode on an unfolded foldable,
 * reports a page under ``PHONE_MAX_SHORT_SIDE_PX`` tall), not a phone. Switching to the phone layout there
 * would unmount every app page, which drops the focus that raised the keyboard, which closes it and switches
 * the layout straight back: nothing can be typed. The desktop stays, and the query no longer matching once
 * the keyboard is gone changes nothing either. A mouse-driven window that is shrunk to phone size still becomes one.
 * The shrink is measured from the page's size the last time the phone query did not match, kept up to date on
 * every resize (a turn of a foldable that stays desktop-sized moves it), and a resize while the keyboard is up
 * is judged again (a turn to a phone-sized page becomes the phone). Telling the two apart takes ``viewport``
 * (``windowViewport`` on a page); without one, every change of the queries is followed.
 */
export function followRenderModes(
  root: HTMLElement,
  matchMedia: MatchMedia,
  readStyle: (element: HTMLElement) => Pick<CSSStyleDeclaration, "getPropertyValue">,
  onChange: (modes: RenderModes, metrics: ThemeMetrics) => void,
  viewport?: ViewportWatch,
): () => void {
  const phone = matchMedia(PHONE_MEDIA_QUERY);
  const touch = matchMedia(TOUCH_MEDIA_QUERY);
  let applied: RenderModes | null = null;
  /** The page's size the last time the phone query did not match: what a keyboard's shrink is measured from. */
  let desktopSize: ViewportSize | null = null;
  const apply = (): void => {
    const size = viewport === undefined ? null : viewport.read();
    const isTouch = touch.matches;
    const isKeyboard =
      phone.matches &&
      isTouch &&
      applied !== null &&
      !applied.isPhone &&
      size !== null &&
      desktopSize !== null &&
      isHeightOnlyShrink(desktopSize, size);
    if (!phone.matches) desktopSize = size;
    const modes: RenderModes = { isPhone: phone.matches && !isKeyboard, isTouch };
    if (applied !== null && applied.isPhone === modes.isPhone && applied.isTouch === modes.isTouch) return;
    applyRenderModes(root, modes);
    applied = modes;
    onChange(modes, readThemeMetrics(readStyle(root)));
  };
  phone.addEventListener("change", apply);
  touch.addEventListener("change", apply);
  const stopResize = viewport === undefined ? null : viewport.onResize(apply);
  apply();
  return () => {
    phone.removeEventListener("change", apply);
    touch.removeEventListener("change", apply);
    stopResize?.();
  };
}

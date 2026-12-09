/**
 * A page's side of workspace themes (docs/system/blueprint/workspace-themes/, section 5.3).
 *
 * A theme is never compiled into a page: the page wears one by loading its bundle,
 * `/_static/themes/<id>/theme.css`, from its own origin, as the last stylesheet in `<head>`, so the theme's
 * unlayered rules beat every utility and, at equal specificity, the page's own rules. `standard` has no bundle:
 * a page with none loaded wears the standard look its own build carries.
 *
 * The page remembers the last theme in its origin's local storage, and `themeBoot()` (the Vite plugin in
 * `themeBoot.ts`) wears it before the first paint, so a page opens in its theme rather than flashing the
 * standard look first; the shell's `shell:theme` message then says which theme to wear.
 *
 * The workspace colour (docs/system/blueprint/design-system-rollout/) rides along: a theme that takes it (the standard
 * one does) wears the colour keys `/_static/workspace_color.css` sets, linked before the theme's bundle so the theme's
 * own declarations still win. The shell says in `shell:theme` which revision of the keys to wear, or "" when the theme
 * takes none, and the page remembers it like the theme.
 */

import {
  STANDARD_THEME_ID,
  THEME_ATTRIBUTE,
  THEME_ID_PATTERN,
  THEME_LINK_ATTRIBUTE,
  THEME_REVISION_ATTRIBUTE,
  THEME_STATIC_PREFIX,
  THEME_STORAGE_KEY,
  WORKSPACE_COLOR_ATTRIBUTE,
  WORKSPACE_COLOR_LINK_ATTRIBUTE,
  WORKSPACE_COLOR_STORAGE_KEY,
  WORKSPACE_COLOR_URL,
} from "./themeBoot";

export {
  WORKSPACE_COLOR_ATTRIBUTE,
  WORKSPACE_COLOR_LINK_ATTRIBUTE,
  WORKSPACE_COLOR_URL,
  STANDARD_THEME_ID,
  THEME_ATTRIBUTE,
  THEME_LINK_ATTRIBUTE,
  THEME_REVISION_ATTRIBUTE,
  THEME_STATIC_PREFIX,
  THEME_STORAGE_KEY,
};

export interface ThemeRef {
  readonly id: string;
  readonly revision: string;
}

export const STANDARD_THEME: ThemeRef = { id: STANDARD_THEME_ID, revision: "" };

let current: ThemeRef = STANDARD_THEME;
/** Whether the current theme is remembered for the origin's next load, rather than only shown (a preview). */
let isCurrentRemembered = true;
/** Whether the theme the boot script wore has been taken as the current one yet. */
let hasAdoptedBootedTheme = false;
const listeners = new Set<ThemeListener>();

/** The theme stylesheet still loading, put on by the last call that changed the theme. */
interface PendingThemeLink {
  readonly link: HTMLLinkElement;
  /** Settles once the page shows the theme, or once a later change replaces it. */
  readonly shown: Promise<void>;
  /** Drop the link before it has loaded, settling `shown`: a later change replaced it. */
  readonly supersede: () => void;
}
let pending: PendingThemeLink | null = null;

/** Hears the theme the page wears, and whether it is remembered (false while it is only shown, as a preview). */
export type ThemeListener = (theme: ThemeRef, isRemembered: boolean) => void;

export function isThemeRef(value: unknown): value is ThemeRef {
  if (typeof value !== "object" || value === null) return false;
  const { id, revision } = value as { id?: unknown; revision?: unknown };
  return typeof id === "string" && THEME_ID_PATTERN.test(id) && typeof revision === "string";
}

/** The URL of a theme's bundle on this page's origin; none for the standard look. */
export function themeBundleUrl(theme: ThemeRef): string | null {
  if (theme.id === STANDARD_THEME_ID) return null;
  const query = theme.revision === "" ? "" : `?v=${encodeURIComponent(theme.revision)}`;
  return `${THEME_STATIC_PREFIX}${encodeURIComponent(theme.id)}/theme.css${query}`;
}

/** The theme the page wears now (what the boot script put on, until the page wears another). */
export function currentTheme(): ThemeRef {
  adoptBootedThemeOnce(document);
  return current;
}

/** Whether the theme the page wears now is remembered for the origin's next load, rather than only shown. */
export function isCurrentThemeRemembered(): boolean {
  return isCurrentRemembered;
}

function readRemembered(): ThemeRef | null {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === null) return null;
    const parsed: unknown = JSON.parse(stored);
    return isThemeRef(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function remember(theme: ThemeRef): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify(theme));
  } catch {
    // Storage refused (a private window, a sandboxed frame): the page still wears the theme, and only the next
    // load starts in the standard look until the shell says otherwise.
  }
}

function themeLinks(doc: Document): HTMLLinkElement[] {
  return Array.from(doc.head.querySelectorAll<HTMLLinkElement>(`link[${THEME_LINK_ATTRIBUTE}]`));
}

function adoptBootedThemeOnce(doc: Document): void {
  if (hasAdoptedBootedTheme) return;
  hasAdoptedBootedTheme = true;
  adoptBootedTheme(doc);
}

/** The theme the page started in: what the boot script put on `<html>`, or the standard look. The boot script's
 *  stylesheet may still be loading (a script-inserted stylesheet holds back no module script), so it is tracked
 *  like one this client put on: wearing the same theme waits for it. */
function adoptBootedTheme(doc: Document): void {
  const id = doc.documentElement.getAttribute(THEME_ATTRIBUTE);
  const revision = doc.documentElement.getAttribute(THEME_REVISION_ATTRIBUTE) ?? "";
  const booted = { id: id ?? STANDARD_THEME_ID, revision };
  current = isThemeRef(booted) ? booted : STANDARD_THEME;
  const loading = themeLinks(doc).find((link) => link.sheet === null);
  if (loading !== undefined) void trackThemeLink(loading, []);
}

/**
 * Make `link` the theme stylesheet still loading: once it loads, the `replaced` stylesheets go; if it fails, it goes
 * itself, leaving the standard look. The returned promise settles then, or once a later change supersedes it.
 */
function trackThemeLink(link: HTMLLinkElement, replaced: readonly HTMLLinkElement[]): Promise<void> {
  let isSettled = false;
  let resolveShown: () => void = () => undefined;
  const shown = new Promise<void>((resolve) => {
    resolveShown = resolve;
  });
  const settle = (isLoaded: boolean): void => {
    if (isSettled) return;
    isSettled = true;
    if (pending?.link === link) pending = null;
    for (const old of replaced) old.remove();
    if (!isLoaded) link.remove();
    resolveShown();
  };
  link.addEventListener("load", () => settle(true), { once: true });
  link.addEventListener("error", () => settle(false), { once: true });
  pending = {
    link,
    shown,
    supersede: () => {
      // Settled here, so the removed link's late error (some browsers fire one) cannot drop the stylesheets the
      // page wears meanwhile.
      if (isSettled) return;
      isSettled = true;
      link.remove();
      resolveShown();
    },
  };
  return shown;
}

export interface WearThemeOptions {
  /** Hold the page's first frame until the stylesheet has loaded: for a theme put on while `<head>` is read. */
  readonly isRenderBlocking?: boolean;
  /** Remember the theme for this origin's next load (the default); false for a page that only shows a theme, like
   *  the theme gallery, which shares the shell's origin. */
  readonly isRemembered?: boolean;
}

/**
 * Wear a theme: load its bundle as the page's last stylesheet, mark `<html>`, and remember it. The returned
 * promise settles once the page shows the theme (its stylesheet has loaded, or failed and was dropped, which
 * leaves the standard look), which is when a reader of the theme's tokens can read them, or once a later call
 * wears another theme before this one has loaded.
 */
export function wearTheme(theme: ThemeRef, doc: Document = document, options: WearThemeOptions = {}): Promise<void> {
  adoptBootedThemeOnce(doc);
  const isRemembered = options.isRemembered !== false;
  const isSame = theme.id === current.id && theme.revision === current.revision;
  const url = themeBundleUrl(theme);
  if (isSame && (url === null) === (themeLinks(doc).length === 0)) {
    // The theme stays; only whether it is remembered may change (a previewed theme saved as it is).
    if (isRemembered !== isCurrentRemembered) {
      isCurrentRemembered = isRemembered;
      if (isRemembered) remember(theme);
      for (const listener of listeners) listener(theme, isRemembered);
    }
    return pending?.shown ?? Promise.resolve();
  }
  // A theme still loading is no longer the one to wear: it never shows, and its promise settles now.
  pending?.supersede();
  pending = null;
  const existing = themeLinks(doc);
  current = theme;
  isCurrentRemembered = isRemembered;
  const root = doc.documentElement;
  root.setAttribute(THEME_ATTRIBUTE, theme.id);
  root.setAttribute(THEME_REVISION_ATTRIBUTE, theme.revision);
  if (isRemembered) remember(theme);
  for (const listener of listeners) listener(theme, isRemembered);
  if (url === null) {
    for (const link of existing) link.remove();
    return Promise.resolve();
  }
  // The new stylesheet goes in beside the old one, which stays until the new one has loaded, so a switch never
  // shows the page unstyled in between.
  const link = doc.createElement("link");
  link.rel = "stylesheet";
  link.href = url;
  link.setAttribute(THEME_LINK_ATTRIBUTE, theme.id);
  // Set before the link is inserted: whether a stylesheet holds the first frame is settled when its fetch starts.
  if (options.isRenderBlocking === true) link.setAttribute("blocking", "render");
  const shown = trackThemeLink(link, existing);
  doc.head.appendChild(link);
  return shown;
}

/** Hear every change of the page's theme, or of whether it is remembered (the shell passes both on to the pages it
 *  frames). */
export function onThemeChanged(listener: ThemeListener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Wear the theme a `shell:theme` message names, and the workspace colour it names, remembering both unless it is a
 *  preview; a malformed message changes nothing, and a message naming no workspace colour (an older shell's) leaves
 *  the colour as it is. */
export function wearThemeFromMessage(message: {
  theme?: unknown;
  revision?: unknown;
  isPreview?: unknown;
  workspaceColor?: unknown;
}): Promise<void> {
  if (typeof message.workspaceColor === "string") {
    wearWorkspaceColor(message.workspaceColor, document, { isRemembered: message.isPreview !== true });
  }
  const theme = { id: message.theme, revision: message.revision ?? "" };
  if (!isThemeRef(theme)) return Promise.resolve();
  return wearTheme(theme, document, { isRemembered: message.isPreview !== true });
}

/**
 * Wear whatever theme the parent page wears, for a page framed by a page of its own app on its own origin (the
 * chat root's chat pages), which the shell never messages directly. Answers whether there is such a parent. The
 * parent remembers the theme for the origin both share, and only it knows whether the theme is a preview, so the
 * framed page never remembers it.
 */
export function mirrorParentTheme(): boolean {
  if (window.parent === window) return false;
  let parentRoot: Element;
  try {
    parentRoot = window.parent.document.documentElement;
  } catch {
    return false;
  }
  const follow = (): void => {
    const theme = {
      id: parentRoot.getAttribute(THEME_ATTRIBUTE) ?? STANDARD_THEME_ID,
      revision: parentRoot.getAttribute(THEME_REVISION_ATTRIBUTE) ?? "",
    };
    if (isThemeRef(theme)) void wearTheme(theme, document, { isRemembered: false });
    const color = parentRoot.getAttribute(WORKSPACE_COLOR_ATTRIBUTE);
    if (color !== null) wearWorkspaceColor(color, document, { isRemembered: false });
  };
  follow();
  const observer = new MutationObserver(follow);
  observer.observe(parentRoot, {
    attributes: true,
    attributeFilter: [THEME_ATTRIBUTE, THEME_REVISION_ATTRIBUTE, WORKSPACE_COLOR_ATTRIBUTE],
  });
  // The observer is the parent's to hold, so a page that goes away (a frame the parent removes) lets go of it, or
  // the parent would keep the page alive.
  window.addEventListener("pagehide", (event: PageTransitionEvent) => {
    if (!event.persisted) observer.disconnect();
  });
  return true;
}

/** The URL of the workspace colour's keys at a revision, on this page's origin. */
export function workspaceColorUrl(revision: string): string {
  return `${WORKSPACE_COLOR_URL}?v=${encodeURIComponent(revision)}`;
}

function workspaceColorLinks(doc: Document): HTMLLinkElement[] {
  return Array.from(doc.head.querySelectorAll<HTMLLinkElement>(`link[${WORKSPACE_COLOR_LINK_ATTRIBUTE}]`));
}

export interface WearWorkspaceColorOptions {
  /** Hold the page's first frame until the keys have loaded: for keys put on while `<head>` is read. */
  readonly isRenderBlocking?: boolean;
  /** Remember the revision for this origin's next load (the default); false while the theme is only a preview. */
  readonly isRemembered?: boolean;
}

/**
 * Wear the workspace colour's keys at `revision`, or none for "" (the theme the page wears takes no workspace colour):
 * link `/_static/workspace_color.css` before the theme's bundle, so the theme still wins, mark `<html>`, and remember
 * the revision. The old keys stay until the new ones have loaded, so a change never shows the default keys between.
 */
export function wearWorkspaceColor(
  revision: string,
  doc: Document = document,
  options: WearWorkspaceColorOptions = {},
): void {
  if (options.isRemembered !== false) rememberWorkspaceColor(revision);
  const existing = workspaceColorLinks(doc);
  const isWorn =
    currentWorkspaceColor(doc) === revision &&
    existing.length === (revision === "" ? 0 : 1) &&
    existing.every((link) => link.getAttribute(WORKSPACE_COLOR_LINK_ATTRIBUTE) === revision);
  if (isWorn) return;
  doc.documentElement.setAttribute(WORKSPACE_COLOR_ATTRIBUTE, revision);
  if (revision === "") {
    for (const link of existing) link.remove();
    return;
  }
  const link = doc.createElement("link");
  link.rel = "stylesheet";
  link.href = workspaceColorUrl(revision);
  link.setAttribute(WORKSPACE_COLOR_LINK_ATTRIBUTE, revision);
  if (options.isRenderBlocking === true) link.setAttribute("blocking", "render");
  link.addEventListener(
    "load",
    () => {
      for (const old of existing) old.remove();
    },
    { once: true },
  );
  // A failed load leaves the keys the page wore before (or the defaults its own build carries).
  link.addEventListener("error", () => link.remove(), { once: true });
  const firstTheme = themeLinks(doc)[0];
  if (firstTheme === undefined) doc.head.appendChild(link);
  else doc.head.insertBefore(link, firstTheme);
}

/** The workspace colour revision the page wears: "" for none, null before the boot script or the shell named one. */
export function currentWorkspaceColor(doc: Document = document): string | null {
  return doc.documentElement.getAttribute(WORKSPACE_COLOR_ATTRIBUTE);
}

/** The workspace colour revision this origin wore last; null when none is remembered. */
export function rememberedWorkspaceColor(): string | null {
  try {
    return window.localStorage.getItem(WORKSPACE_COLOR_STORAGE_KEY);
  } catch {
    return null;
  }
}

function rememberWorkspaceColor(revision: string): void {
  try {
    window.localStorage.setItem(WORKSPACE_COLOR_STORAGE_KEY, revision);
  } catch {
    // Storage refused: only the next load opens in the default keys until the shell names the colour.
  }
}

/** The theme this origin wore last, as the boot script read it; the standard look when none is remembered. */
export function rememberedTheme(): ThemeRef {
  return readRemembered() ?? STANDARD_THEME;
}

// Test-only: back to a freshly loaded page.
export function resetThemeClientForTests(): void {
  current = STANDARD_THEME;
  isCurrentRemembered = true;
  hasAdoptedBootedTheme = false;
  pending = null;
  listeners.clear();
  document.documentElement.removeAttribute(THEME_ATTRIBUTE);
  document.documentElement.removeAttribute(THEME_REVISION_ATTRIBUTE);
  for (const link of themeLinks(document)) link.remove();
  for (const link of workspaceColorLinks(document)) link.remove();
  document.documentElement.removeAttribute(WORKSPACE_COLOR_ATTRIBUTE);
  try {
    window.localStorage.removeItem(THEME_STORAGE_KEY);
    window.localStorage.removeItem(WORKSPACE_COLOR_STORAGE_KEY);
  } catch {
    // Nothing remembered to forget.
  }
}

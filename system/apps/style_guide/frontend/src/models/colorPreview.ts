/**
 * The colour picker's preview: a colour tried on the page before it is the workspace's.
 *
 * Picking runs the workspace colour's recipe (``themes/workspaceColor.ts``, the same one the server runs for the
 * workspace's own colour) and sets the keys it computes as inline custom properties on ``<html>``, where they win
 * over the workspace's own (``/_static/workspace_color.css``) and a theme's. Every colour on the page is derived from
 * those keys, so every swatch and every component recolours at once. Resetting removes the inline keys, and the
 * workspace's own colour shows again. The page's same-origin frames (the page kit sample) take the same keys.
 */

import { applyPrimary, KEY_NAMES } from "@imbue/workspace-ui/src/themes/workspaceColor";

import { THEME_RELAY_ATTRIBUTE } from "./themeRelay";

/** The custom properties ``applyPrimary`` sets, which a reset removes. */
export const KEY_PROPERTIES: readonly string[] = [
  ...KEY_NAMES.flatMap((name) => [`--color-key-${name}`, `--color-key-${name}-c`, `--color-key-${name}-h`]),
  "--color-key-primary-l",
];

const HEX = /^#?([0-9a-f]{6})$/i;

/** ``"#AbCdEf"`` or ``"abcdef"`` as ``"#abcdef"``, or null for anything that is not a six-digit hex colour. */
export function normalizeHex(text: string): string | null {
  const match = HEX.exec(text.trim());
  return match === null ? null : `#${match[1].toLowerCase()}`;
}

export class ColorPreview {
  /** The colour picked, as the user gave it, or null while the page shows the workspace's own. */
  picked: string | null = null;
  /** The primary the recipe used when it had to move the pick so its text reads, else null. */
  movedTo: string | null = null;
  /** What the hex field holds, which may be half typed. */
  draft = "";
  /** Bumped on every pick and reset, so a cache of colours the page wears knows to read them again. */
  revision = 0;

  constructor(private readonly doc: Document = document) {}

  /** The workspace's own primary as the page wears it now (before any pick), or "" when it can't be read. */
  workspaceHex(): string {
    if (this.picked !== null) return "";
    const value = getComputedStyle(this.doc.documentElement).getPropertyValue("--color-key-primary");
    return normalizeHex(value) ?? "";
  }

  /** Try ``text`` on the page; false (and nothing changes) when it is not a hex colour. */
  pick(text: string): boolean {
    const hex = normalizeHex(text);
    if (hex === null) return false;
    const { primary, moved } = applyPrimary(this.doc.documentElement, hex);
    for (const root of this.frameRoots()) applyPrimary(root, hex);
    this.picked = hex;
    this.movedTo = moved ? primary.hex : null;
    this.revision += 1;
    return true;
  }

  /** Back to the workspace's own colour. */
  reset(): void {
    for (const root of [this.doc.documentElement, ...this.frameRoots()]) {
      for (const property of KEY_PROPERTIES) root.style.removeProperty(property);
    }
    this.picked = null;
    this.movedTo = null;
    this.draft = "";
    this.revision += 1;
  }

  /** For a frame's ``onload``: give it the colour being tried, if there is one. */
  applyToFrame(frame: HTMLIFrameElement): void {
    const root = frame.contentDocument?.documentElement ?? null;
    if (this.picked !== null && root !== null) applyPrimary(root, this.picked);
  }

  private frameRoots(): HTMLElement[] {
    return Array.from(this.doc.querySelectorAll<HTMLIFrameElement>(`iframe[${THEME_RELAY_ATTRIBUTE}]`)).flatMap(
      (frame) => {
        const root = frame.contentDocument?.documentElement ?? null;
        return root === null ? [] : [root];
      },
    );
  }
}

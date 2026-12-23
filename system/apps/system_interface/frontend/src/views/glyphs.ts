/**
 * The small glyphs the desktop's chrome draws. All but the size menu's zone pictograms come from the shared icon
 * set, as SVG strings for ``m.trust``.
 */

import { appIconMarkupForApp } from "./components/appIcon";
import type { AppRecord, Frame } from "../model/records";
import { icon, type IconName, type IconSize } from "@imbue/workspace-ui/src/components/icons";
import { partAttrs, partAttrsMarkup } from "@imbue/workspace-ui/src/themes/parts";
import { themedIconFor, type IconSource, type ThemedIcon } from "./themeIcons";

const XMLNS = "http://www.w3.org/2000/svg";

/** The chrome's names for the shared set's icons. */
const SHARED_GLYPHS = {
  minimize: "minus",
  maximize: "square",
  restore: "restore",
  fullscreen: "fullscreen",
  "exit-fullscreen": "exit-fullscreen",
  kebab: "kebab",
  plus: "plus",
  home: "house",
  balloon: "message",
  // The stand-in for an app with no icon of its own.
  app: "app-window",
} as const satisfies Record<string, IconName>;

export type GlyphName = keyof typeof SHARED_GLYPHS;

/** A chrome glyph, on the shared set's icon scale; the app fallback is drawn at whatever size the app's own icon
 *  is. */
export function glyph(name: Exclude<GlyphName, "app">, size: IconSize): string;
export function glyph(name: "app", size: number): string;
export function glyph(name: GlyphName, size: number): string {
  return icon(SHARED_GLYPHS[name], { size: size as IconSize });
}

// The pictogram a size-menu tile draws: the backdrop as the ``maximize`` glyph's rounded square,
// with the part of it the zone fills shaded in. Drawn FROM the zone's own frame, so the picture
// and the placement it performs cannot say different things.
const ZONE_GLYPH_ORIGIN = 4;
const ZONE_GLYPH_EXTENT = 16;

/** The pictogram for a window zone, drawn from the fractional frame it places a window at. */
export function zoneGlyph(frame: Frame, size: number): string {
  const at = (fraction: number): number => ZONE_GLYPH_ORIGIN + ZONE_GLYPH_EXTENT * fraction;
  const span = (fraction: number): number => ZONE_GLYPH_EXTENT * fraction;
  return (
    `<svg xmlns="${XMLNS}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" ` +
    `stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
    `<rect x="${ZONE_GLYPH_ORIGIN}" y="${ZONE_GLYPH_ORIGIN}" width="${ZONE_GLYPH_EXTENT}" ` +
    `height="${ZONE_GLYPH_EXTENT}" rx="2"/>` +
    `<rect x="${at(frame.x)}" y="${at(frame.y)}" width="${span(frame.width)}" height="${span(frame.height)}" ` +
    `rx="1" fill="currentColor" stroke="none"/></svg>`
  );
}

// The outline a preview frame's window wears for its icon: the app tile's own square, 216 with a 32 per cent corner
// (`docs/system/app-icons.md`), drawn as a dashed line inside it, so it takes exactly the room an icon would.
const TILE_SIZE = 216;
const TILE_RADIUS = 69.12;
// A tenth of the tile: 2 pixels in the title bar's 20.
const OUTLINE_WIDTH = 21.6;
// Dashes counted round the whole outline rather than measured, so they close evenly at every size; each one, its
// rounded ends included, takes this much of its share of the outline.
const OUTLINE_DASH_COUNT = 12;
const OUTLINE_DASH_FRACTION = 0.6;

/** A dashed outline where the app's icon will be, in the colour around it: the icon of a preview frame's window, a
 *  sketch of an app that has no icon yet or a change that is not the app yet. */
export function previewOutlineGlyph(size: number): string {
  const inset = OUTLINE_WIDTH / 2;
  const side = TILE_SIZE - OUTLINE_WIDTH;
  const radius = TILE_RADIUS - inset;
  // A round cap reaches half the line's width past each end of its dash, and the dash pattern does not count it.
  const share = (4 * (side - 2 * radius) + 2 * Math.PI * radius) / OUTLINE_DASH_COUNT;
  const dash = OUTLINE_DASH_FRACTION - OUTLINE_WIDTH / share;
  return (
    `<svg xmlns="${XMLNS}" data-preview-outline="" width="${size}" height="${size}" ` +
    `viewBox="0 0 ${TILE_SIZE} ${TILE_SIZE}" fill="none" aria-hidden="true" style="opacity: var(--opacity-dimmed)">` +
    `<rect x="${inset}" y="${inset}" width="${side}" height="${side}" rx="${radius}" ` +
    `stroke="currentColor" stroke-width="${OUTLINE_WIDTH}" stroke-linecap="round" ` +
    `pathLength="${OUTLINE_DASH_COUNT}" stroke-dasharray="${dash.toFixed(3)} ${(1 - dash).toFixed(3)}"/></svg>`
  );
}

/** The icon a window of ``app`` wears wherever a window is drawn (its title bar, its taskbar entry, the overview, the
 *  phone, a person's card): a preview frame's outline, or the app's own glyph. */
export function windowGlyph(app: AppRecord | undefined, size: number): string {
  return app?.window.title_bar === "preview" ? previewOutlineGlyph(size) : appGlyph(app, size);
}

/** The glyph an app wears everywhere: its own icon (or its monogram, or the generic app glyph), or under a theme
 *  the icon the theme draws for it (`themeIcons.ts`). Either way it is the contract's `app-icon` part, saying which
 *  kind of icon it is. */
export function appGlyph(app: Pick<AppRecord, "name" | "icon"> | undefined, size: number): string {
  const standardAt = (pixels: number): string => appIconMarkupForApp(app, pixels, glyph("app", pixels));
  const themed = themedIconFor(app?.name ?? "app", standardAt);
  if (themed === null) return standardAt(size).replace(/^<svg\b/, `<svg ${iconPartMarkup("standard")}`);
  return themedIconMarkup(themed, size);
}

/** The `app-icon` part's attributes, saying where the icon came from, as markup. */
function iconPartMarkup(source: IconSource): string {
  return partAttrsMarkup({ ...partAttrs("app-icon"), "data-icon-source": source });
}

/** Text written into a double-quoted attribute of markup the page trusts. */
function attributeText(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** A theme's icon (served by the shell itself, or derived in this page) as the svg every icon slot sizes. */
function themedIconMarkup(icon: ThemedIcon, size: number): string {
  const rendering = icon.isPixelated ? ' style="image-rendering: pixelated"' : "";
  return (
    `<svg xmlns="${XMLNS}" ${iconPartMarkup(icon.source)} width="${size}" ` +
    `height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true">` +
    `<image href="${attributeText(icon.url)}" width="${size}" height="${size}"${rendering}/></svg>`
  );
}

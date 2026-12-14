/**
 * What a wallpaper asks of the names drawn over it: one ink for every name (dark or light, never a mix, so no name is
 * the odd one out), and how much of a cast the names need to stay readable: none on a wallpaper that is all but
 * flat, a soft drop on most, and a drop that deepens as the ink gets harder to read against it, with a thin rim
 * around the letters only where it is hardest and the wallpaper's detail is as fine as the letters themselves.
 *
 * The wallpaper is read as a whole, at one fixed size, from a name-sized patch under every cell of a nominal icon
 * grid. So the reading belongs to the image alone: moving an icon, resizing the window, or changing the grid does not
 * change it, and it is taken again only when the wallpaper itself changes.
 */

export type WallpaperInk = "dark" | "light";
/** The cast the names wear, weakest first: one kind of shadow, a drop, growing deeper, so a change of wallpaper
 *  changes its strength and not its character. Only the last adds a rim around the letters, which answers fine
 *  bright detail (frost on branches) and looks harsh over broad shapes, bold stripes included, however light. */
export const WALLPAPER_CASTS = ["none", "drop", "deeper", "deepest", "edged"] as const;
export type WallpaperCast = (typeof WALLPAPER_CASTS)[number];

export interface WallpaperReading {
  readonly ink: WallpaperInk;
  readonly cast: WallpaperCast;
}

/** A patch of the wallpaper behind one name: the relative luminance (0..1) of its darkest and lightest tenth, and
 *  its grain, the share (0..1) of neighbouring pixels that fall on opposite sides of the lightness midway between
 *  the two: near none for broad shapes, high for detail as fine as a letter's strokes. */
export interface WallpaperPatch {
  readonly dark: number;
  readonly light: number;
  readonly grain: number;
}

/** The size the wallpaper is read at: a 1280 by 760 desktop at a quarter scale, which keeps the detail a name
 *  competes with and costs one small read. */
export const READING_WIDTH = 320;
export const READING_HEIGHT = 190;

const SCALE = 4;
const GRID_COLUMNS = 13;
const GRID_ROWS = 6;
/** Where a name sits in its cell on the nominal desktop, in desktop pixels. */
const CELL = { pitchX: 98, pitchY: 122, originX: 12, originY: 80, width: 88, height: 36 };

/** Dark ink is worn only when it out-reads light ink on this share of the wallpaper: one ink is worn everywhere, and
 *  light ink over a dark cast survives a bright patch better than dark ink survives a dark one. */
const DARK_INK_SHARE = 0.85;
/** How far apart the light and dark of a typical patch are, in lightness (0..100), below which the wallpaper is
 *  calm and at which it is busy. */
const CALM_BELOW = 5.5;
const BUSY_FROM = 18;
/** A calm wallpaper drops the cast only when the ink clears this contrast on a typical patch. */
const READABLE_CONTRAST = 4.5;
/** The ink's contrast on the harder quarter of the wallpaper below which that quarter is hard to read, and, on a
 *  busy wallpaper, below which it is hardest. */
const HARD_BELOW = 2.2;
const HARDEST_BELOW = 1.3;
/** The grain of a typical patch from which the wallpaper's detail is fine: frosted branches read about 0.27, a
 *  painted landscape about 0.18, bold op-art stripes about 0.1. */
const FINE_FROM = 0.22;

function linear(channel: number): number {
  const c = channel / 255;
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

function lightnessOf(luminance: number): number {
  return luminance > 0.008856 ? 116 * Math.cbrt(luminance) - 16 : 903.3 * luminance;
}

function contrast(a: number, b: number): number {
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function median(values: readonly number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
}

/** The patches of a wallpaper drawn at the reading size, from its RGBA pixels. */
export function patchesOf(pixels: Uint8ClampedArray, width: number, height: number): WallpaperPatch[] {
  const patches: WallpaperPatch[] = [];
  for (let column = 0; column < GRID_COLUMNS; column++) {
    for (let row = 0; row < GRID_ROWS; row++) {
      const left = Math.floor((CELL.originX + column * CELL.pitchX) / SCALE);
      const top = Math.floor((CELL.originY + row * CELL.pitchY) / SCALE);
      const right = Math.min(width, left + Math.ceil(CELL.width / SCALE));
      const bottom = Math.min(height, top + Math.ceil(CELL.height / SCALE));
      const luminances: number[] = [];
      for (let y = top; y < bottom; y++) {
        for (let x = left; x < right; x++) {
          const i = (y * width + x) * 4;
          luminances.push(
            0.2126 * linear(pixels[i]) + 0.7152 * linear(pixels[i + 1]) + 0.0722 * linear(pixels[i + 2]),
          );
        }
      }
      if (luminances.length === 0) continue;
      const sorted = [...luminances].sort((a, b) => a - b);
      const at = (share: number): number => sorted[Math.min(sorted.length - 1, Math.floor(share * sorted.length))];
      const dark = at(0.1);
      const light = at(0.9);
      const middle = (lightnessOf(dark) + lightnessOf(light)) / 2;
      const isLight = luminances.map((luminance) => lightnessOf(luminance) > middle);
      const columns = right - left;
      let pairs = 0;
      let crossings = 0;
      for (let i = 0; i < isLight.length; i++) {
        if ((i + 1) % columns !== 0) {
          pairs++;
          if (isLight[i] !== isLight[i + 1]) crossings++;
        }
        if (i + columns < isLight.length) {
          pairs++;
          if (isLight[i] !== isLight[i + columns]) crossings++;
        }
      }
      patches.push({ dark, light, grain: pairs === 0 ? 0 : crossings / pairs });
    }
  }
  return patches;
}

/** The reading of a wallpaper from its patches; a wallpaper with none reads as the default. */
export function readingOf(patches: readonly WallpaperPatch[]): WallpaperReading {
  if (patches.length === 0) return DEFAULT_WALLPAPER_READING;
  const darkInk = patches.map((patch) => contrast(patch.dark, 0));
  const lightInk = patches.map((patch) => contrast(1, patch.light));
  const darkWins = patches.filter((_, i) => darkInk[i] > lightInk[i]).length;
  const ink: WallpaperInk = darkWins / patches.length >= DARK_INK_SHARE ? "dark" : "light";
  const spread = median(patches.map((patch) => lightnessOf(patch.light) - lightnessOf(patch.dark)));
  const inkContrast = [...(ink === "dark" ? darkInk : lightInk)].sort((a, b) => a - b);
  const typical = inkContrast[Math.floor(inkContrast.length / 2)];
  if (spread < CALM_BELOW && typical >= READABLE_CONTRAST) return { ink, cast: "none" };
  const hard = inkContrast[Math.floor(inkContrast.length / 4)];
  // Not busy: a broad area the ink reads badly on (light names over a white swan) asks for one step more, and
  // never the rim. Busy: it starts at that step and climbs as the harder quarter gets harder, to the rim only
  // when the detail is fine too (bold stripes are as hard to read on as frost, and the deepest drop answers them).
  if (spread < BUSY_FROM) return { ink, cast: hard < HARD_BELOW ? "deeper" : "drop" };
  if (hard >= HARD_BELOW) return { ink, cast: "deeper" };
  const isFine = median(patches.map((patch) => patch.grain)) >= FINE_FROM;
  return { ink, cast: hard < HARDEST_BELOW && isFine ? "edged" : "deepest" };
}

/** What the names wear until a wallpaper has been read: light ink over a soft drop. */
export const DEFAULT_WALLPAPER_READING: WallpaperReading = { ink: "light", cast: "drop" };

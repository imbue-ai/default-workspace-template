/**
 * What a wallpaper asks of the names drawn over it: one ink for every name (dark or light, never a mix, so no name is
 * the odd one out), and how much of a cast the names need to stay readable (none on a wallpaper that is all but
 * flat, a soft drop on most, a drop with an edge on one full of detail).
 *
 * The wallpaper is read as a whole, at one fixed size, from a name-sized patch under every cell of a nominal icon
 * grid. So the reading belongs to the image alone: moving an icon, resizing the window, or changing the grid does not
 * change it, and it is taken again only when the wallpaper itself changes.
 */

export type WallpaperInk = "dark" | "light";
export type WallpaperTexture = "calm" | "plain" | "busy";

export interface WallpaperReading {
  readonly ink: WallpaperInk;
  readonly texture: WallpaperTexture;
}

/** A patch of the wallpaper behind one name: the relative luminance (0..1) of its darkest and lightest tenth. */
export interface WallpaperPatch {
  readonly dark: number;
  readonly light: number;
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
      luminances.sort((a, b) => a - b);
      const at = (share: number): number =>
        luminances[Math.min(luminances.length - 1, Math.floor(share * luminances.length))];
      patches.push({ dark: at(0.1), light: at(0.9) });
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
  const typical = median(ink === "dark" ? darkInk : lightInk);
  if (spread >= BUSY_FROM) return { ink, texture: "busy" };
  return { ink, texture: spread < CALM_BELOW && typical >= READABLE_CONTRAST ? "calm" : "plain" };
}

/** What the names wear until a wallpaper has been read: light ink over a soft drop. */
export const DEFAULT_WALLPAPER_READING: WallpaperReading = { ink: "light", texture: "plain" };

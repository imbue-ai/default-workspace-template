/**
 * The workspace colour's recipe in the browser (docs/system/blueprint/design-system-rollout/): a typed port of the
 * design spec's `color.js`, for a page that previews a colour before it is the workspace's (the Style Guide's picker).
 *
 * From the one colour a user picks it computes six keys (neutral, primary, accent, success, warning, danger; plus the desktop wallpaper's) and
 * `applyPrimary` hands them to CSS as the custom properties tokens.css derives every other colour from. The server
 * computes the same keys for the workspace's own colour (workspace_themes/workspace_color.py, which serves them as
 * `/_static/workspace_color.css`); both ports are checked against keys from the real `color.js`
 * (workspace_themes/testdata/workspace_color_golden.json).
 *
 * Recipe: a warm neutral turned +65 degrees from the primary at very low chroma; the accent turned +155 degrees; the
 * statuses at fixed hues (success 155, warning 100, danger 28) leaning up to 12 degrees toward the primary, success
 * kept at least 15 degrees from the accent. Every key but the primary sits at step 9's lightness (0.532), where white
 * text reads at 4.5:1 or better. A primary must keep its own text readable: text on it is white below CIE L* 67 and
 * black at or above, and a colour in the band between keeps its hue and chroma and moves to the nearer readable
 * lightness.
 */

/** A colour and where it sits in OKLCH: L from 0 to 1, C, h in degrees. */
export interface MeasuredColor {
  readonly hex: string;
  readonly L: number;
  readonly C: number;
  readonly h: number;
}

/** A colour asked for in OKLCH, before it is fitted into sRGB. */
export interface Oklch {
  readonly L: number;
  readonly C: number;
  readonly h: number;
}

export interface Recipe {
  readonly neutralTurn: number;
  readonly neutralChroma: number;
  readonly neutralL: number;
  readonly accentTurn: number;
  readonly accentMinChroma: number;
  readonly successHue: number;
  readonly successChroma: number;
  readonly successGap: number;
  readonly warningHue: number;
  readonly warningChroma: number;
  readonly dangerHue: number;
  readonly dangerChroma: number;
  readonly lean: number;
  readonly wallpaperTurn: number;
  readonly wallpaperChroma: number;
  readonly greyBelow: number;
  readonly greyAccentHue: number;
  readonly warmAccentFrom: number;
  readonly warmAccentTo: number;
  readonly accentStatusGap: number;
  readonly warningDangerGap: number;
  readonly keyL: number;
}

export const KEY_NAMES = ["neutral", "primary", "accent", "success", "warning", "danger", "wallpaper"] as const;
export type KeyName = (typeof KEY_NAMES)[number];
/** The keys: the six families' and the desktop wallpaper's. Each key's `C` is what tokens.css multiplies its family's steps by. */
export type WorkspaceKeys = Readonly<Record<KeyName, MeasuredColor>>;

export const RECIPE: Recipe = {
  neutralTurn: 65,
  neutralChroma: 0.016,
  neutralL: 0.73,
  accentTurn: 155,
  accentMinChroma: 0.1,
  successHue: 155,
  successChroma: 0.14,
  successGap: 15,
  warningHue: 100,
  warningChroma: 0.2,
  dangerHue: 28,
  dangerChroma: 0.19,
  lean: 12,
  // The desktop's own colour (scenery, a theme hook).
  wallpaperTurn: 50,
  wallpaperChroma: 0.11,
  // A grey primary (chroma under this) has no hue to turn from: the neutral and wallpaper are grey, the statuses
  // don't lean, and the accent is a fixed calm blue, clear of every status colour.
  greyBelow: 0.02,
  greyAccentHue: 244,
  // When the accent would read as a warning (an amber or orange hue), it and warning swap hues.
  warmAccentFrom: 35,
  warmAccentTo: 100,
  // Otherwise the accent turns just far enough to keep this far from warning and danger; warning keeps this far
  // from danger.
  accentStatusGap: 30,
  warningDangerGap: 25,
  keyL: 0.532,
};

type Rgb = readonly [number, number, number];

// ---- OKLCH (Bjorn Ottosson's matrices) ------------------------------------------------------------------------
const clamp01 = (n: number): number => Math.min(1, Math.max(0, n));
const toLinear = (c: number): number => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const fromLinear = (c: number): number => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055);

function linearFromHex(hex: string): Rgb {
  const n = Number.parseInt(hex.slice(1), 16);
  return [toLinear(((n >> 16) & 255) / 255), toLinear(((n >> 8) & 255) / 255), toLinear((n & 255) / 255)];
}

function hexFromLinear(rgb: Rgb): string {
  const b = (c: number): number => Math.round(clamp01(fromLinear(c)) * 255);
  return `#${((1 << 24) | (b(rgb[0]) << 16) | (b(rgb[1]) << 8) | b(rgb[2])).toString(16).slice(1)}`;
}

function oklabFromLinear([r, g, b]: Rgb): Rgb {
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}

function linearFromOklch({ L, C, h }: Oklch): Rgb {
  const a = C * Math.cos((h * Math.PI) / 180);
  const b = C * Math.sin((h * Math.PI) / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
}

const inGamut = (rgb: Rgb): boolean => rgb.every((c) => c >= -0.0005 && c <= 1.0005);

/** A #rrggbb colour as OKLCH (L 0 to 1, C, h in degrees). */
export function measure(hex: string): MeasuredColor {
  const [L, a, b] = oklabFromLinear(linearFromHex(hex));
  return { hex, L, C: Math.hypot(a, b), h: ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360 };
}

function maxChroma(L: number, h: number): number {
  let lo = 0;
  let hi = 0.4;
  for (let i = 0; i < 24; i++) {
    const mid = (lo + hi) / 2;
    if (inGamut(linearFromOklch({ L, C: mid, h }))) lo = mid;
    else hi = mid;
  }
  return lo;
}

/** The colour at L and h with as much of C as sRGB allows (only chroma is lowered). */
export function fit({ L, C, h }: Oklch): MeasuredColor {
  const l = clamp01(L);
  return measure(hexFromLinear(linearFromOklch({ L: l, C: Math.min(C, maxChroma(l, h)), h })));
}

function luminance(hex: string): number {
  const [r, g, b] = linearFromHex(hex);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG 2's contrast ratio between two #rrggbb colours. */
export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, z) => z - x);
  return (hi + 0.05) / (lo + 0.05);
}

function lstar(hex: string): number {
  const y = luminance(hex);
  return y > 0.008856 ? 116 * Math.cbrt(y) - 16 : 903.3 * y;
}

const turn = (h: number, d: number): number => (((h + d) % 360) + 360) % 360;
const hueGap = (a: number, b: number): number => Math.abs(((a - b + 540) % 360) - 180);

/** Hue h nudged toward `toward` by half the gap, at most `max` degrees. */
function lean(h: number, toward: number, max: number): number {
  const diff = ((toward - h + 540) % 360) - 180;
  return turn(h, Math.sign(diff) * Math.min(Math.abs(diff) / 2, max));
}

// ---- The primary's readability rule -------------------------------------------------------------------------
/** CIE L* at which text on the primary turns from white to black, as in tokens.css. */
const TEXT_THRESHOLD = 67;
/** A degree clear of it, so rounding can't flip the text. */
const LIGHT_FROM = 68;
const tintedWhite = (c: MeasuredColor): string => fit({ L: 0.96 + 0.04 * c.L, C: 0.04 * c.C, h: c.h }).hex;
const whiteReads = (c: MeasuredColor): boolean => contrast(tintedWhite(c), c.hex) >= 4.5;
const lightEnough = (c: MeasuredColor): boolean => lstar(c.hex) >= LIGHT_FROM;
const readable = (c: MeasuredColor): boolean => (lstar(c.hex) >= TEXT_THRESHOLD ? lightEnough(c) : whiteReads(c));

function search(c: MeasuredColor, ok: (candidate: MeasuredColor) => boolean, toward: number): MeasuredColor {
  let good = toward;
  let bad = c.L;
  for (let i = 0; i < 24; i++) {
    const mid = (good + bad) / 2;
    if (ok(fit({ L: mid, C: c.C, h: c.h }))) good = mid;
    else bad = mid;
  }
  return fit({ L: good, C: c.C, h: c.h });
}

/** The primary to use for a picked colour: itself if its text reads, else moved to the nearer readable lightness. */
export function readablePrimary(hex: string): { readonly primary: MeasuredColor; readonly moved: boolean } {
  const c = measure(hex);
  if (readable(c)) return { primary: c, moved: false };
  const darker = search(c, whiteReads, 0);
  const lighter = search(c, lightEnough, 1);
  return { primary: Math.abs(darker.L - c.L) <= Math.abs(lighter.L - c.L) ? darker : lighter, moved: true };
}

// ---- The keys ------------------------------------------------------------------------------------------------
/** The keys for a primary. */
export function keysFor(primary: MeasuredColor, r: Recipe = RECIPE): WorkspaceKeys {
  const at = (h: number, C: number): MeasuredColor => fit({ L: r.keyL, C, h });
  const isGrey = r.greyBelow > 0 && primary.C < r.greyBelow;
  const leanTo = (h: number): number => (isGrey ? h : lean(h, primary.h, r.lean));
  let accentH = isGrey ? r.greyAccentHue : turn(primary.h, r.accentTurn);
  let warningH = leanTo(r.warningHue);
  const dangerH = leanTo(r.dangerHue);
  const isWarm = (h: number): boolean => h >= r.warmAccentFrom && h <= r.warmAccentTo;
  // The flip: the accent reads as a warning (amber, orange) and warning has leaned toward green, so they swap.
  if (isWarm(accentH) && warningH > r.warningHue) [accentH, warningH] = [warningH, accentH];
  // Warning stays clear of danger.
  if (hueGap(warningH, dangerH) < r.warningDangerGap) {
    const side = ((warningH - dangerH + 540) % 360) - 180 < 0 ? -1 : 1;
    warningH = turn(dangerH, side * r.warningDangerGap);
  }
  // The accent stays clear of warning and danger, and out of the warm band: the smallest turn from where it landed.
  const isClear = (h: number): boolean =>
    !isWarm(h) && hueGap(h, warningH) >= r.accentStatusGap && hueGap(h, dangerH) >= r.accentStatusGap;
  if (!isGrey && !isClear(accentH)) {
    for (let d = 5; d <= 180; d += 5) {
      const up = turn(accentH, d);
      const down = turn(accentH, -d);
      if (isClear(up)) {
        accentH = up;
        break;
      }
      if (isClear(down)) {
        accentH = down;
        break;
      }
    }
  }
  let successH = leanTo(r.successHue);
  if (hueGap(successH, accentH) < r.successGap) {
    const side = ((successH - accentH + 540) % 360) - 180 < 0 ? -1 : 1;
    successH = turn(accentH, side * r.successGap);
  }
  const warning = at(warningH, r.warningChroma);
  return {
    neutral: fit({ L: r.neutralL, C: isGrey ? 0 : r.neutralChroma, h: turn(primary.h, r.neutralTurn) }),
    primary,
    accent: at(accentH, Math.max(primary.C, r.accentMinChroma)),
    success: at(successH, r.successChroma),
    // Warning asks for more chroma than its mid-lightness key can show, so its light steps are yellow, not beige;
    // the browser keeps the darker steps in gamut.
    warning: { ...warning, C: Math.max(warning.C, r.warningChroma) },
    danger: at(dangerH, r.dangerChroma),
    wallpaper: isGrey ? fit({ L: r.keyL, C: 0, h: 0 }) : at(turn(primary.h, r.wallpaperTurn), r.wallpaperChroma),
  };
}

/** The custom properties `applyPrimary` sets for a picked colour, in its order and with its number formatting. */
export function keyProperties(hex: string): {
  readonly properties: ReadonlyArray<readonly [string, string]>;
  readonly keys: WorkspaceKeys;
  readonly primary: MeasuredColor;
  readonly moved: boolean;
} {
  const { primary, moved } = readablePrimary(hex);
  const keys = keysFor(primary);
  const properties: Array<readonly [string, string]> = [];
  for (const name of KEY_NAMES) {
    const k = keys[name];
    properties.push(
      [`--color-key-${name}`, k.hex],
      [`--color-key-${name}-c`, k.C.toFixed(4)],
      [`--color-key-${name}-h`, k.h.toFixed(2)],
    );
  }
  properties.push(["--color-key-primary-l", primary.L.toFixed(4)]);
  return { properties, keys, primary, moved };
}

/** Apply a picked colour to an element (usually `:root`): sets the `--color-key-*` custom properties tokens.css reads. */
export function applyPrimary(
  el: ElementCSSInlineStyle,
  hex: string,
): { readonly keys: WorkspaceKeys; readonly primary: MeasuredColor; readonly moved: boolean } {
  const { properties, keys, primary, moved } = keyProperties(hex);
  for (const [name, value] of properties) el.style.setProperty(name, value);
  return { keys, primary, moved };
}

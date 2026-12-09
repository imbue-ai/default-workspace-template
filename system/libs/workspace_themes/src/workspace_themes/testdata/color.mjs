// Workspace design system: colour.
//
// The only JavaScript the system needs. From the one colour the user picks (their primary), it computes six KEYS
// (neutral, primary, accent, success, warning, danger; plus the desktop's wallpaper) and hands them to CSS as custom properties; tokens.css
// derives every family step, every token and every hover from them.
//
// Recipe ("Imbue-like", after mind-sketches' color-palettes-oklch): a warm neutral turned +65° from the primary at
// very low chroma; the accent turned +155°; the statuses at fixed hues (success 155°, warning 100°, danger 28°)
// leaning up to 12° toward the primary, success kept at least 15° from the accent. Every key but the primary sits at
// step 9's lightness (0.532), where white text reads at 4.5:1 or better.
//
// Rule: a primary must keep its own text readable (4.5:1). Text on it is white below CIE L* 67 and black at or above
// (tokens.css). A colour in the band between keeps its hue and chroma and moves to the nearer readable lightness.

export const RECIPE = {
  neutralTurn: 65, neutralChroma: 0.016, neutralL: 0.73,
  accentTurn: 155, accentMinChroma: 0.1,
  successHue: 155, successChroma: 0.14, successGap: 15,
  warningHue: 100, warningChroma: 0.2,
  dangerHue: 28, dangerChroma: 0.19,
  lean: 12,
  wallpaperTurn: 50, wallpaperChroma: 0.11,   // the desktop's own colour (scenery, a theme hook)
  keyL: 0.532,
  // A grey primary (chroma under this) has no hue to turn from: the neutral and wallpaper are grey, the statuses
  // don't lean, and the accent is a fixed calm blue (244°), clear of every status colour.
  greyBelow: 0.02, greyAccentHue: 244,
  // When the accent would read as a warning (an amber or orange hue), it and warning swap hues: warning takes the
  // orange, the accent takes warning's hue.
  flipWarmAccent: true, warmAccentFrom: 35, warmAccentTo: 100,
  // Otherwise the accent turns just far enough to keep this far from warning and danger; warning keeps this far
  // from danger.
  accentStatusGap: 30, warningDangerGap: 25,
};

// ---- OKLCH (Björn Ottosson's matrices) ---------------------------------------------------------------------
const clamp01 = (n) => Math.min(1, Math.max(0, n));
const toLinear = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const fromLinear = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055);
function linearFromHex(hex) {
  const n = Number.parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((c) => toLinear(c / 255));
}
function hexFromLinear(rgb) {
  const b = (c) => Math.round(clamp01(fromLinear(c)) * 255);
  return `#${((1 << 24) | (b(rgb[0]) << 16) | (b(rgb[1]) << 8) | b(rgb[2])).toString(16).slice(1)}`;
}
function oklabFromLinear([r, g, b]) {
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
function linearFromOklch({ L, C, h }) {
  const a = C * Math.cos((h * Math.PI) / 180);
  const b = C * Math.sin((h * Math.PI) / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s, -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s];
}
const inGamut = (rgb) => rgb.every((c) => c >= -0.0005 && c <= 1.0005);

/** A hex colour as OKLCH (L 0–1, C, h in degrees). */
export function measure(hex) {
  const [L, a, b] = oklabFromLinear(linearFromHex(hex));
  return { hex, L, C: Math.hypot(a, b), h: ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360 };
}
function maxChroma(L, h) {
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
export function fit({ L, C, h }) {
  const l = clamp01(L);
  return measure(hexFromLinear(linearFromOklch({ L: l, C: Math.min(C, maxChroma(l, h)), h })));
}
export function contrast(a, b) {
  const y = (hex) => { const [r, g, bl] = linearFromHex(hex); return 0.2126 * r + 0.7152 * g + 0.0722 * bl; };
  const [hi, lo] = [y(a), y(b)].sort((x, z) => z - x);
  return (hi + 0.05) / (lo + 0.05);
}
const lstar = (hex) => { const [r, g, b] = linearFromHex(hex); const y = 0.2126 * r + 0.7152 * g + 0.0722 * b; return y > 0.008856 ? 116 * Math.cbrt(y) - 16 : 903.3 * y; };
const turn = (h, d) => (((h + d) % 360) + 360) % 360;
const hueGap = (a, b) => Math.abs(((a - b + 540) % 360) - 180);
/** Hue h nudged toward `toward` by half the gap, at most `max` degrees. */
function lean(h, toward, max) {
  const diff = ((toward - h + 540) % 360) - 180;
  return turn(h, Math.sign(diff) * Math.min(Math.abs(diff) / 2, max));
}

// ---- The primary's readability rule -------------------------------------------------------------------------
const TEXT_THRESHOLD = 67; // CIE L*, as in tokens.css
const LIGHT_FROM = 68;     // a degree clear of it, so rounding can't flip the text
const tintedWhite = (c) => fit({ L: 0.96 + 0.04 * c.L, C: 0.04 * c.C, h: c.h }).hex;
const whiteReads = (c) => contrast(tintedWhite(c), c.hex) >= 4.5;
const readable = (c) => (lstar(c.hex) >= TEXT_THRESHOLD ? lstar(c.hex) >= LIGHT_FROM : whiteReads(c));
function search(c, ok, toward) {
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
export function readablePrimary(hex) {
  const c = measure(hex);
  if (readable(c)) return { primary: c, moved: false };
  const darker = search(c, whiteReads, 0);
  const lighter = search(c, (x) => lstar(x.hex) >= LIGHT_FROM, 1);
  return { primary: Math.abs(darker.L - c.L) <= Math.abs(lighter.L - c.L) ? darker : lighter, moved: true };
}

// ---- The keys ------------------------------------------------------------------------------------------------
/** The six keys for a primary. Each is { hex, L, C, h }; `C` is what CSS multiplies the steps by. */
export function keysFor(primary, r = RECIPE) {
  const at = (h, C) => fit({ L: r.keyL, C, h });
  const isGrey = r.greyBelow > 0 && primary.C < r.greyBelow;
  const leanTo = (h) => (isGrey ? h : lean(h, primary.h, r.lean));
  let accentH = isGrey ? r.greyAccentHue : turn(primary.h, r.accentTurn);
  let warningH = leanTo(r.warningHue);
  const dangerH = leanTo(r.dangerHue);
  const isWarm = (h) => h >= r.warmAccentFrom && h <= r.warmAccentTo;
  // The flip: the accent reads as a warning (amber, orange) and warning has leaned toward green, so they swap.
  const flipped = r.flipWarmAccent && isWarm(accentH) && warningH > r.warningHue;
  if (flipped) [accentH, warningH] = [warningH, accentH];
  // Warning stays clear of danger.
  if (hueGap(warningH, dangerH) < r.warningDangerGap) {
    const side = ((warningH - dangerH + 540) % 360) - 180 < 0 ? -1 : 1;
    warningH = turn(dangerH, side * r.warningDangerGap);
  }
  // The accent stays clear of warning and danger, and out of the warm band (amber, orange): the smallest turn from
  // where it landed that does.
  const clear = (h) => !isWarm(h) && hueGap(h, warningH) >= r.accentStatusGap && hueGap(h, dangerH) >= r.accentStatusGap;
  let nudged = false;
  if (!isGrey && !clear(accentH)) {
    for (let d = 5; d <= 180; d += 5) {
      const [up, down] = [turn(accentH, d), turn(accentH, -d)];
      if (clear(up)) { accentH = up; nudged = true; break; }
      if (clear(down)) { accentH = down; nudged = true; break; }
    }
  }
  let successH = leanTo(r.successHue);
  if (hueGap(successH, accentH) < r.successGap) {
    const side = ((successH - accentH + 540) % 360) - 180 < 0 ? -1 : 1;
    successH = turn(accentH, side * r.successGap);
  }
  const keys = {
    neutral: fit({ L: r.neutralL, C: isGrey ? 0 : r.neutralChroma, h: turn(primary.h, r.neutralTurn) }),
    primary,
    accent: at(accentH, Math.max(primary.C, r.accentMinChroma)),
    success: at(successH, r.successChroma),
    warning: at(warningH, r.warningChroma),
    danger: at(dangerH, r.dangerChroma),
    wallpaper: isGrey ? fit({ L: r.keyL, C: 0, h: 0 }) : at(turn(primary.h, r.wallpaperTurn), r.wallpaperChroma),
  };
  // Warning asks for more chroma than its mid-lightness key can show, so its light steps are yellow, not beige;
  // the browser keeps the darker steps in gamut.
  keys.warning = { ...keys.warning, C: Math.max(keys.warning.C, r.warningChroma) };
  Object.defineProperty(keys, "notes", { value: { isGrey, flipped, nudged }, enumerable: false });
  return keys;
}

/** Set the --color-key-* custom properties tokens.css reads, from a set of keys. */
export function applyKeys(el, keys) {
  for (const [name, k] of Object.entries(keys)) {
    el.style.setProperty(`--color-key-${name}`, k.hex);
    el.style.setProperty(`--color-key-${name}-c`, k.C.toFixed(4));
    el.style.setProperty(`--color-key-${name}-h`, k.h.toFixed(2));
  }
  el.style.setProperty("--color-key-primary-l", keys.primary.L.toFixed(4));
}

/** Apply a picked colour to an element (usually :root): sets the --key-* custom properties tokens.css reads. */
export function applyPrimary(el, hex) {
  const { primary, moved } = readablePrimary(hex);
  const keys = keysFor(primary);
  applyKeys(el, keys);
  return { keys, primary, moved };
}

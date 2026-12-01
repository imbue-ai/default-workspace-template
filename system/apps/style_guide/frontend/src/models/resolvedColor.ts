/**
 * The colour a token resolves to on the page now, as a hex: what the workspace colour, a theme and the picker's
 * preview make of it. ``tokens.css`` derives most colours (``oklch(...)`` steps, ``color-mix(...)`` fills), so the
 * value as written says little; the browser resolves it, and a canvas turns whatever colour syntax it reports into
 * sRGB bytes.
 */

const cache = new Map<string, string | null>();
let cacheKey = "";

/** sRGB bytes as ``#rrggbb``, with the alpha as a percentage after it when the colour is see-through. */
export function formatRgba(red: number, green: number, blue: number, alpha: number): string {
  const hex = `#${[red, green, blue].map((byte) => byte.toString(16).padStart(2, "0")).join("")}`;
  return alpha >= 255 ? hex : `${hex} at ${Math.round((alpha / 255) * 100)}%`;
}

function measure(doc: Document, variable: string): string | null {
  const probe = doc.createElement("span");
  probe.style.color = `var(--${variable})`;
  probe.hidden = true;
  doc.body.appendChild(probe);
  const color = getComputedStyle(probe).color;
  probe.remove();
  // Under a test DOM no stylesheet is applied, and nothing resolves.
  if (color === "" || color.includes("var(")) return null;
  const canvas = doc.createElement("canvas");
  canvas.width = 1;
  canvas.height = 1;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (context === null) return null;
  context.clearRect(0, 0, 1, 1);
  context.fillStyle = color;
  context.fillRect(0, 0, 1, 1);
  const [red, green, blue, alpha] = context.getImageData(0, 0, 1, 1).data;
  return formatRgba(red, green, blue, alpha);
}

/** The hex ``--<variable>`` resolves to now, or null where the page has no styles (a test DOM). ``revision`` is the
 *  picker's: a new one, or a new stylesheet on the page, reads every colour again. */
export function resolvedColor(variable: string, revision: number, doc: Document = document): string | null {
  const key = `${revision}|${doc.styleSheets.length}|${doc.documentElement.getAttribute("data-ui-theme") ?? ""}`;
  if (key !== cacheKey) {
    cache.clear();
    cacheKey = key;
  }
  if (!cache.has(variable)) cache.set(variable, measure(doc, variable));
  return cache.get(variable) ?? null;
}

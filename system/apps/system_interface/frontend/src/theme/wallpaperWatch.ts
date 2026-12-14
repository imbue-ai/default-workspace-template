/**
 * Keeps the page's reading of its wallpaper (wallpaperReading.ts) current: the root element says which ink the names
 * over the wallpaper wear and which cast, and the desktop's tokens (theme/default.css) turn that into a colour
 * and a cast. A theme that sets those tokens itself keeps its own look.
 *
 * The reading is taken from what the wallpaper's element actually paints (its computed images over its colour), so a
 * chosen wallpaper, the default one, a theme's, and the workspace colour's are all read the same way. It is taken
 * when the element's painting changes, never on a drag or a resize, and the last one is remembered so a reload wears
 * it at once. A remembered reading is only the first paint: the picture is read again once per load, since a file
 * replaced under the same name paints the same address.
 */

import {
  DEFAULT_WALLPAPER_READING,
  READING_HEIGHT,
  READING_WIDTH,
  WALLPAPER_CASTS,
  patchesOf,
  readingOf,
  type WallpaperReading,
} from "./wallpaperReading";

export const WALLPAPER_INK_ATTRIBUTE = "data-wallpaper-ink";
export const WALLPAPER_CAST_ATTRIBUTE = "data-wallpaper-cast";

const REMEMBERED_KEY = "si.wallpaperReading";
/** A computed colour with no opacity: a zero in the alpha place, which an opaque colour's last channel is not. */
const CLEAR_COLOR_PATTERN = /^rgba\(.*,\s*0\)$|\/\s*0\)$/;
const URL_PATTERN = /url\((?:"([^"]*)"|'([^']*)'|([^)]*))\)/g;

interface Remembered {
  readonly painting: string;
  readonly reading: WallpaperReading;
}

function wear(root: HTMLElement, reading: WallpaperReading): void {
  root.setAttribute(WALLPAPER_INK_ATTRIBUTE, reading.ink);
  root.setAttribute(WALLPAPER_CAST_ATTRIBUTE, reading.cast);
}

function remembered(): Remembered | null {
  try {
    const parsed = JSON.parse(localStorage.getItem(REMEMBERED_KEY) ?? "null") as Remembered | null;
    const reading = parsed?.reading;
    if (typeof parsed?.painting !== "string" || reading === undefined) return null;
    if (reading.ink !== "dark" && reading.ink !== "light") return null;
    if (!WALLPAPER_CASTS.includes(reading.cast)) return null;
    return parsed;
  } catch {
    return null;
  }
}

function remember(value: Remembered): void {
  try {
    localStorage.setItem(REMEMBERED_KEY, JSON.stringify(value));
  } catch {
    // Storage is full or off: the reading is taken again on the next load.
  }
}

/** The addresses of the images a computed `background-image` names, topmost first. */
export function imageUrlsOf(backgroundImage: string): string[] {
  return [...backgroundImage.matchAll(URL_PATTERN)].map((match) => match[1] ?? match[2] ?? match[3] ?? "");
}

function loadImage(url: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => resolve(null);
    image.src = url;
  });
}

/** The first of the images that loads, as the element shows it: a missing one lets the next show through. */
async function firstLoaded(urls: readonly string[]): Promise<HTMLImageElement | null> {
  for (const url of urls) {
    const image = await loadImage(url);
    if (image !== null && image.naturalWidth > 0) return image;
  }
  return null;
}

/** Reads a wallpaper drawn to cover the reading size over its colour; null when the pixels cannot be read. */
function read(image: HTMLImageElement | null, color: string): WallpaperReading | null {
  const canvas = document.createElement("canvas");
  canvas.width = READING_WIDTH;
  canvas.height = READING_HEIGHT;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (context === null) return null;
  try {
    context.fillStyle = color;
    context.fillRect(0, 0, READING_WIDTH, READING_HEIGHT);
    if (image !== null) {
      const scale = Math.max(READING_WIDTH / image.naturalWidth, READING_HEIGHT / image.naturalHeight);
      const width = image.naturalWidth * scale;
      const height = image.naturalHeight * scale;
      context.drawImage(image, (READING_WIDTH - width) / 2, (READING_HEIGHT - height) / 2, width, height);
    }
    const pixels = context.getImageData(0, 0, READING_WIDTH, READING_HEIGHT).data;
    return readingOf(patchesOf(pixels, READING_WIDTH, READING_HEIGHT));
  } catch (error) {
    console.warn("[si] could not read the wallpaper", error);
    return null;
  }
}

/** Whether a computed colour paints nothing. */
export function isClearColor(color: string): boolean {
  return color === "transparent" || CLEAR_COLOR_PATTERN.test(color);
}

/** The colour that shows where the element's images do not cover: its own, or the nearest one painted behind it. */
function colorBehind(element: HTMLElement): string {
  for (let current: HTMLElement | null = element; current !== null; current = current.parentElement) {
    const color = getComputedStyle(current).backgroundColor;
    if (!isClearColor(color)) return color;
  }
  return "transparent";
}

export interface WallpaperWatch {
  /** Look at what the wallpaper's element paints now, and read it if that changed. */
  readonly check: () => void;
  readonly stop: () => void;
}

/**
 * Watch the wallpaper the element paints and keep the root's reading of it. The caller checks when it changes the
 * element's own wallpaper; a stylesheet that finishes loading (a theme, the workspace colour) is checked here, since
 * it can change the default wallpaper without the element being touched.
 */
export function watchWallpaper(area: HTMLElement, root: HTMLElement = document.documentElement): WallpaperWatch {
  let painting: string | null = null;
  let turn = 0;
  let isStopped = false;

  function check(): void {
    if (isStopped) return;
    const style = getComputedStyle(area);
    const color = colorBehind(area);
    const next = `${style.backgroundImage} over ${color}`;
    if (next === painting) return;
    painting = next;
    const mine = ++turn;
    const kept = remembered();
    if (kept !== null && kept.painting === next) wear(root, kept.reading);
    const urls = imageUrlsOf(style.backgroundImage);
    // A painting with no picture in it that is not a plain colour is a gradient, which cannot be drawn to read.
    if (urls.length === 0 && style.backgroundImage !== "none") {
      wear(root, DEFAULT_WALLPAPER_READING);
      return;
    }
    void firstLoaded(urls).then((image) => {
      if (mine !== turn || isStopped) return;
      // A picture that did not load is not what the wallpaper looks like: its reading is not kept.
      const reading = image === null && urls.length > 0 ? null : read(image, color);
      wear(root, reading ?? DEFAULT_WALLPAPER_READING);
      if (reading !== null) remember({ painting: next, reading });
    });
  }

  function onLoad(event: Event): void {
    if (event.target instanceof HTMLLinkElement) check();
  }

  const kept = remembered();
  if (kept !== null) wear(root, kept.reading);
  // A stylesheet's load does not bubble, so it is caught on the way down.
  document.addEventListener("load", onLoad, true);
  check();
  return {
    check,
    stop: () => {
      isStopped = true;
      document.removeEventListener("load", onLoad, true);
    },
  };
}

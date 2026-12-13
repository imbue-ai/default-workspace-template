import { describe, expect, it } from "vitest";
import { READING_HEIGHT, READING_WIDTH, patchesOf, readingOf, type WallpaperPatch } from "./wallpaperReading";
import { imageUrlsOf } from "./wallpaperWatch";

/** A wallpaper at the reading size, each pixel's grey (0..255) given by its place. */
function wallpaper(greyAt: (x: number, y: number) => number): Uint8ClampedArray {
  const pixels = new Uint8ClampedArray(READING_WIDTH * READING_HEIGHT * 4);
  for (let y = 0; y < READING_HEIGHT; y++) {
    for (let x = 0; x < READING_WIDTH; x++) {
      const i = (y * READING_WIDTH + x) * 4;
      pixels[i] = pixels[i + 1] = pixels[i + 2] = greyAt(x, y);
      pixels[i + 3] = 255;
    }
  }
  return pixels;
}

function read(greyAt: (x: number, y: number) => number) {
  return readingOf(patchesOf(wallpaper(greyAt), READING_WIDTH, READING_HEIGHT));
}

describe("readingOf", () => {
  it("wears dark ink with no cast on a flat light wallpaper, and light ink with none on a flat dark one", () => {
    expect(read(() => 240)).toEqual({ ink: "dark", cast: "none" });
    expect(read(() => 20)).toEqual({ ink: "light", cast: "none" });
  });

  it("wears dark ink on mid grey, where it out-reads light ink", () => {
    expect(read(() => 128)).toEqual({ ink: "dark", cast: "none" });
  });

  it("wears one ink everywhere, light, when part of the wallpaper is dark, over the deeper drop the light part then needs", () => {
    // A flat light wallpaper with its left third dark: dark ink would vanish there, and light ink over the light
    // two thirds is short of readable, so flat as it is the names keep their cast.
    expect(read((x) => (x < READING_WIDTH / 3 ? 20 : 240))).toEqual({ ink: "light", cast: "deeper" });
  });

  it("keeps a gentle gradient on the soft drop", () => {
    // Light enough for dark ink throughout, with a slope a name-sized patch can see.
    expect(read((x) => 150 + (x / READING_WIDTH) * 100 + (x % 6) * 4)).toEqual({ ink: "dark", cast: "drop" });
  });

  it("climbs past the drop on a wallpaper full of fine detail, further as the ink gets harder to read", () => {
    const checker = (dark: number, light: number) => (x: number, y: number) => ((x + y) % 2 === 0 ? dark : light);
    // Light ink reads about 4.4:1 against the lighter squares, then about 1.9:1, then about 1.25:1.
    expect(read(checker(20, 120))).toEqual({ ink: "light", cast: "deeper" });
    expect(read(checker(40, 190))).toEqual({ ink: "light", cast: "deepest" });
    expect(read(checker(30, 230)).cast).toBe("edged");
  });

  it("stops at the deepest drop, with no rim, on bold shapes however hard the ink is to read on them", () => {
    // Stripes eight pixels wide: as stark as the hardest checker, and broad next to a letter's strokes.
    expect(read((x) => (Math.floor(x / 8) % 2 === 0 ? 30 : 230)).cast).toBe("deepest");
  });

  it("climbs one step, and no further, on a wallpaper that is not busy but hard to read the ink on", () => {
    // Light ink over a broad light area: a deeper drop helps, and a rim there would only look harsh.
    expect(read((x) => (x < READING_WIDTH / 3 ? 20 : 250)).cast).toBe("deeper");
  });

  it("reads the default for a wallpaper with no patches", () => {
    const none: WallpaperPatch[] = [];
    expect(readingOf(none)).toEqual({ ink: "light", cast: "drop" });
  });
});

describe("imageUrlsOf", () => {
  it("lists the images a computed background names, topmost first", () => {
    expect(
      imageUrlsOf('url("http://h/wallpapers/user/a%20b.jpg"), url("http://h/_static/desktop_wallpaper.svg")'),
    ).toEqual(["http://h/wallpapers/user/a%20b.jpg", "http://h/_static/desktop_wallpaper.svg"]);
    expect(imageUrlsOf("none")).toEqual([]);
  });
});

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
    expect(read(() => 240)).toEqual({ ink: "dark", texture: "calm" });
    expect(read(() => 20)).toEqual({ ink: "light", texture: "calm" });
  });

  it("wears dark ink on mid grey, where it out-reads light ink", () => {
    expect(read(() => 128)).toEqual({ ink: "dark", texture: "calm" });
  });

  it("wears one ink everywhere, light, when part of the wallpaper is dark, and keeps the soft drop it then needs", () => {
    // A flat light wallpaper with its left third dark: dark ink would vanish there, and light ink over the light
    // two thirds is short of readable, so flat as it is the names keep their cast.
    expect(read((x) => (x < READING_WIDTH / 3 ? 20 : 240))).toEqual({ ink: "light", texture: "plain" });
  });

  it("calls a wallpaper full of fine detail busy, and a gentle gradient plain", () => {
    expect(read((x, y) => ((x + y) % 2 === 0 ? 30 : 230)).texture).toBe("busy");
    // Light enough for dark ink throughout, with a slope a name-sized patch can see.
    expect(read((x) => 150 + (x / READING_WIDTH) * 100 + (x % 6) * 4)).toEqual({ ink: "dark", texture: "plain" });
  });

  it("reads the default for a wallpaper with no patches", () => {
    const none: WallpaperPatch[] = [];
    expect(readingOf(none)).toEqual({ ink: "light", texture: "plain" });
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

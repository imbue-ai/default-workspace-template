// @vitest-environment jsdom
import "../testing/dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { DEFAULT_WALLPAPER_READING } from "./wallpaperReading";
import { WALLPAPER_CAST_ATTRIBUTE, WALLPAPER_INK_ATTRIBUTE, isClearColor, watchWallpaper } from "./wallpaperWatch";

describe("isClearColor", () => {
  it("takes a colour with no opacity as clear, however it is written", () => {
    expect(isClearColor("transparent")).toBe(true);
    expect(isClearColor("rgba(0, 0, 0, 0)")).toBe(true);
    expect(isClearColor("color(srgb 1 1 1 / 0)")).toBe(true);
  });

  it("takes an opaque colour whose last channel is zero as painted", () => {
    expect(isClearColor("rgb(255, 200, 0)")).toBe(false);
    expect(isClearColor("rgb(0, 0, 0)")).toBe(false);
    expect(isClearColor("rgba(255, 200, 0, 0.5)")).toBe(false);
    expect(isClearColor("color(srgb 1 1 0 / 0.5)")).toBe(false);
  });
});

describe("watchWallpaper", () => {
  let area: HTMLElement;
  let root: HTMLElement;

  beforeEach(() => {
    localStorage.clear();
    area = document.createElement("div");
    root = document.createElement("div");
    document.body.append(area);
  });

  afterEach(() => {
    area.remove();
  });

  it("wears the default reading over a gradient, which cannot be read, and does not remember it", () => {
    area.style.backgroundImage = "linear-gradient(red, blue)";
    const watch = watchWallpaper(area, root);
    expect(root.getAttribute(WALLPAPER_INK_ATTRIBUTE)).toBe(DEFAULT_WALLPAPER_READING.ink);
    expect(root.getAttribute(WALLPAPER_CAST_ATTRIBUTE)).toBe(DEFAULT_WALLPAPER_READING.cast);
    expect(localStorage.length).toBe(0);
    watch.stop();
  });

  it("reads nothing more once stopped", () => {
    const watch = watchWallpaper(area, root);
    watch.stop();
    root.removeAttribute(WALLPAPER_INK_ATTRIBUTE);
    area.style.backgroundImage = "linear-gradient(red, blue)";
    watch.check();
    expect(root.hasAttribute(WALLPAPER_INK_ATTRIBUTE)).toBe(false);
  });
});

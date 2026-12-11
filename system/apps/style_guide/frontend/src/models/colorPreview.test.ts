// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { ColorPreview, KEY_PROPERTIES, normalizeHex } from "./colorPreview";
import { formatRgba } from "./resolvedColor";

afterEach(() => {
  for (const property of KEY_PROPERTIES) document.documentElement.style.removeProperty(property);
});

describe("normalizeHex", () => {
  it("takes a six-digit hex with or without its hash, in either case, and nothing else", () => {
    expect(normalizeHex("#1F3A6B")).toBe("#1f3a6b");
    expect(normalizeHex(" 1f3a6b ")).toBe("#1f3a6b");
    for (const text of ["", "#12", "#1f3a6", "#1f3a6bff", "navy", "#gggggg"])
      expect(normalizeHex(text), text).toBeNull();
  });
});

describe("ColorPreview", () => {
  it("sets every key property on a pick, keeps a readable pick as it is, and removes them all on reset", () => {
    const preview = new ColorPreview();
    expect(preview.pick("nope")).toBe(false);
    expect(preview.revision).toBe(0);

    expect(preview.pick("#1f3a6b")).toBe(true);
    const style = document.documentElement.style;
    expect(KEY_PROPERTIES).toHaveLength(22);
    for (const property of KEY_PROPERTIES) expect(style.getPropertyValue(property), property).not.toBe("");
    expect(style.getPropertyValue("--color-key-primary")).toBe("#1f3a6b");
    expect(preview.movedTo).toBeNull();
    expect(preview.revision).toBe(1);

    preview.reset();
    for (const property of KEY_PROPERTIES) expect(style.getPropertyValue(property), property).toBe("");
    expect(preview.picked).toBeNull();
    expect(preview.revision).toBe(2);
  });

  it("names the primary the recipe moved a pick to", () => {
    const preview = new ColorPreview();
    preview.pick("#4fa2c0");
    expect(preview.movedTo).toMatch(/^#[0-9a-f]{6}$/);
    expect(preview.movedTo).not.toBe("#4fa2c0");
    expect(document.documentElement.style.getPropertyValue("--color-key-primary")).toBe(preview.movedTo);
  });
});

describe("formatRgba", () => {
  it("writes an opaque colour as its hex and a see-through one with its alpha", () => {
    expect(formatRgba(73, 34, 34, 255)).toBe("#492222");
    expect(formatRgba(37, 33, 26, 102)).toBe("#25211a at 40%");
  });
});

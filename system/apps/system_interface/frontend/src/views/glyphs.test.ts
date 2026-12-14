// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { STANDARD_WINDOW_SETTINGS } from "../model/records";
import { appRecord } from "../testing/records";
import { previewOutlineGlyph, windowGlyph } from "./glyphs";

function outlineOf(markup: string): SVGRectElement {
  const svg = new DOMParser().parseFromString(markup, "image/svg+xml").documentElement;
  const rect = svg.querySelector("rect");
  if (rect === null) throw new Error("no outline");
  return rect as unknown as SVGRectElement;
}

describe("previewOutlineGlyph", () => {
  it("draws the tile's own square as a line inside it, so it takes the room an icon would and no more", () => {
    const rect = outlineOf(previewOutlineGlyph(20));
    const width = Number(rect.getAttribute("stroke-width"));
    const x = Number(rect.getAttribute("x"));
    const side = Number(rect.getAttribute("width"));
    expect(x).toBeCloseTo(width / 2);
    expect(x + side + width / 2).toBeCloseTo(216);
    // The outer edge of the line keeps the tile's 32 per cent corner.
    expect(Number(rect.getAttribute("rx")) + width / 2).toBeCloseTo(216 * 0.32);
  });

  it("dashes the line evenly round its length with rounded ends", () => {
    const rect = outlineOf(previewOutlineGlyph(48));
    expect(rect.getAttribute("stroke-linecap")).toBe("round");
    expect(rect.getAttribute("pathLength")).toBe("12");
    const [dash, gap] = (rect.getAttribute("stroke-dasharray") ?? "").split(" ").map(Number);
    expect(dash + gap).toBeCloseTo(1);
  });
});

describe("windowGlyph", () => {
  it("is a preview frame's outline, and any other app's own glyph", () => {
    const preview = appRecord("inbox-sketch", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "preview" } });
    expect(windowGlyph(preview, 20)).toContain("data-preview-outline");
    for (const app of [appRecord("docs"), undefined]) {
      expect(windowGlyph(app, 20)).not.toContain("data-preview-outline");
    }
  });
});

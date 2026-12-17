// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import { afterEach, describe, expect, it } from "vitest";
import { qrDrawing, tourQr } from "./TourQr";

afterEach(() => unmountViews());

/** The dark modules of a drawing, as ``column,row`` names. */
function darkModules(path: string): Set<string> {
  return new Set([...path.matchAll(/M(\d+) (\d+)h1v1h-1z/g)].map((module) => `${module[1]},${module[2]}`));
}

describe("qrDrawing", () => {
  it("draws a code with its three finder patterns, every dark module a unit square inside it", () => {
    const { count, path } = qrDrawing("https://example.com/workspace");
    // A code is 21 modules across at its smallest and grows by four a version.
    expect(count).toBeGreaterThanOrEqual(21);
    expect((count - 21) % 4).toBe(0);
    const dark = darkModules(path);
    expect(path.replace(/M\d+ \d+h1v1h-1z/g, "")).toBe("");
    for (const name of dark) {
      const [column, row] = name.split(",").map(Number);
      expect(column).toBeLessThan(count);
      expect(row).toBeLessThan(count);
    }
    // A finder pattern: a dark 7x7 frame round a light ring round a dark 3x3 middle, in three of the corners.
    for (const [left, top] of [
      [0, 0],
      [count - 7, 0],
      [0, count - 7],
    ]) {
      for (let row = 0; row < 7; row += 1) {
        for (let column = 0; column < 7; column += 1) {
          const isFrame = row === 0 || row === 6 || column === 0 || column === 6;
          const isMiddle = row >= 2 && row <= 4 && column >= 2 && column <= 4;
          expect(dark.has(`${left + column},${top + row}`), `${left + column},${top + row}`).toBe(isFrame || isMiddle);
        }
      }
    }
  });

  it("draws different links differently, and the same link the same way each time it is asked", () => {
    const first = qrDrawing("https://example.com/one");
    expect(qrDrawing("https://example.com/one")).toBe(first);
    expect(qrDrawing("https://example.com/two").path).not.toBe(first.path);
    // A longer link needs a bigger code.
    expect(qrDrawing(`https://example.com/${"long/".repeat(40)}`).count).toBeGreaterThan(first.count);
  });
});

describe("tourQr", () => {
  it("draws the code on its tile, named for someone who cannot see it, and says which link it is for", () => {
    mountView(() => tourQr("https://example.com/workspace", "QR code that opens this workspace"));
    const tile = document.querySelector<HTMLElement>("[data-tour-qr]");
    expect(tile?.getAttribute("data-tour-qr")).toBe("https://example.com/workspace");
    // The stylesheet keeps the tile light and the code dark whatever the workspace wears.
    expect(tile?.classList.contains("tour-qr")).toBe(true);
    const code = tile?.querySelector("svg");
    expect(code?.getAttribute("role")).toBe("img");
    expect(code?.getAttribute("aria-label")).toBe("QR code that opens this workspace");
    const { count, path } = qrDrawing("https://example.com/workspace");
    expect(code?.getAttribute("viewBox")).toBe(`0 0 ${count} ${count}`);
    expect(code?.querySelector("path")?.getAttribute("d")).toBe(path);
  });
});

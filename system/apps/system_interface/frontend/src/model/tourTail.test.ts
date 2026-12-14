import { describe, expect, it } from "vitest";
import { TOUR_OUTLINE_PX, TOUR_TAIL_HALF_WIDTH_PX, TOUR_TAIL_LENGTH_PX, tourTail } from "./tourTail";

const BUBBLE = { width: 360, height: 160 };

/** A ``clip-path`` polygon's corners, as numbers. */
function corners(clip: string): [number, number][] {
  const inside = /^polygon\((.*)\)$/.exec(clip)?.[1] ?? "";
  return inside.split(", ").map((corner) => {
    const [x, y] = corner.split(" ").map((length) => Number.parseFloat(length));
    return [x, y];
  });
}

function bounds(points: [number, number][]): { minX: number; maxX: number; minY: number; maxY: number } {
  const xs = points.map(([x]) => x);
  const ys = points.map(([, y]) => y);
  return { minX: Math.min(...xs), maxX: Math.max(...xs), minY: Math.min(...ys), maxY: Math.max(...ys) };
}

describe("tourTail", () => {
  it("puts the tail's box over the edge of the bubble that faces the target, centred on the offset", () => {
    // A card below its target points up from its top edge, and so on round. The box overlaps the bubble's outline
    // by its width, so the tail's strokes run through it.
    const below = tourTail("below", 100, BUBBLE);
    expect([below.left, below.top, below.width, below.height]).toEqual([87, -13, 26, 15]);
    expect(below.top + below.height).toBe(TOUR_OUTLINE_PX);
    const above = tourTail("above", 100, BUBBLE);
    expect([above.left, above.top, above.width, above.height]).toEqual([87, 158, 26, 15]);
    const right = tourTail("right", 60, BUBBLE);
    expect([right.left, right.top, right.width, right.height]).toEqual([-13, 47, 15, 26]);
    expect(right.left + right.width).toBe(TOUR_OUTLINE_PX);
    const left = tourTail("left", 60, BUBBLE);
    expect([left.left, left.top, left.width, left.height]).toEqual([358, 47, 15, 26]);
  });

  it("says where the bubble's middle is from the tail's own corner, so its outline is cut from the bubble's sheet", () => {
    for (const side of ["below", "above", "right", "left"] as const) {
      const tail = tourTail(side, 80, BUBBLE);
      expect([tail.left + tail.centreX, tail.top + tail.centreY]).toEqual([180, 80]);
    }
  });

  it("points its tip away from the bubble, as far out as the tail is long, on the tail's middle", () => {
    const tipOf = (side: "below" | "above" | "right" | "left"): [number, number] => {
      const tail = tourTail(side, 100, BUBBLE);
      const [, tip] = corners(tail.fillClip);
      return [tail.left + tip[0], tail.top + tip[1]];
    };
    // The fill's tip is where the strokes' middle lines meet: a stroke's half-width short of the tail's length.
    const reach = TOUR_TAIL_LENGTH_PX - TOUR_OUTLINE_PX / 2;
    expect(tipOf("below")).toEqual([100, -reach]);
    expect(tipOf("above")).toEqual([100, 160 + reach]);
    expect(tipOf("right")).toEqual([-reach, 100]);
    expect(tipOf("left")).toEqual([360 + reach, 100]);
  });

  it("keeps both shapes inside the tail's box, the outline round the fill, both from inside the bubble's outline", () => {
    for (const side of ["below", "above", "right", "left"] as const) {
      const tail = tourTail(side, 100, BUBBLE);
      const fill = bounds(corners(tail.fillClip));
      const outline = bounds(corners(tail.outlineClip));
      expect(corners(tail.fillClip)).toHaveLength(3);
      expect(corners(tail.outlineClip)).toHaveLength(6);
      expect(outline.minX).toBeGreaterThanOrEqual(0);
      expect(outline.minY).toBeGreaterThanOrEqual(0);
      expect(outline.maxX).toBeLessThanOrEqual(tail.width);
      expect(outline.maxY).toBeLessThanOrEqual(tail.height);
      expect(fill.minX).toBeGreaterThanOrEqual(outline.minX);
      expect(fill.maxX).toBeLessThanOrEqual(outline.maxX);
      expect(fill.minY).toBeGreaterThanOrEqual(outline.minY);
      expect(fill.maxY).toBeLessThanOrEqual(outline.maxY);
      // Along the bubble's edge the fill is wider than the tail's own base: it starts at the outline's inner edge,
      // where the slanted strokes stand further apart.
      const along = side === "below" || side === "above" ? fill.maxX - fill.minX : fill.maxY - fill.minY;
      expect(along).toBeGreaterThan(2 * TOUR_TAIL_HALF_WIDTH_PX);
      expect(along).toBeLessThan(tail.width + tail.height);
    }
  });
});

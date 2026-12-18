import { describe, expect, it } from "vitest";
import {
  TOUR_OUTLINE_PX,
  TOUR_TAIL_HALF_WIDTH_PX,
  TOUR_TAIL_LENGTH_PX,
  type TourBox,
  type TourTail,
  tourTail,
} from "./tourTail";

const BUBBLE = { width: 360, height: 160 };

/** A ``clip-path`` polygon's corners, as numbers. */
function corners(clip: string): [number, number][] {
  const inside = /^polygon\((.*)\)$/.exec(clip)?.[1] ?? "";
  return inside.split(", ").map((corner) => {
    const [x, y] = corner.split(" ").map((length) => Number.parseFloat(length));
    return [x, y];
  });
}

/** The fill's corners, in the tail's box: its own box is offset from the tail's. */
function fillCorners(tail: TourTail): [number, number][] {
  return corners(tail.fillClip).map(([x, y]) => [x + tail.fill.left, y + tail.fill.top]);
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
      const [, tip] = fillCorners(tail);
      return [tail.left + tip[0], tail.top + tip[1]];
    };
    // The fill's tip is where the strokes' middle lines meet: a stroke's half-width short of the tail's length.
    const reach = TOUR_TAIL_LENGTH_PX - TOUR_OUTLINE_PX / 2;
    expect(tipOf("below")).toEqual([100, -reach]);
    expect(tipOf("above")).toEqual([100, 160 + reach]);
    expect(tipOf("right")).toEqual([-reach, 100]);
    expect(tipOf("left")).toEqual([360 + reach, 100]);
  });

  it("keeps each shape inside its box, the outline round the fill along the edge and out to the tip", () => {
    for (const side of ["below", "above", "right", "left"] as const) {
      const tail = tourTail(side, 100, BUBBLE);
      const ownFill = bounds(corners(tail.fillClip));
      const fill = bounds(fillCorners(tail));
      const outline = bounds(corners(tail.outlineClip));
      expect(corners(tail.fillClip)).toHaveLength(3);
      expect(corners(tail.outlineClip)).toHaveLength(6);
      expect(outline.minX).toBeGreaterThanOrEqual(0);
      expect(outline.minY).toBeGreaterThanOrEqual(0);
      expect(outline.maxX).toBeLessThanOrEqual(tail.width);
      expect(outline.maxY).toBeLessThanOrEqual(tail.height);
      expect(ownFill.minX).toBeGreaterThanOrEqual(0);
      expect(ownFill.minY).toBeGreaterThanOrEqual(0);
      expect(ownFill.maxX).toBeLessThanOrEqual(tail.fill.width);
      expect(ownFill.maxY).toBeLessThanOrEqual(tail.fill.height);
      const isAlongX = side === "below" || side === "above";
      expect(isAlongX ? fill.minX : fill.minY).toBeGreaterThanOrEqual(isAlongX ? outline.minX : outline.minY);
      expect(isAlongX ? fill.maxX : fill.maxY).toBeLessThanOrEqual(isAlongX ? outline.maxX : outline.maxY);
      if (side === "below") expect(fill.minY).toBeGreaterThanOrEqual(outline.minY);
      if (side === "above") expect(fill.maxY).toBeLessThanOrEqual(outline.maxY);
      if (side === "right") expect(fill.minX).toBeGreaterThanOrEqual(outline.minX);
      if (side === "left") expect(fill.maxX).toBeLessThanOrEqual(outline.maxX);
      // Along the bubble's edge the fill is wider than the tail's own base: its base is inside the bubble's outline,
      // where the slanted strokes' middle lines stand further apart.
      const along = isAlongX ? fill.maxX - fill.minX : fill.maxY - fill.minY;
      expect(along).toBeGreaterThan(2 * TOUR_TAIL_HALF_WIDTH_PX);
      expect(along).toBeLessThan(tail.width + tail.height);
    }
  });

  it("runs the fill a pixel past the inner edge of the bubble's outline, where the strokes and the tail's box stop", () => {
    // The outline's band is drawn on whole pixels and the fill at its exact place: a fill that stopped at the band's
    // inner edge would leave a faint line of the band across the tail's base wherever the card stands at a fraction
    // of a pixel. Past that edge the fill lies on the bubble's own surface, of its own colour. The tail's box, drawn
    // on whole pixels as the band is, still ends at that edge, so it cuts the strokes off where the band ends.
    for (const side of ["below", "above", "right", "left"] as const) {
      const tail = tourTail(side, 100, BUBBLE);
      /** How far into the bubble, from its outer edge, the corners reach (in the tail's box). */
      const depth = (points: [number, number][]): number => {
        const shape = bounds(points);
        if (side === "below") return tail.top + shape.maxY;
        if (side === "above") return BUBBLE.height - (tail.top + shape.minY);
        if (side === "right") return tail.left + shape.maxX;
        return BUBBLE.width - (tail.left + shape.minX);
      };
      const boxCorners = (box: TourBox): [number, number][] => [
        [box.left, box.top],
        [box.left + box.width, box.top + box.height],
      ];
      expect(depth(fillCorners(tail))).toBeGreaterThanOrEqual(TOUR_OUTLINE_PX + 1);
      expect(depth(boxCorners(tail.fill))).toBe(depth(fillCorners(tail)));
      expect(depth(corners(tail.outlineClip))).toBeCloseTo(TOUR_OUTLINE_PX);
      expect(depth(boxCorners({ left: 0, top: 0, width: tail.width, height: tail.height }))).toBe(TOUR_OUTLINE_PX);
    }
  });
});

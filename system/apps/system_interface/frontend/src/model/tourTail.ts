/**
 * The tail a tour card points at its target with (the new-onboarding spec, section 2.6), as a pure function of the
 * edge it leaves the card's bubble from: a small triangle joined to the bubble, drawn in the bubble's own outline so
 * the two read as one speech bubble. The bubble's outline is a band just inside its box; the tail is a box of its own
 * over that edge, ending at the band's inner edge, holding the outline's two strokes cut out of it, which run through
 * the band and out to the tip; under them, the fill covers the band where the tail joins, from a box of its own that
 * reaches a pixel further into the bubble. The outline's colour is a gradient turning about the bubble's middle, so
 * the tail says where that middle is from its own corner, and the strokes are cut from the same sheet as the band
 * they meet.
 */

import type { PopoverSide } from "@imbue/workspace-ui/src/components/popover";
import type { Size } from "./tourPlacement";

/** How far each side of its middle the tail joins the bubble's edge, and how far out its tip stands. */
export const TOUR_TAIL_HALF_WIDTH_PX = 10;
export const TOUR_TAIL_LENGTH_PX = 12;
/** The width of the bubble's outline, and of the tail's strokes. */
export const TOUR_OUTLINE_PX = 2;

export interface TourBox {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
}

/** The tail's box, from the bubble's top-left corner, and what is drawn in it. */
export interface TourTail extends TourBox {
  /** The fill's box, from the tail box's top-left corner. */
  readonly fill: TourBox;
  /** The two shapes, as ``clip-path`` polygons, each in its own box's coordinates. */
  readonly fillClip: string;
  readonly outlineClip: string;
  /** The bubble's middle, from the box's top-left corner. */
  readonly centreX: number;
  readonly centreY: number;
}

/** A point of the tail before it is turned to its edge: ``along`` the edge from the tail's middle, and ``out`` from
 *  the bubble's outer edge (negative inside it). */
type TailPoint = readonly [along: number, out: number];

/** Where the line through ``point`` with direction ``direction`` reaches ``out``, and where it crosses the tail's
 *  middle. */
function alongAt(point: TailPoint, direction: TailPoint, out: number): number {
  return point[0] + ((out - point[1]) / direction[1]) * direction[0];
}

function outAtMiddle(point: TailPoint, direction: TailPoint): number {
  return point[1] - (point[0] / direction[0]) * direction[1];
}

const HALF_STROKE = TOUR_OUTLINE_PX / 2;
const SLANT_LENGTH = Math.hypot(TOUR_TAIL_HALF_WIDTH_PX, TOUR_TAIL_LENGTH_PX);
/** Along the tail's left stroke, from the bubble's edge to the tip, and square to it, away from the tail. */
const SLANT: TailPoint = [TOUR_TAIL_HALF_WIDTH_PX / SLANT_LENGTH, TOUR_TAIL_LENGTH_PX / SLANT_LENGTH];
const OUTWARD: TailPoint = [-SLANT[1], SLANT[0]];
/** Where the left stroke's middle line leaves the middle of the bubble's outline, and that stroke's two sides. */
const STROKE_START: TailPoint = [-TOUR_TAIL_HALF_WIDTH_PX, -HALF_STROKE];
const OUTER_SIDE: TailPoint = [STROKE_START[0] + OUTWARD[0] * HALF_STROKE, STROKE_START[1] + OUTWARD[1] * HALF_STROKE];
const INNER_SIDE: TailPoint = [STROKE_START[0] - OUTWARD[0] * HALF_STROKE, STROKE_START[1] - OUTWARD[1] * HALF_STROKE];
/** The strokes run from the inner edge of the bubble's outline, so they cross the whole of its band. */
const OUTER_BASE = -alongAt(OUTER_SIDE, SLANT, -TOUR_OUTLINE_PX);
const INNER_BASE = -alongAt(INNER_SIDE, SLANT, -TOUR_OUTLINE_PX);
const OUTER_TIP = outAtMiddle(OUTER_SIDE, SLANT);
const INNER_TIP = outAtMiddle(INNER_SIDE, SLANT);
const MIDDLE_TIP = outAtMiddle(STROKE_START, SLANT);
/** How far past the band's inner edge the fill runs, onto the bubble's own surface. The band is drawn on whole pixels
 *  and the fill at its exact place, so a fill that stopped at the band's edge would, at a fractional position, fall
 *  up to half a pixel short of it and leave a faint line of the band across the tail's base. */
const FILL_OVERLAP = 1;
const FILL_DEPTH = TOUR_OUTLINE_PX + FILL_OVERLAP;
const FILL_BASE = -alongAt(STROKE_START, SLANT, -FILL_DEPTH);

/** The outline: the two strokes as one shape, out along their outer sides and back along their inner ones. */
const OUTLINE_POINTS: readonly TailPoint[] = [
  [-OUTER_BASE, -TOUR_OUTLINE_PX],
  [0, OUTER_TIP],
  [OUTER_BASE, -TOUR_OUTLINE_PX],
  [INNER_BASE, -TOUR_OUTLINE_PX],
  [0, INNER_TIP],
  [-INNER_BASE, -TOUR_OUTLINE_PX],
];
/** The fill: the triangle between the strokes' middle lines, so the strokes cover its edges, its base on the bubble's
 *  surface. */
const FILL_POINTS: readonly TailPoint[] = [
  [-FILL_BASE, -FILL_DEPTH],
  [0, MIDDLE_TIP],
  [FILL_BASE, -FILL_DEPTH],
];

/** The tail's box, whole pixels: this far each side of its middle along the edge, and this far out of the bubble.
 *  Its edge inside the bubble is the band's inner edge, which it is drawn on whole pixels with, so it cuts the strokes
 *  off where the band ends. */
const REACH_ALONG = Math.ceil(OUTER_BASE);
const REACH_OUT = Math.ceil(OUTER_TIP);
const BOX_ALONG = 2 * REACH_ALONG;
const BOX_ACROSS = REACH_OUT + TOUR_OUTLINE_PX;

function polygon(
  points: readonly TailPoint[],
  turn: (point: TailPoint) => readonly [number, number],
  from: TourBox,
): string {
  const corners = points.map((point) => {
    const [x, y] = turn(point);
    return `${(x - from.left).toFixed(2)}px ${(y - from.top).toFixed(2)}px`;
  });
  return `polygon(${corners.join(", ")})`;
}

/**
 * The tail of a bubble of ``bubble``'s size whose card sits on ``side`` of its target, ``offset`` px along the edge
 * that faces the target: a card below its target has its tail on its top edge, pointing up, and so on round.
 */
export function tourTail(side: PopoverSide, offset: number, bubble: Size): TourTail {
  const isAlongX = side === "below" || side === "above";
  const left = isAlongX ? offset - REACH_ALONG : side === "right" ? -REACH_OUT : bubble.width - TOUR_OUTLINE_PX;
  const top = !isAlongX ? offset - REACH_ALONG : side === "below" ? -REACH_OUT : bubble.height - TOUR_OUTLINE_PX;
  // A tail on the top or left edge points toward the box's start, so its tip is at that end of the box.
  const across = ([, out]: TailPoint): number =>
    side === "below" || side === "right" ? REACH_OUT - out : out + TOUR_OUTLINE_PX;
  const turn = (point: TailPoint): readonly [number, number] =>
    isAlongX ? [point[0] + REACH_ALONG, across(point)] : [across(point), point[0] + REACH_ALONG];
  const box: TourBox = {
    left: 0,
    top: 0,
    width: isAlongX ? BOX_ALONG : BOX_ACROSS,
    height: isAlongX ? BOX_ACROSS : BOX_ALONG,
  };
  // The fill's box is the tail's, run on into the bubble: past the box's start where the bubble lies there.
  const fillStart = side === "above" || side === "left" ? -FILL_OVERLAP : 0;
  const fill: TourBox = isAlongX
    ? { left: 0, top: fillStart, width: box.width, height: box.height + FILL_OVERLAP }
    : { left: fillStart, top: 0, width: box.width + FILL_OVERLAP, height: box.height };
  return {
    left,
    top,
    width: box.width,
    height: box.height,
    fill,
    fillClip: polygon(FILL_POINTS, turn, fill),
    outlineClip: polygon(OUTLINE_POINTS, turn, box),
    centreX: bubble.width / 2 - left,
    centreY: bubble.height / 2 - top,
  };
}

/**
 * The path of the agent's character as it flies from a page into the avatar (``shell:avatar-flight``), as the
 * onboarding prototype flies it: its middle follows a quadratic Bezier curve from where the page drew it to the
 * avatar, the control point halfway across and lifted above the higher end by a share of the way across, within
 * bounds; and it grows evenly to the avatar's size on the way. The curve is sampled at ``FLIGHT_SAMPLES`` points,
 * which an animation joins with straight steps.
 */

import type { PixelRect } from "./frames";

export const FLIGHT_SAMPLES = 25;
const LIFT_PER_ACROSS = 0.3;
const MIN_LIFT_PX = 90;
const MAX_LIFT_PX = 220;

/** Where the character is drawn at one point of its flight: the top-left corner of its drawing, which is laid out at
 *  the avatar's size, and how far that drawing is scaled. */
export interface FlightPoint {
  readonly x: number;
  readonly y: number;
  readonly scale: number;
}

/** How far above the higher end the curve's control point is lifted for a flight ``across`` pixels wide. */
export function flightLift(across: number): number {
  return Math.min(MAX_LIFT_PX, Math.max(MIN_LIFT_PX, Math.abs(across) * LIFT_PER_ACROSS));
}

/** The flight from ``from`` into ``to`` (the boxes the resting body is drawn in, in one coordinate space), from start
 *  to landing, ``FLIGHT_SAMPLES`` points evenly along the curve. */
export function flightPath(from: PixelRect, to: PixelRect): FlightPoint[] {
  const start = { x: from.x + from.width / 2, y: from.y + from.height / 2 };
  const end = { x: to.x + to.width / 2, y: to.y + to.height / 2 };
  const control = { x: (start.x + end.x) / 2, y: Math.min(start.y, end.y) - flightLift(end.x - start.x) };
  const startScale = from.width / to.width;
  const points: FlightPoint[] = [];
  for (let index = 0; index < FLIGHT_SAMPLES; index++) {
    const t = index / (FLIGHT_SAMPLES - 1);
    const middle = {
      x: (1 - t) ** 2 * start.x + 2 * (1 - t) * t * control.x + t ** 2 * end.x,
      y: (1 - t) ** 2 * start.y + 2 * (1 - t) * t * control.y + t ** 2 * end.y,
    };
    const scale = startScale + (1 - startScale) * t;
    points.push({ x: middle.x - (to.width * scale) / 2, y: middle.y - (to.height * scale) / 2, scale });
  }
  return points;
}

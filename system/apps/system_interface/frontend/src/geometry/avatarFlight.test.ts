import { describe, expect, it } from "vitest";
import { FLIGHT_SAMPLES, flightLift, flightPath } from "./avatarFlight";

/** A seat beside a chat message, where the page draws the character, and the floating avatar at the bottom right. */
const SEAT = { x: 312, y: 168, width: 19.2, height: 19.2 };
const AVATAR = { x: 1208, y: 692, width: 56, height: 56 };

function middleOf(point: { x: number; y: number; scale: number }, size: number): { x: number; y: number } {
  return { x: point.x + (size * point.scale) / 2, y: point.y + (size * point.scale) / 2 };
}

describe("the avatar flight's path", () => {
  it("starts on the page's drawing, at its size, and lands on the avatar at the avatar's", () => {
    const path = flightPath(SEAT, AVATAR);

    expect(path).toHaveLength(FLIGHT_SAMPLES);
    expect(path[0].x).toBeCloseTo(SEAT.x);
    expect(path[0].y).toBeCloseTo(SEAT.y);
    expect(path[0].scale).toBeCloseTo(19.2 / 56);
    const landing = path[FLIGHT_SAMPLES - 1];
    expect(landing.x).toBeCloseTo(AVATAR.x);
    expect(landing.y).toBeCloseTo(AVATAR.y);
    expect(landing.scale).toBeCloseTo(1);
  });

  it("grows evenly on the way", () => {
    const scales = flightPath(SEAT, AVATAR).map((point) => point.scale);
    const steps = scales.slice(1).map((scale, index) => scale - scales[index]);

    for (const step of steps) expect(step).toBeCloseTo(steps[0]);
  });

  it("rises above the higher end before it comes down to the avatar", () => {
    const path = flightPath(SEAT, AVATAR);
    const highest = Math.min(...path.map((point) => middleOf(point, 56).y));

    expect(highest).toBeLessThan(SEAT.y + SEAT.height / 2);
  });

  it("lifts its curve by a share of the way across, at least 90px and at most 220px", () => {
    expect(flightLift(100)).toBe(90);
    expect(flightLift(-500)).toBe(150);
    expect(flightLift(2000)).toBe(220);
  });
});

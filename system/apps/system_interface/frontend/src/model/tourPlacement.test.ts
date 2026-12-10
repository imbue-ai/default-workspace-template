import { describe, expect, it } from "vitest";
import {
  TOUR_EDGE,
  TOUR_GAP,
  placeBeside,
  placeBesideOrOver,
  placeByAvatar,
  placeUnderChrome,
  placeUpAndRightOf,
} from "./tourPlacement";

const VIEWPORT = { width: 1200, height: 800 };
const CARD = { width: 360, height: 160 };

describe("placeByAvatar", () => {
  it("puts the card's bottom-left corner at the avatar's top-right, inside the viewport", () => {
    const avatar = { left: 24, top: 700, width: 72, height: 72 };
    expect(placeByAvatar(avatar, CARD, VIEWPORT)).toEqual({ left: 24 + 72 + TOUR_GAP, top: 700 - 160, arrow: null });
    const atTheEdge = { left: 1100, top: 40, width: 72, height: 72 };
    const placed = placeByAvatar(atTheEdge, CARD, VIEWPORT);
    expect(placed.left).toBe(VIEWPORT.width - CARD.width - TOUR_EDGE);
    expect(placed.top).toBe(TOUR_EDGE);
  });

  it("falls to the bottom-left corner when there is no avatar on screen", () => {
    expect(placeByAvatar(null, CARD, VIEWPORT)).toEqual({ left: TOUR_EDGE, top: 800 - 160 - TOUR_EDGE, arrow: null });
  });
});

describe("placeBeside", () => {
  it("sits below a target with room under it, centred on it, with the arrow on its top edge", () => {
    const target = { left: 500, top: 100, width: 100, height: 40 };
    const placed = placeBeside(target, CARD, VIEWPORT);
    expect(placed.top).toBe(100 + 40 + TOUR_GAP);
    expect(placed.left).toBe(550 - 180);
    expect(placed.arrow).toEqual({ side: "below", offset: 180 });
  });

  it("sits above a target near the bottom, and beside one too tall for either", () => {
    const low = { left: 500, top: 740, width: 100, height: 40 };
    const above = placeBeside(low, CARD, VIEWPORT);
    expect(above.top).toBe(740 - TOUR_GAP - 160);
    expect(above.arrow?.side).toBe("above");

    const tall = { left: 100, top: 20, width: 300, height: 760 };
    const right = placeBeside(tall, CARD, VIEWPORT);
    expect(right.left).toBe(100 + 300 + TOUR_GAP);
    expect(right.arrow?.side).toBe("right");

    const tallAtRight = { left: 800, top: 20, width: 390, height: 760 };
    const left = placeBeside(tallAtRight, CARD, VIEWPORT);
    expect(left.left).toBe(800 - TOUR_GAP - 360);
    expect(left.arrow?.side).toBe("left");
  });

  it("goes below a target with room on no side, held inside the viewport", () => {
    const filling = { left: 20, top: 20, width: 1160, height: 760 };
    const placed = placeBeside(filling, CARD, VIEWPORT);
    expect(placed.arrow?.side).toBe("below");
    expect(placed.left).toBe(600 - 180);
    expect(placed.top).toBe(VIEWPORT.height - CARD.height - TOUR_EDGE);
  });
});

describe("placeBesideOrOver", () => {
  it("sits beside a window with room for it, trying right, left, above, then below, with the arrow at it", () => {
    const withRoomAllRound = { left: 400, top: 200, width: 400, height: 400 };
    expect(placeBesideOrOver(withRoomAllRound, CARD, VIEWPORT)).toEqual({
      left: 400 + 400 + TOUR_GAP,
      top: 400 - 80,
      arrow: { side: "right", offset: 80 },
    });

    const atTheRight = { left: 700, top: 200, width: 480, height: 400 };
    expect(placeBesideOrOver(atTheRight, CARD, VIEWPORT)).toEqual({
      left: 700 - TOUR_GAP - 360,
      top: 400 - 80,
      arrow: { side: "left", offset: 80 },
    });

    const wideInTheMiddle = { left: 20, top: 250, width: 1160, height: 200 };
    expect(placeBesideOrOver(wideInTheMiddle, CARD, VIEWPORT)).toEqual({
      left: 600 - 180,
      top: 250 - TOUR_GAP - 160,
      arrow: { side: "above", offset: 180 },
    });

    const wideAtTheTop = { left: 20, top: 20, width: 1160, height: 300 };
    expect(placeBesideOrOver(wideAtTheTop, CARD, VIEWPORT)).toEqual({
      left: 600 - 180,
      top: 20 + 300 + TOUR_GAP,
      arrow: { side: "below", offset: 180 },
    });
  });

  it("stands inside the right edge of a window with room on no side, centred on it, with no arrow", () => {
    // The agent's chat as it opens: most of the desktop, in the middle of it.
    const filling = { left: 60, top: 40, width: 1080, height: 720 };
    const placed = placeBesideOrOver(filling, CARD, VIEWPORT);
    expect(placed).toEqual({ left: 60 + 1080 - 360 - TOUR_GAP, top: 40 + 360 - 80, arrow: null });
    expect(placed.left).toBeGreaterThan(filling.left);
    expect(placed.left + CARD.width).toBeLessThan(filling.left + filling.width);
  });
});

describe("placeUpAndRightOf", () => {
  it("sits past the target's right end and above its top, over neither its row nor what is above it, with no arrow", () => {
    const field = { left: 8, top: 758, width: 288, height: 36 };
    const placed = placeUpAndRightOf(field, CARD, VIEWPORT);
    expect(placed).toEqual({ left: 8 + 288 + TOUR_GAP, top: 758 - TOUR_GAP - 160, arrow: null });
    expect(placed.top + CARD.height).toBeLessThan(field.top);
    expect(placed.left).toBeGreaterThan(field.left + field.width);
  });

  it("falls back to beside the target when the card fits neither past its right end nor above it", () => {
    const field = { left: 8, top: 758, width: 288, height: 36 };
    const narrow = { width: 600, height: 800 };
    expect(placeUpAndRightOf(field, CARD, narrow)).toEqual(placeBeside(field, CARD, narrow));
    const atTheTop = { left: 8, top: 6, width: 288, height: 36 };
    expect(placeUpAndRightOf(atTheTop, CARD, VIEWPORT)).toEqual(placeBeside(atTheTop, CARD, VIEWPORT));
  });
});

describe("placeUnderChrome", () => {
  it("sits at the top edge on the control's side with the arrow pointing up", () => {
    expect(placeUnderChrome("left", CARD, VIEWPORT)).toEqual({
      left: 160,
      top: TOUR_EDGE,
      arrow: { side: "below", offset: 40 },
    });
    expect(placeUnderChrome("right", CARD, VIEWPORT)).toEqual({
      left: 1200 - 360 - TOUR_EDGE,
      top: TOUR_EDGE,
      arrow: { side: "below", offset: 320 },
    });
  });
});

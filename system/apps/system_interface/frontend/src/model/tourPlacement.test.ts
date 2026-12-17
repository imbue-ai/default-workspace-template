import { describe, expect, it } from "vitest";
import {
  TOUR_EDGE,
  TOUR_GAP,
  TOUR_TAIL_INSET,
  guessChromeControl,
  isSameBox,
  placeAtAvatar,
  placeBeside,
  placeBesideOrOver,
  placeUnderChrome,
} from "./tourPlacement";

const VIEWPORT = { width: 1200, height: 800 };
const CARD = { width: 360, height: 160 };

describe("placeAtAvatar", () => {
  it("speaks from the avatar as a speech bubble: beside it, with the arrow's tail at it", () => {
    // The avatar's home, at the desktop's bottom-right: no room below it, so the card stands above it.
    const avatar = { left: 1100, top: 700, width: 72, height: 72 };
    const placed = placeAtAvatar(avatar, CARD, VIEWPORT);
    expect(placed).toEqual(placeBeside(avatar, CARD, VIEWPORT));
    expect(placed.top).toBe(700 - TOUR_GAP - 160);
    expect(placed.left).toBe(VIEWPORT.width - CARD.width - TOUR_EDGE);
    expect(placed.arrow).toEqual({ side: "above", offset: 1136 - placed.left });
  });

  it("falls to the bottom-left corner, with no arrow, when there is no avatar on screen", () => {
    expect(placeAtAvatar(null, CARD, VIEWPORT)).toEqual({ left: TOUR_EDGE, top: 800 - 160 - TOUR_EDGE, arrow: null });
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

describe("isSameBox", () => {
  it("holds for two boxes alike in every edge, and for none twice", () => {
    const box = { left: 1, top: 2, width: 3, height: 4 };
    expect(isSameBox(box, { ...box })).toBe(true);
    expect(isSameBox(box, { ...box, height: 5 })).toBe(false);
    expect(isSameBox(null, null)).toBe(true);
    expect(isSameBox(box, null)).toBe(false);
  });
});

/** A guessed chrome control: 28 px wide around ``centre``, spanning the 44 px bar above the frame. */
function guessedAt(centre: number): { left: number; top: number; width: number; height: number } {
  return { left: centre - 14, top: -44, width: 28, height: 44 };
}

describe("guessChromeControl", () => {
  it("takes each control at the right end of the Studio title bar where a Mac lays it out, from that end", () => {
    expect(guessChromeControl("share", true, 1200)).toEqual(guessedAt(1200 - 47));
    expect(guessChromeControl("settings", true, 1200)).toEqual(guessedAt(1200 - 108));
    expect(guessChromeControl("permissions", true, 1200)).toEqual(guessedAt(1200 - 108));
    expect(guessChromeControl("help", true, 1200)).toEqual(guessedAt(1200 - 140));
  });

  it("moves those controls left of the window buttons the chrome draws off a Mac", () => {
    expect(guessChromeControl("share", false, 1200)).toEqual(guessedAt(1200 - 47 - 112));
    expect(guessChromeControl("help", false, 1200)).toEqual(guessedAt(1200 - 140 - 112));
  });

  it("knows no place for the workspace switcher, which follows the account's name", () => {
    expect(guessChromeControl("workspace-switcher", true, 1200)).toBeNull();
    expect(guessChromeControl("workspace-switcher", false, 1200)).toBeNull();
  });
});

describe("placeUnderChrome", () => {
  it("sits under the control, its tail's reach below the top edge, its arrow pointing up at the control's middle", () => {
    // The workspace switcher where the chrome says it is, a button standing in the bar above the frame: the card is
    // centred under it, below the frame's top edge by the gap its tail crosses, not beside it.
    const switcher = { left: 150, top: -36, width: 150, height: 28 };
    expect(placeUnderChrome(switcher, CARD, VIEWPORT)).toEqual({
      left: 225 - 180,
      top: TOUR_GAP,
      arrow: { side: "below", offset: 180 },
    });
    // Report a bug, guessed on a Mac: far enough right that the card is held inside the viewport, its arrow still
    // under the control.
    expect(placeUnderChrome(guessChromeControl("help", true, 1200), CARD, VIEWPORT)).toEqual({
      left: 1200 - 360 - TOUR_EDGE,
      top: TOUR_GAP,
      arrow: { side: "below", offset: 1200 - 140 - (1200 - 360 - TOUR_EDGE) },
    });
  });

  it("keeps the tail on the card's straight edge when the control is past the card's corner", () => {
    // Share, guessed on a Mac in a narrow frame: its middle is nearer the frame's right edge than the card's corner
    // allows a tail, so the tail stops at the inset and the card stays inside the viewport.
    const placed = placeUnderChrome(guessChromeControl("share", true, 400), CARD, { width: 400, height: 700 });
    expect(placed.left).toBe(400 - 360 - TOUR_EDGE);
    expect(placed.arrow).toEqual({ side: "below", offset: 400 - 47 - (400 - 360 - TOUR_EDGE) });
    const atTheEdge = placeUnderChrome({ left: 380, top: -36, width: 16, height: 28 }, CARD, {
      width: 400,
      height: 700,
    });
    expect(atTheEdge.arrow).toEqual({ side: "below", offset: 360 - TOUR_TAIL_INSET });
  });

  it("stands in the top-left corner with no arrow with no control to stand under, which the chrome's ring shows", () => {
    expect(placeUnderChrome(null, CARD, VIEWPORT)).toEqual({ left: TOUR_EDGE, top: TOUR_EDGE, arrow: null });
  });
});

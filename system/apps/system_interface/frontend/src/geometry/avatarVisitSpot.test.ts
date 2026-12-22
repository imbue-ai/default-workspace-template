import { describe, expect, it } from "vitest";
import {
  AVATAR_SPEECH_GAP_PX,
  AVATAR_SPEECH_MAX_HEIGHT_PX,
  AVATAR_SPEECH_WIDTH_PX,
  AVATAR_VISIT_ABOVE_WINDOW_PX,
  AVATAR_VISIT_EDGE_GAP_PX,
  AVATAR_VISIT_LEFT_OF_WINDOW_PX,
  avatarVisitRect,
  doesAvatarVisitFit,
} from "./avatarVisitSpot";

// At the checklist's default placement on a 1440 px wide backdrop, 2% of its width in from its left.
const WINDOW = { x: 28.8, y: 300, width: 360, height: 280 };
const BACKDROP = { width: 1440, height: 708 };

describe("the avatar's spot as it visits a window", () => {
  it("is over the window's top-left corner, hanging 20 px off its left edge, at the checklist's default placement", () => {
    expect(AVATAR_VISIT_LEFT_OF_WINDOW_PX).toBe(20);
    const avatar = avatarVisitRect(WINDOW, 56);
    expect(avatar.x).toBeCloseTo(8.8);
    expect(avatar).toMatchObject({ y: WINDOW.y - AVATAR_VISIT_ABOVE_WINDOW_PX, width: 56, height: 56 });
  });

  it("keeps the 20 px overhang for a window further in", () => {
    expect(avatarVisitRect({ ...WINDOW, x: 200 }, 56).x).toBe(180);
  });

  it("keeps the gap from the backdrop's left edge when the window is nearer the edge than the overhang allows", () => {
    expect(AVATAR_VISIT_EDGE_GAP_PX).toBe(8);
    expect(avatarVisitRect({ ...WINDOW, x: 25.6 }, 56).x).toBe(8);
    expect(avatarVisitRect({ ...WINDOW, x: 16 }, 56).x).toBe(8);
    expect(avatarVisitRect({ ...WINDOW, x: 0 }, 56).x).toBe(8);
  });

  it("fits only with the avatar inside the backdrop top and bottom and its bubble inside at the right", () => {
    const avatar = avatarVisitRect(WINDOW, 56);
    expect(doesAvatarVisitFit(avatar, BACKDROP)).toBe(true);
    expect(doesAvatarVisitFit({ ...avatar, y: -1 }, BACKDROP)).toBe(false);
    expect(doesAvatarVisitFit({ ...avatar, y: BACKDROP.height - 55 }, BACKDROP)).toBe(false);
    const rightmost = BACKDROP.width - 56 - AVATAR_SPEECH_GAP_PX - AVATAR_SPEECH_WIDTH_PX;
    expect(doesAvatarVisitFit({ ...avatar, x: rightmost }, BACKDROP)).toBe(true);
    expect(doesAvatarVisitFit({ ...avatar, x: rightmost + 1 }, BACKDROP)).toBe(false);
  });

  it("fits only with its tallest bubble, centred on the avatar, inside the backdrop top and bottom", () => {
    expect(AVATAR_SPEECH_MAX_HEIGHT_PX).toBe(64);
    const avatar = avatarVisitRect(WINDOW, 56);
    // The bubble reaches 4 px past the 56 px box above and below.
    expect(doesAvatarVisitFit({ ...avatar, y: 0 }, BACKDROP)).toBe(false);
    expect(doesAvatarVisitFit({ ...avatar, y: 3 }, BACKDROP)).toBe(false);
    expect(doesAvatarVisitFit({ ...avatar, y: 4 }, BACKDROP)).toBe(true);
    expect(doesAvatarVisitFit({ ...avatar, y: BACKDROP.height - 56 - 4 }, BACKDROP)).toBe(true);
    expect(doesAvatarVisitFit({ ...avatar, y: BACKDROP.height - 56 - 3 }, BACKDROP)).toBe(false);
    expect(doesAvatarVisitFit({ ...avatar, y: BACKDROP.height - 56 }, BACKDROP)).toBe(false);
  });
});

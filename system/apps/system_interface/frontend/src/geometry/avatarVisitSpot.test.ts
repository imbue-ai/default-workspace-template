import { describe, expect, it } from "vitest";
import {
  AVATAR_SPEECH_GAP_PX,
  AVATAR_SPEECH_WIDTH_PX,
  AVATAR_VISIT_ABOVE_WINDOW_PX,
  AVATAR_VISIT_EDGE_GAP_PX,
  AVATAR_VISIT_LEFT_OF_WINDOW_PX,
  avatarVisitRect,
  doesAvatarVisitFit,
} from "./avatarVisitSpot";

// At the checklist's default placement, 16 px in from the backdrop's left.
const WINDOW = { x: 16, y: 300, width: 360, height: 280 };
const BACKDROP = { width: 1200, height: 708 };

describe("the avatar's spot as it visits a window", () => {
  it("is over the window's top-left corner, hanging off its left edge, at the avatar's size", () => {
    const window = { ...WINDOW, x: 200 };
    expect(avatarVisitRect(window, 56)).toEqual({
      x: 200 - AVATAR_VISIT_LEFT_OF_WINDOW_PX,
      y: WINDOW.y - AVATAR_VISIT_ABOVE_WINDOW_PX,
      width: 56,
      height: 56,
    });
  });

  it("keeps the gap from the backdrop's left edge at the checklist's default placement", () => {
    expect(AVATAR_VISIT_EDGE_GAP_PX).toBe(8);
    expect(avatarVisitRect(WINDOW, 56)).toEqual({
      x: 8,
      y: WINDOW.y - AVATAR_VISIT_ABOVE_WINDOW_PX,
      width: 56,
      height: 56,
    });
  });

  it("keeps the gap from the backdrop's left edge when the window is nearer the edge than the gap", () => {
    expect(avatarVisitRect({ ...WINDOW, x: 4 }, 56).x).toBe(8);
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
});

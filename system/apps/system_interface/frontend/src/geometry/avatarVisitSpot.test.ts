import { describe, expect, it } from "vitest";
import {
  AVATAR_SPEECH_GAP_PX,
  AVATAR_SPEECH_WIDTH_PX,
  AVATAR_VISIT_ABOVE_WINDOW_PX,
  AVATAR_VISIT_LEFT_OF_WINDOW_PX,
  avatarVisitRect,
  doesAvatarVisitFit,
} from "./avatarVisitSpot";

const WINDOW = { x: 16, y: 300, width: 360, height: 280 };
const BACKDROP = { width: 1200, height: 708 };

describe("the avatar's spot as it visits a window", () => {
  it("is over the window's top-left corner, hanging off its left edge, at the avatar's size", () => {
    expect(avatarVisitRect(WINDOW, 56)).toEqual({
      x: WINDOW.x - AVATAR_VISIT_LEFT_OF_WINDOW_PX,
      y: WINDOW.y - AVATAR_VISIT_ABOVE_WINDOW_PX,
      width: 56,
      height: 56,
    });
  });

  it("keeps to the backdrop at the left when the window is near its edge", () => {
    expect(avatarVisitRect({ ...WINDOW, x: 4 }, 56).x).toBe(0);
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

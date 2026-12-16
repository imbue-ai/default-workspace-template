/**
 * Where the agent's avatar is drawn while it visits a window that has just come on screen by itself
 * (``model/avatarVisit.ts``), and its speech bubble beside it: the avatar's box over the window's top-left corner,
 * hanging off its left edge, as the onboarding prototype puts it beside its own checklist window, and the bubble at
 * the avatar's right.
 */

import type { PixelRect, PixelSize } from "./frames";

/** The avatar's box's corner from the window's top-left corner, measured off the prototype. */
export const AVATAR_VISIT_LEFT_OF_WINDOW_PX = 16;
export const AVATAR_VISIT_ABOVE_WINDOW_PX = 61;

/** The speech bubble at the avatar's right: its gap from the avatar's box, and its width. */
export const AVATAR_SPEECH_GAP_PX = 9;
export const AVATAR_SPEECH_WIDTH_PX = 230;

/** Where the avatar's box is drawn while it visits the window drawn at ``window``, in backdrop pixels, kept from
 *  leaving the backdrop at the left. */
export function avatarVisitRect(window: PixelRect, avatarSize: number): PixelRect {
  return {
    x: Math.max(0, window.x - AVATAR_VISIT_LEFT_OF_WINDOW_PX),
    y: window.y - AVATAR_VISIT_ABOVE_WINDOW_PX,
    width: avatarSize,
    height: avatarSize,
  };
}

/** Whether the avatar's box at ``avatar`` lies inside ``backdrop``, with room for its bubble's width at its right.
 *  The bubble's height is not known here: centred on the avatar, a bubble taller than it can reach past the box. */
export function doesAvatarVisitFit(avatar: PixelRect, backdrop: PixelSize): boolean {
  const bubbleRight = avatar.x + avatar.width + AVATAR_SPEECH_GAP_PX + AVATAR_SPEECH_WIDTH_PX;
  return avatar.y >= 0 && avatar.y + avatar.height <= backdrop.height && bubbleRight <= backdrop.width;
}

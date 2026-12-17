/**
 * Where the agent's avatar is drawn while it visits a window that has just come on screen by itself
 * (``model/avatarVisit.ts``), and its speech bubble beside it: the avatar's box over the window's top-left corner,
 * hanging off its left edge, as the onboarding prototype puts it beside its own checklist window, and the bubble at
 * the avatar's right.
 */

import type { PixelRect, PixelSize } from "./frames";

/** The avatar's box's corner from the window's top-left corner. Above: what the onboarding prototype draws at its
 *  full size, a desktop 708 pixels high. Left: the prototype's gap between the two, 1.37% of the desktop's width, at
 *  a desktop 1440 pixels wide. */
export const AVATAR_VISIT_LEFT_OF_WINDOW_PX = 20;
export const AVATAR_VISIT_ABOVE_WINDOW_PX = 61;

/** The least gap between the avatar's box and the backdrop's left edge. */
export const AVATAR_VISIT_EDGE_GAP_PX = 8;

/** The speech bubble at the avatar's right: its gap from the avatar's box, and its width. */
export const AVATAR_SPEECH_GAP_PX = 9;
export const AVATAR_SPEECH_WIDTH_PX = 230;

/** The tallest the visit's bubble is drawn: its first line's two rows of body type at the bubble's width, and its
 *  padding. The bubble is centred on the avatar's middle, so it reaches past a box shorter than this. */
export const AVATAR_SPEECH_MAX_HEIGHT_PX = 64;

/** Where the avatar's box is drawn while it visits the window drawn at ``window``, in backdrop pixels, kept a gap in
 *  from the backdrop's left edge: the character fills its box's width, so at the edge its idling and its spin would
 *  be cut. */
export function avatarVisitRect(window: PixelRect, avatarSize: number): PixelRect {
  return {
    x: Math.max(AVATAR_VISIT_EDGE_GAP_PX, window.x - AVATAR_VISIT_LEFT_OF_WINDOW_PX),
    y: window.y - AVATAR_VISIT_ABOVE_WINDOW_PX,
    width: avatarSize,
    height: avatarSize,
  };
}

/** Whether the avatar's box at ``avatar`` lies inside ``backdrop``, with room for its bubble at its right: its width,
 *  and its tallest drawing above and below the avatar's middle. */
export function doesAvatarVisitFit(avatar: PixelRect, backdrop: PixelSize): boolean {
  const bubbleRight = avatar.x + avatar.width + AVATAR_SPEECH_GAP_PX + AVATAR_SPEECH_WIDTH_PX;
  const middle = avatar.y + avatar.height / 2;
  return (
    avatar.y >= 0 &&
    avatar.y + avatar.height <= backdrop.height &&
    middle - AVATAR_SPEECH_MAX_HEIGHT_PX / 2 >= 0 &&
    middle + AVATAR_SPEECH_MAX_HEIGHT_PX / 2 <= backdrop.height &&
    bubbleRight <= backdrop.width
  );
}

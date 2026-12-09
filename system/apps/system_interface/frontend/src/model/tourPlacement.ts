/**
 * Where a tour card sits, as a pure function of what it points at (the new-onboarding spec, section 2.6): popped
 * out of the avatar with its bottom-left corner at the avatar's top-right; beside a target the shell draws (below,
 * above, right, or left, whichever has room) with an arrow; or at the top edge under the Imbue Studio chrome's
 * control, arrow up, when the card is about the chrome. Everything is clamped into the viewport.
 */

import { placePopover, type PopoverSide } from "@imbue/workspace-ui/src/components/popover";

export interface Box {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
}

export interface Size {
  readonly width: number;
  readonly height: number;
}

export interface TourPlacement {
  readonly left: number;
  readonly top: number;
  /** The side of its target the card sits on, and where along the card's facing edge the arrow's centre is; null
   *  for a card popped out of the avatar. */
  readonly arrow: { readonly side: PopoverSide; readonly offset: number } | null;
}

/** Space between the card and what it points at, and between the card and the viewport's edge. */
export const TOUR_GAP = 12;
export const TOUR_EDGE = 12;
/** How far in from the left a card about a left-hand chrome control sits (under the workspace's name). */
const CHROME_LEFT_INSET = 160;

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(value, max));
}

function clampLeft(left: number, card: Size, viewport: Size): number {
  return clamp(left, TOUR_EDGE, Math.max(TOUR_EDGE, viewport.width - card.width - TOUR_EDGE));
}

function clampTop(top: number, card: Size, viewport: Size): number {
  return clamp(top, TOUR_EDGE, Math.max(TOUR_EDGE, viewport.height - card.height - TOUR_EDGE));
}

/** Popped out of the avatar: the card's bottom-left corner at the avatar's top-right, no arrow. */
export function placeByAvatar(avatar: Box | null, card: Size, viewport: Size): TourPlacement {
  if (avatar === null) {
    return { left: TOUR_EDGE, top: clampTop(viewport.height - card.height - TOUR_EDGE, card, viewport), arrow: null };
  }
  return {
    left: clampLeft(avatar.left + avatar.width + TOUR_GAP, card, viewport),
    top: clampTop(avatar.top - card.height, card, viewport),
    arrow: null,
  };
}

/** Beside a target: below it, above it, to its right, or to its left, whichever has room first. */
export function placeBeside(target: Box, card: Size, viewport: Size): TourPlacement {
  const placed = placePopover(target, card, viewport, { gap: TOUR_GAP, margin: TOUR_EDGE, arrowInset: 16 });
  return { left: placed.left, top: placed.top, arrow: { side: placed.side, offset: placed.arrowOffset } };
}

/** Under the chrome: at the top edge, on the side the control is on, arrow up. */
export function placeUnderChrome(side: "left" | "right", card: Size, viewport: Size): TourPlacement {
  const left =
    side === "left"
      ? clampLeft(CHROME_LEFT_INSET, card, viewport)
      : clampLeft(viewport.width - card.width - TOUR_EDGE, card, viewport);
  return { left, top: TOUR_EDGE, arrow: { side: "below", offset: side === "left" ? 40 : card.width - 40 } };
}

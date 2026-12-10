/**
 * Where a tour card sits, as a pure function of what it points at (the new-onboarding spec, section 2.6): popped
 * out of the avatar with its bottom-left corner at the avatar's top-right; beside a target the shell draws (below,
 * above, right, or left, whichever has room) with an arrow, or up and to its right with none; beside a window, or
 * over its right edge when it leaves no room; or at the top edge under the Imbue Studio chrome's control, arrow up,
 * when the card is about the chrome. Everything is clamped into the viewport.
 */

import {
  placePopover,
  type PopoverPlacement,
  type PopoverPlacementOptions,
  type PopoverSide,
} from "@imbue/workspace-ui/src/components/popover";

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
   *  for a card drawn with none: popped out of the avatar, up and to the right of its target, or standing over a
   *  window. */
  readonly arrow: { readonly side: PopoverSide; readonly offset: number } | null;
}

/** Space between the card and what it points at, and between the card and the viewport's edge. */
export const TOUR_GAP = 12;
export const TOUR_EDGE = 12;
/** How far in from the left a card about a left-hand chrome control sits (under the workspace's name). */
const CHROME_LEFT_INSET = 160;
/** How a card beside its target is placed: the gap to the target, the viewport's edge, and how close to a corner of
 *  the card its arrow may come. */
const BESIDE_OPTIONS: PopoverPlacementOptions = { gap: TOUR_GAP, margin: TOUR_EDGE, arrowInset: 16 };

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

/** A card placed beside its target, with its arrow at the target. */
function tourPlacementWithArrow(placed: PopoverPlacement): TourPlacement {
  return { left: placed.left, top: placed.top, arrow: { side: placed.side, offset: placed.arrowOffset } };
}

/** Beside a target: below it, above it, to its right, or to its left, whichever has room first. */
export function placeBeside(target: Box, card: Size, viewport: Size): TourPlacement {
  return tourPlacementWithArrow(placePopover(target, card, viewport, BESIDE_OPTIONS));
}

/** The sides a card about a window tries, in order: beside it before above or below it, since a window is tall and
 *  the desktop wide, so the room a window leaves is most often at its sides. */
const WINDOW_SIDES: readonly PopoverSide[] = ["right", "left", "above", "below"];

function isOverlapping(target: Box, left: number, top: number, card: Size): boolean {
  return (
    left < target.left + target.width &&
    left + card.width > target.left &&
    top < target.top + target.height &&
    top + card.height > target.top
  );
}

/** Beside a window with room on some side for the card (right, left, above, then below), arrow at it; over one with
 *  room on none (a window filling most of the desktop, as the agent's chat opens): inside its right edge, centred on
 *  it, with no arrow, since the card stands on what it would point at. */
export function placeBesideOrOver(target: Box, card: Size, viewport: Size): TourPlacement {
  const placed = placePopover(target, card, viewport, { ...BESIDE_OPTIONS, sides: WINDOW_SIDES });
  if (!isOverlapping(target, placed.left, placed.top, card)) return tourPlacementWithArrow(placed);
  return {
    left: clampLeft(target.left + target.width - card.width - TOUR_GAP, card, viewport),
    top: clampTop(target.top + (target.height - card.height) / 2, card, viewport),
    arrow: null,
  };
}

/** Up and to the right of a target, with no arrow: the card's left edge a gap past the target's right end and its
 *  bottom edge a gap above the target's top, so it stands over neither the target's row nor what is above the
 *  target. Where the card does not fit there, beside the target as ``placeBeside`` has it. */
export function placeUpAndRightOf(target: Box, card: Size, viewport: Size): TourPlacement {
  const left = target.left + target.width + TOUR_GAP;
  const top = target.top - TOUR_GAP - card.height;
  const isFitting = left + card.width <= viewport.width - TOUR_EDGE && top >= TOUR_EDGE;
  return isFitting ? { left, top, arrow: null } : placeBeside(target, card, viewport);
}

/** Under the chrome: at the top edge, on the side the control is on, arrow up. */
export function placeUnderChrome(side: "left" | "right", card: Size, viewport: Size): TourPlacement {
  const left =
    side === "left"
      ? clampLeft(CHROME_LEFT_INSET, card, viewport)
      : clampLeft(viewport.width - card.width - TOUR_EDGE, card, viewport);
  return { left, top: TOUR_EDGE, arrow: { side: "below", offset: side === "left" ? 40 : card.width - 40 } };
}

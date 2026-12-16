/**
 * Where a tour card sits, as a pure function of what it points at (the new-onboarding spec, section 2.6): beside its
 * target (below, above, right, or left, whichever has room) with an arrow at it, the avatar included, which it
 * speaks from as a speech bubble; beside a window, or over its right edge when it leaves no room; or at the top edge
 * under the Imbue Studio chrome's control, arrow up, when the card is about the chrome. With no avatar to speak from,
 * at the bottom-left corner with no arrow. Everything is clamped into the viewport.
 */

import type { ShellChromeAnchor } from "@imbue/workspace-ui/src/app_contract";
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
   *  for a card drawn with none: with no avatar to speak from, or standing over a window. */
  readonly arrow: { readonly side: PopoverSide; readonly offset: number } | null;
}

/** Space between the card and what it points at, which the card's tail reaches across, stopping short of the target
 *  and of the ring around it; and between the card and the viewport's edge. */
export const TOUR_GAP = 22;
export const TOUR_EDGE = 12;
/** How close to a corner of the card the middle of its tail may come: far enough that the whole tail joins the card's
 *  straight edge, clear of the corner's curve. */
export const TOUR_TAIL_INSET = 28;
/** How a card beside its target is placed: the gap to the target, the viewport's edge, and the tail's inset. */
const BESIDE_OPTIONS: PopoverPlacementOptions = { gap: TOUR_GAP, margin: TOUR_EDGE, arrowInset: TOUR_TAIL_INSET };

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(value, max));
}

function clampLeft(left: number, card: Size, viewport: Size): number {
  return clamp(left, TOUR_EDGE, Math.max(TOUR_EDGE, viewport.width - card.width - TOUR_EDGE));
}

function clampTop(top: number, card: Size, viewport: Size): number {
  return clamp(top, TOUR_EDGE, Math.max(TOUR_EDGE, viewport.height - card.height - TOUR_EDGE));
}

/** Spoken by the avatar: beside it with the arrow at it, as a speech bubble's tail; with no avatar drawn, at the
 *  bottom-left corner with no arrow. */
export function placeAtAvatar(avatar: Box | null, card: Size, viewport: Size): TourPlacement {
  if (avatar !== null) return placeBeside(avatar, card, viewport);
  return { left: TOUR_EDGE, top: clampTop(viewport.height - card.height - TOUR_EDGE, card, viewport), arrow: null };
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

/** Whether two boxes, either null for none, are the same. */
export function isSameBox(a: Box | null, b: Box | null): boolean {
  if (a === null || b === null) return a === b;
  return a.left === b.left && a.top === b.top && a.width === b.width && a.height === b.height;
}

/** Where the middle of each control at the right end of the Imbue Studio chrome's title bar is, in pixels from that
 *  end, as the chrome lays the bar out on a Mac (apps/minds ``views/shell/Titlebar.ts``) in a workspace of the user's
 *  own (it has Share); a workspace's permissions are under Settings. Only until the chrome says where its controls
 *  are (``minds:locate-chrome-anchor``, contract v21), and for a chrome that never does. The workspace switcher has no
 *  such place: it follows the account's name, whose width the workspace cannot know. */
const CHROME_CONTROL_INSETS: Partial<Record<ShellChromeAnchor, number>> = {
  share: 47,
  settings: 108,
  permissions: 108,
  help: 140,
};
/** How far left the chrome's own minimize, maximize and close move the controls at the right end of its bar, on
 *  every platform but a Mac. */
const CHROME_WINDOW_BUTTONS_SHIFT = 112;
/** The width a guessed chrome control is taken as. */
const CHROME_CONTROL_WIDTH = 28;
const CHROME_BAR_HEIGHT = 44;

/** Where the chrome's ``anchor`` control is taken to be when the chrome does not say: ``CHROME_CONTROL_WIDTH`` wide,
 *  spanning the bar above the top edge of the workspace's frame, the frame being ``viewportWidth`` wide and spanning
 *  the chrome's window; ``isMac`` is whether the chrome runs on a Mac. Null for a control with no known place. */
export function guessChromeControl(anchor: ShellChromeAnchor, isMac: boolean, viewportWidth: number): Box | null {
  const inset = CHROME_CONTROL_INSETS[anchor];
  if (inset === undefined) return null;
  const centre = viewportWidth - inset - (isMac ? 0 : CHROME_WINDOW_BUTTONS_SHIFT);
  return {
    left: centre - CHROME_CONTROL_WIDTH / 2,
    top: -CHROME_BAR_HEIGHT,
    width: CHROME_CONTROL_WIDTH,
    height: CHROME_BAR_HEIGHT,
  };
}

/** Under the chrome's control ``control``, a box above the workspace frame's top edge: at that edge, as near under
 *  the control as the viewport allows, arrow up at its middle. With no control, the top-left corner and no arrow;
 *  the chrome's ring shows it. */
export function placeUnderChrome(control: Box | null, card: Size, viewport: Size): TourPlacement {
  if (control === null) return { left: TOUR_EDGE, top: TOUR_EDGE, arrow: null };
  // Under the bar's whole height, not the control's own: the control stops short of the frame's top edge, and the gap
  // under it would leave the card short of the viewport's margin, which sends it beside the control instead.
  const column: Box = { left: control.left, top: -CHROME_BAR_HEIGHT, width: control.width, height: CHROME_BAR_HEIGHT };
  return placeBeside(column, card, viewport);
}

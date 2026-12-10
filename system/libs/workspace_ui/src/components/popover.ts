/* Popover: the floating card that points at something (a coach mark, a tour card, a bubble over the tray), its
 * arrow, and where the two go. The card is the overlay surface with the default edge, the xl corner and the overlay
 * shadow; positioning, padding and the layer are the caller's.
 *
 * The arrow is a square turned on its corner, half out of the card's edge, bordered on the two sides that show.
 * Keep every utility name a contiguous literal. */

/** The card's edge: the default 1px, or the 2px selected edge of a card that is about you (a mention). */
export type PopoverEdge = "default" | "selected";

export interface PopoverCardOptions {
  /** A corner class in place of the xl one (a theme's own: `rounded-(--desk-bubble-radius)`). */
  radius?: string;
  edge?: PopoverEdge;
  extra?: string;
}

/** The card's look alone: no position, padding or layer. A bare string is `extra`. */
export function popoverCardClass(options: PopoverCardOptions | string = {}): string {
  const {
    radius = "rounded-xl",
    edge = "default",
    extra = "",
  } = typeof options === "string" ? { extra: options } : options;
  const parts = [
    radius,
    edge === "selected" ? "border-2 border-border-selected" : "border border-border",
    "bg-surface-overlay shadow-overlay",
  ];
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

/** The side of its target a popover sits on. Its arrow is on the opposite edge of the card: a popover `below` its
 *  target has the arrow on its top edge. */
export type PopoverSide = "below" | "above" | "right" | "left";

const ARROW_CLASS_BY_SIDE: Record<PopoverSide, string> = {
  below: "absolute size-2.5 rotate-45 border-border bg-surface-overlay border-t border-l",
  above: "absolute size-2.5 rotate-45 border-border bg-surface-overlay border-b border-r",
  right: "absolute size-2.5 rotate-45 border-border bg-surface-overlay border-b border-l",
  left: "absolute size-2.5 rotate-45 border-border bg-surface-overlay border-t border-r",
};
const SELECTED_ARROW_CLASS_BY_SIDE: Record<PopoverSide, string> = {
  below: "absolute size-2.5 rotate-45 border-border-selected bg-surface-overlay border-t-2 border-l-2",
  above: "absolute size-2.5 rotate-45 border-border-selected bg-surface-overlay border-b-2 border-r-2",
  right: "absolute size-2.5 rotate-45 border-border-selected bg-surface-overlay border-b-2 border-l-2",
  left: "absolute size-2.5 rotate-45 border-border-selected bg-surface-overlay border-t-2 border-r-2",
};
/** Half the arrow's box, which is how far it sticks out of the card. */
const ARROW_HALF = 5;

export interface PopoverArrowOptions {
  /** The card's edge, which the arrow continues. */
  edge?: PopoverEdge;
  extra?: string;
}

/** The arrow of a popover on ``side`` of its target; a child of the card, placed by `popoverArrowStyle`. A bare
 *  string is `extra`. */
export function popoverArrowClass(side: PopoverSide, options: PopoverArrowOptions | string = {}): string {
  const { edge = "default", extra = "" } = typeof options === "string" ? { extra: options } : options;
  const recipe = edge === "selected" ? SELECTED_ARROW_CLASS_BY_SIDE[side] : ARROW_CLASS_BY_SIDE[side];
  return extra === "" ? recipe : `${extra} ${recipe}`;
}

/** Where the arrow sits in its card: on the edge that faces the target, its centre ``offset`` px along that edge
 *  from the edge's start. */
export function popoverArrowStyle(
  side: PopoverSide,
  offset: number,
  edge: PopoverEdge = "default",
): Record<string, string> {
  const along = `${offset - ARROW_HALF}px`;
  // Out by half its box and the card's edge, which the card's padding box does not include.
  const out = `${-ARROW_HALF - (edge === "selected" ? 2 : 1)}px`;
  switch (side) {
    case "below":
      return { top: out, left: along };
    case "above":
      return { bottom: out, left: along };
    case "right":
      return { left: out, top: along };
    case "left":
      return { right: out, top: along };
  }
}

/** The part of a ``DOMRect`` the placement needs. */
export interface PopoverAnchor {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface PopoverSize {
  width: number;
  height: number;
}

export interface PopoverPlacement {
  /** The side of the target the card sits on. */
  side: PopoverSide;
  left: number;
  top: number;
  /** Where the arrow's centre is along the card's edge that faces the target, from that edge's start. */
  arrowOffset: number;
}

export interface PopoverPlacementOptions {
  /** Gap between the target and the card, which the arrow spans. Default 10. */
  gap?: number;
  /** Minimum gap from the viewport's edges. Default 8. */
  margin?: number;
  /** How close to a corner of the card the arrow's centre may come. Default 14. */
  arrowInset?: number;
  /** The sides to try, in order. Default below, above, right, left. */
  sides?: readonly PopoverSide[];
}

const DEFAULT_SIDES: readonly PopoverSide[] = ["below", "above", "right", "left"];

function clamp(value: number, low: number, high: number): number {
  return Math.max(low, Math.min(value, Math.max(low, high)));
}

interface SidePlacement {
  placement: PopoverPlacement;
  /** Whether the card is wholly inside the viewport's margins there. */
  fits: boolean;
}

function placeOn(
  side: PopoverSide,
  anchor: PopoverAnchor,
  card: PopoverSize,
  viewport: PopoverSize,
  gap: number,
  margin: number,
  arrowInset: number,
): SidePlacement {
  const centerX = anchor.left + anchor.width / 2;
  const centerY = anchor.top + anchor.height / 2;
  const maxLeft = viewport.width - margin - card.width;
  const maxTop = viewport.height - margin - card.height;
  if (side === "below" || side === "above") {
    const top = side === "below" ? anchor.top + anchor.height + gap : anchor.top - gap - card.height;
    const left = clamp(centerX - card.width / 2, margin, maxLeft);
    const arrowOffset = clamp(centerX - left, arrowInset, card.width - arrowInset);
    return { placement: { side, left, top, arrowOffset }, fits: top >= margin && top <= maxTop };
  }
  const left = side === "right" ? anchor.left + anchor.width + gap : anchor.left - gap - card.width;
  const top = clamp(centerY - card.height / 2, margin, maxTop);
  const arrowOffset = clamp(centerY - top, arrowInset, card.height - arrowInset);
  return { placement: { side, left, top, arrowOffset }, fits: left >= margin && left <= maxLeft };
}

/**
 * Where a popover goes: on the first of the sides of its target that has room for it whole, centred on the target
 * along the other axis and kept ``margin`` inside the viewport. With room on no side it goes on the first one, held
 * inside the viewport as far as that is possible.
 */
export function placePopover(
  anchor: PopoverAnchor,
  card: PopoverSize,
  viewport: PopoverSize,
  options: PopoverPlacementOptions = {},
): PopoverPlacement {
  const { gap = 10, margin = 8, arrowInset = 14, sides = DEFAULT_SIDES } = options;
  for (const side of sides) {
    const candidate = placeOn(side, anchor, card, viewport, gap, margin, arrowInset);
    if (candidate.fits) return candidate.placement;
  }
  const first = placeOn(sides[0] ?? "below", anchor, card, viewport, gap, margin, arrowInset).placement;
  return {
    ...first,
    left: clamp(first.left, margin, viewport.width - margin - card.width),
    top: clamp(first.top, margin, viewport.height - margin - card.height),
  };
}

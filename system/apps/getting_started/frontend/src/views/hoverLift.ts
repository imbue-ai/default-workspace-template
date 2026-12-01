/**
 * The shared hover lift for the page's two offers, a template card and a "Start something"
 * tile. Everything here shares ``HOVER_LIFT_TRANSITION`` so the pieces cannot drift out of time.
 *
 * The transition names ``scale``, not ``transform``: a ``scale-*`` utility sets the standalone
 * ``scale`` property, so a transition over ``transform`` matches nothing and the growth lands in
 * one frame. A unit test pins the pairing.
 *
 * The lift is a deliberate, softer gesture, so it takes ``duration-gesture`` rather than the
 * quicker durations of state changes that keep up with the pointer. Only scale, shadow and the
 * pressed fill animate, so nothing here can reflow the rail or grid. A press settles what the
 * hover lifted: the card back to its size, the tile onto the pressed fill. The ``group-*``
 * variants need their hover target to carry Tailwind's ``group``.
 */

export const HOVER_LIFT_TRANSITION = "transition-[scale,box-shadow,background-color] duration-gesture ease-out";

/** A template card's drawing: it grows a touch and floats, driven by the card around it. */
export const HOVER_LIFT_GROUP = `${HOVER_LIFT_TRANSITION} group-hover:scale-102 group-hover:shadow-overlay group-active:scale-100`;

/** A tile: it floats without moving, so the text under the pointer stays where it was. */
export const HOVER_SHADOW_SELF = `${HOVER_LIFT_TRANSITION} hover:shadow-overlay active:bg-neutral-pressed`;

/**
 * The glyph inside such a tile: the one thing that grows. Its step is much larger than a card's
 * because 2% of 24px would not be visible, and ``origin-left`` keeps it lined up with the text
 * under it.
 */
export const HOVER_GLYPH_GROUP = `${HOVER_LIFT_TRANSITION} origin-left group-hover:scale-115`;

/**
 * How the character is drawn, as plain values. This module imports nothing,
 * so a script with no page to run in (one that generates a still picture of
 * the character) reads them without loading the component.
 */

/** The character's fill: imbue red. */
export const CHARACTER_COLOR = "#F50D00";

/**
 * How much of a still picture's width the resting body spans. A still leaves the
 * room around the body that the drawn designs keep for a hop, where the live
 * character is drawn tight to its body, so the two line up when the live one is
 * drawn at this fraction of the picture's size, centred on it.
 */
export const STILL_BODY_SPAN = 0.8;

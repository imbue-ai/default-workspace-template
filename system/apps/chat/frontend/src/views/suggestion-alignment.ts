/**
 * Where the strip of suggestions above the composer sits from side to side: its pills' words start where the
 * composer's own text does (``views/SuggestionLayer.ts`` holds the strip, ``views/ChatSuggestions.ts`` draws it).
 *
 * That is measured, since no one inset is right. A pill's label starts past its edge, its padding and its number;
 * the composer's text starts past its add button while it fits on one line, and at the box's edge once it takes a
 * second line and the buttons move under it. So the strip is moved until the two line up, which with a composer
 * grown to several lines puts the pills' edge a little outside the composer's box, in the room a face takes beside
 * a bubble, and never outside the column.
 */

// From a pill's left edge to its label, where no pill is drawn to measure it on (a strip whose pills are folded
// away): the pill's edge and padding, its number, and the gap after it (``style.css``'s ``suggestion-pill``).
const PILL_LABEL_INSET_PX = 24.25;

/**
 * Move what the layer holds so its pills' words start where the composer's text does, and never left of the
 * column's own edge. Where there is no composer to measure (none is drawn, or nothing is laid out), it stays where
 * the page's style puts it: at the composer's box.
 */
function alignWithComposerText(layer: HTMLElement, field: HTMLElement | null): void {
  const shift = layer.querySelector<HTMLElement>(".suggestion-layer-shift");
  if (shift === null) return;
  if (field === null || field.getClientRects().length === 0) {
    shift.style.marginLeft = "";
    return;
  }
  const strip = shift.firstElementChild;
  if (strip === null) return;
  const textLeft = field.getBoundingClientRect().left + (Number.parseFloat(getComputedStyle(field).paddingLeft) || 0);
  const label = shift.querySelector<HTMLElement>(".suggestion-pill-label");
  const wordsLeft =
    label !== null ? label.getBoundingClientRect().left : strip.getBoundingClientRect().left + PILL_LABEL_INSET_PX;
  const current = Number.parseFloat(shift.style.marginLeft) || 0;
  // The column's edge: the padding the style starts it with, taken back whole.
  const leftmost = -(Number.parseFloat(getComputedStyle(shift).paddingLeft) || 0);
  const next = Math.max(leftmost, current + textLeft - wordsLeft);
  if (Math.abs(next - current) > 0.1) shift.style.marginLeft = `${next.toFixed(2)}px`;
}

/** Keeps what a layer holds lined up with the composer's text. */
export interface ComposerTextFollower {
  /** Line the layer up after a draw, with the composer's field and the strip as they stand now. */
  afterDraw: () => void;
  stop: () => void;
}

/**
 * Keep what ``layer`` holds lined up with the text of the composer in its chat panel: after every draw, and between
 * draws whenever something that sets either side's place changes size. That is the composer's field, which the
 * composer's own layout moves as its text takes a second line; the layer, with the window; and what the layer
 * holds, whose pills' numbers change width as their face arrives.
 */
export function followComposerText(layer: HTMLElement): ComposerTextFollower {
  let field: HTMLElement | null = null;
  let held: HTMLElement | null = null;

  const align = (): void => alignWithComposerText(layer, field);
  const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(align);
  observer?.observe(layer);
  // A face that arrives without changing what the layer holds in size can still move a pill's label.
  const fonts = typeof document.fonts?.addEventListener === "function" ? document.fonts : null;
  fonts?.addEventListener("loadingdone", align);

  /** Watch ``next`` in place of ``previous``, and answer it. */
  function watch(previous: HTMLElement | null, next: HTMLElement | null): HTMLElement | null {
    if (next === previous) return previous;
    if (previous !== null) observer?.unobserve(previous);
    if (next !== null) observer?.observe(next);
    return next;
  }

  return {
    afterDraw() {
      field = watch(field, layer.closest(".chat-panel")?.querySelector<HTMLElement>(".message-input-textbox") ?? null);
      held = watch(held, layer.querySelector<HTMLElement>(".suggestion-layer-shift"));
      align();
    },
    stop() {
      observer?.disconnect();
      fonts?.removeEventListener("loadingdone", align);
    },
  };
}

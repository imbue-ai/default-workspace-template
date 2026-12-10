/**
 * A coach mark: a small bubble with an arrow, one line or two of text, and a "Got it" button, pointing at an
 * element of the page that draws it. It says what a control is for the first time the user is led to it.
 *
 * The bubble lives on ``document.body``, as the tooltip does, so no container of the control clips it. It sits
 * beside the control (below, above, right, or left, whichever has room), follows it when the page is resized,
 * scrolled or redrawn, and goes when "Got it" is pressed, when the control itself is clicked, or when the control
 * leaves the page. One coach mark is up at a time: showing another takes the first one down.
 *
 * A page can only point at its own elements. A control that belongs to another layer (the Imbue Studio chrome's,
 * the shell's from inside an app) is that layer's to point at.
 */

import m from "mithril";
import { Button } from "./Button";
import {
  placePopover,
  popoverArrowClass,
  popoverArrowStyle,
  popoverCardClass,
  type PopoverAnchor,
  type PopoverPlacement,
  type PopoverSide,
  type PopoverSize,
} from "./popover";

const BUBBLE_CLASS = popoverCardClass(
  "coach-mark type-body pointer-events-auto fixed z-popover flex max-w-[280px] flex-col items-start gap-2 px-3 py-2.5 text-content",
);

export type CoachMarkSide = PopoverSide;
export type CoachMarkAnchor = PopoverAnchor;
export type CoachMarkSize = PopoverSize;
export type CoachMarkPlacement = PopoverPlacement;

/**
 * Where the bubble goes: on the first of below, above, right and left of the control that has room for it whole,
 * centred on the control along the other axis and kept 8px inside the viewport. With room on no side it goes
 * below, held inside the viewport as far as that is possible.
 */
export function placeCoachMark(
  anchor: CoachMarkAnchor,
  bubble: CoachMarkSize,
  viewport: CoachMarkSize,
): CoachMarkPlacement {
  return placePopover(anchor, bubble, viewport);
}

export interface CoachMarkOptions {
  /** The control the bubble points at. */
  anchor: HTMLElement;
  text: string;
  /** Called once when the bubble goes, whatever took it down. */
  onDismiss?: () => void;
  /** A class the control wears while the bubble is up, for a page that draws attention to it with an animation. */
  pulseClass?: string;
}

export interface CoachMarkHandle {
  /** Take the bubble down; nothing happens when it is already down. */
  dismiss: () => void;
}

let shown: CoachMarkHandle | null = null;

/** Whether a coach mark is up on this page: what a mark nobody asked for checks before it takes another's place. */
export function isCoachMarkUp(): boolean {
  return shown !== null;
}

/** Put the arrow on the bubble's edge that faces the control, its centre ``arrowOffset`` along that edge. */
function positionArrow(arrow: HTMLElement, placement: CoachMarkPlacement): void {
  arrow.className = popoverArrowClass(placement.side, "coach-mark-arrow");
  arrow.style.cssText = "";
  Object.assign(arrow.style, popoverArrowStyle(placement.side, placement.arrowOffset));
}

/** Point a coach mark at ``options.anchor``, taking down any other one that is up. */
export function showCoachMark(options: CoachMarkOptions): CoachMarkHandle {
  shown?.dismiss();
  const { anchor, text, onDismiss, pulseClass } = options;
  let isUp = true;
  let pendingFrame: number | null = null;

  const bubble = document.createElement("div");
  bubble.className = BUBBLE_CLASS;
  bubble.setAttribute("role", "dialog");
  bubble.setAttribute("aria-label", text);
  const arrow = document.createElement("span");
  arrow.setAttribute("aria-hidden", "true");
  const body = document.createElement("div");
  body.className = "contents";
  bubble.append(arrow, body);

  function dismiss(): void {
    if (!isUp) return;
    isUp = false;
    if (pendingFrame !== null) cancelAnimationFrame(pendingFrame);
    observer.disconnect();
    window.removeEventListener("resize", schedulePlace);
    window.removeEventListener("scroll", schedulePlace, true);
    anchor.removeEventListener("click", dismiss);
    if (pulseClass !== undefined) anchor.classList.remove(pulseClass);
    m.render(body, null);
    bubble.remove();
    if (shown === handle) shown = null;
    onDismiss?.();
  }

  function place(): void {
    pendingFrame = null;
    if (!isUp) return;
    if (!anchor.isConnected) {
      dismiss();
      return;
    }
    // Measured at its natural size, from the origin, where no earlier position can squeeze it.
    bubble.style.left = "0";
    bubble.style.top = "0";
    const measured = bubble.getBoundingClientRect();
    const placement = placeCoachMark(
      anchor.getBoundingClientRect(),
      { width: Math.ceil(measured.width), height: Math.ceil(measured.height) },
      { width: window.innerWidth, height: window.innerHeight },
    );
    bubble.style.left = `${placement.left}px`;
    bubble.style.top = `${placement.top}px`;
    bubble.dataset.side = placement.side;
    positionArrow(arrow, placement);
  }

  function schedulePlace(): void {
    if (pendingFrame === null) pendingFrame = requestAnimationFrame(place);
  }

  // The control can move or go with any redraw of the page, which is no event of its own. The bubble's own
  // repositioning is a mutation too, and is left out so it cannot schedule itself forever.
  const observer = new MutationObserver((records) => {
    if (records.some((record) => !bubble.contains(record.target))) schedulePlace();
  });

  const handle: CoachMarkHandle = { dismiss };
  shown = handle;
  if (pulseClass !== undefined) anchor.classList.add(pulseClass);
  m.render(body, [
    m("span", { class: "coach-mark-text" }, text),
    m(Button, { variant: "secondary", sm: true, extra: "coach-mark-dismiss self-end", onclick: dismiss }, "Got it"),
  ]);
  document.body.appendChild(bubble);
  observer.observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["class", "style"],
  });
  window.addEventListener("resize", schedulePlace);
  window.addEventListener("scroll", schedulePlace, true);
  anchor.addEventListener("click", dismiss);
  // Last, so that a control already off the page takes down a mark that has everything to take down.
  place();
  return handle;
}

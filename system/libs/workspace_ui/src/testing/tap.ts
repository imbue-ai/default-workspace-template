/**
 * A touchscreen tap in a view test. A browser reports a tap twice over: as the touch pointer's own events, which
 * arrive and leave with the finger, and then as the mouse events it makes up for pages that listen only for those,
 * ending in the click. Nothing takes the made-up pointer away again, so no `mouseleave` follows. A view that answers
 * hover has to tell the two apart, which a test can only check against the whole sequence in the browser's order.
 * The tap's touch events (`touchstart`, `touchend`) are not sent.
 */

const TOUCH = { pointerType: "touch", pointerId: 2, isPrimary: true };

/** Tap an element: the pointer events and the mouse events a browser sends it for one, in order. */
export function tap(element: Element): void {
  element.dispatchEvent(new PointerEvent("pointerover", { ...TOUCH, bubbles: true }));
  element.dispatchEvent(new PointerEvent("pointerenter", TOUCH));
  element.dispatchEvent(new PointerEvent("pointerdown", { ...TOUCH, bubbles: true, cancelable: true }));
  element.dispatchEvent(new PointerEvent("pointerup", { ...TOUCH, bubbles: true }));
  element.dispatchEvent(new PointerEvent("pointerout", { ...TOUCH, bubbles: true }));
  element.dispatchEvent(new PointerEvent("pointerleave", TOUCH));
  element.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
  element.dispatchEvent(new MouseEvent("mouseenter"));
  element.dispatchEvent(new MouseEvent("mousemove", { bubbles: true }));
  element.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
  element.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
}

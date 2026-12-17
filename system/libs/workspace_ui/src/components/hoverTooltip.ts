/**
 * The workspace's tooltip: a single bubble on ``document.body`` rather than
 * next to its target, positioned (fixed) under the target after a hover-intent
 * delay.
 *
 * The desktop's chrome can use neither of the usual tooltip mechanisms.
 * Native ``title`` cannot be timed or styled, and much of the chrome it would
 * sit on is dragged by pointer (a window's title bar, a shortcut icon), where a
 * native tooltip surfacing mid-gesture is noise. A CSS ``::after`` bubble is
 * clipped by the container its trigger sits in: a window's body is
 * ``overflow: hidden`` and the taskbar's entries strip scrolls. A body-level,
 * fixed-position element driven by our own listeners avoids both: it is not a
 * native tooltip, and it is not inside the clipping container.
 *
 * That being the only mechanism that works everywhere in the workspace, it is
 * the one every workspace tooltip uses: 250ms hover-intent delay, keyboard
 * focus too, no fade, centered under the trigger with a 6px gap, flipped above
 * on bottom overflow, clamped to the viewport, dropped when its own trigger is
 * left or blurred and on any click / scroll / resize. The centered-below
 * placement is the default everywhere and callers should not opt out of it
 * lightly -- one placement is what keeps every tooltip in the workspace
 * reading as the same tooltip.
 *
 * **A trigger's whole state is its ``data-hover-tooltip`` attribute**, read at
 * the moment the bubble goes up, with one set of listeners on the document
 * serving every tooltip in the workspace. Nothing is attached per element, so
 * there is nothing to strand: an element stops having a tooltip exactly when
 * the attribute goes away, whether a view passes ``null``, stops spreading the
 * attrs, or is patched over by a different vnode that never had them. The
 * bubble is also re-read while it is up, so a trigger that loses its text or
 * leaves the document takes the bubble with it. A trigger must be IN the
 * document to be heard -- a detached tree never reaches the listeners.
 *
 * A tooltip is one short line. A trigger that has a detail worth a glance -- a
 * reason, a time -- adds it as an optional second line in quieter text
 * (``detail``), which keeps the first line short rather than stretching it.
 *
 * The exceptions are both the same problem: a bubble under the trigger covers
 * the thing the pointer is choosing between. The chat rail takes ``right``,
 * because a rail row sits directly above the row it is being compared against;
 * a list of rows that raise their own tooltips takes ``above``, because the
 * rows below the pointer are what a bubble would cover. ``placeTooltip`` takes
 * an optional ``placement`` for those, defaulting to the shared centered-below
 * behavior everywhere else.
 */

import type m from "mithril";
import { applyPartAttrs, partAttrs } from "../themes/parts";

/** Hover-intent delay before a tooltip appears. */
const TOOLTIP_DELAY_MS = 250;
/** Gap between the trigger and the bubble. */
const TOOLTIP_GAP = 6;
/** Minimum gap from the window edges. */
const TOOLTIP_MARGIN = 6;

/** Whether a tooltip's text wraps. ``"wrap"`` (the default) breaks a long line at 480px, or at a trigger's own
 * ``maxWidth``; ``"nowrap"`` keeps it on one line at any width, for a short readout that must not break where its
 * box is squeezed (near the edge of a chart). */
export type TooltipWrap = "wrap" | "nowrap";

/** What a tooltip says. ``"danger"`` is for one that explains a failure or why something cannot be used (an
 * upload's error, an unavailable choice): the tooltip's shape in the danger banner's colours. */
export type TooltipTone = "default" | "danger";

/** Everything but the wrapping. Literal strings so Tailwind's source scan sees every class. */
const TOOLTIP_SKIN = "type-caption items-center gap-1.5 rounded-md px-2 py-1 text-center shadow-overlay";
const TOOLTIP_FILLS: Record<TooltipTone, string> = {
  default: "bg-surface-inverse text-content-inverse",
  // The danger banner's pair (components/notice.ts).
  danger: "bg-surface-danger text-content-on-danger",
};
const TOOLTIP_WRAP_CLASSES: Record<TooltipWrap, string> = {
  wrap: "max-w-[480px] whitespace-normal",
  nowrap: "whitespace-nowrap",
};

/** The bubble's skin alone, as design-system utilities: what a tooltip looks like, for a still copy of one (a
 * theme's sample, a chart's readout) that places itself. */
export function tooltipClass(wrap: TooltipWrap = "wrap", tone: TooltipTone = "default"): string {
  return `${TOOLTIP_SKIN} ${TOOLTIP_FILLS[tone]} ${TOOLTIP_WRAP_CLASSES[wrap]}`;
}

export const TOOLTIP_CLASS = tooltipClass();

/** The live bubble: the skin, fixed over the page (`hover-tooltip` is a bare marker for tests and devtools, with
 * no CSS attached). `hidden` is the resting state -- ``showBubble`` toggles `display` inline -- and there is
 * deliberately no transition. `z-tooltip` clears the modal overlays. */
function bubbleClass(tone: TooltipTone): string {
  return `hover-tooltip pointer-events-none fixed z-tooltip hidden ${tooltipClass("wrap", tone)}`;
}

/** The second line: the bubble's own text, quieter, and cut off after two lines with an ellipsis -- a glance, not the
 * place to read a long error in full. */
const DETAIL_CLASS: Record<TooltipTone, string> = {
  default: "hover-tooltip-detail line-clamp-2 text-content-inverse-subtle",
  // The danger pair has no quieter text of its own: its text, dimmed.
  danger: "hover-tooltip-detail line-clamp-2 opacity-dimmed",
};

/** The part of a ``DOMRect`` the placement needs. */
export interface TooltipAnchor {
  left: number;
  top: number;
  bottom: number;
  width: number;
}

export interface TooltipSize {
  width: number;
  height: number;
}

export interface TooltipPosition {
  left: number;
  top: number;
}

/**
 * ``"below"`` (the default everywhere) centers the bubble under the trigger.
 * ``"right"`` is the rail's exception -- see the module doc comment -- and
 * places the bubble beside the trigger instead, so it never covers the row
 * underneath.
 */
export type TooltipPlacement = "below" | "above" | "right";

/**
 * Where the bubble goes for the default ``"below"`` placement: centered under
 * the trigger with a ``TOOLTIP_GAP`` gap, flipped above when it would
 * otherwise overflow the bottom (and there is room up there), then clamped
 * ``TOOLTIP_MARGIN`` from the viewport edges.
 */
function placeTooltipBelow(anchor: TooltipAnchor, bubble: TooltipSize, viewport: TooltipSize): TooltipPosition {
  const centered = anchor.left + anchor.width / 2 - bubble.width / 2;
  const below = anchor.bottom + TOOLTIP_GAP;
  const above = anchor.top - bubble.height - TOOLTIP_GAP;
  const overflowsBottom = below + bubble.height > viewport.height - TOOLTIP_MARGIN;
  const top = overflowsBottom && above >= TOOLTIP_MARGIN ? above : below;
  return {
    left: Math.max(TOOLTIP_MARGIN, Math.min(centered, viewport.width - TOOLTIP_MARGIN - bubble.width)),
    top: Math.max(TOOLTIP_MARGIN, top),
  };
}

/**
 * Where the bubble goes for ``"above"`` placement: the mirror of the default,
 * centered OVER the trigger and flipped below on a top overflow.
 */
function placeTooltipAbove(anchor: TooltipAnchor, bubble: TooltipSize, viewport: TooltipSize): TooltipPosition {
  const centered = anchor.left + anchor.width / 2 - bubble.width / 2;
  const above = anchor.top - bubble.height - TOOLTIP_GAP;
  const below = anchor.bottom + TOOLTIP_GAP;
  const overflowsTop = above < TOOLTIP_MARGIN;
  const fitsBelow = below + bubble.height <= viewport.height - TOOLTIP_MARGIN;
  const top = overflowsTop && fitsBelow ? below : above;
  return {
    left: Math.max(TOOLTIP_MARGIN, Math.min(centered, viewport.width - TOOLTIP_MARGIN - bubble.width)),
    top: Math.max(TOOLTIP_MARGIN, top),
  };
}

/**
 * Where the bubble goes for ``"right"`` placement: vertically centered on the
 * trigger, offset ``TOOLTIP_GAP`` to its right, flipped to the trigger's left
 * when it would otherwise overflow the right edge (and there is room over
 * there). Unlike the below/above flip, both axes get the full min-and-max
 * clamp here rather than only the near-edge one: a rail row's tooltip must
 * never run off the right edge of the viewport.
 */
function placeTooltipRight(anchor: TooltipAnchor, bubble: TooltipSize, viewport: TooltipSize): TooltipPosition {
  const verticalCenter = anchor.top + (anchor.bottom - anchor.top) / 2 - bubble.height / 2;
  const right = anchor.left + anchor.width + TOOLTIP_GAP;
  const left = anchor.left - bubble.width - TOOLTIP_GAP;
  const overflowsRight = right + bubble.width > viewport.width - TOOLTIP_MARGIN;
  const preferredLeft = overflowsRight && left >= TOOLTIP_MARGIN ? left : right;
  return {
    left: Math.max(TOOLTIP_MARGIN, Math.min(preferredLeft, viewport.width - TOOLTIP_MARGIN - bubble.width)),
    top: Math.max(TOOLTIP_MARGIN, Math.min(verticalCenter, viewport.height - TOOLTIP_MARGIN - bubble.height)),
  };
}

/**
 * Where the bubble goes, given where the trigger and the bubble itself are.
 * ``placement`` defaults to ``"below"`` -- the shared, shell-matched
 * behavior every caller gets unless it explicitly asks for ``"right"``.
 */
export function placeTooltip(
  anchor: TooltipAnchor,
  bubble: TooltipSize,
  viewport: TooltipSize,
  placement: TooltipPlacement = "below",
): TooltipPosition {
  switch (placement) {
    case "below":
      return placeTooltipBelow(anchor, bubble, viewport);
    case "above":
      return placeTooltipAbove(anchor, bubble, viewport);
    case "right":
      return placeTooltipRight(anchor, bubble, viewport);
  }
}

/** The attribute a trigger carries its text in, the one its optional second line, and the one it names a
 *  non-default placement in. */
const TOOLTIP_ATTR = "data-hover-tooltip";
const DETAIL_ATTR = "data-hover-tooltip-detail";
const PLACEMENT_ATTR = "data-hover-tooltip-placement";
const MAX_WIDTH_ATTR = "data-hover-tooltip-max-width";
const WRAP_ATTR = "data-hover-tooltip-wrap";
const TONE_ATTR = "data-hover-tooltip-tone";

// One bubble is enough: only one tooltip is ever visible, so every trigger
// shares it. ``pendingFor`` and ``shownFor`` name the trigger a scheduled or
// visible bubble belongs to, so a trigger only ever dismisses its own.
let bubbleElement: HTMLDivElement | null = null;
// What the bubble shows, both lines, so a change to either while it is up redraws it.
let shownContent: string | null = null;
let pendingTimer: number | null = null;
let pendingFor: Element | null = null;
let shownFor: Element | null = null;
let isWired = false;
// Watches a SHOWN bubble's trigger, and only then: the trigger can lose its
// text or leave the document while the bubble is up, and neither fires an
// event of its own.
let shownObserver: MutationObserver | null = null;

function ensureBubble(): HTMLDivElement {
  if (bubbleElement === null) {
    bubbleElement = document.createElement("div");
    bubbleElement.className = bubbleClass("default");
    bubbleElement.setAttribute("role", "tooltip");
    applyPartAttrs(bubbleElement, partAttrs("tooltip"));
    document.body.appendChild(bubbleElement);
  }
  return bubbleElement;
}

function cancelPending(): void {
  if (pendingTimer !== null) {
    window.clearTimeout(pendingTimer);
    pendingTimer = null;
  }
  pendingFor = null;
}

function hideBubble(): void {
  if (bubbleElement !== null) {
    bubbleElement.style.display = "none";
  }
  shownFor = null;
  shownObserver?.disconnect();
}

/** Drop the tooltip whoever it belongs to -- what the window-level events do. */
function dropTooltip(): void {
  cancelPending();
  hideBubble();
}

function toneOf(element: Element): TooltipTone {
  return element.getAttribute(TONE_ATTR) === "danger" ? "danger" : "default";
}

function contentKey(text: string, detail: string | null, tone: TooltipTone): string {
  return `${tone}\n${detail === null ? text : `${text}\n${detail}`}`;
}

function showBubble(target: Element, text: string, placement: TooltipPlacement): void {
  const element = ensureBubble();
  const detail = target.getAttribute(DETAIL_ATTR);
  const tone = toneOf(target);
  element.className = bubbleClass(tone);
  // Themes dress the bubble as the ``tooltip`` part; the tone lets one give its error bubble a look of its own.
  if (tone === "default") {
    element.removeAttribute("data-tone");
  } else {
    element.setAttribute("data-tone", tone);
  }
  if (detail === null) {
    element.textContent = text;
  } else {
    const line = document.createElement("span");
    line.textContent = text;
    const second = document.createElement("span");
    second.className = DETAIL_CLASS[tone];
    second.textContent = detail;
    element.replaceChildren(line, second);
  }
  // Two lines stack; one sits in the row the bubble lays its content out in.
  element.style.flexDirection = detail === null ? "" : "column";
  element.style.rowGap = detail === null ? "" : "0";
  shownContent = contentKey(text, detail, tone);
  const isOneLine = target.getAttribute(WRAP_ATTR) === "nowrap";
  const maxWidth = target.getAttribute(MAX_WIDTH_ATTR);
  element.style.whiteSpace = isOneLine ? "nowrap" : "";
  element.style.maxWidth = isOneLine ? "none" : maxWidth === null ? "" : `${maxWidth}px`;
  // Measure at the natural width: clear the width a previous show fixed, and
  // park the bubble at the origin first, since a stale ``left`` would cap the
  // shrink-to-fit width at (viewport - left) and wrap the label.
  element.style.width = "";
  element.style.left = "0";
  element.style.top = "0";
  element.style.visibility = "hidden";
  element.style.display = "inline-flex";
  // getBoundingClientRect, not offsetWidth: offsetWidth rounds the shrink-to-fit
  // width DOWN (e.g. 132.4 -> 132), and fixing the width to that leaves the
  // content a fraction short and wraps the last word. Ceil instead.
  const measured = element.getBoundingClientRect();
  const size = { width: Math.ceil(measured.width), height: Math.ceil(measured.height) };
  const position = placeTooltip(
    target.getBoundingClientRect(),
    size,
    { width: window.innerWidth, height: window.innerHeight },
    placement,
  );
  // Fix the width so the bubble does not reflow if the viewport later changes.
  element.style.width = `${size.width}px`;
  element.style.left = `${position.left}px`;
  element.style.top = `${position.top}px`;
  element.style.visibility = "visible";
  shownFor = target;
  watchShownTrigger(target);
}

/** The text a trigger is offering right now, or null when it is offering none.
 *  Read at every show: the DOM is the only copy, so a bubble cannot outlive the
 *  text that put it up. */
function tooltipTextOf(element: Element): string | null {
  return element.isConnected ? element.getAttribute(TOOLTIP_ATTR) : null;
}

function placementOf(element: Element): TooltipPlacement {
  const named = element.getAttribute(PLACEMENT_ATTR);
  return named === "right" || named === "above" ? named : "below";
}

/** Keep a shown bubble honest: its trigger can lose its text or be torn out of
 *  the document while the pointer still rests on it, and neither is an event. */
function watchShownTrigger(target: Element): void {
  shownObserver ??= new MutationObserver(() => {
    if (shownFor === null) {
      return;
    }
    const text = tooltipTextOf(shownFor);
    if (text === null) {
      hideBubble();
    } else if (shownContent !== contentKey(text, shownFor.getAttribute(DETAIL_ATTR), toneOf(shownFor))) {
      showBubble(shownFor, text, placementOf(shownFor));
    }
  });
  shownObserver.disconnect();
  // The text is watched on the trigger itself; only the leaves-the-document
  // check needs the whole tree, and that is childList alone -- watching every
  // element's attributes would put a record on every unrelated DOM write while
  // a bubble happens to be up.
  shownObserver.observe(target, { attributeFilter: [TOOLTIP_ATTR, DETAIL_ATTR, TONE_ATTR] });
  shownObserver.observe(document.body, { childList: true, subtree: true });
}

/** The trigger an event happened inside, or null when it happened outside every
 *  trigger. ``closest``, so the whole subtree of a trigger counts as the
 *  trigger -- a hover over a button's icon is a hover over the button. */
function triggerOf(eventTarget: EventTarget | null): Element | null {
  return eventTarget instanceof Element ? eventTarget.closest(`[${TOOLTIP_ATTR}]`) : null;
}

function showNow(target: Element): void {
  cancelPending();
  const text = tooltipTextOf(target);
  if (text !== null) {
    showBubble(target, text, placementOf(target));
  }
}

function onPointerOver(event: Event): void {
  const target = triggerOf(event.target);
  if (target === null) {
    // Off every trigger: the pointer has left whatever was up or queued.
    dropTooltip();
    return;
  }
  // Only an entry into the trigger counts. ``mouseover`` also fires for boundaries
  // WITHIN one trigger (its icon and its own padding are two elements), and a
  // dismissal -- a click above all -- clears ``shownFor`` and ``pendingFor``, so
  // without this a dismissed bubble comes back on a twitch that never left.
  const from = event instanceof MouseEvent ? event.relatedTarget : null;
  if (from instanceof Node && target.contains(from)) {
    return;
  }
  if (target === shownFor || target === pendingFor) {
    return;
  }
  cancelPending();
  hideBubble();
  pendingFor = target;
  pendingTimer = window.setTimeout(() => showNow(target), TOOLTIP_DELAY_MS);
}

function onPointerOut(event: Event): void {
  const target = triggerOf(event.target);
  if (target === null) {
    return;
  }
  // Moving within one trigger's own subtree is not leaving it.
  const to = event instanceof MouseEvent ? event.relatedTarget : null;
  if (to instanceof Node && target.contains(to)) {
    return;
  }
  if (target === shownFor || target === pendingFor) {
    dropTooltip();
  }
}

// Keyboard focus only -- not focus that came from a mouse click, which would
// flash the tooltip and then immediately hide it on the click.
function onFocusIn(event: Event): void {
  const target = triggerOf(event.target);
  if (target !== null && target.matches(":focus-visible")) {
    showNow(target);
  }
}

// Only the tooltip's OWN trigger losing focus drops it, as with the pointer:
// ``focusout`` bubbles to the document, so an unrelated focus move (a rename
// editor opening, a dialog taking focus) would otherwise take down a bubble the
// pointer is still resting on.
function onFocusOut(event: Event): void {
  const target = triggerOf(event.target);
  if (target !== null && (target === shownFor || target === pendingFor)) {
    dropTooltip();
  }
}

function wireListeners(): void {
  // Views are also built without a browser (the chat app walks vnodes in plain
  // node tests, where `document` is a stub and there is no `window` at all),
  // and building one must not require either. Nothing can be hovered there, so
  // there is nothing to wire.
  if (isWired || typeof window === "undefined" || typeof document === "undefined") {
    return;
  }
  isWired = true;
  // One set of listeners for every tooltip in the workspace: the text lives on
  // the elements, so nothing here is per-trigger. ``mouseover``/``mouseout``
  // rather than enter/leave because only these bubble to the document.
  document.addEventListener("mouseover", onPointerOver);
  document.addEventListener("mouseout", onPointerOut);
  document.addEventListener("focusin", onFocusIn);
  document.addEventListener("focusout", onFocusOut);
  // Any click, wherever it lands: a press is the user acting rather than
  // reading, and the thing they pressed may well move what is underneath.
  document.addEventListener("click", dropTooltip, true);
  // Any scroll (capture, so nested scrollers count), resize or window blur
  // slides the trigger out from under a shown bubble, so drop it.
  window.addEventListener("scroll", dropTooltip, true);
  window.addEventListener("resize", dropTooltip);
  window.addEventListener("blur", dropTooltip);
}

/**
 * Give an element a tooltip, or take it away with ``null``. For DOM this
 * workspace builds by hand (the lightbox); mithril views
 * spread ``hoverTooltipAttrs`` instead. Removing the element needs no cleanup:
 * nothing is attached to it.
 */
export function setHoverTooltip(element: Element, text: string | null, placement: TooltipPlacement = "below"): void {
  wireListeners();
  if (text === null) {
    element.removeAttribute(TOOLTIP_ATTR);
  } else {
    element.setAttribute(TOOLTIP_ATTR, text);
  }
  if (placement === "below") {
    element.removeAttribute(PLACEMENT_ATTR);
  } else {
    element.setAttribute(PLACEMENT_ATTR, placement);
  }
}

/**
 * The mithril form: spread into an element's attrs in place of a native
 * ``title``, e.g. ``m("button", { onclick, ...hoverTooltipAttrs("Close") })``.
 * The element keeps its own ``aria-label`` -- the bubble is decoration, not an
 * accessible name. ``placement`` defaults to the shared centered-below
 * behavior; pass ``"right"`` only for the rail's exception (see the module
 * doc comment).
 *
 * ``text`` is ``null`` for no tooltip, and so is dropping these attrs
 * altogether: both leave the element without the attribute, which is the whole
 * of the state. That is why the text lives in an attribute rather than in a
 * closure held by lifecycle hooks -- mithril patches the same element across
 * redraws and runs only the current vnode's hooks, so anything a vanished
 * spread left behind would have nothing to clean it up.
 */
export function hoverTooltipAttrs(
  text: string | null,
  placement: TooltipPlacement = "below",
  options: { maxWidth?: number; detail?: string | null; wrap?: TooltipWrap; tone?: TooltipTone } = {},
): m.Attributes {
  wireListeners();
  // Null values are what mithril removes an attribute for, on the update where
  // they appear -- so a caller passing null, and a caller dropping the spread,
  // land in the same place.
  return {
    [TOOLTIP_ATTR]: text,
    [PLACEMENT_ATTR]: placement === "below" ? null : placement,
    // A narrower bubble for a sentence or two of explanation, which reads better wrapped than in one long line.
    [MAX_WIDTH_ATTR]: options.maxWidth ?? null,
    // One line at any width; a maxWidth has nothing to wrap at then.
    [WRAP_ATTR]: options.wrap === "nowrap" ? "nowrap" : null,
    // The optional second line, in quieter text under the first.
    [DETAIL_ATTR]: text === null ? null : (options.detail ?? null),
    // The danger fill, for a tooltip that explains a failure.
    [TONE_ATTR]: text === null || options.tone !== "danger" ? null : "danger",
  };
}

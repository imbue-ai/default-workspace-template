/**
 * The show-around tour's card, the badge the tour leaves when exited early, the pause notice it shows when the
 * agent's reply interrupted it (the new-onboarding spec, section 2.6), and the coach card a page asks for
 * (``shell:show-coach-card``): that page's words and one button, under the control of the Imbue Studio chrome it
 * names, or popped out of the avatar as the tour's own avatar cards are. One fixed box over the desktop, filled with
 * the inverse surface: the card's words, its bullets, a picture or a link when the card has one, and a footer with
 * Exit, Back, how far along the tour is, and Next (Done on the last card). Where it sits comes from
 * ``model/tourPlacement``: beside the shell's own target when the card has one (up and to the right of the launcher
 * field, clear of the taskbar's entries beside the field and of the onboarding checklist above it; beside the
 * avatar's window, or over its right edge when the window leaves no room), popped out of the avatar otherwise, and
 * under the Imbue Studio chrome for a card about one of its controls. Targets move (a window opens, the avatar is
 * dragged), so the card measures again on every redraw, on resize, and on a short interval, and slides from one
 * place to the next where motion is welcome. ``TourRing`` rings the avatar's window while a card points at it.
 * Markers the tests use: ``data-tour-card``, ``data-tour-badge``, ``data-tour-paused``, ``data-tour-coach``,
 * ``data-tour-exit``, ``data-tour-back``, ``data-tour-count``, ``data-tour-next``, ``data-tour-link``,
 * ``data-tour-ring``.
 */

import m from "mithril";
import { Button, buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { popoverArrowStyle } from "@imbue/workspace-ui/src/components/popover";
import type { TourController, TourState } from "../model/tour";
import type { ChromeAnchor, CoachPlace, TourCard as TourCardRecord, TourTarget } from "../model/tourCards";
import {
  COACH_CARD_BUTTON_LABEL,
  TOUR_EXIT_BADGE_BUTTON_LABEL,
  TOUR_EXIT_BADGE_TEXT,
  TOUR_PAUSED_BUTTON_LABEL,
  TOUR_PAUSED_TEXT,
  isTargetRinged,
  tourTargetSelectors,
} from "../model/tourCards";
import type { Box, Size, TourPlacement } from "../model/tourPlacement";
import { placeBesideOrOver, placeByAvatar, placeUnderChrome, placeUpAndRightOf } from "../model/tourPlacement";

const CARD_WIDTH_PX = 360;
const IMAGE_CARD_WIDTH_PX = 440;
/** How often the card re-measures what it points at while shown. */
const FOLLOW_INTERVAL_MS = 400;
/** The height the box's arrow is worked out at in its first draw, which is invisible, before ``place`` has measured
 *  the box. */
const UNMEASURED_HEIGHT_PX = 160;
/** The box's look. Its 1px edge is transparent, under the box's own fill: ``popoverArrowStyle`` holds the arrow out
 *  past a card's 1px edge, and without one the arrow's widest point would stand clear of the box. */
const CARD_CLASS =
  "tour-card fixed z-popover rounded-xl border border-transparent bg-surface-inverse p-5 text-content-inverse " +
  "shadow-overlay";
const SLIDE_CLASS = "motion-safe:transition-[left,top] motion-safe:duration-gesture motion-safe:ease-emphasized";

/** Where the card's targets are looked up: the root the shell's markers are under, and the window the avatar's
 *  pinned entry stands for (null when there is none). */
export interface TourTargetLookup {
  readonly root: ParentNode;
  readonly avatarWindowId: string | null;
}

export interface TourCardAttrs {
  readonly tour: TourController;
  readonly avatarWindowId: string | null;
  /** Opens the card's link where a link of the shell's own chrome opens (the store's link routing). */
  readonly openLink: (url: string) => void;
  /** Where the shell's markers are looked up; the document by default. */
  readonly root?: ParentNode;
  readonly viewport?: Size;
}

function boxOf(element: Element | null): Box | null {
  if (element === null) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width === 0 && rect.height === 0) return null;
  return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
}

/** The first of the shell's markers the card's target is found at, else null. */
export function findTargetBox(root: ParentNode, selectors: readonly string[]): Box | null {
  for (const selector of selectors) {
    const box = boxOf(root.querySelector(selector));
    if (box !== null) return box;
  }
  return null;
}

function findTourTarget(lookup: TourTargetLookup, target: TourTarget): Box | null {
  return findTargetBox(lookup.root, tourTargetSelectors(target, lookup.avatarWindowId));
}

/** Which end of the chrome's title bar a control is at: the workspace's name is at the left end; Settings (which
 *  holds a workspace's permissions and its settings), Share and Report a bug are at the right end. */
export function chromeSideOf(anchor: ChromeAnchor): "left" | "right" {
  switch (anchor) {
    case "workspace-switcher":
      return "left";
    case "permissions":
    case "settings":
    case "share":
    case "help":
      return "right";
  }
}

/** A paragraph's words, each run between a pair of ``**`` in bold. */
function boldRuns(paragraph: string): m.Children[] {
  return paragraph
    .split(/\*\*(.+?)\*\*/)
    .map((run, index) => (index % 2 === 1 ? m("strong", run) : run))
    .filter((run) => run !== "");
}

/** A card's text as paragraphs in the card's own colour: one per blank-line break, each after the first a step down
 *  from the last. */
export function textParagraphs(text: string): m.Children[] {
  return text
    .split("\n\n")
    .map((paragraph, index) =>
      m("p", { class: `${index === 0 ? "m-0" : "mt-2 mb-0"} type-body` }, boldRuns(paragraph)),
    );
}

/** What the box shows when it is not a card: the exit badge at the launcher, the pause notice by the avatar, or a
 *  page's coach card at the place it names. */
export type TourNotice = "badge" | "paused" | { readonly coachPlace: CoachPlace };

/** Where the box goes for ``subject`` (a card or a notice), given its own size. */
export function placeCard(
  subject: TourCardRecord | TourNotice,
  cardSize: Size,
  lookup: TourTargetLookup,
  viewport: Size,
): TourPlacement {
  if (typeof subject === "object" && "coachPlace" in subject && "chromeAnchor" in subject.coachPlace) {
    return placeUnderChrome(chromeSideOf(subject.coachPlace.chromeAnchor), cardSize, viewport);
  }
  const avatar = findTourTarget(lookup, "avatar");
  if (typeof subject === "object" && "coachPlace" in subject) return placeByAvatar(avatar, cardSize, viewport);
  if (subject === "paused") return placeByAvatar(avatar, cardSize, viewport);
  if (subject === "badge") return placeAtTarget("launcher", avatar, cardSize, lookup, viewport);
  const card = subject;
  if (card.chromeAnchor !== null) return placeUnderChrome(chromeSideOf(card.chromeAnchor), cardSize, viewport);
  if (card.target === null || card.target === "avatar") return placeByAvatar(avatar, cardSize, viewport);
  return placeAtTarget(card.target, avatar, cardSize, lookup, viewport);
}

/** By the shell's own ``target``, or out of the avatar when it is not drawn. A card at the launcher goes up and to
 *  the right of the field: the taskbar's entries stand beside the field and take the user's clicks, and the
 *  onboarding checklist stands above it at the end of the tour. */
function placeAtTarget(
  target: Exclude<TourTarget, "avatar">,
  avatar: Box | null,
  cardSize: Size,
  lookup: TourTargetLookup,
  viewport: Size,
): TourPlacement {
  const box = findTourTarget(lookup, target);
  if (box === null) return placeByAvatar(avatar, cardSize, viewport);
  switch (target) {
    case "launcher":
      return placeUpAndRightOf(box, cardSize, viewport);
    case "avatar-window":
      return placeBesideOrOver(box, cardSize, viewport);
  }
}

/** What the box shows in place of a card: where it goes, what it says, the label of its one button, and what the
 *  button does. */
interface NoticeShown {
  readonly subject: TourNotice;
  readonly text: string;
  readonly buttonLabel: string;
  readonly dismiss: (tour: TourController) => void;
}

/** The notice ``state`` shows, or null while a card (or nothing) is shown. */
function noticeShown(state: TourState): NoticeShown | null {
  switch (state.phase) {
    case "exit-badge":
      return {
        subject: "badge",
        text: TOUR_EXIT_BADGE_TEXT,
        buttonLabel: TOUR_EXIT_BADGE_BUTTON_LABEL,
        dismiss: (tour) => tour.dismissBadge(),
      };
    case "paused":
      return {
        subject: "paused",
        text: TOUR_PAUSED_TEXT,
        buttonLabel: TOUR_PAUSED_BUTTON_LABEL,
        dismiss: (tour) => tour.dismissPause(),
      };
    case "coach":
      return {
        subject: { coachPlace: state.place },
        text: state.text,
        buttonLabel: COACH_CARD_BUTTON_LABEL,
        dismiss: (tour) => tour.dismissCoach(),
      };
    case "idle":
    case "card":
      return null;
  }
}

/** A card's footer: Exit and Back quiet, together; how far along the tour is; Next (or the card's own label). */
function cardFooter(tour: TourController, state: TourState): m.Children {
  const index = state.phase === "card" ? state.index : null;
  const cards = tour.getCards();
  const isLast = index === cards.length - 1;
  return m("div", { class: "mt-4 flex items-center gap-1" }, [
    m(Button, { variant: "ghost-inverse", sm: true, "data-tour-exit": "", onclick: () => tour.exit() }, "Exit"),
    index !== null && index > 0
      ? m(Button, { variant: "ghost-inverse", sm: true, "data-tour-back": "", onclick: () => tour.back() }, "Back")
      : null,
    index === null
      ? null
      : m(
          "span",
          { "data-tour-count": "", class: "ml-auto pr-2 type-caption text-content-inverse-subtle" },
          `${index + 1} of ${cards.length}`,
        ),
    m(
      Button,
      { variant: "secondary", sm: true, "data-tour-next": "", onclick: () => tour.next() },
      tour.shownCard()?.buttonLabel ?? (isLast ? "Done" : "Next"),
    ),
  ]);
}

/** Where the box goes, and how wide it is, for what the tour shows now at ``height``. */
function boxPlacement(
  attrs: TourCardAttrs,
  height: number,
): { readonly placement: TourPlacement; readonly width: number } {
  const card = attrs.tour.shownCard();
  const notice = noticeShown(attrs.tour.getState());
  const width = card?.image !== null && card?.image !== undefined ? IMAGE_CARD_WIDTH_PX : CARD_WIDTH_PX;
  const lookup = { root: attrs.root ?? document, avatarWindowId: attrs.avatarWindowId };
  const viewport = attrs.viewport ?? { width: window.innerWidth, height: window.innerHeight };
  return { placement: placeCard(notice?.subject ?? card ?? "badge", { width, height }, lookup, viewport), width };
}

export function TourCard(): m.Component<TourCardAttrs> {
  let size: Size | null = null;
  /** Whether the box has been drawn where it belongs once, after which it slides from one place to the next; its
   *  first placing is not a move anyone should see. */
  let isPlaced = false;
  let followTimer: ReturnType<typeof setInterval> | null = null;
  const onResize = (): void => m.redraw();

  /** Measure the box and put it where that size places it before the frame is painted, so it never shows at, or
   *  slides toward, a place worked out from the size of what it held before. A new size draws the box again, for
   *  its arrow and, the first time, to show it. */
  function place(vnode: m.VnodeDOM<TourCardAttrs>): void {
    const element = vnode.dom as HTMLElement;
    const measured = { width: element.offsetWidth, height: element.offsetHeight };
    const isResized = size === null || size.width !== measured.width || size.height !== measured.height;
    size = measured;
    const { placement } = boxPlacement(vnode.attrs, measured.height);
    element.style.left = `${placement.left}px`;
    element.style.top = `${placement.top}px`;
    if (isResized) m.redraw();
  }

  return {
    oncreate(vnode) {
      place(vnode);
      followTimer = setInterval(() => m.redraw(), FOLLOW_INTERVAL_MS);
      window.addEventListener("resize", onResize);
    },
    onupdate(vnode) {
      if (size !== null) isPlaced = true;
      place(vnode);
    },
    onremove() {
      if (followTimer !== null) clearInterval(followTimer);
      followTimer = null;
      window.removeEventListener("resize", onResize);
    },
    view(vnode) {
      const { tour, openLink } = vnode.attrs;
      const state = tour.getState();
      const card = tour.shownCard();
      const notice = noticeShown(state);
      const { placement, width } = boxPlacement(vnode.attrs, size?.height ?? UNMEASURED_HEIGHT_PX);
      const arrow = placement.arrow;
      const text = notice?.text ?? card?.text ?? "";
      const bullets = notice === null ? (card?.bullets ?? null) : null;
      const link = notice === null ? (card?.link ?? null) : null;
      const image = notice === null ? (card?.image ?? null) : null;
      return m(
        "div",
        {
          role: "dialog",
          "aria-live": "polite",
          "data-tour-card": notice === null ? card?.id : undefined,
          "data-tour-badge": state.phase === "exit-badge" ? "" : undefined,
          "data-tour-paused": state.phase === "paused" ? "" : undefined,
          "data-tour-coach":
            state.phase === "coach"
              ? "chromeAnchor" in state.place
                ? state.place.chromeAnchor
                : state.place.target
              : undefined,
          class: `${CARD_CLASS} ${size === null ? "invisible" : isPlaced ? SLIDE_CLASS : ""}`,
          // Its left and top are written by ``place``, once it has been measured.
          style: { width: `${width}px` },
        },
        [
          arrow === null
            ? null
            : m("span", {
                "aria-hidden": "true",
                class: "tour-arrow absolute size-2.5 rotate-45 bg-surface-inverse",
                style: popoverArrowStyle(arrow.side, arrow.offset),
              }),
          ...textParagraphs(text),
          bullets === null
            ? null
            : m(
                "ul",
                { class: "mt-2 mb-0 list-disc pl-5 type-body" },
                bullets.map((line) => m("li", line)),
              ),
          image === null
            ? null
            : m("img", {
                src: image.url,
                alt: image.alt,
                class: "mt-3 w-full rounded-md bg-surface-sunken object-contain",
                style: { aspectRatio: `${image.aspect}` },
              }),
          link === null
            ? null
            : m("div", { class: "mt-4 flex justify-center" }, [
                m(
                  "a",
                  {
                    "data-tour-link": "",
                    href: link.url,
                    target: "_blank",
                    rel: "noopener",
                    class: buttonClass("secondary", { sm: true }),
                    onclick: (event: MouseEvent) => {
                      // A plain click goes the shell's way; a modified or middle click keeps the browser's.
                      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
                        return;
                      }
                      event.preventDefault();
                      openLink(link.url);
                    },
                  },
                  link.label,
                ),
              ]),
          notice !== null
            ? m("div", { class: "mt-4 flex justify-end" }, [
                m(
                  Button,
                  { variant: "secondary", sm: true, "data-tour-next": "", onclick: () => notice.dismiss(tour) },
                  notice.buttonLabel,
                ),
              ])
            : cardFooter(tour, state),
        ],
      );
    },
  };
}

export interface TourRingAttrs {
  readonly tour: TourController;
  readonly avatarWindowId: string | null;
  /** Where the shell's markers are looked up; the document by default. */
  readonly root?: ParentNode;
}

/** The ring around what the card on screen points at, when the shell rings that target (``isTargetRinged``): an
 *  element at that target's box, whose band the stylesheet draws just outside it (``.tour-ring``), taking no
 *  clicks. It is drawn on the layer just above the windows, so menus, notices and the card stay over it. It follows
 *  the target on the redraws the card asks for. */
export function TourRing(): m.Component<TourRingAttrs> {
  return {
    view(vnode) {
      const target = vnode.attrs.tour.shownCard()?.target ?? null;
      if (target === null || !isTargetRinged(target)) return null;
      const box = findTourTarget(
        { root: vnode.attrs.root ?? document, avatarWindowId: vnode.attrs.avatarWindowId },
        target,
      );
      if (box === null) return null;
      return m("div", {
        "aria-hidden": "true",
        "data-tour-ring": target,
        class: "tour-ring pointer-events-none fixed z-floating",
        style: { left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px`, height: `${box.height}px` },
      });
    },
  };
}

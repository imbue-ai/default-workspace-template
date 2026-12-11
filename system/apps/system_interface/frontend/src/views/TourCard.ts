/**
 * The show-around tour's card, the badge the tour leaves when exited early, the pause notice it shows when the
 * agent's reply interrupted it (the new-onboarding spec, section 2.6), and the coach card a page asks for
 * (``shell:show-coach-card``): that page's words and one button, under the control of the Imbue Studio chrome it
 * names, or said by the avatar as the tour's own avatar cards are. One fixed box over the desktop, filled with the
 * accent's solid, with an arrow at what it is about: the card's words, its bullets, a picture or a link when the card has
 * one, and a footer with Exit, Back, how far along the tour is, and Next (Done on the last card). Where it sits comes
 * from ``model/tourPlacement``: beside the avatar as a speech bubble; beside the launcher's field; beside a control
 * in the agent's chat where the chat's page says it is
 * (``shell:tour-target``), and beside the chat's window, or over its right edge, until it says; and under the Imbue
 * Studio chrome's control for a card about one, where the chrome says it is (``minds:chrome-anchor-box``), or where
 * the chrome's layout puts it while it has not said. Targets move (a window opens, the avatar is dragged), so the card
 * measures again on every redraw, on resize, and on a short interval, asking the chat's page and the chrome again
 * each time, and slides from one place to the next where motion is welcome. ``TourRing`` rings the chat's control,
 * or its window until the page has said where the control is.
 * Markers the tests use: ``data-tour-card``, ``data-tour-badge``, ``data-tour-paused``, ``data-tour-coach``,
 * ``data-tour-exit``, ``data-tour-back``, ``data-tour-count``, ``data-tour-next``, ``data-tour-link``,
 * ``data-tour-arrow``, ``data-tour-ring``.
 */

import m from "mithril";
import { Button, buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { SHELL_CHROME_ANCHORS } from "@imbue/workspace-ui/src/app_contract";
import type { PopoverSide } from "@imbue/workspace-ui/src/components/popover";
import type { TourController, TourState } from "../model/tour";
import type {
  ChromeAnchor,
  CoachPlace,
  PageTourTarget,
  TourCard as TourCardRecord,
  TourTarget,
} from "../model/tourCards";
import {
  COACH_CARD_BUTTON_LABEL,
  TOUR_EXIT_BADGE_BUTTON_LABEL,
  TOUR_EXIT_BADGE_TEXT,
  TOUR_PAUSED_BUTTON_LABEL,
  TOUR_PAUSED_TEXT,
  avatarWindowSelector,
  isPageTarget,
  tourTargetSelectors,
} from "../model/tourCards";
import type { Box, Size, TourPlacement } from "../model/tourPlacement";
import {
  guessChromeControl,
  placeAtAvatar,
  placeBeside,
  placeBesideOrOver,
  placeUnderChrome,
} from "../model/tourPlacement";

const CARD_WIDTH_PX = 360;
const IMAGE_CARD_WIDTH_PX = 440;
/** How often the card re-measures what it points at while shown. */
const FOLLOW_INTERVAL_MS = 400;
/** The height the box's arrow is worked out at in its first draw, which is invisible, before ``place`` has measured
 *  the box. */
const UNMEASURED_HEIGHT_PX = 160;
const CARD_CLASS =
  "tour-card fixed z-popover rounded-xl bg-surface-accent-bold p-6 text-content-inverse shadow-overlay";
const SLIDE_CLASS = "motion-safe:transition-[left,top] motion-safe:duration-gesture motion-safe:ease-emphasized";
/** The arrow: a square this wide turned on its corner, filled as the card is, its centre this far inside the card's
 *  edge, so what stands out past the edge reads as a speech bubble's tail. */
const ARROW_SIZE_PX = 14;
const ARROW_CENTRE_INSET_PX = 2;
const ARROW_CLASS = "absolute size-3.5 rotate-45 bg-surface-accent-bold";
/** How far a control's ring stands clear of the control. */
const CONTROL_RING_GAP_PX = 1;

/** The controls of the agent's chat a card can point at: where the chat's page last said one is, on this document's
 *  viewport (null until it says, when it shows none, and when its window is not on screen here), and how to ask it
 *  again (its answer redraws). */
export interface PageTargets {
  readonly boxOf: (target: PageTourTarget) => Box | null;
  readonly locate: (target: PageTourTarget) => void;
}

/** The Imbue Studio chrome's own controls a card can stand under: where the chrome last said one is, on this
 *  document's viewport (null when it shows none, undefined until it says), how to ask it again (its answer redraws;
 *  a chrome that does not say is not asked), and whether it runs on a Mac, which decides where a control is taken to
 *  be until it says. */
export interface ChromeTargets {
  readonly boxOf: (anchor: ChromeAnchor) => Box | null | undefined;
  readonly locate: (anchor: ChromeAnchor) => void;
  readonly isMac: boolean;
}

/** Where the card's targets are looked up: the root the shell's markers are under, the window the avatar's pinned
 *  entry stands for (null when there is none), the controls of that window's page, and the chrome's own. */
export interface TourTargetLookup {
  readonly root: ParentNode;
  readonly avatarWindowId: string | null;
  readonly pageTargets: PageTargets;
  readonly chrome: ChromeTargets;
}

export interface TourCardAttrs {
  readonly tour: TourController;
  readonly avatarWindowId: string | null;
  readonly pageTargets: PageTargets;
  readonly chrome: ChromeTargets;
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

function findShellTarget(lookup: TourTargetLookup, target: Exclude<TourTarget, PageTourTarget>): Box | null {
  return findTargetBox(lookup.root, tourTargetSelectors(target));
}

function findAvatarWindow(root: ParentNode, avatarWindowId: string | null): Box | null {
  return avatarWindowId === null ? null : findTargetBox(root, [avatarWindowSelector(avatarWindowId)]);
}

/** Under the chrome's control ``anchor``: where the chrome said it is, or until it says, where its layout puts it. */
function placeUnderChromeControl(
  anchor: ChromeAnchor,
  cardSize: Size,
  chrome: ChromeTargets,
  viewport: Size,
): TourPlacement {
  const said = chrome.boxOf(anchor);
  const control = said === undefined ? guessChromeControl(anchor, chrome.isMac, viewport.width) : said;
  return placeUnderChrome(control, cardSize, viewport);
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
    return placeUnderChromeControl(subject.coachPlace.chromeAnchor, cardSize, lookup.chrome, viewport);
  }
  const avatar = findShellTarget(lookup, "avatar");
  if (typeof subject === "object" && "coachPlace" in subject) return placeAtAvatar(avatar, cardSize, viewport);
  if (subject === "paused") return placeAtAvatar(avatar, cardSize, viewport);
  if (subject === "badge") return placeAtTarget("launcher", avatar, cardSize, lookup, viewport);
  const card = subject;
  if (card.chromeAnchor !== null) return placeUnderChromeControl(card.chromeAnchor, cardSize, lookup.chrome, viewport);
  if (card.target === null || card.target === "avatar") return placeAtAvatar(avatar, cardSize, viewport);
  return placeAtTarget(card.target, avatar, cardSize, lookup, viewport);
}

/** Beside ``target``, or said by the avatar when it is not on screen. A control of the chat's is where its page says
 *  it is; until the page says, the card stands beside the chat's window, or over its right edge. */
function placeAtTarget(
  target: Exclude<TourTarget, "avatar">,
  avatar: Box | null,
  cardSize: Size,
  lookup: TourTargetLookup,
  viewport: Size,
): TourPlacement {
  if (!isPageTarget(target)) {
    const field = findShellTarget(lookup, target);
    return field === null ? placeAtAvatar(avatar, cardSize, viewport) : placeBeside(field, cardSize, viewport);
  }
  const control = lookup.pageTargets.boxOf(target);
  if (control !== null) return placeBeside(control, cardSize, viewport);
  const chatWindow = findAvatarWindow(lookup.root, lookup.avatarWindowId);
  return chatWindow === null
    ? placeAtAvatar(avatar, cardSize, viewport)
    : placeBesideOrOver(chatWindow, cardSize, viewport);
}

/** Where the arrow sits in the card: on the edge that faces the target (the card is on ``side`` of it), its centre
 *  ``offset`` px along that edge from the edge's start and ``ARROW_CENTRE_INSET_PX`` inside it. */
function arrowStyle(side: PopoverSide, offset: number): Record<string, string> {
  const along = `${offset - ARROW_SIZE_PX / 2}px`;
  const out = `${ARROW_CENTRE_INSET_PX - ARROW_SIZE_PX / 2}px`;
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

/** A card's footer: Exit and Back quiet, together; how far along the tour is; Next (or the card's own label). Their
 *  colours on the accent are the stylesheet's (``.tour-card``). */
function cardFooter(tour: TourController, state: TourState): m.Children {
  const index = state.phase === "card" ? state.index : null;
  const cards = tour.getCards();
  const isLast = index === cards.length - 1;
  return m("div", { class: "mt-4 flex items-center gap-1" }, [
    m(Button, { variant: "ghost", sm: true, round: true, "data-tour-exit": "", onclick: () => tour.exit() }, "Exit"),
    index !== null && index > 0
      ? m(
          Button,
          { variant: "ghost", sm: true, round: true, "data-tour-back": "", onclick: () => tour.back() },
          "Back",
        )
      : null,
    index === null
      ? null
      : m("span", { "data-tour-count": "", class: "ml-auto pr-2 type-caption" }, `${index + 1} of ${cards.length}`),
    m(
      Button,
      { variant: "secondary", sm: true, round: true, "data-tour-next": "", onclick: () => tour.next() },
      tour.shownCard()?.buttonLabel ?? (isLast ? "Done" : "Next"),
    ),
  ]);
}

function lookupOf(attrs: TourCardAttrs): TourTargetLookup {
  return {
    root: attrs.root ?? document,
    avatarWindowId: attrs.avatarWindowId,
    pageTargets: attrs.pageTargets,
    chrome: attrs.chrome,
  };
}

/** Where the box goes, and how wide it is, for what the tour shows now at ``height``. */
function boxPlacement(
  attrs: TourCardAttrs,
  height: number,
): { readonly placement: TourPlacement; readonly width: number } {
  const card = attrs.tour.shownCard();
  const notice = noticeShown(attrs.tour.getState());
  const width = card?.image !== null && card?.image !== undefined ? IMAGE_CARD_WIDTH_PX : CARD_WIDTH_PX;
  const viewport = attrs.viewport ?? { width: window.innerWidth, height: window.innerHeight };
  return {
    placement: placeCard(notice?.subject ?? card ?? "badge", { width, height }, lookupOf(attrs), viewport),
    width,
  };
}

/** The control of the chat's the card on screen is about, or null. */
function shownPageTarget(tour: TourController): PageTourTarget | null {
  const target = tour.shownCard()?.target ?? null;
  return target !== null && isPageTarget(target) ? target : null;
}

export function TourCard(): m.Component<TourCardAttrs> {
  let size: Size | null = null;
  /** Whether the box has been drawn where it belongs once, after which it slides from one place to the next; its
   *  first placing is not a move anyone should see. */
  let isPlaced = false;
  let followTimer: ReturnType<typeof setInterval> | null = null;
  /** The attributes of the latest draw, which the follow timer asks with. */
  let latest: TourCardAttrs | null = null;
  /** The control of the chat's last asked about, so a card that comes up about another one asks at once. */
  let askedTarget: PageTourTarget | null = null;
  const onResize = (): void => {
    if (latest !== null) askForChromeControls(latest);
    m.redraw();
  };

  /** Ask the chat's page where the control the card is about is: on every follow tick, and at once when the card
   *  on screen comes to be about another one. */
  function askForPageTarget(attrs: TourCardAttrs, isTick: boolean): void {
    const target = shownPageTarget(attrs.tour);
    if (target !== null && (isTick || target !== askedTarget)) attrs.pageTargets.locate(target);
    askedTarget = target;
  }

  /** Ask the chrome where each of its controls is: every one, not the shown card's alone, so that a card coming up
   *  about one already knows where it is. */
  function askForChromeControls(attrs: TourCardAttrs): void {
    for (const anchor of SHELL_CHROME_ANCHORS) attrs.chrome.locate(anchor);
  }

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
      latest = vnode.attrs;
      askForPageTarget(vnode.attrs, false);
      askForChromeControls(vnode.attrs);
      place(vnode);
      followTimer = setInterval(() => {
        if (latest !== null) {
          askForPageTarget(latest, true);
          askForChromeControls(latest);
        }
        m.redraw();
      }, FOLLOW_INTERVAL_MS);
      window.addEventListener("resize", onResize);
    },
    onupdate(vnode) {
      latest = vnode.attrs;
      askForPageTarget(vnode.attrs, false);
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
                "data-tour-arrow": arrow.side,
                class: ARROW_CLASS,
                style: arrowStyle(arrow.side, arrow.offset),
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
                    class: buttonClass("secondary", { round: true }),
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
                  {
                    variant: "secondary",
                    sm: true,
                    round: true,
                    "data-tour-next": "",
                    onclick: () => notice.dismiss(tour),
                  },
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
  readonly pageTargets: PageTargets;
  /** Where the shell's markers are looked up; the document by default. */
  readonly root?: ParentNode;
}

/** The ring around the control of the chat's the card on screen points at, or around the chat's window until its
 *  page has said where the control is: an element at that box (a control's grown by ``CONTROL_RING_GAP_PX``),
 *  whose band the stylesheet draws just outside it (``.tour-ring``), taking no clicks. It is drawn on the layer just
 *  above the windows, so menus, notices and the card stay over it. It follows the target on the redraws the card
 *  asks for. The avatar and the launcher's field are not ringed: the card's arrow is on them, and the Imbue Studio
 *  chrome rings its own controls. */
export function TourRing(): m.Component<TourRingAttrs> {
  return {
    view(vnode) {
      const { tour, avatarWindowId, pageTargets, root = document } = vnode.attrs;
      const target = shownPageTarget(tour);
      if (target === null) return null;
      const control = pageTargets.boxOf(target);
      const box =
        control === null
          ? findAvatarWindow(root, avatarWindowId)
          : {
              left: control.left - CONTROL_RING_GAP_PX,
              top: control.top - CONTROL_RING_GAP_PX,
              width: control.width + 2 * CONTROL_RING_GAP_PX,
              height: control.height + 2 * CONTROL_RING_GAP_PX,
            };
      if (box === null) return null;
      return m("div", {
        "aria-hidden": "true",
        "data-tour-ring": control === null ? "window" : target,
        class: `tour-ring ${control === null ? "" : "tour-ring-control "}pointer-events-none fixed z-floating`,
        style: { left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px`, height: `${box.height}px` },
      });
    },
  };
}

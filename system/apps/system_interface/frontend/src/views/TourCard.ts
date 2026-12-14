/**
 * The show-around tour's card, the badge the tour leaves when exited early, the pause notice it shows when the
 * agent's reply interrupted it (the new-onboarding spec, section 2.6), and the coach card a page asks for
 * (``shell:show-coach-card``): that page's words and one button, under the control of the Imbue Studio chrome it
 * names, or said by the avatar as the tour's own avatar cards are. One fixed box over the desktop, drawn as a speech
 * bubble: the surface in an outline of every hue, turning slowly, with a tail joined to it that points at what the
 * card is about. In it, a card's title with how far along the tour is beside it, its words, what it carries under them
 * (bullets, a picture, the row of service logos, a code to scan, links out), and a footer with Exit and Next (Done
 * alone on the last card). Where it sits comes from ``model/tourPlacement``: beside the avatar; beside the launcher's
 * field; beside a control in the agent's chat where the chat's page says it is (``shell:tour-target``), and beside the
 * chat's window, or over its right edge, until it says; and under the Imbue Studio chrome's control for a card about
 * one, where the chrome says it is (``minds:chrome-anchor-box``), or where the chrome's layout puts it while it has
 * not said. Targets move (a window opens, the avatar is dragged), so the card measures again on every redraw, on
 * resize, and on a short interval, asking the chat's page and the chrome again each time.
 *
 * From one card to the next, where motion is welcome, the bubble sets off at once for the next card's place, taking
 * its size on the way, while the last card's words fade out over it; the next card's words, the tail and the ring
 * come in once it has arrived. ``TourRing`` rings the chat's control, or its window until the page has said where the
 * control is, and the launcher's field on the card about it.
 * Markers the tests use: ``data-tour-card``, ``data-tour-badge``, ``data-tour-paused``, ``data-tour-coach``,
 * ``data-tour-exit``, ``data-tour-count``, ``data-tour-next``, ``data-tour-link``, ``data-tour-arrow``,
 * ``data-tour-ring``, ``data-tour-title``, ``data-tour-qr``, ``data-tour-logos``.
 */

import m from "mithril";
import { Button, buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { IconName } from "@imbue/workspace-ui/src/components/icons";
import { SHELL_CHROME_ANCHORS } from "@imbue/workspace-ui/src/app_contract";
import type { TourController, TourState } from "../model/tour";
import type {
  ChromeAnchor,
  CoachPlace,
  PageTourTarget,
  TourCard as TourCardRecord,
  TourLink,
  TourTarget,
} from "../model/tourCards";
import {
  COACH_CARD_BUTTON_LABEL,
  TOUR_EXIT_BADGE_BUTTON_LABEL,
  TOUR_EXIT_BADGE_TEXT,
  TOUR_PAUSED_BUTTON_LABEL,
  TOUR_PAUSED_TEXT,
  TOUR_PHONE_LINK_MISSING_TEXT,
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
import { tourTail } from "../model/tourTail";
import { tourLogoStrip } from "./TourLogoStrip";
import { TOUR_QR_TILE_WIDTH_CLASS, tourQr } from "./TourQr";

const CARD_WIDTH_PX = 360;
const IMAGE_CARD_WIDTH_PX = 440;
/** How often the card re-measures what it points at while shown. */
const FOLLOW_INTERVAL_MS = 400;
/** The height the box's tail is worked out at in its first draw, which is invisible, before ``place`` has measured
 *  the box. */
const UNMEASURED_HEIGHT_PX = 160;
/** The box is clear: its bubble is drawn under its words (``bubbleView``). */
const CARD_CLASS = "tour-card fixed z-popover p-5 text-content";
/** The travel from one place to the next: the box's corner, and the bubble's size. The words' fade-out, which the
 *  bubble's setting off starts, and everything's fade-in, once it has arrived. */
const SLIDE_CLASS = "motion-safe:transition-[left,top] motion-safe:duration-gesture motion-safe:ease-emphasized";
const RESIZE_CLASS = "motion-safe:transition-[width,height] motion-safe:duration-gesture motion-safe:ease-emphasized";
const FADE_OUT_CLASS = "transition-opacity duration-fast ease-out";
const ARRIVED_CLASS = "opacity-100 motion-safe:transition-opacity motion-safe:duration-base motion-safe:ease-out";
const TRAVELLING_CLASS = "opacity-0";
/** How long the travel and the fade-out take, when the stylesheet does not say (a page with no tokens, a test). */
const TRAVEL_FALLBACK_MS = 300;
const FADE_OUT_FALLBACK_MS = 80;
/** How far a control's ring stands clear of the control. */
const CONTROL_RING_GAP_PX = 1;

/** Whether the page's reader welcomes motion: where they do not, or cannot be asked, nothing travels. */
function isMotionWelcome(): boolean {
  return typeof window.matchMedia === "function" && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** The length of the duration token ``token`` as ``element`` reads it, in ms. */
function tokenMs(element: Element, token: string, fallbackMs: number): number {
  const raw = getComputedStyle(element).getPropertyValue(token).trim();
  const value = Number.parseFloat(raw);
  if (Number.isNaN(value)) return fallbackMs;
  return raw.endsWith("ms") ? value : value * 1000;
}

/** How long the tour's bubble takes to travel to what it shows next, in ms: null when it does not travel, with no
 *  box on screen to set off from or a reader who asks for less motion. What is drawn outside this page for a card
 *  (the Imbue Studio chrome's ring) waits this long, as the words, the tail and the shell's own ring do. */
export function tourTravelMs(root: ParentNode = document): number | null {
  const box = root.querySelector("[data-tour-card], [data-tour-badge], [data-tour-paused], [data-tour-coach]");
  if (box === null || !isMotionWelcome()) return null;
  return tokenMs(box, "--duration-gesture", TRAVEL_FALLBACK_MS);
}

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
  /** Opens a card's link where a link of the shell's own chrome opens (the store's link routing). */
  readonly openLink: (url: string) => void;
  /** The address that opens this workspace on a phone, or null when it has none (a workspace never shared). */
  readonly phoneLink: string | null;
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

/** The first of the shell's markers that is drawn, else null. */
function findTarget(root: ParentNode, selectors: readonly string[]): Element | null {
  for (const selector of selectors) {
    const element = root.querySelector(selector);
    if (boxOf(element) !== null) return element;
  }
  return null;
}

/** The first of the shell's markers the card's target is found at, else null. */
export function findTargetBox(root: ParentNode, selectors: readonly string[]): Box | null {
  return boxOf(findTarget(root, selectors));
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

/** The controls whose icon a card's words can draw in the line (``{icon:plus}``), as the control draws it. */
const INLINE_ICONS: Readonly<Record<string, IconName>> = { plus: "plus", settings: "settings" };
/** A run of a paragraph set apart from the words around it: bold between a pair of ``**``, italics between a pair of
 *  ``_`` that stand clear of the words beside them, or a control's icon. */
const INLINE_RUN = /(\*\*.+?\*\*|(?<![\w*])_[^_\n]+_(?![\w*])|\{icon:[a-z]+\})/;
/** The one run a page's words can set apart (``shell:show-coach-card``): bold. */
const BOLD_RUN = /(\*\*.+?\*\*)/;
/** A paragraph that is one bold run and nothing else: a card's title. */
const TITLE_PARAGRAPH = /^\*\*([^*]+)\*\*$/;

function inlineRun(run: string): m.Children {
  if (run.startsWith("**")) return m("strong", run.slice(2, -2));
  if (run.startsWith("_")) return m("em", run.slice(1, -1));
  const name = run.slice("{icon:".length, -1);
  const drawn = INLINE_ICONS[name];
  if (drawn === undefined) return run;
  return m(
    "span",
    { "data-tour-icon": name, class: "inline-flex align-text-bottom" },
    m.trust(icon(drawn, { size: 16 })),
  );
}

/** A paragraph's words, with the runs ``pattern`` sets apart: bold and italic ones and the icons it names. */
function inlineRuns(paragraph: string, pattern: RegExp = INLINE_RUN): m.Children[] {
  return paragraph
    .split(pattern)
    .map((run, index) => (index % 2 === 1 ? inlineRun(run) : run))
    .filter((run) => run !== "");
}

/** A card's text as paragraphs in the card's own colour: one per blank-line break, each after the first a step down
 *  from the last; a paragraph that is one bold run is the card's title. A page's words (``isPageText``) keep to what
 *  the app contract gives them: paragraphs, and bold. */
export function textParagraphs(text: string, isPageText = false): m.Children[] {
  return text.split("\n\n").map((paragraph, index) => {
    const gap = index === 0 ? "m-0" : "mt-2 mb-0";
    if (isPageText) return m("p", { class: `${gap} type-body` }, inlineRuns(paragraph, BOLD_RUN));
    const title = TITLE_PARAGRAPH.exec(paragraph);
    if (title !== null) return m("p", { "data-tour-title": "", class: `${gap} type-heading` }, inlineRuns(title[1]));
    return m("p", { class: `${gap} type-body` }, inlineRuns(paragraph));
  });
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

/** A card's footer: Exit at the left, quiet beside the one bold button at the right, Next (or the card's own
 *  label). The tour only goes forward. The last card has Done alone. */
function cardFooter(tour: TourController, state: TourState): m.Children {
  const index = state.phase === "card" ? state.index : null;
  const isLast = index === tour.getCards().length - 1;
  return m("div", { class: `mt-4 flex items-center gap-1 ${isLast ? "justify-end" : "justify-between"}` }, [
    isLast
      ? null
      : m(Button, { variant: "secondary", sm: true, "data-tour-exit": "", onclick: () => tour.exit() }, "Exit"),
    m(
      Button,
      { variant: "primary", sm: true, "data-tour-next": "", onclick: () => tour.next() },
      tour.shownCard()?.buttonLabel ?? (isLast ? "Done" : "Next"),
    ),
  ]);
}

/** How far along the tour is, at the top right of the card, on its title's line. The last card has none. */
function cardCount(tour: TourController, state: TourState): m.Children {
  const count = tour.getCards().length;
  if (state.phase !== "card" || state.index === count - 1) return null;
  return m(
    "span",
    { "data-tour-count": "", class: "absolute top-0 right-0 flex h-6 items-center type-caption text-content-subtle" },
    `${state.index + 1} of ${count}`,
  );
}

/** A card's links out: a button each, in its service's own colour (the stylesheet's), side by side in the middle of
 *  the card, with the link's code above it when it has one. */
function cardLinks(links: readonly TourLink[], openLink: (url: string) => void): m.Children {
  if (links.length === 0) return null;
  return m(
    "div",
    { class: "mt-4 flex justify-center gap-6" },
    links.map((link) =>
      m("div", { class: "flex flex-col items-center gap-3" }, [
        link.hasQr ? tourQr(link.url, `QR code: ${link.label}`) : null,
        m(
          "a",
          {
            "data-tour-link": link.service,
            href: link.url,
            target: "_blank",
            rel: "noopener",
            class: buttonClass("primary", { extra: `${TOUR_QR_TILE_WIDTH_CLASS} no-underline` }),
            onclick: (event: MouseEvent) => {
              // A plain click goes the shell's way; a modified or middle click keeps the browser's.
              if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              openLink(link.url);
            },
          },
          link.label,
        ),
      ]),
    ),
  );
}

/** What a card says and carries, above its footer. A card with the phone's code has its last paragraph beside the
 *  code; in a workspace with no address for a phone to open, that paragraph says how to get one instead. */
function cardBody(card: TourCardRecord, attrs: TourCardAttrs): m.Children[] {
  const paragraphs = card.text.split("\n\n");
  const caption = card.hasPhoneQr ? (paragraphs.pop() ?? "") : null;
  const phoneLink = caption === null ? null : attrs.phoneLink;
  const words = caption !== null && phoneLink === null ? [...paragraphs, TOUR_PHONE_LINK_MISSING_TEXT] : paragraphs;
  return [
    ...textParagraphs(words.join("\n\n")),
    card.bullets === null
      ? null
      : m(
          "ul",
          { class: "mt-2 mb-0 list-disc pl-5 type-body" },
          card.bullets.map((line) => m("li", line)),
        ),
    card.image === null
      ? null
      : m("img", {
          src: card.image.url,
          alt: card.image.alt,
          class: "mt-3 w-full rounded-md bg-surface-sunken object-contain",
          style: { aspectRatio: `${card.image.aspect}` },
        }),
    card.hasLogoStrip ? tourLogoStrip() : null,
    caption === null || phoneLink === null
      ? null
      : m("div", { class: "mt-3 flex items-start gap-4" }, [
          // The line's first row beside the code itself, not the top of its tile.
          m("div", { class: "min-w-0 flex-1 pt-2" }, textParagraphs(caption)),
          tourQr(phoneLink, "QR code that opens this workspace on your phone"),
        ]),
    cardLinks(card.links, attrs.openLink),
  ];
}

/** What the box is showing, as a name that changes when it shows something else. */
function subjectKey(tour: TourController): string {
  const state = tour.getState();
  return state.phase === "card"
    ? `card:${state.index}`
    : state.phase === "coach"
      ? `coach:${state.text}`
      : state.phase;
}

/** The bubble under the box's words: the surface, its outline, and the tail at what the box is about, which is away
 *  while the bubble travels. ``place`` gives the bubble the box's size, which the bubble takes on its way. */
function bubbleView(arrow: TourPlacement["arrow"], size: Size, isSized: boolean, isArrived: boolean): m.Children {
  const tail = arrow === null ? null : tourTail(arrow.side, arrow.offset, size);
  return m(
    "div",
    {
      "data-tour-bubble": "",
      "aria-hidden": "true",
      class: `tour-bubble pointer-events-none absolute top-0 left-0 ${isSized ? RESIZE_CLASS : ""}`,
    },
    [
      m("div", { class: "absolute inset-0 rounded-xl bg-surface-raised shadow-overlay" }),
      m("div", { class: "tour-bubble-outline absolute inset-0 rounded-xl border-2 border-transparent" }),
      tail === null || arrow === null
        ? null
        : m(
            "span",
            {
              "data-tour-arrow": arrow.side,
              class: `absolute ${isArrived ? ARRIVED_CLASS : TRAVELLING_CLASS}`,
              style: {
                left: `${tail.left}px`,
                top: `${tail.top}px`,
                width: `${tail.width}px`,
                height: `${tail.height}px`,
                "--tour-centre-x": `${tail.centreX}px`,
                "--tour-centre-y": `${tail.centreY}px`,
              },
            },
            [
              m("span", { class: "absolute inset-0 bg-surface-raised", style: { clipPath: tail.fillClip } }),
              m("span", { class: "tour-tail-outline absolute inset-0", style: { clipPath: tail.outlineClip } }),
            ],
          ),
    ],
  );
}

/** A copy of the words the box showed, to fade out over the bubble as it sets off: as wide as they stood, taking no
 *  clicks, read by no one, and found by none of the markers the words carried. */
function departingCopy(words: HTMLElement): HTMLElement {
  const copy = words.cloneNode(true) as HTMLElement;
  for (const element of [copy, ...copy.querySelectorAll<HTMLElement>("*")]) {
    for (const name of element.getAttributeNames()) {
      if (name.startsWith("data-tour-")) element.removeAttribute(name);
    }
  }
  copy.setAttribute("aria-hidden", "true");
  copy.inert = true;
  copy.className = `relative ${FADE_OUT_CLASS}`;
  copy.style.width = `${words.offsetWidth}px`;
  return copy;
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
  const width =
    card === null ? CARD_WIDTH_PX : (card.width ?? (card.image === null ? CARD_WIDTH_PX : IMAGE_CARD_WIDTH_PX));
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
  /** Whether the box has been drawn where it belongs once, after which it travels from one place to the next; its
   *  first placing is not a move anyone should see. */
  let isPlaced = false;
  let followTimer: ReturnType<typeof setInterval> | null = null;
  /** The attributes of the latest draw, which the follow timer asks with. */
  let latest: TourCardAttrs | null = null;
  /** The control of the chat's last asked about, so a card that comes up about another one asks at once. */
  let askedTarget: PageTourTarget | null = null;
  /** What the box showed in its last draw, and whether its bubble is still on its way to the place of what it shows
   *  now, with the words, the tail and the ring away until it arrives. */
  let shownSubject: string | null = null;
  let isTravelling = false;
  let arrivalTimer: ReturnType<typeof setTimeout> | null = null;
  /** The last words, copied as the bubble set off, until the draw that puts the copy over the bubble. */
  let departing: HTMLElement | null = null;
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

  /** Measure the box and put it, and its bubble, where that size places it before the frame is painted, so it never
   *  shows at, or travels toward, a place worked out from the size of what it held before. A new size draws the box
   *  again, for its tail and, the first time, to show it. */
  function place(vnode: m.VnodeDOM<TourCardAttrs>): void {
    const element = vnode.dom as HTMLElement;
    const measured = { width: element.offsetWidth, height: element.offsetHeight };
    const isResized = size === null || size.width !== measured.width || size.height !== measured.height;
    size = measured;
    const { placement } = boxPlacement(vnode.attrs, measured.height);
    element.style.left = `${placement.left}px`;
    element.style.top = `${placement.top}px`;
    const bubble = element.querySelector<HTMLElement>("[data-tour-bubble]");
    if (bubble !== null) {
      bubble.style.width = `${measured.width}px`;
      bubble.style.height = `${measured.height}px`;
    }
    if (isResized) m.redraw();
  }

  /** The box shows something else than it did: where motion is welcome its bubble sets off for the new place, the
   *  words it showed fading out over it, and what it shows now waits for it to arrive. */
  function setOff(box: HTMLElement): void {
    const words = box.querySelector<HTMLElement>("[data-tour-words]");
    // Words still waiting for the bubble were never seen, so there are none to fade out.
    if (words !== null && !isTravelling) departing = departingCopy(words);
    isTravelling = true;
    if (arrivalTimer !== null) clearTimeout(arrivalTimer);
    arrivalTimer = setTimeout(
      () => {
        arrivalTimer = null;
        isTravelling = false;
        m.redraw();
      },
      tokenMs(box, "--duration-gesture", TRAVEL_FALLBACK_MS),
    );
  }

  /** Put the copy of the last words over the bubble and fade it out, much faster than the bubble travels. */
  function fadeOutDeparting(box: HTMLElement): void {
    const copy = departing;
    departing = null;
    const holder = box.querySelector<HTMLElement>("[data-tour-departing]");
    if (copy === null || holder === null) return;
    holder.replaceChildren(copy);
    // Read once, so the fade has a start to go from.
    void copy.offsetWidth;
    copy.classList.add("opacity-0");
    setTimeout(() => copy.remove(), tokenMs(box, "--duration-fast", FADE_OUT_FALLBACK_MS) + 40);
  }

  return {
    oninit(vnode) {
      shownSubject = subjectKey(vnode.attrs.tour);
    },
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
    onbeforeupdate(vnode, old) {
      const subject = subjectKey(vnode.attrs.tour);
      if (subject !== shownSubject) {
        shownSubject = subject;
        if (isPlaced && isMotionWelcome()) setOff(old.dom as HTMLElement);
      }
      return true;
    },
    onupdate(vnode) {
      latest = vnode.attrs;
      askForPageTarget(vnode.attrs, false);
      if (size !== null) isPlaced = true;
      place(vnode);
      fadeOutDeparting(vnode.dom as HTMLElement);
    },
    onremove() {
      if (followTimer !== null) clearInterval(followTimer);
      followTimer = null;
      if (arrivalTimer !== null) clearTimeout(arrivalTimer);
      arrivalTimer = null;
      window.removeEventListener("resize", onResize);
    },
    view(vnode) {
      const { tour } = vnode.attrs;
      const state = tour.getState();
      const card = tour.shownCard();
      const notice = noticeShown(state);
      const height = size?.height ?? UNMEASURED_HEIGHT_PX;
      const { placement, width } = boxPlacement(vnode.attrs, height);
      const isArrived = !isTravelling;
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
          bubbleView(placement.arrow, { width, height }, isPlaced, isArrived),
          // Where the last card's words fade out: filled by ``fadeOutDeparting``, at the words' own corner.
          m("div", { "data-tour-departing": "", class: "pointer-events-none absolute top-5 left-5" }),
          m(
            "div",
            {
              "data-tour-words": "",
              inert: !isArrived,
              class: `relative ${isArrived ? ARRIVED_CLASS : `${TRAVELLING_CLASS} pointer-events-none`}`,
            },
            notice !== null
              ? [
                  ...textParagraphs(notice.text, state.phase === "coach"),
                  m("div", { class: "mt-4 flex justify-end" }, [
                    m(
                      Button,
                      { variant: "primary", sm: true, "data-tour-next": "", onclick: () => notice.dismiss(tour) },
                      notice.buttonLabel,
                    ),
                  ]),
                ]
              : card === null
                ? null
                : [cardCount(tour, state), ...cardBody(card, vnode.attrs), cardFooter(tour, state)],
          ),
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

/** What the ring goes round: its box, the name the ring carries, and its own corner when it is known. */
interface Ringed {
  readonly box: Box;
  readonly name: string;
  readonly isControl: boolean;
  readonly cornerRadius: number | null;
}

function grownBy(box: Box, gap: number): Box {
  return { left: box.left - gap, top: box.top - gap, width: box.width + 2 * gap, height: box.height + 2 * gap };
}

/** What the card on screen has ringed, or null: the control of the chat's it points at, or the chat's window until
 *  its page has said where the control is; and the launcher's field, for the card about it. */
function ringedBy(attrs: TourRingAttrs): Ringed | null {
  const { tour, avatarWindowId, pageTargets, root = document } = attrs;
  if (tour.shownCard()?.target === "launcher") {
    const field = findTarget(root, tourTargetSelectors("launcher"));
    const box = boxOf(field);
    if (field === null || box === null) return null;
    const corner = Number.parseFloat(getComputedStyle(field).borderTopLeftRadius);
    return {
      box: grownBy(box, CONTROL_RING_GAP_PX),
      name: "launcher",
      isControl: true,
      cornerRadius: Number.isNaN(corner) || corner === 0 ? null : corner,
    };
  }
  const target = shownPageTarget(tour);
  if (target === null) return null;
  const control = pageTargets.boxOf(target);
  if (control !== null) {
    return { box: grownBy(control, CONTROL_RING_GAP_PX), name: target, isControl: true, cornerRadius: null };
  }
  const chatWindow = findAvatarWindow(root, avatarWindowId);
  return chatWindow === null ? null : { box: chatWindow, name: "window", isControl: false, cornerRadius: null };
}

/** The ring around what the card on screen points at, when the shell draws it: the control of the chat's, or the
 *  chat's window until its page has said where the control is, and the launcher's field. An element at that box (a
 *  control's grown by ``CONTROL_RING_GAP_PX``), whose band the stylesheet draws just outside it (``.tour-ring``) in
 *  the bubble's own outline, following the corner of what it rings where that is known, and taking no clicks. It is
 *  drawn on the layer just above the windows, so menus, notices and the card stay over it. It follows the target on
 *  the redraws the card asks for; from one card to the next it goes at once and comes back as the card's words do,
 *  once the bubble has had its time to arrive. The avatar is not ringed: the card's tail is on it, and the Imbue
 *  Studio chrome rings its own controls. */
export function TourRing(): m.Component<TourRingAttrs> {
  let shownSubject: string | null = null;
  let isHeld = false;
  let holdTimer: ReturnType<typeof setTimeout> | null = null;

  /** The card on screen is another one: where motion is welcome, the ring waits out the bubble's travel. */
  function noteSubject(tour: TourController, isFirst: boolean): void {
    const subject = subjectKey(tour);
    if (subject === shownSubject) return;
    shownSubject = subject;
    if (isFirst || !isMotionWelcome()) return;
    isHeld = true;
    if (holdTimer !== null) clearTimeout(holdTimer);
    holdTimer = setTimeout(
      () => {
        holdTimer = null;
        isHeld = false;
        m.redraw();
      },
      tokenMs(document.documentElement, "--duration-gesture", TRAVEL_FALLBACK_MS),
    );
  }

  return {
    oninit(vnode) {
      noteSubject(vnode.attrs.tour, true);
    },
    onbeforeupdate(vnode) {
      noteSubject(vnode.attrs.tour, false);
      return true;
    },
    onremove() {
      if (holdTimer !== null) clearTimeout(holdTimer);
      holdTimer = null;
    },
    view(vnode) {
      const ringed = ringedBy(vnode.attrs);
      if (ringed === null) return null;
      const { box, cornerRadius } = ringed;
      return m("div", {
        "aria-hidden": "true",
        "data-tour-ring": ringed.name,
        class:
          `tour-ring ${ringed.isControl ? "tour-ring-control " : ""}pointer-events-none fixed z-floating ` +
          (isHeld ? TRAVELLING_CLASS : ARRIVED_CLASS),
        style: {
          left: `${box.left}px`,
          top: `${box.top}px`,
          width: `${box.width}px`,
          height: `${box.height}px`,
          // The band's inner corner stands as far out from the control's own as the band does from the control.
          ...(cornerRadius === null
            ? null
            : { "--tour-ring-inner-radius": `${cornerRadius + CONTROL_RING_GAP_PX}px` }),
        },
      });
    },
  };
}

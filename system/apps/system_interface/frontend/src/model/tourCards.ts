/**
 * The show-around tour's cards (the new-onboarding spec, section 2.6): what each says, what it points at, and what it
 * carries under its words (a row of service logos, a code to scan, links out). A card points at something on screen
 * (``target``), names a control of the Imbue Studio chrome for the chrome to ring (``chromeAnchor``), or neither, in
 * which case the agent's avatar says it. Every card reads the same way: a title, a short description, and one line
 * that says what to do.
 */

import type { ShellChromeAnchor, ShellCoachCardPlace, ShellTourTarget } from "@imbue/workspace-ui/src/app_contract";
import { SHELL_TOUR_TARGETS } from "@imbue/workspace-ui/src/app_contract";

/** A control in the page of the window the avatar stands for (the agent's chat) a card can point at, which that page
 *  marks and says the place of when the shell asks (``shell:locate-tour-target``). The shell puts the window on
 *  screen in front as the card shows, and rings the control. */
export type PageTourTarget = ShellTourTarget;

/** What a card can point at: what the shell draws itself (the agent's avatar, the launcher's field), or a control in
 *  the agent's chat. */
export type TourTarget = "avatar" | "launcher" | PageTourTarget;

/** Whether ``target`` is a control in the agent's chat rather than something the shell draws. */
export function isPageTarget(target: TourTarget): target is PageTourTarget {
  return SHELL_TOUR_TARGETS.some((known) => known === target);
}

/** A control of the Imbue Studio chrome a card talks about, as the embed contract names it (minds:highlight-chrome). */
export type ChromeAnchor = ShellChromeAnchor;

/** Where a page's coach card goes, as the app contract spells it: under a control of the chrome, or said by the
 *  agent's avatar. */
export type CoachPlace = ShellCoachCardPlace;

/** What the shell does for the tour, naming no app. ``show-avatar-window``: put the window the avatar's pinned
 *  entry stands for on screen, in front (the avatar's window is the pinned one whose pin declares the avatar style,
 *  ``reducers/desktopState.ts`` ``avatarPinnedWindow``). ``show-onboarding-checklist``: send
 *  ``ONBOARDING_CHECKLIST_MESSAGE_TYPE`` to whichever app registered it, whose window shows where its app says its
 *  windows first open (``store/tourActions.ts``). */
export type TourAction = "show-avatar-window" | "show-onboarding-checklist";

/** The message that puts the onboarding checklist on screen: the app that lists the onboarding items registers its
 *  type and shows them. */
export const ONBOARDING_CHECKLIST_MESSAGE_TYPE = "onboarding:show-checklist";

export interface TourImage {
  readonly url: string;
  readonly alt: string;
  /** Its width over its height, so the card takes its size before the picture loads. */
  readonly aspect: number;
}

/** The services a card's link can go to; the stylesheet gives each one's button the service's own colour. */
export type TourLinkService = "discord";

export interface TourLink {
  readonly label: string;
  readonly url: string;
  readonly service: TourLinkService;
  /** Whether a code for the link stands above its button, to follow it from a phone. */
  readonly hasQr: boolean;
}

export interface TourCard {
  readonly id: string;
  /** The card's words: one or more short paragraphs, separated by a blank line. A paragraph wholly between a pair of
   *  ``**`` is the card's title; elsewhere a pair sets a run in bold, ``_word_`` sets one in italics, and
   *  ``{icon:plus}`` or ``{icon:settings}`` draws that control's icon in the line. */
  readonly text: string;
  /** Lines listed under the text, when the card has them. */
  readonly bullets: readonly string[] | null;
  readonly target: TourTarget | null;
  readonly chromeAnchor: ChromeAnchor | null;
  readonly image: TourImage | null;
  /** Buttons under the words, side by side, each with its code above it when it has one. */
  readonly links: readonly TourLink[];
  /** The label of the card's forward button; "Next" when null, "Done" on the last card. */
  readonly buttonLabel: string | null;
  /** Its own width in px, for a short card that wraps better narrower; null for the width every other card has. */
  readonly width: number | null;
  /** Whether the row of service logos slides by under its words. */
  readonly hasLogoStrip: boolean;
  /** Whether it carries the code that opens the workspace on a phone, its last paragraph beside the code. A
   *  workspace with no address to open (one never shared) shows ``TOUR_PHONE_LINK_MISSING_TEXT`` in that
   *  paragraph's place, and no code. */
  readonly hasPhoneQr: boolean;
}

/** Where a card's picture is hosted, under a content-addressed name: the one origin beyond its own the shell's page
 *  admits images from (``ONBOARDING_MEDIA_ORIGIN`` in ``shell/tour.py``, which a test holds this to). No card ships
 *  with a picture today; one that gains one takes it from here. */
export const ONBOARDING_MEDIA_BASE_URL = "https://onboarding-media.imbueminds.com";

function card(fields: Partial<TourCard> & Pick<TourCard, "id" | "text">): TourCard {
  return {
    bullets: null,
    target: null,
    chromeAnchor: null,
    image: null,
    links: [],
    buttonLabel: null,
    width: null,
    hasLogoStrip: false,
    hasPhoneQr: false,
    ...fields,
  };
}

export const TOUR_CARDS: readonly TourCard[] = [
  card({
    id: "agent",
    text: "**👋\u2002Hi, I’m your agent!**\n\nClick me to show or hide the chat. Drag me to any spot you like.",
    target: "avatar",
    width: 280,
  }),
  card({
    id: "workspace",
    text:
      "**Meet your workspace**\n\n" +
      "Your own virtual computer, where _everything_ is customizable, from your apps to the interface itself.\n\n" +
      "Add more and switch between them here.",
    chromeAnchor: "workspace-switcher",
  }),
  card({
    id: "providers",
    text:
      "**Pick your AI**\n\n" +
      "Mix providers and models however you like. Got more than one plan? Use them all.\n\n" +
      "Switch here, _even mid-chat_.",
    target: "model-picker",
  }),
  card({
    id: "connect",
    text:
      "**Connect your data**\n\n" +
      "Gmail, Slack, Drive, hundreds more apps, and your own folders. _Your logins stay secure._\n\n" +
      "Click {icon:plus} or ask me in chat.",
    target: "composer-plus",
    hasLogoStrip: true,
    // Just wide enough for its description to take two lines, so its right edge sits close to the words.
    width: 328,
  }),
  card({
    id: "security",
    text:
      "**Your work is safe**\n\n" +
      "Encrypted and backed up automatically. Roll back anytime, or download it all and take it elsewhere.\n\n" +
      "Manage backups under {icon:settings}.",
    chromeAnchor: "settings",
  }),
  card({
    id: "share",
    text:
      "**Share what you make**\n\n" +
      "Invite your team, friends, or family to the whole workspace, or share a single app.\n\n" +
      "Only the people you invite can see it.",
    chromeAnchor: "share",
  }),
  card({
    id: "devices",
    text:
      "**Take it anywhere**\n\n" +
      "Everything you make works on any device: laptop, tablet, phone.\n\n" +
      "Scan to open this workspace on your phone. You can find this code again under Share.",
    chromeAnchor: "share",
    hasPhoneQr: true,
  }),
  card({
    id: "feedback",
    text:
      "**We’d love to hear from you**\n\n" +
      "Found a bug? Tell me, or report it here.\n\n" +
      "Come hang out with the team and other Studio users:",
    chromeAnchor: "help",
    width: 330,
    links: [{ label: "Join Discord", url: "https://discord.com/invite/GvK8MsCVgk", service: "discord", hasQr: true }],
  }),
  card({
    id: "done",
    text:
      "**You’re all set!**\n\n" +
      "Try something from your checklist, or just ask me anything.\n\n" +
      "Replay this anytime: “Show me around”, in the launcher.",
    target: "launcher",
    buttonLabel: "Done",
  }),
];

/** What the card with the phone's code says in its last paragraph's place in a workspace that has no address for a
 *  phone to open: sharing gives it one. */
export const TOUR_PHONE_LINK_MISSING_TEXT = "To open this workspace on your phone, turn on sharing under Share.";

/** What the exit badge says, by the launcher, when the tour is left early. */
export const TOUR_EXIT_BADGE_TEXT =
  "You can take the tour again any time: open the launcher and choose Show me around.";
export const TOUR_EXIT_BADGE_BUTTON_LABEL = "Got it";

/** What the card after an interrupted one says: the agent answered while the tour was on, so it waits. */
export const TOUR_PAUSED_TEXT = "Looks like I’m done.\n\nLet’s go take a look, and we’ll finish the tour later.";
export const TOUR_PAUSED_BUTTON_LABEL = "OK";

/** The one button of a coach card, whose words come from the page that asked for it. */
export const COACH_CARD_BUTTON_LABEL = "Got it";

/** The launcher row that runs the tour, and the words it matches. */
export const TOUR_LAUNCHER_LABEL = "Show me around";
export const TOUR_LAUNCHER_SEARCH_WORDS: readonly string[] = ["tour", "walkthrough"];

/** The selectors, in order of preference, of the shell's own markers a target it draws is found at (contracts.md
 *  section 12). */
export function tourTargetSelectors(target: Exclude<TourTarget, PageTourTarget>): readonly string[] {
  switch (target) {
    case "avatar":
      return ['[data-floating-entries] [data-pinned-entry][data-entry-style="avatar"]', "[data-pinned-entry]"];
    case "launcher":
      return ["[data-launcher-field]"];
  }
}

/** The selector of the window the avatar stands for, by its id. */
export function avatarWindowSelector(avatarWindowId: string): string {
  return `[data-window-id="${CSS.escape(avatarWindowId)}"]`;
}

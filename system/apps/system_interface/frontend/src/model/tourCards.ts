/**
 * The show-around tour's cards (the new-onboarding spec, section 2.6): what each says, what it points at, and the
 * picture or link it carries. A card points at something on screen (``target``), names a control of the Imbue Studio
 * chrome for the chrome to ring (``chromeAnchor``), or neither, in which case the agent's avatar says it. The
 * pictures are hosted under content-addressed names; nothing is bundled.
 */

import type { ShellChromeAnchor, ShellCoachCardPlace, ShellTourTarget } from "@imbue/workspace-ui/src/app_contract";
import { SHELL_TOUR_TARGETS } from "@imbue/workspace-ui/src/app_contract";
import { LAUNCHER_PLACEHOLDER } from "./launch";

/** A control in the page of the window the avatar stands for (the agent's chat) a card can point at, which that page
 *  marks and says the place of when the shell asks (``shell:locate-tour-target``): the model under the composer, and
 *  the composer's "+". The shell puts the window on screen in front as the card shows, and rings the control. */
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

/** Where a page's coach card goes, as the app contract spells it: under a control of the chrome, or popping out
 *  of the agent's avatar. */
export type CoachPlace = ShellCoachCardPlace;

/** What the shell does for the tour, naming no app. ``show-avatar-window``, as a coach card pops out of the
 *  avatar and as a card about a control in the avatar's window shows: put the window the avatar's pinned entry stands
 *  for on screen, in front (the avatar's window is the pinned one whose pin declares the avatar style,
 *  ``reducers/desktopState.ts`` ``avatarPinnedWindow``). ``show-onboarding-checklist``, as the agent first works and
 *  as the tour ends: send ``ONBOARDING_CHECKLIST_MESSAGE_TYPE`` to whichever app registered it, whose window shows
 *  where its app says its windows first open (``store/tourActions.ts``). */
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

export interface TourLink {
  readonly label: string;
  readonly url: string;
}

export interface TourCard {
  readonly id: string;
  /** The card's words: one or more short paragraphs, separated by a blank line. */
  readonly text: string;
  /** Lines listed under the text, when the card has them. */
  readonly bullets: readonly string[] | null;
  readonly target: TourTarget | null;
  readonly chromeAnchor: ChromeAnchor | null;
  readonly image: TourImage | null;
  readonly link: TourLink | null;
  /** The label of the card's forward button; "Next" when null, "Done" on the last card. */
  readonly buttonLabel: string | null;
}

const ONBOARDING_MEDIA_BASE_URL = "https://onboarding-media.imbueminds.com";

/** The launcher row that runs the tour, and the words it matches. */
export const TOUR_LAUNCHER_LABEL = "Show me around";
export const TOUR_LAUNCHER_SEARCH_WORDS: readonly string[] = ["tour", "walkthrough"];

/** How to run the tour again, said at its end: the launcher named by the words its field shows, since nothing on
 *  screen is called "the launcher". */
const TAKE_THE_TOUR_AGAIN = `click “${LAUNCHER_PLACEHOLDER}” at the bottom of the screen and choose ${TOUR_LAUNCHER_LABEL}`;

function card(fields: Partial<TourCard> & Pick<TourCard, "id" | "text">): TourCard {
  return {
    bullets: null,
    target: null,
    chromeAnchor: null,
    image: null,
    link: null,
    buttonLabel: null,
    ...fields,
  };
}

export const TOUR_CARDS: readonly TourCard[] = [
  card({
    id: "agent",
    text: "Hi! I’m your Studio agent. Let me show you around.\n\nClick me anytime to open our chat.",
    target: "avatar",
  }),
  card({
    id: "workspace",
    text:
      "This is your workspace: a virtual computer where everything is customizable, from the apps you build to " +
      "the interface itself.",
    chromeAnchor: "workspace-switcher",
  }),
  card({
    id: "providers",
    text: "You can switch AI providers and models here, even mid-chat.",
    target: "model-picker",
  }),
  card({
    id: "connect",
    text:
      "Bring in info from the apps and folders you already use: “Connect your data”, under this +.\n\n" +
      "Or just ask me to connect them. Your logins stay secure.",
    bullets: ["Apps like Gmail, Slack, and 100’s more", "Folders on your computer, or in Google Drive, Dropbox, etc"],
    target: "composer-plus",
    image: {
      url: `${ONBOARDING_MEDIA_BASE_URL}/e8d3b6777dd115923888f1486459766765c0822a44a2b429a7db7b118b8b49f5.gif`,
      alt: "Logos of services a workspace can connect to, sliding by: Gmail, Slack, Google Calendar, Notion, GitHub, and more",
      aspect: 420 / 56,
    },
  }),
  card({
    id: "security",
    text: "Your workspace is encrypted and backed up automatically.\n\nOnly people you share it with can see it.",
    chromeAnchor: "settings",
  }),
  card({
    id: "share",
    text: "Share your whole workspace, or any app you build, with your team, friends, or family.",
    chromeAnchor: "share",
  }),
  card({
    id: "devices",
    text: "Everything you make works on any device.",
    target: "avatar",
    image: {
      url: `${ONBOARDING_MEDIA_BASE_URL}/688427f2d430397eaba2072c7089bc4e94e5ed6f81e8dff00ed7f4f1579e8bcd.png`,
      alt: "The same workspace on a computer and on a phone",
      aspect: 800 / 450,
    },
  }),
  card({
    id: "feedback",
    text:
      "Something not working? Tell me and I’ll let the team know.\n\n" +
      "You can also share feedback with us on Discord.",
    chromeAnchor: "help",
    link: { label: "Join our Discord", url: "https://discord.com/invite/GvK8MsCVgk" },
  }),
  card({
    id: "durable",
    text: "Apps built in Studio are made to last, with tests that keep them working over time.",
    target: "avatar",
  }),
  card({
    id: "done",
    text:
      `That’s the tour.\n\nTo take it again, ${TAKE_THE_TOUR_AGAIN}.\n\n` +
      "Click on any of the entries in the onboarding checklist to learn more!",
    target: "launcher",
    buttonLabel: "Done",
  }),
];

/** What the exit badge says, by the launcher, when the tour is left early. */
export const TOUR_EXIT_BADGE_TEXT = `You can take the tour again any time: ${TAKE_THE_TOUR_AGAIN}.`;
export const TOUR_EXIT_BADGE_BUTTON_LABEL = "Got it";

/** What the card after an interrupted one says: the agent answered while the tour was on, so it waits. */
export const TOUR_PAUSED_TEXT = "Looks like I’m done.\n\nLet’s go take a look, and we’ll finish the tour later.";
export const TOUR_PAUSED_BUTTON_LABEL = "OK";

/** The one button of a coach card, whose words come from the page that asked for it. */
export const COACH_CARD_BUTTON_LABEL = "Got it";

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

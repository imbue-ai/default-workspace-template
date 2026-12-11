/**
 * When the first-run welcome plays in the welcome chat (``models/FirstRunWelcome.ts``), how its stretch is drawn
 * while it does, and what the page tells the shell of it.
 *
 * ``followFirstRunWelcome`` runs on every draw of the chat panel, before anything in the panel is drawn, so the
 * welcome is held in the draw that would first show the chat's start suggestions, which wait behind it
 * (``isWelcomeComingIn``): they never show ahead of it. It plays once the user can see it; reduced motion, or
 * anybody speaking, ends it at once. From the first draw on screen of a welcome still to play until the shell takes
 * its character or the welcome is over, the page holds the workspace's avatar out of sight, and when the character
 * leaves, the page asks the shell to fly it into the avatar (``shell.ts``).
 */

import type { PageBox } from "@imbue/workspace-ui/src/app_contract";
import m from "mithril";
import { isWelcomeUnanswered } from "../document-meta";
import {
  claimWelcomeDeparture,
  departWelcome,
  endWelcome,
  hasWelcomePlayed,
  holdWelcome,
  isAvatarHeldByWelcome,
  playWelcome,
  welcomePhase,
  welcomeStage,
} from "../models/FirstRunWelcome";
import { areAccountsLoaded, isFirstRunProviderPageUp } from "../models/Providers";
import { getEventsForChat, isTranscriptLoaded } from "../models/Response";
import { askAvatarFlight, reportAvatarHold } from "../shell";
import { hasUserMessage } from "./last-reply";
import type { StretchStaging } from "./machine-bubbles";
import { WelcomeCharacter } from "./WelcomeCharacter";

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/** A message of the welcome's that has not come in yet keeps its place, unseen. */
const UNSEEN_CLASS = "invisible";
/** One that has fades in (style.css). */
const ARRIVING_CLASS = "welcome-message--arriving";

function prefersReducedMotion(): boolean {
  return window.matchMedia(REDUCED_MOTION_QUERY).matches;
}

/** Draw the page again whenever the motion preference changes, so that reduced motion turned on while the welcome
 *  plays ends it. For the page to call once, as it starts. */
export function watchMotionPreference(): void {
  window.matchMedia(REDUCED_MOTION_QUERY).addEventListener("change", () => m.redraw());
}

/** Whether the user can see the welcome play: the chat is on screen with its transcript and the accounts read, and
 *  the first run's provider page is off it (``isFirstRunProviderPageUp``). */
function isReadyToPlay(chatId: string, isOnScreen: boolean): boolean {
  return isOnScreen && isTranscriptLoaded(chatId) && areAccountsLoaded() && !isFirstRunProviderPageUp();
}

/** Hold, play or end the chat's welcome, as this draw of the chat panel finds it, and tell the shell whether the
 *  welcome holds the workspace's avatar out of sight; a welcome that plays tells it again as it changes, since a page
 *  out of sight is not drawn. */
export function followFirstRunWelcome(chatId: string, isOnScreen: boolean): void {
  decideWelcome(chatId, isOnScreen);
  reportAvatarHold(isAvatarHeldOnDraw(chatId, isOnScreen));
}

/** Whether the welcome holds the workspace's avatar out of sight as this draw finds it: while it plays, until the
 *  shell takes its character (``isAvatarHeldByWelcome``), and on screen before that, from the first draw of a welcome
 *  chat whose welcome may still play, so the avatar is never seen in its corner before the character flies into it.
 *  A welcome that turns out not to play (someone has spoken) lets go as soon as the transcript says so. */
function isAvatarHeldOnDraw(chatId: string, isOnScreen: boolean): boolean {
  if (isAvatarHeldByWelcome(chatId)) return true;
  if (!isOnScreen) return false;
  const phase = welcomePhase(chatId);
  // Not begun after ``decideWelcome``: a welcome chat whose transcript has yet to say whether anyone has spoken.
  return phase === "held" || (phase === "none" && isWelcomeUnanswered() && !prefersReducedMotion());
}

function decideWelcome(chatId: string, isOnScreen: boolean): void {
  if (welcomePhase(chatId) === "over" || !isWelcomeUnanswered()) return;
  // Read on every draw until it plays here: another page of the browser may play it while this one holds it.
  if (welcomePhase(chatId) !== "playing" && hasWelcomePlayed(chatId)) {
    endWelcome(chatId);
    return;
  }
  const hasSpoken = hasUserMessage(chatId);
  if (hasSpoken === null) return;
  if (hasSpoken || prefersReducedMotion()) {
    endWelcome(chatId);
    return;
  }
  holdWelcome(chatId);
  if (welcomePhase(chatId) !== "held" || !isReadyToPlay(chatId, isOnScreen)) return;
  // Nobody has spoken, so every message of the agent's is the welcome's.
  const eventIds = getEventsForChat(chatId).flatMap((event) =>
    event.type === "assistant_message" ? [event.event_id] : [],
  );
  if (eventIds.length === 0) endWelcome(chatId);
  else playWelcome(chatId, eventIds, () => reportAvatarHold(isAvatarHeldByWelcome(chatId)));
}

/** The welcome's character leaves from `box`: flown into the workspace's avatar when the shell takes it, else slid back
 *  to the face beside the first message. Only the first word on where it stands counts (``claimWelcomeDeparture``),
 *  so the shell is asked once, and never after the welcome has sent the character back itself. */
function leaveWelcome(chatId: string, box: PageBox | null): void {
  if (!claimWelcomeDeparture(chatId)) return;
  if (box === null) departWelcome(chatId, "slide");
  else askAvatarFlight(box, (isTaken) => departWelcome(chatId, isTaken ? "fly" : "slide"));
}

/** A stretch with nothing of it drawn yet: every message unseen in its place, its name, picture and line held back. */
const UNSEEN_STAGING: StretchStaging = {
  partClass: () => UNSEEN_CLASS,
  isNameShown: false,
  isFaceShown: false,
  overlay: null,
};

/** How the stretch that starts at `anchorEventId` is drawn: staged while it is the welcome that plays, unseen while
 *  the welcome is held on a page that is off screen or has yet to read its accounts, as usual otherwise.
 *
 *  A welcome drawn whole on such a page would be seen whole and then taken away as it starts to play. On screen
 *  with the accounts read, a welcome still held waits on the provider page, which does not cover every viewer (one
 *  who is not the owner, a preview, a visit to the chat's own address), so it is drawn whole for whoever reads it
 *  meanwhile. */
export function welcomeStaging(
  chatId: string,
  anchorEventId: string | null,
  isOnScreen: boolean,
): StretchStaging | null {
  const stage = welcomeStage(chatId);
  if (stage === null) {
    // Nobody has spoken in a chat whose welcome is held, so every stretch in it is the welcome's.
    const isUnseen = welcomePhase(chatId) === "held" && !(isOnScreen && areAccountsLoaded());
    return isUnseen ? UNSEEN_STAGING : null;
  }
  if (anchorEventId !== stage.eventIds[0]) return null;
  return {
    partClass: (eventId) => {
      const index = eventId === null ? -1 : stage.eventIds.indexOf(eventId);
      if (index < 0) return "";
      return index < stage.shownCount ? ARRIVING_CLASS : UNSEEN_CLASS;
    },
    isNameShown: stage.isNameShown,
    isFaceShown: stage.isHandedOver,
    overlay: m(WelcomeCharacter, { stage, onLeave: (box) => leaveWelcome(chatId, box) }),
  };
}

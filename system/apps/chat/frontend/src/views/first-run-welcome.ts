/**
 * When the first-run chat's welcome plays (``models/FirstRunWelcome.ts``), and how its stretch is drawn while it does.
 *
 * ``followFirstRunWelcome`` runs on every draw of the chat panel, before anything in the panel is drawn, so the
 * welcome is held in the draw that would first show the opening's suggestions, which wait behind it
 * (``isWelcomeComingIn``): they never show ahead of it. It plays once the user can see it: the transcript loaded, the provider page gone, the panel on
 * screen. Reduced motion, or anybody speaking, ends it at once.
 */

import m from "mithril";
import { isFirstRunChat } from "../models/Chats";
import {
  endWelcome,
  hasWelcomePlayed,
  holdWelcome,
  playWelcome,
  welcomePhase,
  welcomeStage,
} from "../models/FirstRunWelcome";
import { areAccountsLoaded, isFirstRunProviderStepPending } from "../models/Providers";
import { getEventsForChat, isTranscriptLoaded } from "../models/Response";
import { hasUserMessage } from "./last-reply";
import type { StretchStaging } from "./machine-bubbles";
import { WelcomeCharacter } from "./WelcomeCharacter";

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/** A message of the welcome's that has not come in yet keeps its place, unseen. */
const UNSEEN_CLASS = "invisible";
/** One that has fades in (style.css). */
const ARRIVING_CLASS = "welcome-message--arriving";

let isWatchingMotionPreference = false;

function prefersReducedMotion(): boolean {
  const query = window.matchMedia(REDUCED_MOTION_QUERY);
  // Turning reduced motion on while the welcome plays ends it, so the panel draws again when it changes.
  if (!isWatchingMotionPreference) {
    isWatchingMotionPreference = true;
    query.addEventListener("change", () => m.redraw());
  }
  return query.matches;
}

function isReadyToPlay(chatId: string, isOnScreen: boolean): boolean {
  return isOnScreen && isTranscriptLoaded(chatId) && areAccountsLoaded() && !isFirstRunProviderStepPending();
}

/** Hold, play or end the chat's welcome, as this draw of the chat panel finds it. */
export function followFirstRunWelcome(chatId: string, isOnScreen: boolean): void {
  if (welcomePhase(chatId) === "over" || !isFirstRunChat(chatId)) return;
  if (welcomePhase(chatId) === "none" && hasWelcomePlayed(chatId)) {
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
  else playWelcome(chatId, eventIds);
}

/** How the stretch that starts at `anchorEventId` is drawn: staged while it is the welcome that plays, as usual
 *  otherwise. */
export function welcomeStaging(chatId: string, anchorEventId: string | null): StretchStaging | null {
  const stage = welcomeStage(chatId);
  if (stage === null || anchorEventId !== stage.eventIds[0]) return null;
  return {
    partClass: (eventId) => {
      const index = eventId === null ? -1 : stage.eventIds.indexOf(eventId);
      if (index < 0) return "";
      return index < stage.shownCount ? ARRIVING_CLASS : UNSEEN_CLASS;
    },
    isNameShown: stage.isNameShown,
    isFaceShown: stage.isHandedOver,
    overlay: m(WelcomeCharacter, { stage }),
  };
}

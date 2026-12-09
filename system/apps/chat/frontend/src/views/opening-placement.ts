/**
 * Whether the chat on the page opens on the first conversation's docked suggestions, and what the composer lends them
 * while they are offered: its placeholder, and its keys (``models/OpeningKeys.ts``). ``views/OpeningSuggestions.ts``
 * draws them.
 *
 * Only the first-run chat's opening docks, while nobody has spoken in it: every other set of suggestions, the
 * first-run chat's later ones included, floats over the end of the transcript (``views/SuggestionLayer.ts``).
 *
 * The opening waits while the first run's provider page is up, and until the page's accounts say whether it is, so it
 * rises once the welcome's question is on screen; and while the chat's welcome is still being carried in
 * (``models/FirstRunWelcome.ts``).
 */

import { isFirstRunChat } from "../models/Chats";
import { isWelcomeComingIn } from "../models/FirstRunWelcome";
import { pressOpeningKey } from "../models/OpeningKeys";
import { areAccountsLoaded, isFirstRunProviderPageUp } from "../models/Providers";
import { getNextStepSuggestions } from "../models/Suggestions";
import type { Suggestion } from "../models/Suggestions";
import { hasUserMessage } from "./last-reply";

export const OPENING_PLACEHOLDER = "Or something else...";

/** Whether the chat's next-step suggestions dock above the composer: the first-run chat's, before anybody spoke. */
export function isOpeningDocked(chatId: string): boolean {
  return isFirstRunChat(chatId) && hasUserMessage(chatId) === false;
}

/** Whether the chat's opening waits to be offered: the provider page is still up, the page has not yet read whether
 *  it is, or the chat's welcome has yet to come in. */
export function isOpeningWaiting(chatId: string): boolean {
  return !areAccountsLoaded() || isFirstRunProviderPageUp() || isWelcomeComingIn(chatId);
}

/** The opening's suggestions while they are offered, as the chat's next-step set adopted on this draw; null while
 *  there is none, or while the opening waits. */
export function openingSuggestions(chatId: string): readonly Suggestion[] | null {
  if (!isOpeningDocked(chatId) || isOpeningWaiting(chatId)) return null;
  return getNextStepSuggestions(chatId)?.set.suggestions ?? null;
}

/** The composer's placeholder while the opening is offered, or null for its usual one. */
export function openingPlaceholder(chatId: string): string | null {
  return openingSuggestions(chatId) === null ? null : OPENING_PLACEHOLDER;
}

/** Walk the opening with a key pressed in the composer; ``pick`` sends the suggestion Enter picks. True when the
 *  key was the opening's alone, so the composer does nothing more with it. */
export function handleOpeningKeydown(
  chatId: string,
  event: KeyboardEvent,
  draft: string,
  pick: (label: string) => void,
): boolean {
  const suggestions = openingSuggestions(chatId);
  if (suggestions === null) return false;
  const isPlain = !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey;
  const step = pressOpeningKey(chatId, { key: event.key, isPlain, isDraftEmpty: draft === "" }, suggestions.length);
  if (step.picked !== null) pick(suggestions[step.picked].label);
  return step.isConsumed;
}

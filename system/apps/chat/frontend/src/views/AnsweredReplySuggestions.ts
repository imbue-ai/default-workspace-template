/**
 * The suggestions a reply keeps once it has been answered: in the transcript under the reply, the quiet line the
 * next-step strip has above the composer (``views/SuggestionStrip.ts``), which folds the set's pills away behind
 * itself and unfolds them again. They start where the agent's own text does. ``models/Suggestions.ts`` holds every
 * set the page knows and whether each is shown, since a row of the transcript is unmounted as it scrolls out of the
 * window.
 *
 * A click on a pill sends its label through the composer now, as a pill above the composer does. The one the reply
 * was answered with is checked off instead: the pill whose label is what was said next (``views/last-reply.ts``),
 * which the transcript says on every page that shows the chat, a reloaded one included. The line offers no way to
 * switch the placement off: that is the strip's, above the composer.
 */

import m from "mithril";
import { getAnsweredReplySuggestions, toggleAnsweredReplySuggestions } from "../models/Suggestions";
import { submitSuggestion } from "./MessageInput";
import { answerToReply } from "./last-reply";
import { nextStepFacts } from "./NextStepSuggestions";
import { pickedSuggestion, SUGGESTION_PLACEMENT_WORDS, suggestionLine, suggestionPills } from "./SuggestionStrip";

// As wide as its widest pill, on the bubbles' text edge: a bubble's own padding in from the stretch's column
// (``views/machine-bubbles.ts`` STRETCH_TEXT_EDGE_CLASS).
const GROUP_CLASS = "answered-reply-suggestions flex w-fit max-w-full flex-col gap-1.5 pl-4";

/**
 * The line of the last answered reply among ``eventIds`` that the page knows a set for, or null when it knows none,
 * or draws none in the transcript now. ``eventIds`` are the assistant messages one part of the transcript draws, in
 * order.
 */
export function answeredReplySuggestions(chatId: string, eventIds: readonly string[]): m.Vnode | null {
  const words = SUGGESTION_PLACEMENT_WORDS.next_step;
  for (const eventId of [...eventIds].reverse()) {
    const drawn = getAnsweredReplySuggestions(chatId, eventId, () => nextStepFacts(chatId));
    if (drawn === null) continue;
    return m(
      "div",
      {
        class: GROUP_CLASS,
        "data-after-event-id": eventId,
        role: "group",
        "aria-label": words.label,
      },
      [
        suggestionLine({
          label: words.label,
          count: drawn.set.suggestions.length,
          isOpen: drawn.isOpen,
          onToggle: () => toggleAnsweredReplySuggestions(chatId, eventId),
          onDisable: null,
          disableName: words.disableName,
        }),
        drawn.isOpen
          ? suggestionPills(
              drawn.set.suggestions,
              (suggestion) => submitSuggestion(chatId, suggestion.label),
              pickedSuggestion(drawn.set.suggestions, answerToReply(chatId, eventId)),
            )
          : null,
      ],
    );
  }
  return null;
}

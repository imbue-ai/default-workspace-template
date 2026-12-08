/**
 * The first conversation's opening suggestions, docked above the composer (``views/first-run-opening.ts`` says
 * when): one pill to a row, all as wide as the widest, each pill's text starting where the composer's does. Their
 * look is ``style.css``'s (``suggestion-pill--opening``).
 *
 * The first time they are drawn on the page the composer takes the keyboard, unless the page does not have it to
 * give, and the pills rise in from the bottom one at a time. The pill the composer's arrow keys reached wears the
 * composer's focus ring.
 */

import m from "mithril";
import { openingReachedIndex, releaseOpeningKeys, takeOpeningEntrance } from "../models/FirstRunOpening";
import { focusComposer } from "./MessageInput";
import type { PlacementStrip } from "./suggestion-placement";
import { SUGGESTION_PLACEMENT_WORDS } from "./SuggestionStrip";

export interface OpeningSuggestionsAttrs {
  chatId: string;
  strip: PlacementStrip;
}

const PILLS_CLASS = "opening-suggestions-pills flex w-fit max-w-full flex-col items-stretch gap-1.5";

export function OpeningSuggestions(): m.Component<OpeningSuggestionsAttrs> {
  let isRising = false;
  return {
    oninit({ attrs }) {
      isRising = takeOpeningEntrance(attrs.chatId);
    },

    oncreate() {
      if (isRising && document.hasFocus()) focusComposer();
    },

    onremove({ attrs }) {
      releaseOpeningKeys(attrs.chatId);
    },

    view({ attrs }) {
      const { chatId, strip } = attrs;
      const reached = openingReachedIndex(chatId, strip.suggestions.length);
      return m(
        "div",
        {
          class: `opening-suggestions${isRising ? " opening-suggestions--rising" : ""}`,
          "data-placement": strip.placement,
          role: "group",
          "aria-label": SUGGESTION_PLACEMENT_WORDS[strip.placement].label,
        },
        m(
          "div",
          { class: PILLS_CLASS },
          strip.suggestions.map((suggestion, index) =>
            m(
              "button",
              {
                key: suggestion.suggestion_id,
                type: "button",
                class: "suggestion-pill suggestion-pill--opening",
                "data-reached": index === reached ? "true" : undefined,
                onclick: () => {
                  releaseOpeningKeys(chatId);
                  strip.onPick(suggestion);
                },
              },
              suggestion.label,
            ),
          ),
        ),
      );
    },
  };
}

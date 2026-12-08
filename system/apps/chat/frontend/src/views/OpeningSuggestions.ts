/**
 * The first conversation's opening suggestions, docked above the composer (``views/first-run-opening.ts`` says
 * when): one pill to a row, all as wide as the widest, each pill's text starting where the composer's does. Their
 * look is ``style.css``'s (``suggestion-pill--opening``).
 *
 * The first time they are drawn on the page the composer takes the keyboard, unless the page does not have it to
 * give, and the pills rise in from the bottom one at a time. The pill the composer's arrow keys reached wears the
 * composer's focus ring, and is read out to a screen reader, since the keyboard stays in the composer.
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

// The 30px sets a pill's label where the composer's text starts: past the composer's edge, padding and leading
// button, less the pill's own padding and border.
const GROUP_CLASS = "opening-suggestions pl-[30px]";

const PILLS_CLASS = "opening-suggestions-pills flex w-fit max-w-full flex-col items-stretch gap-1.5";

// Drawn empty with the pills, so that what it says once a pill is reached is announced.
const REACHED_ANNOUNCEMENT_CLASS = "opening-suggestions-reached sr-only";

function reachedAnnouncement(strip: PlacementStrip, reached: number | null): string {
  if (reached === null) return "";
  return `${strip.suggestions[reached].label}, suggestion ${reached + 1} of ${strip.suggestions.length}`;
}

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
          class: `${GROUP_CLASS}${isRising ? " opening-suggestions--rising" : ""}`,
          "data-placement": strip.placement,
          role: "group",
          "aria-label": SUGGESTION_PLACEMENT_WORDS[strip.placement].label,
        },
        [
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
          m("div", { class: REACHED_ANNOUNCEMENT_CLASS, "aria-live": "polite" }, reachedAnnouncement(strip, reached)),
        ],
      );
    },
  };
}

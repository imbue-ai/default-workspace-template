/**
 * The first conversation's opening suggestions, docked above the composer (``views/opening-placement.ts`` says
 * when): one pill to a row, all as wide as the widest, each pill's text starting where the composer's does. Their
 * look, and the rise they make the first time the page draws them, are ``style.css``'s (``suggestion-pill--opening``,
 * ``opening-pill-rise``). The pill the composer's keys reached (``models/OpeningKeys.ts``) wears the composer's focus
 * ring, and is read out to a screen reader, since the keyboard stays in the composer.
 */

import m from "mithril";
import { openingReachedIndex, releaseOpeningKeys } from "../models/OpeningKeys";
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
  const place = `suggestion ${reached + 1} of ${strip.suggestions.length}`;
  return `${strip.suggestions[reached].label}, ${place}, press Enter to send`;
}

// The chats whose opening this page has drawn: an opening rises in once, and is drawn in place after that.
const enteredChatIds = new Set<string>();

export function resetOpeningEntranceForTests(): void {
  enteredChatIds.clear();
}

export function OpeningSuggestions(): m.Component<OpeningSuggestionsAttrs> {
  let isRising = false;
  return {
    oninit({ attrs }) {
      isRising = !enteredChatIds.has(attrs.chatId);
      enteredChatIds.add(attrs.chatId);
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
                  style: `--rise-order: ${strip.suggestions.length - 1 - index}`,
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

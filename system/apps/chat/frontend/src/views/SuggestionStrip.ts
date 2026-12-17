/**
 * A strip: the suggestions of one placement, above the composer. It is one quiet line over its pills: the line
 * folds them away ("Hide") and, folded, names them and says how many wait ("Suggestions (3)"); the pills are a
 * numbered list, one to a row and all as wide as the widest, the recommended one in the success colour; their look
 * is ``style.css``'s (``suggestion-pill``).
 *
 * Both placements read alike. The whole strip floats over the end of the transcript, at the left, its pills' words
 * starting where the composer's own text does (``views/SuggestionLayer.ts``), so it takes no room in the footer and
 * showing or hiding the pills moves nothing there. The next-step strip's line is a button: it offers to hide the
 * pills, folds them away behind itself, where it says how many wait, and unfolds them again. A new-chat strip's
 * pills are always shown, and its line is its name alone. While the pills are shown the line also holds, at its far
 * end, the word that switches the placement off ("Disable"), which appears under the pointer or with the
 * keyboard's focus.
 *
 * The same line stands in the transcript under a reply that has been answered
 * (``views/AnsweredReplySuggestions.ts``), with the pills under it.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { Suggestion, SuggestionPlacement } from "../models/Suggestions";

/** What a placement's strip says of itself. */
interface PlacementWords {
  // What its suggestions are called: the words of its line, and the accessible name of their group.
  label: string;
  // What the words that switch the placement off say in full, to a screen reader.
  disableName: string;
  offNotice: string;
}

export const SUGGESTION_PLACEMENT_WORDS: Record<SuggestionPlacement, PlacementWords> = {
  next_step: {
    label: "Suggestions",
    disableName: "Disable suggestions",
    offNotice: "Next step suggestions are off.",
  },
  new_chat: {
    label: "Things to try",
    disableName: "Disable new chat suggestions",
    offNotice: "New chat suggestions are off.",
  },
};

// What the words that switch a placement off say on the page.
const DISABLE_WORDS = "Disable";

// What the button of a line says while its suggestions are shown, and in full to a screen reader.
const HIDE_WORDS = "Hide";
const HIDE_NAME = "Hide suggestions";

export interface SuggestionStripAttrs {
  placement: SuggestionPlacement;
  suggestions: readonly Suggestion[];
  /** The pills are shown under the strip's line. */
  isOpen: boolean;
  onPick: (suggestion: Suggestion) => void;
  /** Folds the pills away behind the strip's line, or unfolds them; null for a strip whose pills are always
   *  shown, whose line is then its name alone. */
  onToggle: (() => void) | null;
  /** Switches the placement off; null for a viewer who is not offered that (anyone but the workspace's owner). */
  onDisable: (() => void) | null;
}

// As wide as its widest pill, the line stretched to that, so what switches the placement off ends where the pills
// do. It takes the pointer as one box (``style.css``).
const STRIP_CLASS = "suggestion-strip flex w-fit max-w-full min-h-0 flex-col gap-1.5";

// Every pill stretched to the widest's width, their contents from the left.
const PILLS_CLASS = "suggestion-strip-pills flex w-full flex-col items-stretch gap-1.5";

// The pills alone rise in. A list taller than the room it is given scrolls here, under the line.
const SCROLL_CLASS = "suggestion-layer-scroll suggestion-rise min-h-0 overflow-y-auto";

const LINE_CLASS = "suggestion-line";

/** The suggestion of ``suggestions`` that ``answer`` picked, or null for none: the one whose label is what was
 *  said, alone or as its last line (a pill clicked over a draft is sent under the draft's own text). */
export function pickedSuggestion(suggestions: readonly Suggestion[], answer: string | null): Suggestion | null {
  if (answer === null) return null;
  const said = answer.trim();
  return suggestions.find((suggestion) => said === suggestion.label || said.endsWith(`\n${suggestion.label}`)) ?? null;
}

/**
 * The suggestions as pills, in order, each numbered by the page's style; a click picks that one. ``picked`` is the
 * one already taken, where the set has been answered: it is checked off, a check standing where its number would,
 * dimmed, and no longer a way to say the same thing again.
 */
export function suggestionPills(
  suggestions: readonly Suggestion[],
  onPick: (suggestion: Suggestion) => void,
  picked: Suggestion | null = null,
): m.Vnode {
  return m(
    "div",
    { class: PILLS_CLASS },
    suggestions.map((suggestion) => {
      const isPicked = suggestion.suggestion_id === picked?.suggestion_id;
      return m(
        "button",
        {
          key: suggestion.suggestion_id,
          type: "button",
          class: [
            "suggestion-pill",
            suggestion.is_recommended ? "suggestion-pill--recommended" : "",
            isPicked ? "suggestion-pill--picked" : "",
          ]
            .filter((name) => name !== "")
            .join(" "),
          ...(isPicked ? { disabled: true, "aria-pressed": "true" } : {}),
          onclick: () => onPick(suggestion),
        },
        [
          isPicked
            ? m("span", { class: "suggestion-pill-check" }, m.trust(icon("check", { size: 12, strokeWidth: 2.2 })))
            : null,
          m("span", { class: "suggestion-pill-label" }, suggestion.label),
        ],
      );
    }),
  );
}

/** What the line over a set of suggestions holds. */
export interface SuggestionLineAttrs {
  /** What the suggestions are called. */
  label: string;
  count: number;
  /** The suggestions are shown under the line. */
  isOpen: boolean;
  /** Folds the suggestions away behind the line, or unfolds them; null where they are always shown. */
  onToggle: (() => void) | null;
  /** Switches the placement off, offered at the line's far end while the suggestions are shown; null where the
   *  line offers no such thing. */
  onDisable: (() => void) | null;
  /** What the words that switch the placement off say in full, to a screen reader. */
  disableName: string;
}

/**
 * The quiet line over a set of suggestions: the button that offers to hide them while they are shown and, once they
 * are folded away, says what they are called and how many wait, and unfolds them. Where they are always shown, what
 * they are called stands alone as words.
 */
export function suggestionLine(attrs: SuggestionLineAttrs): m.Vnode {
  const name =
    attrs.onToggle === null
      ? m("span", { class: "suggestion-line-label" }, attrs.label)
      : m(
          "button",
          {
            type: "button",
            class: "suggestion-line-label suggestion-line-toggle",
            "aria-expanded": attrs.isOpen ? "true" : "false",
            ...(attrs.isOpen ? { "aria-label": HIDE_NAME } : {}),
            onclick: attrs.onToggle,
          },
          [
            m("span", { class: "suggestion-line-chevron" }, m.trust(icon("chevron-down", { size: 12 }))),
            attrs.isOpen ? HIDE_WORDS : `${attrs.label} (${attrs.count})`,
          ],
        );
  const disable =
    attrs.isOpen && attrs.onDisable !== null
      ? m(
          "button",
          {
            type: "button",
            class: "suggestion-strip-disable",
            "aria-label": attrs.disableName,
            onclick: attrs.onDisable,
          },
          DISABLE_WORDS,
        )
      : null;
  return m("div", { class: LINE_CLASS }, [name, disable]);
}

/** A strip: its line, and under it its pills while they are shown. */
export function SuggestionStrip(): m.Component<SuggestionStripAttrs> {
  return {
    view({ attrs }) {
      const words = SUGGESTION_PLACEMENT_WORDS[attrs.placement];
      return m(
        "div",
        {
          class: `${STRIP_CLASS} ${attrs.isOpen ? "suggestion-strip--open" : "suggestion-strip--collapsed"}`,
          "data-placement": attrs.placement,
          role: "group",
          "aria-label": words.label,
        },
        [
          suggestionLine({
            label: words.label,
            count: attrs.suggestions.length,
            isOpen: attrs.isOpen,
            onToggle: attrs.onToggle,
            onDisable: attrs.onDisable,
            disableName: words.disableName,
          }),
          attrs.isOpen
            ? m(
                "div",
                { class: "suggestion-strip-body flex min-h-0 flex-col" },
                m("div", { class: SCROLL_CLASS }, suggestionPills(attrs.suggestions, attrs.onPick)),
              )
            : null,
        ],
      );
    },
  };
}

/** What takes a strip's place for a few seconds once its line switched the placement off: one line, and a way back. */
export function suggestionsOffNotice(placement: SuggestionPlacement, onUndo: () => void): m.Vnode {
  return m(
    "div",
    {
      class: "suggestions-off-notice flex w-fit max-w-full items-center gap-1 type-caption text-content-subtle",
      "data-placement": placement,
      role: "status",
    },
    [
      m("span", SUGGESTION_PLACEMENT_WORDS[placement].offNotice),
      m(Button, { variant: "ghost", sm: true, extra: "suggestions-off-undo", onclick: onUndo }, "Undo"),
    ],
  );
}

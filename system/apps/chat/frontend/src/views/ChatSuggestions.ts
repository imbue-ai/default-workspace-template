/**
 * The suggestions above the composer: the strips of the two placements. Things worth trying in Studio on a chat
 * nobody has spoken in ("Things to try", ``views/NewChatStrip.ts``), and the suggested answers to the reply the
 * chat waits on (``views/NextStepSuggestions.ts``).
 *
 * A strip is one quiet line over its pills (``views/SuggestionStrip.ts``). This module's component draws the
 * chat's strip whole, in a column of the layer that floats over the end of the transcript
 * (``views/SuggestionLayer.ts``): nothing of it is in the footer, so a strip that comes, goes, or folds its pills
 * away moves nothing there. The line that says a placement was switched off stands in the same place.
 *
 * The two strips are never there together: a chat nobody has spoken in has no reply to suggest answers to, and
 * the first-run chat, whose first strip is its tree's, is offered no new-chat suggestions. Should both ever be,
 * the next-step strip is the one drawn. Each strip's link switches its own placement off for the whole workspace
 * (``views/suggestion-placement.ts``), which only the workspace's owner is offered.
 */

import m from "mithril";
import { ensureChatSettings, isSuggestionSwitchOn } from "../models/ChatSettings";
import { isWelcomeComingIn } from "../models/FirstRunWelcome";
import { isViewerOwner } from "../models/Participants";
import { SUGGESTION_SWITCHES } from "../models/Suggestions";
import type { SuggestionPlacement } from "../models/Suggestions";
import { newChatStrip } from "./NewChatStrip";
import { followNextStepSuggestions, nextStepStrip } from "./NextStepSuggestions";
import { makeSuggestionSwitchLink } from "./suggestion-placement";
import type { PlacementStrip, SuggestionSwitchLink } from "./suggestion-placement";
import { SuggestionStrip, suggestionsOffNotice } from "./SuggestionStrip";

// The order the placements are drawn in: the next-step strip last, so it is the one directly above the composer.
const PLACEMENTS: readonly SuggestionPlacement[] = ["new_chat", "next_step"];

// The transcript's own column, which is the composer's. The room above the strip is where what is drawn behind it
// fades out (``style.css``), and the room under it sets it off from the composer.
const COLUMN_CLASS = "chat-suggestions mx-auto flex min-h-0 w-full max-w-(--width-message-column) flex-col pt-4 pb-2";

// What the column holds starts at the composer's box, a face's width in from the column's edge; the layer then
// moves it so the pills' words start where the composer's own text does (``views/SuggestionLayer.ts``).
const SHIFT_CLASS = "suggestion-layer-shift flex min-h-0 flex-col gap-1 pl-(--width-face-gutter)";

function isPlacementEnabled(placement: SuggestionPlacement): boolean {
  return isSuggestionSwitchOn(SUGGESTION_SWITCHES[placement]) === true;
}

/** The strip each placement has for the chat now, or null for none: one at most, the next-step strip when both
 *  could be, and none while the welcome chat's welcome comes in (``models/FirstRunWelcome.ts``). Read on every
 *  draw. */
export function chatStrips(chatId: string): Record<SuggestionPlacement, PlacementStrip | null> {
  void ensureChatSettings();
  const nextStep = nextStepStrip(chatId);
  // Read on every draw, so the chat's first message is seen whichever strip is drawn.
  const newChat = newChatStrip(chatId, isPlacementEnabled("new_chat"));
  if (isWelcomeComingIn(chatId)) return { new_chat: null, next_step: null };
  return { new_chat: nextStep === null ? newChat : null, next_step: nextStep };
}

export function ChatSuggestions(): m.Component<{ chatId: string }> {
  let shownChatId: string | null = null;
  let stopFollowingNextStep: () => void = () => undefined;
  const links: Record<SuggestionPlacement, SuggestionSwitchLink> = {
    next_step: makeSuggestionSwitchLink("next_step"),
    new_chat: makeSuggestionSwitchLink("new_chat"),
  };

  return {
    oninit() {
      stopFollowingNextStep = followNextStepSuggestions(() => shownChatId);
    },

    onremove() {
      stopFollowingNextStep();
      for (const placement of PLACEMENTS) links[placement].dispose();
    },

    view(vnode) {
      const chatId = vnode.attrs.chatId;
      shownChatId = chatId;
      const strips = chatStrips(chatId);
      const isOwner = isViewerOwner();
      const children: m.Children[] = [];
      for (const placement of PLACEMENTS) {
        const link = links[placement];
        if (link.isOffNoticeShown(isPlacementEnabled(placement))) {
          children.push(m.fragment({ key: `${placement}:off` }, [suggestionsOffNotice(placement, link.undo)]));
          continue;
        }
        const strip = strips[placement];
        if (strip === null) continue;
        children.push(
          m(SuggestionStrip, {
            // Another set's pills rise in rather than changing in place.
            key: `${placement}:${strip.setKey}`,
            placement,
            suggestions: strip.suggestions,
            isOpen: strip.isOpen,
            onPick: strip.onPick,
            onToggle: strip.onToggle,
            onDisable: isOwner ? link.disable : null,
          }),
        );
      }
      if (children.length === 0) return null;
      return m("div", { class: COLUMN_CLASS }, m("div", { class: SHIFT_CLASS }, children));
    },
  };
}

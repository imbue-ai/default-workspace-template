/**
 * The suggestions above the composer: the strips of the two placements. Things worth trying in Studio on a chat
 * nobody has spoken in ("Things to try", ``views/NewChatStrip.ts``), and the suggested answers to the reply the
 * chat waits on (``views/NextStepSuggestions.ts``).
 *
 * A strip is its pills over one quiet line. This module's component draws the lines, in a column in the footer
 * that holds exactly one such line directly above the composer in every chat with an agent, with or without
 * anything to say, so a strip that comes or goes moves nothing; only next-step suggestions known to be switched
 * off take it away. The pills are drawn over the end of the transcript (``views/SuggestionLayer.ts``), from the
 * same read of the chat (``chatStrips``).
 *
 * The first-run chat's opening is the exception (``views/first-run-opening.ts``): its pills are docked in this
 * column in place of the line, with no line and no link, and nothing of them floats over the transcript
 * (``views/OpeningSuggestions.ts``). While something holds the opening back the column keeps the empty line.
 *
 * The two strips are never there together: a chat nobody has spoken in has no reply to suggest answers to, and
 * the first-run chat, whose first strip is its tree's, is offered no new-chat suggestions. Should both ever be,
 * the next-step strip is the one drawn. Each strip's link switches its own placement off for the whole workspace
 * (``views/suggestion-placement.ts``), which only the workspace's owner is offered.
 */

import m from "mithril";
import { faceGutterInset } from "./participant-picture";
import { ensureChatSettings, isSuggestionSwitchOn } from "../models/ChatSettings";
import { isRoomChat } from "../models/Chats";
import { isOpeningHeld } from "../models/FirstRunOpening";
import { isViewerOwner } from "../models/Participants";
import { SUGGESTION_SWITCHES } from "../models/Suggestions";
import type { SuggestionPlacement } from "../models/Suggestions";
import { newChatStrip } from "./NewChatStrip";
import { followNextStepSuggestions, isNextStepSwitchedOff, nextStepStrip } from "./NextStepSuggestions";
import { OpeningSuggestions } from "./OpeningSuggestions";
import { makeSuggestionSwitchLink } from "./suggestion-placement";
import type { PlacementStrip, SuggestionSwitchLink } from "./suggestion-placement";
import { emptyNextStepLine, SuggestionStrip, suggestionsOffNotice } from "./SuggestionStrip";

// The order the placements are drawn in: the next-step strip last, so its line is the one directly above the
// composer.
const PLACEMENTS: readonly SuggestionPlacement[] = ["new_chat", "next_step"];

// The composer's own column, so the strips line up with its edge.
const COLUMN_CLASS = "chat-suggestions mx-auto mb-2 flex w-full max-w-(--width-message-column) flex-col gap-1";

function isPlacementEnabled(placement: SuggestionPlacement): boolean {
  return isSuggestionSwitchOn(SUGGESTION_SWITCHES[placement]) === true;
}

/** The strip each placement has for the chat now, or null for none: one at most, the next-step strip when both
 *  could be. Each part of the page that draws a strip reads it on its own draw. */
export function chatStrips(chatId: string): Record<SuggestionPlacement, PlacementStrip | null> {
  void ensureChatSettings();
  const nextStep = nextStepStrip(chatId);
  // Read on every draw, so the chat's first message is seen whichever strip is drawn.
  const newChat = newChatStrip(chatId, isPlacementEnabled("new_chat"));
  return { new_chat: nextStep === null ? newChat : null, next_step: nextStep };
}

/** The strip whose pills float over the transcript's end for the chat now, or null when none do. */
export function openStrip(chatId: string): PlacementStrip | null {
  const strips = chatStrips(chatId);
  const strip = strips.next_step ?? strips.new_chat;
  return strip !== null && strip.isOpen && !strip.isDocked ? strip : null;
}

export function ChatSuggestions(): m.Component<{ chatId: string; isGutterHeld?: boolean }> {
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
      // A new-chat strip's own line stands where the next-step line would, at the same height.
      const isEmptyLineKept = !isRoomChat(chatId) && !isNextStepSwitchedOff() && strips.new_chat === null;
      const isOwner = isViewerOwner();
      const children: m.Children[] = [];
      for (const placement of PLACEMENTS) {
        const link = links[placement];
        if (link.isOffNoticeShown(isPlacementEnabled(placement))) {
          children.push(m.fragment({ key: `${placement}:off` }, [suggestionsOffNotice(placement, link.undo)]));
          continue;
        }
        const strip = strips[placement];
        if (strip !== null && strip.isDocked) {
          children.push(
            isOpeningHeld(chatId)
              ? m.fragment({ key: `${placement}:empty` }, [emptyNextStepLine()])
              : m(OpeningSuggestions, { key: `${placement}:opening:${strip.setKey}`, chatId, strip }),
          );
          continue;
        }
        if (strip === null) {
          if (placement === "next_step" && isEmptyLineKept) {
            children.push(m.fragment({ key: "next_step:empty" }, [emptyNextStepLine()]));
          }
          continue;
        }
        children.push(
          m(SuggestionStrip, {
            key: `${placement}:${strip.setKey}`,
            placement,
            count: strip.suggestions.length,
            isOpen: strip.isOpen,
            onToggle: strip.onToggle,
            onDisable: isOwner ? link.disable : null,
          }),
        );
      }
      if (children.length === 0) return null;
      // The docked opening lines up with the composer's box, which stands a face's gutter in whether or not the
      // gutter holds something beside it, so the column keeps its inset for it.
      const isGutterHeld = vnode.attrs.isGutterHeld === true && strips.next_step?.isDocked !== true;
      return m("div", { class: `${COLUMN_CLASS}${faceGutterInset(isGutterHeld)}` }, children);
    },
  };
}

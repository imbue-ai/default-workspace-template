/**
 * "Last message 3 days ago", under the latest message of a chat that is not working: so the user can tell a chat
 * nobody has touched in days from one in use before stopping or deleting it. The exact time is its tooltip.
 *
 * The time is the transcript's own timestamp of the latest message from either side, so a helper chat messaged
 * only by the agent that started it reads as right as one the user talks to. A command the person runs in bash
 * mode counts as theirs. A compaction, a system chip or another injection the transcript records as a user message
 * does not count, nor does a provider failure's notice. It hides while the agent works on a turn (the status row
 * says so), while a message is on its way to it, from this page or another, and while the first-run welcome comes in
 * (``models/FirstRunWelcome.ts``), whose messages it would date before they show.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { getChatById } from "../models/Chats";
import { isWelcomeComingIn } from "../models/FirstRunWelcome";
import { getOutgoingMessages } from "../models/OutgoingMessages";
import type { TranscriptEvent } from "../models/Response";
import { isPersonsChipMessage, isTurnUserMessage } from "./message-classification";
import { AGENT_TEXT_EDGE_CLASS } from "./machine-bubbles";
import { Age, longAge } from "./relativeTime";

function isMessage(event: TranscriptEvent): boolean {
  if (event.type === "assistant_message") return !event.is_api_error && !event.is_auth_error;
  return event.type === "user_message" && (isTurnUserMessage(event) || isPersonsChipMessage(event));
}

/** When the transcript's latest message was, in epoch milliseconds, or null when the mark shows nothing. */
export function lastMessageAtMs(chatId: string, events: readonly TranscriptEvent[]): number | null {
  const chat = getChatById(chatId);
  if (chat === undefined || chat.status === "working" || chat.handoff !== null) return null;
  if (chat.active_agent.queued_messages.length > 0 || getOutgoingMessages(chatId).length > 0) return null;
  if (isWelcomeComingIn(chatId)) return null;
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (!isMessage(event)) continue;
    const at = Date.parse(event.timestamp);
    if (!Number.isNaN(at)) return at;
  }
  return null;
}

export function LastMessageMark(): m.Component<{ chatId: string; events: TranscriptEvent[] }> {
  return {
    view(vnode) {
      const atMs = lastMessageAtMs(vnode.attrs.chatId, vnode.attrs.events);
      if (atMs === null) return null;
      // Set like a tool chip at rest (ToolChipGroup.ts): the same glyph size and stroke, gap, type and colour, so
      // the line reads as one of the transcript's quiet status rows.
      return m(
        "div",
        {
          class: `last-message-mark -mt-3.5 mb-5 ${AGENT_TEXT_EDGE_CLASS} flex items-center gap-1 type-caption text-content-subtlest`,
        },
        [
          m.trust(icon("clock", { size: 16, strokeWidth: 1.75, className: "last-message-mark__icon shrink-0" })),
          m("span", { class: "min-w-0" }, [
            "Last message ",
            m(Age, { atMs, format: longAge, tooltipLead: "Last message", class: "last-message-mark__age" }),
          ]),
        ],
      );
    },
  };
}

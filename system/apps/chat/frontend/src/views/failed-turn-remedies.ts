/**
 * The ways out of a failed turn whose conversation outgrew the model, which the failed-turn card draws: a new chat,
 * and, where the chat's agent can compact its conversation, a compaction. Another provider meets the same limit, so
 * the card offers no switch for it.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { isSubagentPage } from "../document-meta";
import { mintMessageId, sendMessage } from "../models/Response";
import { declinedCompactLines, describeCompactFailure, isDeclinedCompact } from "./composer-failures";
import { raiseFailureNotice, startReplacementChat } from "./MessageInput";

// The chats a Compact press's /compact is on its way to, so a second press does not send another.
const compactSendsInFlight = new Set<string>();

function sendCompact(chatId: string): Promise<unknown> {
  return sendMessage(chatId, "/compact", mintMessageId());
}

/** Send /compact for the user. A failure goes to the composer's notice: the conversation may be too long to compact
 *  as well, and the turn's other button stays where it is. */
async function compactConversation(chatId: string): Promise<void> {
  if (compactSendsInFlight.has(chatId)) return;
  compactSendsInFlight.add(chatId);
  m.redraw();
  try {
    await sendCompact(chatId);
  } catch (error) {
    if (isDeclinedCompact(error)) {
      raiseFailureNotice(chatId, { describe: declinedCompactLines, error, tone: "neutral" });
    } else {
      raiseFailureNotice(chatId, {
        describe: describeCompactFailure,
        error,
        // One nothing answered may be compacting already.
        retry:
          describeRequestFailure(error).cause === "not_answered"
            ? undefined
            : async () => {
                await sendCompact(chatId);
              },
      });
    }
  } finally {
    compactSendsInFlight.delete(chatId);
    m.redraw();
  }
}

/** Whether a Compact press's /compact is on its way to ``chatId``, for a memoized turn to repaint on. */
export function isCompactOnItsWay(chatId: string): boolean {
  return compactSendsInFlight.has(chatId);
}

/** The buttons for a conversation too long for the model, the first primary and the rest secondary: "Start a new
 *  chat", and "Compact" where the chat's agent can compact (``canCompact``). They act on the chat the page shows, so
 *  a subagent view, whose turns are not the chat's, gets none. */
export function renderTooLongActions(chatId: string, canCompact: boolean): m.Vnode[] {
  if (isSubagentPage()) return [];
  return canCompact ? [renderNewChatButton(), renderCompactButton(chatId)] : [renderNewChatButton()];
}

function renderNewChatButton(): m.Vnode {
  return m(
    Button,
    { variant: "primary", extra: "provider-error-new-chat", onclick: () => startReplacementChat() },
    "Start a new chat",
  );
}

function renderCompactButton(chatId: string): m.Vnode {
  const isCompacting = compactSendsInFlight.has(chatId);
  return m(
    Button,
    {
      variant: "secondary",
      extra: "provider-error-compact",
      disabled: isCompacting,
      onclick: () => void compactConversation(chatId),
    },
    isCompacting ? "Sending /compact…" : "Compact",
  );
}

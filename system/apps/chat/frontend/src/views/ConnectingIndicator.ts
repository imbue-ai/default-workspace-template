/**
 * Whether a sent message is waiting for the agent to come up, and what the status row at the end of
 * the transcript says about it: "Connecting to Opus 5.5 on Anthropic...", naming the model and the
 * provider as far as the chat knows them yet (the row itself is ActivityIndicator). A send that is
 * starting a stopped agent (an older chat left idle) says "Waking up Opus 5.5 on Anthropic..." instead,
 * so the wait reads as the agent coming back rather than as a connection that should already be there.
 * That one shows from the moment the message leaves the composer: the chat's snapshot already says its agent
 * is stopped, so the page names the wait at once rather than reading "Sending..." until the backend reports it.
 *
 * Connecting is a sub-state of Sending (contract A1): the message already shows as sent, and
 * this says where the wait is. The backend reports it on the chat's snapshot
 * (``active_agent.is_connecting``). A chat still being created has no snapshot yet, and a message
 * sent to it waits for the create, so that wait reads the same way. A switching chat is left to
 * the handoff's own progress text.
 */

import { getChatById, getProvisionalChat } from "../models/Chats";
import { effectiveChoice } from "../models/ModelSettings";
import { getOutgoingMessages } from "../models/OutgoingMessages";
import { accountForAgent, accountForFirstSend } from "../models/Providers";
import { isAgentProcessDead } from "./agentLiveness";

export function isChatConnecting(chatId: string): boolean {
  const chat = getChatById(chatId);
  if (chat !== undefined) {
    return chat.handoff === null && chat.active_agent.is_connecting;
  }
  const provisional = getProvisionalChat(chatId);
  return (
    provisional?.phase === "creating" && (provisional.held_sends.length > 0 || getOutgoingMessages(chatId).length > 0)
  );
}

/** Whether a send to the chat is starting its stopped agent: reported by the backend, or a send of this page's
 *  still on its way to a chat whose agent the snapshot says is stopped. A room's send starts nothing. */
export function isChatWakingUp(chatId: string): boolean {
  const chat = getChatById(chatId);
  if (chat === undefined || chat.handoff !== null) return false;
  if (chat.active_agent.is_connecting) return chat.active_agent.is_waking_up;
  return chat.kind !== "room" && isAgentProcessDead(chat.active_agent.state) && getOutgoingMessages(chatId).length > 0;
}

/** What the status row says: the model and the provider the message is waiting for, as far as they are known,
 *  and whether that agent is being woken up from stopped. */
export function connectingLabel(chatId: string): string {
  const chat = getChatById(chatId);
  const account =
    chat === undefined
      ? accountForFirstSend(getProvisionalChat(chatId)?.account_id)
      : accountForAgent(chat.active_agent.account_id ?? undefined);
  const model =
    chat === undefined ? null : (effectiveChoice(chatId, chat.active_agent.model_choice)?.matched?.label ?? null);
  const provider = account?.provider ?? null;
  if (isChatWakingUp(chatId)) {
    if (model !== null && provider !== null) return `Waking up ${model} on ${provider}…`;
    if (model !== null) return `Waking up ${model}…`;
    return provider === null ? "Waking up the agent…" : `Waking up the agent on ${provider}…`;
  }
  if (model !== null && provider !== null) return `Connecting to ${model} on ${provider}…`;
  const target = model ?? provider;
  return target === null ? "Connecting…" : `Connecting to ${target}…`;
}

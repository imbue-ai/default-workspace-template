/** A whole chat-list row for tests: an idle, listed chat that is not the main chat, with every field overridable. */

import type { ChatRow } from "./rows";

export function chatRowFixture(chatId: string, overrides: Partial<ChatRow> = {}): ChatRow {
  return {
    chatId,
    kind: "agent",
    title: chatId,
    status: "idle",
    labels: {},
    agentIds: [chatId],
    lastActiveMs: null,
    isMain: false,
    hasMention: false,
    hasUnseenTurn: false,
    participants: [],
    isAgentProcessDead: false,
    ...overrides,
  };
}

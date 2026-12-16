/** A whole chat snapshot for tests, as the chat app pushes one, with every field overridable. */

import type { ActiveAgent, ChatSnapshot, HandoffState, ProvisionalChat } from "./Chats";

export function chatSnapshotFixture(
  chatId: string,
  overrides: Partial<Omit<ChatSnapshot, "active_agent">> & { active_agent?: Partial<ActiveAgent> } = {},
): ChatSnapshot {
  const { active_agent: agentOverrides, ...chatOverrides } = overrides;
  return {
    chat_id: chatId,
    kind: "agent",
    title: chatId,
    name: chatId,
    project: null,
    status: "idle",
    labels: {},
    agent_ids: [chatId],
    handoff: null,
    last_messaged_at: null,
    last_active_at: null,
    awaiting_chat_ids: [],
    ...chatOverrides,
    active_agent: {
      agent_id: chatId,
      name: chatId,
      harness: "claude",
      account_id: null,
      state: "RUNNING",
      activity_state: null,
      compaction_cause: null,
      running_tool_call: null,
      model_choice: null,
      usage: null,
      usage_totals: null,
      queued_messages: [],
      shoulder_tap_available: false,
      is_connecting: false,
      is_waking_up: false,
      is_resending_after_sign_in: false,
      limit_retry: null,
      is_busy: false,
      background_tasks: [],
      is_interrupted: false,
      ...agentOverrides,
    },
  };
}

/** A chat's in-progress switch to another harness (the backend's ``HandoffState``), for tests:
 *  a claude chat moving to a codex account, with the confirming message held. */
export function handoffStateFixture(overrides: Partial<HandoffState> = {}): HandoffState {
  return {
    kind: "handoff",
    phase: "summarizing",
    started_at: "2026-09-14T12:00:00Z",
    target_lane: "openai",
    target_account_id: "acct-openai",
    target_harness: "codex",
    target_label: "Codex",
    held_sends: [{ message_id: "trigger-1", text: "Carry on in Codex" }],
    model_pick: null,
    error: null,
    failed_step: null,
    is_fresh_start: false,
    has_landed: false,
    ...overrides,
  };
}

/** A chat's in-progress rebind (the same ``HandoffState`` shape), for tests: a claude chat's agent
 *  restarting on a second Anthropic account, with the confirming message held. */
export function rebindStateFixture(overrides: Partial<HandoffState> = {}): HandoffState {
  return {
    kind: "rebind",
    phase: "restarting",
    started_at: "2026-09-14T12:00:00Z",
    target_lane: "anthropic",
    target_account_id: "acct-anthropic-2",
    target_harness: "claude",
    target_label: "Anthropic 2 (Claude Code)",
    held_sends: [{ message_id: "trigger-1", text: "Carry on on the other account" }],
    model_pick: null,
    error: null,
    failed_step: null,
    is_fresh_start: false,
    has_landed: false,
    ...overrides,
  };
}

/** A chat still being created (the backend's ``ProvisionalChat`` as the pages are sent it), for tests: an agent chat on
 *  an Anthropic account with nothing held yet, every field overridable. */
export function provisionalChatFixture(chatId: string, overrides: Partial<ProvisionalChat> = {}): ProvisionalChat {
  return {
    chat_id: chatId,
    name: "Chat 1",
    account_id: "acct-1",
    kind: "agent",
    phase: "creating",
    message: "",
    error: null,
    is_seeded: false,
    held_sends: [],
    model_pick: null,
    ...overrides,
  };
}

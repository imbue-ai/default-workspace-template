// @vitest-environment jsdom
//
// The provisional-chat state machine, driven through the socket the way the chat app pushes it:
// the messages below are the wire shapes of ``ws_broadcaster.py``.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const providers = vi.hoisted(() => ({ loadAccounts: vi.fn(async () => undefined) }));
const chatSettings = vi.hoisted(() => ({ rereadChatSettings: vi.fn() }));
const memoryChanges = vi.hoisted(() => ({ rereadMemoryChanges: vi.fn() }));

vi.mock("mithril", () => ({ default: { redraw: vi.fn(), request: vi.fn() } }));
vi.mock("./Providers", () => ({ loadAccounts: providers.loadAccounts }));
vi.mock("./ChatSettings", () => ({ rereadChatSettings: chatSettings.rereadChatSettings }));
vi.mock("./MemoryChanges", () => ({ rereadMemoryChanges: memoryChanges.rereadMemoryChanges }));
vi.mock("@imbue/workspace-ui/src/base-path", () => ({
  apiUrl: (path: string) => path,
  wsUrl: (path: string) => `ws://test${path}`,
}));

import type { DiscardedChat, ProvisionalChat } from "./Chats";
import { chatSnapshotFixture } from "./chatSnapshotFixture";

type ChatsModule = typeof import("./Chats");

/** Stands in for the page's WebSocket: the manager's handlers are driven by hand and the socket
 *  never closes, so no reconnect timer is ever scheduled. */
class FakeSocket {
  static latest: FakeSocket | null = null;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number; reason: string; wasClean: boolean }) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(public readonly url: string) {
    FakeSocket.latest = this;
  }

  close(): void {}
}

function push(message: object): void {
  const socket = FakeSocket.latest;
  if (socket === null || socket.onmessage === null) throw new Error("the manager opened no socket");
  socket.onmessage({ data: JSON.stringify(message) });
}

/** The socket (re)opening, after which the app replays what it holds. */
function open(): void {
  const socket = FakeSocket.latest;
  if (socket === null || socket.onopen === null) throw new Error("the manager opened no socket");
  socket.onopen();
}

const chat = chatSnapshotFixture;

function proto(chatId: string, phase: ProvisionalChat["phase"], error: string | null = null): ProvisionalChat {
  return {
    chat_id: chatId,
    name: "Chat 1",
    account_id: "acct-1",
    kind: "agent",
    phase,
    message: "",
    error,
    is_seeded: false,
    held_sends: [],
    model_pick: null,
  };
}

/** Whether a promise has settled yet, without waiting on it: the hold must be observable. A
 *  settled promise's reaction runs before the timer's macrotask, so the race is decisive. */
function settledState(promise: Promise<void>): Promise<"pending" | "resolved" | "rejected"> {
  return Promise.race([
    promise.then(
      () => "resolved" as const,
      () => "rejected" as const,
    ),
    new Promise<"pending">((resolve) => setTimeout(() => resolve("pending"), 0)),
  ]);
}

describe("the provisional chats over the socket", () => {
  let manager: ChatsModule;

  beforeEach(async () => {
    vi.resetModules();
    vi.stubGlobal("WebSocket", FakeSocket);
    manager = await import("./Chats");
    manager.initChats();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    FakeSocket.latest = null;
  });

  it("stores a pushed record and replaces it when the same chat is pushed in a new phase", () => {
    push({ type: "provisional_chat_created", ...proto("agent-1", "awaiting_first_send") });
    expect(manager.getProvisionalChat("agent-1")?.phase).toBe("awaiting_first_send");

    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    expect(manager.getProvisionalChat("agent-1")?.phase).toBe("creating");
  });

  it("drops the record and releases a held send once the chat list names the chat", async () => {
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    const registered = manager.whenChatRegistered("agent-1");
    expect(await settledState(registered)).toBe("pending");

    push({ type: "chats_updated", chats: [chat("agent-1")] });

    await expect(registered).resolves.toBeUndefined();
    expect(manager.getProvisionalChat("agent-1")).toBeUndefined();
    expect(manager.getChatById("agent-1")?.chat_id).toBe("agent-1");
  });

  it("tells the held-send listeners which message never reached its agent, and why", () => {
    const failures: [string, string, string, string][] = [];
    manager.addHeldSendFailedListener((chatId, messageId, detail, kind) =>
      failures.push([chatId, messageId, detail, kind]),
    );
    push({
      type: "held_send_failed",
      chat_id: "agent-1",
      message_id: "m-1",
      detail: "Claude is waiting on something in its terminal",
      kind: "input_blocked",
    });
    expect(failures).toEqual([["agent-1", "m-1", "Claude is waiting on something in its terminal", "input_blocked"]]);
  });

  it("tells the active-agent listeners when a chat runs on a different agent than before", () => {
    const changes: [string, string, string][] = [];
    manager.addActiveAgentChangedListener((chatId, previous, current) => changes.push([chatId, previous, current]));
    push({ type: "chats_updated", chats: [chat("agent-1", { active_agent: { agent_id: "agent-1" } })] });
    push({
      type: "chats_updated",
      chats: [chat("agent-1", { active_agent: { agent_id: "agent-1", state: "STOPPED" } })],
    });
    expect(changes).toEqual([]);
    push({ type: "chats_updated", chats: [chat("agent-1", { active_agent: { agent_id: "agent-2" } })] });
    expect(changes).toEqual([["agent-1", "agent-1", "agent-2"]]);
    // A chat seen for the first time has no previous agent to compare against.
    push({
      type: "chats_updated",
      chats: [chat("agent-1", { active_agent: { agent_id: "agent-2" } }), chat("agent-9")],
    });
    expect(changes).toHaveLength(1);
  });

  it("takes the main chat from the list, even when only the main chat changed", () => {
    push({ type: "chats_updated", chats: [chat("agent-1"), chat("agent-2")], main_chat_id: "agent-1" });
    expect(manager.getMainChatId()).toBe("agent-1");

    push({ type: "chats_updated", chats: [chat("agent-1"), chat("agent-2")], main_chat_id: "agent-2" });

    expect(manager.getMainChatId()).toBe("agent-2");
  });

  it("takes from the list whether the first conversation is still following its tree, even when only that changed", () => {
    expect(manager.isFirstConversationPending()).toBe(false);

    push({
      type: "chats_updated",
      chats: [chat("agent-1")],
      main_chat_id: "agent-1",
      is_first_conversation_pending: true,
    });
    expect(manager.isFirstConversationPending()).toBe(true);

    push({
      type: "chats_updated",
      chats: [chat("agent-1")],
      main_chat_id: "agent-1",
      is_first_conversation_pending: false,
    });
    expect(manager.isFirstConversationPending()).toBe(false);
  });

  it("reads a list that does not say as no first conversation following its tree", () => {
    push({
      type: "chats_updated",
      chats: [chat("agent-1")],
      main_chat_id: "agent-1",
      is_first_conversation_pending: true,
    });
    push({ type: "chats_updated", chats: [chat("agent-1")], main_chat_id: "agent-1" });

    expect(manager.isFirstConversationPending()).toBe(false);
  });

  it("takes from the list whether the first conversation ended asking for the tour, even when only that changed", () => {
    const ended = { type: "chats_updated", chats: [chat("agent-1")], main_chat_id: "agent-1" } as const;
    push({ ...ended, is_first_conversation_pending: false });
    expect(manager.isTourAskedByFirstConversation()).toBe(false);

    push({ ...ended, is_first_conversation_pending: false, is_tour_asked_by_first_conversation: true });
    expect(manager.isTourAskedByFirstConversation()).toBe(true);

    push(ended);
    expect(manager.isTourAskedByFirstConversation()).toBe(false);
  });

  it("resolves at once for a chat the app already lists", async () => {
    push({ type: "chats_updated", chats: [chat("agent-1")] });
    await expect(manager.whenChatRegistered("agent-1")).resolves.toBeUndefined();
  });

  it("resolves at once for a chat the app neither lists nor is creating, so the send reports the refusal", async () => {
    push({ type: "chats_updated", chats: [] });
    await expect(manager.whenChatRegistered("agent-gone")).resolves.toBeUndefined();
  });

  it("marks a failed create on its record and rejects a held send with the reason", async () => {
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    const registered = manager.whenChatRegistered("agent-1");

    push({
      type: "provisional_chat_completed",
      chat_id: "agent-1",
      success: false,
      error: "mngr create exited with code 3",
    });

    await expect(registered).rejects.toThrow("mngr create exited with code 3");
    expect(manager.getProvisionalChat("agent-1")).toMatchObject({
      phase: "failed",
      error: "mngr create exited with code 3",
    });
  });

  it("rejects a send at once for a chat whose create already failed", async () => {
    push({ type: "provisional_chat_created", ...proto("agent-1", "failed", "mngr create exited with code 3") });

    await expect(manager.whenChatRegistered("agent-1")).rejects.toThrow("mngr create exited with code 3");
  });

  it("keeps a held send waiting after a successful completion until the chat list names the chat", async () => {
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    const registered = manager.whenChatRegistered("agent-1");

    push({ type: "provisional_chat_completed", chat_id: "agent-1", success: true, error: null });

    // The record is gone, but the send has nothing to reach until the list carries the agent.
    expect(manager.getProvisionalChat("agent-1")).toBeUndefined();
    expect(await settledState(registered)).toBe("pending");
    push({ type: "chats_updated", chats: [chat("agent-1")] });
    await expect(registered).resolves.toBeUndefined();
  });

  it("lets the chat list win over a record replayed after the chat registered", async () => {
    push({ type: "chats_updated", chats: [chat("agent-1")] });
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });

    // A late record does not unlist the chat, and a send reaches it at once: the record is
    // what the page's provisionalRecord discards while the list names the chat.
    expect(manager.getChatById("agent-1")?.chat_id).toBe("agent-1");
    await expect(manager.whenChatRegistered("agent-1")).resolves.toBeUndefined();
  });

  it("drops a discarded chat and rejects a held send as one no agent is behind", async () => {
    const discarded: DiscardedChat[] = [];
    manager.addProvisionalChatDiscardedListener((record) => discarded.push(record));
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    const registered = manager.whenChatRegistered("agent-1");

    const heldSends = [{ message_id: "m-1", text: "hello" }];
    push({
      type: "provisional_chat_completed",
      chat_id: "agent-1",
      success: false,
      error: null,
      held_sends: heldSends,
    });

    // The composer hears what the chat app dropped with it, to put back.
    expect(discarded).toEqual([{ chat_id: "agent-1", held_sends: heldSends }]);

    // The composer offers neither Retry nor Restart for it: there is no agent to send to or restart.
    await expect(registered).rejects.toBeInstanceOf(manager.ChatNotStartedError);
    await expect(registered).rejects.toThrow("closed before it started");
    expect(manager.getProvisionalChat("agent-1")).toBeUndefined();
  });

  it("tells the composer the messages the chat app dropped with a discarded chat, even ones its record never showed", () => {
    const discarded: DiscardedChat[] = [];
    manager.addProvisionalChatDiscardedListener((record) => discarded.push(record));
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });

    // The hold's own push had not reached this page yet when the chat was deleted.
    push({
      type: "provisional_chat_completed",
      chat_id: "agent-1",
      success: false,
      error: null,
      held_sends: [{ message_id: "m-1", text: "hello" }],
    });

    expect(discarded.map((record) => [record.chat_id, record.held_sends.map((held) => held.message_id)])).toEqual([
      ["agent-1", ["m-1"]],
    ]);
  });

  it("hears a discard it missed while the socket was down from the replay, with what the chat app held", async () => {
    const discarded: DiscardedChat[] = [];
    manager.addProvisionalChatDiscardedListener((record) => discarded.push(record));
    push({ type: "chats_updated", chats: [] });
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });

    // The chat was given a message and deleted while this page was disconnected: the replay says so.
    open();
    push({
      type: "provisional_chat_completed",
      chat_id: "agent-1",
      success: false,
      error: null,
      held_sends: [{ message_id: "m-1", text: "hello" }],
    });
    push({ type: "chats_updated", chats: [] });

    expect(discarded.map((record) => [record.chat_id, record.held_sends.map((held) => held.message_id)])).toEqual([
      ["agent-1", ["m-1"]],
    ]);
    expect(manager.getProvisionalChat("agent-1")).toBeUndefined();
  });

  it("drops a record a reconnect's replay does not carry and releases the send held for it", async () => {
    const discarded: string[] = [];
    manager.addProvisionalChatDiscardedListener((record) => discarded.push(record.chat_id));
    push({ type: "chats_updated", chats: [] });
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    push({ type: "provisional_chat_created", ...proto("agent-2", "creating") });
    const registered = manager.whenChatRegistered("agent-1");

    // The chat app restarted while agent-1's create ran: the new process replays only the
    // record it holds, then a chat list identical to the last one.
    open();
    push({ type: "provisional_chat_created", ...proto("agent-2", "creating") });
    // Nothing is dropped until the list says the replay is over.
    expect(manager.getProvisionalChat("agent-1")?.phase).toBe("creating");
    expect(await settledState(registered)).toBe("pending");
    push({ type: "chats_updated", chats: [] });

    expect(manager.getProvisionalChat("agent-1")).toBeUndefined();
    expect(manager.getProvisionalChat("agent-2")?.phase).toBe("creating");
    await expect(registered).resolves.toBeUndefined();
    // Its discard was missed while the socket was down, so the composer hears it now.
    expect(discarded).toEqual(["agent-1"]);
  });

  it("keeps a record a reconnect's replay carries, and the send held for it", async () => {
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    const registered = manager.whenChatRegistered("agent-1");

    open();
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    push({ type: "chats_updated", chats: [] });

    expect(manager.getProvisionalChat("agent-1")?.phase).toBe("creating");
    expect(await settledState(registered)).toBe("pending");
    push({ type: "chats_updated", chats: [chat("agent-1")] });
    await expect(registered).resolves.toBeUndefined();
  });

  it("rejects a held send when a reconnect replays the chat as failed", async () => {
    push({ type: "provisional_chat_created", ...proto("agent-1", "creating") });
    const registered = manager.whenChatRegistered("agent-1");

    push({ type: "provisional_chat_created", ...proto("agent-1", "failed", "the real reason") });

    await expect(registered).rejects.toThrow("the real reason");
    expect(manager.getProvisionalChat("agent-1")?.phase).toBe("failed");
  });
});

describe("the account list over the socket", () => {
  let manager: ChatsModule;

  beforeEach(async () => {
    vi.resetModules();
    vi.stubGlobal("WebSocket", FakeSocket);
    providers.loadAccounts.mockClear();
    manager = await import("./Chats");
    manager.initChats();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    FakeSocket.latest = null;
  });

  it("reads the account list again when the app says it changed", () => {
    open();
    expect(providers.loadAccounts).not.toHaveBeenCalled();

    push({ type: "accounts_updated" });

    expect(providers.loadAccounts).toHaveBeenCalledOnce();
  });

  it("reads the account list again on a reconnect, since a change while it was down reached no one", () => {
    open();
    open();

    expect(providers.loadAccounts).toHaveBeenCalledOnce();
  });

  it("tells the mentions listeners of a reconnect as of a push, since a push while it was down reached no one", () => {
    const listener = vi.fn();
    manager.addMentionsUpdatedListener(listener);
    open();
    expect(listener).not.toHaveBeenCalled();

    push({ type: "mentions_updated" });
    open();

    expect(listener).toHaveBeenCalledTimes(2);
  });
});

describe("the settings over the socket", () => {
  let manager: ChatsModule;

  beforeEach(async () => {
    vi.resetModules();
    vi.stubGlobal("WebSocket", FakeSocket);
    chatSettings.rereadChatSettings.mockClear();
    manager = await import("./Chats");
    manager.initChats();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    FakeSocket.latest = null;
  });

  it("reads the settings again when the app says they changed", () => {
    open();
    expect(chatSettings.rereadChatSettings).not.toHaveBeenCalled();

    push({ type: "settings_updated" });

    expect(chatSettings.rereadChatSettings).toHaveBeenCalledOnce();
  });

  it("tells its listeners which chat's stored suggestions changed, until they stop listening", () => {
    const listener = vi.fn();
    manager.addSuggestionsUpdatedListener(listener);
    open();
    expect(listener).not.toHaveBeenCalled();

    push({ type: "suggestions_updated", chat_id: "agent-suggested" });
    expect(listener).toHaveBeenCalledExactlyOnceWith("agent-suggested");

    manager.removeSuggestionsUpdatedListener(listener);
    push({ type: "suggestions_updated", chat_id: "agent-suggested" });
    expect(listener).toHaveBeenCalledOnce();
  });

  it("reads the settings again on a reconnect, since a change while it was down reached no one", () => {
    open();
    open();

    expect(chatSettings.rereadChatSettings).toHaveBeenCalledOnce();
  });
});

describe("the memory changes over the socket", () => {
  beforeEach(async () => {
    vi.resetModules();
    vi.stubGlobal("WebSocket", FakeSocket);
    memoryChanges.rereadMemoryChanges.mockClear();
    (await import("./Chats")).initChats();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    FakeSocket.latest = null;
  });

  it("reads the memory changes of the chats the page shows again when the app says the memory changed", () => {
    open();
    expect(memoryChanges.rereadMemoryChanges).not.toHaveBeenCalled();

    push({ type: "memory_changes_updated" });

    expect(memoryChanges.rereadMemoryChanges).toHaveBeenCalledOnce();
  });

  it("reads the memory changes again on a reconnect, since a change while it was down reached no one", () => {
    open();
    open();

    expect(memoryChanges.rereadMemoryChanges).toHaveBeenCalledOnce();
  });
});

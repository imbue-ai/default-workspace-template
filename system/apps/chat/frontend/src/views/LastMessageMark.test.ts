// @vitest-environment jsdom
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../models/Chats", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Chats")>()),
  getChatById: (id: string) => chats.get(id),
}));

import type { ChatSnapshot } from "../models/Chats";
import { chatSnapshotFixture, handoffStateFixture } from "../models/chatSnapshotFixture";
import { endWelcome, holdWelcome, playWelcome, resetFirstRunWelcomeForTests } from "../models/FirstRunWelcome";
import { addOutgoing, clearOutgoing, getOutgoingMessages } from "../models/OutgoingMessages";
import type { AssistantMessageEvent, UserMessageEvent } from "../models/Response";
import { welcomeCueAtMs } from "../models/welcomeTimelineFixture";
import { LastMessageMark, lastMessageAtMs } from "./LastMessageMark";

const CHAT_ID = "agent-1";
const NOW = Date.parse("2026-10-27T12:00:00Z");
const chats = new Map<string, ChatSnapshot>();

function userMessage(timestamp: string, display: Partial<UserMessageEvent> = {}): UserMessageEvent {
  return {
    type: "user_message",
    event_id: `u-${timestamp}`,
    timestamp,
    source: "test",
    role: "user",
    content: "hi",
    ...display,
  };
}

function reply(timestamp: string, overrides: Partial<AssistantMessageEvent> = {}): AssistantMessageEvent {
  return {
    type: "assistant_message",
    event_id: `a-${timestamp}`,
    timestamp,
    source: "test",
    model: "test-model",
    text: "done",
    tool_calls: [],
    stop_reason: "end_turn",
    usage: null,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
    api_error_message: null,
    ...overrides,
  };
}

function setChat(overrides: Parameters<typeof chatSnapshotFixture>[1] = {}): void {
  chats.set(CHAT_ID, chatSnapshotFixture(CHAT_ID, overrides));
}

describe("the last-message line under the latest message", () => {
  beforeEach(() => {
    vi.spyOn(m, "redraw").mockImplementation(() => undefined);
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    setChat();
  });

  afterEach(() => {
    resetFirstRunWelcomeForTests();
    vi.useRealTimers();
    vi.restoreAllMocks();
    clearOutgoing(
      CHAT_ID,
      getOutgoingMessages(CHAT_ID).map((outgoing) => outgoing.id),
    );
    chats.clear();
  });

  it("dates the latest message from either side, by the transcript's own time", () => {
    const events = [userMessage("2026-10-24T09:00:00Z"), reply("2026-10-24T10:00:00Z")];
    expect(lastMessageAtMs(CHAT_ID, events)).toBe(Date.parse("2026-10-24T10:00:00Z"));
  });

  it("does not count a user message that is no turn of the conversation, such as an idle compaction", () => {
    const chip = userMessage("2026-10-27T11:58:00Z", { display: "chip", display_label: "Background task" });
    const compaction = userMessage("2026-10-27T11:59:00Z", { display: "status", compaction_cause: "idle" });
    const events = [reply("2026-10-24T10:00:00Z"), chip, compaction];
    expect(lastMessageAtMs(CHAT_ID, events)).toBe(Date.parse("2026-10-24T10:00:00Z"));
  });

  it("counts a command the person ran in bash mode as their message", () => {
    const command = userMessage("2026-10-26T09:00:00Z", { display: "person_chip", display_label: "!ls" });
    expect(lastMessageAtMs(CHAT_ID, [reply("2026-10-24T10:00:00Z"), command])).toBe(
      Date.parse("2026-10-26T09:00:00Z"),
    );
  });

  it("does not count a provider failure's notice as a message", () => {
    const events = [
      reply("2026-10-24T10:00:00Z"),
      reply("2026-10-27T11:58:00Z", { is_api_error: true }),
      reply("2026-10-27T11:59:00Z", { is_auth_error: true }),
    ];
    expect(lastMessageAtMs(CHAT_ID, events)).toBe(Date.parse("2026-10-24T10:00:00Z"));
  });

  it("shows in every state but a working turn, a switch and a message on its way", () => {
    const events = [reply("2026-10-24T10:00:00Z")];
    for (const status of ["idle", "attention", "background", "stopped"]) {
      setChat({ status });
      expect(lastMessageAtMs(CHAT_ID, events), status).not.toBeNull();
    }
    setChat({ status: "working" });
    expect(lastMessageAtMs(CHAT_ID, events)).toBeNull();
    setChat({ handoff: handoffStateFixture() });
    expect(lastMessageAtMs(CHAT_ID, events)).toBeNull();
    setChat({
      active_agent: { queued_messages: [{ queued_id: "q1", content: "next", timestamp: "2026-10-27T11:59:00Z" }] },
    });
    expect(lastMessageAtMs(CHAT_ID, events)).toBeNull();
    setChat();
    addOutgoing(CHAT_ID, "again");
    expect(lastMessageAtMs(CHAT_ID, events)).toBeNull();
  });

  it("hides while the first-run welcome comes in, until it is over", () => {
    const welcome = [reply("2026-10-27T11:59:00Z")];
    holdWelcome(CHAT_ID);
    expect(lastMessageAtMs(CHAT_ID, welcome)).toBeNull();

    playWelcome(
      CHAT_ID,
      welcome.map((event) => event.event_id),
    );
    vi.advanceTimersByTime(welcomeCueAtMs(welcome.length, "end") - 1);
    expect(lastMessageAtMs(CHAT_ID, welcome)).toBeNull();
    vi.advanceTimersByTime(1);
    expect(lastMessageAtMs(CHAT_ID, welcome)).toBe(Date.parse("2026-10-27T11:59:00Z"));
  });

  it("shows under a welcome that ended before it came in", () => {
    holdWelcome(CHAT_ID);
    endWelcome(CHAT_ID);
    expect(lastMessageAtMs(CHAT_ID, [reply("2026-10-27T11:59:00Z")])).toBe(Date.parse("2026-10-27T11:59:00Z"));
  });

  it("shows nothing for a transcript with no message", () => {
    expect(lastMessageAtMs(CHAT_ID, [])).toBeNull();
  });

  it("reads as a sentence, with the exact time as its tooltip", () => {
    const root = document.createElement("div");
    document.body.appendChild(root);
    const events = [userMessage("2026-10-24T09:00:00Z"), reply("2026-10-24T10:00:00Z")];
    m.mount(root, { view: () => m(LastMessageMark, { chatId: CHAT_ID, events }) });
    try {
      expect(root.querySelector(".last-message-mark")?.textContent).toBe("Last message 3 days ago");
      expect(root.querySelector(".last-message-mark__age")?.getAttribute("title")).toMatch(/^Last message .*2026/);
    } finally {
      m.mount(root, null);
      root.remove();
    }
  });

  it("leads with a clock glyph set like a tool chip's", () => {
    const root = document.createElement("div");
    document.body.appendChild(root);
    const events = [userMessage("2026-10-24T09:00:00Z"), reply("2026-10-24T10:00:00Z")];
    m.mount(root, { view: () => m(LastMessageMark, { chatId: CHAT_ID, events }) });
    try {
      const mark = root.querySelector(".last-message-mark");
      const glyph = mark?.firstElementChild;
      expect(glyph?.tagName.toLowerCase()).toBe("svg");
      expect(glyph?.classList.contains("last-message-mark__icon")).toBe(true);
      expect(glyph?.getAttribute("width")).toBe("16");
      expect(glyph?.getAttribute("stroke-width")).toBe("1.75");
      expect(glyph?.innerHTML).toContain('<circle cx="12" cy="12" r="10"');
      expect(mark?.classList.contains("type-caption")).toBe(true);
      expect(mark?.classList.contains("type-literal")).toBe(false);
    } finally {
      m.mount(root, null);
      root.remove();
    }
  });
});

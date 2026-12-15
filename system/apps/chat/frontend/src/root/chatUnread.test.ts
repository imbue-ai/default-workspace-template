// @vitest-environment jsdom
/**
 * The chat root's unread marks: a chat that finished a turn the person did not touch while it was
 * on screen wears one until they touch it, being on screen alone never takes it off, a turn that
 * ends to wait on a background task is not finished, a new turn, a new wait or leaving the list
 * clears it, and the marks live in storage so every root of this browser agrees.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const STORAGE_KEY = "chat-root-unread";

type ChatUnread = typeof import("./chatUnread");

// The storage listeners each loaded copy adds, removed after the test so an earlier copy never answers a later write.
const storageListeners: EventListenerOrEventListenerObject[] = [];

/** A fresh copy of the module per test: the marks and the last statuses are module-level. */
async function loadChatUnread(): Promise<ChatUnread> {
  vi.resetModules();
  const chatUnread = await import("./chatUnread");
  const addEventListener = vi.spyOn(window, "addEventListener");
  chatUnread.initChatUnread();
  for (const [type, listener] of addEventListener.mock.calls) {
    if (type === "storage" && listener !== null) storageListeners.push(listener);
  }
  addEventListener.mockRestore();
  return chatUnread;
}

function statuses(entries: Record<string, string>): Map<string, string> {
  return new Map(Object.entries(entries));
}

beforeEach(() => {
  window.localStorage.clear();
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-14T21:00:00-08:00"));
});

afterEach(() => {
  vi.useRealTimers();
  for (const listener of storageListeners.splice(0)) window.removeEventListener("storage", listener);
});

describe("noteStatuses", () => {
  it("marks a chat whose turn finished while the root showed another chat, until the person touches it", async () => {
    const { noteStatuses, isUnread, noteTouched } = await loadChatUnread();

    noteStatuses(statuses({ "agent-a": "working", "agent-b": "idle" }), "agent-b");
    expect(isUnread("agent-a")).toBe(false);

    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "idle" }), "agent-b");
    expect(isUnread("agent-a")).toBe(true);
    expect(isUnread("agent-b")).toBe(false);

    expect(noteTouched("agent-a")).toBe(true);
    expect(isUnread("agent-a")).toBe(false);
    expect(noteTouched("agent-a")).toBe(false);
  });

  it("marks a chat that finished on screen with nobody touching it, and showing it again leaves the mark", async () => {
    // A show put the chat on screen with nobody at it; the root still hears the turn start and end.
    const { noteStatuses, isUnread, noteTouched } = await loadChatUnread();
    noteTouched("agent-a");
    vi.advanceTimersByTime(24 * 60 * 60 * 1000);

    noteStatuses(statuses({ "agent-a": "working" }), "agent-a");
    vi.advanceTimersByTime(50 * 60 * 1000);
    noteStatuses(statuses({ "agent-a": "idle" }), "agent-a");
    expect(isUnread("agent-a")).toBe(true);

    // Still on screen later, the chat keeps its mark until the person's click.
    noteStatuses(statuses({ "agent-a": "idle" }), "agent-a");
    expect(isUnread("agent-a")).toBe(true);
    noteTouched("agent-a");
    expect(isUnread("agent-a")).toBe(false);
  });

  it("leaves unmarked a turn the person started or touched on screen and was still on when it finished", async () => {
    const { noteStatuses, isUnread, noteTouched } = await loadChatUnread();

    // The send that starts the turn lands a moment before the list says the chat is working.
    noteTouched("agent-a");
    vi.advanceTimersByTime(5_000);
    noteStatuses(statuses({ "agent-a": "working" }), "agent-a");
    vi.advanceTimersByTime(10 * 60 * 1000);
    noteStatuses(statuses({ "agent-a": "idle" }), "agent-a");
    expect(isUnread("agent-a")).toBe(false);

    // A touch partway through a turn counts for it too.
    noteStatuses(statuses({ "agent-a": "working" }), "agent-a");
    vi.advanceTimersByTime(60_000);
    noteTouched("agent-a");
    vi.advanceTimersByTime(60_000);
    noteStatuses(statuses({ "agent-a": "idle" }), "agent-a");
    expect(isUnread("agent-a")).toBe(false);
  });

  it("marks a turn whose only touch came long before it started, or that finished after the root moved on", async () => {
    const { noteStatuses, isUnread, noteTouched, SEND_GRACE_MS } = await loadChatUnread();

    noteTouched("agent-a");
    vi.advanceTimersByTime(SEND_GRACE_MS + 1);
    noteStatuses(statuses({ "agent-a": "working", "agent-b": "idle" }), "agent-a");
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "idle" }), "agent-a");
    expect(isUnread("agent-a")).toBe(true);

    noteTouched("agent-b");
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "working" }), "agent-b");
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "idle" }), "agent-a");
    expect(isUnread("agent-b")).toBe(true);
  });

  it("marks nothing without a working turn before", async () => {
    const { noteStatuses, isUnread } = await loadChatUnread();

    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "attention" }), null);
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "attention" }), "agent-a");
    expect(isUnread("agent-a")).toBe(false);
    expect(isUnread("agent-b")).toBe(false);
  });

  it("drops the mark when the chat works again or leaves the list", async () => {
    const { noteStatuses, isUnread } = await loadChatUnread();
    noteStatuses(statuses({ "agent-a": "working", "agent-b": "working" }), null);
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "idle" }), null);
    expect([isUnread("agent-a"), isUnread("agent-b")]).toEqual([true, true]);

    noteStatuses(statuses({ "agent-a": "working" }), null);

    expect(isUnread("agent-a")).toBe(false);
    expect(isUnread("agent-b")).toBe(false);
  });

  it("marks a chat only once the wait on its background tasks ends, not when its turn ends to wait", async () => {
    const { noteStatuses, isUnread } = await loadChatUnread();

    noteStatuses(statuses({ "agent-a": "working" }), null);
    noteStatuses(statuses({ "agent-a": "background" }), null);
    expect(isUnread("agent-a")).toBe(false);

    // The report's turn runs, and ends with nothing left pending.
    noteStatuses(statuses({ "agent-a": "working" }), null);
    noteStatuses(statuses({ "agent-a": "background" }), null);
    expect(isUnread("agent-a")).toBe(false);
    noteStatuses(statuses({ "agent-a": "idle" }), null);
    expect(isUnread("agent-a")).toBe(true);
  });

  it("drops the mark when a chat starts waiting on a background task again", async () => {
    const { noteStatuses, isUnread } = await loadChatUnread();
    noteStatuses(statuses({ "agent-a": "working" }), null);
    noteStatuses(statuses({ "agent-a": "idle" }), null);
    expect(isUnread("agent-a")).toBe(true);

    noteStatuses(statuses({ "agent-a": "background" }), null);

    expect(isUnread("agent-a")).toBe(false);
  });

  it("keeps the marks in storage, so a reload reads them back and another root's write is followed", async () => {
    const { noteStatuses } = await loadChatUnread();
    noteStatuses(statuses({ "agent-a": "working" }), null);
    noteStatuses(statuses({ "agent-a": "idle" }), null);
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual(["agent-a"]);

    const reloaded = await loadChatUnread();
    expect(reloaded.isUnread("agent-a")).toBe(true);

    window.localStorage.setItem(STORAGE_KEY, JSON.stringify([]));
    window.dispatchEvent(new StorageEvent("storage", { key: STORAGE_KEY }));
    expect(reloaded.isUnread("agent-a")).toBe(false);
  });

  it("takes off the mark a root not showing the chat puts on a turn this root saw the person there for", async () => {
    const { noteStatuses, isUnread, noteTouched } = await loadChatUnread();
    const markedByAnotherRoot = (chatIds: string[]): void => {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(chatIds));
      window.dispatchEvent(new StorageEvent("storage", { key: STORAGE_KEY }));
    };
    const stored = (): unknown => JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null");

    // The other root's mark lands after this root heard the turn end.
    noteTouched("agent-a");
    noteStatuses(statuses({ "agent-a": "working", "agent-b": "working" }), "agent-a");
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "working" }), "agent-a");
    markedByAnotherRoot(["agent-a"]);
    expect(isUnread("agent-a")).toBe(false);
    expect(stored()).toEqual([]);

    // And before it: this root's own push takes it off.
    noteStatuses(statuses({ "agent-a": "working", "agent-b": "working" }), "agent-a");
    markedByAnotherRoot(["agent-a"]);
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "working" }), "agent-a");
    expect(isUnread("agent-a")).toBe(false);
    expect(stored()).toEqual([]);

    // A turn this root did not see the person there for keeps the other root's mark.
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "idle" }), "agent-a");
    markedByAnotherRoot(["agent-b"]);
    expect(isUnread("agent-b")).toBe(true);

    // A later turn of the seen chat that ends unseen is marked as ever.
    vi.advanceTimersByTime(24 * 60 * 60 * 1000);
    noteStatuses(statuses({ "agent-a": "working", "agent-b": "idle" }), "agent-a");
    noteStatuses(statuses({ "agent-a": "idle", "agent-b": "idle" }), "agent-a");
    markedByAnotherRoot(["agent-a", "agent-b"]);
    expect([isUnread("agent-a"), isUnread("agent-b")]).toEqual([true, true]);
  });
});

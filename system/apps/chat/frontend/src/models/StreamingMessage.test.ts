import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Capture mithril's request/redraw via hoisted mocks so the test can control
// when the snapshot fetch resolves without fighting mithril's overloaded types.
const { mockRequest, mockRedraw } = vi.hoisted(() => ({
  mockRequest: vi.fn(),
  mockRedraw: vi.fn(),
}));
vi.mock("mithril", () => ({
  default: { request: mockRequest, redraw: mockRedraw },
}));

import { catchUpLiveTail, loadSnapshotWithStream } from "./StreamingMessage";
import {
  getConversationLoadState,
  getEventsForChat,
  getFirstOffset,
  getLastEventId,
  isHistoryMissing,
  type TranscriptEvent,
} from "./Response";
import { shownReplyDraft } from "./ReplyDrafts";

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  onmessage: ((event: { data: string }) => void) | null = null;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  close(): void {
    this.closed = true;
  }
}

function makeEvent(id: string, content: string): TranscriptEvent {
  return {
    timestamp: "2026-01-01T00:00:00Z",
    type: "user_message",
    event_id: id,
    source: "test",
    message_uuid: id,
    role: "user",
    content,
  };
}

let agentCounter = 0;

beforeEach(() => {
  FakeEventSource.instances = [];
  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
  globalThis.document = { querySelector: () => null } as unknown as Document;
  mockRequest.mockReset();
  mockRedraw.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("loadSnapshotWithStream", () => {
  it("does not drop an SSE delta that races the initial snapshot fetch", async () => {
    const chatId = `agent-${agentCounter++}`;
    const snapshotEvent = makeEvent("snap-1", "from snapshot");
    const delta = makeEvent("delta-1", "live delta during fetch");

    // Leave the snapshot fetch pending so we can interleave a live delta.
    const snapshotRequest = deferred<{ events: TranscriptEvent[] }>();
    mockRequest.mockReturnValue(snapshotRequest.promise);

    const loadPromise = loadSnapshotWithStream(chatId);

    // The stream is open and the snapshot is still in flight: a live event
    // arrives now. Without buffering, the snapshot replace below would drop it.
    const eventSource = FakeEventSource.instances[FakeEventSource.instances.length - 1];
    expect(eventSource).toBeDefined();
    eventSource?.onmessage?.({ data: JSON.stringify(delta) });

    snapshotRequest.resolve({ events: [snapshotEvent] });
    await loadPromise;

    const ids = getEventsForChat(chatId).map((event) => event.event_id);
    expect(ids).toContain("snap-1");
    expect(ids).toContain("delta-1");
  });
});

describe("snapshot retry after reconnect", () => {
  it("keeps retrying a failed snapshot refetch until it succeeds", async () => {
    // A single failed snapshot used to be terminal: the stream kept appending
    // deltas onto the pre-outage window, so events emitted during the outage
    // were silently missing forever (transcript desynchronized from the TUI).
    vi.useFakeTimers();
    try {
      const chatId = `agent-${agentCounter++}`;
      mockRequest.mockResolvedValueOnce({ events: [makeEvent("initial", "before outage")] });
      await loadSnapshotWithStream(chatId);

      // The stream dies; the error-path reconnect fires after its backoff, and
      // its snapshot refetch fails (the backend is still unreachable).
      mockRequest.mockRejectedValueOnce(new Error("503 through reconnecting tunnel"));
      const deadSource = FakeEventSource.instances[FakeEventSource.instances.length - 1];
      deadSource?.onerror?.();
      await vi.advanceTimersByTimeAsync(2000);

      // The retry must refetch on its own (no further stream error to prompt
      // it) and land the authoritative window including the outage events.
      mockRequest.mockResolvedValueOnce({
        events: [makeEvent("initial", "before outage"), makeEvent("missed", "emitted during outage")],
      });
      await vi.advanceTimersByTimeAsync(6000);

      const ids = getEventsForChat(chatId).map((event) => event.event_id);
      expect(ids).toContain("missed");
    } finally {
      vi.useRealTimers();
    }
  });

  it("clears the recorded load error once the retry lands", async () => {
    // The panel renders that error, and this loop is the only thing still
    // trying: a chat whose first load 503'd through a reconnecting tunnel used
    // to sit on the error screen with a fully re-synced transcript behind it,
    // recoverable only by reloading the page.
    vi.useFakeTimers();
    try {
      const chatId = `agent-${agentCounter++}`;
      mockRequest.mockRejectedValueOnce(Object.assign(new Error(String(null)), { code: 503, response: null }));
      await expect(loadSnapshotWithStream(chatId)).rejects.toThrow();
      expect(getConversationLoadState(chatId).error?.cause).toBe("not_answered");

      mockRequest.mockResolvedValueOnce({ events: [makeEvent("after-recovery", "backend answered")] });
      const deadSource = FakeEventSource.instances[FakeEventSource.instances.length - 1];
      deadSource?.onerror?.();
      await vi.advanceTimersByTimeAsync(6000);

      expect(getConversationLoadState(chatId)).toEqual({ phase: "idle", error: null });
      expect(getEventsForChat(chatId).map((event) => event.event_id)).toContain("after-recovery");
    } finally {
      vi.useRealTimers();
    }
  });
});

/** The route's answer holding events ``first`` to ``last`` of a transcript ``total`` long, event n being ``e<n>``. */
function pageOf(
  first: number,
  last: number,
  total: number,
): { events: TranscriptEvent[]; offset: number; total: number } {
  const events = Array.from({ length: last - first + 1 }, (_, i) => makeEvent(`e${first + i}`, `event ${first + i}`));
  return { events, offset: first, total };
}

function numberedIds(first: number, last: number): string[] {
  return pageOf(first, last, last + 1).events.map((event) => event.event_id);
}

/** A chat whose page holds events 0 to 99, its stream having just died; the snapshot of its reconnect is ``snapshot``. */
async function reconnectedChatHoldingAHundred(...answers: object[]): Promise<string> {
  const chatId = `agent-${agentCounter++}`;
  mockRequest.mockResolvedValueOnce(pageOf(0, 99, 100));
  await loadSnapshotWithStream(chatId);
  for (const answer of answers) mockRequest.mockResolvedValueOnce(answer);
  latestSource().onerror?.();
  await vi.advanceTimersByTimeAsync(2000);
  return chatId;
}

describe("the window a reconnect leaves", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps the older events a reader may be on, and takes the snapshot's version of the newest", async () => {
    const snapshot = pageOf(55, 104, 105);
    snapshot.events[0] = makeEvent("e55", "updated while the page was away");
    const chatId = await reconnectedChatHoldingAHundred(snapshot);

    expect(eventIdsOf(chatId)).toEqual(numberedIds(0, 104));
    expect(getFirstOffset(chatId)).toBe(0);
    expect(getEventsForChat(chatId)[55]).toMatchObject({ content: "updated while the page was away" });
  });

  it("reads what landed between the window and the snapshot when more did than the snapshot carries", async () => {
    const chatId = await reconnectedChatHoldingAHundred(pageOf(250, 299, 300), pageOf(50, 299, 300));

    expect(mockRequest).toHaveBeenLastCalledWith(
      expect.objectContaining({ params: expect.objectContaining({ offset: "50" }) }),
    );
    expect(eventIdsOf(chatId)).toEqual(numberedIds(0, 299));
  });

  it("takes the snapshot alone when the transcript is no longer the one the page holds", async () => {
    const rewritten = { events: [makeEvent("other-1", "a different transcript")], offset: 60, total: 61 };
    const chatId = await reconnectedChatHoldingAHundred(rewritten, rewritten);

    expect(eventIdsOf(chatId)).toEqual(["other-1"]);
    expect(getFirstOffset(chatId)).toBe(60);
  });

  it("takes the snapshot alone when another transcript's begins just where the window ends", async () => {
    const other = { events: [makeEvent("other-1", "a different transcript")], offset: 100, total: 101 };
    const chatId = await reconnectedChatHoldingAHundred(other, other);

    expect(eventIdsOf(chatId)).toEqual(["other-1"]);
    expect(getFirstOffset(chatId)).toBe(100);
  });

  it("fills a gap the stream delivered past while a failed snapshot waited to be read again", async () => {
    const chatId = `agent-${agentCounter++}`;
    mockRequest.mockResolvedValueOnce(pageOf(0, 99, 100));
    await loadSnapshotWithStream(chatId);
    mockRequest.mockRejectedValueOnce(new Error("the network is not back yet"));
    latestSource().onerror?.();
    await vi.advanceTimersByTimeAsync(1300);
    for (const event of pageOf(149, 150, 151).events) latestSource().onmessage?.({ data: JSON.stringify(event) });
    mockRequest.mockResolvedValueOnce(pageOf(101, 150, 151));
    mockRequest.mockResolvedValueOnce(pageOf(52, 150, 151));
    await vi.advanceTimersByTimeAsync(3000);

    expect(eventIdsOf(chatId)).toEqual(numberedIds(0, 150));
    expect(getFirstOffset(chatId)).toBe(0);
  });

  it("takes the snapshot alone when an event is missing further up than it reaches", async () => {
    const chatId = `agent-${agentCounter++}`;
    const holed = pageOf(0, 99, 100);
    holed.events.splice(10, 1);
    mockRequest.mockResolvedValueOnce({ ...holed, total: 99 });
    await loadSnapshotWithStream(chatId);
    mockRequest.mockResolvedValueOnce(pageOf(50, 99, 100));
    mockRequest.mockResolvedValueOnce(pageOf(49, 99, 100));
    latestSource().onerror?.();
    await vi.advanceTimersByTimeAsync(2000);

    expect(eventIdsOf(chatId)).toEqual(numberedIds(50, 99));
    expect(getFirstOffset(chatId)).toBe(50);
  });
});

function latestSource(): FakeEventSource {
  const source = FakeEventSource.instances[FakeEventSource.instances.length - 1];
  if (source === undefined) {
    throw new Error("no stream was opened");
  }
  return source;
}

function eventIdsOf(chatId: string): string[] {
  return getEventsForChat(chatId).map((event) => event.event_id);
}

describe("reply drafts on the stream", () => {
  it("holds a draft beside the transcript, shown only while the event it follows is the last one held", async () => {
    const chatId = `agent-${agentCounter++}`;
    mockRequest.mockResolvedValueOnce({ events: [makeEvent("turn-1", "write me a poem")], offset: 0, total: 1 });
    await loadSnapshotWithStream(chatId);

    latestSource().onmessage?.({
      data: JSON.stringify({ type: "assistant_draft", agent_id: chatId, after_event_id: "turn-1", text: "Roses are" }),
    });

    expect(eventIdsOf(chatId)).toEqual(["turn-1"]);
    expect(shownReplyDraft(chatId, getLastEventId(chatId))?.text).toBe("Roses are");

    // The reply itself lands: the draft it replaces is no longer shown, before any frame clears it.
    latestSource().onmessage?.({ data: JSON.stringify(makeEvent("reply-1", "Roses are red")) });
    expect(shownReplyDraft(chatId, getLastEventId(chatId))).toBeNull();
  });

  it("drops the chat's draft when an empty one arrives", async () => {
    const chatId = `agent-${agentCounter++}`;
    mockRequest.mockResolvedValueOnce({ events: [makeEvent("turn-1", "hi")], offset: 0, total: 1 });
    await loadSnapshotWithStream(chatId);
    const frame = { type: "assistant_draft", agent_id: chatId, after_event_id: "turn-1" };

    latestSource().onmessage?.({ data: JSON.stringify({ ...frame, text: "Hel" }) });
    latestSource().onmessage?.({ data: JSON.stringify({ ...frame, text: "" }) });

    expect(shownReplyDraft(chatId, "turn-1")).toBeNull();
  });
});

describe("catchUpLiveTail", () => {
  it("appends the events after the last held one that the stream never delivered", async () => {
    const chatId = `agent-${agentCounter++}`;
    mockRequest.mockResolvedValueOnce({ events: [makeEvent("turn-1", "question")], offset: 0, total: 1 });
    await loadSnapshotWithStream(chatId);

    mockRequest.mockResolvedValueOnce({ events: [makeEvent("reply-1", "the lost reply")], offset: 1, total: 2 });
    await catchUpLiveTail(chatId);

    expect(eventIdsOf(chatId)).toEqual(["turn-1", "reply-1"]);
    expect(mockRequest).toHaveBeenLastCalledWith(
      expect.objectContaining({ params: expect.objectContaining({ after: "turn-1" }) }),
    );
  });

  it("reloads the transcript when the event the stream missed sits before ones it delivered", async () => {
    const chatId = `agent-${agentCounter++}`;
    mockRequest.mockResolvedValueOnce({ events: [makeEvent("turn-1", "question")], offset: 0, total: 1 });
    await loadSnapshotWithStream(chatId);
    // The reply never arrives on the stream; the next turn's message does.
    latestSource().onmessage?.({ data: JSON.stringify(makeEvent("turn-2", "hello?")) });

    // The route places the event after turn-2 at index 3: one more than the page holds.
    mockRequest.mockResolvedValueOnce({ events: [], offset: 3, total: 3 });
    mockRequest.mockResolvedValueOnce({
      events: [makeEvent("turn-1", "question"), makeEvent("reply-1", "the lost reply"), makeEvent("turn-2", "hello?")],
      offset: 0,
      total: 3,
    });
    await catchUpLiveTail(chatId);

    expect(eventIdsOf(chatId)).toEqual(["turn-1", "reply-1", "turn-2"]);
  });

  it("drops the deleted-history notice once a catch-up read says the history is back", async () => {
    // Restored messages can arrive on the stream with no snapshot read after them to say so.
    const chatId = `agent-${agentCounter++}`;
    mockRequest.mockResolvedValueOnce({
      events: [makeEvent("turn-1", "question")],
      offset: 0,
      total: 1,
      history_missing: true,
    });
    await loadSnapshotWithStream(chatId);
    expect(isHistoryMissing(chatId)).toBe(true);

    mockRequest.mockResolvedValueOnce({ events: [], offset: 1, total: 1, history_missing: false });
    await catchUpLiveTail(chatId);

    expect(isHistoryMissing(chatId)).toBe(false);
  });

  it("changes nothing when the page already holds the whole transcript", async () => {
    const chatId = `agent-${agentCounter++}`;
    mockRequest.mockResolvedValueOnce({ events: [makeEvent("turn-1", "question")], offset: 0, total: 1 });
    await loadSnapshotWithStream(chatId);

    mockRequest.mockResolvedValueOnce({ events: [], offset: 1, total: 1 });
    await catchUpLiveTail(chatId);

    expect(eventIdsOf(chatId)).toEqual(["turn-1"]);
    expect(mockRequest).toHaveBeenCalledTimes(2);
  });
});

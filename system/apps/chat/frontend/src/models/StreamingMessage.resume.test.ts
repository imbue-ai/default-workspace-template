// @vitest-environment jsdom
//
// A chat's stream when the page comes back into sight: a phone closes a page's connections while it is away.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { mockRequest } = vi.hoisted(() => ({ mockRequest: vi.fn() }));
vi.mock("mithril", () => ({ default: { redraw: vi.fn(), request: mockRequest } }));

import { FakeEventSource, setPageVisible } from "./eventSourceFixture";
import type { TranscriptEvent } from "./Response";
import { disconnectFromStream, loadSnapshotWithStream } from "./StreamingMessage";

const TURN: TranscriptEvent = {
  timestamp: "2026-01-01T00:00:00Z",
  type: "user_message",
  event_id: "turn-1",
  source: "test",
  message_uuid: "turn-1",
  role: "user",
  content: "turn-1",
};

let chatId = "";
let chatCount = 0;

describe("a chat's stream on the page's return", () => {
  beforeEach(async () => {
    vi.useFakeTimers();
    vi.stubGlobal("EventSource", FakeEventSource);
    FakeEventSource.instances = [];
    mockRequest.mockResolvedValue({ events: [TURN], offset: 0, total: 1 });
    chatId = `chat-${chatCount++}`;
    await loadSnapshotWithStream(chatId);
    FakeEventSource.latest().onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    setPageVisible(false);
  });

  afterEach(() => {
    disconnectFromStream(chatId);
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("reconnects at once when the phone reports the loss just after the return", async () => {
    setPageVisible(true);
    FakeEventSource.latest().onerror?.();
    await vi.advanceTimersByTimeAsync(0);

    expect(FakeEventSource.instances).toHaveLength(2);
  });

  it("does not wait out a reconnect that was scheduled while away", async () => {
    FakeEventSource.latest().onerror?.();
    await vi.advanceTimersByTimeAsync(100);
    expect(FakeEventSource.instances).toHaveLength(1);

    setPageVisible(true);
    expect(FakeEventSource.instances).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(5000);
    expect(FakeEventSource.instances).toHaveLength(2);
  });

  it("starts its retries over on the return, however many failed while away", async () => {
    for (let loss = 0; loss < 6; loss++) {
      FakeEventSource.latest().onerror?.();
      await vi.advanceTimersByTimeAsync(40_000);
    }
    FakeEventSource.latest().onerror?.();
    setPageVisible(true);
    const openedCount = FakeEventSource.instances.length;
    // The network is not back yet: the first try fails, and so does the one that follows at once.
    FakeEventSource.latest().onerror?.();
    await vi.advanceTimersByTimeAsync(0);
    FakeEventSource.latest().onerror?.();
    await vi.advanceTimersByTimeAsync(1500);

    expect(FakeEventSource.instances).toHaveLength(openedCount + 2);
  });

  it("replaces a stream that was silent through the sleep, though it still reads as open", async () => {
    vi.setSystemTime(Date.now() + 60_000);
    setPageVisible(true);
    await vi.advanceTimersByTimeAsync(0);

    expect(FakeEventSource.instances[0].isClosed).toBe(true);
    expect(FakeEventSource.instances).toHaveLength(2);
  });

  it("keeps a stream that held, and asks for what it may have missed", async () => {
    mockRequest.mockClear();
    setPageVisible(true);
    await vi.advanceTimersByTimeAsync(0);

    expect(FakeEventSource.instances).toHaveLength(1);
    expect(mockRequest).toHaveBeenCalledOnce();
    expect(mockRequest.mock.calls[0][0].params.after).toBe("turn-1");
  });
});

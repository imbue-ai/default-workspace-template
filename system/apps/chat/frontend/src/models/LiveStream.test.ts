import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FakeEventSource } from "./eventSourceFixture";
import { LiveStream, STREAM_OPEN_DEADLINE_MS, STREAM_SILENCE_DEADLINE_MS } from "./LiveStream";

const handlers = { onOpen: vi.fn(), onMessage: vi.fn(), onLost: vi.fn() };

describe("LiveStream", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("EventSource", FakeEventSource);
    FakeEventSource.instances = [];
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("gives up a stream that never opens", () => {
    const stream = new LiveStream("/stream", handlers);
    vi.advanceTimersByTime(STREAM_OPEN_DEADLINE_MS);

    expect(handlers.onLost).toHaveBeenCalledOnce();
    expect(FakeEventSource.latest().isClosed).toBe(true);
    expect(stream.isOpen).toBe(false);
  });

  it("keeps a stream that sends only keepalives, and gives it up once they stop", () => {
    const stream = new LiveStream("/stream", handlers);
    FakeEventSource.latest().onopen?.();
    for (let elapsed = 0; elapsed < 5 * STREAM_SILENCE_DEADLINE_MS; elapsed += 8000) {
      vi.advanceTimersByTime(8000);
      FakeEventSource.latest().fireNamed("keepalive");
    }
    expect(stream.isOpen).toBe(true);
    expect(handlers.onLost).not.toHaveBeenCalled();

    vi.advanceTimersByTime(STREAM_SILENCE_DEADLINE_MS);
    expect(handlers.onLost).toHaveBeenCalledOnce();
  });

  it("reports a stream the browser ended once", () => {
    new LiveStream("/stream", handlers);
    FakeEventSource.latest().onopen?.();
    FakeEventSource.latest().onerror?.();
    vi.advanceTimersByTime(10 * STREAM_SILENCE_DEADLINE_MS);

    expect(handlers.onLost).toHaveBeenCalledOnce();
  });

  it("says nothing of a stream its holder closed", () => {
    const stream = new LiveStream("/stream", handlers);
    FakeEventSource.latest().onopen?.();
    stream.close();
    FakeEventSource.latest().fireNamed("keepalive");
    vi.advanceTimersByTime(10 * STREAM_SILENCE_DEADLINE_MS);

    expect(handlers.onLost).not.toHaveBeenCalled();
  });
});

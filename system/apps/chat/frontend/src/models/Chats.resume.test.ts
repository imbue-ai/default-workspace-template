// @vitest-environment jsdom
//
// The chat list's socket when the page comes back into sight: a phone closes a page's connections while it is away.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("mithril", () => ({ default: { redraw: vi.fn(), request: vi.fn(() => Promise.resolve({})) } }));
vi.mock("@imbue/workspace-ui/src/base-path", () => ({
  apiUrl: (path: string) => path,
  wsUrl: (path: string) => `ws://test${path}`,
}));

import { initChats, isConnected } from "./Chats";
import { setPageVisible } from "./eventSourceFixture";

class FakeSocket {
  static instances: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number; reason: string; wasClean: boolean }) => void) | null = null;
  onerror: (() => void) | null = null;
  readonly sent: string[] = [];
  isClosed = false;

  constructor(readonly url: string) {
    FakeSocket.instances.push(this);
  }

  static latest(): FakeSocket {
    return FakeSocket.instances[FakeSocket.instances.length - 1];
  }

  send(message: string): void {
    this.sent.push(message);
  }

  close(): void {
    this.isClosed = true;
  }

  /** The connection ends, as the browser reports it. */
  lose(): void {
    this.onclose?.({ code: 1006, reason: "", wasClean: false });
  }
}

// One page for the whole file: its listener on the document outlives a test.
describe("the chat list's socket on the page's return", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("WebSocket", FakeSocket);
    if (FakeSocket.instances.length === 0) initChats();
    // Each test starts from a new socket that opened.
    FakeSocket.latest().lose();
    setPageVisible(true);
    FakeSocket.instances.splice(0, FakeSocket.instances.length - 1);
    FakeSocket.latest().onopen?.();
    setPageVisible(false);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("keeps an open socket that answers", () => {
    setPageVisible(true);
    expect(FakeSocket.latest().sent).toEqual(['{"type":"ping"}']);
    FakeSocket.latest().onmessage?.({ data: '{"type":"pong"}' });
    vi.advanceTimersByTime(60_000);

    expect(FakeSocket.instances).toHaveLength(1);
    expect(isConnected()).toBe(true);
  });

  it("replaces an open socket that does not answer", () => {
    setPageVisible(true);
    vi.advanceTimersByTime(4000);

    expect(FakeSocket.instances).toHaveLength(2);
    expect(FakeSocket.instances[0].isClosed).toBe(true);
  });

  it("replaces an open socket that only hands over a message from before the sleep", () => {
    setPageVisible(true);
    FakeSocket.latest().onmessage?.({ data: '{"type":"settings_updated"}' });
    vi.advanceTimersByTime(4000);

    expect(FakeSocket.instances).toHaveLength(2);
  });

  it("reconnects at once when the phone reports the loss just after the return", () => {
    setPageVisible(true);
    FakeSocket.latest().lose();
    vi.advanceTimersByTime(0);

    expect(FakeSocket.instances).toHaveLength(2);
  });

  it("does not wait out a reconnect that was scheduled while away", () => {
    FakeSocket.latest().lose();
    expect(FakeSocket.instances).toHaveLength(1);
    setPageVisible(true);
    expect(FakeSocket.instances).toHaveLength(2);

    vi.advanceTimersByTime(2000);
    expect(FakeSocket.instances).toHaveLength(2);
  });

  it("gives up a socket that never opens", () => {
    FakeSocket.latest().lose();
    setPageVisible(true);
    vi.advanceTimersByTime(10_000);

    expect(FakeSocket.instances).toHaveLength(3);
  });
});

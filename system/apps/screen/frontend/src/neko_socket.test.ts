/** The socket's reopen on demand (``reconnectNow``): a phone's return from the background, where the browser let
 *  the socket die and reports its close late, if at all. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NekoSocket } from "./neko_socket";

/** The browser's WebSocket, driven by hand: the server accepts with ``accepts``, the browser reports a close with
 *  ``dies``. */
class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: FakeWebSocket[] = [];

  readyState = FakeWebSocket.CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((message: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  closeCount = 0;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }

  send(): void {
    // Nothing is read back.
  }

  close(): void {
    this.closeCount += 1;
    this.readyState = FakeWebSocket.CLOSED;
  }

  accepts(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }

  dies(): void {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.();
  }
}

const RECONNECT_MS = 1500;

function build(): { socket: NekoSocket; events: string[] } {
  const events: string[] = [];
  const socket = new NekoSocket(
    "tok",
    () => events.push("open"),
    () => events.push("close"),
  );
  return { socket, events };
}

beforeEach(() => {
  FakeWebSocket.instances = [];
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeWebSocket);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("NekoSocket.reconnectNow", () => {
  it("replaces a socket the browser let die at once, and its late close opens nothing more", () => {
    const { socket, events } = build();
    socket.start();
    const stale = FakeWebSocket.instances[0];
    stale.accepts();
    expect(events).toEqual(["open"]);

    socket.reconnectNow();

    expect(stale.closeCount).toBe(1);
    expect(events).toEqual(["open", "close"]);
    expect(FakeWebSocket.instances.length).toBe(2);
    expect(FakeWebSocket.instances[1].url).toContain("token=tok");
    stale.dies();
    vi.advanceTimersByTime(RECONNECT_MS);
    expect(events).toEqual(["open", "close"]);
    expect(FakeWebSocket.instances.length).toBe(2);
    FakeWebSocket.instances[1].accepts();
    expect(events).toEqual(["open", "close", "open"]);
  });

  it("leaves a socket still being opened to finish", () => {
    const { socket, events } = build();
    socket.start();

    socket.reconnectNow();

    expect(FakeWebSocket.instances.length).toBe(1);
    expect(events).toEqual([]);
    FakeWebSocket.instances[0].accepts();
    expect(events).toEqual(["open"]);
  });

  it("opens now after a close the browser reported, in place of the delayed reopen", () => {
    const { socket, events } = build();
    socket.start();
    FakeWebSocket.instances[0].accepts();
    FakeWebSocket.instances[0].dies();
    expect(events).toEqual(["open", "close"]);
    expect(FakeWebSocket.instances.length).toBe(1);

    socket.reconnectNow();

    expect(FakeWebSocket.instances.length).toBe(2);
    // The one close was reported when the browser reported it; the replacement reports no second one.
    expect(events).toEqual(["open", "close"]);
    vi.advanceTimersByTime(RECONNECT_MS * 2);
    expect(FakeWebSocket.instances.length).toBe(2);
  });

  it("does nothing after a stop", () => {
    const { socket } = build();
    socket.start();
    socket.stop();

    socket.reconnectNow();

    expect(FakeWebSocket.instances.length).toBe(1);
    vi.advanceTimersByTime(RECONNECT_MS);
    expect(FakeWebSocket.instances.length).toBe(1);
  });
});

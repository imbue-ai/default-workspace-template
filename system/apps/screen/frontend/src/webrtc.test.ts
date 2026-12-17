/** The stream's status over a fake neko socket and a fake peer connection: while the screencast shows the Screen, a
 *  peer that fails or is set up again leaves it showing (spec section 5.4); a picture that was shown and dropped is
 *  reconnecting, and a resumed sign-in frame asks for a fresh peer at once. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { NekoEventHandler, NekoSocket } from "./neko_socket";
import { CONNECT_DEADLINE_MS, RESUME_CONNECT_DEADLINE_MS, SIGN_IN_SCREENCAST_RETRY_DELAYS_MS } from "./ice_policy";
import { rememberNeedsRelay } from "./relay_memory";
import type { ConnectInfo } from "./state";
import { NekoStream } from "./webrtc";
import type { NekoStreamOptions, StreamStatus } from "./webrtc";

const RELAY_INFO: ConnectInfo = {
  ice_servers: [{ urls: "turn:relay.example:3478", username: "u", credential: "c" }],
  candidates: [],
  expires_at: null,
};

class FakeSocket {
  readonly sent: string[] = [];
  /** Each ``send``'s payload, in order, beside the event names in ``sent``. */
  readonly payloads: unknown[] = [];
  private readonly handlers = new Map<string, NekoEventHandler[]>();

  on(event: string, handler: NekoEventHandler): void {
    this.handlers.set(event, [...(this.handlers.get(event) ?? []), handler]);
  }

  send(event: string, payload?: unknown): void {
    this.sent.push(event);
    this.payloads.push(payload);
  }

  emit(event: string, payload: Record<string, unknown> = {}): void {
    for (const handler of this.handlers.get(event) ?? []) handler(payload);
  }
}

/** What ``NekoStream`` touches on a peer; the state changes are the test's to make. */
class FakePeerConnection {
  static instances: FakePeerConnection[] = [];
  connectionState: RTCPeerConnectionState = "new";
  remoteDescription: RTCSessionDescriptionInit | null = null;
  localDescription: RTCSessionDescriptionInit | null = null;
  onicecandidate: (() => void) | null = null;
  ontrack: (() => void) | null = null;
  onconnectionstatechange: (() => void) | null = null;
  ondatachannel: (() => void) | null = null;

  constructor() {
    FakePeerConnection.instances.push(this);
  }

  async setRemoteDescription(description: RTCSessionDescriptionInit): Promise<void> {
    this.remoteDescription = description;
  }

  async createAnswer(): Promise<RTCSessionDescriptionInit> {
    return { type: "answer", sdp: "v=0 answer" };
  }

  async setLocalDescription(description: RTCSessionDescriptionInit): Promise<void> {
    this.localDescription = description;
  }

  async addIceCandidate(): Promise<void> {}

  setConfiguration(): void {}

  close(): void {
    this.connectionState = "closed";
  }

  /** The peer's state changed; the stream hears of it as a browser would tell it. */
  becomes(state: RTCPeerConnectionState): void {
    this.connectionState = state;
    this.onconnectionstatechange?.();
  }
}

/** Lets the stream's answer to a provide (its awaits on the fake peer) run to the end. */
async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(() => {
  FakePeerConnection.instances = [];
  window.localStorage.clear();
  vi.stubGlobal("RTCPeerConnection", FakePeerConnection);
  vi.stubGlobal("fetch", async () => ({ ok: true, json: async () => RELAY_INFO }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("NekoStream", () => {
  let socket: FakeSocket;
  let statuses: StreamStatus[];
  let stream: NekoStream;

  beforeEach(() => {
    socket = new FakeSocket();
    statuses = [];
    stream = new NekoStream(socket as unknown as NekoSocket, document.createElement("video"), (status) =>
      statuses.push(status),
    );
  });

  afterEach(() => {
    stream.close();
  });

  async function provide(): Promise<FakePeerConnection> {
    socket.emit("signal/provide", { sdp: "v=0 offer" });
    await settle();
    return FakePeerConnection.instances[FakePeerConnection.instances.length - 1];
  }

  /** A relay attempt whose peer failed: the policy falls back to the screencast. */
  async function fallBack(): Promise<void> {
    rememberNeedsRelay(window.localStorage);
    stream.request("watch");
    await settle();
    const peer = await provide();
    peer.becomes("failed");
    expect(statuses).toEqual(["connecting", "connecting", "screencast"]);
    expect(stream.policy.phase).toBe("screencast");
    statuses.length = 0;
  }

  it("takes a primed connect-info once, for the first request that asks the same way", async () => {
    const fetched: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      fetched.push(url);
      return { ok: true, json: async () => RELAY_INFO };
    });
    const primed: ConnectInfo = { ...RELAY_INFO, candidates: [{ host: "203.0.113.7", port: 40001, protocol: "tcp" }] };
    stream.primeConnectInfo({ isRelay: false, answer: Promise.resolve(primed), askedAt: performance.now() });

    stream.request("watch");
    await settle();
    expect(fetched).toEqual([]);
    expect(stream.lastConnectInfo).toEqual(primed);
    expect(socket.sent).toEqual(["signal/request"]);

    stream.request("watch");
    await settle();
    expect(fetched).toEqual(["/api/connect-info"]);
  });

  it("asks afresh when the primed answer was asked another way or has grown old", async () => {
    const fetched: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      fetched.push(url);
      return { ok: true, json: async () => RELAY_INFO };
    });
    const answer = Promise.resolve(RELAY_INFO);
    rememberNeedsRelay(window.localStorage);
    stream.primeConnectInfo({ isRelay: false, answer, askedAt: performance.now() });
    stream.request("watch");
    await settle();
    expect(fetched).toEqual(["/api/connect-info?relay=1"]);

    window.localStorage.clear();
    stream.primeConnectInfo({ isRelay: false, answer, askedAt: performance.now() - 60_000 });
    stream.request("watch");
    await settle();
    expect(fetched).toEqual(["/api/connect-info?relay=1", "/api/connect-info"]);
  });

  it("says connecting again while a peer fails before the screencast", async () => {
    stream.request("watch");
    await settle();
    const peer = await provide();
    peer.becomes("disconnected");
    expect(statuses).toEqual(["connecting", "connecting"]);
    expect(socket.sent).toEqual(["signal/request", "signal/answer"]);
  });

  it("says reconnecting, not connecting, when a connected peer drops, and asks for nothing new by itself", async () => {
    stream.request("watch");
    await settle();
    const peer = await provide();
    peer.becomes("connected");
    peer.becomes("disconnected");
    expect(statuses).toEqual(["connecting", "connected", "reconnecting"]);
    expect(socket.sent).toEqual(["signal/request", "signal/answer"]);
    expect(stream.policy.phase).toBe("connected");
  });

  it("keeps the screencast showing while a retry's peer fails, and ends it when one connects", async () => {
    await fallBack();
    stream.retryNow();
    await settle();
    expect(stream.policy.phase).toBe("relay");
    expect(statuses).toEqual([]);
    const retried = await provide();
    retried.becomes("disconnected");
    retried.becomes("failed");
    expect(statuses).toEqual(["screencast"]);
    expect(stream.policy.phase).toBe("screencast");
    stream.retryNow();
    await settle();
    const connected = await provide();
    connected.becomes("connected");
    expect(statuses).toEqual(["screencast", "connected"]);
  });

  it("asks neko for a peer only once connect-info has answered, with the relay servers a network needed last time", async () => {
    rememberNeedsRelay(window.localStorage);
    stream.request("watch");
    expect(socket.sent).toEqual([]);
    expect(statuses).toEqual(["connecting"]);
    await settle();
    expect(socket.sent).toEqual(["signal/request"]);
    expect(stream.isRelay).toBe(true);
    expect(stream.lastConnectInfo).toEqual(RELAY_INFO);
  });

  it("asks for nothing on the answer to a fetch that a later request superseded", async () => {
    let answerFirst: () => void = () => undefined;
    let fetches = 0;
    vi.stubGlobal("fetch", () => {
      fetches += 1;
      if (fetches === 1) {
        return new Promise((resolve) => {
          answerFirst = () => resolve({ ok: true, json: async () => RELAY_INFO });
        });
      }
      return Promise.resolve({ ok: true, json: async () => RELAY_INFO });
    });
    stream.request("watch");
    stream.request("watch");
    await settle();
    expect(socket.sent).toEqual(["signal/request"]);
    answerFirst();
    await settle();
    expect(socket.sent).toEqual(["signal/request"]);
  });

  it("asks for nothing on the answer to a fetch that a release overtook", async () => {
    let answer: () => void = () => undefined;
    vi.stubGlobal(
      "fetch",
      () =>
        new Promise((resolve) => {
          answer = () => resolve({ ok: true, json: async () => RELAY_INFO });
        }),
    );
    stream.request("watch");
    stream.release();
    answer();
    await settle();
    expect(socket.sent).toEqual([]);
    expect(statuses).toEqual(["connecting", "idle"]);
  });

  it("tries a failed connect-info fetch again after a moment", async () => {
    vi.useFakeTimers();
    try {
      let fetches = 0;
      vi.stubGlobal("fetch", async () => {
        fetches += 1;
        if (fetches === 1) throw new Error("offline");
        return { ok: true, json: async () => RELAY_INFO };
      });
      stream.request("watch");
      await vi.advanceTimersByTimeAsync(0);
      expect(socket.sent).toEqual([]);
      await vi.advanceTimersByTimeAsync(1500);
      expect(fetches).toBe(2);
      expect(socket.sent).toEqual(["signal/request"]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("on resume replaces a peer that is not connected at once, and leaves a connected one alone", async () => {
    stream.request("watch");
    await settle();
    const peer = await provide();
    peer.becomes("connected");
    stream.resume(RESUME_CONNECT_DEADLINE_MS);
    await settle();
    expect(socket.sent).toEqual(["signal/request", "signal/answer"]);
    peer.becomes("disconnected");
    // Without a resume the drop would only wait; after one it is the suspended transport, so a fresh peer is asked
    // for now, with the picture's last frame kept in view.
    expect(peer.connectionState).toBe("closed");
    await settle();
    expect(socket.sent).toEqual(["signal/request", "signal/answer", "signal/request"]);
    expect(statuses).toEqual(["connecting", "connected", "reconnecting"]);
    const fresh = await provide();
    fresh.becomes("connected");
    expect(statuses[statuses.length - 1]).toBe("connected");
    // The next drop, after the resume ended in a connection, waits as any drop does.
    fresh.becomes("disconnected");
    await settle();
    expect(socket.sent.filter((event) => event === "signal/request").length).toBe(2);
  });

  it("on resume asks at once when the picture is already reconnecting, with the resume deadline", async () => {
    vi.useFakeTimers();
    try {
      stream.request("watch");
      await vi.advanceTimersByTimeAsync(0);
      socket.emit("signal/provide", { sdp: "v=0 offer" });
      await vi.advanceTimersByTimeAsync(0);
      const peer = FakePeerConnection.instances[FakePeerConnection.instances.length - 1];
      peer.becomes("connected");
      peer.becomes("disconnected");
      stream.resume(RESUME_CONNECT_DEADLINE_MS);
      await vi.advanceTimersByTimeAsync(0);
      expect(socket.sent.filter((event) => event === "signal/request").length).toBe(2);
      expect(stream.policy.phase).toBe("direct");
      await vi.advanceTimersByTimeAsync(CONNECT_DEADLINE_MS);
      expect(stream.policy.phase).toBe("direct");
      await vi.advanceTimersByTimeAsync(RESUME_CONNECT_DEADLINE_MS - CONNECT_DEADLINE_MS);
      expect(stream.policy.phase).not.toBe("direct");
    } finally {
      vi.useRealTimers();
    }
  });

  it("gives the fresh peer that answers a drop after a resume the resume deadline too", async () => {
    vi.useFakeTimers();
    try {
      stream.request("watch");
      await vi.advanceTimersByTimeAsync(0);
      socket.emit("signal/provide", { sdp: "v=0 offer" });
      await vi.advanceTimersByTimeAsync(0);
      const peer = FakePeerConnection.instances[FakePeerConnection.instances.length - 1];
      peer.becomes("connected");
      peer.becomes("disconnected");
      stream.resume(RESUME_CONNECT_DEADLINE_MS);
      await vi.advanceTimersByTimeAsync(0);
      socket.emit("signal/provide", { sdp: "v=0 offer" });
      await vi.advanceTimersByTimeAsync(0);
      FakePeerConnection.instances[FakePeerConnection.instances.length - 1].becomes("failed");
      await vi.advanceTimersByTimeAsync(0);
      expect(socket.sent.filter((event) => event === "signal/request").length).toBe(3);
      expect(stream.policy.phase).toBe("direct");
      await vi.advanceTimersByTimeAsync(CONNECT_DEADLINE_MS);
      expect(stream.policy.phase).toBe("direct");
      await vi.advanceTimersByTimeAsync(RESUME_CONNECT_DEADLINE_MS - CONNECT_DEADLINE_MS);
      expect(stream.policy.phase).not.toBe("direct");
    } finally {
      vi.useRealTimers();
    }
  });

  it("after its fresh peers a resumed stream escalates a failure as any other", async () => {
    stream.request("watch");
    await settle();
    const peer = await provide();
    peer.becomes("connected");
    peer.becomes("disconnected");
    stream.resume(RESUME_CONNECT_DEADLINE_MS);
    await settle();
    const second = await provide();
    second.becomes("failed");
    await settle();
    expect(socket.sent.filter((event) => event === "signal/request").length).toBe(3);
    const third = await provide();
    third.becomes("failed");
    await settle();
    // The third failure goes to the policy, which fetches relay servers and restarts ICE on the live peer.
    expect(socket.sent.filter((event) => event === "signal/request").length).toBe(3);
    expect(socket.sent[socket.sent.length - 1]).toBe("signal/restart");
    expect(stream.policy.phase).toBe("relay");
  });

  it("tells the viewer a shown picture is dropping before its peer goes, and not before one that showed nothing", async () => {
    let dropping = 0;
    const watched = new NekoStream(
      socket as unknown as NekoSocket,
      document.createElement("video"),
      () => undefined,
      () => undefined,
      {
        onPictureDropping: () => (dropping += 1),
      },
    );
    watched.request("watch");
    await settle();
    const first = await provide();
    // A peer that never showed a picture is given up in silence.
    socket.emit("signal/close");
    expect(dropping).toBe(0);
    expect(first.connectionState).toBe("closed");
    watched.request("watch");
    await settle();
    const shown = await provide();
    shown.becomes("connected");
    shown.becomes("disconnected");
    expect(dropping).toBe(1);
    socket.emit("signal/close");
    expect(dropping).toBe(2);
    watched.request("watch");
    await settle();
    const again = await provide();
    again.becomes("connected");
    watched.resume(RESUME_CONNECT_DEADLINE_MS);
    again.becomes("disconnected");
    expect(dropping).toBe(3);
    expect(again.connectionState).toBe("closed");
    watched.close();
  });

  it("resume does nothing before the first request", () => {
    stream.resume(RESUME_CONNECT_DEADLINE_MS);
    expect(socket.sent).toEqual([]);
    expect(statuses).toEqual([]);
  });

  it("keeps the screencast showing while a late peer fails", async () => {
    // A provide the stream had asked for before falling back arrives afterwards; the peer it builds fails.
    await fallBack();
    const late = await provide();
    late.becomes("failed");
    expect(statuses).toEqual([]);
    expect(stream.policy.phase).toBe("screencast");
  });
});

describe("NekoStream in a sign-in frame", () => {
  it("asks for audio from the first request when audio starts enabled", async () => {
    const socket = new FakeSocket();
    const stream = new NekoStream(socket as unknown as NekoSocket, document.createElement("video"), () => undefined);
    stream.setAudioEnabled(true);
    stream.request("control");
    await settle();
    expect(socket.sent).toEqual(["signal/request"]);
    expect(socket.payloads[0]).toMatchObject({ audio: { disabled: false } });
    stream.close();
  });

  /** A stream whose video element's ``play()`` rejects with ``rejection``, with the video track attached; answers how
   *  many refusals the stream reported. */
  async function refusalsAfterPlayRejectedWith(rejection: unknown): Promise<number> {
    const socket = new FakeSocket();
    const video = document.createElement("video");
    video.play = () => Promise.reject(rejection);
    let refusals = 0;
    const stream = new NekoStream(
      socket as unknown as NekoSocket,
      video,
      () => undefined,
      () => undefined,
      { onPlayRefused: () => (refusals += 1) },
    );
    stream.request("control");
    await settle();
    socket.emit("signal/provide", { sdp: "v=0 offer" });
    await settle();
    const peer = FakePeerConnection.instances[FakePeerConnection.instances.length - 1];
    (peer.ontrack as unknown as (event: unknown) => void)({
      track: { kind: "video" },
      receiver: {},
      streams: [{}],
    });
    await settle();
    stream.close();
    return refusals;
  }

  it("reports a video element the browser refuses to play with sound", async () => {
    expect(await refusalsAfterPlayRejectedWith(new DOMException("a gesture is needed", "NotAllowedError"))).toBe(1);
  });

  it("does not report a play the stream itself interrupted", async () => {
    expect(await refusalsAfterPlayRejectedWith(new DOMException("the load was interrupted", "AbortError"))).toBe(0);
  });

  /** How many requests a stream built with ``options`` has sent 3 s after a relay attempt failed it onto the
   *  screencast: two when the sign-in delays are in force, one while the workspace's first wait is still running. */
  async function requestsThreeSecondsAfterTheFall(options: NekoStreamOptions): Promise<number> {
    vi.useFakeTimers();
    try {
      rememberNeedsRelay(window.localStorage);
      const socket = new FakeSocket();
      const stream = new NekoStream(
        socket as unknown as NekoSocket,
        document.createElement("video"),
        () => undefined,
        () => undefined,
        options,
      );
      stream.request("watch");
      await vi.advanceTimersByTimeAsync(0);
      socket.emit("signal/provide", { sdp: "v=0 offer" });
      await vi.advanceTimersByTimeAsync(0);
      FakePeerConnection.instances[FakePeerConnection.instances.length - 1].becomes("failed");
      expect(stream.policy.phase).toBe("screencast");
      await vi.advanceTimersByTimeAsync(SIGN_IN_SCREENCAST_RETRY_DELAYS_MS[0]);
      stream.close();
      return socket.sent.filter((event) => event === "signal/request").length;
    } finally {
      vi.useRealTimers();
    }
  }

  it("tries WebRTC again from the screencast after the sign-in delays, not the workspace's", async () => {
    expect(
      await requestsThreeSecondsAfterTheFall({ screencastRetryDelaysMs: SIGN_IN_SCREENCAST_RETRY_DELAYS_MS }),
    ).toBe(2);
    expect(await requestsThreeSecondsAfterTheFall({})).toBe(1);
  });
});

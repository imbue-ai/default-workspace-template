import { describe, expect, it, vi } from "vitest";
import type { StudioVoiceRequest } from "./studioBridge";
import { openStudioVoicePort } from "./studioPort";
import { fakeStudioBridge } from "./testing/studioBridge";
import type { EngineWorkerPort } from "./workerClient";
import type { WorkerMessage } from "./workerProtocol";

const REQUEST: StudioVoiceRequest = {
  protocol: 1,
  engine: { id: "moonshine-base", repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" },
};

/** A port over a fake bridge, with everything it hands its owner recorded. */
function open() {
  const studio = fakeStudioBridge();
  const port = openStudioVoicePort(studio.bridge, REQUEST);
  const heard: WorkerMessage[] = [];
  const errors: string[] = [];
  port.onmessage = (event) => void heard.push(event.data);
  port.onerror = (event) => void errors.push(event.message);
  return { studio, port: port as EngineWorkerPort, heard, errors };
}

async function settled(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
}

describe("a port over the studio voice bridge", () => {
  it("connects for the request it was given, and hands on what the service says", async () => {
    const { studio, heard, errors } = open();
    await settled();
    expect(studio.connects.length).toBe(1);
    expect(studio.connection().request).toEqual(REQUEST);
    studio.connection().accept();
    await settled();
    studio.connection().say({ type: "hello", loaded: null });
    studio.connection().say({ type: "ready", engineId: "moonshine-base" });
    expect(heard).toEqual([
      { type: "hello", loaded: null },
      { type: "ready", engineId: "moonshine-base" },
    ]);
    expect(errors).toEqual([]);
  });

  it("keeps what the page posts until the connection is made, then sends it in order, and the rest at once", async () => {
    const { studio, port } = open();
    const audio = new Float32Array([1, 2, 3]).buffer;
    port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "https://chat.test/assets/voice/" });
    port.postMessage({ type: "transcribe", id: 1, audio }, [audio]);
    await settled();
    expect(studio.connection().posted).toEqual([]);
    studio.connection().accept();
    await settled();
    expect(studio.connection().posted).toEqual([
      { type: "load", engineId: "moonshine-base", assetBase: "https://chat.test/assets/voice/" },
      { type: "transcribe", id: 1, audio },
    ]);
    // The bridge copies what it is handed, so the buffer goes as it is and stays the page's.
    expect(audio.byteLength).toBe(12);
    const next = new Float32Array(4).buffer;
    port.postMessage({ type: "transcribe", id: 2, audio: next }, [next]);
    expect(studio.connection().posted.length).toBe(3);
    expect(studio.connection().posted[2]).toEqual({ type: "transcribe", id: 2, audio: next });
  });

  it("tells a connection the app refused as the port's own error, with the app's reason", async () => {
    const { studio, port, heard, errors } = open();
    port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "" });
    await settled();
    studio.connection().refuse("shared_workspace");
    await settled();
    expect(errors).toEqual(["The speech service refused the connection (shared_workspace)"]);
    expect(heard).toEqual([]);
  });

  it("tells a connect that fails, throws, or answers with neither a connection nor a refusal the same way", async () => {
    const rejected = open();
    await settled();
    rejected.studio.connection().reject(new Error("the app went away"));
    await settled();
    expect(rejected.errors).toEqual(["The speech service could not be reached (the app went away)"]);

    const throwing = fakeStudioBridge();
    throwing.bridge.connect = () => {
      throw new Error("no such channel");
    };
    const thrownErrors: string[] = [];
    const thrownPort = openStudioVoicePort(throwing.bridge, REQUEST);
    thrownPort.onerror = (event) => void thrownErrors.push(event.message);
    await settled();
    expect(thrownErrors).toEqual(["The speech service could not be reached (no such channel)"]);

    const answers: unknown[] = [
      undefined,
      null,
      "ok",
      {},
      { ok: true },
      { ok: true, post: () => undefined },
      { ok: 1 },
    ];
    for (const answer of answers) {
      const malformed = open();
      await settled();
      malformed.studio.connection().answer(answer);
      await settled();
      expect(malformed.errors, JSON.stringify(answer)).toEqual([
        "The speech service answered the connection with something unreadable",
      ]);
    }
  });

  it("takes an app that never answers the connect for one that cannot be reached, ten seconds on", async () => {
    vi.useFakeTimers();
    try {
      const silent = open();
      silent.port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "" });
      await vi.advanceTimersByTimeAsync(9_999);
      expect(silent.errors).toEqual([]);
      await vi.advanceTimersByTimeAsync(1);
      expect(silent.errors).toEqual(["The speech service did not answer the connection"]);
      // An answer that comes after all is let go rather than used.
      silent.studio.connection().accept();
      await vi.advanceTimersByTimeAsync(0);
      expect(silent.studio.connection().posted).toEqual([]);
      expect(silent.studio.connection().isClosedByPage).toBe(true);

      // A service that answers and speaks in time, or a page that lets go first, leaves no timer behind.
      const prompt = open();
      await vi.advanceTimersByTimeAsync(0);
      prompt.studio.connection().accept();
      await vi.advanceTimersByTimeAsync(0);
      prompt.studio.connection().say({ type: "hello", loaded: null });
      const letGo = open();
      await vi.advanceTimersByTimeAsync(0);
      letGo.port.close?.();
      expect(vi.getTimerCount()).toBe(0);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(prompt.errors).toEqual([]);
      expect(letGo.errors).toEqual([]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("takes a service that says nothing on a connection the app made for one that is not there, ten seconds on", async () => {
    vi.useFakeTimers();
    try {
      // The app answers a connect at once, before its service has started: only the service's first word says
      // that it did.
      const mute = open();
      mute.port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "" });
      await vi.advanceTimersByTimeAsync(6_000);
      mute.studio.connection().accept();
      await vi.advanceTimersByTimeAsync(9_999);
      expect(mute.errors).toEqual([]);
      await vi.advanceTimersByTimeAsync(1);
      expect(mute.errors).toEqual(["The speech service said nothing on the connection"]);
      expect(mute.studio.connection().isClosedByPage).toBe(true);

      // Its first word is all that is waited for: a service may then be as long about a load as it likes.
      const slow = open();
      await vi.advanceTimersByTimeAsync(0);
      slow.studio.connection().accept();
      await vi.advanceTimersByTimeAsync(9_000);
      slow.studio.connection().say({ type: "hello", loaded: null });
      expect(vi.getTimerCount()).toBe(0);
      await vi.advanceTimersByTimeAsync(600_000);
      expect(slow.errors).toEqual([]);
      expect(slow.heard).toEqual([{ type: "hello", loaded: null }]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("takes a word that outruns the app's answer for the service's first, and still waits for the answer", async () => {
    vi.useFakeTimers();
    try {
      const eager = open();
      await vi.advanceTimersByTimeAsync(0);
      eager.studio.connection().say({ type: "hello", loaded: null });
      eager.studio.connection().accept();
      await vi.advanceTimersByTimeAsync(0);
      expect(vi.getTimerCount()).toBe(0);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(eager.errors).toEqual([]);
      expect(eager.heard).toEqual([{ type: "hello", loaded: null }]);

      const halfMade = open();
      await vi.advanceTimersByTimeAsync(0);
      halfMade.studio.connection().say({ type: "hello", loaded: null });
      await vi.advanceTimersByTimeAsync(10_000);
      expect(halfMade.errors).toEqual(["The speech service did not answer the connection"]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("ends at a message that is not the protocol's: one error, the connection closed, and nothing after it", async () => {
    const { studio, port, heard, errors } = open();
    await settled();
    studio.connection().accept();
    await settled();
    studio.connection().say({ type: "hello", loaded: null });
    studio.connection().say({ type: "result", id: "1", text: "hello" });
    expect(errors).toEqual(["The speech service sent something unreadable"]);
    expect(studio.connection().isClosedByPage).toBe(true);
    studio.connection().say({ type: "ready", engineId: "moonshine-base" });
    studio.connection().say("nonsense");
    studio.connection().close("service_exited");
    port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "" });
    expect(heard).toEqual([{ type: "hello", loaded: null }]);
    expect(errors.length).toBe(1);
    expect(studio.connection().posted).toEqual([]);
  });

  it("tells the app ending the connection as the port's error, with the app's reason, whenever it comes", async () => {
    const connected = open();
    await settled();
    connected.studio.connection().accept();
    await settled();
    connected.studio.connection().close("service_exited");
    connected.studio.connection().close("service_exited");
    expect(connected.errors).toEqual(["The speech service closed the connection (service_exited)"]);
    expect(connected.studio.connection().isClosedByPage).toBe(true);

    // Ended before the app has answered the connect: what was waiting to be sent is never sent.
    const early = open();
    early.port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "" });
    await settled();
    early.studio.connection().close("port_closed");
    early.studio.connection().accept();
    await settled();
    expect(early.errors).toEqual(["The speech service closed the connection (port_closed)"]);
    expect(early.studio.connection().posted).toEqual([]);
    expect(early.studio.connection().isClosedByPage).toBe(true);
  });

  it("closes the connection when the page lets the port go, without an error, even before the app has answered", async () => {
    const connected = open();
    await settled();
    connected.studio.connection().accept();
    await settled();
    connected.port.close?.();
    expect(connected.studio.connection().isClosedByPage).toBe(true);
    connected.studio.connection().say({ type: "ready", engineId: "moonshine-base" });
    connected.studio.connection().close("port_closed");
    expect(connected.heard).toEqual([]);
    expect(connected.errors).toEqual([]);

    const early = open();
    await settled();
    early.port.close?.();
    expect(early.studio.connection().isClosedByPage).toBe(false);
    early.studio.connection().accept();
    await settled();
    expect(early.studio.connection().isClosedByPage).toBe(true);
    expect(early.errors).toEqual([]);
  });

  it("takes a message the bridge cannot carry, such as audio already moved elsewhere, for the port's error and never throws", async () => {
    /** A bridge whose connection copies what it is handed, as the real one does: a moved buffer cannot be. */
    const copying = () => {
      const studio = fakeStudioBridge();
      const connect = studio.bridge.connect;
      studio.bridge.connect = async (request, onMessage, onClose) => {
        const answer = await connect(request, onMessage, onClose);
        if (!answer.ok) return answer;
        return { ...answer, post: (message) => answer.post(structuredClone(message)) };
      };
      const port = openStudioVoicePort(studio.bridge, REQUEST);
      const errors: string[] = [];
      port.onerror = (event) => void errors.push(event.message);
      return { studio, port, errors };
    };
    const moved = (): ArrayBuffer => {
      const audio = new Float32Array(4).buffer;
      structuredClone(audio, { transfer: [audio] });
      return audio;
    };

    const sentAtOnce = copying();
    await settled();
    sentAtOnce.studio.connection().accept();
    await settled();
    const first = moved();
    expect(() => sentAtOnce.port.postMessage({ type: "transcribe", id: 1, audio: first }, [first])).not.toThrow();
    expect(sentAtOnce.errors.length).toBe(1);
    expect(sentAtOnce.errors[0]).toMatch(/^The speech service could not be sent a message \(/);
    expect(sentAtOnce.studio.connection().isClosedByPage).toBe(true);

    const sentOnConnecting = copying();
    const second = moved();
    sentOnConnecting.port.postMessage({ type: "transcribe", id: 1, audio: second }, [second]);
    sentOnConnecting.port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "" });
    await settled();
    sentOnConnecting.studio.connection().accept();
    await settled();
    expect(sentOnConnecting.errors.length).toBe(1);
    expect(sentOnConnecting.studio.connection().posted).toEqual([]);
    expect(sentOnConnecting.studio.connection().isClosedByPage).toBe(true);
  });
});

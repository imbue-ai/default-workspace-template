import { describe, expect, it, vi } from "vitest";
import { openStudioVoicePort, studioVoiceLinkOf } from "./studioVoice";
import type { StudioVoiceChannel, StudioVoiceRequest } from "./studioVoice";
import { fakeStudioService } from "./testing/studioService";
import type { EngineWorkerPort } from "./workerClient";
import type { WorkerMessage } from "./workerProtocol";

const REQUEST: StudioVoiceRequest = {
  protocol: 1,
  engine: { id: "moonshine-base", repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" },
};
const VOICE_ID = /^[a-f0-9]{32}$/;

/** A port over a fake service, with everything it hands its owner recorded. */
function open(channel?: StudioVoiceChannel) {
  const studio = fakeStudioService();
  const port = openStudioVoicePort(studioVoiceLinkOf(channel ?? studio.channel), REQUEST);
  const heard: WorkerMessage[] = [];
  const errors: string[] = [];
  port.onmessage = (event) => void heard.push(event.data);
  port.onerror = (event) => void errors.push(event.message);
  return { studio, port: port as EngineWorkerPort, heard, errors };
}

async function settled(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
}

describe("a page's link to an app's speech service", () => {
  it("is one per channel, so two engines' ports share the channel's handlers", () => {
    const studio = fakeStudioService();
    expect(studioVoiceLinkOf(studio.channel)).toBe(studioVoiceLinkOf(studio.channel));
  });

  it("asks under an id it draws, and hands each answer to the ask whose id it names", async () => {
    const studio = fakeStudioService();
    const link = studioVoiceLinkOf(studio.channel);
    const first = link.describe(REQUEST, 5000);
    const second = link.describe(REQUEST, 5000);
    expect(studio.describes.map((asked) => asked.request)).toEqual([REQUEST, REQUEST]);
    const [firstId, secondId] = studio.describes.map((asked) => asked.callId);
    expect(firstId).toMatch(VOICE_ID);
    expect(secondId).toMatch(VOICE_ID);
    expect(firstId).not.toBe(secondId);
    studio.describes[1].answer({ offered: false, reason: "disabled" });
    studio.describes[0].answer({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    expect(await first).toEqual({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    expect(await second).toEqual({ offered: false, reason: "disabled" });
  });

  it("stops waiting for an answer to a describe after the time it is given, and takes a late one for nothing", async () => {
    vi.useFakeTimers();
    try {
      const studio = fakeStudioService();
      let answered: unknown = "still asking";
      void studioVoiceLinkOf(studio.channel)
        .describe(REQUEST, 5000)
        .then((offer) => {
          answered = offer;
        });
      await vi.advanceTimersByTimeAsync(4999);
      expect(answered).toBe("still asking");
      await vi.advanceTimersByTimeAsync(1);
      expect(answered).toBeNull();
      studio.describes[0].answer({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
      await vi.advanceTimersByTimeAsync(0);
      expect(answered).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("a port to an app's speech service", () => {
  it("connects under an id of its own for the request it was given, and hands on what the service says", async () => {
    const { studio, heard, errors } = open();
    await settled();
    expect(studio.connects.length).toBe(1);
    expect(studio.connection().request).toEqual(REQUEST);
    expect(studio.connection().connectionId).toMatch(VOICE_ID);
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

  it("hears only its own connection's messages", async () => {
    const studio = fakeStudioService();
    const link = studioVoiceLinkOf(studio.channel);
    const one = openStudioVoicePort(link, REQUEST);
    const other = openStudioVoicePort(link, REQUEST);
    const heardByOne: WorkerMessage[] = [];
    const heardByOther: WorkerMessage[] = [];
    one.onmessage = (event) => void heardByOne.push(event.data);
    other.onmessage = (event) => void heardByOther.push(event.data);
    await settled();
    const [first, second] = studio.connects;
    first.accept();
    second.accept();
    first.say({ type: "hello", loaded: null });
    second.say({ type: "loading" });
    expect(heardByOne).toEqual([{ type: "hello", loaded: null }]);
    expect(heardByOther).toEqual([{ type: "loading" }]);
  });

  it("keeps what the page posts until the connection is answered, then sends it in order, and the rest at once", async () => {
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
    // Every hop copies what it is handed, so the buffer goes as it is and stays the page's.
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
    expect(studio.connection().posted).toEqual([]);
  });

  it("tells a connect that cannot be sent as a service that cannot be reached", async () => {
    const studio = fakeStudioService();
    const refusing: StudioVoiceChannel = {
      ...studio.channel,
      send: () => {
        throw new Error("no such channel");
      },
    };
    const { errors } = open(refusing);
    await settled();
    expect(errors).toEqual(["The speech service could not be reached (no such channel)"]);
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
      // The connection the app may still make is let go, and an answer that comes after all is not used.
      expect(silent.studio.connection().isClosedByPage).toBe(true);
      silent.studio.connection().accept();
      await vi.advanceTimersByTimeAsync(0);
      expect(silent.studio.connection().posted).toEqual([]);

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

    // Ended before the app has answered the connect: what was waiting to be sent is never sent.
    const early = open();
    early.port.postMessage({ type: "load", engineId: "moonshine-base", assetBase: "" });
    await settled();
    early.studio.connection().close("idle");
    early.studio.connection().accept();
    await settled();
    expect(early.errors).toEqual(["The speech service closed the connection (idle)"]);
    expect(early.studio.connection().posted).toEqual([]);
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
    expect(early.studio.connection().isClosedByPage).toBe(true);
    early.studio.connection().accept();
    await settled();
    expect(early.errors).toEqual([]);

    // A port let go before it had begun to connect asks for nothing.
    const unborn = open();
    unborn.port.close?.();
    await settled();
    expect(unborn.studio.connects).toEqual([]);
  });

  it("takes a message the contract cannot carry, such as audio already moved elsewhere, for the port's error and never throws", async () => {
    /** A channel that copies what it is handed, as posting a message does: a moved buffer cannot be. */
    const copying = () => {
      const studio = fakeStudioService();
      const channel: StudioVoiceChannel = {
        ...studio.channel,
        send: (type, payload) => studio.channel.send(type, structuredClone(payload)),
      };
      const port = openStudioVoicePort(studioVoiceLinkOf(channel), REQUEST);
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

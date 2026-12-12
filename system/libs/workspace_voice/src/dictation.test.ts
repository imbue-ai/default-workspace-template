import { beforeEach, describe, expect, it, vi } from "vitest";

// The page's speech models, which a dictation handed no port of its own transcribes on.
const pageSpeechModels = vi.hoisted(() => ({ engine: vi.fn() }));
vi.mock("./speechModel", () => ({ getSpeechModels: () => pageSpeechModels }));

import {
  createDictation,
  defaultDictationDeps,
  describeDetectorFailure,
  describeSpeechModelLoadError,
  isSpeechModelLoadProblem,
  smoothLevel,
} from "./dictation";
import type {
  DictationChannel,
  DictationEvents,
  DictationOptions,
  DictationProblem,
  DictationState,
} from "./dictation";
import { describeMicrophoneError } from "./microphone";
import type { SpeechDetector, SpeechDetectorOptions } from "./speechDetector";
import type { TranscriptionResult } from "./speechEngine";
import { EngineLoadError, EngineWorkerLostError } from "./workerClient";
import type { EngineWorkerClient } from "./workerClient";

const FRAME_SAMPLES = 512;
const ASSET_BASE = "https://chat.test/assets/voice/";
const OPTIONS: DictationOptions = { engineId: "moonshine-base", assetBase: ASSET_BASE };

class FakeClient implements EngineWorkerClient {
  readonly engineId = "moonshine-base";
  isDead = false;
  readonly jobs: { audio: Float32Array; resolve(text: string): void; reject(error: Error): void }[] = [];
  load = vi.fn(async (): Promise<void> => undefined);
  transcribe(audio: Float32Array): Promise<TranscriptionResult> {
    return new Promise((resolve, reject) => {
      this.jobs.push({ audio, resolve: (text) => resolve({ text, words: null }), reject });
    });
  }
  openDetector = vi.fn(async () => ({ score: async () => 0, reset: () => undefined, close: () => undefined }));
  onUnloaded(): void {}
  onMessage(): void {}
  onLost(): void {}
  dispose(): void {
    this.isDead = true;
  }
}

class FakeDetector implements SpeechDetector {
  static startError: Error | null = null;
  /** A start waits on this, when set: a microphone still being opened. */
  static startGate: Promise<void> | null = null;
  readonly start = vi.fn(async () => {
    if (FakeDetector.startError !== null) throw FakeDetector.startError;
    if (FakeDetector.startGate !== null) await FakeDetector.startGate;
  });
  readonly release = vi.fn(async () => undefined);
  constructor(readonly options: SpeechDetectorOptions) {}
  frame(level: number): void {
    const frame = new Float32Array(FRAME_SAMPLES);
    frame.fill(level);
    this.options.onFrame(frame, level > 0.05 ? 0.9 : 0.1);
  }
}

class FakeChannel implements DictationChannel {
  readonly posted: unknown[] = [];
  onmessage: ((event: MessageEvent) => void) | null = null;
  postMessage(message: unknown): void {
    this.posted.push(message);
  }
  close(): void {}
  hear(data: unknown): void {
    this.onmessage?.({ data } as MessageEvent);
  }
}

interface Recorder extends DictationEvents {
  states: DictationState[];
  levels: number[];
  finals: string[];
  tentatives: string[];
  utteranceEnds: number;
  problems: (DictationProblem | null)[];
}

function recorder(): Recorder {
  const record: Recorder = {
    states: [],
    levels: [],
    finals: [],
    tentatives: [],
    utteranceEnds: 0,
    problems: [],
    onStateChange: (state) => void record.states.push(state),
    onLevel: (level) => void record.levels.push(level),
    onFinalWords: (words) => void record.finals.push(words),
    onTentativeWords: (words) => void record.tentatives.push(words),
    onUtteranceEnd: () => {
      record.utteranceEnds += 1;
    },
    onProblem: (problem) => void record.problems.push(problem),
  };
  return record;
}

async function settled(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
}

function harness() {
  const client = new FakeClient();
  // The port the page holds now: the one ``client`` until a test puts another in its place.
  const page = { client };
  const connect = vi.fn((_options: DictationOptions): EngineWorkerClient => page.client);
  const channel = new FakeChannel();
  const events = recorder();
  const detectors: FakeDetector[] = [];
  const getStream = vi.fn(async () => ({}) as MediaStream);
  let now = 1000;
  const clock = { advance: (ms: number) => (now += ms) };
  const dictation = createDictation(OPTIONS, events, {
    connect,
    createDetector: async (options) => {
      const detector = new FakeDetector(options);
      detectors.push(detector);
      return detector;
    },
    getStream,
    isMicrophoneAllowedByFrame: () => true,
    now: () => now,
    createChannel: () => channel,
  });
  const detector = (): FakeDetector => detectors[detectors.length - 1];
  /** Feed ``count`` frames of ``level`` 32 ms apart. */
  const speak = (count: number, level = 0.1): void => {
    for (let i = 0; i < count; i += 1) {
      clock.advance(32);
      detector().frame(level);
    }
  };
  return { client, page, connect, channel, events, dictation, detector, detectors, getStream, speak, clock };
}

/** A gate on the detector's start that the test opens when it chooses: a microphone still being opened. */
function holdMicrophone(): () => void {
  let release: () => void = () => undefined;
  FakeDetector.startGate = new Promise((resolve) => {
    release = resolve;
  });
  return release;
}

beforeEach(() => {
  FakeDetector.startError = null;
  FakeDetector.startGate = null;
  pageSpeechModels.engine.mockReset();
});

describe("dictation", () => {
  it("opens the microphone and listens, announcing itself to the workspace, and loads nothing itself", async () => {
    const { client, connect, channel, events, dictation, detector } = harness();
    await dictation.start();
    expect(events.states).toEqual(["starting", "listening"]);
    expect(client.load).not.toHaveBeenCalled();
    expect(detector().start).toHaveBeenCalledTimes(1);
    expect(detector().options.assetBase).toBe(ASSET_BASE);
    // The detector's model runs on the speech model's runtime, through the page's port to the engine worker.
    expect(connect).toHaveBeenCalledWith(OPTIONS);
    expect(detector().options.scorer).toBe(client);
    expect(channel.posted).toEqual([{ type: "dictation-started", token: expect.any(String) }]);
    expect(events.problems).toEqual([null]);
  });

  it("is starting from the press itself, before the microphone has opened", async () => {
    const { events, dictation } = harness();
    const release = holdMicrophone();
    const started = dictation.start();
    expect(dictation.state).toBe("starting");
    expect(events.states).toEqual(["starting"]);
    release();
    await started;
    expect(events.states).toEqual(["starting", "listening"]);
  });

  it("transcribes on the page's port to the engine worker, asked for at every job", async () => {
    const { client, page, connect, events, dictation, detector, speak } = harness();
    await dictation.start();
    detector().options.onSpeechStart();
    speak(20);
    expect(connect).toHaveBeenLastCalledWith(OPTIONS);
    expect(client.jobs.length).toBe(1);
    // The worker is lost and the page connects again: the words that follow go to the port it holds now.
    const reconnected = new FakeClient();
    page.client = reconnected;
    client.jobs[0].resolve("hello");
    await settled();
    detector().options.onSpeechEnd();
    await settled();
    expect(client.jobs.length).toBe(1);
    expect(reconnected.jobs.length).toBe(1);
    reconnected.jobs[0].resolve("Hello there.");
    await settled();
    expect(events.finals).toEqual(["Hello there."]);
  });

  it("reaches the engine worker through the page's speech models unless handed another way", () => {
    const client = new FakeClient();
    pageSpeechModels.engine.mockReturnValue(client);
    expect(defaultDictationDeps().connect(OPTIONS)).toBe(client);
    expect(pageSpeechModels.engine).toHaveBeenCalledWith(OPTIONS);
  });

  it("hears the workspace on a channel of its own, under the name every build shares", () => {
    const opened: string[] = [];
    vi.stubGlobal(
      "BroadcastChannel",
      class {
        constructor(name: string) {
          opened.push(name);
        }
      },
    );
    const channel = defaultDictationDeps().createChannel();
    vi.unstubAllGlobals();
    expect(channel).not.toBeNull();
    // Pages of two builds of the chat are open at once during an update, and a start in either stops the other.
    expect(opened).toEqual(["workspace-voice:dictation"]);
  });

  it("leaves the page's port to the engine worker open when it is disposed", async () => {
    const { client, dictation, detector } = harness();
    await dictation.start();
    dictation.dispose();
    expect(detector().release).toHaveBeenCalledTimes(1);
    expect(client.isDead).toBe(false);
    expect(dictation.state).toBe("idle");
  });

  it("previews the utterance's words as a tail, then lands them as final words when it ends", async () => {
    const { client, events, dictation, detector, speak } = harness();
    await dictation.start();
    // Frames before speech are kept as the pre-roll the turn opens with.
    speak(12, 0.001);
    detector().options.onSpeechStart();
    speak(10);
    expect(client.jobs.length).toBe(0);
    speak(8);
    expect(client.jobs.length).toBe(1);
    // The first preview went out once 500 ms of the turn had passed (its sixteenth frame), carrying the
    // pre-roll's last ten frames ahead of the spoken ones.
    expect(client.jobs[0].audio.length).toBe(26 * FRAME_SAMPLES);
    client.jobs[0].resolve("hello there");
    await settled();
    expect(events.tentatives).toEqual(["hello there"]);
    expect(events.finals).toEqual([]);
    detector().options.onSpeechEnd();
    await settled();
    expect(client.jobs.length).toBe(2);
    client.jobs[1].resolve("Hello there, world.");
    await settled();
    expect(events.tentatives).toEqual(["hello there", ""]);
    expect(events.finals).toEqual(["Hello there, world."]);
    expect(events.utteranceEnds).toBe(1);
    expect(events.levels.length).toBeGreaterThan(0);
    expect(Math.max(...events.levels)).toBeLessThanOrEqual(1);
  });

  it("keeps an earlier utterance's late words ahead of the next utterance's tail", async () => {
    const { client, events, dictation, detector, speak } = harness();
    await dictation.start();
    detector().options.onSpeechStart();
    speak(20);
    detector().options.onSpeechEnd();
    await settled();
    // The first utterance's preview is still running when the second begins and asks for its own.
    detector().options.onSpeechStart();
    speak(20);
    expect(client.jobs.length).toBe(1);
    client.jobs[0].resolve("one two");
    await settled();
    // A preview of an utterance that has ended shows nothing; its drain runs next, then the newer preview.
    expect(client.jobs.length).toBe(2);
    client.jobs[1].resolve("First words.");
    await settled();
    expect(client.jobs.length).toBe(3);
    client.jobs[2].resolve("second");
    await settled();
    expect(events.finals).toEqual(["First words."]);
    expect(events.tentatives).toEqual(["second"]);
    expect(events.utteranceEnds).toBe(0);
  });

  it("stops: releases the microphone at once, finishes the open utterance, then idles", async () => {
    const { client, events, dictation, detector, speak } = harness();
    await dictation.start();
    detector().options.onSpeechStart();
    speak(5);
    const stopping = dictation.stop();
    await settled();
    expect(detector().release).toHaveBeenCalledTimes(1);
    expect(dictation.state).toBe("stopping");
    client.jobs[0].resolve("Done.");
    await stopping;
    expect(events.finals).toEqual(["Done."]);
    expect(events.states).toEqual(["starting", "listening", "stopping", "idle"]);
    expect(events.utteranceEnds).toBe(1);
  });

  it("stops when the detector can no longer score frames, finishing the open utterance, then says why", async () => {
    const { client, events, dictation, detector, speak } = harness();
    await dictation.start();
    detector().options.onSpeechStart();
    speak(5);
    detector().options.onFailure(new EngineWorkerLostError("The speech engine worker is gone"));
    await settled();
    expect(detector().release).toHaveBeenCalledTimes(1);
    client.jobs[0].resolve("Heard so far.");
    await settled();
    expect(events.finals).toEqual(["Heard so far."]);
    expect(events.states).toEqual(["starting", "listening", "stopping", "idle"]);
    expect(events.problems[events.problems.length - 1]).toEqual(
      describeDetectorFailure(new EngineWorkerLostError("gone")),
    );
  });

  it("stops and says why when the detector can no longer score frames while dictation is still starting", async () => {
    const { events, dictation, detector } = harness();
    const release = holdMicrophone();
    const starting = dictation.start();
    await settled();
    detector().options.onFailure(new Error("The voice detector is not open"));
    release();
    await starting;
    await settled();
    expect(detector().release).toHaveBeenCalledTimes(1);
    expect(events.states).toEqual(["starting", "listening", "stopping", "idle"]);
    expect(events.problems[events.problems.length - 1]).toEqual(
      describeDetectorFailure(new Error("The voice detector is not open")),
    );
  });

  it("cancels: drops the words that are not final and keeps the microphone off", async () => {
    const { client, events, dictation, detector, speak } = harness();
    await dictation.start();
    detector().options.onSpeechStart();
    speak(20);
    client.jobs[0].resolve("unfinished words");
    await settled();
    expect(events.tentatives).toEqual(["unfinished words"]);
    detector().options.onSpeechEnd();
    await dictation.cancel();
    expect(detector().release).toHaveBeenCalledTimes(1);
    client.jobs[1]?.resolve("too late");
    await settled();
    expect(events.finals).toEqual([]);
    expect(events.tentatives[events.tentatives.length - 1]).toBe("");
    expect(dictation.state).toBe("idle");
  });

  it("tells a blocked microphone apart and idles, releasing what it opened", async () => {
    const { events, dictation, detector } = harness();
    FakeDetector.startError = Object.assign(new Error("denied"), { name: "NotAllowedError" });
    await dictation.start();
    expect(events.states).toEqual(["starting", "idle"]);
    expect(events.problems[1]).toMatchObject({ kind: "blocked", canRetry: false });
    expect(detector().release).toHaveBeenCalledTimes(1);
  });

  it("tells a speech engine lost while dictation started as a lost model, not a microphone problem", async () => {
    const { events, dictation } = harness();
    FakeDetector.startError = new EngineWorkerLostError("The speech engine worker is gone");
    await dictation.start();
    expect(events.states).toEqual(["starting", "idle"]);
    expect(events.problems[1]).toEqual(describeSpeechModelLoadError(new EngineWorkerLostError("gone")));
  });

  it("holds words that keep failing, stops listening, and lands them on Retry", async () => {
    const { client, events, dictation, detector, speak } = harness();
    await dictation.start();
    detector().options.onSpeechStart();
    speak(5);
    detector().options.onSpeechEnd();
    await settled();
    for (let attempt = 0; attempt < 3; attempt += 1) {
      client.jobs[attempt].reject(new Error("engine down"));
      await settled();
    }
    expect(dictation.isHeld).toBe(true);
    expect(dictation.state).toBe("idle");
    expect(events.problems[events.problems.length - 1]).toMatchObject({ kind: "held", canRetry: true });
    expect(detector().release).toHaveBeenCalledTimes(1);
    dictation.retryHeld();
    await settled();
    client.jobs[3].resolve("Recovered words.");
    await settled();
    expect(events.finals).toEqual(["Recovered words."]);
    expect(events.problems[events.problems.length - 1]).toBeNull();
    expect(dictation.isHeld).toBe(false);
  });

  it("drops held words on Discard", async () => {
    const { client, events, dictation, detector, speak } = harness();
    await dictation.start();
    detector().options.onSpeechStart();
    speak(5);
    detector().options.onSpeechEnd();
    await settled();
    for (let attempt = 0; attempt < 3; attempt += 1) {
      client.jobs[attempt].reject(new Error("engine down"));
      await settled();
    }
    dictation.discardHeld();
    await settled();
    expect(events.finals).toEqual([]);
    expect(dictation.isHeld).toBe(false);
    expect(events.utteranceEnds).toBe(1);
  });

  it("yields to a dictation started elsewhere in the workspace", async () => {
    const { channel, events, dictation, detector } = harness();
    await dictation.start();
    channel.hear({ type: "dictation-started", token: "another-page" });
    await settled();
    expect(detector().release).toHaveBeenCalledTimes(1);
    expect(events.states[events.states.length - 1]).toBe("idle");
    // Its own announcement changes nothing.
    const { posted } = channel;
    const own = posted[0] as { token: string };
    await dictation.start();
    channel.hear({ type: "dictation-started", token: own.token });
    await settled();
    expect(dictation.state).toBe("listening");
  });

  it("calls off a start still opening the microphone when a dictation starts elsewhere", async () => {
    const { channel, events, dictation, detector } = harness();
    // The workspace is heard from the first start on.
    await dictation.start();
    await dictation.stop();
    const release = holdMicrophone();
    const started = dictation.start();
    await settled();
    expect(dictation.state).toBe("starting");
    channel.hear({ type: "dictation-started", token: "another-page" });
    await settled();
    expect(dictation.state).toBe("idle");
    expect(detector().release).toHaveBeenCalledTimes(1);
    release();
    await started;
    expect(events.states.slice(-2)).toEqual(["starting", "idle"]);
  });

  it("meters the level with a fast attack and a slow release", () => {
    const up = smoothLevel(0, 1, 32);
    const down = smoothLevel(1, 0, 32);
    expect(up).toBeGreaterThan(0.7);
    expect(1 - down).toBeLessThan(0.3);
  });
});

describe("describeSpeechModelLoadError", () => {
  it("names the file a download failed on, and offers Retry", () => {
    const error = new EngineLoadError("config.json does not match its pinned SHA-256", "config.json");
    expect(describeSpeechModelLoadError(error)).toEqual({
      kind: "download",
      message: "The speech model couldn't be downloaded (config.json). Check your internet connection and try again.",
      canRetry: true,
    });
  });

  it("tells a lost worker apart from a model that would not load, whose own reason it gives", () => {
    expect(describeSpeechModelLoadError(new EngineWorkerLostError("The speech engine stopped answering"))).toEqual({
      kind: "lost",
      message: "The speech engine stopped responding. Try again.",
      canRetry: true,
    });
    expect(describeSpeechModelLoadError(new EngineLoadError("the engine ran out of memory", null))).toEqual({
      kind: "engine",
      message: "The speech model couldn't be loaded: the engine ran out of memory",
      canRetry: true,
    });
    expect(describeSpeechModelLoadError("out of memory").message).toBe(
      "The speech model couldn't be loaded: out of memory",
    );
  });
});

describe("isSpeechModelLoadProblem", () => {
  it("is true of every way a load of the speech model fails", () => {
    const failures = [
      new EngineLoadError("config.json does not match its pinned SHA-256", "config.json"),
      new EngineLoadError("the engine ran out of memory", null),
      new EngineWorkerLostError("The speech engine stopped answering"),
      "out of memory",
    ];
    for (const failure of failures) {
      const problem = describeSpeechModelLoadError(failure);
      expect(isSpeechModelLoadProblem(problem), problem.kind).toBe(true);
    }
  });

  it("is false of a problem with the microphone, and of held words", () => {
    const microphoneErrors = ["NotAllowedError", "NotFoundError", "NotReadableError", "UnknownError"].map((name) =>
      Object.assign(new Error("no microphone"), { name }),
    );
    const problems: DictationProblem[] = [
      ...microphoneErrors.map((error) => describeMicrophoneError(error, true)),
      describeMicrophoneError(microphoneErrors[0], false),
      { kind: "held", message: "Some words are held.", canRetry: true },
    ];
    expect(problems.map((problem) => problem.kind)).toEqual([
      "blocked",
      "missing",
      "busy",
      "failed",
      "frame_blocked",
      "held",
    ]);
    for (const problem of problems) {
      expect(isSpeechModelLoadProblem(problem), problem.kind).toBe(false);
    }
  });
});

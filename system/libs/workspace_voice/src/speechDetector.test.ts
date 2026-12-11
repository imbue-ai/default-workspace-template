import { describe, expect, it, vi } from "vitest";
import { FRAME_MS, SPEECH_DETECTOR_TUNING, createSpeechDetector } from "./speechDetector";
import type { SpeechDetectorDeps, SpeechDetectorOptions } from "./speechDetector";
import type { DetectorConnection } from "./workerClient";

class FakeAudioContext {
  state: AudioContextState = "running";
  resume = vi.fn(async () => {
    this.state = "running";
  });
  close = vi.fn(async () => {
    this.state = "closed";
  });
}

/** A frame the fake connection scores by its first sample. */
function frameOf(probability: number): Float32Array {
  const frame = new Float32Array(512);
  frame[0] = probability;
  return frame;
}

function harness(options: { contextState?: AudioContextState; openError?: Error; contextError?: Error } = {}) {
  const contexts: FakeAudioContext[] = [];
  const track = { stop: vi.fn() };
  const stream = { getTracks: () => [track] } as unknown as MediaStream;
  const connection = {
    score: vi.fn(async (frame: Float32Array) => frame[0]),
    reset: vi.fn(),
    close: vi.fn(),
  } satisfies DetectorConnection;
  let feed: ((frame: Float32Array) => void) | null = null;
  const disconnect = vi.fn();
  const connectWorklet = vi.fn<SpeechDetectorDeps["connectWorklet"]>(async (_context, _stream, _url, onFrame) => {
    feed = onFrame;
    return disconnect;
  });
  const deps: SpeechDetectorDeps = {
    createAudioContext: () => {
      if (options.contextError !== undefined) throw options.contextError;
      const context = new FakeAudioContext();
      context.state = options.contextState ?? "running";
      contexts.push(context);
      return context as unknown as AudioContext;
    },
    connectWorklet,
  };
  const detectorOptions = {
    assetBase: "https://chat.test/assets/voice/",
    scorer: {
      openDetector: vi.fn(async () => {
        if (options.openError !== undefined) throw options.openError;
        return connection;
      }),
    },
    getStream: vi.fn(async () => stream),
    onFrame: vi.fn(),
    onSpeechStart: vi.fn(),
    onSpeechEnd: vi.fn(),
    onMisfire: vi.fn(),
    onFailure: vi.fn(),
  } satisfies SpeechDetectorOptions;
  /** Feed frames of these speech probabilities, and let the detector score them all. */
  const hear = async (...probabilities: number[]): Promise<void> => {
    for (const probability of probabilities) feed!(frameOf(probability));
    for (let i = 0; i < probabilities.length * 6 + 10; i += 1) await Promise.resolve();
  };
  return { deps, detectorOptions, contexts, connection, connectWorklet, disconnect, track, stream, hear };
}

const SPEECH_FRAMES = Math.ceil(SPEECH_DETECTOR_TUNING.minSpeechMs / FRAME_MS);
const REDEMPTION_FRAMES = Math.floor(SPEECH_DETECTOR_TUNING.redemptionMs / FRAME_MS);

describe("createSpeechDetector", () => {
  it("holds a detector on the engine worker, and opens the microphone through the page's worklet only on start", async () => {
    const { deps, detectorOptions, connectWorklet, contexts, stream } = harness();
    const detector = await createSpeechDetector(detectorOptions, deps);
    expect(detectorOptions.scorer.openDetector).toHaveBeenCalledTimes(1);
    expect(detectorOptions.getStream).not.toHaveBeenCalled();
    await detector.start();
    expect(connectWorklet).toHaveBeenCalledWith(
      contexts[0],
      stream,
      "https://chat.test/assets/voice/vad/vad.worklet.bundle.min.js",
      expect.any(Function),
    );
  });

  it("scores each frame on the engine worker, in order, and marks an utterance with the tuning's thresholds", async () => {
    const { deps, detectorOptions, connection, hear } = harness();
    const detector = await createSpeechDetector(detectorOptions, deps);
    await detector.start();
    await hear(0.1, ...Array<number>(SPEECH_FRAMES).fill(0.9));
    expect(detectorOptions.onSpeechStart).toHaveBeenCalledTimes(1);
    expect(connection.score.mock.calls.map(([frame]) => frame[0])).toEqual([
      expect.closeTo(0.1),
      ...Array<unknown>(SPEECH_FRAMES).fill(expect.closeTo(0.9)),
    ]);
    expect(detectorOptions.onFrame).toHaveBeenLastCalledWith(expect.any(Float32Array), expect.closeTo(0.9));
    // Frames between the two thresholds keep the utterance going; only frames below the lower one end it.
    await hear(...Array<number>(REDEMPTION_FRAMES).fill(0.4));
    expect(detectorOptions.onSpeechEnd).not.toHaveBeenCalled();
    await hear(...Array<number>(REDEMPTION_FRAMES).fill(0.1));
    expect(detectorOptions.onSpeechEnd).toHaveBeenCalledTimes(1);
    expect(detectorOptions.onMisfire).not.toHaveBeenCalled();
  });

  it("calls an utterance too short to hold words a misfire", async () => {
    const { deps, detectorOptions, hear } = harness();
    const detector = await createSpeechDetector(detectorOptions, deps);
    await detector.start();
    await hear(0.9, ...Array<number>(REDEMPTION_FRAMES).fill(0.1));
    expect(detectorOptions.onSpeechStart).toHaveBeenCalledTimes(1);
    expect(detectorOptions.onMisfire).toHaveBeenCalledTimes(1);
    expect(detectorOptions.onSpeechEnd).not.toHaveBeenCalled();
  });

  it("wakes a context the autoplay policy left suspended", async () => {
    const { deps, detectorOptions, contexts } = harness({ contextState: "suspended" });
    const detector = await createSpeechDetector(detectorOptions, deps);
    await detector.start();
    expect(contexts[0].resume).toHaveBeenCalledTimes(1);
  });

  it("lets the microphone's own error through from start", async () => {
    const { deps, detectorOptions } = harness();
    detectorOptions.getStream.mockRejectedValueOnce(Object.assign(new Error("denied"), { name: "NotAllowedError" }));
    const detector = await createSpeechDetector(detectorOptions, deps);
    await expect(detector.start()).rejects.toMatchObject({ name: "NotAllowedError" });
  });

  it("lets the microphone, the worklet, the context and the worker's detector go on release, and hears no more", async () => {
    const { deps, detectorOptions, connection, contexts, disconnect, track, hear } = harness();
    const detector = await createSpeechDetector(detectorOptions, deps);
    await detector.start();
    await detector.release();
    expect(disconnect).toHaveBeenCalledTimes(1);
    expect(track.stop).toHaveBeenCalledTimes(1);
    expect(connection.close).toHaveBeenCalledTimes(1);
    expect(contexts[0].close).toHaveBeenCalledTimes(1);
    await hear(0.9);
    expect(connection.score).not.toHaveBeenCalled();
    expect(detectorOptions.onFrame).not.toHaveBeenCalled();
  });

  it("reports the first frame the engine worker cannot score, once, and scores nothing after it", async () => {
    const { deps, detectorOptions, connection, hear } = harness();
    const lost = new Error("The speech engine worker is gone");
    connection.score.mockRejectedValue(lost);
    const detector = await createSpeechDetector(detectorOptions, deps);
    await detector.start();
    await hear(0.9, 0.9, 0.9);
    expect(detectorOptions.onFailure).toHaveBeenCalledTimes(1);
    expect(detectorOptions.onFailure).toHaveBeenCalledWith(lost);
    expect(connection.score).toHaveBeenCalledTimes(1);
    expect(detectorOptions.onFrame).not.toHaveBeenCalled();
  });

  it("fails to load, opening no context, when the engine worker cannot load the detector's model", async () => {
    const { deps, detectorOptions, contexts } = harness({ openError: new Error("model missing") });
    await expect(createSpeechDetector(detectorOptions, deps)).rejects.toThrow("model missing");
    expect(contexts).toEqual([]);
  });

  it("lets the worker's detector go when the audio context cannot be made", async () => {
    const { deps, detectorOptions, connection } = harness({ contextError: new Error("no audio") });
    await expect(createSpeechDetector(detectorOptions, deps)).rejects.toThrow("no audio");
    expect(connection.close).toHaveBeenCalledTimes(1);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  EngineLoadError,
  EngineWorkerLostError,
  connectEngineWorker,
  engineWorkerName,
  isEngineWorkerShared,
} from "./workerClient";
import type { EngineWorkerClientOptions, EngineWorkerPort } from "./workerClient";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

class FakePort implements EngineWorkerPort {
  readonly sent: { message: PageMessage; transfer: Transferable[] | undefined }[] = [];
  onmessage: ((event: MessageEvent<WorkerMessage>) => void) | null = null;
  onmessageerror: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  postMessage(message: PageMessage, transfer?: Transferable[]): void {
    this.sent.push({ message, transfer });
  }
  answer(message: WorkerMessage): void {
    this.onmessage?.({ data: message } as MessageEvent<WorkerMessage>);
  }
}

const ASSET_BASE = "https://chat.test/assets/voice/";

function connect(options: EngineWorkerClientOptions = {}) {
  const port = new FakePort();
  const client = connectEngineWorker("moonshine-base", ASSET_BASE, () => port, options);
  return { port, client };
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the engine worker client", () => {
  it("asks for the engine and resolves once the worker says ready, reporting progress", async () => {
    const { port, client } = connect();
    const progress: [number, number][] = [];
    const load = client.load((loaded, total) => progress.push([loaded, total]));
    expect(port.sent[0].message).toEqual({ type: "load", engineId: "moonshine-base", assetBase: ASSET_BASE });
    port.answer({ type: "progress", loadedBytes: 10, totalBytes: 100 });
    port.answer({ type: "ready", engineId: "moonshine-base" });
    await expect(load).resolves.toBeUndefined();
    expect(progress).toEqual([[10, 100]]);
  });

  it("rejects a load the worker could not do, naming the file when a download failed", async () => {
    const { port, client } = connect();
    const load = client.load(() => undefined);
    port.answer({
      type: "load-error",
      message: "config.json does not match its pinned SHA-256",
      filePath: "config.json",
    });
    const error = await load.catch((e: unknown) => e);
    expect(error).toBeInstanceOf(EngineLoadError);
    expect((error as EngineLoadError).filePath).toBe("config.json");
    expect(client.isDead).toBe(false);
  });

  it("transfers the audio buffer and resolves the matching result", async () => {
    const { port, client } = connect();
    const audio = new Float32Array([1, 2, 3]);
    const buffer = audio.buffer;
    const request = client.transcribe(audio);
    const { message, transfer } = port.sent[0];
    expect(message.type).toBe("transcribe");
    expect(transfer).toEqual([buffer]);
    if (message.type !== "transcribe") throw new Error("not a transcribe");
    port.answer({ type: "result", id: message.id, text: "spoken", words: null });
    await expect(request).resolves.toEqual({ text: "spoken", words: null });
  });

  it("rejects the matching request on a transcription error without dying", async () => {
    const { port, client } = connect();
    const request = client.transcribe(new Float32Array(4));
    const message = port.sent[0].message;
    if (message.type !== "transcribe") throw new Error("not a transcribe");
    port.answer({ type: "transcribe-error", id: message.id, message: "decode failed" });
    await expect(request).rejects.toThrow("decode failed");
    expect(client.isDead).toBe(false);
  });

  it("takes the worker for dead when a job goes unanswered, failing it and everything after", async () => {
    const { client } = connect({ transcribeTimeoutMs: 1000 });
    const request = client.transcribe(new Float32Array(4));
    const settledFirst = request.catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(1000);
    expect(await settledFirst).toBeInstanceOf(EngineWorkerLostError);
    expect(client.isDead).toBe(true);
    await expect(client.transcribe(new Float32Array(4))).rejects.toBeInstanceOf(EngineWorkerLostError);
    await expect(client.load(() => undefined)).rejects.toBeInstanceOf(EngineWorkerLostError);
  });

  it("takes a load that goes quiet for a lost worker, but not one that keeps reporting", async () => {
    const { port, client } = connect({ loadStallTimeoutMs: 1000 });
    const load = client.load(() => undefined);
    const settled = load.catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(900);
    port.answer({ type: "progress", loadedBytes: 1, totalBytes: 2 });
    await vi.advanceTimersByTimeAsync(900);
    port.answer({ type: "loading" });
    await vi.advanceTimersByTimeAsync(900);
    expect(client.isDead).toBe(false);
    await vi.advanceTimersByTimeAsync(200);
    expect(await settled).toBeInstanceOf(EngineWorkerLostError);
    expect(client.isDead).toBe(true);
  });

  it("dies on the worker's own error, failing what is pending", async () => {
    const { port, client } = connect();
    const load = client.load(() => undefined);
    port.onerror?.({ message: "boom" } as ErrorEvent);
    await expect(load).rejects.toThrow("boom");
    expect(client.isDead).toBe(true);
  });

  it("tells its listeners when the worker released the engine, and names the worker for the engine", () => {
    const { port, client } = connect();
    const listener = vi.fn();
    client.onUnloaded(listener);
    port.answer({ type: "unloaded" });
    expect(listener).toHaveBeenCalledTimes(1);
    expect(engineWorkerName("moonshine-base")).toBe("workspace-voice:moonshine-base");
  });

  it("fails what is pending when disposed", async () => {
    const { client } = connect();
    const request = client.transcribe(new Float32Array(4));
    client.dispose();
    await expect(request).rejects.toBeInstanceOf(EngineWorkerLostError);
  });

  it("hands its listeners every message the worker sends, after acting on it", () => {
    const { port, client } = connect();
    const heard: string[] = [];
    client.onUnloaded(() => heard.push("acted on unloaded"));
    client.onMessage((message) => heard.push(message.type));
    port.answer({ type: "hello", loaded: null });
    // A load another page asked for is told to this port too.
    port.answer({ type: "progress", loadedBytes: 1, totalBytes: 2 });
    port.answer({ type: "unloaded" });
    expect(heard).toEqual(["hello", "progress", "acted on unloaded", "unloaded"]);
  });

  it("takes a hello for neither the answer to a load nor word of one", async () => {
    const { port, client } = connect({ loadStallTimeoutMs: 1000 });
    const load = client.load(() => undefined);
    let isSettled = false;
    const settle = (): void => {
      isSettled = true;
    };
    load.then(settle, settle);
    await vi.advanceTimersByTimeAsync(900);
    port.answer({ type: "hello", loaded: { engineId: "moonshine-base" } });
    await vi.advanceTimersByTimeAsync(99);
    expect(isSettled).toBe(false);
    expect(client.isDead).toBe(false);
    // The stall falls due when it would have without the hello.
    await vi.advanceTimersByTimeAsync(1);
    expect(client.isDead).toBe(true);
    await expect(load).rejects.toBeInstanceOf(EngineWorkerLostError);
  });

  it("tells its listeners once when the worker is taken for lost: a stall, an unanswered job, its own error", async () => {
    const stalled = connect({ loadStallTimeoutMs: 1000 });
    const onStalled = vi.fn();
    stalled.client.onLost(onStalled);
    const load = stalled.client.load(() => undefined).catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(1000);
    expect(await load).toBeInstanceOf(EngineWorkerLostError);
    expect(onStalled).toHaveBeenCalledTimes(1);

    const unanswered = connect({ transcribeTimeoutMs: 1000 });
    const onUnanswered = vi.fn();
    unanswered.client.onLost(onUnanswered);
    const job = unanswered.client.transcribe(new Float32Array(4)).catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(1000);
    expect(await job).toBeInstanceOf(EngineWorkerLostError);
    expect(onUnanswered).toHaveBeenCalledTimes(1);

    // The client is dead by the time it tells, so a listener that connects again does not get this one back.
    const failed = connect();
    const deadWhenTold: boolean[] = [];
    failed.client.onLost(() => deadWhenTold.push(failed.client.isDead));
    failed.port.onerror?.({ message: "boom" } as ErrorEvent);
    failed.port.onerror?.({ message: "boom again" } as ErrorEvent);
    expect(deadWhenTold).toEqual([true]);
  });

  it("fails the unanswered job even when a listener told of the loss throws", async () => {
    const { client } = connect({ transcribeTimeoutMs: 1000 });
    client.onLost(() => {
      throw new Error("a listener failed");
    });
    let outcome: unknown = "unsettled";
    client.transcribe(new Float32Array(4)).catch((error: unknown) => {
      outcome = error;
    });
    await vi.advanceTimersByTimeAsync(1000).catch(() => undefined);
    await vi.advanceTimersByTimeAsync(0);
    expect(outcome).toBeInstanceOf(EngineWorkerLostError);
    expect(client.isDead).toBe(true);
  });

  it("tells no one of a loss when the page itself lets go, whatever the worker does after", () => {
    const { port, client } = connect();
    const onLost = vi.fn();
    client.onLost(onLost);
    client.dispose();
    port.onerror?.({ message: "boom" } as ErrorEvent);
    expect(client.isDead).toBe(true);
    expect(onLost).not.toHaveBeenCalled();
  });

  it("finds the worker shared only where the realm has SharedWorker", () => {
    expect(isEngineWorkerShared()).toBe(false);
    vi.stubGlobal("SharedWorker", class {});
    expect(isEngineWorkerShared()).toBe(true);
  });
});

describe("a voice detector on the engine worker", () => {
  async function openDetector(options: EngineWorkerClientOptions = {}) {
    const { port, client } = connect(options);
    const opening = client.openDetector();
    expect(port.sent[0].message).toEqual({ type: "detector-open", id: 1, assetBase: ASSET_BASE });
    port.answer({ type: "detector-result", id: 1, speechProbability: null });
    return { port, client, detector: await opening };
  }

  it("is opened on the page's port, then scores a copy of each frame, transferred, by the detector's id", async () => {
    const { port, detector } = await openDetector();
    const frame = new Float32Array([0.5, 0.25]);
    const scored = detector.score(frame);
    const sent = port.sent[1];
    expect(sent.message).toMatchObject({ type: "detector-score", id: 2, detectorId: 1 });
    const message = sent.message as Extract<PageMessage, { type: "detector-score" }>;
    expect(sent.transfer).toEqual([message.frame]);
    expect(Array.from(new Float32Array(message.frame))).toEqual([0.5, 0.25]);
    // The caller's frame is its own still: the detector keeps each frame after scoring it.
    expect(frame.length).toBe(2);
    port.answer({ type: "detector-result", id: 2, speechProbability: 0.875 });
    await expect(scored).resolves.toBe(0.875);
    detector.reset();
    detector.close();
    expect(port.sent.slice(2).map((entry) => entry.message)).toEqual([
      { type: "detector-reset", detectorId: 1 },
      { type: "detector-close", detectorId: 1 },
    ]);
  });

  it("rejects an open the worker could not do", async () => {
    const { port, client } = connect();
    const opening = client.openDetector();
    port.answer({ type: "detector-error", id: 1, message: "silero_vad_v5.onnx: 404" });
    await expect(opening).rejects.toThrow("silero_vad_v5.onnx: 404");
    expect(client.isDead).toBe(false);
  });

  it("takes the worker for lost when a frame goes unanswered, and fails the frame", async () => {
    const { client, detector } = await openDetector({ transcribeTimeoutMs: 1000 });
    const lost = vi.fn();
    client.onLost(lost);
    const scored = detector.score(new Float32Array(512));
    vi.advanceTimersByTime(1000);
    await expect(scored).rejects.toBeInstanceOf(EngineWorkerLostError);
    expect(lost).toHaveBeenCalledTimes(1);
    await expect(client.openDetector()).rejects.toBeInstanceOf(EngineWorkerLostError);
  });
});

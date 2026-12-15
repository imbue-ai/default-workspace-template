/**
 * A page's handle on the engine worker (``workerProtocol.ts``): connect to the workspace's worker for an engine,
 * ask for the engine to be loaded, and send it audio one job at a time. The worker is a SharedWorker, so every
 * chat page of the workspace reaches the same loaded model; where the browser has none (Chrome on Android), each
 * page owns a dedicated worker instead, and only a page that dictates loads one. What the worker says on the port,
 * and its loss, are also handed to listeners, which is how the page's speech models (``speechModel.ts``) follow a
 * model another page loaded. The page's voice detector scores its frames through the same port, on the same runtime.
 */

import type { EngineId } from "./engines";
import type { TranscriptionResult } from "./speechEngine";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

/** The part of a MessagePort (or a dedicated Worker) the client uses; ``onerror`` is the worker's own, for a
 *  script that fails to load or an error nothing in it caught. */
export interface EngineWorkerPort {
  postMessage(message: PageMessage, transfer?: Transferable[]): void;
  onmessage: ((event: MessageEvent<WorkerMessage>) => void) | null;
  onmessageerror?: ((event: MessageEvent) => void) | null;
  onerror?: ((event: ErrorEvent) => void) | null;
}

export type PortFactory = (engineId: EngineId) => EngineWorkerPort;

/** The worker went away mid-job: nothing answered. The client is dead; the next start connects again. */
export class EngineWorkerLostError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "EngineWorkerLostError";
  }
}

export class EngineLoadError extends Error {
  readonly filePath: string | null;

  constructor(message: string, filePath: string | null) {
    super(message);
    this.name = "EngineLoadError";
    this.filePath = filePath;
  }
}

/** A voice detector's model, held for one detector by the engine worker. */
export interface DetectorConnection {
  /** The probability that ``frame`` (512 samples at 16 kHz) is speech; the frame is copied, not taken. */
  score(frame: Float32Array): Promise<number>;
  /** Forget what was heard so far; frames scored after this start fresh. */
  reset(): void;
  close(): void;
}

export interface EngineWorkerClient {
  readonly engineId: EngineId;
  readonly isDead: boolean;
  /** Have the worker load the engine (a download the first time); resolves once it is loaded. */
  load(onProgress: (loadedBytes: number, totalBytes: number) => void): Promise<void>;
  transcribe(audio: Float32Array): Promise<TranscriptionResult>;
  /** Have the worker load the voice detector's model (on the speech model's runtime) and hold a detector. */
  openDetector(): Promise<DetectorConnection>;
  /** Called when the worker let the engine go. */
  onUnloaded(listener: () => void): void;
  /** Called with every message the worker sends this port, after the client has acted on it; among them what
   *  the worker holds as the port connects, and each step of a load, which it tells every port whoever asked. */
  onMessage(listener: (message: WorkerMessage) => void): void;
  /** Called once, the client already dead, when the worker is taken for lost (a load gone quiet, a job
   *  unanswered, the worker's own error); never for the page's own ``dispose``. */
  onLost(listener: () => void): void;
  /** Stop listening to the worker; pending jobs fail as lost. */
  dispose(): void;
}

export interface EngineWorkerClientOptions {
  /** How long a job may go unanswered before the worker is taken for dead. Inference on a slow machine can take
   *  longer than the audio it covers, so this is generous. */
  transcribeTimeoutMs?: number;
  /** How long a load may go without a word from the worker (a download's progress, the engine loading, ready)
   *  before the worker is taken for dead. */
  loadStallTimeoutMs?: number;
}

export const DEFAULT_TRANSCRIBE_TIMEOUT_MS = 120_000;
export const DEFAULT_LOAD_STALL_TIMEOUT_MS = 180_000;

/** A request to the worker awaiting the answer it is told by its id. */
interface PendingRequest<T> {
  resolve(answer: T): void;
  reject(error: Error): void;
  timer: ReturnType<typeof setTimeout>;
}

interface PendingLoad {
  resolve(): void;
  reject(error: Error): void;
  onProgress(loadedBytes: number, totalBytes: number): void;
}

export function connectEngineWorker(
  engineId: EngineId,
  assetBase: string,
  createPort: PortFactory,
  options: EngineWorkerClientOptions = {},
): EngineWorkerClient {
  const timeoutMs = options.transcribeTimeoutMs ?? DEFAULT_TRANSCRIBE_TIMEOUT_MS;
  const stallMs = options.loadStallTimeoutMs ?? DEFAULT_LOAD_STALL_TIMEOUT_MS;
  const port = createPort(engineId);
  const pending = new Map<number, PendingRequest<TranscriptionResult>>();
  const pendingDetector = new Map<number, PendingRequest<number | null>>();
  const unloadedListeners: (() => void)[] = [];
  const messageListeners: ((message: WorkerMessage) => void)[] = [];
  const lostListeners: (() => void)[] = [];
  let pendingLoads: PendingLoad[] = [];
  let stallTimer: ReturnType<typeof setTimeout> | null = null;
  let nextId = 0;
  let isDead = false;

  const clearStallTimer = (): void => {
    if (stallTimer !== null) clearTimeout(stallTimer);
    stallTimer = null;
  };

  const die = (error: Error): void => {
    if (isDead) return;
    isDead = true;
    clearStallTimer();
    for (const requests of [pending, pendingDetector]) {
      for (const request of requests.values()) {
        clearTimeout(request.timer);
        request.reject(error);
      }
      requests.clear();
    }
    for (const load of pendingLoads) load.reject(error);
    pendingLoads = [];
    port.onmessage = null;
  };

  /** The worker went from under the page, which is told after what was pending has failed. */
  const lose = (message: string): void => {
    if (isDead) return;
    die(new EngineWorkerLostError(message));
    for (const listener of lostListeners) listener();
  };

  // A load that has gone quiet is a worker that is gone: one that never started, or one that died downloading.
  const armStallTimer = (): void => {
    clearStallTimer();
    if (pendingLoads.length === 0) return;
    stallTimer = setTimeout(() => lose("The speech engine stopped answering"), stallMs);
  };

  const settleLoads = (settle: (load: PendingLoad) => void): void => {
    const loads = pendingLoads;
    pendingLoads = [];
    clearStallTimer();
    for (const load of loads) settle(load);
  };

  /** The request the worker answered by ``id``, no longer pending; undefined when none is. */
  const take = <T>(answers: Map<number, PendingRequest<T>>, id: number): PendingRequest<T> | undefined => {
    const answered = answers.get(id);
    if (answered === undefined) return undefined;
    answers.delete(id);
    clearTimeout(answered.timer);
    return answered;
  };

  port.onmessage = (event) => {
    const message = event.data;
    switch (message.type) {
      case "progress":
        armStallTimer();
        for (const load of pendingLoads) load.onProgress(message.loadedBytes, message.totalBytes);
        break;
      case "loading":
        armStallTimer();
        break;
      case "ready":
        settleLoads((load) => load.resolve());
        break;
      case "load-error":
        settleLoads((load) => load.reject(new EngineLoadError(message.message, message.filePath)));
        break;
      case "unloaded":
        for (const listener of unloadedListeners) listener();
        break;
      case "result":
        take(pending, message.id)?.resolve({ text: message.text, words: message.words });
        break;
      case "transcribe-error":
        take(pending, message.id)?.reject(new Error(message.message));
        break;
      case "detector-result":
        take(pendingDetector, message.id)?.resolve(message.speechProbability);
        break;
      case "detector-error":
        take(pendingDetector, message.id)?.reject(new Error(message.message));
        break;
    }
    for (const listener of messageListeners) listener(message);
  };
  port.onmessageerror = () => lose("The speech engine sent something unreadable");
  port.onerror = (event) => lose(event.message || "The speech engine worker failed");

  /** Post a request and answer what the worker answers it with; ``post`` is given the request's id. */
  const request = <T>(answers: Map<number, PendingRequest<T>>, post: (id: number) => void): Promise<T> => {
    if (isDead) return Promise.reject(new EngineWorkerLostError("The speech engine worker is gone"));
    nextId += 1;
    const id = nextId;
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        answers.delete(id);
        // Ahead of the page being told of the loss, so a listener that fails cannot leave the request unanswered.
        reject(new EngineWorkerLostError("The speech engine stopped answering"));
        lose("The speech engine stopped answering");
      }, timeoutMs);
      answers.set(id, { resolve, reject, timer });
      post(id);
    });
  };

  return {
    engineId,
    get isDead() {
      return isDead;
    },
    load(onProgress) {
      if (isDead) return Promise.reject(new EngineWorkerLostError("The speech engine worker is gone"));
      return new Promise<void>((resolve, reject) => {
        pendingLoads.push({ resolve, reject, onProgress });
        armStallTimer();
        port.postMessage({ type: "load", engineId, assetBase });
      });
    },
    transcribe(audio) {
      return request(pending, (id) => {
        // The buffer moves to the worker rather than being copied; the caller's view is spent.
        port.postMessage({ type: "transcribe", id, audio: audio.buffer as ArrayBuffer }, [
          audio.buffer as ArrayBuffer,
        ]);
      });
    },
    async openDetector() {
      let detectorId = 0;
      await request(pendingDetector, (id) => {
        detectorId = id;
        port.postMessage({ type: "detector-open", id, assetBase });
      });
      return {
        async score(frame) {
          const copy = frame.slice();
          const probability = await request(pendingDetector, (id) =>
            port.postMessage({ type: "detector-score", id, detectorId, frame: copy.buffer }, [copy.buffer]),
          );
          if (probability === null) throw new Error("The voice detector answered a frame without a probability");
          return probability;
        },
        reset() {
          if (!isDead) port.postMessage({ type: "detector-reset", detectorId });
        },
        close() {
          if (!isDead) port.postMessage({ type: "detector-close", detectorId });
        },
      };
    },
    onUnloaded(listener) {
      unloadedListeners.push(listener);
    },
    onMessage(listener) {
      messageListeners.push(listener);
    },
    onLost(listener) {
      lostListeners.push(listener);
    },
    dispose() {
      die(new EngineWorkerLostError("The page let go of the speech engine"));
    },
  };
}

/** The worker's name: one per workspace origin and engine, so every page shares one loaded model. */
export function engineWorkerName(engineId: EngineId): string {
  return `workspace-voice:${engineId}`;
}

/** Whether the engine worker is one every page of the workspace shares, rather than one of the page's own. */
export function isEngineWorkerShared(): boolean {
  return typeof SharedWorker === "function";
}

/** The page's port to the workspace's engine worker: a SharedWorker where the browser has them, else a worker of
 *  the page's own. The worker's URL is a literal here so the bundler emits it as a chunk of its own. A shared
 *  worker's errors arrive on the worker and its messages on its port, so the two are folded into one port. */
export function openEngineWorkerPort(engineId: EngineId): EngineWorkerPort {
  if (isEngineWorkerShared()) {
    const worker = new SharedWorker(new URL("./engineWorker.ts", import.meta.url), {
      type: "module",
      name: engineWorkerName(engineId),
    });
    const folded: EngineWorkerPort = {
      postMessage: (message, transfer) => worker.port.postMessage(message, transfer ?? []),
      onmessage: null,
      onmessageerror: null,
      onerror: null,
    };
    worker.port.onmessage = (event) => folded.onmessage?.(event);
    worker.port.onmessageerror = (event) => folded.onmessageerror?.(event);
    worker.onerror = (event) => folded.onerror?.(event);
    worker.port.start();
    return folded;
  }
  return new Worker(new URL("./engineWorker.ts", import.meta.url), { type: "module" });
}

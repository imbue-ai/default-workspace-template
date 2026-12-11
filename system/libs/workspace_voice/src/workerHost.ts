/**
 * The engine worker's side of the protocol (``workerProtocol.ts``): it holds one loaded engine for every page of
 * the workspace that connects, gets the engine's pinned files (from the store the last load kept them in, else
 * downloaded and kept), and transcribes one job at a time in the order jobs arrive. The engine stays loaded for as
 * long as the worker lives, which is as long as a page of the workspace is open: the user's device has the memory,
 * and a reload would cost the wait. It also scores the frames of every page's voice detector, on the same runtime,
 * in a lane of their own so a frame waits for no queued transcription. Pure of the worker scope: ``engineWorker.ts``
 * wires ports to it, and the engine loader, the detector's model loader and the store are injected.
 */

import { downloadPinnedFiles, ModelDownloadError, describeError } from "./download";
import type { EngineSpec } from "./engines";
import { engineFileUrlPrefix, engineSpec, pinnedFileUrl } from "./engines";
import type { PinnedFileStore } from "./fileStore";
import { defaultPinnedFileStore } from "./fileStore";
import type { DetectorModel } from "./sileroModel";
import type { SpeechEngine } from "./speechEngine";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

/** What a port is to the host: somewhere to post answers. */
export interface HostPort {
  postMessage(message: WorkerMessage): void;
}

export type EngineLoader = (
  spec: EngineSpec,
  files: Map<string, ArrayBuffer>,
  options: { assetBase: string },
) => Promise<SpeechEngine>;

export interface WorkerHostOptions {
  loadEngine: EngineLoader;
  loadDetectorModel(assetBase: string): Promise<DetectorModel>;
  download?: typeof downloadPinnedFiles;
  /** Where the checked files are kept between loads; this realm's Cache Storage unless given. */
  store?: PinnedFileStore;
}

interface LoadedEngine {
  spec: EngineSpec;
  instance: SpeechEngine;
}

export interface WorkerHost {
  /** Register a port and tell it what the worker already holds; answers the handler for its messages. */
  connect(port: HostPort): (message: PageMessage) => Promise<void>;
}

export function createWorkerHost(options: WorkerHostOptions): WorkerHost {
  const download = options.download ?? downloadPinnedFiles;
  const store = options.store ?? defaultPinnedFileStore();
  const ports = new Set<HostPort>();
  let loaded: LoadedEngine | null = null;
  let loading: { engineId: string; promise: Promise<LoadedEngine> } | null = null;
  // One job at a time, in arrival order across every port.
  let lane: Promise<unknown> = Promise.resolve();
  let detectorModel: Promise<DetectorModel> | null = null;
  let detectorLane: Promise<unknown> = Promise.resolve();

  const broadcast = (message: WorkerMessage): void => {
    for (const port of ports) port.postMessage(message);
  };

  const unload = async (): Promise<void> => {
    const current = loaded;
    if (current === null) return;
    loaded = null;
    broadcast({ type: "unloaded" });
    try {
      await current.instance.dispose();
    } catch (error) {
      console.warn(`The speech engine could not be released cleanly: ${describeError(error)}`);
    }
  };

  const load = async (engineId: string, assetBase: string): Promise<LoadedEngine> => {
    const spec = engineSpec(engineId);
    if (loaded !== null) await unload();
    const files = await download(spec, spec.files, {
      store,
      onProgress: (loadedBytes, totalBytes) => broadcast({ type: "progress", loadedBytes, totalBytes }),
    });
    broadcast({ type: "loading" });
    const instance = await options.loadEngine(spec, files, { assetBase });
    // The store keeps the engine's files at the commit the registry pins, and drops any others it holds.
    await store.prune(engineFileUrlPrefix(spec), new Set(spec.files.map((file) => pinnedFileUrl(spec, file))));
    return { spec, instance };
  };

  const handleLoad = async (port: HostPort, message: Extract<PageMessage, { type: "load" }>): Promise<void> => {
    if (loaded !== null && loaded.spec.id === message.engineId) {
      port.postMessage({ type: "ready", engineId: loaded.spec.id });
      return;
    }
    if (loading !== null && loading.engineId === message.engineId) {
      // The answer reaches every port when the load in flight settles.
      return;
    }
    const promise = load(message.engineId, message.assetBase);
    loading = { engineId: message.engineId, promise };
    try {
      loaded = await promise;
      broadcast({ type: "ready", engineId: loaded.spec.id });
    } catch (error) {
      broadcast({
        type: "load-error",
        message: describeError(error),
        filePath: error instanceof ModelDownloadError ? error.file.path : null,
      });
    } finally {
      if (loading?.promise === promise) loading = null;
    }
  };

  const handleTranscribe = (port: HostPort, message: Extract<PageMessage, { type: "transcribe" }>): Promise<void> => {
    const job = async (): Promise<void> => {
      const engine = loaded;
      if (engine === null) {
        port.postMessage({ type: "transcribe-error", id: message.id, message: "The speech engine is not loaded" });
        return;
      }
      try {
        const result = await engine.instance.transcribe(new Float32Array(message.audio));
        port.postMessage({ type: "result", id: message.id, text: result.text, words: result.words });
      } catch (error) {
        port.postMessage({ type: "transcribe-error", id: message.id, message: describeError(error) });
      }
    };
    const next = lane.then(job, job);
    lane = next;
    return next;
  };

  const loadDetectorModel = (assetBase: string): Promise<DetectorModel> => {
    if (detectorModel === null) {
      const promise = options.loadDetectorModel(assetBase);
      detectorModel = promise;
      // A failed load is tried again by the next detector.
      promise.catch(() => {
        if (detectorModel === promise) detectorModel = null;
      });
    }
    return detectorModel;
  };

  const handleDetectorMessage = (
    port: HostPort,
    detectors: Map<number, unknown>,
    message: Extract<PageMessage, { type: `detector-${string}` }>,
  ): Promise<void> => {
    switch (message.type) {
      case "detector-open":
        return loadDetectorModel(message.assetBase).then(
          (model) => {
            detectors.set(message.id, model.newState());
            port.postMessage({ type: "detector-result", id: message.id, speechProbability: null });
          },
          (error: unknown) =>
            port.postMessage({ type: "detector-error", id: message.id, message: describeError(error) }),
        );
      case "detector-score": {
        const job = async (): Promise<void> => {
          const state = detectors.get(message.detectorId);
          const model = detectorModel === null ? null : await detectorModel;
          if (state === undefined || model === null) {
            port.postMessage({ type: "detector-error", id: message.id, message: "The voice detector is not open" });
            return;
          }
          try {
            const speechProbability = await model.score(state, new Float32Array(message.frame));
            port.postMessage({ type: "detector-result", id: message.id, speechProbability });
          } catch (error) {
            port.postMessage({ type: "detector-error", id: message.id, message: describeError(error) });
          }
        };
        const next = detectorLane.then(job, job);
        detectorLane = next;
        return next;
      }
      case "detector-reset": {
        const reset = async (): Promise<void> => {
          if (!detectors.has(message.detectorId) || detectorModel === null) return;
          detectors.set(message.detectorId, (await detectorModel).newState());
        };
        // In the lane, so it lands between the frames before it and the frames after it.
        const next = detectorLane.then(reset, reset);
        detectorLane = next;
        return next;
      }
      case "detector-close":
        detectors.delete(message.detectorId);
        return Promise.resolve();
    }
  };

  return {
    connect(port) {
      ports.add(port);
      const detectors = new Map<number, unknown>();
      port.postMessage({
        type: "hello",
        loaded: loaded === null ? null : { engineId: loaded.spec.id },
      });
      return (message) => {
        switch (message.type) {
          case "load":
            return handleLoad(port, message);
          case "transcribe":
            return handleTranscribe(port, message);
          case "detector-open":
          case "detector-score":
          case "detector-reset":
          case "detector-close":
            return handleDetectorMessage(port, detectors, message);
        }
      };
    },
  };
}

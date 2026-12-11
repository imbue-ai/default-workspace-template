/**
 * The messages between a page and the engine worker (the workspace-voice-input spec, D6): one worker per
 * workspace and engine, which every chat page connects to, holding the one loaded model.
 */

import type { EngineId } from "./engines";
import type { TimedWord } from "./speechEngine";

export type EngineLoadState = "unloaded" | "downloading" | "loading" | "ready";

export type PageMessage =
  /** Load the engine unless it is loaded: download its files and say when it is ready. */
  | { type: "load"; engineId: EngineId; assetBase: string }
  /** Transcribe 16 kHz mono samples; ``audio`` is transferred, not copied. */
  | { type: "transcribe"; id: number; audio: ArrayBuffer }
  /** Start a voice detector for this port: load the detector's model on the worker's runtime unless loaded. */
  | { type: "detector-open"; id: number; assetBase: string }
  /** Score one 512-sample 16 kHz frame on detector ``detectorId``; ``frame`` is transferred. */
  | { type: "detector-score"; id: number; detectorId: number; frame: ArrayBuffer }
  /** Forget what detector ``detectorId`` heard: the next frame starts a fresh stretch of audio. */
  | { type: "detector-reset"; detectorId: number }
  | { type: "detector-close"; detectorId: number };

export type WorkerMessage =
  /** What a port is told as it connects: the engine the worker already holds, or null. */
  | { type: "hello"; loaded: { engineId: EngineId } | null }
  | { type: "progress"; loadedBytes: number; totalBytes: number }
  /** The files are down and checked; the engine is loading, which reports no progress. */
  | { type: "loading" }
  | { type: "ready"; engineId: EngineId }
  /** The load failed; ``filePath`` names the file when a download did. */
  | { type: "load-error"; message: string; filePath: string | null }
  /** The engine was let go, for another to load in its place. */
  | { type: "unloaded" }
  | { type: "result"; id: number; text: string; words: readonly TimedWord[] | null }
  | { type: "transcribe-error"; id: number; message: string }
  /** Answers ``detector-open`` and ``detector-score`` (whose ``speechProbability`` it carries) by their ``id``. */
  | { type: "detector-result"; id: number; speechProbability: number | null }
  | { type: "detector-error"; id: number; message: string };

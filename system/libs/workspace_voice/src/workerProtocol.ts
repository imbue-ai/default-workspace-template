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
  | { type: "transcribe"; id: number; audio: ArrayBuffer };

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
  | { type: "transcribe-error"; id: number; message: string };

/** The version of these messages, which a page tells anything outside itself that offers to speak them (an
 *  embedding app's speech service, ``studioVoice.ts``). Raise it with any change that something built for the
 *  version before could not serve. */
export const ENGINE_PROTOCOL_VERSION = 1;

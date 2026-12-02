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

type Fields = Record<string, unknown>;

function isFields(value: unknown): value is Fields {
  return typeof value === "object" && value !== null;
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isTimedWord(value: unknown): boolean {
  return isFields(value) && typeof value.text === "string" && isCount(value.startSeconds) && isCount(value.endSeconds);
}

// One check per message, keyed by its type, so a message added above does not compile until it has one here.
const WORKER_MESSAGE_CHECKS: { readonly [Type in WorkerMessage["type"]]: (fields: Fields) => boolean } = {
  hello: ({ loaded }) => loaded === null || (isFields(loaded) && typeof loaded.engineId === "string"),
  progress: ({ loadedBytes, totalBytes }) => isCount(loadedBytes) && isCount(totalBytes),
  loading: () => true,
  ready: ({ engineId }) => typeof engineId === "string",
  "load-error": ({ message, filePath }) =>
    typeof message === "string" && (filePath === null || typeof filePath === "string"),
  unloaded: () => true,
  result: ({ id, text, words }) =>
    isCount(id) && typeof text === "string" && (words === null || (Array.isArray(words) && words.every(isTimedWord))),
  "transcribe-error": ({ id, message }) => isCount(id) && typeof message === "string",
};

/** Whether ``value`` is one of the worker's messages, whole: for a sender outside the page's own build. */
export function isWorkerMessage(value: unknown): value is WorkerMessage {
  if (!isFields(value)) return false;
  const fields = value;
  const { type } = fields;
  if (typeof type !== "string" || !Object.prototype.hasOwnProperty.call(WORKER_MESSAGE_CHECKS, type)) return false;
  return WORKER_MESSAGE_CHECKS[type as WorkerMessage["type"]](fields);
}

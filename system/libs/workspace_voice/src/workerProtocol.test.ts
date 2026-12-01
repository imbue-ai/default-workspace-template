import { describe, expect, it } from "vitest";
import { ENGINE_PROTOCOL_VERSION, isWorkerMessage } from "./workerProtocol";
import type { WorkerMessage } from "./workerProtocol";

const WELL_FORMED: WorkerMessage[] = [
  { type: "hello", loaded: null },
  { type: "hello", loaded: { engineId: "moonshine-base" } },
  { type: "progress", loadedBytes: 0, totalBytes: 100 },
  { type: "loading" },
  { type: "ready", engineId: "moonshine-base" },
  { type: "load-error", message: "no", filePath: null },
  { type: "load-error", message: "no", filePath: "config.json" },
  { type: "unloaded" },
  { type: "result", id: 1, text: "", words: null },
  { type: "result", id: 2, text: "hello", words: [{ text: "hello", startSeconds: 0, endSeconds: 0.4 }] },
  { type: "transcribe-error", id: 3, message: "no" },
];

describe("the engine protocol", () => {
  it("is version 1, and knows each of its worker's messages when it sees one", () => {
    expect(ENGINE_PROTOCOL_VERSION).toBe(1);
    for (const message of WELL_FORMED) expect(isWorkerMessage(message), JSON.stringify(message)).toBe(true);
  });
});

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

  it("takes nothing else for one: another type, no type, or a field that is missing or of the wrong kind", () => {
    const malformed: unknown[] = [
      null,
      undefined,
      "ready",
      42,
      [],
      {},
      { type: 7 },
      { type: "load", engineId: "moonshine-base", assetBase: "" },
      { type: "toString" },
      { type: "hello" },
      { type: "hello", loaded: {} },
      { type: "hello", loaded: { engineId: 3 } },
      { type: "progress", loadedBytes: "1", totalBytes: 2 },
      { type: "progress", loadedBytes: 1 },
      { type: "progress", loadedBytes: Number.NaN, totalBytes: 2 },
      { type: "ready" },
      { type: "load-error", message: "no" },
      { type: "load-error", message: 5, filePath: null },
      { type: "load-error", message: "no", filePath: 5 },
      { type: "result", id: "1", text: "", words: null },
      { type: "result", id: 1, text: 7, words: null },
      { type: "result", id: 1, text: "" },
      { type: "result", id: 1, text: "", words: "hello" },
      { type: "result", id: 1, text: "", words: [{ text: "hello" }] },
      { type: "result", id: 1, text: "", words: [null] },
      { type: "transcribe-error", id: 1 },
      { type: "transcribe-error", message: "no" },
    ];
    for (const value of malformed) expect(isWorkerMessage(value), JSON.stringify(value)).toBe(false);
  });
});

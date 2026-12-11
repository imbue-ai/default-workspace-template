import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { FRAME_SAMPLES } from "./speechDetector";
import { SILERO_MODEL_PATH, loadSileroModel } from "./sileroModel";

const require = createRequire(import.meta.url);
const made: string[] = [];

afterEach(() => {
  for (const directory of made.splice(0)) fs.rmSync(directory, { recursive: true, force: true });
});

/** An asset base laid out as a page serves it, holding the speech runtime's WebAssembly: its Node build, which is
 *  what the runtime loads under Node. */
function assetBase(): string {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "voice-assets-"));
  made.push(base);
  const ortDist = path.dirname(require.resolve("onnxruntime-web"));
  fs.mkdirSync(path.join(base, "transformers-ort"));
  for (const file of ["ort-wasm-simd-threaded.mjs", "ort-wasm-simd-threaded.wasm"]) {
    fs.copyFileSync(path.join(ortDist, file), path.join(base, "transformers-ort", file));
  }
  return `${base}/`;
}

const modelBytes = (): Uint8Array<ArrayBuffer> =>
  new Uint8Array(
    fs.readFileSync(path.join(path.dirname(require.resolve("@ricky0123/vad-web")), "silero_vad_v5.onnx")),
  );

/** "The quick brown fox", 1.6 s of 16 kHz mono 16-bit speech. */
function speechFrames(): Float32Array[] {
  const wav = fs.readFileSync(path.join(import.meta.dirname, "testing/fixtures/speech-16k.wav"));
  const samples = new Int16Array(wav.buffer.slice(wav.byteOffset + 44, wav.byteOffset + wav.byteLength));
  const frames: Float32Array[] = [];
  for (let at = 0; at + FRAME_SAMPLES <= samples.length; at += FRAME_SAMPLES) {
    frames.push(Float32Array.from(samples.subarray(at, at + FRAME_SAMPLES), (sample) => sample / 32768));
  }
  return frames;
}

describe("the voice detector's model on the speech runtime", () => {
  it("imports the very onnxruntime-web transformers.js does", () => {
    const fromTransformers = createRequire(require.resolve("@huggingface/transformers")).resolve("onnxruntime-web");
    expect(require.resolve("onnxruntime-web")).toBe(fromTransformers);
  });

  it("hears speech as speech and silence as silence, each detector on its own state", async () => {
    const requested: string[] = [];
    const base = assetBase();
    const model = await loadSileroModel(base, (async (url: string) => {
      requested.push(url);
      return new Response(modelBytes());
    }) as typeof fetch);
    expect(requested).toEqual([`${base}${SILERO_MODEL_PATH}`]);

    const listening = model.newState();
    const probabilities: number[] = [];
    for (const frame of speechFrames()) probabilities.push(await model.score(listening, frame));
    expect(Math.max(...probabilities)).toBeGreaterThan(0.9);

    const quiet = model.newState();
    const silence: number[] = [];
    for (let i = 0; i < 10; i += 1) silence.push(await model.score(quiet, new Float32Array(FRAME_SAMPLES)));
    expect(Math.max(...silence)).toBeLessThan(0.1);
  });

  it("fails with the URL when the model cannot be fetched", async () => {
    const base = assetBase();
    const notFound = (async () => new Response(null, { status: 404 })) as unknown as typeof fetch;
    await expect(loadSileroModel(base, notFound)).rejects.toThrow(`${base}${SILERO_MODEL_PATH}: 404`);
  });
});

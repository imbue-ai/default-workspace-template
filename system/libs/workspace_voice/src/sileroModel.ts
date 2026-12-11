/**
 * The voice detector's model, Silero VAD v5, run in the engine worker on the speech runtime's own ONNX Runtime (the
 * one transformers.js imports), so a workspace starts one WebAssembly runtime for dictation rather than one for the
 * speech model and another for the detector. One session serves every detector; each keeps its own recurrent state.
 * Imported by the worker alone.
 */

import * as ort from "onnxruntime-web";
import { configureSpeechRuntime } from "./speechRuntime";

export const SILERO_MODEL_PATH = "vad/silero_vad_v5.onnx";

// Silero v5 reads the 64 samples before each frame with it, as silero-vad's own wrapper feeds it.
const CONTEXT_SAMPLES = 64;
const STATE_DIMS = [2, 1, 128];

/** What one Silero detector carries from frame to frame. */
interface SileroState {
  state: ort.Tensor;
  context: Float32Array;
}

/** A detector model; ``State`` is what one detector carries from frame to frame. */
export interface DetectorModel<State = unknown> {
  newState(): State;
  /** The probability that ``frame`` (512 samples at 16 kHz) is speech; advances ``state``. */
  score(state: State, frame: Float32Array): Promise<number>;
}

function zeroState(): SileroState {
  return {
    state: new ort.Tensor("float32", new Float32Array(256), STATE_DIMS),
    context: new Float32Array(CONTEXT_SAMPLES),
  };
}

export async function loadSileroModel(
  assetBase: string,
  fetchModel: typeof fetch = fetch,
): Promise<DetectorModel<SileroState>> {
  configureSpeechRuntime(ort.env.wasm, assetBase);
  const url = `${assetBase}${SILERO_MODEL_PATH}`;
  const response = await fetchModel(url);
  if (!response.ok) throw new Error(`The voice detector's model could not be fetched from ${url}: ${response.status}`);
  const session = await ort.InferenceSession.create(new Uint8Array(await response.arrayBuffer()), {
    executionProviders: ["wasm"],
  });
  const sampleRate = new ort.Tensor("int64", BigInt64Array.from([16000n]), [1]);
  return {
    newState: zeroState,
    async score(detector, frame) {
      const input = new Float32Array(CONTEXT_SAMPLES + frame.length);
      input.set(detector.context, 0);
      input.set(frame, CONTEXT_SAMPLES);
      detector.context = frame.slice(-CONTEXT_SAMPLES);
      const out = await session.run({
        input: new ort.Tensor("float32", input, [1, input.length]),
        state: detector.state,
        sr: sampleRate,
      });
      const next = out["stateN"];
      const probability = out["output"]?.data[0];
      if (next === undefined || typeof probability !== "number") {
        throw new Error("The voice detector's model answered without a state or a probability");
      }
      detector.state = next;
      return probability;
    },
  };
}

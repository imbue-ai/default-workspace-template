/**
 * The settings the speech runtime's ONNX Runtime starts with. The speech model and the voice detector both run on
 * it in the engine worker, and it starts once, with whatever settings it has when the first of them loads, so both
 * set the same ones.
 */

export interface RuntimeWasmFlags {
  wasmPaths?: unknown;
  numThreads?: number;
  proxy?: boolean;
}

export function configureSpeechRuntime(wasm: RuntimeWasmFlags, assetBase: string): void {
  wasm.wasmPaths = `${assetBase}transformers-ort/`;
  // Nothing isolates the page cross-origin, so there is no SharedArrayBuffer for a second thread.
  wasm.numThreads = 1;
  wasm.proxy = false;
}

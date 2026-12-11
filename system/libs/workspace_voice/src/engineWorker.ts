/**
 * The engine worker's entry: a SharedWorker (one per workspace origin and engine) or, where the browser has
 * none, a dedicated worker, wired to the host in ``workerHost.ts``. Only this file and what it imports run in
 * the worker; it is the one place the speech runtime is imported, for the speech model and the voice detector alike.
 */

import { loadSileroModel } from "./sileroModel";
import { loadTransformersEngine } from "./transformersEngine";
import { capSharedWasmMemory } from "./wasmMemory";
import type { HostPort } from "./workerHost";
import { createWorkerHost } from "./workerHost";
import type { PageMessage } from "./workerProtocol";

export interface ConnectablePort extends HostPort {
  onmessage: ((event: MessageEvent<PageMessage>) => void) | null;
  start?(): void;
}

// The worker libs' types clash with the DOM's program-wide, so the scope is duck-typed, as Sculptor's worker is.
export interface WorkerScopeLike {
  onconnect?: ((event: { ports: ConnectablePort[] }) => void) | null;
  onmessage: ((event: MessageEvent<PageMessage>) => void) | null;
  postMessage?(message: unknown): void;
  window?: unknown;
}

capSharedWasmMemory();
const host = createWorkerHost({
  loadEngine: loadTransformersEngine,
  loadDetectorModel: (assetBase) => loadSileroModel(assetBase),
});

function attach(port: ConnectablePort): void {
  const handle = host.connect(port);
  port.onmessage = (event) => void handle(event.data);
  port.start?.();
}

/** Wire ``scope`` up as the worker it is: a shared one takes each page's port as it connects, a dedicated one is
 *  its page's port itself; a window (a test importing this module) is neither. */
export function attachWorkerScope(scope: WorkerScopeLike): void {
  if (typeof scope.window !== "undefined") return;
  if ("onconnect" in scope) {
    scope.onconnect = (event) => attach(event.ports[0]);
  } else if (typeof scope.postMessage === "function") {
    attach(scope as ConnectablePort);
  }
}

attachWorkerScope(globalThis as unknown as WorkerScopeLike);

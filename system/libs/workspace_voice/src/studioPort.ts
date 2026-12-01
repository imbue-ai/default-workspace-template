/**
 * A port to a speech engine reached over the studio voice bridge (``studioBridge.ts``), in the shape the engine
 * worker's client already speaks to (``workerClient.ts``), so nothing above the port knows the engine is not a
 * worker of the page's own.
 */

import type { StudioVoiceBridge, StudioVoiceRequest } from "./studioBridge";
import type { EngineWorkerPort } from "./workerClient";
import type { WorkerMessage } from "./workerProtocol";

export function openStudioVoicePort(bridge: StudioVoiceBridge, request: StudioVoiceRequest): EngineWorkerPort {
  const port: EngineWorkerPort = {
    postMessage: () => undefined,
    onmessage: null,
    onmessageerror: null,
    onerror: null,
  };
  const hear = (message: unknown): void => {
    port.onmessage?.({ data: message } as MessageEvent<WorkerMessage>);
  };
  // A turn later, so the port's owner has put its handlers on before anything can reach them.
  void Promise.resolve().then(() => bridge.connect(request, hear, () => undefined));
  return port;
}

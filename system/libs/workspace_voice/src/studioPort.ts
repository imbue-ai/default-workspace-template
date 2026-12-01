/**
 * A port to a speech engine reached over the studio voice bridge (``studioBridge.ts``), in the shape the engine
 * worker's client already speaks to (``workerClient.ts``), so nothing above the port knows the engine is not a
 * worker of the page's own.
 */

import type { StudioVoiceBridge, StudioVoiceConnection, StudioVoiceRequest } from "./studioBridge";
import type { EngineWorkerPort } from "./workerClient";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

export function openStudioVoicePort(bridge: StudioVoiceBridge, request: StudioVoiceRequest): EngineWorkerPort {
  let connection: StudioVoiceConnection | null = null;
  // What the page posted before the connection was made, in order.
  let waiting: PageMessage[] = [];

  const port: EngineWorkerPort = {
    // The transfer list is the page's word that it is done with a buffer. The bridge copies what it is handed
    // and moves nothing, so the list has nothing to do here.
    postMessage: (message) => {
      if (connection === null) waiting.push(message);
      else connection.post(message);
    },
    onmessage: null,
    onmessageerror: null,
    onerror: null,
  };
  const hear = (message: unknown): void => {
    port.onmessage?.({ data: message } as MessageEvent<WorkerMessage>);
  };
  // A turn later, so the port's owner has put its handlers on before anything can reach them.
  void Promise.resolve()
    .then(() => bridge.connect(request, hear, () => undefined))
    .then((answer) => {
      if (!answer.ok) return;
      connection = answer;
      const posted = waiting;
      waiting = [];
      for (const message of posted) answer.post(message);
    });
  return port;
}

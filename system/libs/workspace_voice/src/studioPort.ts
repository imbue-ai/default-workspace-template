/**
 * A port to a speech engine reached over the studio voice bridge (``studioBridge.ts``), in the shape the engine
 * worker's client already speaks to (``workerClient.ts``), so nothing above the port knows the engine is not a
 * worker of the page's own. Everything that can go wrong with the connection is told as the port's own error,
 * which the client takes for a lost worker.
 */

import type { StudioVoiceBridge, StudioVoiceConnection, StudioVoiceRequest } from "./studioBridge";
import type { EngineWorkerPort } from "./workerClient";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

export function openStudioVoicePort(bridge: StudioVoiceBridge, request: StudioVoiceRequest): EngineWorkerPort {
  let connection: StudioVoiceConnection | null = null;
  // What the page posted before the connection was made, in order.
  let waiting: PageMessage[] = [];
  let isOver = false;

  const port: EngineWorkerPort = {
    // The transfer list is the page's word that it is done with a buffer. The bridge copies what it is handed
    // and moves nothing, so the list has nothing to do here.
    postMessage: (message) => {
      if (isOver) return;
      if (connection === null) waiting.push(message);
      else connection.post(message);
    },
    onmessage: null,
    onmessageerror: null,
    onerror: null,
  };

  const fail = (message: string): void => {
    if (isOver) return;
    isOver = true;
    waiting = [];
    port.onerror?.({ message } as ErrorEvent);
  };

  const hear = (message: unknown): void => {
    if (isOver) return;
    port.onmessage?.({ data: message } as MessageEvent<WorkerMessage>);
  };

  // A turn later, so the port's owner has put its handlers on before anything can reach them.
  void Promise.resolve()
    .then(() => bridge.connect(request, hear, () => undefined))
    .then((answer) => {
      if (!answer.ok) {
        fail(`The speech service refused the connection (${answer.reason})`);
        return;
      }
      connection = answer;
      const posted = waiting;
      waiting = [];
      for (const message of posted) answer.post(message);
    });
  return port;
}

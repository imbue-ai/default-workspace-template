/**
 * A port to a speech engine reached over the studio voice bridge (``studioBridge.ts``), in the shape the engine
 * worker's client already speaks to (``workerClient.ts``), so nothing above the port knows the engine is not a
 * worker of the page's own. Everything that can go wrong with the connection is told as the port's own error,
 * which the client takes for a lost worker.
 */

import { describeError } from "./download";
import type { StudioVoiceBridge, StudioVoiceConnection, StudioVoiceRefusal, StudioVoiceRequest } from "./studioBridge";
import type { EngineWorkerPort } from "./workerClient";
import { isWorkerMessage } from "./workerProtocol";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

/** What the app answered a ``connect`` with, or null for an answer that is neither a connection nor a refusal. */
function readConnectAnswer(answer: unknown): StudioVoiceConnection | StudioVoiceRefusal | null {
  if (typeof answer !== "object" || answer === null) return null;
  const { ok, reason, post, close } = answer as Record<string, unknown>;
  if (ok === false) return { ok, reason: typeof reason === "string" ? reason : "no reason given" };
  if (ok !== true || typeof post !== "function" || typeof close !== "function") return null;
  return answer as StudioVoiceConnection;
}

export interface StudioVoicePortOptions {
  /** How long the app has to answer the connect before it is taken for unreachable. */
  connectTimeoutMs?: number;
}

export const STUDIO_CONNECT_TIMEOUT_MS = 10_000;

export function openStudioVoicePort(
  bridge: StudioVoiceBridge,
  request: StudioVoiceRequest,
  options: StudioVoicePortOptions = {},
): EngineWorkerPort {
  let connection: StudioVoiceConnection | null = null;
  // What the page posted before the connection was made, in order.
  let waiting: PageMessage[] = [];
  let isOver = false;
  // Nothing else ends a port whose connect is never answered when no load is waiting on it.
  let connectTimer: ReturnType<typeof setTimeout> | null = setTimeout(
    () => fail("The speech service did not answer the connection"),
    options.connectTimeoutMs ?? STUDIO_CONNECT_TIMEOUT_MS,
  );
  const stopConnectTimer = (): void => {
    if (connectTimer !== null) clearTimeout(connectTimer);
    connectTimer = null;
  };

  /** Hand ``message`` to the bridge, which copies it; one it cannot copy (audio already moved to a worker, for
   *  one) ends the port rather than throwing at the page. */
  const send = (open: StudioVoiceConnection, message: PageMessage): void => {
    try {
      open.post(message);
    } catch (error) {
      fail(`The speech service could not be sent a message (${describeError(error)})`);
    }
  };

  const port: EngineWorkerPort = {
    // The transfer list is the page's word that it is done with a buffer. The bridge copies what it is handed
    // and moves nothing, so the list has nothing to do here, and the buffer stays whole on the page.
    postMessage: (message) => {
      if (isOver) return;
      if (connection === null) waiting.push(message);
      else send(connection, message);
    },
    onmessage: null,
    onmessageerror: null,
    onerror: null,
    close: () => end(),
  };

  const end = (): void => {
    isOver = true;
    stopConnectTimer();
    waiting = [];
    const open = connection;
    connection = null;
    try {
      open?.close();
    } catch (error) {
      console.warn(`The speech service's connection could not be closed: ${describeError(error)}`);
    }
  };

  const fail = (message: string): void => {
    if (isOver) return;
    end();
    port.onerror?.({ message } as ErrorEvent);
  };

  const hear = (message: unknown): void => {
    if (isOver) return;
    if (!isWorkerMessage(message)) {
      fail("The speech service sent something unreadable");
      return;
    }
    port.onmessage?.({ data: message } as MessageEvent<WorkerMessage>);
  };

  const hearClose = (reason: unknown): void => {
    fail(`The speech service closed the connection (${typeof reason === "string" ? reason : "no reason given"})`);
  };

  // A turn later, so the port's owner has put its handlers on before anything can reach them.
  void Promise.resolve()
    .then(() => bridge.connect(request, hear, hearClose))
    .then(
      (raw: unknown) => {
        stopConnectTimer();
        const answer = readConnectAnswer(raw);
        if (answer === null) {
          fail("The speech service answered the connection with something unreadable");
          return;
        }
        if (!answer.ok) {
          fail(`The speech service refused the connection (${answer.reason})`);
          return;
        }
        connection = answer;
        // The port ended while the app was still answering: the connection it made is let go.
        if (isOver) {
          end();
          return;
        }
        const posted = waiting;
        waiting = [];
        for (const message of posted) {
          if (isOver) return;
          send(answer, message);
        }
      },
      (error: unknown) => fail(`The speech service could not be reached (${describeError(error)})`),
    );
  return port;
}

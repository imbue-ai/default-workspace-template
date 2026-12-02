/**
 * A port to a speech engine reached over the studio voice bridge (``studioBridge.ts``), in the shape the engine
 * worker's client already speaks to (``workerClient.ts``), so nothing above the port knows the engine is not a
 * worker of the page's own. Everything that can go wrong with the connection is told as the port's own error,
 * which the client takes for a lost worker.
 */

import { describeError } from "./download";
import type { StudioVoiceBridge, StudioVoiceConnection, StudioVoiceRefusal, StudioVoiceRequest } from "./studioBridge";
import { MadeEnginePort } from "./workerClient";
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
  /** How long the service has, once the app has made the connection, to say its first word on it. */
  firstMessageTimeoutMs?: number;
}

export const STUDIO_CONNECT_TIMEOUT_MS = 10_000;
export const STUDIO_FIRST_MESSAGE_TIMEOUT_MS = 10_000;

export function openStudioVoicePort(
  bridge: StudioVoiceBridge,
  request: StudioVoiceRequest,
  options: StudioVoicePortOptions = {},
): EngineWorkerPort {
  let connection: StudioVoiceConnection | null = null;
  // What the page posted before the connection was made, in order.
  let waiting: PageMessage[] = [];
  let isOver = false;
  let hasServiceSpoken = false;
  // What ends a port that nothing else would: an app that never answers the connect, and then a service that
  // never says its first word. The app answers before its service has started, so only that word shows it did,
  // and a load would otherwise wait out its whole stall on a service that is not there.
  let startTimer: ReturnType<typeof setTimeout> | null = null;
  const stopStartTimer = (): void => {
    if (startTimer !== null) clearTimeout(startTimer);
    startTimer = null;
  };
  const failUnlessWithin = (ms: number, failure: string): void => {
    stopStartTimer();
    startTimer = setTimeout(() => fail(failure), ms);
  };
  failUnlessWithin(
    options.connectTimeoutMs ?? STUDIO_CONNECT_TIMEOUT_MS,
    "The speech service did not answer the connection",
  );

  /** Hand ``message`` to the bridge, which copies it; one it cannot copy (audio already moved to a worker, for
   *  one) ends the port rather than throwing at the page. */
  const send = (open: StudioVoiceConnection, message: PageMessage): void => {
    try {
      open.post(message);
    } catch (error) {
      fail(`The speech service could not be sent a message (${describeError(error)})`);
    }
  };

  // A ``MadeEnginePort`` and not an object literal with its handlers born null: a build deleted the two calls on
  // such a literal's handlers below, and this port then heard nothing (see the class, in ``workerClient.ts``).
  const port = new MadeEnginePort(
    // The transfer list is the page's word that it is done with a buffer. The bridge copies what it is handed
    // and moves nothing, so the list has nothing to do here, and the buffer stays whole on the page.
    (message) => {
      if (isOver) return;
      if (connection === null) waiting.push(message);
      else send(connection, message);
    },
    () => end(),
  );

  const end = (): void => {
    isOver = true;
    stopStartTimer();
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
    if (!hasServiceSpoken) {
      hasServiceSpoken = true;
      // A word that outruns the app's answer leaves the answer still to be waited for.
      if (connection !== null) stopStartTimer();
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
        stopStartTimer();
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
        if (!hasServiceSpoken) {
          failUnlessWithin(
            options.firstMessageTimeoutMs ?? STUDIO_FIRST_MESSAGE_TIMEOUT_MS,
            "The speech service said nothing on the connection",
          );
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

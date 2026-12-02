/**
 * A speech engine an embedding app hosts and offers the page (the studio voice service design in the mngr
 * repository), reached with the embed contract's eight voice messages (contract v21). The page sends and hears
 * them through functions its app hands in (``StudioVoiceChannel``: the chat's ``sendToEmbedder`` and
 * ``setEmbedderMessageHandler``) and calls no ``postMessage`` for them itself. Each ask carries an id the page
 * draws, the relays above the page deliver it only the answers to its own ids, and the link here tells its
 * connections apart by them. A connection carries the engine worker's own messages (``workerProtocol.ts``), and a
 * port over one has the shape the worker's client already speaks to (``workerClient.ts``), so nothing above the port
 * knows the engine is not a worker of the page's own. Everything that can go wrong with a connection is told as the
 * port's own error, which the client takes for a lost worker.
 */

import { describeError } from "./download";
import { MadeEnginePort } from "./workerClient";
import type { EngineWorkerPort } from "./workerClient";
import { isWorkerMessage } from "./workerProtocol";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

export interface StudioVoiceRequest {
  /** The version of the engine protocol the page speaks. */
  readonly protocol: number;
  /** The engine the page would otherwise run itself, as its own registry pins it. */
  readonly engine: { readonly id: string; readonly repo: string; readonly commit: string };
}

export type StudioVoiceOffer =
  | {
      readonly offered: true;
      /** The version of the engine protocol the app would speak. */
      readonly protocol: number;
      /** Whether the app holds the engine that would serve this page, loaded. */
      readonly isLoaded: boolean;
      /** The bytes the app would have to download before it could first transcribe. */
      readonly downloadBytes: number;
    }
  | { readonly offered: false; readonly reason: string };

/** The eight voice message types, as the embed contract names them. */
export interface StudioVoiceMessageTypes {
  readonly describe: string;
  readonly connect: string;
  readonly send: string;
  readonly close: string;
  readonly offer: string;
  readonly connected: string;
  readonly message: string;
  readonly closed: string;
}

type Message = Record<string, unknown>;

/** How the page reaches the app: the contract's types, and its app's ways to send and to hear them. */
export interface StudioVoiceChannel {
  readonly types: StudioVoiceMessageTypes;
  /** Sends one message to the embedding app. */
  send(type: string, payload: Message): void;
  /** Registers the one handler for a type of the app's messages, replacing any before it. */
  setHandler(type: string, handler: (message: Message) => void): void;
}

/** What the page's app hands its speech models (``offerStudioVoice`` in ``speechModel.ts``). */
export interface StudioVoiceAccess {
  readonly channel: StudioVoiceChannel;
  /** Whether the app has said it offers its service, and the contract module the page was built with knows the
   *  voice types. A page can learn it late: the chrome says what it can do only once the workspace is up. */
  isOffered(): boolean;
  /** Have ``listener`` called when ``isOffered`` turns true. */
  onOffered(listener: () => void): void;
}

/** What the app answered a connect with. */
export type StudioVoiceConnectAnswer = { readonly ok: true } | { readonly ok: false; readonly reason: string };

export interface StudioVoiceConnectionHandlers {
  onAnswer(answer: StudioVoiceConnectAnswer): void;
  onMessage(message: unknown): void;
  onClose(reason: string): void;
}

export interface StudioVoiceConnection {
  /** Sends one engine-protocol message on the connection; throws where the message cannot be copied. */
  send(message: PageMessage): void;
  /** Tells the app the page is done with the connection, and hears nothing more of it. */
  close(): void;
}

export interface StudioVoiceLink {
  /** Ask whether the app would serve the page: its offer as sent, or null for none within ``timeoutMs``. Asking
   *  starts nothing in the app. */
  describe(request: StudioVoiceRequest, timeoutMs: number): Promise<unknown>;
  /** Open a connection: the app's answer, the service's messages and the app's end of it come to ``handlers``
   *  until the page closes it. Throws where the ask cannot be sent. */
  connect(request: StudioVoiceRequest, handlers: StudioVoiceConnectionHandlers): StudioVoiceConnection;
}

/** 128 random bits in hex: what the contract takes for a voice id. */
function drawVoiceId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function reasonOf(value: unknown): string {
  return typeof value === "string" ? value : "no reason given";
}

function linkStudioVoice(channel: StudioVoiceChannel): StudioVoiceLink {
  const { types } = channel;
  const describes = new Map<string, (offer: unknown) => void>();
  const connections = new Map<string, StudioVoiceConnectionHandlers>();

  channel.setHandler(types.offer, (message) => {
    const callId = String(message.callId);
    const answer = describes.get(callId);
    describes.delete(callId);
    answer?.(message.offer);
  });
  channel.setHandler(types.connected, (message) => {
    const connectionId = String(message.connectionId);
    const handlers = connections.get(connectionId);
    if (handlers === undefined) return;
    if (message.ok === true) {
      handlers.onAnswer({ ok: true });
    } else {
      connections.delete(connectionId);
      handlers.onAnswer({ ok: false, reason: reasonOf(message.reason) });
    }
  });
  channel.setHandler(types.message, (message) =>
    connections.get(String(message.connectionId))?.onMessage(message.message),
  );
  channel.setHandler(types.closed, (message) => {
    const connectionId = String(message.connectionId);
    const handlers = connections.get(connectionId);
    connections.delete(connectionId);
    handlers?.onClose(reasonOf(message.reason));
  });

  return {
    describe: (request, timeoutMs) =>
      new Promise((resolve) => {
        const callId = drawVoiceId();
        const timer = setTimeout(() => {
          describes.delete(callId);
          resolve(null);
        }, timeoutMs);
        describes.set(callId, (offer) => {
          clearTimeout(timer);
          resolve(offer);
        });
        try {
          channel.send(types.describe, { callId, request });
        } catch {
          describes.delete(callId);
          clearTimeout(timer);
          resolve(null);
        }
      }),
    connect: (request, handlers) => {
      const connectionId = drawVoiceId();
      connections.set(connectionId, handlers);
      try {
        channel.send(types.connect, { connectionId, request });
      } catch (error) {
        connections.delete(connectionId);
        throw error;
      }
      let isClosed = false;
      return {
        send: (message) => channel.send(types.send, { connectionId, message }),
        close: () => {
          if (isClosed) return;
          isClosed = true;
          connections.delete(connectionId);
          channel.send(types.close, { connectionId });
        },
      };
    },
  };
}

// One link per channel: each registers the channel's one handler of each answer type.
const linkByChannel = new WeakMap<StudioVoiceChannel, StudioVoiceLink>();

/** The page's link to the app over ``channel``, made at its first use. */
export function studioVoiceLinkOf(channel: StudioVoiceChannel): StudioVoiceLink {
  let link = linkByChannel.get(channel);
  if (link === undefined) {
    link = linkStudioVoice(channel);
    linkByChannel.set(channel, link);
  }
  return link;
}

export interface StudioVoicePortOptions {
  /** How long the app has to answer the connect before it is taken for unreachable. */
  connectTimeoutMs?: number;
  /** How long the service has, once the app has answered, to say its first word on the connection. */
  firstMessageTimeoutMs?: number;
}

export const STUDIO_CONNECT_TIMEOUT_MS = 10_000;
export const STUDIO_FIRST_MESSAGE_TIMEOUT_MS = 10_000;

export function openStudioVoicePort(
  link: StudioVoiceLink,
  request: StudioVoiceRequest,
  options: StudioVoicePortOptions = {},
): EngineWorkerPort {
  let connection: StudioVoiceConnection | null = null;
  let isAnswered = false;
  // What the page posted before the app answered, in order.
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

  /** Send ``message``, which every hop copies; one that cannot be copied (audio already moved to a worker, for one)
   *  ends the port rather than throwing at the page. */
  const send = (open: StudioVoiceConnection, message: PageMessage): void => {
    try {
      open.send(message);
    } catch (error) {
      fail(`The speech service could not be sent a message (${describeError(error)})`);
    }
  };

  // A ``MadeEnginePort`` and not an object literal with its handlers born null: a build deleted the two calls on
  // such a literal's handlers below, and this port then heard nothing (see the class, in ``workerClient.ts``).
  const port = new MadeEnginePort(
    // The transfer list is the page's word that it is done with a buffer. Every hop copies what it is handed and
    // moves nothing, so the list has nothing to do here, and the buffer stays whole on the page.
    (message) => {
      if (isOver) return;
      if (connection === null || !isAnswered) waiting.push(message);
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
      if (isAnswered) stopStartTimer();
    }
    port.onmessage?.({ data: message } as MessageEvent<WorkerMessage>);
  };

  const hearAnswer = (answer: StudioVoiceConnectAnswer): void => {
    if (isOver || connection === null) return;
    stopStartTimer();
    if (!answer.ok) {
      fail(`The speech service refused the connection (${answer.reason})`);
      return;
    }
    isAnswered = true;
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
      send(connection, message);
    }
  };

  const hearClose = (reason: string): void => fail(`The speech service closed the connection (${reason})`);

  // A turn later, so the port's owner has put its handlers on before anything can reach them.
  void Promise.resolve().then(() => {
    if (isOver) return;
    try {
      connection = link.connect(request, { onAnswer: hearAnswer, onMessage: hear, onClose: hearClose });
    } catch (error) {
      fail(`The speech service could not be reached (${describeError(error)})`);
    }
  });
  return port;
}

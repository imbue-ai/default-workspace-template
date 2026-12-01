/**
 * A studio voice bridge for tests (``studioBridge.ts``): it records what a page asks of it, and the test answers
 * as the embedding app would, each ``describe`` and each ``connect`` in its own time.
 */

import type {
  StudioVoiceBridge,
  StudioVoiceConnection,
  StudioVoiceOffer,
  StudioVoiceRefusal,
  StudioVoiceRequest,
} from "../studioBridge";

/** One ``connect`` a page made: what it asked for, and the app's end of it. */
export interface FakeStudioConnect {
  readonly request: StudioVoiceRequest;
  /** Every message the page posted once connected, in order. */
  readonly posted: unknown[];
  /** Whether the page closed the connection. */
  isClosedByPage: boolean;
  /** The app accepts: the page's messages reach ``posted`` from here on. */
  accept(): void;
  /** The app answers ``connect`` with ``answer``, whatever it is. */
  answer(answer: unknown): void;
  refuse(reason: string): void;
  /** The ``connect`` call itself fails. */
  reject(error: Error): void;
  /** The service says ``message`` to the page. */
  say(message: unknown): void;
  /** The app ends the connection. */
  close(reason: string): void;
}

export interface FakeStudioDescribe {
  readonly request: StudioVoiceRequest;
  /** The app answers ``describe`` with ``answer``, whatever it is. */
  answer(answer: unknown): void;
  reject(error: Error): void;
}

export interface FakeStudioBridge {
  readonly bridge: StudioVoiceBridge;
  readonly describes: FakeStudioDescribe[];
  readonly connects: FakeStudioConnect[];
  /** The newest ``connect``. */
  connection(): FakeStudioConnect;
  /** The app answers every ``describe`` it has not answered, and each one after as it comes, with ``answer``:
   *  what it would say of itself until told otherwise. */
  describeAs(answer: unknown): void;
  /** The app goes back to leaving each ``describe`` for the test to answer. */
  describeByHand(): void;
}

export function fakeStudioBridge(): FakeStudioBridge {
  const describes: FakeStudioDescribe[] = [];
  const connects: FakeStudioConnect[] = [];
  const unanswered = new Set<FakeStudioDescribe>();
  let standing: { readonly answer: unknown } | null = null;
  const bridge: StudioVoiceBridge = {
    version: 1,
    describe: (request) =>
      new Promise<StudioVoiceOffer>((resolve, reject) => {
        const asked: FakeStudioDescribe = {
          request,
          answer: (answer) => {
            unanswered.delete(asked);
            resolve(answer as StudioVoiceOffer);
          },
          reject: (error) => {
            unanswered.delete(asked);
            reject(error);
          },
        };
        describes.push(asked);
        unanswered.add(asked);
        if (standing !== null) asked.answer(standing.answer);
      }),
    connect: (request, onMessage, onClose) =>
      new Promise<StudioVoiceConnection | StudioVoiceRefusal>((resolve, reject) => {
        const posted: unknown[] = [];
        const made: FakeStudioConnect = {
          request,
          posted,
          isClosedByPage: false,
          accept: () =>
            resolve({
              ok: true,
              post: (message) => void posted.push(message),
              close: () => {
                made.isClosedByPage = true;
              },
            }),
          answer: (answer) => resolve(answer as StudioVoiceConnection | StudioVoiceRefusal),
          refuse: (reason) => resolve({ ok: false, reason }),
          reject,
          say: onMessage,
          close: onClose,
        };
        connects.push(made);
      }),
  };
  return {
    bridge,
    describes,
    connects,
    connection: () => connects[connects.length - 1],
    describeAs: (answer) => {
      standing = { answer };
      for (const asked of [...unanswered]) asked.answer(answer);
    },
    describeByHand: () => {
      standing = null;
    },
  };
}

/**
 * An embedding app's speech service for tests (``studioVoice.ts``): the embed contract's voice messages as the page
 * sends them and hears them, through a channel of its own. It records what a page asks, and the test answers as the
 * app would, each describe and each connect in its own time.
 */

import type {
  StudioVoiceAccess,
  StudioVoiceChannel,
  StudioVoiceMessageTypes,
  StudioVoiceRequest,
} from "../studioVoice";

export const VOICE_TYPES: StudioVoiceMessageTypes = {
  describe: "minds:voice-describe",
  connect: "minds:voice-connect",
  send: "minds:voice-send",
  close: "minds:voice-close",
  offer: "minds:voice-offer",
  connected: "minds:voice-connected",
  message: "minds:voice-message",
  closed: "minds:voice-closed",
};

/** One connect a page made: what it asked for, and the app's end of it. */
export interface FakeStudioConnect {
  readonly connectionId: string;
  readonly request: StudioVoiceRequest;
  /** Every engine-protocol message the page sent on the connection, in order. */
  readonly posted: unknown[];
  /** Whether the page closed the connection. */
  isClosedByPage: boolean;
  /** The app accepts the connection. */
  accept(): void;
  refuse(reason: string): void;
  /** The service says ``message`` to the page. */
  say(message: unknown): void;
  /** The app ends the connection. */
  close(reason: string): void;
}

export interface FakeStudioDescribe {
  readonly callId: string;
  readonly request: StudioVoiceRequest;
  /** The app answers the describe with ``offer``, whatever it is. */
  answer(offer: unknown): void;
}

export interface FakeStudioService {
  /** What the page is handed: the channel, and the app's word that it offers the service. */
  readonly access: StudioVoiceAccess;
  /** The app's word that it offers the service arrives, late. */
  becomeOffered(): void;
  readonly channel: StudioVoiceChannel;
  readonly describes: FakeStudioDescribe[];
  readonly connects: FakeStudioConnect[];
  /** The newest connect. */
  connection(): FakeStudioConnect;
  /** The app answers every describe it has not answered, and each one after as it comes, with ``offer``: what it
   *  would say of itself until told otherwise. */
  describeAs(offer: unknown): void;
  /** The app goes back to leaving each describe for the test to answer. */
  describeByHand(): void;
}

type Message = Record<string, unknown>;

/** ``isOffered`` is whether the app has said it offers the service, as the page starts; it has unless a test says. */
export function fakeStudioService(isOffered: boolean = true): FakeStudioService {
  let isOfferedNow = isOffered;
  const offeredListeners: (() => void)[] = [];
  const describes: FakeStudioDescribe[] = [];
  const connects: FakeStudioConnect[] = [];
  const handlerByType = new Map<string, (message: Message) => void>();
  const unanswered = new Set<FakeStudioDescribe>();
  let standing: { readonly offer: unknown } | null = null;
  // As the contract's endpoint hands a page a message: its type beside its fields.
  const deliver = (type: string, fields: Message): void => handlerByType.get(type)?.({ type, ...fields });
  const connectionOf = (connectionId: unknown): FakeStudioConnect | undefined =>
    connects.find((made) => made.connectionId === connectionId);

  const channel: StudioVoiceChannel = {
    types: VOICE_TYPES,
    setHandler: (type, handler) => void handlerByType.set(type, handler),
    send: (type, payload) => {
      if (type === VOICE_TYPES.describe) {
        const callId = String(payload.callId);
        const asked: FakeStudioDescribe = {
          callId,
          request: payload.request as StudioVoiceRequest,
          answer: (offer) => {
            unanswered.delete(asked);
            deliver(VOICE_TYPES.offer, { callId, offer });
          },
        };
        describes.push(asked);
        unanswered.add(asked);
        if (standing !== null) asked.answer(standing.offer);
      } else if (type === VOICE_TYPES.connect) {
        const connectionId = String(payload.connectionId);
        const made: FakeStudioConnect = {
          connectionId,
          request: payload.request as StudioVoiceRequest,
          posted: [],
          isClosedByPage: false,
          accept: () => deliver(VOICE_TYPES.connected, { connectionId, ok: true }),
          refuse: (reason) => deliver(VOICE_TYPES.connected, { connectionId, ok: false, reason }),
          say: (message) => deliver(VOICE_TYPES.message, { connectionId, message }),
          close: (reason) => deliver(VOICE_TYPES.closed, { connectionId, reason }),
        };
        connects.push(made);
      } else if (type === VOICE_TYPES.send) {
        connectionOf(payload.connectionId)?.posted.push(payload.message);
      } else if (type === VOICE_TYPES.close) {
        const made = connectionOf(payload.connectionId);
        if (made !== undefined) made.isClosedByPage = true;
      }
    },
  };
  return {
    access: {
      channel,
      isOffered: () => isOfferedNow,
      onOffered: (listener) => void offeredListeners.push(listener),
    },
    becomeOffered: () => {
      if (isOfferedNow) return;
      isOfferedNow = true;
      for (const listener of offeredListeners) listener();
    },
    channel,
    describes,
    connects,
    connection: () => connects[connects.length - 1],
    describeAs: (offer) => {
      standing = { offer };
      for (const asked of [...unanswered]) asked.answer(offer);
    },
    describeByHand: () => {
      standing = null;
    },
  };
}

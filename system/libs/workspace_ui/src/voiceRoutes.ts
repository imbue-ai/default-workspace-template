/**
 * How a relay routes the embed contract's voice messages (contract v21; the voice-over-embed-contract design in the
 * mngr repository) between the frames under it and the frame above it. Each answer carries what a person said, so
 * it goes to the one frame that asked and to no other, where every other message from the chrome is broadcast.
 * The rules are the same at every relay, the shell's and the chat root's, so a chat page works whichever frames it.
 *
 * A frame's describe and connect name an id the page drew: the relay notes which frame drew it, and later takes a
 * send or a close for that connection only from that frame, and delivers each answer to that frame alone. This
 * module decides; the relay that holds it moves the messages.
 */

/** The eight voice message types, as the embed contract names them. */
export interface VoiceMessageTypes {
  readonly describe: string;
  readonly connect: string;
  readonly send: string;
  readonly close: string;
  readonly offer: string;
  readonly connected: string;
  readonly message: string;
  readonly closed: string;
}

/** How many ids a relay holds at once. An ask for one more takes the place of the oldest unanswered describe, and is
 *  dropped when every id is a connection's. */
export const MAX_VOICE_ROUTES = 64;

// As the contract's VOICE_ID_PATTERN: 128 random bits the page draws, in hex.
const VOICE_ID_PATTERN = /^[a-f0-9]{32}$/;

type Message = Record<string, unknown>;

interface Route<Owner> {
  readonly owner: Owner;
  readonly isConnection: boolean;
}

export interface VoiceRoutes<Owner> {
  /** Whether the relay passes up a voice ask from the child frame ``owner``; false for any other message. */
  passesUp(owner: Owner, message: Message): boolean;
  /** The child frame an answer from above is for, or null to drop it; null for any other message. */
  ownerOf(message: Message): Owner | null;
  /** ``owner`` went or loaded afresh: its ids are forgotten, and these closes are to go up for its connections. */
  release(owner: Owner): { type: string; connectionId: string }[];
  /** Whether ``type`` is one of the four a page sends. */
  isAsk(type: string): boolean;
  /** Whether ``type`` is one of the four the chrome answers with. */
  isAnswer(type: string): boolean;
}

function idOf(value: unknown): string | null {
  return typeof value === "string" && VOICE_ID_PATTERN.test(value) ? value : null;
}

export function createVoiceRoutes<Owner>(types: VoiceMessageTypes): VoiceRoutes<Owner> {
  const routes = new Map<string, Route<Owner>>();
  const asks = new Set([types.describe, types.connect, types.send, types.close]);
  const answers = new Set([types.offer, types.connected, types.message, types.closed]);

  // Full, the oldest describe still awaiting its answer gives way, since an answer that never comes would hold its
  // place for ever; a connection never does. Answers whether there is room now.
  const makeRoom = (): boolean => {
    if (routes.size < MAX_VOICE_ROUTES) return true;
    for (const [id, held] of routes) {
      if (held.isConnection) continue;
      routes.delete(id);
      return true;
    }
    return false;
  };

  // A describe or a connect: noted for its frame, unless another frame owns the id or no room can be made.
  const open = (owner: Owner, id: string | null, isConnection: boolean): boolean => {
    if (id === null) return false;
    const held = routes.get(id);
    if (held !== undefined) return held.owner === owner;
    if (!makeRoom()) return false;
    routes.set(id, { owner, isConnection });
    return true;
  };

  const connectionOwnedBy = (owner: Owner, id: string | null): boolean => {
    if (id === null) return false;
    const held = routes.get(id);
    return held !== undefined && held.isConnection && held.owner === owner;
  };

  // The frame an answer is for, forgetting the id when the answer ends its use.
  const deliverTo = (id: string | null, isConnection: boolean, isLast: boolean): Owner | null => {
    if (id === null) return null;
    const held = routes.get(id);
    if (held === undefined || held.isConnection !== isConnection) return null;
    if (isLast) routes.delete(id);
    return held.owner;
  };

  return {
    passesUp(owner, message) {
      const { type } = message;
      if (type === types.describe) return open(owner, idOf(message.callId), false);
      if (type === types.connect) return open(owner, idOf(message.connectionId), true);
      const connectionId = idOf(message.connectionId);
      if (type === types.send) return connectionOwnedBy(owner, connectionId);
      if (type === types.close) {
        if (!connectionOwnedBy(owner, connectionId)) return false;
        routes.delete(connectionId as string);
        return true;
      }
      return false;
    },
    ownerOf(message) {
      const { type } = message;
      if (type === types.offer) return deliverTo(idOf(message.callId), false, true);
      const connectionId = idOf(message.connectionId);
      if (type === types.connected) return deliverTo(connectionId, true, message.ok !== true);
      if (type === types.message) return deliverTo(connectionId, true, false);
      if (type === types.closed) return deliverTo(connectionId, true, true);
      return null;
    },
    release(owner) {
      const closes: { type: string; connectionId: string }[] = [];
      for (const [id, held] of routes) {
        if (held.owner !== owner) continue;
        routes.delete(id);
        if (held.isConnection) closes.push({ type: types.close, connectionId: id });
      }
      return closes;
    },
    isAsk: (type) => asks.has(type),
    isAnswer: (type) => answers.has(type),
  };
}

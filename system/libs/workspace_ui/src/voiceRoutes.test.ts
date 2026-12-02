import { describe, expect, it } from "vitest";
import { MAX_VOICE_ROUTES, createVoiceRoutes } from "./voiceRoutes";
import type { VoiceMessageTypes } from "./voiceRoutes";

const TYPES: VoiceMessageTypes = {
  describe: "minds:voice-describe",
  connect: "minds:voice-connect",
  send: "minds:voice-send",
  close: "minds:voice-close",
  offer: "minds:voice-offer",
  connected: "minds:voice-connected",
  message: "minds:voice-message",
  closed: "minds:voice-closed",
};

/** The nth id a page would draw: 32 lowercase hex characters. */
function voiceId(n: number): string {
  return n.toString(16).padStart(32, "0");
}

const A = "frame A";
const B = "frame B";
const ID = voiceId(1);
const OTHER_ID = voiceId(2);
const REQUEST = { protocol: 1, engine: { id: "moonshine-base", repo: "r/r", commit: "c" } };

function connected(routes: ReturnType<typeof createVoiceRoutes<string>>, owner: string, connectionId: string): void {
  expect(routes.passesUp(owner, { type: TYPES.connect, connectionId, request: REQUEST })).toBe(true);
  expect(routes.ownerOf({ type: TYPES.connected, connectionId, ok: true })).toBe(owner);
}

describe("createVoiceRoutes", () => {
  it("passes a describe up and delivers its offer to the frame that asked, once", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    expect(routes.passesUp(A, { type: TYPES.describe, callId: ID, request: REQUEST })).toBe(true);
    expect(routes.ownerOf({ type: TYPES.offer, callId: ID, offer: { offered: false, reason: "disabled" } })).toBe(A);
    expect(
      routes.ownerOf({ type: TYPES.offer, callId: ID, offer: { offered: false, reason: "disabled" } }),
    ).toBeNull();
  });

  it("delivers a connection's answers and messages to the frame that opened it, and to no other", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    connected(routes, A, ID);
    connected(routes, B, OTHER_ID);
    expect(routes.ownerOf({ type: TYPES.message, connectionId: ID, message: { type: "hello", loaded: null } })).toBe(
      A,
    );
    expect(routes.ownerOf({ type: TYPES.message, connectionId: OTHER_ID, message: { type: "loading" } })).toBe(B);
  });

  it("drops an answer for an id nobody owns", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    expect(routes.ownerOf({ type: TYPES.offer, callId: ID, offer: {} })).toBeNull();
    expect(routes.ownerOf({ type: TYPES.connected, connectionId: ID, ok: true })).toBeNull();
    expect(routes.ownerOf({ type: TYPES.message, connectionId: ID, message: {} })).toBeNull();
    expect(routes.ownerOf({ type: TYPES.closed, connectionId: ID, reason: "idle" })).toBeNull();
  });

  it("takes a send or a close for a connection only from the frame that owns it", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    connected(routes, A, ID);
    expect(routes.passesUp(B, { type: TYPES.send, connectionId: ID, message: { type: "load" } })).toBe(false);
    expect(routes.passesUp(B, { type: TYPES.close, connectionId: ID })).toBe(false);
    expect(routes.passesUp(A, { type: TYPES.send, connectionId: ID, message: { type: "load" } })).toBe(true);
    expect(routes.passesUp(A, { type: TYPES.send, connectionId: OTHER_ID, message: { type: "load" } })).toBe(false);
    expect(routes.ownerOf({ type: TYPES.message, connectionId: ID, message: { type: "loading" } })).toBe(A);
  });

  it("drops a describe or a connect under an id another frame owns", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    connected(routes, A, ID);
    expect(routes.passesUp(B, { type: TYPES.connect, connectionId: ID, request: REQUEST })).toBe(false);
    expect(routes.passesUp(B, { type: TYPES.describe, callId: ID, request: REQUEST })).toBe(false);
    expect(routes.ownerOf({ type: TYPES.message, connectionId: ID, message: { type: "loading" } })).toBe(A);
  });

  it("forgets a connection the frame closed, one the service refused, and one that was closed", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    connected(routes, A, ID);
    expect(routes.passesUp(A, { type: TYPES.close, connectionId: ID })).toBe(true);
    expect(routes.ownerOf({ type: TYPES.message, connectionId: ID, message: {} })).toBeNull();
    expect(routes.passesUp(A, { type: TYPES.close, connectionId: ID })).toBe(false);

    expect(routes.passesUp(A, { type: TYPES.connect, connectionId: OTHER_ID, request: REQUEST })).toBe(true);
    expect(
      routes.ownerOf({ type: TYPES.connected, connectionId: OTHER_ID, ok: false, reason: "shared_workspace" }),
    ).toBe(A);
    expect(routes.ownerOf({ type: TYPES.message, connectionId: OTHER_ID, message: {} })).toBeNull();

    const third = voiceId(3);
    connected(routes, A, third);
    expect(routes.ownerOf({ type: TYPES.closed, connectionId: third, reason: "service_exited" })).toBe(A);
    expect(routes.ownerOf({ type: TYPES.closed, connectionId: third, reason: "service_exited" })).toBeNull();
    expect(routes.passesUp(B, { type: TYPES.connect, connectionId: third, request: REQUEST })).toBe(true);
  });

  it("closes the connections of a frame that goes or loads afresh, and forgets its ids", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    connected(routes, A, ID);
    connected(routes, A, OTHER_ID);
    const call = voiceId(3);
    expect(routes.passesUp(A, { type: TYPES.describe, callId: call, request: REQUEST })).toBe(true);
    connected(routes, B, voiceId(4));
    expect(routes.release(A)).toEqual([
      { type: TYPES.close, connectionId: ID },
      { type: TYPES.close, connectionId: OTHER_ID },
    ]);
    expect(routes.ownerOf({ type: TYPES.message, connectionId: ID, message: {} })).toBeNull();
    expect(routes.ownerOf({ type: TYPES.offer, callId: call, offer: {} })).toBeNull();
    expect(routes.ownerOf({ type: TYPES.message, connectionId: voiceId(4), message: {} })).toBe(B);
    expect(routes.release(A)).toEqual([]);
  });

  it(`holds at most ${MAX_VOICE_ROUTES} connections, and drops an ask for one more until one is forgotten`, () => {
    const routes = createVoiceRoutes<string>(TYPES);
    expect(MAX_VOICE_ROUTES).toBe(64);
    for (let index = 0; index < MAX_VOICE_ROUTES; index += 1) {
      expect(routes.passesUp(A, { type: TYPES.connect, connectionId: voiceId(index), request: REQUEST })).toBe(true);
    }
    expect(routes.passesUp(B, { type: TYPES.connect, connectionId: voiceId(1000), request: REQUEST })).toBe(false);
    expect(routes.passesUp(B, { type: TYPES.describe, callId: voiceId(1001), request: REQUEST })).toBe(false);
    expect(routes.passesUp(A, { type: TYPES.close, connectionId: voiceId(0) })).toBe(true);
    expect(routes.passesUp(B, { type: TYPES.connect, connectionId: voiceId(1000), request: REQUEST })).toBe(true);
  });

  it("gives the oldest describe still awaiting its answer up to a new ask when full, and never a connection", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    const unanswered = voiceId(500);
    const answeredLater = voiceId(501);
    expect(routes.passesUp(A, { type: TYPES.describe, callId: unanswered, request: REQUEST })).toBe(true);
    expect(routes.passesUp(A, { type: TYPES.describe, callId: answeredLater, request: REQUEST })).toBe(true);
    for (let index = 0; index < MAX_VOICE_ROUTES - 2; index += 1) {
      expect(routes.passesUp(A, { type: TYPES.connect, connectionId: voiceId(index), request: REQUEST })).toBe(true);
    }

    expect(routes.passesUp(B, { type: TYPES.connect, connectionId: voiceId(1000), request: REQUEST })).toBe(true);
    expect(routes.ownerOf({ type: TYPES.offer, callId: unanswered, offer: {} })).toBeNull();
    expect(routes.passesUp(B, { type: TYPES.describe, callId: voiceId(1001), request: REQUEST })).toBe(true);
    expect(routes.ownerOf({ type: TYPES.offer, callId: answeredLater, offer: {} })).toBeNull();

    // Once only connections are left, none of them gives way.
    expect(routes.passesUp(B, { type: TYPES.connect, connectionId: voiceId(1002), request: REQUEST })).toBe(true);
    expect(routes.ownerOf({ type: TYPES.offer, callId: voiceId(1001), offer: {} })).toBeNull();
    expect(routes.passesUp(B, { type: TYPES.describe, callId: voiceId(1003), request: REQUEST })).toBe(false);
    expect(routes.passesUp(B, { type: TYPES.connect, connectionId: voiceId(1004), request: REQUEST })).toBe(false);
    for (let index = 0; index < MAX_VOICE_ROUTES - 2; index += 1) {
      expect(routes.ownerOf({ type: TYPES.message, connectionId: voiceId(index), message: {} })).toBe(A);
    }
  });

  it("takes nothing whose id is not 32 lowercase hex characters, and no type of another kind", () => {
    const routes = createVoiceRoutes<string>(TYPES);
    const lettered = "abcdef0123456789abcdef0123456789";
    for (const id of [lettered.toUpperCase(), lettered.slice(1), `${lettered}0`, 7, undefined, "x".repeat(10_000)]) {
      expect(routes.passesUp(A, { type: TYPES.connect, connectionId: id, request: REQUEST })).toBe(false);
      expect(routes.passesUp(A, { type: TYPES.describe, callId: id, request: REQUEST })).toBe(false);
    }
    expect(routes.passesUp(A, { type: "minds:open-help" })).toBe(false);
    expect(routes.ownerOf({ type: "minds:open-link", url: "https://example.com/" })).toBeNull();
  });
});

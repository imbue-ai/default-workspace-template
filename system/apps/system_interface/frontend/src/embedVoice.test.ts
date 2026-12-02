// @vitest-environment jsdom
//
// The embed module's voice types (contract v21): named whatever contract module the page was built with, and the
// chrome's answers kept from the observer that relays the chrome's messages to the apps registered for them, since
// an answer carries what a person said. Holds with the vendored contract of either version.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as contract from "@minds/embed-contract";
import {
  IS_VOICE_CONTRACT_KNOWN,
  VOICE_TYPES,
  isContractEmbedderMessageType,
  resetEmbedEndpointForTesting,
  setEmbedderMessageHandler,
  setEmbedderMessageObserver,
} from "@imbue/workspace-ui/src/embed";

const CONNECTION_ID = "0123456789abcdef0123456789abcdef";

function embedderSays(data: Record<string, unknown>): void {
  window.dispatchEvent(new MessageEvent("message", { data, source: window }));
}

beforeEach(() => resetEmbedEndpointForTesting());
afterEach(() => resetEmbedEndpointForTesting());

describe("the embed module's voice types", () => {
  it("names the eight as the contract does, and knows whether the contract module it was built with has them", () => {
    expect(VOICE_TYPES).toEqual({
      describe: "minds:voice-describe",
      connect: "minds:voice-connect",
      send: "minds:voice-send",
      close: "minds:voice-close",
      offer: "minds:voice-offer",
      connected: "minds:voice-connected",
      message: "minds:voice-message",
      closed: "minds:voice-closed",
    });
    expect(IS_VOICE_CONTRACT_KNOWN).toBe("VOICE_DESCRIBE" in contract);
  });

  it("counts the chrome's four answers among the contract's own types, so no app is handed one", () => {
    for (const type of [VOICE_TYPES.offer, VOICE_TYPES.connected, VOICE_TYPES.message, VOICE_TYPES.closed]) {
      expect(isContractEmbedderMessageType(type)).toBe(true);
    }
    expect(isContractEmbedderMessageType(VOICE_TYPES.describe)).toBe(false);
  });

  it("hands an answer to its type's handler alone, and never to the observer", () => {
    const handler = vi.fn();
    const observer = vi.fn();
    setEmbedderMessageHandler(VOICE_TYPES.message, handler);
    setEmbedderMessageObserver(observer);
    embedderSays({ type: VOICE_TYPES.message, connectionId: CONNECTION_ID, message: { type: "loading" } });
    embedderSays({ type: VOICE_TYPES.closed, connectionId: CONNECTION_ID, reason: "idle" });
    expect(observer).not.toHaveBeenCalled();
    expect(handler).toHaveBeenCalledTimes(IS_VOICE_CONTRACT_KNOWN ? 1 : 0);
    embedderSays({ type: "minds:close-active-tab" });
    expect(observer).toHaveBeenCalledTimes(1);
  });
});

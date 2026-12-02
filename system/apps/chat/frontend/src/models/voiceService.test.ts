import { afterEach, describe, expect, it, vi } from "vitest";

const handedIn = vi.hoisted(() => ({ access: null as unknown }));
vi.mock("@imbue/workspace-voice/src/speechModel", () => ({
  offerStudioVoice: (access: unknown) => {
    handedIn.access = access;
  },
}));

import { VOICE_TYPES, sendToEmbedder, setEmbedderMessageHandler } from "@imbue/workspace-ui/src/embed";
import {
  isStudioVoiceOffered,
  noteSpeechTranscribedByChrome,
  offerStudioVoiceToSpeechModels,
  resetSpeechTranscribedByChromeForTesting,
} from "./voiceService";

/** What the page's speech models were handed. */
function access(): {
  channel: { types: unknown; send: unknown; setHandler: unknown };
  isOffered: () => boolean;
  onOffered: (listener: () => void) => void;
} {
  return handedIn.access as ReturnType<typeof access>;
}

afterEach(() => {
  resetSpeechTranscribedByChromeForTesting();
});

describe("whether the app's speech service is offered to this page", () => {
  it("is no for a page nothing frames, and for a page built with a contract module that lacks the voice types", () => {
    noteSpeechTranscribedByChrome(true);
    expect(isStudioVoiceOffered(false, true)).toBe(false);
    expect(isStudioVoiceOffered(true, false)).toBe(false);
  });

  it("is no until the chrome says yes, which it may first say late", () => {
    expect(isStudioVoiceOffered(true, true)).toBe(false);
    noteSpeechTranscribedByChrome(false);
    expect(isStudioVoiceOffered(true, true)).toBe(false);
    noteSpeechTranscribedByChrome(true);
    expect(isStudioVoiceOffered(true, true)).toBe(true);
  });
});

describe("offerStudioVoiceToSpeechModels", () => {
  it("hands the page's speech models the embed module's voice types and its own ways to send and to hear them", () => {
    offerStudioVoiceToSpeechModels(false);
    expect(access().channel).toEqual({
      types: VOICE_TYPES,
      send: sendToEmbedder,
      setHandler: setEmbedderMessageHandler,
    });
    expect(access().isOffered()).toBe(false);
  });

  it("tells the speech models when the chrome's word turns to yes, once, and not on a yes repeated or a no", () => {
    offerStudioVoiceToSpeechModels(true, true);
    const told = vi.fn();
    access().onOffered(told);
    noteSpeechTranscribedByChrome(false);
    expect(told).not.toHaveBeenCalled();
    noteSpeechTranscribedByChrome(true);
    expect(access().isOffered()).toBe(true);
    noteSpeechTranscribedByChrome(true);
    expect(told).toHaveBeenCalledTimes(1);
  });

  it("tells the speech models nothing on a page that may not ask, whatever the chrome says", () => {
    offerStudioVoiceToSpeechModels(false, true);
    const told = vi.fn();
    access().onOffered(told);
    noteSpeechTranscribedByChrome(true);
    expect(told).not.toHaveBeenCalled();
  });
});

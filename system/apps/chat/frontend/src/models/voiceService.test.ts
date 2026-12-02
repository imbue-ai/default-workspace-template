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

afterEach(() => {
  resetSpeechTranscribedByChromeForTesting();
  vi.useRealTimers();
});

describe("whether the app's speech service is offered to this page", () => {
  it("is no at once for a page nothing frames, and for a page built with a contract module that lacks the voice types", () => {
    noteSpeechTranscribedByChrome(true);
    expect(isStudioVoiceOffered(false, true)).toBe(false);
    expect(isStudioVoiceOffered(true, false)).toBe(false);
  });

  it("is what the chrome last said, once it has said", () => {
    noteSpeechTranscribedByChrome(true);
    expect(isStudioVoiceOffered(true, true)).toBe(true);
    noteSpeechTranscribedByChrome(false);
    expect(isStudioVoiceOffered(true, true)).toBe(false);
  });

  it("waits for the chrome's word on a framed page it has not reached yet", async () => {
    const offered = isStudioVoiceOffered(true, true);
    expect(offered).toBeInstanceOf(Promise);
    noteSpeechTranscribedByChrome(true);
    expect(await offered).toBe(true);
  });

  it("is no for a framed page that hears nothing from a chrome within five seconds", async () => {
    vi.useFakeTimers();
    let answer: unknown = "waiting";
    void Promise.resolve(isStudioVoiceOffered(true, true)).then((isOffered) => {
      answer = isOffered;
    });
    await vi.advanceTimersByTimeAsync(4999);
    expect(answer).toBe("waiting");
    await vi.advanceTimersByTimeAsync(1);
    expect(answer).toBe(false);
  });
});

describe("offerStudioVoiceToSpeechModels", () => {
  it("hands the page's speech models the embed module's voice types and its own ways to send and to hear them", () => {
    offerStudioVoiceToSpeechModels(false);
    const access = handedIn.access as {
      channel: { types: unknown; send: unknown; setHandler: unknown };
      isOffered: () => unknown;
    };
    expect(access.channel).toEqual({
      types: VOICE_TYPES,
      send: sendToEmbedder,
      setHandler: setEmbedderMessageHandler,
    });
    expect(access.isOffered()).toBe(false);
  });
});

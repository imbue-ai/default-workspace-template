import { describe, expect, it, vi } from "vitest";
import { MICROPHONE_CONSTRAINTS } from "@imbue/workspace-voice/src/microphone";
import type { ChatRootEmbedApi } from "../embedApi";
import type { SpeechDetector, SpeechDetectorOptions } from "@imbue/workspace-voice/src/speechDetector";
import { createDictationDetector, openDictationMicrophone } from "./dictationRoot";

const STREAM = { id: "stream" } as unknown as MediaStream;

const DETECTOR: SpeechDetector = { start: async () => undefined, release: async () => undefined };
const DETECTOR_OPTIONS = { assetBase: "/assets/voice/" } as unknown as SpeechDetectorOptions;

function rootWith(
  openMicrophone: ChatRootEmbedApi["openMicrophone"],
  createSpeechDetector: ChatRootEmbedApi["createSpeechDetector"] = vi.fn(async () => DETECTOR),
): ChatRootEmbedApi {
  return {
    takeTranscriptSnapshot: () => null,
    chooseProviderForFirstSend: () => undefined,
    showNewChatCoachMark: () => undefined,
    openMicrophone,
    createSpeechDetector,
    noteTouched: () => undefined,
  };
}

describe("the microphone a composer's dictation listens on", () => {
  it("is opened by the chat root framing the page, so the page never asks for it itself", async () => {
    const openMicrophone = vi.fn(async () => STREAM);
    const getUserMedia = vi.fn(async () => STREAM);
    await expect(openDictationMicrophone(rootWith(openMicrophone), { getUserMedia })).resolves.toBe(STREAM);
    expect(openMicrophone).toHaveBeenCalledWith(MICROPHONE_CONSTRAINTS);
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it("is opened by the page itself where no chat root frames it", async () => {
    const getUserMedia = vi.fn(async () => STREAM);
    await expect(openDictationMicrophone(null, { getUserMedia })).resolves.toBe(STREAM);
    expect(getUserMedia).toHaveBeenCalledWith(MICROPHONE_CONSTRAINTS);
  });

  it("is opened by the page itself where the root framing it was loaded before it could open the microphone", async () => {
    const olderRoot = { ...rootWith(vi.fn()), openMicrophone: undefined } as unknown as ChatRootEmbedApi;
    const getUserMedia = vi.fn(async () => STREAM);
    await expect(openDictationMicrophone(olderRoot, { getUserMedia })).resolves.toBe(STREAM);
    expect(getUserMedia).toHaveBeenCalledWith(MICROPHONE_CONSTRAINTS);
  });

  it("carries the root's refusal to the dictation as it is", async () => {
    const denied = new DOMException("Permission denied", "NotAllowedError");
    const openMicrophone = vi.fn(async () => {
      throw denied;
    });
    await expect(openDictationMicrophone(rootWith(openMicrophone), { getUserMedia: vi.fn() })).rejects.toBe(denied);
  });
});

describe("the voice detector a composer's dictation listens through", () => {
  it("is created by the chat root framing the page, for this page, on the microphone the root opened", async () => {
    const createSpeechDetector = vi.fn(async () => DETECTOR);
    const createOwn = vi.fn(async () => DETECTOR);
    const root = rootWith(vi.fn(), createSpeechDetector);
    const page = { name: "this-page" };
    vi.stubGlobal("window", page);
    try {
      await expect(createDictationDetector(DETECTOR_OPTIONS, root, createOwn)).resolves.toBe(DETECTOR);
    } finally {
      vi.unstubAllGlobals();
    }
    expect(createSpeechDetector).toHaveBeenCalledWith(DETECTOR_OPTIONS, page);
    expect(createOwn).not.toHaveBeenCalled();
  });

  it("is created by the page itself where no chat root frames it, or the root predates creating one", async () => {
    const createOwn = vi.fn(async () => DETECTOR);
    await expect(createDictationDetector(DETECTOR_OPTIONS, null, createOwn)).resolves.toBe(DETECTOR);
    const olderRoot = { ...rootWith(vi.fn()), createSpeechDetector: undefined } as unknown as ChatRootEmbedApi;
    await expect(createDictationDetector(DETECTOR_OPTIONS, olderRoot, createOwn)).resolves.toBe(DETECTOR);
    expect(createOwn).toHaveBeenCalledTimes(2);
  });
});

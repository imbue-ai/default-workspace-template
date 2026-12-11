import { describe, expect, it, vi } from "vitest";
import { MICROPHONE_CONSTRAINTS } from "@imbue/workspace-voice/src/microphone";
import type { ChatRootEmbedApi } from "../embedApi";
import { openDictationMicrophone } from "./dictationMicrophone";

const STREAM = { id: "stream" } as unknown as MediaStream;

function rootWith(openMicrophone: ChatRootEmbedApi["openMicrophone"]): ChatRootEmbedApi {
  return {
    takeTranscriptSnapshot: () => null,
    chooseProviderForFirstSend: () => undefined,
    showNewChatCoachMark: () => undefined,
    openMicrophone,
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

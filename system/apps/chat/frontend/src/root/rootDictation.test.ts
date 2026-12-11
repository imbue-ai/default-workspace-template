import { describe, expect, it, vi } from "vitest";
import type { SpeechDetector, SpeechDetectorOptions } from "@imbue/workspace-voice/src/speechDetector";
import { createRootDictation } from "./rootDictation";

const OPTIONS = { assetBase: "/assets/voice/" } as unknown as SpeechDetectorOptions;

function fakeDetector(): SpeechDetector & { release: ReturnType<typeof vi.fn> } {
  return { start: vi.fn(async () => undefined), release: vi.fn(async () => undefined) };
}

function harness() {
  const made: ReturnType<typeof fakeDetector>[] = [];
  const getUserMedia = vi.fn(async () => ({ id: "stream" }) as unknown as MediaStream);
  const dictation = createRootDictation({
    getUserMedia,
    createDetector: vi.fn(async () => {
      const detector = fakeDetector();
      made.push(detector);
      return detector;
    }),
  });
  return { dictation, made, getUserMedia };
}

const pageA = { name: "a" } as unknown as Window;
const pageB = { name: "b" } as unknown as Window;

describe("the chat root's dictation for the pages it frames", () => {
  it("opens the microphone in the root's own frame", async () => {
    const { dictation, getUserMedia } = harness();
    await dictation.openMicrophone({ audio: true });
    expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
  });

  it("releases a gone page's detectors, and only that page's", async () => {
    const { dictation, made } = harness();
    await dictation.createSpeechDetector(OPTIONS, pageA);
    await dictation.createSpeechDetector(OPTIONS, pageA);
    await dictation.createSpeechDetector(OPTIONS, pageB);
    dictation.releasePage(pageA);
    expect(made[0].release).toHaveBeenCalledTimes(1);
    expect(made[1].release).toHaveBeenCalledTimes(1);
    expect(made[2].release).not.toHaveBeenCalled();
    // A page gone twice releases nothing twice.
    dictation.releasePage(pageA);
    expect(made[0].release).toHaveBeenCalledTimes(1);
  });

  it("forgets a detector its page released, so the page going later releases it no second time", async () => {
    const { dictation, made } = harness();
    const handed = await dictation.createSpeechDetector(OPTIONS, pageA);
    await handed.start();
    expect(made[0].start).toHaveBeenCalledTimes(1);
    await handed.release();
    dictation.releasePage(pageA);
    expect(made[0].release).toHaveBeenCalledTimes(1);
  });

  it("releases a detector that finishes loading after its page went, and keeps nothing for that page", async () => {
    let finishLoad: () => void = () => undefined;
    const detector = fakeDetector();
    const dictation = createRootDictation({
      getUserMedia: vi.fn(),
      createDetector: () =>
        new Promise((resolve) => {
          finishLoad = () => resolve(detector);
        }),
    });
    const created = dictation.createSpeechDetector(OPTIONS, pageA);
    dictation.releasePage(pageA);
    finishLoad();
    await expect(created).rejects.toThrow();
    expect(detector.release).toHaveBeenCalledTimes(1);
    dictation.releasePage(pageA);
    expect(detector.release).toHaveBeenCalledTimes(1);
  });
});

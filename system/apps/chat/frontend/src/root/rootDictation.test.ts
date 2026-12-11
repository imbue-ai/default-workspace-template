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

/** A frame's window: ``closed`` once the frame is removed, its ``document`` replaced when the frame loads another. */
function fakePage(): { closed: boolean; document: Document } {
  return { closed: false, document: newDocument() };
}

function asWindow(page: { closed: boolean; document: Document }): Window {
  return page as unknown as Window;
}

function newDocument(): Document {
  return {} as Document;
}

describe("the chat root's dictation for the pages it frames", () => {
  it("opens the microphone in the root's own frame", async () => {
    const { dictation, getUserMedia } = harness();
    await dictation.openMicrophone({ audio: true });
    expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
  });

  it("releases a gone page's detectors, and only that page's", async () => {
    const { dictation, made } = harness();
    const pageA = fakePage();
    const pageB = fakePage();
    await dictation.createSpeechDetector(OPTIONS, asWindow(pageA));
    await dictation.createSpeechDetector(OPTIONS, asWindow(pageA));
    await dictation.createSpeechDetector(OPTIONS, asWindow(pageB));
    pageA.closed = true;
    dictation.releasePage(asWindow(pageA));
    expect(made[0].release).toHaveBeenCalledTimes(1);
    expect(made[1].release).toHaveBeenCalledTimes(1);
    expect(made[2].release).not.toHaveBeenCalled();
    // A page gone twice releases nothing twice.
    dictation.releasePage(asWindow(pageA));
    expect(made[0].release).toHaveBeenCalledTimes(1);
  });

  it("keeps the detectors of the page its frame shows when the frame says it loaded", async () => {
    const { dictation, made } = harness();
    const page = fakePage();
    await dictation.createSpeechDetector(OPTIONS, asWindow(page));
    dictation.releasePage(asWindow(page));
    expect(made[0].release).not.toHaveBeenCalled();
    page.document = newDocument();
    dictation.releasePage(asWindow(page));
    expect(made[0].release).toHaveBeenCalledTimes(1);
  });

  it("forgets a detector its page released, so the page going later releases it no second time", async () => {
    const { dictation, made } = harness();
    const pageA = fakePage();
    const handed = await dictation.createSpeechDetector(OPTIONS, asWindow(pageA));
    await handed.start();
    expect(made[0].start).toHaveBeenCalledTimes(1);
    await handed.release();
    pageA.closed = true;
    dictation.releasePage(asWindow(pageA));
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
    const pageA = fakePage();
    const created = dictation.createSpeechDetector(OPTIONS, asWindow(pageA));
    pageA.document = newDocument();
    dictation.releasePage(asWindow(pageA));
    finishLoad();
    await expect(created).rejects.toThrow();
    expect(detector.release).toHaveBeenCalledTimes(1);
    dictation.releasePage(asWindow(pageA));
    expect(detector.release).toHaveBeenCalledTimes(1);
  });
});

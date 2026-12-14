/**
 * The microphone and voice detector the chat root runs for the chat pages it frames. Safari reuses a microphone
 * grant only for the frame that received it, so one long-lived frame opening the microphone lets every chat dictate
 * on one grant, and the detector listening on that microphone runs in the same frame. A detector belongs to the page
 * that asked for it, and is released with that page when its frame goes.
 */

import type { SpeechDetector, SpeechDetectorOptions } from "@imbue/workspace-voice/src/speechDetector";
import { createSpeechDetector } from "@imbue/workspace-voice/src/speechDetector";

export interface RootDictationDeps {
  getUserMedia(constraints: MediaStreamConstraints): Promise<MediaStream>;
  createDetector(options: SpeechDetectorOptions): Promise<SpeechDetector>;
}

export interface RootDictation {
  openMicrophone(constraints: MediaStreamConstraints): Promise<MediaStream>;
  createSpeechDetector(options: SpeechDetectorOptions, page: Window): Promise<SpeechDetector>;
  /** Release every detector ``page`` holds for a document its frame no longer shows: the frame was destroyed or
   *  loaded another page. */
  releasePage(page: Window): void;
}

export function defaultRootDictationDeps(): RootDictationDeps {
  return {
    getUserMedia: (constraints) => navigator.mediaDevices.getUserMedia(constraints),
    createDetector: (options) => createSpeechDetector(options),
  };
}

export function createRootDictation(deps: RootDictationDeps = defaultRootDictationDeps()): RootDictation {
  const detectorsByPage = new Map<Window, Map<SpeechDetector, Document>>();

  // The frame pool says a page went on every load of its frame, the page's own first load included, so only a
  // detector made for a document the frame no longer shows (or a frame that is gone) belongs to a gone page.
  const isGone = (page: Window, pageDocument: Document): boolean => page.closed || page.document !== pageDocument;

  const forget = (page: Window, detector: SpeechDetector): void => {
    const held = detectorsByPage.get(page);
    if (held === undefined) return;
    held.delete(detector);
    if (held.size === 0) detectorsByPage.delete(page);
  };

  return {
    openMicrophone: (constraints) => deps.getUserMedia(constraints),
    async createSpeechDetector(options, page) {
      const pageDocument = page.document;
      const detector = await deps.createDetector(options);
      if (isGone(page, pageDocument)) {
        await detector.release();
        throw new Error("The chat page went while its voice detector loaded.");
      }
      const held = detectorsByPage.get(page) ?? new Map<SpeechDetector, Document>();
      held.set(detector, pageDocument);
      detectorsByPage.set(page, held);
      return {
        start: () => detector.start(),
        release: async () => {
          forget(page, detector);
          await detector.release();
        },
      };
    },
    releasePage(page) {
      const held = detectorsByPage.get(page);
      if (held === undefined) return;
      for (const [detector, pageDocument] of held) {
        if (!isGone(page, pageDocument)) continue;
        forget(page, detector);
        detector.release().catch((error: unknown) => {
          console.warn(`A gone chat page's voice detector could not be released: ${String(error)}`);
        });
      }
    },
  };
}

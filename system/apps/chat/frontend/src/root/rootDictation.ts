/**
 * The microphone and voice detector the chat root runs for the chat pages it frames. Safari reuses a microphone
 * grant only for the frame that received it, and each detector loads a WebAssembly runtime whose memory iOS frees
 * late (after a reload above all), so one long-lived frame holding both lets every chat dictate on one grant and one
 * runtime. A detector belongs to the page that asked for it, and is released with that page when its frame goes.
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
  /** Release every detector ``page`` still holds: its frame was destroyed or loaded another page. */
  releasePage(page: Window): void;
}

export function defaultRootDictationDeps(): RootDictationDeps {
  return {
    getUserMedia: (constraints) => navigator.mediaDevices.getUserMedia(constraints),
    createDetector: (options) => createSpeechDetector(options),
  };
}

export function createRootDictation(deps: RootDictationDeps = defaultRootDictationDeps()): RootDictation {
  const detectorsByPage = new Map<Window, Set<SpeechDetector>>();
  // How many times each page's frame has gone, so a detector that finishes loading after its page went is not kept.
  const departuresByPage = new WeakMap<Window, number>();

  const forget = (page: Window, detector: SpeechDetector): void => {
    const held = detectorsByPage.get(page);
    if (held === undefined) return;
    held.delete(detector);
    if (held.size === 0) detectorsByPage.delete(page);
  };

  return {
    openMicrophone: (constraints) => deps.getUserMedia(constraints),
    async createSpeechDetector(options, page) {
      const departures = departuresByPage.get(page) ?? 0;
      const detector = await deps.createDetector(options);
      if ((departuresByPage.get(page) ?? 0) !== departures) {
        await detector.release();
        throw new Error("The chat page went while its voice detector loaded.");
      }
      const held = detectorsByPage.get(page) ?? new Set<SpeechDetector>();
      held.add(detector);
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
      departuresByPage.set(page, (departuresByPage.get(page) ?? 0) + 1);
      const held = detectorsByPage.get(page);
      if (held === undefined) return;
      detectorsByPage.delete(page);
      for (const detector of held) {
        detector.release().catch((error: unknown) => {
          console.warn(`A gone chat page's voice detector could not be released: ${String(error)}`);
        });
      }
    },
  };
}

/**
 * What a composer's dictation needs from the chat root framing its page: the microphone and the voice detector. The
 * root's frame outlives every chat page it frames, Safari reuses a microphone grant only for the frame that received
 * it, and each detector loads a WebAssembly runtime iOS frees late, so a page the root frames has the root open both:
 * switching chats asks for the microphone once and loads the runtime once. A page the root does not frame opens its
 * own, as does one framed by a root loaded before it could.
 */

import { MICROPHONE_CONSTRAINTS } from "@imbue/workspace-voice/src/microphone";
import type { SpeechDetector, SpeechDetectorOptions } from "@imbue/workspace-voice/src/speechDetector";
import { createSpeechDetector } from "@imbue/workspace-voice/src/speechDetector";
import type { ChatRootEmbedApi } from "../embedApi";
import { framingChatRoot } from "../embedApi";

export function openDictationMicrophone(
  root: ChatRootEmbedApi | null = framingChatRoot(),
  mediaDevices: Pick<MediaDevices, "getUserMedia"> = navigator.mediaDevices,
): Promise<MediaStream> {
  if (root !== null && typeof root.openMicrophone === "function") return root.openMicrophone(MICROPHONE_CONSTRAINTS);
  return mediaDevices.getUserMedia(MICROPHONE_CONSTRAINTS);
}

export function createDictationDetector(
  options: SpeechDetectorOptions,
  root: ChatRootEmbedApi | null = framingChatRoot(),
  createOwn: (options: SpeechDetectorOptions) => Promise<SpeechDetector> = createSpeechDetector,
): Promise<SpeechDetector> {
  if (root !== null && typeof root.createSpeechDetector === "function")
    return root.createSpeechDetector(options, window);
  return createOwn(options);
}

/**
 * What a composer's dictation needs from the chat root framing its page: the microphone and the voice detector that
 * listens on it, which the root holds for every chat page so switching chats asks for the microphone once
 * (``root/rootDictation.ts`` says why). A page the root does not frame opens its own, as does one framed by a root
 * loaded before it could.
 */

import { MICROPHONE_CONSTRAINTS } from "@imbue/workspace-voice/src/microphone";
import type { SpeechDetector, SpeechDetectorOptions } from "@imbue/workspace-voice/src/speechDetector";
import { createSpeechDetector } from "@imbue/workspace-voice/src/speechDetector";
import type { ChatRootEmbedApi } from "../embedApi";
import { framingChatRoot } from "../embedApi";

// CLEANUP: drop the two ``typeof root.<method> === "function"`` checks below (keeping the null-root fallback) once
// the release that gave ``ChatRootEmbedApi`` ``openMicrophone`` and ``createSpeechDetector`` has rolled out and no
// chat root loaded before it is still open.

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

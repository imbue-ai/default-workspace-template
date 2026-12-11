/**
 * The microphone a composer's dictation listens on. A page the chat root frames has the root open it: the root's
 * document outlives every chat page it frames, and Safari remembers a microphone grant only for the document that
 * received it, so switching chats does not ask for the microphone again. A page the root does not frame opens its
 * own, as does one framed by a root loaded before it could open the microphone.
 */

import { MICROPHONE_CONSTRAINTS } from "@imbue/workspace-voice/src/microphone";
import type { ChatRootEmbedApi } from "../embedApi";
import { framingChatRoot } from "../embedApi";

export function openDictationMicrophone(
  root: ChatRootEmbedApi | null = framingChatRoot(),
  mediaDevices: Pick<MediaDevices, "getUserMedia"> = navigator.mediaDevices,
): Promise<MediaStream> {
  if (root !== null && typeof root.openMicrophone === "function") return root.openMicrophone(MICROPHONE_CONSTRAINTS);
  return mediaDevices.getUserMedia(MICROPHONE_CONSTRAINTS);
}

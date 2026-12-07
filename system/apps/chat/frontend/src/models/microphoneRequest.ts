/**
 * Asking the Imbue Studio chrome for a microphone this workspace's frame was not given.
 *
 * Imbue Studio in a browser frames a workspace someone else shared with the user without the microphone, since the
 * browser would otherwise let one Allow given to Studio reach every workspace it shows. It says so with its
 * capabilities (``grantsMicrophoneOnRequest``, embed contract v21), and asks the user when a page asks for it: on
 * Allow it loads the workspace again with the microphone, so the page that asked is replaced by one that has it; on
 * a refusal nothing more happens. So a dictation that finds its frame without the microphone asks the chrome, and
 * says the question is Imbue Studio's, instead of saying it cannot listen here.
 */

import type { DictationProblem } from "@imbue/workspace-voice/src/dictation";
import { REQUEST_MICROPHONE, sendToEmbedder } from "@imbue/workspace-ui/src/embed";

// Read off the shell's handshake by a page greeted after the chrome spoke, and off the chrome's own word, which the
// shell passes on, by one already open.
let isGrantedOnRequestByChrome = false;

/** What the composer says once it has asked the chrome: the answer is given in Imbue Studio's own question. */
export const MICROPHONE_ASKED_OF_CHROME: DictationProblem = {
  kind: "frame_blocked",
  message:
    "Imbue Studio asks first whether this workspace may use your microphone. If you allow it, the workspace " +
    "reloads with it on. To be asked again, press the mic.",
  canRetry: false,
};

export function noteMicrophoneGrantedOnRequest(isGranted: boolean): void {
  isGrantedOnRequestByChrome = isGranted;
}

/** Whether the chrome above this page said it held the microphone back from the frame and grants it on request.
 *  False under a chrome that gave the frame the microphone, under one from before it said, and with no chrome. */
export function isMicrophoneGrantedOnRequest(): boolean {
  return isGrantedOnRequestByChrome;
}

/** The problem a dictation's failure leaves to tell the user. A frame without the microphone under a chrome that
 *  grants it on request asks that chrome for it, and says so; any other problem is told as it is. */
export function problemAfterAskingChrome(problem: DictationProblem | null): DictationProblem | null {
  if (problem === null || problem.kind !== "frame_blocked" || !isMicrophoneGrantedOnRequest()) return problem;
  sendToEmbedder(REQUEST_MICROPHONE);
  return MICROPHONE_ASKED_OF_CHROME;
}

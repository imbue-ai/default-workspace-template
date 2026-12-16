/**
 * What a dictation tells of a microphone this workspace's frame was not given.
 *
 * Imbue Studio in a browser frames a workspace without the microphone until the user allows it there, since the
 * browser would otherwise let one Allow given to Studio reach every workspace it shows. It says so with its
 * capabilities (``grantsMicrophoneOnRequest``, embed contract v24), and asks the user when a page asks for it: on
 * Allow it loads the workspace again with the microphone, so the page that asked is replaced by one that has it. The
 * page's shell connection asks for it when the frame refuses a request (``connectToShell`` in the library's
 * ``app_contract.ts``), so a dictation turned down that way says the question is Imbue Studio's, instead of saying it
 * cannot listen here. Under such a chrome the frame refuses every request for the microphone, so a refusal the
 * browser cannot tell from the user's own block is the frame's too.
 */

import type { DictationProblem } from "@imbue/workspace-voice/src/dictation";

// Read off the shell's handshake by a page greeted after the chrome spoke, and off the chrome's own word, which the
// shell passes on, by one already open.
let isGrantedOnRequestByChrome = false;

/** What the composer says once the chrome has been asked: the answer is given in Imbue Studio's own question. */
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

/** The problem a dictation's failure leaves to tell the user: a refused microphone under a chrome that grants it on
 *  request was asked of that chrome, and says so; any other problem is told as it is. */
export function dictationProblemToTell(problem: DictationProblem | null): DictationProblem | null {
  if (problem === null || !isMicrophoneGrantedOnRequest()) return problem;
  return problem.kind === "frame_blocked" || problem.kind === "blocked" ? MICROPHONE_ASKED_OF_CHROME : problem;
}

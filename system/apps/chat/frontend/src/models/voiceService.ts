/**
 * The way from this chat page to the speech service of the app that embeds it (contract v21; the studio voice
 * service design in the mngr repository): the page's speech models are handed the embed module's voice types and
 * its own ways to send and to hear them, and are told whether the app offers the service. The chrome says so in the
 * shell's handshake (``transcribesSpeech``) and again whenever it says what it can do. It may say yes late: it says
 * what it can do only once the shell has announced itself, which can be after a page was greeted. The chat root
 * then greets its pages again, and the shell passes the chrome's word to the pages it frames directly. A no is the
 * page's provisional answer, and a later yes is passed on to its speech models, which take it until a load has
 * begun on the page's own engine.
 */

import {
  IS_VOICE_CONTRACT_KNOWN,
  VOICE_TYPES,
  sendToEmbedder,
  setEmbedderMessageHandler,
} from "@imbue/workspace-ui/src/embed";
import { offerStudioVoice } from "@imbue/workspace-voice/src/speechModel";

let isTranscribedByChrome = false;
let offeredListeners: (() => void)[] = [];

/** Whether the page may ask the app for its speech service: the chrome has said it transcribes speech, and the
 *  contract module the page was built with knows the voice types. A page nothing frames has no chrome to ask. */
export function isStudioVoiceOffered(isFramed: boolean, isContractKnown: boolean = IS_VOICE_CONTRACT_KNOWN): boolean {
  return isFramed && isContractKnown && isTranscribedByChrome;
}

/** The chrome said whether it transcribes speech for this page: in the shell's handshake, or with what it can do. */
export function noteSpeechTranscribedByChrome(isTranscribed: boolean): void {
  const wasTranscribed = isTranscribedByChrome;
  isTranscribedByChrome = isTranscribed;
  if (wasTranscribed || !isTranscribed) return;
  for (const listener of offeredListeners) listener();
}

/** Hand the page's speech models the way to the app's speech service, before they are first made. */
export function offerStudioVoiceToSpeechModels(
  isFramed: boolean,
  isContractKnown: boolean = IS_VOICE_CONTRACT_KNOWN,
): void {
  offerStudioVoice({
    channel: { types: VOICE_TYPES, send: sendToEmbedder, setHandler: setEmbedderMessageHandler },
    isOffered: () => isStudioVoiceOffered(isFramed, isContractKnown),
    onOffered: (listener) => {
      if (isFramed && isContractKnown) offeredListeners.push(listener);
    },
  });
}

/** Forget what the chrome said, and who was to hear of it. Test-only. */
export function resetSpeechTranscribedByChromeForTesting(): void {
  isTranscribedByChrome = false;
  offeredListeners = [];
}

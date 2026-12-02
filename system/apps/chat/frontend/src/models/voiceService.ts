/**
 * The way from this chat page to the speech service of the app that embeds it (contract v21; the studio voice
 * service design in the mngr repository): the page's speech models are handed the embed module's voice types and
 * its own ways to send and to hear them, and are told whether the app offers the service. The chrome says so in the
 * shell's handshake (``transcribesSpeech``), which the chat root keeps up to date for the pages it frames, and again
 * whenever it says what it can do to a page the shell frames directly.
 */

import {
  IS_VOICE_CONTRACT_KNOWN,
  VOICE_TYPES,
  sendToEmbedder,
  setEmbedderMessageHandler,
} from "@imbue/workspace-ui/src/embed";
import { STUDIO_DESCRIBE_TIMEOUT_MS } from "@imbue/workspace-voice/src/engineTransport";
import { offerStudioVoice } from "@imbue/workspace-voice/src/speechModel";

let isTranscribedByChrome: boolean | null = null;
let waiting: ((isTranscribed: boolean) => void)[] = [];

/** The chrome said whether it transcribes speech for this page: in the shell's handshake, or with what it can do. */
export function noteSpeechTranscribedByChrome(isTranscribed: boolean): void {
  isTranscribedByChrome = isTranscribed;
  const told = waiting;
  waiting = [];
  for (const tell of told) tell(isTranscribed);
}

/**
 * Whether the page may ask the app for its speech service: only when the chrome said it transcribes speech and the
 * contract module the page was built with knows the voice types. A page nothing frames has no chrome to ask. A
 * framed page the chrome's word has not reached yet waits for it, for as long as an ask of the app would wait for
 * its answer, and takes silence for no.
 */
export function isStudioVoiceOffered(
  isFramed: boolean,
  isContractKnown: boolean = IS_VOICE_CONTRACT_KNOWN,
): boolean | Promise<boolean> {
  if (!isFramed || !isContractKnown) return false;
  if (isTranscribedByChrome !== null) return isTranscribedByChrome;
  return new Promise((resolve) => {
    waiting.push(resolve);
    setTimeout(() => resolve(false), STUDIO_DESCRIBE_TIMEOUT_MS);
  });
}

/** Hand the page's speech models the way to the app's speech service, before they are first made. */
export function offerStudioVoiceToSpeechModels(isFramed: boolean): void {
  offerStudioVoice({
    channel: { types: VOICE_TYPES, send: sendToEmbedder, setHandler: setEmbedderMessageHandler },
    isOffered: () => isStudioVoiceOffered(isFramed),
  });
}

/** Forget what the chrome said. Test-only. */
export function resetSpeechTranscribedByChromeForTesting(): void {
  isTranscribedByChrome = null;
  waiting = [];
}

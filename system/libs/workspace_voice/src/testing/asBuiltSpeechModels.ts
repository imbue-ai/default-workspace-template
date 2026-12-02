/**
 * An entry for the as-built test (``asBuilt.test.ts``) to have bundled: the page's speech models as a page
 * composes them, with the way its app hands in an embedding app's speech service, so that what is driven is the
 * very graph of modules a chat page ships.
 */

export { getSpeechModels, getVoiceQueryClient, offerStudioVoice } from "../speechModel";

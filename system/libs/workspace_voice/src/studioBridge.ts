/**
 * The bridge an app that embeds the page may put on the page's global to offer a speech engine of its own (the
 * studio voice service design in the mngr repository): an object with two functions. ``describe`` says whether the
 * app would serve this page and what a load would cost, and starts nothing; ``connect`` opens a connection that
 * carries the engine worker's own messages (``workerProtocol.ts``). Seeing the bridge grants nothing: the app
 * decides each call. This module is all the page knows of it: the shapes, and a reader that takes nothing on trust.
 */

/** The version of the bridge object's own shape this library reads. */
export const STUDIO_VOICE_BRIDGE_VERSION = 1;

/** The name the bridge has on the page's global. */
export const STUDIO_VOICE_BRIDGE_KEY = "imbueStudioVoice";

export interface StudioVoiceRequest {
  /** The version of the engine protocol the page speaks. */
  readonly protocol: number;
  /** The engine the page would otherwise run itself, as its own registry pins it. */
  readonly engine: { readonly id: string; readonly repo: string; readonly commit: string };
}

export type StudioVoiceOffer =
  | {
      readonly offered: true;
      /** The version of the engine protocol the app would speak. */
      readonly protocol: number;
      /** Whether the app holds the engine that would serve this page, loaded. */
      readonly isLoaded: boolean;
      /** The bytes the app would have to download before it could first transcribe. */
      readonly downloadBytes: number;
    }
  | { readonly offered: false; readonly reason: string };

export interface StudioVoiceConnection {
  readonly ok: true;
  post(message: unknown): void;
  close(): void;
}

export interface StudioVoiceRefusal {
  readonly ok: false;
  readonly reason: string;
}

export interface StudioVoiceBridge {
  readonly version: typeof STUDIO_VOICE_BRIDGE_VERSION;
  describe(request: StudioVoiceRequest): Promise<StudioVoiceOffer>;
  connect(
    request: StudioVoiceRequest,
    onMessage: (message: unknown) => void,
    onClose: (reason: string) => void,
  ): Promise<StudioVoiceConnection | StudioVoiceRefusal>;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** The bridge on ``host``, a page's global, or null: for a global without one, for anything there that is not a
 *  bridge of the version this library reads, and for one that throws at being read. */
export function readStudioVoiceBridge(host: unknown): StudioVoiceBridge | null {
  try {
    if (!isObject(host)) return null;
    const bridge = host[STUDIO_VOICE_BRIDGE_KEY];
    if (!isObject(bridge) || bridge.version !== STUDIO_VOICE_BRIDGE_VERSION) return null;
    if (typeof bridge.describe !== "function" || typeof bridge.connect !== "function") return null;
    return bridge as unknown as StudioVoiceBridge;
  } catch {
    return null;
  }
}

// Far more windows than a page is ever nested in. The chain of a real page ends at the top window long before;
// this only keeps the walk from following one that does not end.
const MAX_WINDOWS_WALKED = 32;

function parentOf(frame: unknown): unknown {
  try {
    return isObject(frame) ? frame.parent : null;
  } catch {
    return null;
  }
}

/**
 * The bridge a page may use: its own window's, or else that of the nearest window up its chain of parents that
 * has one it can read. The top window is its own parent, which is where the chain ends.
 *
 * The page looks past its own window because an app can leave it without a bridge: Electron gives a frame none
 * when the frame's parent, a page of the same origin, touched the frame's window before its document had loaded,
 * as a page that relays messages to the frames it holds does. The parent has one, and the app decides whom to
 * serve by the frame whose bridge is called, which for two pages of one workspace is the same answer. A window of
 * another origin cannot be read at all (the read throws), and so counts as having none.
 *
 * What is opened through another window's bridge is held by that window, which may outlive the page: the page has
 * to close it as it goes (``SpeechModelsDeps.whenPageGoes``).
 */
export function findStudioVoiceBridge(page: unknown): StudioVoiceBridge | null {
  let frame = page;
  for (let walked = 0; walked < MAX_WINDOWS_WALKED; walked += 1) {
    const bridge = readStudioVoiceBridge(frame);
    if (bridge !== null) return bridge;
    const parent = parentOf(frame);
    if (!isObject(parent) || parent === frame) return null;
    frame = parent;
  }
  return null;
}

/**
 * Where the engine protocol (``workerProtocol.ts``) goes: a transport. There are two, the page's own worker and an
 * engine an embedding app hosts and offers over the studio voice bridge (``studioBridge.ts``), and everything
 * above the worker's client is the same on either. A transport says what the page's speech models
 * (``speechModel.ts``) cannot know without it: whether pages share the engine, what a load would cost, whether the
 * engine is loaded already, and how to open a port.
 */

import type { EngineDownloadProbe } from "./downloadProbe";
import type { EngineId } from "./engines";
import type { StudioVoiceBridge, StudioVoiceOffer, StudioVoiceRequest } from "./studioBridge";
import { openStudioVoicePort } from "./studioPort";
import type { PageDictationOptions } from "./support";
import type { PortFactory } from "./workerClient";
import { ENGINE_PROTOCOL_VERSION } from "./workerProtocol";

/** What a load through a transport would cost the person waiting for it. */
export interface EngineLoadProbe extends EngineDownloadProbe {
  /** Whether the engine is kept at hand outside the page with nothing to download, so a load is a moment of
   *  starting to dictate and no step to tell the person of first. */
  readonly isAtHand: boolean;
}

export interface EngineTransport {
  readonly kind: "page-worker" | "studio";
  /** Whether every page reaches the one engine through it, rather than each an engine of its own. */
  readonly isShared: boolean;
  /** Whether the engine was loaded when the transport was chosen; null where only a connection can say. */
  readonly isLoaded: boolean | null;
  probe(options: PageDictationOptions): Promise<EngineLoadProbe>;
  readonly openPort: PortFactory;
}

export interface PageWorkerTransportDeps {
  /** Whether the page's worker is one every page of the workspace shares. */
  isShared: boolean;
  /** Whether the engine's files are on this device, and their size. */
  probeDownload(options: PageDictationOptions): Promise<EngineDownloadProbe>;
  openPort: PortFactory;
}

export function pageWorkerTransport(deps: PageWorkerTransportDeps): EngineTransport {
  return {
    kind: "page-worker",
    isShared: deps.isShared,
    isLoaded: null,
    probe: async (options) => ({ ...(await deps.probeDownload(options)), isAtHand: false }),
    openPort: deps.openPort,
  };
}

export interface ChooseEngineTransportDeps {
  /** The bridge an embedding app put on the page, or null for a page nothing embeds that way. */
  bridge: StudioVoiceBridge | null;
  pageWorker: EngineTransport;
  /** The engine as the page's own registry pins it, which the app must hold the same to serve it. */
  engineIdentity(engineId: EngineId): StudioVoiceRequest["engine"];
  /** How long the app has to say whether it offers its service. */
  describeTimeoutMs?: number;
}

// The choice is for the page's life, so the wait is long enough to outlast an app that is busy starting up. An
// app answers in milliseconds otherwise, and a page with no bridge never waits at all.
export const STUDIO_DESCRIBE_TIMEOUT_MS = 5000;

type StudioVoiceService = Extract<StudioVoiceOffer, { offered: true }>;

/** The app's offer to serve a page speaking ``protocol``, or null for any other answer: a refusal, another
 *  protocol, or an offer with a part missing or of the wrong kind. */
function readServiceOffer(answer: unknown, protocol: number): StudioVoiceService | null {
  if (typeof answer !== "object" || answer === null) return null;
  const { offered, protocol: offeredProtocol, isLoaded, downloadBytes } = answer as Record<string, unknown>;
  if (offered !== true || offeredProtocol !== protocol || typeof isLoaded !== "boolean") return null;
  if (typeof downloadBytes !== "number" || !Number.isFinite(downloadBytes) || downloadBytes < 0) return null;
  return { offered, protocol, isLoaded, downloadBytes };
}

/** The app's service as a transport: one engine for every page the app serves, costing what ``offer`` said. */
export function studioTransport(
  bridge: StudioVoiceBridge,
  request: StudioVoiceRequest,
  offer: StudioVoiceService,
): EngineTransport {
  const isDownloaded = offer.downloadBytes === 0;
  return {
    kind: "studio",
    isShared: true,
    isLoaded: offer.isLoaded,
    probe: async () => ({ isDownloaded, totalBytes: offer.downloadBytes, isAtHand: isDownloaded }),
    openPort: () => openStudioVoicePort(bridge, request),
  };
}

/** The transport an engine starts on: the page's own worker, given at once, where no app offers a bridge, and
 *  otherwise whichever the app's answer selects, once it has answered. */
export function chooseEngineTransport(
  engineId: EngineId,
  deps: ChooseEngineTransportDeps,
): EngineTransport | Promise<EngineTransport> {
  const { bridge, pageWorker } = deps;
  if (bridge === null) return pageWorker;
  let request: StudioVoiceRequest;
  let described: Promise<unknown>;
  try {
    request = { protocol: ENGINE_PROTOCOL_VERSION, engine: deps.engineIdentity(engineId) };
    described = Promise.resolve(bridge.describe(request));
  } catch {
    return pageWorker;
  }
  return new Promise<EngineTransport>((resolve) => {
    // An app that does not answer must not keep the mic from being drawn, or a press from being acted on.
    const timer = setTimeout(() => resolve(pageWorker), deps.describeTimeoutMs ?? STUDIO_DESCRIBE_TIMEOUT_MS);
    described
      .then((answer) => readServiceOffer(answer, request.protocol))
      .catch(() => null)
      .then((offer) => {
        clearTimeout(timer);
        resolve(offer === null ? pageWorker : studioTransport(bridge, request, offer));
      });
  });
}

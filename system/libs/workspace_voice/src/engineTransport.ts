/**
 * Where the engine protocol (``workerProtocol.ts``) goes: a transport. There are two, the page's own worker and an
 * engine an embedding app hosts and offers through the embed contract (``studioVoice.ts``), and everything above
 * the worker's client is the same on either. A transport says what the page's speech models (``speechModel.ts``)
 * cannot know without it: whether pages share the engine, what a load would cost, whether the engine is loaded
 * already, and how to open a port.
 */

import type { EngineDownloadProbe } from "./downloadProbe";
import type { EngineId } from "./engines";
import { openStudioVoicePort, studioVoiceLinkOf } from "./studioVoice";
import type { StudioVoiceAccess, StudioVoiceLink, StudioVoiceOffer, StudioVoiceRequest } from "./studioVoice";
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
  /** What a load would cost, found out afresh at each call; null when it cannot be told just now. */
  probe(options: PageDictationOptions): Promise<EngineLoadProbe | null>;
  /** Ask, without connecting, whether the engine is loaded now; null where only a connection can say. */
  readonly askIsLoaded: (() => Promise<boolean>) | null;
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
    probe: async (options) => ({ ...(await deps.probeDownload(options)), isAtHand: false }),
    askIsLoaded: null,
    openPort: deps.openPort,
  };
}

export interface ChooseEngineTransportDeps {
  /** The way to an embedding app's speech service the page's app handed in, or null where there is none. */
  studio: StudioVoiceAccess | null;
  pageWorker: EngineTransport;
  /** The engine as the page's own registry pins it, which the app must hold the same to serve it. */
  engineIdentity(engineId: EngineId): StudioVoiceRequest["engine"];
  /** How long the app has to say whether it offers its service. */
  describeTimeoutMs?: number;
}

// A page's first ask decides where its engine runs for the page's life, so the wait is long enough to outlast an
// app that is busy starting up. An app answers in milliseconds otherwise, and a page whose app does not offer its
// service never asks at all.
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

/** Ask the app whether it would serve the page and what a load would cost: its offer, or null for a refusal, an
 *  answer of any other shape, or none within ``timeoutMs``, since an app that does not answer must not keep the mic
 *  from being drawn, or a press from being acted on. Asking starts nothing in the app. */
async function askService(
  link: StudioVoiceLink,
  request: StudioVoiceRequest,
  timeoutMs: number,
): Promise<StudioVoiceService | null> {
  return readServiceOffer(await link.describe(request, timeoutMs), request.protocol);
}

/** The app's service as a transport: one engine for every page the app serves. What a load costs and whether the
 *  engine is loaded are asked of the app afresh each time, since the app fetches files, loads its engine and lets
 *  it go without a word to a page that is not connected. An ask the app refuses, fails or leaves unanswered tells
 *  nothing, for that ask alone: whether the page stays on the service is for a connection to show. */
export function studioTransport(
  link: StudioVoiceLink,
  request: StudioVoiceRequest,
  describeTimeoutMs: number = STUDIO_DESCRIBE_TIMEOUT_MS,
): EngineTransport {
  const ask = (): Promise<StudioVoiceService | null> => askService(link, request, describeTimeoutMs);
  return {
    kind: "studio",
    isShared: true,
    probe: async () => {
      const offer = await ask();
      if (offer === null) return null;
      const isDownloaded = offer.downloadBytes === 0;
      return { isDownloaded, totalBytes: offer.downloadBytes, isAtHand: isDownloaded };
    },
    askIsLoaded: async () => (await ask())?.isLoaded ?? false,
    openPort: () => openStudioVoicePort(link, request),
  };
}

/** The transport an engine starts on: the page's own worker, given at once, where no app can be reached or the app
 *  does not offer its service, and otherwise whichever the app's answer selects, once it has answered. A page not
 *  yet told whether the app offers it waits to be told. */
export function chooseEngineTransport(
  engineId: EngineId,
  deps: ChooseEngineTransportDeps,
): EngineTransport | Promise<EngineTransport> {
  const { studio, pageWorker } = deps;
  if (studio === null) return pageWorker;
  const timeoutMs = deps.describeTimeoutMs ?? STUDIO_DESCRIBE_TIMEOUT_MS;
  const choose = (isOffered: boolean): EngineTransport | Promise<EngineTransport> => {
    if (!isOffered) return pageWorker;
    let request: StudioVoiceRequest;
    try {
      request = { protocol: ENGINE_PROTOCOL_VERSION, engine: deps.engineIdentity(engineId) };
    } catch {
      return pageWorker;
    }
    const link = studioVoiceLinkOf(studio.channel);
    return askService(link, request, timeoutMs).then((offer) =>
      offer === null ? pageWorker : studioTransport(link, request, timeoutMs),
    );
  };
  const isOffered = studio.isOffered();
  return typeof isOffered === "boolean" ? choose(isOffered) : isOffered.then(choose, () => pageWorker);
}

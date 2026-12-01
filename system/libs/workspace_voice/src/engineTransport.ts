/**
 * Where the engine protocol (``workerProtocol.ts``) goes: a transport. There are two, the page's own worker and an
 * engine an embedding app hosts and offers over the studio voice bridge (``studioBridge.ts``), and everything
 * above the worker's client is the same on either. A transport says what the page's speech models
 * (``speechModel.ts``) cannot know without it: whether pages share the engine, what a load would cost, whether the
 * engine is loaded already, and how to open a port.
 */

import type { EngineDownloadProbe } from "./downloadProbe";
import type { PageDictationOptions } from "./support";
import type { PortFactory } from "./workerClient";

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

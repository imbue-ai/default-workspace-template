/**
 * Whether the speech model is already on this device: asked for a page that runs the engine in its own worker
 * (``engineTransport.ts``) as it mounts its composer, so the mic can offer the one-time download as its own step
 * rather than springing it on the first press. The page asks its own Cache Storage whether every pinned file of
 * the engine is kept. Presence is enough here: the load checks every file's size and hash again before the engine
 * sees it, so a kept file that fails its check costs one download, not a wrong answer to the user.
 */

import { engineBytes, engineSpec, pinnedFileUrl } from "./engines";
import type { PinnedFileStore } from "./fileStore";
import { defaultPinnedFileStore } from "./fileStore";
import type { PageDictationOptions } from "./support";

export interface EngineDownloadProbe {
  /** Whether every pinned file of the engine is kept here. */
  readonly isDownloaded: boolean;
  /** The bytes the engine's files are, which the first load downloads when they are not kept. */
  readonly totalBytes: number;
}

export interface DownloadProbeDeps {
  store: PinnedFileStore;
}

export function defaultDownloadProbeDeps(): DownloadProbeDeps {
  return { store: defaultPinnedFileStore() };
}

export async function probeEngineDownload(
  options: PageDictationOptions,
  deps: DownloadProbeDeps = defaultDownloadProbeDeps(),
): Promise<EngineDownloadProbe> {
  const spec = engineSpec(options.engineId);
  const kept = await Promise.all(spec.files.map((file) => deps.store.has(pinnedFileUrl(spec, file))));
  return { isDownloaded: kept.every((isKept) => isKept), totalBytes: engineBytes(spec) };
}

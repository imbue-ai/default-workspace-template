/**
 * An entry for the as-built test (``asBuilt.test.ts``) to have bundled: each of the library's ports of its own
 * making, handed on through a promise. Rollup does not take a value handed to a promise (through the ``resolve`` of
 * its executor, or ``Promise.resolve``) for one that leaves the bundle's sight, so a port handed on this way is one
 * it can believe nothing ever sets the handlers of.
 */

import type { EngineId } from "../engines";
import { openStudioVoicePort, studioVoiceLinkOf } from "../studioVoice";
import type { StudioVoiceChannel, StudioVoiceRequest } from "../studioVoice";
import type { PortFactory } from "../workerClient";
import { openEngineWorkerPort } from "../workerClient";

export interface PortSource {
  readonly openPort: PortFactory;
}

export function studioPortSource(channel: StudioVoiceChannel, request: StudioVoiceRequest): Promise<PortSource> {
  return new Promise((resolve) => {
    resolve({ openPort: () => openStudioVoicePort(studioVoiceLinkOf(channel), request) });
  });
}

export function workerPortSource(): Promise<PortSource> {
  return new Promise((resolve) => {
    resolve({ openPort: (engineId: EngineId) => openEngineWorkerPort(engineId) });
  });
}

/**
 * An entry for the as-built test (``asBuilt.test.ts``) to have bundled: each of the library's ports of its own
 * making, handed on through a promise. That is how the page's speech models once came by a port's factory, and
 * what made the chat's build lose a port's handlers: Rollup does not take a value handed to a promise (through the
 * ``resolve`` of its executor, or ``Promise.resolve``) for one that leaves the bundle's sight, so it believed that
 * nothing ever set them.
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

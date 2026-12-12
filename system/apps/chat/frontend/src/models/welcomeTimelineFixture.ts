/** Where the first-run welcome's cues fall, for tests (``models/FirstRunWelcome.ts``): read off the timeline, so a
 *  test names a cue and not its time. */

import { welcomeTimeline } from "./FirstRunWelcome";
import type { WelcomeCue } from "./FirstRunWelcome";

/** When a welcome of ``messageCount`` messages reaches its ``nth`` cue of ``kind``, in ms from its start. */
export function welcomeCueAtMs(messageCount: number, kind: WelcomeCue["kind"], nth = 0): number {
  return welcomeTimeline(messageCount).filter(({ cue }) => cue.kind === kind)[nth].atMs;
}

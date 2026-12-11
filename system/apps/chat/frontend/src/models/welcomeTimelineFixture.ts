/** Where the first-run welcome's cues fall, for tests (``models/FirstRunWelcome.ts``): read off the timeline, so a
 *  test names a cue and not its time. */

import { departureTimeline, welcomeTimeline } from "./FirstRunWelcome";
import type { TimedWelcomeCue, WelcomeCue, WelcomeDeparture } from "./FirstRunWelcome";

function atMsOf(timeline: readonly TimedWelcomeCue[], kind: WelcomeCue["kind"], nth = 0): number {
  const cue = timeline.filter((timed) => timed.cue.kind === kind)[nth];
  if (cue === undefined) throw new Error(`the welcome has no cue ${kind} #${nth}`);
  return cue.atMs;
}

/** The whole of a welcome of ``messageCount`` messages, cue by cue, in time order: its character sent off ``sentOff``
 *  as soon as it is told to leave, as a page that knows at once sends it, or, when that is null, sent back by the
 *  welcome itself for want of word, as when no page draws it. */
export function playedWelcomeTimeline(
  messageCount: number,
  sentOff: WelcomeDeparture | null = null,
): TimedWelcomeCue[] {
  const own = welcomeTimeline(messageCount);
  const fallback = own.find((timed) => timed.cue.kind === "depart");
  if (fallback === undefined || fallback.cue.kind !== "depart") throw new Error("the welcome sends nothing off");
  const departedAt = sentOff === null ? fallback.atMs : atMsOf(own, "leave");
  const departure = departureTimeline(sentOff ?? fallback.cue.how).map(({ atMs, cue }) => ({
    atMs: departedAt + atMs,
    cue,
  }));
  const ownPlayed = sentOff === null ? own : own.filter((timed) => timed !== fallback);
  return [...ownPlayed, ...departure].sort((a, b) => a.atMs - b.atMs);
}

/** When a welcome of ``messageCount`` messages reaches its ``nth`` cue of ``kind``, in ms from its start, its character
 *  sent off as ``playedWelcomeTimeline`` says. */
export function welcomeCueAtMs(
  messageCount: number,
  kind: WelcomeCue["kind"],
  nth = 0,
  sentOff: WelcomeDeparture | null = null,
): number {
  return atMsOf(playedWelcomeTimeline(messageCount, sentOff), kind, nth);
}

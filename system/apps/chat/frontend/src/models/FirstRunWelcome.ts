/**
 * The first-run chat's welcome, played once: the agent's character appears in the middle of the chat, jumps, and is
 * carried into the face beside the welcome's first message; each message fades in as the character lands beside it,
 * and once the last has been read the character leaves. The shell flies it into the workspace's avatar floating over
 * the desktop, which it holds out of sight while the welcome plays (``isAvatarHeldByWelcome``), and the chat's own
 * picture fades in beside the messages as it lands; where the shell does not take it (no avatar floats, or no shell
 * frames the page), it goes back to the face beside the first message, where the chat's own picture takes over from
 * it. The chat's suggestions wait until the welcome is over and the character gone (``isWelcomeComingIn``).
 *
 * It plays in the welcome chat only, before anybody has spoken there, and once: it is marked as played when it
 * starts, and a page that finds the mark draws the welcome as it ends. Reduced motion, or a message sent while it
 * plays, ends it at once. ``views/first-run-welcome.ts`` decides when it plays, and ``views/WelcomeCharacter.ts``
 * draws the character.
 */

import { AVATAR_FLIGHT_MS } from "@imbue/workspace-ui/src/app_contract";
import m from "mithril";

/** Where the character is sent: the middle of what the chat shows, or the face beside the welcome's `index`th
 *  message. */
export type WelcomeSpot = { readonly kind: "middle" } | { readonly kind: "seat"; readonly index: number };

/** How it gets there: put there at once, carried over an arc, glided straight to the next message, or slid straight
 *  back up to the first, easing in and out. */
export type WelcomeMotion = "place" | "arc" | "glide" | "slide";

export interface WelcomeMove {
  readonly spot: WelcomeSpot;
  readonly motion: WelcomeMotion;
  readonly durationMs: number;
}

/** How far the welcome has got. The counts only go up, so a view tells a new move or gesture from a redraw. */
export interface WelcomeStage {
  /** The welcome's messages, by event id, in order. */
  readonly eventIds: readonly string[];
  /** How many of them have come in. */
  readonly shownCount: number;
  /** Where the character was last sent; null before it appears. */
  readonly move: WelcomeMove | null;
  readonly moveCount: number;
  readonly jumpCount: number;
  readonly landingCount: number;
  /** Whether the agent's name over the welcome has come in: on the character's first landing. */
  readonly isNameShown: boolean;
  /** Whether the character has been told to leave, once the last message has been read: the view says where it
   *  stands, to fly it from there (``departWelcome``). */
  readonly isLeaving: boolean;
  /** Whether the shell has taken the character to fly into the desktop's avatar, so the chat draws it no more. */
  readonly isFlown: boolean;
  /** Whether the chat's own picture has taken over from the character, which fades out as the picture fades in. */
  readonly isHandedOver: boolean;
}

/** How the character leaves the chat: flown into the desktop's avatar by the shell, or slid back up to the face beside
 *  the first message. */
export type WelcomeDeparture = "fly" | "slide";

/** One thing that happens in the welcome. `leave` asks where the character stands, so a page can say how it goes
 *  (``claimWelcomeDeparture``), and `depart` sends it off that way (``departWelcome``) when no page has said; `fly`
 *  hands it to the shell; `end` hands the chat back, which lets its suggestions rise. */
export type WelcomeCue =
  | { readonly kind: "move"; readonly move: WelcomeMove }
  | { readonly kind: "jump" }
  | { readonly kind: "land" }
  | { readonly kind: "show" }
  | { readonly kind: "leave" }
  | { readonly kind: "depart"; readonly how: WelcomeDeparture }
  | { readonly kind: "fly" }
  | { readonly kind: "hand-over" }
  | { readonly kind: "end" };

export interface TimedWelcomeCue {
  /** From the start, in ms. */
  readonly atMs: number;
  readonly cue: WelcomeCue;
}

// The beats of the onboarding prototype's workspace entrance.
const APPEAR_AT_MS = 600;
const JUMP_AFTER_APPEARING_MS = 250;
const TRAVEL_AFTER_APPEARING_MS = 950;
const TRAVEL_MS = 600;
const GLIDE_MS = 260;
/** From the character landing beside a message to the message coming in. */
const SETTLE_MS = 160;
/** How long a message is left to be read before the character moves on, and the pause before it does. */
const HOLD_MS = 700;
const GAP_MS = 900;
/** The picture's fade in, and the character's fade out, as one takes over from the other: the design system's
 *  `--duration-slow`, which both fades run for. */
const HAND_OVER_MS = 200;
/** From the character landing as the desktop's avatar to the chat's suggestions rising: the prototype's beat, which
 *  leaves the landing to be seen first. */
const SUGGESTIONS_AFTER_LANDING_MS = 700;
/** How long the welcome waits, once its character is told to leave, for a page to say where it stands before it sends
 *  it back to the first message itself. A page that has said waits on the shell's answer to its flight instead
 *  (``shell.ts``), which comes within a second. */
const DEPARTURE_WAIT_MS = 2000;

const PLAYED_KEY_PREFIX = "first-run-welcome-played:";

/** The welcome of `messageCount` messages, cue by cue, in time order, up to the character leaving (``departureTimeline``
 *  takes it from there, once the character is sent off). */
export function welcomeTimeline(messageCount: number): TimedWelcomeCue[] {
  const cues: TimedWelcomeCue[] = [];
  const at = (atMs: number, cue: WelcomeCue): void => {
    cues.push({ atMs, cue });
  };
  const seat = (index: number): WelcomeSpot => ({ kind: "seat", index });
  at(APPEAR_AT_MS, { kind: "move", move: { spot: { kind: "middle" }, motion: "place", durationMs: 0 } });
  at(APPEAR_AT_MS + JUMP_AFTER_APPEARING_MS, { kind: "jump" });
  const travelAt = APPEAR_AT_MS + TRAVEL_AFTER_APPEARING_MS;
  at(travelAt, { kind: "move", move: { spot: seat(0), motion: "arc", durationMs: TRAVEL_MS } });
  let landedAt = travelAt + TRAVEL_MS;
  at(landedAt, { kind: "land" });
  let shownAt = landedAt + SETTLE_MS;
  at(shownAt, { kind: "show" });
  for (let index = 1; index < messageCount; index++) {
    const glideAt = shownAt + HOLD_MS + GAP_MS;
    at(glideAt, { kind: "move", move: { spot: seat(index), motion: "glide", durationMs: GLIDE_MS } });
    landedAt = glideAt + GLIDE_MS;
    at(landedAt, { kind: "land" });
    shownAt = landedAt + SETTLE_MS;
    at(shownAt, { kind: "show" });
  }
  const leaveAt = shownAt + HOLD_MS;
  at(leaveAt, { kind: "leave" });
  at(leaveAt + DEPARTURE_WAIT_MS, { kind: "depart", how: "slide" });
  return cues.sort((a, b) => a.atMs - b.atMs);
}

/** The rest of the welcome once the character leaves, `how` it goes, timed from then. Flown, it lands as the desktop's
 *  avatar `AVATAR_FLIGHT_MS` later, when the chat's own picture comes in beside the messages; slid, it comes to rest
 *  beside the first message, where the picture takes over from it. */
export function departureTimeline(how: WelcomeDeparture): TimedWelcomeCue[] {
  if (how === "fly") {
    return [
      { atMs: 0, cue: { kind: "fly" } },
      { atMs: AVATAR_FLIGHT_MS, cue: { kind: "hand-over" } },
      { atMs: AVATAR_FLIGHT_MS + SUGGESTIONS_AFTER_LANDING_MS, cue: { kind: "end" } },
    ];
  }
  const handOverAt = TRAVEL_MS + SETTLE_MS;
  return [
    {
      atMs: 0,
      cue: { kind: "move", move: { spot: { kind: "seat", index: 0 }, motion: "slide", durationMs: TRAVEL_MS } },
    },
    { atMs: TRAVEL_MS, cue: { kind: "land" } },
    { atMs: handOverAt, cue: { kind: "hand-over" } },
    { atMs: handOverAt + HAND_OVER_MS, cue: { kind: "end" } },
  ];
}

/** The welcome of `eventIds` before anything has happened in it. */
export function openingStage(eventIds: readonly string[]): WelcomeStage {
  return {
    eventIds,
    shownCount: 0,
    move: null,
    moveCount: 0,
    jumpCount: 0,
    landingCount: 0,
    isNameShown: false,
    isLeaving: false,
    isFlown: false,
    isHandedOver: false,
  };
}

/** The stage after `cue`; `depart` and `end` leave it as it is. */
export function stageAfter(stage: WelcomeStage, cue: WelcomeCue): WelcomeStage {
  switch (cue.kind) {
    case "move":
      return { ...stage, move: cue.move, moveCount: stage.moveCount + 1 };
    case "jump":
      return { ...stage, jumpCount: stage.jumpCount + 1 };
    case "land":
      return { ...stage, landingCount: stage.landingCount + 1, isNameShown: true };
    case "show":
      return { ...stage, shownCount: Math.min(stage.shownCount + 1, stage.eventIds.length) };
    case "leave":
      return { ...stage, isLeaving: true };
    case "fly":
      return { ...stage, isFlown: true };
    case "hand-over":
      return { ...stage, isHandedOver: true };
    case "depart":
    case "end":
      return stage;
  }
}

type WelcomePhase = "held" | "playing" | "over";

interface WelcomeRun {
  phase: WelcomePhase;
  stage: WelcomeStage | null;
  timers: ReturnType<typeof setTimeout>[];
  /** Where sending the leaving character off stands: no page has said where it stands yet, one has and is settling
   *  how it goes (``claimWelcomeDeparture``), or it has been sent off (``departWelcome``). */
  departure: "unclaimed" | "claimed" | "sent";
  /** Told of each change while it plays (``playWelcome``); null until it plays. */
  onChange: (() => void) | null;
}

const runs = new Map<string, WelcomeRun>();

function playedKey(chatId: string): string {
  return `${PLAYED_KEY_PREFIX}${chatId}`;
}

/** Whether the chat's welcome has played, here or on an earlier page. */
export function hasWelcomePlayed(chatId: string): boolean {
  return localStorage.getItem(playedKey(chatId)) !== null;
}

function markWelcomePlayed(chatId: string): void {
  localStorage.setItem(playedKey(chatId), "1");
}

/** Where the chat's welcome stands on this page: not begun, held until it can play, playing, or done with (played,
 *  skipped, or ended early). */
export function welcomePhase(chatId: string): WelcomePhase | "none" {
  return runs.get(chatId)?.phase ?? "none";
}

/** Whether the chat's welcome is still to come in or on its way: from its being held until it is over. The chat's
 *  suggestions wait behind it (``views/ChatSuggestions.ts``), so the transcript makes room for them only once the
 *  character has gone. */
export function isWelcomeComingIn(chatId: string): boolean {
  const run = runs.get(chatId);
  return run !== undefined && run.phase !== "over";
}

/** Whether the chat's welcome holds the desktop's avatar out of sight, so the character is never seen twice: from the
 *  welcome's start until the shell takes the character to fly into the avatar, or the welcome is over. */
export function isAvatarHeldByWelcome(chatId: string): boolean {
  const run = runs.get(chatId);
  return run?.phase === "playing" && run.stage?.isFlown === false;
}

/** Hold the chat's welcome until it can play; one already held, playing or done is left as it is. */
export function holdWelcome(chatId: string): void {
  if (runs.has(chatId)) return;
  runs.set(chatId, { phase: "held", stage: null, timers: [], departure: "unclaimed", onChange: null });
}

function runCue(chatId: string, run: WelcomeRun, cue: WelcomeCue): void {
  if (cue.kind === "end") endWelcome(chatId);
  else if (cue.kind === "depart") {
    if (run.departure === "unclaimed") departWelcome(chatId, cue.how);
  } else if (run.stage !== null) {
    run.stage = stageAfter(run.stage, cue);
    m.redraw();
    run.onChange?.();
  }
}

/** Run `cues` from now on the chat's playing welcome: a cue due now at once, so a departure's first step is taken in
 *  the same task as the word that sent the character off. */
function scheduleCues(chatId: string, run: WelcomeRun, cues: readonly TimedWelcomeCue[]): void {
  for (const { atMs, cue } of cues) {
    if (atMs <= 0) runCue(chatId, run, cue);
    else run.timers.push(setTimeout(() => runCue(chatId, run, cue), atMs));
  }
}

/** Play the held welcome of `eventIds`, marking it played as it starts. `onChange` is told of each change from then
 *  on, its end included, beside the redraw each asks for: a page out of sight is not redrawn, and what it tells the
 *  shell of the welcome must not wait until it is. */
export function playWelcome(chatId: string, eventIds: readonly string[], onChange?: () => void): void {
  const run = runs.get(chatId);
  if (run === undefined || run.phase !== "held") return;
  markWelcomePlayed(chatId);
  run.phase = "playing";
  run.stage = openingStage(eventIds);
  run.onChange = onChange ?? null;
  scheduleCues(chatId, run, welcomeTimeline(eventIds.length));
}

/** Take a page's word on where the leaving character stands, once, so that page alone settles how it goes: true for
 *  the first word on a playing welcome whose character is leaving; false for a word before it is told to leave, a
 *  second word (a second drawing of the character), or one after it has been sent off. A claimed character waits for
 *  ``departWelcome`` rather than being sent back by the welcome itself. */
export function claimWelcomeDeparture(chatId: string): boolean {
  const run = runs.get(chatId);
  if (run === undefined || run.phase !== "playing" || run.stage?.isLeaving !== true) return false;
  if (run.departure !== "unclaimed") return false;
  run.departure = "claimed";
  return true;
}

/** Send the leaving character off `how` it goes, once: a word on a welcome whose character is not leaving, or has
 *  already gone, is dropped. */
export function departWelcome(chatId: string, how: WelcomeDeparture): void {
  const run = runs.get(chatId);
  if (run === undefined || run.phase !== "playing" || run.stage?.isLeaving !== true) return;
  if (run.departure === "sent") return;
  run.departure = "sent";
  scheduleCues(chatId, run, departureTimeline(how));
}

/** End the chat's welcome where it stands, or before it began: the welcome is drawn as it ends, the chat's
 *  suggestions may rise, and it never plays again. */
export function endWelcome(chatId: string): void {
  markWelcomePlayed(chatId);
  const run = runs.get(chatId);
  if (run === undefined) {
    runs.set(chatId, { phase: "over", stage: null, timers: [], departure: "unclaimed", onChange: null });
    return;
  }
  if (run.phase === "over") return;
  for (const timer of run.timers) clearTimeout(timer);
  run.timers = [];
  run.phase = "over";
  run.stage = null;
  m.redraw();
  run.onChange?.();
}

/** The chat's welcome as it plays; null while it is not playing. */
export function welcomeStage(chatId: string): WelcomeStage | null {
  return runs.get(chatId)?.stage ?? null;
}

export function resetFirstRunWelcomeForTests(): void {
  for (const run of runs.values()) for (const timer of run.timers) clearTimeout(timer);
  runs.clear();
}

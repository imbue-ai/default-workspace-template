/**
 * The first-run chat's welcome, played once: the agent's character appears in the middle of the chat, jumps, and is
 * carried into the face beside the welcome's first message; each message fades in as the character lands beside it,
 * and once the last has been read the character goes back to the face beside the first, where the chat's own picture
 * takes over from it. The chat's suggestions wait until the character has come to rest (``isWelcomeComingIn``).
 *
 * It plays in the welcome chat only, before anybody has spoken there, and once: it is marked as played when it
 * starts, and a page that finds the mark draws the welcome as it ends. Reduced motion, or a message sent while it
 * plays, ends it at once. ``views/first-run-welcome.ts`` decides when it plays, and ``views/WelcomeCharacter.ts``
 * draws the character.
 */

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
  /** Whether the chat's own picture has taken over from the character, which fades out as the picture fades in. */
  readonly isHandedOver: boolean;
  /** Whether the character has come to rest for good, which lets the chat's suggestions rise. */
  readonly areSuggestionsReleased: boolean;
}

/** One thing that happens in the welcome. `release` lets the chat's suggestions rise; `end` hands the chat back. */
export type WelcomeCue =
  | { readonly kind: "move"; readonly move: WelcomeMove }
  | { readonly kind: "jump" }
  | { readonly kind: "land" }
  | { readonly kind: "show" }
  | { readonly kind: "hand-over" }
  | { readonly kind: "release" }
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
/** From the character coming to rest for good to the suggestions rising. */
const RELEASE_AFTER_REST_MS = 250;
/** The picture's fade in, and the character's fade out, as one takes over from the other: the design system's
 *  `--duration-slow`, which both fades run for. */
const HAND_OVER_MS = 200;

const PLAYED_KEY_PREFIX = "first-run-welcome-played:";

/** The welcome of `messageCount` messages, cue by cue, in time order. */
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
  const homeAt = shownAt + HOLD_MS;
  at(homeAt, { kind: "move", move: { spot: seat(0), motion: "slide", durationMs: TRAVEL_MS } });
  const restAt = homeAt + TRAVEL_MS;
  at(restAt, { kind: "land" });
  const handOverAt = restAt + SETTLE_MS;
  at(handOverAt, { kind: "hand-over" });
  at(restAt + RELEASE_AFTER_REST_MS, { kind: "release" });
  at(handOverAt + HAND_OVER_MS, { kind: "end" });
  return cues.sort((a, b) => a.atMs - b.atMs);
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
    isHandedOver: false,
    areSuggestionsReleased: false,
  };
}

/** The stage after `cue`; `end` leaves it as it is. */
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
    case "hand-over":
      return { ...stage, isHandedOver: true };
    case "release":
      return { ...stage, areSuggestionsReleased: true };
    case "end":
      return stage;
  }
}

type WelcomePhase = "held" | "playing" | "over";

interface WelcomeRun {
  phase: WelcomePhase;
  stage: WelcomeStage | null;
  timers: ReturnType<typeof setTimeout>[];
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

/** Whether the chat's welcome is still to come in or on its way: from its being held until the character has come to
 *  rest. The chat's suggestions wait behind it (``views/ChatSuggestions.ts``). */
export function isWelcomeComingIn(chatId: string): boolean {
  const run = runs.get(chatId);
  return run !== undefined && run.phase !== "over" && run.stage?.areSuggestionsReleased !== true;
}

/** Hold the chat's welcome until it can play; one already held, playing or done is left as it is. */
export function holdWelcome(chatId: string): void {
  if (runs.has(chatId)) return;
  runs.set(chatId, { phase: "held", stage: null, timers: [] });
}

/** Play the held welcome of `eventIds`, marking it played as it starts. */
export function playWelcome(chatId: string, eventIds: readonly string[]): void {
  const run = runs.get(chatId);
  if (run === undefined || run.phase !== "held") return;
  markWelcomePlayed(chatId);
  run.phase = "playing";
  run.stage = openingStage(eventIds);
  run.timers = welcomeTimeline(eventIds.length).map(({ atMs, cue }) =>
    setTimeout(() => {
      if (cue.kind === "end") endWelcome(chatId);
      else if (run.stage !== null) {
        run.stage = stageAfter(run.stage, cue);
        m.redraw();
      }
    }, atMs),
  );
}

/** End the chat's welcome where it stands, or before it began: the welcome is drawn as it ends, the chat's
 *  suggestions may rise, and it never plays again. */
export function endWelcome(chatId: string): void {
  markWelcomePlayed(chatId);
  const run = runs.get(chatId);
  if (run === undefined) {
    runs.set(chatId, { phase: "over", stage: null, timers: [] });
    return;
  }
  if (run.phase === "over") return;
  for (const timer of run.timers) clearTimeout(timer);
  run.timers = [];
  run.phase = "over";
  run.stage = null;
  m.redraw();
}

/** The chat's welcome as it plays; null while it is not playing. */
export function welcomeStage(chatId: string): WelcomeStage | null {
  return runs.get(chatId)?.stage ?? null;
}

export function resetFirstRunWelcomeForTests(): void {
  for (const run of runs.values()) for (const timer of run.timers) clearTimeout(timer);
  runs.clear();
}

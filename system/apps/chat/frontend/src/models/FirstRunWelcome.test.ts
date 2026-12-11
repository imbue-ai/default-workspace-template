// @vitest-environment jsdom
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  endWelcome,
  hasWelcomePlayed,
  holdWelcome,
  isWelcomeComingIn,
  openingStage,
  playWelcome,
  resetFirstRunWelcomeForTests,
  stageAfter,
  welcomePhase,
  welcomeStage,
  welcomeTimeline,
} from "./FirstRunWelcome";
import type { WelcomeCue } from "./FirstRunWelcome";
import { welcomeCueAtMs } from "./welcomeTimelineFixture";

const CHAT = "agent-first-run";
const WELCOME = [`${CHAT}:seed:0`, `${CHAT}:seed:1`, `${CHAT}:seed:2`];

function cueAt(kind: WelcomeCue["kind"], nth = 0): number {
  return welcomeCueAtMs(WELCOME.length, kind, nth);
}

let playedAtMs = 0;

function play(): void {
  holdWelcome(CHAT);
  playWelcome(CHAT, WELCOME);
  playedAtMs = Date.now();
}

/** Let the welcome play on to `atMs` from its start. */
function playTo(atMs: number): void {
  vi.advanceTimersByTime(playedAtMs + atMs - Date.now());
}

/** Each cue as a short word, with where a move goes: `move:arc:seat0`. */
function describeCue(cue: WelcomeCue): string {
  if (cue.kind !== "move") return cue.kind;
  const spot = cue.move.spot.kind === "middle" ? "middle" : `seat${cue.move.spot.index}`;
  return `move:${cue.move.motion}:${spot}`;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(m, "redraw").mockImplementation(() => undefined);
  resetFirstRunWelcomeForTests();
  localStorage.clear();
});

afterEach(() => {
  resetFirstRunWelcomeForTests();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the welcome's timeline", () => {
  it("brings the character in, carries it beside each message as it comes in, and takes it back to the first", () => {
    expect(welcomeTimeline(3).map(({ atMs, cue }) => [atMs, describeCue(cue)])).toEqual([
      [600, "move:place:middle"],
      [850, "jump"],
      [1550, "move:arc:seat0"],
      [2150, "land"],
      [2310, "show"],
      [3910, "move:glide:seat1"],
      [4170, "land"],
      [4330, "show"],
      [5930, "move:glide:seat2"],
      [6190, "land"],
      [6350, "show"],
      [7050, "move:slide:seat0"],
      [7650, "land"],
      [7810, "hand-over"],
      [7900, "release"],
      [8010, "end"],
    ]);
  });
});

describe("the welcome's stage", () => {
  it("counts moves, jumps and landings, shows the name on the first landing, and shows no more than it has", () => {
    let stage = openingStage(["only"]);
    stage = stageAfter(stage, { kind: "jump" });
    expect(stage).toMatchObject({ jumpCount: 1, isNameShown: false });
    stage = stageAfter(stage, { kind: "move", move: { spot: { kind: "middle" }, motion: "place", durationMs: 0 } });
    expect(stage).toMatchObject({ moveCount: 1, move: { spot: { kind: "middle" } } });
    stage = stageAfter(stage, { kind: "land" });
    expect(stage).toMatchObject({ landingCount: 1, isNameShown: true });
    stage = stageAfter(stageAfter(stage, { kind: "show" }), { kind: "show" });
    expect(stage.shownCount).toBe(1);
    expect(stageAfter(stage, { kind: "hand-over" }).isHandedOver).toBe(true);
    expect(stage.areSuggestionsReleased).toBe(false);
    expect(stageAfter(stage, { kind: "release" }).areSuggestionsReleased).toBe(true);
    expect(stageAfter(stage, { kind: "end" })).toBe(stage);
  });
});

describe("playing the welcome", () => {
  it("keeps the suggestions waiting from the moment it is held until the character has come to rest", () => {
    holdWelcome(CHAT);
    expect(isWelcomeComingIn(CHAT)).toBe(true);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(welcomeStage(CHAT)).toBeNull();

    play();
    playTo(cueAt("release") - 1);
    expect(isWelcomeComingIn(CHAT)).toBe(true);
    playTo(cueAt("release"));
    expect(isWelcomeComingIn(CHAT)).toBe(false);
    expect(welcomePhase(CHAT)).toBe("playing");

    playTo(cueAt("end"));
    expect(welcomeStage(CHAT)).toBeNull();
    expect(welcomePhase(CHAT)).toBe("over");
  });

  it("shows each message as the character settles beside it, and the name on its first landing", () => {
    play();
    expect(welcomeStage(CHAT)).toMatchObject({ eventIds: WELCOME, shownCount: 0, move: null, isNameShown: false });

    playTo(cueAt("move"));
    expect(welcomeStage(CHAT)?.move?.spot).toEqual({ kind: "middle" });
    playTo(cueAt("jump"));
    expect(welcomeStage(CHAT)?.jumpCount).toBe(1);
    playTo(cueAt("land"));
    expect(welcomeStage(CHAT)).toMatchObject({ isNameShown: true, landingCount: 1, shownCount: 0 });
    playTo(cueAt("show"));
    expect(welcomeStage(CHAT)?.shownCount).toBe(1);
    playTo(cueAt("show", 1));
    expect(welcomeStage(CHAT)?.shownCount).toBe(2);
    playTo(cueAt("show", 2));
    expect(welcomeStage(CHAT)?.shownCount).toBe(3);
    expect(welcomeStage(CHAT)?.move?.spot).toEqual({ kind: "seat", index: 2 });
    playTo(cueAt("move", WELCOME.length + 1));
    expect(welcomeStage(CHAT)?.move).toMatchObject({ spot: { kind: "seat", index: 0 }, motion: "slide" });
  });

  it("is marked played as it starts, so a later page shows it as it ends", () => {
    holdWelcome(CHAT);
    expect(hasWelcomePlayed(CHAT)).toBe(false);
    playWelcome(CHAT, WELCOME);
    expect(hasWelcomePlayed(CHAT)).toBe(true);

    resetFirstRunWelcomeForTests();
    expect(welcomePhase(CHAT)).toBe("none");
    expect(hasWelcomePlayed(CHAT)).toBe(true);
  });

  it("plays only a welcome that was held, and only once", () => {
    playWelcome(CHAT, WELCOME);
    expect(welcomeStage(CHAT)).toBeNull();
    expect(hasWelcomePlayed(CHAT)).toBe(false);

    play();
    playTo(cueAt("show"));
    const stage = welcomeStage(CHAT);
    playWelcome(CHAT, WELCOME);
    holdWelcome(CHAT);
    expect(welcomeStage(CHAT)).toBe(stage);
  });
});

describe("ending the welcome early", () => {
  it("ends it where it stands: drawn as it ends, the suggestions free, nothing more to come", () => {
    play();
    playTo(cueAt("show"));

    endWelcome(CHAT);
    expect(welcomeStage(CHAT)).toBeNull();
    expect(welcomePhase(CHAT)).toBe("over");
    expect(isWelcomeComingIn(CHAT)).toBe(false);
    playTo(cueAt("end"));
    expect(welcomeStage(CHAT)).toBeNull();
    expect(welcomePhase(CHAT)).toBe("over");
  });

  it("ends a held welcome that never played, and marks it played", () => {
    holdWelcome(CHAT);
    endWelcome(CHAT);
    expect(isWelcomeComingIn(CHAT)).toBe(false);
    expect(hasWelcomePlayed(CHAT)).toBe(true);
  });

  it("ends one that was never held, and does not hold it afterwards", () => {
    endWelcome(CHAT);
    expect(welcomePhase(CHAT)).toBe("over");
    expect(isWelcomeComingIn(CHAT)).toBe(false);
    expect(hasWelcomePlayed(CHAT)).toBe(true);

    holdWelcome(CHAT);
    expect(isWelcomeComingIn(CHAT)).toBe(false);
  });

  it("leaves another chat's welcome alone", () => {
    play();
    endWelcome("another-chat");
    expect(welcomePhase(CHAT)).toBe("playing");
    expect(isWelcomeComingIn(CHAT)).toBe(true);
  });
});

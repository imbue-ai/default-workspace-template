// @vitest-environment jsdom
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  claimWelcomeDeparture,
  departWelcome,
  departureTimeline,
  endWelcome,
  hasWelcomePlayed,
  holdWelcome,
  isAvatarHeldByWelcome,
  isWelcomeComingIn,
  openingStage,
  playWelcome,
  resetFirstRunWelcomeForTests,
  stageAfter,
  welcomePhase,
  welcomeStage,
  welcomeTimeline,
} from "./FirstRunWelcome";
import type { WelcomeCue, WelcomeDeparture } from "./FirstRunWelcome";
import { welcomeCueAtMs } from "./welcomeTimelineFixture";

const CHAT = "agent-first-run";
const WELCOME = [`${CHAT}:seed:0`, `${CHAT}:seed:1`, `${CHAT}:seed:2`];

/** When the welcome reaches a cue, its character sent off `sentOff` as soon as it is told to leave, or by the welcome
 *  itself (null). */
function cueAt(kind: WelcomeCue["kind"], nth = 0, sentOff: WelcomeDeparture | null = null): number {
  return welcomeCueAtMs(WELCOME.length, kind, nth, sentOff);
}

let playedAtMs = 0;

function play(onChange?: () => void): void {
  holdWelcome(CHAT);
  playWelcome(CHAT, WELCOME, onChange);
  playedAtMs = Date.now();
}

/** Let the welcome play on to `atMs` from its start. */
function playTo(atMs: number): void {
  vi.advanceTimersByTime(playedAtMs + atMs - Date.now());
}

/** Each cue as a short word, with where a move goes (`move:arc:seat0`) and how a departure goes (`depart:slide`). */
function describeCue(cue: WelcomeCue): string {
  if (cue.kind === "depart") return `depart:${cue.how}`;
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
  it("brings the character in, carries it beside each message as it comes in, and tells it to leave", () => {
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
      [7050, "leave"],
      // Sent back by the welcome itself when nobody has said how it goes.
      [9050, "depart:slide"],
    ]);
  });

  it("flies it off with the shell, hands over as it lands as the avatar, and lets the landing be seen first", () => {
    expect(departureTimeline("fly").map(({ atMs, cue }) => [atMs, describeCue(cue)])).toEqual([
      [0, "fly"],
      [950, "hand-over"],
      [1650, "end"],
    ]);
  });

  it("slides it back to the first message otherwise, where the chat's picture takes over once it rests", () => {
    expect(departureTimeline("slide").map(({ atMs, cue }) => [atMs, describeCue(cue)])).toEqual([
      [0, "move:slide:seat0"],
      [600, "land"],
      [760, "hand-over"],
      [960, "end"],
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
    expect(stageAfter(stage, { kind: "leave" })).toMatchObject({ isLeaving: true, isFlown: false });
    expect(stageAfter(stage, { kind: "fly" }).isFlown).toBe(true);
    expect(stageAfter(stage, { kind: "hand-over" }).isHandedOver).toBe(true);
    expect(stageAfter(stage, { kind: "depart", how: "fly" })).toBe(stage);
    expect(stageAfter(stage, { kind: "end" })).toBe(stage);
  });
});

describe("playing the welcome", () => {
  it("keeps the suggestions waiting from the moment it is held until it is over, its character gone", () => {
    holdWelcome(CHAT);
    expect(isWelcomeComingIn(CHAT)).toBe(true);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(welcomeStage(CHAT)).toBeNull();

    play();
    playTo(cueAt("end") - 1);
    expect(isWelcomeComingIn(CHAT)).toBe(true);
    expect(welcomeStage(CHAT)?.isHandedOver).toBe(true);
    expect(welcomePhase(CHAT)).toBe("playing");

    playTo(cueAt("end"));
    expect(isWelcomeComingIn(CHAT)).toBe(false);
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
    playTo(cueAt("leave"));
    expect(welcomeStage(CHAT)?.isLeaving).toBe(true);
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

describe("sending the character off", () => {
  it("flies it off as soon as it is told so, hands over as it lands, and ends once the landing has been seen", () => {
    play();
    playTo(cueAt("leave"));
    departWelcome(CHAT, "fly");

    playTo(cueAt("fly", 0, "fly"));
    expect(welcomeStage(CHAT)).toMatchObject({ isFlown: true, isHandedOver: false });
    playTo(cueAt("hand-over", 0, "fly"));
    expect(welcomeStage(CHAT)?.isHandedOver).toBe(true);
    playTo(cueAt("end", 0, "fly") - 1);
    expect(isWelcomeComingIn(CHAT)).toBe(true);
    playTo(cueAt("end", 0, "fly"));
    expect(welcomePhase(CHAT)).toBe("over");
  });

  it("sends it off once: a later word, and the welcome's own, are dropped", () => {
    play();
    playTo(cueAt("leave"));
    departWelcome(CHAT, "slide");
    departWelcome(CHAT, "fly");

    playTo(cueAt("end", 0, "slide") - 1);
    expect(welcomeStage(CHAT)).toMatchObject({ isFlown: false, isHandedOver: true });
    expect(welcomeStage(CHAT)?.move).toMatchObject({ spot: { kind: "seat", index: 0 }, motion: "slide" });
    playTo(cueAt("end", 0, "slide"));
    expect(welcomePhase(CHAT)).toBe("over");
  });

  it("drops a word on how it goes before it is told to leave, and after the welcome is over", () => {
    play();
    playTo(cueAt("show", 2));
    departWelcome(CHAT, "fly");
    playTo(cueAt("leave"));
    expect(welcomeStage(CHAT)).toMatchObject({ isLeaving: true, isFlown: false });

    endWelcome(CHAT);
    departWelcome(CHAT, "fly");
    expect(welcomeStage(CHAT)).toBeNull();
  });

  it("sends it back to the first message itself when nobody says how it goes", () => {
    play();
    playTo(cueAt("depart") - 1);
    expect(welcomeStage(CHAT)?.move?.spot).toEqual({ kind: "seat", index: 2 });
    playTo(cueAt("depart"));
    expect(welcomeStage(CHAT)?.move).toMatchObject({ spot: { kind: "seat", index: 0 }, motion: "slide" });
    playTo(cueAt("end"));
    expect(welcomePhase(CHAT)).toBe("over");
  });

  it("takes one page's word on where it stands, and waits on that page rather than sending it back itself", () => {
    play();
    playTo(cueAt("show", 2));
    expect(claimWelcomeDeparture(CHAT)).toBe(false);
    playTo(cueAt("leave"));
    expect(claimWelcomeDeparture(CHAT)).toBe(true);
    expect(claimWelcomeDeparture(CHAT)).toBe(false);

    playTo(cueAt("depart"));
    expect(welcomeStage(CHAT)?.move?.spot).toEqual({ kind: "seat", index: 2 });
    departWelcome(CHAT, "fly");
    expect(welcomeStage(CHAT)?.isFlown).toBe(true);
  });

  it("takes no word on where it stands once it has been sent off, or the welcome is over", () => {
    play();
    playTo(cueAt("depart"));
    expect(claimWelcomeDeparture(CHAT)).toBe(false);

    endWelcome(CHAT);
    expect(claimWelcomeDeparture(CHAT)).toBe(false);
  });
});

describe("holding the desktop's avatar", () => {
  it("holds it from the welcome's start until the shell takes the character to fly", () => {
    holdWelcome(CHAT);
    expect(isAvatarHeldByWelcome(CHAT)).toBe(false);
    play();
    expect(isAvatarHeldByWelcome(CHAT)).toBe(true);
    playTo(cueAt("leave"));
    expect(isAvatarHeldByWelcome(CHAT)).toBe(true);

    departWelcome(CHAT, "fly");
    playTo(cueAt("fly", 0, "fly"));
    expect(isAvatarHeldByWelcome(CHAT)).toBe(false);
  });

  it("holds it until the welcome is over when the character slides back, or the welcome ends early", () => {
    play();
    playTo(cueAt("end") - 1);
    expect(isAvatarHeldByWelcome(CHAT)).toBe(true);
    playTo(cueAt("end"));
    expect(isAvatarHeldByWelcome(CHAT)).toBe(false);

    resetFirstRunWelcomeForTests();
    localStorage.clear();
    play();
    endWelcome(CHAT);
    expect(isAvatarHeldByWelcome(CHAT)).toBe(false);
  });

  it("tells whoever plays the welcome of each change as it comes, so the hold is let go with no redraw", () => {
    const told: string[] = [];
    play(() => told.push(`${welcomePhase(CHAT)}:${isAvatarHeldByWelcome(CHAT)}`));
    expect(told).toEqual([]);

    playTo(cueAt("leave"));
    expect(told[told.length - 1]).toBe("playing:true");
    departWelcome(CHAT, "fly");
    expect(told[told.length - 1]).toBe("playing:false");
    playTo(cueAt("end", 0, "fly"));
    expect(told[told.length - 1]).toBe("over:false");
  });

  it("holds nothing for another chat", () => {
    play();
    expect(isAvatarHeldByWelcome("another-chat")).toBe(false);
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

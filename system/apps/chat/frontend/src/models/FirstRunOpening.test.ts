import m from "mithril";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  holdOpening,
  isOpeningHeld,
  openingKeyStep,
  openingReachedIndex,
  pressOpeningKey,
  releaseOpeningKeys,
  resetFirstRunOpeningForTests,
  takeOpeningEntrance,
} from "./FirstRunOpening";
import type { OpeningKeyPress } from "./FirstRunOpening";

const CHAT = "agent-first-run";

function plain(key: string, isDraftEmpty = true): OpeningKeyPress {
  return { key, isPlain: true, isDraftEmpty };
}

beforeEach(() => {
  resetFirstRunOpeningForTests();
  vi.spyOn(m, "redraw").mockImplementation(() => undefined);
});

describe("the keys that walk the opening", () => {
  it("reach the suggestion nearest the composer first from an empty draft, then climb and stop at the top", () => {
    expect(openingKeyStep(plain("ArrowUp"), null, 3)).toEqual({ reached: 2, picked: null, isConsumed: true });
    expect(openingKeyStep(plain("ArrowUp"), 2, 3)).toEqual({ reached: 1, picked: null, isConsumed: true });
    expect(openingKeyStep(plain("ArrowUp"), 0, 3)).toEqual({ reached: 0, picked: null, isConsumed: true });
  });

  it("leave ArrowUp to a draft with text in it", () => {
    expect(openingKeyStep(plain("ArrowUp", false), null, 3)).toEqual({
      reached: null,
      picked: null,
      isConsumed: false,
    });
  });

  it("come back down with ArrowDown, and past the nearest return to the text", () => {
    expect(openingKeyStep(plain("ArrowDown"), 0, 3)).toEqual({ reached: 1, picked: null, isConsumed: true });
    expect(openingKeyStep(plain("ArrowDown"), 2, 3)).toEqual({ reached: null, picked: null, isConsumed: true });
    expect(openingKeyStep(plain("ArrowDown"), null, 3)).toEqual({ reached: null, picked: null, isConsumed: false });
  });

  it("pick the reached suggestion on Enter, and leave Enter to the composer with none reached", () => {
    expect(openingKeyStep(plain("Enter"), 1, 3)).toEqual({ reached: null, picked: 1, isConsumed: true });
    expect(openingKeyStep(plain("Enter"), null, 3)).toEqual({ reached: null, picked: null, isConsumed: false });
  });

  it("let go on Escape, and on any other key, which goes on to the draft", () => {
    expect(openingKeyStep(plain("Escape"), 1, 3)).toEqual({ reached: null, picked: null, isConsumed: true });
    expect(openingKeyStep(plain("Escape"), null, 3)).toEqual({ reached: null, picked: null, isConsumed: false });
    expect(openingKeyStep(plain("h"), 1, 3)).toEqual({ reached: null, picked: null, isConsumed: false });
    expect(openingKeyStep({ key: "Enter", isPlain: false, isDraftEmpty: true }, 1, 3)).toEqual({
      reached: null,
      picked: null,
      isConsumed: false,
    });
  });

  it("change nothing on a modifier pressed alone", () => {
    expect(openingKeyStep({ key: "Shift", isPlain: false, isDraftEmpty: true }, 1, 3)).toEqual({
      reached: 1,
      picked: null,
      isConsumed: false,
    });
  });

  it("keep what they reached for the chat between presses, and forget it when let go", () => {
    expect(pressOpeningKey(CHAT, plain("ArrowUp"), 3)).toEqual({ picked: null, isConsumed: true });
    expect(pressOpeningKey(CHAT, plain("ArrowUp"), 3)).toEqual({ picked: null, isConsumed: true });
    expect(openingReachedIndex(CHAT, 3)).toBe(1);
    expect(openingReachedIndex("agent-other", 3)).toBeNull();

    expect(pressOpeningKey(CHAT, plain("Enter"), 3)).toEqual({ picked: 1, isConsumed: true });
    expect(openingReachedIndex(CHAT, 3)).toBeNull();

    pressOpeningKey(CHAT, plain("ArrowUp"), 3);
    releaseOpeningKeys(CHAT);
    expect(openingReachedIndex(CHAT, 3)).toBeNull();
  });

  it("reach nothing past the suggestions there are now", () => {
    pressOpeningKey(CHAT, plain("ArrowUp"), 3);
    expect(openingReachedIndex(CHAT, 2)).toBeNull();
  });
});

describe("holding the opening back", () => {
  it("holds until every hold is let go, each once, and redraws as one goes", () => {
    const first = holdOpening(CHAT);
    const second = holdOpening(CHAT);
    expect(isOpeningHeld(CHAT)).toBe(true);
    expect(isOpeningHeld("agent-other")).toBe(false);

    first();
    first();
    expect(isOpeningHeld(CHAT)).toBe(true);
    second();
    expect(isOpeningHeld(CHAT)).toBe(false);
    expect(m.redraw).toHaveBeenCalledTimes(2);
  });
});

describe("the opening's entrance", () => {
  it("is taken once per chat", () => {
    expect(takeOpeningEntrance(CHAT)).toBe(true);
    expect(takeOpeningEntrance(CHAT)).toBe(false);
    expect(takeOpeningEntrance("agent-other")).toBe(true);
  });
});

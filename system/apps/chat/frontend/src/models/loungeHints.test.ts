// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { hasSeenLoungeHint, isLounge, markLoungeHintSeen, resetLoungeHintsForTests } from "./loungeHints";

beforeEach(() => {
  window.localStorage.clear();
  resetLoungeHintsForTests();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("isLounge", () => {
  it("is the room titled Lounge, whatever the case and the space around it", () => {
    expect(isLounge({ kind: "room", title: "Lounge" })).toBe(true);
    expect(isLounge({ kind: "room", title: "lounge" })).toBe(true);
    expect(isLounge({ kind: "room", title: " LOUNGE " })).toBe(true);
  });

  it("is no other room, and no agent chat that carries the title", () => {
    expect(isLounge({ kind: "room", title: "Lounge 2" })).toBe(false);
    expect(isLounge({ kind: "room", title: "Planning" })).toBe(false);
    expect(isLounge({ kind: "agent", title: "Lounge" })).toBe(false);
    expect(isLounge({ kind: "provisional", title: "Lounge" })).toBe(false);
  });
});

describe("the record of the hints this browser has shown", () => {
  it("keeps each hint by itself, in storage, where another page of this browser reads it", () => {
    expect(hasSeenLoungeHint("row")).toBe(false);
    expect(hasSeenLoungeHint("composer")).toBe(false);

    markLoungeHintSeen("composer");

    expect(hasSeenLoungeHint("composer")).toBe(true);
    expect(hasSeenLoungeHint("row")).toBe(false);
    // Another page starts with nothing in memory and reads the same storage.
    resetLoungeHintsForTests();
    expect(hasSeenLoungeHint("composer")).toBe(true);
    expect(hasSeenLoungeHint("row")).toBe(false);
  });

  it("reads storage, under the key each hint is kept by, only until it says the hint was seen", () => {
    const getItem = vi.spyOn(Storage.prototype, "getItem");
    expect(hasSeenLoungeHint("row")).toBe(false);
    expect(hasSeenLoungeHint("composer")).toBe(false);
    window.localStorage.setItem("chat-lounge-row-hint-seen", "true");
    window.localStorage.setItem("chat-lounge-composer-hint-seen", "true");
    getItem.mockClear();

    expect(hasSeenLoungeHint("row")).toBe(true);
    expect(hasSeenLoungeHint("row")).toBe(true);
    expect(hasSeenLoungeHint("composer")).toBe(true);
    expect(hasSeenLoungeHint("composer")).toBe(true);

    expect(getItem.mock.calls).toEqual([["chat-lounge-row-hint-seen"], ["chat-lounge-composer-hint-seen"]]);
  });

  it("holds for the page's lifetime in a browser that refuses storage", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("storage is refused");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("storage is refused");
    });
    expect(hasSeenLoungeHint("row")).toBe(false);

    markLoungeHintSeen("row");

    expect(hasSeenLoungeHint("row")).toBe(true);
    expect(hasSeenLoungeHint("composer")).toBe(false);
  });
});

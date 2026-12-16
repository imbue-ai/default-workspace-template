import { afterEach, describe, expect, it, vi } from "vitest";
import { chromeRingAfterTravel } from "./chromeRing";
import type { ChromeAnchor } from "./tourCards";

afterEach(() => vi.useRealTimers());

/** The ring's timing over a chrome that lists what it is told, with a bubble that takes ``travelMs`` to arrive. */
function ring(travelMs: number | null): {
  highlight: (anchor: ChromeAnchor | null) => void;
  told: (ChromeAnchor | null)[];
  setTravelMs: (next: number | null) => void;
} {
  const told: (ChromeAnchor | null)[] = [];
  let current = travelMs;
  const highlight = chromeRingAfterTravel({ send: (anchor) => told.push(anchor), travelMs: () => current });
  return { highlight, told, setTravelMs: (next) => (current = next) };
}

describe("chromeRingAfterTravel", () => {
  it("tells the chrome at once when nothing travels", () => {
    const { highlight, told } = ring(null);
    highlight("share");
    highlight("help");
    highlight(null);
    expect(told).toEqual(["share", "help", null]);
  });

  it("clears the last card's ring as the bubble sets off, and names the next control once it has arrived", () => {
    vi.useFakeTimers();
    const { highlight, told, setTravelMs } = ring(null);
    // The tour's first card about the chrome with no card on screen before it: nothing travels.
    highlight("settings");
    expect(told).toEqual(["settings"]);

    setTravelMs(300);
    highlight("share");
    expect(told).toEqual(["settings", null]);
    vi.advanceTimersByTime(299);
    expect(told).toEqual(["settings", null]);
    vi.advanceTimersByTime(1);
    expect(told).toEqual(["settings", null, "share"]);
  });

  it("says nothing to clear when no control was ringed before the bubble set off", () => {
    vi.useFakeTimers();
    const { highlight, told } = ring(300);
    highlight("workspace-switcher");
    expect(told).toEqual([]);
    vi.advanceTimersByTime(300);
    expect(told).toEqual(["workspace-switcher"]);
  });

  it("never names a control the tour has moved on from before the bubble arrived", () => {
    vi.useFakeTimers();
    const { highlight, told } = ring(300);
    highlight("share");
    vi.advanceTimersByTime(200);
    // Next pressed again on the way: the wait starts over for the control the bubble is now bound for.
    highlight("help");
    vi.advanceTimersByTime(299);
    expect(told).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(told).toEqual(["help"]);

    // The tour leaves the chrome, or ends, while a ring waits: the chrome never hears of that control.
    highlight("settings");
    highlight(null);
    vi.advanceTimersByTime(1000);
    expect(told).toEqual(["help", null]);
  });
});

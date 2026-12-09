import { describe, expect, it } from "vitest";
import { placePopover, popoverArrowClass, popoverArrowStyle, popoverCardClass } from "./popover";

const VIEWPORT = { width: 1000, height: 800 };
const CARD = { width: 200, height: 100 };

describe("popoverCardClass", () => {
  it("is the overlay card, with the caller's classes after it", () => {
    expect(popoverCardClass()).toBe("rounded-xl border border-border bg-surface-overlay shadow-overlay");
    expect(popoverCardClass("fixed p-4")).toBe(
      "rounded-xl border border-border bg-surface-overlay shadow-overlay fixed p-4",
    );
  });
});

describe("placePopover", () => {
  it("goes below its target, centred on it, when there is room", () => {
    const placement = placePopover({ left: 400, top: 100, width: 40, height: 20 }, CARD, VIEWPORT);
    expect(placement).toEqual({ side: "below", left: 320, top: 130, arrowOffset: 100 });
  });

  it("goes above when there is no room below, then to the right, then to the left", () => {
    expect(placePopover({ left: 400, top: 760, width: 40, height: 20 }, CARD, VIEWPORT).side).toBe("above");
    const tall = { width: 200, height: 780 };
    expect(placePopover({ left: 100, top: 380, width: 40, height: 20 }, tall, VIEWPORT).side).toBe("right");
    expect(placePopover({ left: 900, top: 380, width: 40, height: 20 }, tall, VIEWPORT).side).toBe("left");
  });

  it("stays inside the margin and keeps the arrow on the target", () => {
    const placement = placePopover({ left: 0, top: 100, width: 20, height: 20 }, CARD, VIEWPORT);
    expect(placement.left).toBe(8);
    expect(placement.arrowOffset).toBe(14);
  });

  it("takes its gap, margin, arrow inset and order of sides from the caller", () => {
    const placement = placePopover({ left: 0, top: 100, width: 20, height: 20 }, CARD, VIEWPORT, {
      gap: 12,
      margin: 12,
      arrowInset: 16,
    });
    expect(placement).toEqual({ side: "below", left: 12, top: 132, arrowOffset: 16 });
    const beside = placePopover({ left: 400, top: 100, width: 40, height: 20 }, CARD, VIEWPORT, {
      sides: ["right", "below"],
    });
    expect(beside.side).toBe("right");
  });

  it("falls back to the first side, held in the viewport, when no side has room", () => {
    const huge = { width: 990, height: 790 };
    const placement = placePopover({ left: 480, top: 390, width: 40, height: 20 }, huge, VIEWPORT);
    expect(placement.side).toBe("below");
    expect(placement.top).toBe(8);
  });
});

describe("the arrow", () => {
  it("is bordered on the two sides that face the target", () => {
    expect(popoverArrowClass("below")).toContain("border-t border-l");
    expect(popoverArrowClass("above")).toContain("border-b border-r");
    expect(popoverArrowClass("right", "tour-arrow")).toMatch(/^tour-arrow .*border-b border-l$/);
    expect(popoverArrowClass("left")).toContain("border-t border-r");
  });

  it("sits on the edge that faces the target, centred on the offset", () => {
    expect(popoverArrowStyle("below", 50)).toEqual({ top: "-6px", left: "45px" });
    expect(popoverArrowStyle("above", 50)).toEqual({ bottom: "-6px", left: "45px" });
    expect(popoverArrowStyle("right", 50)).toEqual({ left: "-6px", top: "45px" });
    expect(popoverArrowStyle("left", 50)).toEqual({ right: "-6px", top: "45px" });
  });
});

describe("a popover with its own corner and edge", () => {
  it("swaps the corner and takes the 2px selected edge, arrow included", () => {
    const card = popoverCardClass({ radius: "rounded-(--desk-bubble-radius)", edge: "selected", extra: "p-2" });
    expect(card).toBe(
      "rounded-(--desk-bubble-radius) border-2 border-border-selected bg-surface-overlay shadow-overlay p-2",
    );
    const arrow = popoverArrowClass("above", { edge: "selected" });
    expect(arrow).toContain("border-border-selected");
    expect(arrow).toContain("border-b-2 border-r-2");
    expect(popoverArrowStyle("above", 50, "selected")).toEqual({ bottom: "-7px", left: "45px" });
  });
});

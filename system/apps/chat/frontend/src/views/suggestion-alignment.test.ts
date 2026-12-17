// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { followComposerText } from "./suggestion-alignment";

// jsdom lays nothing out, so each element is told where it stands. The strip's words move with the margin the
// follower sets, as a browser's layout would move them.
const FACE_GUTTER_PX = 32;

let panel: HTMLElement;
let layer: HTMLElement;
let shift: HTMLElement;
let field: HTMLTextAreaElement;

function rectAt(left: number): DOMRect {
  return { left, right: left, top: 0, bottom: 0, width: 0, height: 0, x: left, y: 0, toJSON: () => ({}) };
}

function marginLeft(): number {
  return Number.parseFloat(shift.style.marginLeft) || 0;
}

/** Stand ``element`` at ``left``, plus however far the strip has been moved when it is part of the strip. */
function standAt(element: Element, left: number, movesWithStrip: boolean): void {
  vi.spyOn(element, "getBoundingClientRect").mockImplementation(() =>
    rectAt(left + (movesWithStrip ? marginLeft() : 0)),
  );
}

/** A composer's field whose box starts at ``left``, with 4px of padding before its text. */
function composerFieldAt(left: number): HTMLTextAreaElement {
  const textbox = document.createElement("textarea");
  textbox.className = "message-input-textbox";
  textbox.style.paddingLeft = "4px";
  standAt(textbox, left, false);
  vi.spyOn(textbox, "getClientRects").mockImplementation(() => [rectAt(left)] as unknown as DOMRectList);
  return textbox;
}

/** Put a strip in the layer whose edge stands at ``left`` before it is moved: with a pill whose label starts
 *  ``labelInset`` past that, or with its pills folded away for a null inset. */
function drawStrip(left: number, labelInset: number | null): void {
  shift.replaceChildren();
  const strip = document.createElement("div");
  strip.className = "suggestion-strip";
  standAt(strip, left, true);
  if (labelInset !== null) {
    const label = document.createElement("span");
    label.className = "suggestion-pill-label";
    standAt(label, left + labelInset, true);
    strip.appendChild(label);
  }
  shift.appendChild(strip);
}

beforeEach(() => {
  panel = document.createElement("div");
  panel.className = "chat-panel";
  layer = document.createElement("div");
  layer.className = "suggestion-layer";
  shift = document.createElement("div");
  shift.className = "suggestion-layer-shift";
  // What the page's style starts the strip with: the composer's box, a face's width in from the column's edge.
  shift.style.paddingLeft = `${FACE_GUTTER_PX}px`;
  layer.appendChild(shift);
  field = composerFieldAt(140);
  panel.append(layer, field);
  document.body.appendChild(panel);
});

afterEach(() => {
  panel.remove();
  vi.restoreAllMocks();
});

describe("the strip above the composer", () => {
  it("is moved so its pills' words start where the composer's text does", () => {
    // The composer's text starts at 144; the first label stands at 132 + 24.
    drawStrip(132, 24);

    followComposerText(layer).afterDraw();

    expect(marginLeft()).toBe(-12);
    expect(shift.querySelector(".suggestion-pill-label")!.getBoundingClientRect().left).toBe(144);
  });

  it("stays put on a draw that finds it already lined up", () => {
    drawStrip(132, 24);
    const follower = followComposerText(layer);
    follower.afterDraw();
    const set = vi.spyOn(shift.style, "marginLeft", "set");

    follower.afterDraw();

    expect(set).not.toHaveBeenCalled();
    expect(marginLeft()).toBe(-12);
  });

  it("follows the composer's text when it moves, as when the text takes a second line", () => {
    drawStrip(132, 24);
    const follower = followComposerText(layer);
    follower.afterDraw();

    // The buttons moved under the text, which now starts at the box's edge.
    standAt(field, 125, false);
    follower.afterDraw();

    expect(shift.querySelector(".suggestion-pill-label")!.getBoundingClientRect().left).toBe(129);
    expect(marginLeft()).toBe(-27);
  });

  it("is never moved past the column's own edge", () => {
    drawStrip(132, 24);
    standAt(field, 60, false);

    followComposerText(layer).afterDraw();

    // The padding the style starts it with is taken back whole, and no more.
    expect(marginLeft()).toBe(-FACE_GUTTER_PX);
  });

  it("is lined up by where a pill's label would start while its pills are folded away", () => {
    drawStrip(132, null);

    followComposerText(layer).afterDraw();

    // 144 less the pill's edge, padding, number and gap (24.25px), from an edge at 132.
    expect(marginLeft()).toBe(-12.25);
  });

  it("stays where the style puts it with no composer to measure", () => {
    drawStrip(132, 24);
    const follower = followComposerText(layer);
    follower.afterDraw();
    expect(shift.style.marginLeft).not.toBe("");

    field.remove();
    follower.afterDraw();

    expect(shift.style.marginLeft).toBe("");
  });

  it("stays where the style puts it while the composer is not laid out", () => {
    drawStrip(132, 24);
    vi.spyOn(field, "getClientRects").mockImplementation(() => [] as unknown as DOMRectList);

    followComposerText(layer).afterDraw();

    expect(shift.style.marginLeft).toBe("");
  });

  it("does nothing while the layer holds no strip", () => {
    shift.remove();

    expect(() => followComposerText(layer).afterDraw()).not.toThrow();
  });

  it("measures the composer of its own chat panel only", () => {
    const elsewhere = composerFieldAt(400);
    document.body.appendChild(elsewhere);
    drawStrip(132, 24);

    followComposerText(layer).afterDraw();

    expect(marginLeft()).toBe(-12);
    elsewhere.remove();
  });
});

describe("between draws", () => {
  it("lines the strip up again when the composer's field, the layer, or the strip changes size", () => {
    const observed: Element[] = [];
    let onResize: () => void = () => undefined;
    class FakeResizeObserver {
      constructor(callback: () => void) {
        onResize = callback;
      }
      observe(element: Element): void {
        observed.push(element);
      }
      unobserve(element: Element): void {
        observed.splice(observed.indexOf(element), 1);
      }
      disconnect(): void {
        observed.length = 0;
      }
    }
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    drawStrip(132, 24);
    const follower = followComposerText(layer);
    follower.afterDraw();
    expect(observed).toEqual([layer, field, shift]);

    // The pills' numbers changed width as their face arrived: the label now starts further in.
    drawStrip(132, 26);
    onResize();
    expect(shift.querySelector(".suggestion-pill-label")!.getBoundingClientRect().left).toBe(144);

    // Another composer field takes the first one's place: the new one is watched, the old one let go.
    const next = composerFieldAt(150);
    field.replaceWith(next);
    follower.afterDraw();
    expect(observed).toEqual([layer, shift, next]);

    follower.stop();
    expect(observed).toEqual([]);
    vi.unstubAllGlobals();
  });
});

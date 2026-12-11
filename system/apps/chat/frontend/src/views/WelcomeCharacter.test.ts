// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Mock } from "vitest";
import type { ViewportBox } from "@imbue/workspace-ui/src/app_contract";
import { openingStage, stageAfter } from "../models/FirstRunWelcome";
import type { WelcomeMove, WelcomeStage } from "../models/FirstRunWelcome";
import { WelcomeCharacter } from "./WelcomeCharacter";

const WELCOME = ["seed:0", "seed:1", "seed:2"];
const MIDDLE: WelcomeMove = { spot: { kind: "middle" }, motion: "place", durationMs: 0 };

/** A flight the character was sent on, as the page's animation of it. */
interface Flight {
  playState: AnimationPlayState;
  cancel: ReturnType<typeof vi.fn>;
}

let animate: ReturnType<typeof vi.fn>;
let flights: Flight[];
// The fade the character's hand-over runs: an animation of the element's that is not a flight.
let fade: { cancel: ReturnType<typeof vi.fn> };
let scroller: HTMLElement;
let box: HTMLElement;
let stage: WelcomeStage;
let onLeave: Mock<(box: ViewportBox | null) => void>;

function rect(top: number, width = 0): DOMRect {
  return { top, left: 0, width, height: 0, bottom: top, right: width, x: 0, y: top } as DOMRect;
}

/** The transcript as the character sees it: a 500px-high scroller 50px down the page, and the welcome's box 100px
 *  down, 600px wide, with its messages 60px apart. */
function mountWelcome(): void {
  scroller = document.createElement("main");
  scroller.className = "transcript-scroll";
  Object.defineProperty(scroller, "clientHeight", { value: 500 });
  scroller.getBoundingClientRect = () => rect(50);
  box = document.createElement("div");
  box.getBoundingClientRect = () => rect(100, 600);
  scroller.appendChild(box);
  document.body.appendChild(scroller);
  m.mount(box, {
    view: () => [
      ...WELCOME.map((eventId, index) =>
        m("div", {
          id: eventId,
          oncreate: (vnode: m.VnodeDOM) => {
            (vnode.dom as HTMLElement).getBoundingClientRect = () => rect(100 + 60 * index);
          },
        }),
      ),
      m(WelcomeCharacter, { stage, onLeave }),
    ],
  });
}

function character(): HTMLElement {
  return box.querySelector<HTMLElement>("[data-welcome-character]") as HTMLElement;
}

/** The character's translate and scale. */
function placeOf(element: HTMLElement): { x: number; y: number; scale: number } {
  const match = /translate\((-?[\d.]+)px, (-?[\d.]+)px\) scale\(([\d.]+)\)/.exec(element.style.transform);
  return { x: Number(match?.[1]), y: Number(match?.[2]), scale: Number(match?.[3]) };
}

function send(move: WelcomeMove): void {
  stage = stageAfter(stage, { kind: "move", move });
  m.redraw.sync();
}

beforeEach(() => {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
  flights = [];
  animate = vi.fn(() => {
    const flight: Flight = { playState: "running", cancel: vi.fn() };
    flights.push(flight);
    return flight;
  });
  fade = { cancel: vi.fn() };
  Object.defineProperty(HTMLElement.prototype, "animate", { value: animate, configurable: true });
  Object.defineProperty(HTMLElement.prototype, "getAnimations", { value: () => [fade], configurable: true });
  stage = openingStage(WELCOME);
  onLeave = vi.fn();
});

afterEach(() => {
  m.mount(box, null);
  document.body.replaceChildren();
  Reflect.deleteProperty(HTMLElement.prototype, "animate");
  Reflect.deleteProperty(HTMLElement.prototype, "getAnimations");
  vi.unstubAllGlobals();
});

describe("the welcome's character", () => {
  it("is unseen until it is first sent somewhere, then stands full size in the middle of what the chat shows", () => {
    mountWelcome();
    expect(character().style.visibility).toBe("hidden");

    send(MIDDLE);
    expect(character().style.visibility).toBe("visible");
    const place = placeOf(character());
    // Centred across the box, and centred 42% of the way down the scroller's 500px.
    expect(place.x).toBeCloseTo((600 - 160) / 2);
    expect(place.y).toBeCloseTo(50 + 500 * 0.42 - 100 - 160 / 2);
    expect(place.scale).toBe(1);
    expect(animate).not.toHaveBeenCalled();
  });

  it("is carried over an arc into the face beside a message, as big as the body in the chat's picture", () => {
    mountWelcome();
    send(MIDDLE);
    send({ spot: { kind: "seat", index: 1 }, motion: "arc", durationMs: 600 });

    const seated = placeOf(character());
    // The picture is 24px and its body spans 80% of it, centred.
    expect(seated.scale).toBeCloseTo(19.2 / 160);
    expect(seated.x).toBeCloseTo(2.4);
    expect(seated.y).toBeCloseTo(60 + 2.4);
    expect(animate).toHaveBeenCalledTimes(1);
    const [keyframes, options] = animate.mock.calls[0] as [Keyframe[], KeyframeAnimationOptions];
    expect(options.duration).toBe(600);
    expect(keyframes.map((frame) => frame.transform)).toEqual([
      expect.stringContaining("scale(1)"),
      expect.any(String),
      character().style.transform,
    ]);
    // The peak is lifted above both ends.
    const peak = /translate\(-?[\d.]+px, (-?[\d.]+)px\)/.exec(String(keyframes[1].transform));
    expect(Number(peak?.[1])).toBeLessThan(seated.y);
  });

  it("glides straight from one face to the next", () => {
    mountWelcome();
    send({ spot: { kind: "seat", index: 0 }, motion: "place", durationMs: 0 });
    send({ spot: { kind: "seat", index: 2 }, motion: "glide", durationMs: 260 });

    const [keyframes] = animate.mock.calls[0] as [Keyframe[]];
    const ys = keyframes.map((frame) =>
      Number(/translate\(-?[\d.]+px, (-?[\d.]+)px\)/.exec(String(frame.transform))?.[1]),
    );
    expect(ys).toHaveLength(2);
    expect(ys[0]).toBeCloseTo(2.4);
    expect(ys[1]).toBeCloseTo(120 + 2.4);
  });

  it("slides straight back up to the first face, easing in and out", () => {
    mountWelcome();
    send({ spot: { kind: "seat", index: 2 }, motion: "place", durationMs: 0 });
    send({ spot: { kind: "seat", index: 0 }, motion: "slide", durationMs: 600 });

    const [keyframes, options] = animate.mock.calls[0] as [Keyframe[], KeyframeAnimationOptions];
    const ys = keyframes.map((frame) =>
      Number(/translate\(-?[\d.]+px, (-?[\d.]+)px\)/.exec(String(frame.transform))?.[1]),
    );
    expect(ys).toHaveLength(2);
    expect(ys[0]).toBeCloseTo(120 + 2.4);
    expect(ys[1]).toBeCloseTo(2.4);
    expect(options).toEqual({ duration: 600, easing: "cubic-bezier(0.45, 0, 0.2, 1)" });
  });

  it("is put straight where it was last sent when it comes back on the page mid-flight", () => {
    stage = stageAfter(stage, {
      kind: "move",
      move: { spot: { kind: "seat", index: 2 }, motion: "arc", durationMs: 600 },
    });
    mountWelcome();
    expect(placeOf(character()).y).toBeCloseTo(120 + 2.4);
    expect(animate).not.toHaveBeenCalled();
  });

  it("follows its face when the layout moves it, and stays put on a redraw that does not", () => {
    mountWelcome();
    send({ spot: { kind: "seat", index: 1 }, motion: "place", durationMs: 0 });
    m.redraw.sync();
    expect(animate).not.toHaveBeenCalled();

    const piece = document.getElementById(WELCOME[1]) as HTMLElement;
    piece.getBoundingClientRect = () => rect(190);
    m.redraw.sync();
    expect(placeOf(character()).y).toBeCloseTo(90 + 2.4);
    expect(animate).toHaveBeenCalledTimes(1);
  });

  it("finds its seat inside its own stretch when the document holds another element of the same id", () => {
    const copy = document.createElement("div");
    copy.id = WELCOME[1];
    copy.getBoundingClientRect = () => rect(900);
    document.body.appendChild(copy);
    mountWelcome();
    send({ spot: { kind: "seat", index: 1 }, motion: "place", durationMs: 0 });

    expect(placeOf(character()).y).toBeCloseTo(60 + 2.4);
  });

  it("sets off from where it is drawn when its face moves mid-flight, and ends only that flight", () => {
    mountWelcome();
    send(MIDDLE);
    send({ spot: { kind: "seat", index: 1 }, motion: "arc", durationMs: 600 });
    const drawn = vi.spyOn(window, "getComputedStyle").mockReturnValue({
      transform: "matrix(0.5, 0, 0, 0.5, 130, 75)",
    } as CSSStyleDeclaration);

    const piece = document.getElementById(WELCOME[1]) as HTMLElement;
    piece.getBoundingClientRect = () => rect(190);
    m.redraw.sync();
    drawn.mockRestore();

    expect(flights).toHaveLength(2);
    expect(flights[0].cancel).toHaveBeenCalledTimes(1);
    expect(fade.cancel).not.toHaveBeenCalled();
    const [keyframes] = animate.mock.calls[1] as [Keyframe[]];
    expect(keyframes[0].transform).toBe("translate(130px, 75px) scale(0.5)");
    expect(keyframes[keyframes.length - 1].transform).toBe(character().style.transform);
    expect(placeOf(character()).y).toBeCloseTo(90 + 2.4);
  });

  it("sets off from where it was last sent once its flight is over", () => {
    mountWelcome();
    send({ spot: { kind: "seat", index: 0 }, motion: "place", durationMs: 0 });
    send({ spot: { kind: "seat", index: 1 }, motion: "glide", durationMs: 260 });
    const landed = character().style.transform;
    flights[0].playState = "finished";
    const drawn = vi.spyOn(window, "getComputedStyle").mockReturnValue({
      transform: "matrix(0.5, 0, 0, 0.5, 130, 75)",
    } as CSSStyleDeclaration);

    send({ spot: { kind: "seat", index: 2 }, motion: "glide", durationMs: 260 });
    drawn.mockRestore();

    const [keyframes] = animate.mock.calls[1] as [Keyframe[]];
    expect(keyframes[0].transform).toBe(landed);
  });

  it("is drawn in the desktop character's colour, the workspace colour's primary where no theme fixes it", () => {
    mountWelcome();
    send(MIDDLE);
    const body = character().querySelector<SVGPathElement>("[data-character-path]");
    expect(body?.style.fill).toBe("var(--desk-avatar-color, var(--color-surface-primary-bold))");
  });

  it("fades out as the chat's picture takes over", () => {
    mountWelcome();
    send(MIDDLE);
    expect(character().classList.contains("opacity-0")).toBe(false);
    stage = stageAfter(stage, { kind: "hand-over" });
    m.redraw.sync();
    expect(character().classList.contains("opacity-0")).toBe(true);
  });

  it("says once, as it is told to leave, the box its body is drawn in", () => {
    mountWelcome();
    send({ spot: { kind: "seat", index: 2 }, motion: "place", durationMs: 0 });
    character().getBoundingClientRect = () => DOMRect.fromRect({ x: 2.4, y: 222.4, width: 19.2, height: 19.2 });
    m.redraw.sync();
    expect(onLeave).not.toHaveBeenCalled();

    stage = stageAfter(stage, { kind: "leave" });
    m.redraw.sync();
    m.redraw.sync();

    expect(onLeave.mock.calls).toEqual([[{ x: 2.4, y: 222.4, width: 19.2, height: 19.2 }]]);
  });

  it("says it is drawn nowhere when it leaves from a frame that is not laid out", () => {
    mountWelcome();
    send({ spot: { kind: "seat", index: 2 }, motion: "place", durationMs: 0 });

    stage = stageAfter(stage, { kind: "leave" });
    m.redraw.sync();

    expect(onLeave.mock.calls).toEqual([[null]]);
  });

  it("is not drawn once the shell has taken it to fly", () => {
    mountWelcome();
    send({ spot: { kind: "seat", index: 2 }, motion: "place", durationMs: 0 });
    stage = stageAfter(stageAfter(stage, { kind: "leave" }), { kind: "fly" });
    m.redraw.sync();

    expect(character().style.visibility).toBe("hidden");
  });
});

// @vitest-environment jsdom
/**
 * The agent's character in flight from a page into the avatar: drawn first where the page drew it, then flown along
 * its curve over the flight's time and left landed, its shadow coming in only near the ground, and stopped once the
 * view takes it down.
 */
import "../testing/dom";
import { AVATAR_FLIGHT_MS } from "@imbue/workspace-ui/src/app_contract";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FLIGHT_SAMPLES } from "../geometry/avatarFlight";
import { AvatarFlight } from "./AvatarFlight";

/** Where a page drew the character, at twice the avatar's size, and where the avatar is. */
const FROM = { x: 300, y: 400, width: 96, height: 96 };
const TO = { x: 900, y: 700, width: 48, height: 48 };

interface Started {
  element: Element;
  keyframes: Keyframe[];
  options: KeyframeAnimationOptions;
  cancel: ReturnType<typeof vi.fn>;
}

let started: Started[];

function flier(root: HTMLElement): HTMLElement {
  return root.querySelector("[data-avatar-flight]") as HTMLElement;
}

beforeEach(() => {
  started = [];
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
  Object.defineProperty(Element.prototype, "animate", {
    value(this: Element, keyframes: Keyframe[], options: KeyframeAnimationOptions) {
      const animation = { element: this, keyframes, options, cancel: vi.fn() };
      started.push(animation);
      return animation;
    },
    configurable: true,
  });
});

afterEach(() => {
  unmountViews();
  Reflect.deleteProperty(Element.prototype, "animate");
  vi.unstubAllGlobals();
});

describe("the character in flight", () => {
  it("is drawn first where the page drew it, laid out at the avatar's size, over everything and out of reach", () => {
    const root = mountView(() => m(AvatarFlight, { from: FROM, to: TO, mood: "idle" }));

    const element = flier(root);
    expect(element.style.transform).toBe("translate(300px, 400px) scale(2)");
    expect(element.style.width).toBe("48px");
    expect(element.style.height).toBe("48px");
    expect(element.classList).toContain("pointer-events-none");
    expect(element.classList).toContain("fixed");
    expect(element.classList).toContain("z-floating");
    expect(element.getAttribute("aria-hidden")).toBe("true");
    expect(element.querySelector('[data-avatar-kind="character"]')).not.toBeNull();
  });

  it("flies along its curve into the avatar over the flight's time, easing in and out, and stays landed", () => {
    const root = mountView(() => m(AvatarFlight, { from: FROM, to: TO, mood: "idle" }));

    const flight = started.find((animation) => animation.element === flier(root));
    expect(flight).toBeDefined();
    const transforms = flight?.keyframes.map((frame) => frame.transform);
    expect(transforms).toHaveLength(FLIGHT_SAMPLES);
    expect(transforms?.[0]).toBe(flier(root).style.transform);
    expect(transforms?.[FLIGHT_SAMPLES - 1]).toBe("translate(900px, 700px) scale(1)");
    expect(flight?.options).toEqual({
      duration: AVATAR_FLIGHT_MS,
      easing: "cubic-bezier(0.45, 0, 0.2, 1)",
      fill: "forwards",
    });
  });

  it("brings its shadow in only once it nears the ground, over the same time", () => {
    const root = mountView(() => m(AvatarFlight, { from: FROM, to: TO, mood: "idle" }));

    const shadow = root.querySelector("[data-character-shadow]");
    const fade = started.find((animation) => animation.element === shadow);
    expect(fade?.keyframes).toEqual([{ opacity: 0 }, { opacity: 0, offset: 0.55 }, { opacity: 1 }]);
    expect(fade?.options.duration).toBe(AVATAR_FLIGHT_MS);
    expect(fade?.options.fill).toBe("forwards");
  });

  it("stops flying once it is taken down", () => {
    mountView(() => m(AvatarFlight, { from: FROM, to: TO, mood: "idle" }));
    expect(started).toHaveLength(2);

    unmountViews();

    for (const animation of started) expect(animation.cancel).toHaveBeenCalledTimes(1);
  });
});

// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AVATAR_SPIN_IN_MS, AVATAR_SPIN_OUT_MS } from "../model/avatarVisit";
import { showAvatarSpin, stopAvatarSpin } from "./avatarSpin";

interface Started {
  element: Element;
  keyframes: Keyframe[];
  options: KeyframeAnimationOptions;
  cancel: ReturnType<typeof vi.fn>;
}

let started: Started[];

beforeEach(() => {
  started = [];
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
  Reflect.deleteProperty(Element.prototype, "animate");
});

/** The avatar's box holding a character whose floor shadow is drawn in its own group. */
function avatarBox(): { box: HTMLElement; shadowGroup: Element } {
  const box = document.createElement("button");
  box.innerHTML = "<svg><g data-shadow-group><ellipse data-character-shadow /></g><g data-body /></svg>";
  return { box, shadowGroup: box.querySelector("[data-shadow-group]") as Element };
}

describe("the avatar's spins", () => {
  it("spins out to nothing and holds there, its shadow fading on the group the rig does not write", () => {
    const { box, shadowGroup } = avatarBox();
    showAvatarSpin(box, { kind: "out", step: 0 });
    expect(started.map((animation) => animation.element)).toEqual([box, shadowGroup]);
    const [body, shadow] = started;
    expect(body.keyframes[body.keyframes.length - 1]).toEqual({ transform: "rotate(720deg) scale(0)", opacity: 0 });
    expect(body.options).toMatchObject({ duration: AVATAR_SPIN_OUT_MS, fill: "forwards" });
    expect(shadow.keyframes).toEqual([{ opacity: 1 }, { opacity: 0 }]);
    expect(shadow.options).toMatchObject({ duration: 60, fill: "forwards" });
  });

  it("spins in from nothing, the shadow kept away until the body is all but still", () => {
    const { box } = avatarBox();
    showAvatarSpin(box, { kind: "in", step: 2 });
    const [body, shadow] = started;
    expect(body.keyframes[0]).toEqual({ transform: "rotate(-720deg) scale(0)", opacity: 0 });
    expect(body.keyframes[body.keyframes.length - 1]).toEqual({ transform: "rotate(0deg) scale(1)", opacity: 1 });
    expect(body.options).toMatchObject({ duration: AVATAR_SPIN_IN_MS, fill: "forwards" });
    expect(shadow.keyframes).toEqual([{ opacity: 0 }, { opacity: 0, offset: 0.7 }, { opacity: 1 }]);
  });

  it("lets a spin under way go on across redraws, and cancels it once another takes its place", () => {
    const { box } = avatarBox();
    showAvatarSpin(box, { kind: "out", step: 0 });
    showAvatarSpin(box, { kind: "out", step: 0 });
    expect(started).toHaveLength(2);
    expect(started.every((animation) => animation.cancel.mock.calls.length === 0)).toBe(true);

    showAvatarSpin(box, { kind: "in", step: 2 });
    expect(started).toHaveLength(4);
    expect(started.slice(0, 2).every((animation) => animation.cancel.mock.calls.length === 1)).toBe(true);
    expect(started.slice(2).every((animation) => animation.cancel.mock.calls.length === 0)).toBe(true);
  });

  it("starts a new spin of the same kind from a later step", () => {
    const { box } = avatarBox();
    showAvatarSpin(box, { kind: "out", step: 0 });
    showAvatarSpin(box, { kind: "out", step: 6 });
    expect(started).toHaveLength(4);
    expect(started[0].cancel).toHaveBeenCalledOnce();
  });

  it("cancels every animation it started once the visit has no spin, or the box is taken down", () => {
    for (const end of [(box: HTMLElement) => showAvatarSpin(box, null), (box: HTMLElement) => stopAvatarSpin(box)]) {
      started = [];
      const { box } = avatarBox();
      showAvatarSpin(box, { kind: "in", step: 8 });
      end(box);
      expect(started).toHaveLength(2);
      expect(started.every((animation) => animation.cancel.mock.calls.length === 1)).toBe(true);
    }
  });

  it("spins the body alone when there is no floor shadow", () => {
    const box = document.createElement("button");
    showAvatarSpin(box, { kind: "out", step: 0 });
    expect(started.map((animation) => animation.element)).toEqual([box]);
  });
});

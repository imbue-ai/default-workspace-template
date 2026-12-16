/**
 * The floating avatar's spins as it visits a window (``model/avatarVisit.ts``), as the onboarding prototype spins
 * it: two turns down to nothing, snappy, and two turns back up in the new place, with no overshoot. Its shadow on the
 * floor never spins: it fades out as the body spins out, and back in only once the body has spun in at home (where
 * it visits, the stylesheet hides it). Each spin runs on the avatar's own box and holds its last frame, so the avatar
 * stays out of sight between spinning out and spinning in; a spin is cancelled as soon as another takes its place or
 * the visit has none, which leaves the avatar as it is drawn at rest.
 */

import { AVATAR_SHADOW_IN_MS, AVATAR_SPIN_IN_MS, AVATAR_SPIN_OUT_MS } from "../model/avatarVisit";
import type { AvatarSpin } from "../model/avatarVisit";

const SPIN_OUT_KEYFRAMES: Keyframe[] = [
  { transform: "rotate(0deg) scale(1)", opacity: 1 },
  { transform: "rotate(720deg) scale(0)", opacity: 0 },
];
const SPIN_IN_KEYFRAMES: Keyframe[] = [
  { transform: "rotate(-720deg) scale(0)", opacity: 0 },
  { transform: "rotate(0deg) scale(1)", opacity: 1 },
];
const EASE_SPIN_OUT = "cubic-bezier(0.55, 0, 1, 0.45)";
const EASE_SPIN_IN = "cubic-bezier(0.2, 0.8, 0.2, 1)";
const SHADOW_OUT_MS = 60;
/** How far into its return the shadow starts to come back: once the body is all but still. */
const SHADOW_IN_FROM = 0.7;

interface PlayingSpin {
  readonly key: string;
  readonly animations: readonly Animation[];
}

const playingByElement = new WeakMap<Element, PlayingSpin>();

/** The group the character's floor shadow is drawn in: the rig writes the shadow's own opacity every frame. */
function shadowGroupOf(element: Element): Element | null {
  return element.querySelector("[data-character-shadow]")?.parentElement ?? null;
}

/** Have ``element`` (the floating avatar's box) in ``spin``: a spin it is already in goes on, another starts. */
export function showAvatarSpin(element: HTMLElement, spin: AvatarSpin | null): void {
  const key = spin === null ? null : `${spin.kind}:${spin.step}`;
  if ((playingByElement.get(element)?.key ?? null) === key) return;
  stopAvatarSpin(element);
  if (spin === null || key === null || typeof element.animate !== "function") return;
  const shadow = shadowGroupOf(element);
  const animations: Animation[] = [];
  if (spin.kind === "out") {
    animations.push(
      element.animate(SPIN_OUT_KEYFRAMES, { duration: AVATAR_SPIN_OUT_MS, easing: EASE_SPIN_OUT, fill: "forwards" }),
    );
    if (shadow !== null) {
      animations.push(shadow.animate([{ opacity: 1 }, { opacity: 0 }], { duration: SHADOW_OUT_MS, fill: "forwards" }));
    }
  } else {
    animations.push(
      element.animate(SPIN_IN_KEYFRAMES, { duration: AVATAR_SPIN_IN_MS, easing: EASE_SPIN_IN, fill: "forwards" }),
    );
    if (shadow !== null) {
      animations.push(
        shadow.animate([{ opacity: 0 }, { opacity: 0, offset: SHADOW_IN_FROM }, { opacity: 1 }], {
          duration: AVATAR_SHADOW_IN_MS,
          fill: "forwards",
        }),
      );
    }
  }
  playingByElement.set(element, { key, animations });
}

/** Cancel whatever spin ``element`` is in. */
export function stopAvatarSpin(element: Element): void {
  const playing = playingByElement.get(element);
  if (playing === undefined) return;
  for (const animation of playing.animations) animation.cancel();
  playingByElement.delete(element);
}

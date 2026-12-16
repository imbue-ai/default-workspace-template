/**
 * The agent's character in flight from a page into the avatar floating over the desktop (``shell:avatar-flight``), as
 * the onboarding prototype flies it: drawn first exactly where the page drew it, then flown along its curve
 * (``geometry/avatarFlight.ts``) over ``AVATAR_FLIGHT_MS``, easing in and out, drawn up as the character is when the
 * user is with it, its shadow on the floor coming in only once it nears the ground. It lies over the desktop's
 * windows and takes no press. The avatar it lands as is held out of sight until then, and shows in its place.
 */

import { AVATAR_FLIGHT_MS } from "@imbue/workspace-ui/src/app_contract";
import { ImbueCharacter } from "@imbue/workspace-ui/src/character/ImbueCharacter";
import m from "mithril";
import { flightPath } from "../geometry/avatarFlight";
import type { FlightPoint } from "../geometry/avatarFlight";
import type { PixelRect } from "../geometry/frames";
import type { AvatarMood } from "../model/records";

const EASE_FLIGHT = "cubic-bezier(0.45, 0, 0.2, 1)";
/** How far into the flight the shadow on the floor starts to come in. */
const SHADOW_FROM = 0.55;

export interface AvatarFlightAttrs {
  /** Where the page drew the character's resting body, in viewport pixels. */
  readonly from: PixelRect;
  /** Where the avatar's resting body is drawn, in viewport pixels. */
  readonly to: PixelRect;
  /** The avatar's mood, which the character lands wearing. */
  readonly mood: AvatarMood;
}

function transformOf(point: FlightPoint): string {
  return `translate(${point.x}px, ${point.y}px) scale(${point.scale})`;
}

export const AvatarFlight: m.ClosureComponent<AvatarFlightAttrs> = () => {
  let animations: Animation[] = [];

  return {
    oncreate(vnode) {
      const element = vnode.dom as HTMLElement;
      const timing: KeyframeAnimationOptions = { duration: AVATAR_FLIGHT_MS, easing: EASE_FLIGHT, fill: "forwards" };
      const path = flightPath(vnode.attrs.from, vnode.attrs.to);
      animations = [
        element.animate(
          path.map((point) => ({ transform: transformOf(point) })),
          timing,
        ),
      ];
      const floor = element.querySelector<HTMLElement>("[data-character-shadow]");
      if (floor !== null) {
        animations.push(floor.animate([{ opacity: 0 }, { opacity: 0, offset: SHADOW_FROM }, { opacity: 1 }], timing));
      }
    },

    onremove() {
      for (const animation of animations) animation.cancel();
      animations = [];
    },

    view(vnode) {
      const { from, to, mood } = vnode.attrs;
      return m(
        "div",
        {
          "data-avatar-flight": "",
          class: "avatar-flight pointer-events-none fixed top-0 left-0 z-floating",
          style: {
            width: `${to.width}px`,
            height: `${to.height}px`,
            transformOrigin: "0 0",
            transform: transformOf(flightPath(from, to)[0]),
          },
          "aria-hidden": "true",
        },
        // Laid out at the avatar's size and scaled up from the page's at the start, so it is drawn with the pixels
        // the bigger of the two needs.
        m(ImbueCharacter, {
          size: to.width,
          mood,
          isAttending: true,
          interactive: false,
          magnification: Math.max(1, from.width / to.width),
        }),
      );
    },
  };
};

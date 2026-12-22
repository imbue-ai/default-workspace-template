/**
 * The agent's character as it carries the first-run welcome in (``models/FirstRunWelcome.ts``). It stands in the box
 * the welcome's picture sits in, so it scrolls with the transcript and takes no room in it. It is drawn large and
 * scaled down to the face, so it stays crisp at every size, and where it is sent is measured from the page as it
 * goes: the middle of what the chat shows, or the face beside a message, drawn as big as the body in the chat's own
 * picture of it, so the picture takes over without a jump. When it is told to leave, it says where it stands
 * (``onLeave``), so the shell can draw it there and fly it off; once the shell has, it is not drawn here.
 */

import type { PageBox } from "@imbue/workspace-ui/src/app_contract";
import { STILL_BODY_SPAN } from "@imbue/workspace-ui/src/character/appearance";
import { ImbueCharacter } from "@imbue/workspace-ui/src/character/ImbueCharacter";
import m from "mithril";
import type { WelcomeMotion, WelcomeSpot, WelcomeStage } from "../models/FirstRunWelcome";
import { TURN_FACE_SIZE_PX } from "./participant-picture";

/** The desktop character's colour, so the welcome's is the workspace's. A theme that fixes the character's colour
 *  sets `--desk-avatar-color` for every page; the standard theme sets it in the shell alone, to the workspace
 *  colour's primary, which this page wears as `--color-surface-primary-bold`. */
const COLOR = "var(--desk-avatar-color, var(--color-surface-primary-bold))";
const DRAWN_PX = 160;
const SEATED_PX = TURN_FACE_SIZE_PX * STILL_BODY_SPAN;
const SEATED_INSET_PX = (TURN_FACE_SIZE_PX - SEATED_PX) / 2;
/** How far down what the chat shows its middle is: a little above half, where the eye rests. */
const MIDDLE_DEPTH = 0.42;
const EASE_GLIDE = "cubic-bezier(0.22, 1, 0.36, 1)";
/** A slide covers a longer way, so it eases in as well as out, as the prototype's character does when it flies off at
 *  the welcome's end: a glide's quick start would throw it up the transcript. */
const EASE_SLIDE = "cubic-bezier(0.45, 0, 0.2, 1)";
/** An arc peaks a little before halfway, at a lift that grows with the drop and is capped. */
const ARC_PEAK_OFFSET = 0.45;
const ARC_MIN_LIFT_PX = 18;
const ARC_MAX_LIFT_PX = 60;
const ARC_LIFT_PER_DROP = 0.25;
/** How quickly it follows its spot when the layout moves it (the window resized). */
const RESEAT_MS = 240;
/** How far its spot may move before it follows. */
const RESEAT_TOLERANCE_PX = 0.5;

interface Spot {
  readonly x: number;
  readonly y: number;
  readonly scale: number;
}

export interface WelcomeCharacterAttrs {
  readonly stage: WelcomeStage;
  /** Told once, as the character is told to leave, the box its resting body is drawn in (the page's viewport); null
   *  while it is not drawn at all (its frame is hidden). */
  readonly onLeave: (box: PageBox | null) => void;
}

function transformOf(spot: Spot): string {
  return `translate(${spot.x}px, ${spot.y}px) scale(${spot.scale})`;
}

/** Where `spot` is in `box`'s coordinates; null while what it names is not on the page. A seat is looked up inside
 *  `box`, the stretch the character stands over: the transcript measures a row it has yet to size by drawing a second
 *  copy of it elsewhere in the document, ids and all. */
function measureSpot(box: HTMLElement, spot: WelcomeSpot, eventIds: readonly string[]): Spot | null {
  const origin = box.getBoundingClientRect();
  if (spot.kind === "middle") {
    const scroller = box.closest<HTMLElement>(".transcript-scroll");
    if (scroller === null) return null;
    const middle = scroller.getBoundingClientRect().top + scroller.clientHeight * MIDDLE_DEPTH;
    return { x: (origin.width - DRAWN_PX) / 2, y: middle - origin.top - DRAWN_PX / 2, scale: 1 };
  }
  const piece = box.querySelector<HTMLElement>(`[id="${CSS.escape(eventIds[spot.index])}"]`);
  if (piece === null) return null;
  return {
    x: SEATED_INSET_PX,
    y: piece.getBoundingClientRect().top - origin.top + SEATED_INSET_PX,
    scale: SEATED_PX / DRAWN_PX,
  };
}

/** Where the character is drawn at this moment of a flight, read back from the transform the browser computes for
 *  it; null when that is not a move and a scale. */
function drawnSpot(element: HTMLElement): Spot | null {
  const matrix = /^matrix\((.+)\)$/.exec(getComputedStyle(element).transform);
  if (matrix === null) return null;
  const [scale, , , , x, y] = matrix[1].split(",").map(Number);
  return { x, y, scale };
}

/** The box `element` is drawn in, in the page's viewport; null while it is drawn nowhere. */
function drawnBox(element: HTMLElement): PageBox | null {
  const box = element.getBoundingClientRect();
  if (box.width <= 0 || box.height <= 0) return null;
  return { left: box.left, top: box.top, width: box.width, height: box.height };
}

/** The top of an arc from `from` to `to`: halfway across, lifted above the higher end. */
function arcPeak(from: Spot, to: Spot): Spot {
  const lift = Math.min(ARC_MAX_LIFT_PX, Math.abs(to.y - from.y) * ARC_LIFT_PER_DROP + ARC_MIN_LIFT_PX);
  return {
    x: (from.x + to.x) / 2,
    y: Math.min(from.y, to.y) - lift,
    scale: (from.scale + to.scale) / 2,
  };
}

export function WelcomeCharacter(): m.Component<WelcomeCharacterAttrs> {
  let at: Spot | null = null;
  let followedMoveCount = 0;
  let flight: Animation | null = null;
  let hasSaidWhereItLeaves = false;

  const moveTo = (element: HTMLElement, to: Spot, motion: WelcomeMotion, durationMs: number): void => {
    // A move that begins mid-flight sets off from where the character is drawn, not from where it was headed.
    const from = (flight?.playState === "running" ? drawnSpot(element) : null) ?? at ?? to;
    flight?.cancel();
    flight = null;
    at = to;
    element.style.transform = transformOf(to);
    if (motion === "place") return;
    const peak: Keyframe[] =
      motion === "arc" ? [{ transform: transformOf(arcPeak(from, to)), offset: ARC_PEAK_OFFSET }] : [];
    flight = element.animate([{ transform: transformOf(from) }, ...peak, { transform: transformOf(to) }], {
      duration: durationMs,
      easing: motion === "slide" ? EASE_SLIDE : EASE_GLIDE,
    });
  };

  const follow = (element: HTMLElement, stage: WelcomeStage): void => {
    const box = element.parentElement;
    if (box === null || stage.move === null) return;
    const to = measureSpot(box, stage.move.spot, stage.eventIds);
    if (to === null) return;
    if (stage.moveCount !== followedMoveCount) {
      followedMoveCount = stage.moveCount;
      moveTo(element, to, at === null ? "place" : stage.move.motion, stage.move.durationMs);
    } else if (
      at !== null &&
      (Math.abs(at.x - to.x) > RESEAT_TOLERANCE_PX || Math.abs(at.y - to.y) > RESEAT_TOLERANCE_PX)
    ) {
      moveTo(element, to, "glide", RESEAT_MS);
    }
  };

  const sayWhereItLeaves = (element: HTMLElement, attrs: WelcomeCharacterAttrs): void => {
    if (!attrs.stage.isLeaving || hasSaidWhereItLeaves) return;
    hasSaidWhereItLeaves = true;
    attrs.onLeave(drawnBox(element));
  };

  return {
    oncreate(vnode) {
      follow(vnode.dom as HTMLElement, vnode.attrs.stage);
      sayWhereItLeaves(vnode.dom as HTMLElement, vnode.attrs);
    },
    onupdate(vnode) {
      follow(vnode.dom as HTMLElement, vnode.attrs.stage);
      sayWhereItLeaves(vnode.dom as HTMLElement, vnode.attrs);
    },
    view(vnode) {
      const { stage } = vnode.attrs;
      const isShown = stage.move !== null && !stage.isFlown;
      return m(
        "div",
        {
          class:
            "welcome-character pointer-events-none absolute top-0 left-0 transition-opacity duration-slow ease-out" +
            (stage.isHandedOver ? " opacity-0" : ""),
          style: {
            width: `${DRAWN_PX}px`,
            height: `${DRAWN_PX}px`,
            transformOrigin: "0 0",
            visibility: isShown ? "visible" : "hidden",
          },
          "aria-hidden": "true",
          "data-welcome-character": "",
        },
        m(ImbueCharacter, {
          size: DRAWN_PX,
          color: COLOR,
          mood: "idle",
          shadow: false,
          interactive: false,
          jumpCount: stage.jumpCount,
          landingCount: stage.landingCount,
          isShown,
        }),
      );
    },
  };
}

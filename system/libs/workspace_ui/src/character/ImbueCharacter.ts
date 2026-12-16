/**
 * The imbue character: one filled shape, no outline, no face -- the way the
 * imbue mark is drawn, painted on a canvas with its shadow on another. The
 * character is the motion.
 *
 * Every other avatar design is a picture the shell serves
 * (`docs/system/avatar-designs.md`); this one is a rig running in the page that
 * shows it, which is the whole reason it can be poked.
 *
 * Mithril renders this once. After that the rig's own loop owns the drawing,
 * and a redraw only happens when something changes at human speed: the mood,
 * the size, whether the user is here, a jump or a landing asked for.
 */

import m from "mithril";
import { CHARACTER_COLOR } from "./appearance";
import {
  BODY_REACH,
  type CharacterCanvases,
  CharacterPainter,
  driveCharacter,
  paintAtRest,
  type Reach,
  readInk,
  SHADOW_REACH,
} from "./characterView";
import { applyMood, type CharacterMood, hover, jump, land, posture, press, releasePress, unhover } from "./poses";
import { type BlobFrame, type BlobRig, createBlobRig } from "./rig";
import { partAttrs } from "../themes/parts";

/** The catalog id the workspace answers with this component instead of an image.
 *  Matches `LIVE_DESIGN_ID` in the shell's avatar package. */
export const IMBUE_CHARACTER_DESIGN_ID = "imbue-character";

/** Rest radius in the rig's units. The element's box is tight to the resting body; motion spills past it, and the
 *  canvases are laid out past it to take that. */
const R = 100;

/** The pool's ink when the theme names none: a warm near-black. */
const SHADOW_INK = "#20100A";

/** Lays a canvas covering `reach` over the element's box, which the resting body spans exactly. */
function reachStyle(reach: Reach): Record<string, string> {
  const percent = (radii: number): string => `${(radii / 2) * 100}%`;
  return {
    left: percent(reach.left + 1),
    top: percent(reach.top + 1),
    width: percent(reach.right - reach.left),
    height: percent(reach.bottom - reach.top),
  };
}

/** The canvases' shared classes: laid over the box by `reachStyle`, and never the target of a press, which the box
 *  takes. */
const CANVAS_CLASS = "pointer-events-none absolute";

export interface ImbueCharacterAttrs {
  /**
   * The character's width in px at rest -- not the element's box, which is the
   * same size, since motion spills past that box rather than being fitted
   * inside it. Omitted where a class sizes the element instead, which is how
   * the taskbar entries do it.
   */
  readonly size?: number;
  /** Fill for the body; the theme's avatar colour (`--desk-avatar-color`) when omitted. */
  readonly color?: string;
  /** What it is doing; the rig holds a pose per mood. */
  readonly mood: CharacterMood;
  /** Whether the user is here: its window is on screen and focused. */
  readonly isAttending?: boolean;
  /** Soft pool on the surface below, so the character reads as sitting on one. */
  readonly shadow?: boolean;
  /** Whether a press dents it. Off where the character is decoration. */
  readonly interactive?: boolean;
  /** Whether it has just been chosen as the avatar, so it jumps as it appears. Read once, when it mounts. */
  readonly isArriving?: boolean;
  /** Raise to make it jump again; the count it mounts with is not a jump. */
  readonly jumpCount?: number;
  /** Raise to set it down where it now is, with a small squash and no hop (`land`); the count it mounts with is not
   *  a landing. */
  readonly landingCount?: number;
  /** Whether it can be seen. A caller that keeps it mounted out of sight (hidden until a flight lands it, or once
   *  its own flight has taken over) says so, and it holds its last frame rather than run a loop nobody sees. Shown
   *  when omitted. */
  readonly isShown?: boolean;
  /** How far a transform enlarges it at most (a flight that sets off from a bigger drawing): its canvases carry
   *  that many more pixels, so the enlarged drawing stays sharp. 1 when omitted. */
  readonly magnification?: number;
  readonly class?: string;
}

export function ImbueCharacter(): m.Component<ImbueCharacterAttrs> {
  const rig: BlobRig = createBlobRig({ radius: R });
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  let painter: CharacterPainter | null = null;
  let stop: (() => void) | null = null;
  let isShown = true;
  let magnification = 1;
  /** The box's width in CSS pixels, as last laid out; 0 until it is first laid out. */
  let boxPx = 0;
  let shownMood: CharacterMood | null = null;
  let wasAttending = false;
  let pressedPointer: number | null = null;
  let answeredJumpCount = 0;
  let answeredLandingCount = 0;
  let resizeObserver: ResizeObserver | null = null;
  /** The colour it was told and whether it casts a shadow, as last drawn: a change of either changes its ink. */
  let toldColor: string | undefined;
  let hasShadow = true;
  let pixelRatioQuery: MediaQueryList | null = null;

  const paint = (frame: BlobFrame): void => painter?.paint(frame);

  function canvasesOf(root: HTMLElement): CharacterCanvases {
    const body = root.querySelector<HTMLCanvasElement>("[data-character-body]");
    if (body === null) throw new Error("the character is missing its body");
    return { body, shadow: root.querySelector<HTMLCanvasElement>("[data-character-shadow]") };
  }

  /** Paint the frame the rig holds now, for a change the loop is not there to pick up (it is held, or still). */
  function repaint(): void {
    paint(rig.frame());
  }

  function refreshInk(root: HTMLElement): void {
    painter?.setInk(readInk(canvasesOf(root)));
    repaint();
  }

  function fit(): void {
    painter?.fit(boxPx * magnification, window.devicePixelRatio);
    repaint();
  }

  /** Refit whenever the screen's pixel density changes (the window moved to another display, or the page zoomed),
   *  which only a query for the current density can say. */
  function watchPixelRatio(): void {
    pixelRatioQuery?.removeEventListener("change", onPixelRatioChange);
    pixelRatioQuery = window.matchMedia(`(resolution: ${window.devicePixelRatio}dppx)`);
    pixelRatioQuery.addEventListener("change", onPixelRatioChange);
  }

  function onPixelRatioChange(): void {
    watchPixelRatio();
    fit();
  }

  /**
   * Start or stop the loop to match whether it is shown and whether motion is welcome. Under reduced motion it runs
   * forward and then holds, rather than turning the idle off: the wander is what gives the resting body its shape,
   * and a rig with it disabled relaxes to the bare oval underneath. Reduced motion asks for no movement, not for a
   * different character.
   */
  function run(): void {
    if (reducedMotion.matches) {
      stop?.();
      stop = null;
      paintAtRest(rig, paint, (settled) => posture(settled, wasAttending));
      return;
    }
    if (isShown && stop === null) stop = driveCharacter(rig, paint);
    if (!isShown && stop !== null) {
      stop();
      stop = null;
    }
  }

  /** The press angle, in radians from the body's rest centre. */
  function angleOf(event: PointerEvent, root: HTMLElement): number {
    const box = root.getBoundingClientRect();
    if (box.width === 0) return 0;
    const scale = (2 * R) / box.width;
    const x = (event.clientX - box.left - box.width / 2) * scale;
    const y = (event.clientY - box.top - box.height / 2) * scale;
    return Math.atan2(y, x);
  }

  /** Rig units per screen pixel at the size it is drawn. */
  function unitsPerPx(root: HTMLElement): number {
    const width = root.getBoundingClientRect().width;
    return width === 0 ? 0 : (2 * R) / width;
  }

  /** A mouse resting on it, not a finger: touch has no hover, and on a tap this would only blur the press. */
  function hoverWith(event: PointerEvent, interactive: boolean): void {
    if (!interactive || reducedMotion.matches || event.pointerType !== "mouse") return;
    const root = event.currentTarget as HTMLElement;
    hover(rig, angleOf(event, root), unitsPerPx(root));
  }

  function endPress(pointerId: number): void {
    if (pressedPointer !== pointerId) return;
    pressedPointer = null;
    releasePress(rig);
  }

  return {
    oncreate(vnode) {
      const root = vnode.dom as HTMLElement;
      wasAttending = vnode.attrs.isAttending === true;
      isShown = vnode.attrs.isShown !== false;
      magnification = vnode.attrs.magnification ?? 1;
      toldColor = vnode.attrs.color;
      hasShadow = vnode.attrs.shadow !== false;
      shownMood = vnode.attrs.mood;
      applyMood(rig, shownMood, wasAttending);
      answeredJumpCount = vnode.attrs.jumpCount ?? 0;
      answeredLandingCount = vnode.attrs.landingCount ?? 0;
      if (vnode.attrs.isArriving === true && !reducedMotion.matches) jump(rig);

      painter = new CharacterPainter(canvasesOf(root), R);
      painter.setInk(readInk(canvasesOf(root)));
      // Sized by what the observer reports, which comes before the first frame is shown, and is the laid-out width
      // rather than the drawn one: a transform that scales it (a flight, the chat's welcome) is the compositor's to
      // apply to the canvases as they are. The ink is read again too: no transition reports a theme that changed
      // while it was not rendered (display: none), and coming back from that is a change of width.
      resizeObserver = new ResizeObserver((entries) => {
        const width = entries[entries.length - 1].contentRect.width;
        if (width === boxPx) return;
        boxPx = width;
        painter?.setInk(readInk(canvasesOf(root)));
        fit();
      });
      resizeObserver.observe(root);
      watchPixelRatio();
      reducedMotion.addEventListener("change", run);
      run();
    },

    onupdate(vnode) {
      const root = vnode.dom as HTMLElement;
      painter?.bind(canvasesOf(root));
      const isAttending = vnode.attrs.isAttending === true;
      if (vnode.attrs.mood !== shownMood) {
        shownMood = vnode.attrs.mood;
        applyMood(rig, shownMood, isAttending);
      }
      if (isAttending !== wasAttending) {
        posture(rig, isAttending);
        wasAttending = isAttending;
      }
      const jumpCount = vnode.attrs.jumpCount ?? 0;
      if (jumpCount !== answeredJumpCount) {
        answeredJumpCount = jumpCount;
        if (!reducedMotion.matches) jump(rig);
      }
      const landingCount = vnode.attrs.landingCount ?? 0;
      if (landingCount !== answeredLandingCount) {
        answeredLandingCount = landingCount;
        if (!reducedMotion.matches) land(rig);
      }
      const nextMagnification = vnode.attrs.magnification ?? 1;
      if (nextMagnification !== magnification) {
        magnification = nextMagnification;
        fit();
      }
      const nextIsShown = vnode.attrs.isShown !== false;
      if (nextIsShown !== isShown) {
        isShown = nextIsShown;
        if (!reducedMotion.matches) run();
      }
      // A colour told, or the shadow come or gone, changes the ink where no transition may report it: a canvas
      // just made has no colour to transition from, nor a size.
      const nextHasShadow = vnode.attrs.shadow !== false;
      if (vnode.attrs.color !== toldColor || nextHasShadow !== hasShadow) {
        const isShadowChanged = nextHasShadow !== hasShadow;
        toldColor = vnode.attrs.color;
        hasShadow = nextHasShadow;
        refreshInk(root);
        if (isShadowChanged) fit();
      }
    },

    onremove() {
      stop?.();
      stop = null;
      resizeObserver?.disconnect();
      resizeObserver = null;
      pixelRatioQuery?.removeEventListener("change", onPixelRatioChange);
      pixelRatioQuery = null;
      reducedMotion.removeEventListener("change", run);
      painter = null;
    },

    view(vnode) {
      const { size, shadow = true, interactive = true } = vnode.attrs;
      const color = vnode.attrs.color ?? `var(--desk-avatar-color, ${CHARACTER_COLOR})`;
      const shadowInk = `var(--desk-avatar-shadow-color, ${SHADOW_INK})`;
      // A theme's stylesheet arriving changes the ink without a redraw; the canvases' transition on their colour is
      // what reports it, once the stylesheet has applied. `onThemeChanged` fires before then, and nothing reports a
      // change of the workspace colour. The edge (`shape-rendering`) is read along with the colour, but its own
      // change fires no transition, so a theme that hardened the edges without changing the colour would show them only
      // from its next change of colour (both one-bit themes change it).
      const onInkChange = (event: TransitionEvent & { redraw?: boolean }): void => {
        event.redraw = false;
        const canvas = event.currentTarget as HTMLElement;
        if (event.target === canvas && canvas.parentElement !== null) refreshInk(canvas.parentElement);
      };
      return m(
        "span",
        {
          class: `relative block touch-none ${vnode.attrs.class ?? ""}`,
          style: size === undefined ? undefined : { width: `${size}px`, height: `${size}px` },
          role: "img",
          "aria-label": "imbue character",
          ...partAttrs("avatar"),
          "data-avatar-kind": "character",
          onpointerdown: (event: PointerEvent) => {
            if (!interactive || reducedMotion.matches) return;
            pressedPointer = event.pointerId;
            press(rig, angleOf(event, event.currentTarget as HTMLElement));
          },
          // Set once, on the way in, and held until the pointer leaves: tracking it across the body
          // reads as squirming.
          onpointerenter: (event: PointerEvent) => hoverWith(event, interactive),
          // Up, cancel, and leave all end the press. Leaving counts because
          // nothing captures the pointer, so a release off the element never
          // arrives here and the body would stay squashed.
          onpointerup: (event: PointerEvent) => endPress(event.pointerId),
          onpointercancel: (event: PointerEvent) => endPress(event.pointerId),
          onpointerleave: (event: PointerEvent) => {
            endPress(event.pointerId);
            unhover(rig);
          },
        },
        [
          shadow
            ? m("canvas", {
                "data-character-shadow": "",
                "data-character-ink": "",
                class: CANVAS_CLASS,
                style: { ...reachStyle(SHADOW_REACH), color: shadowInk },
                ontransitionend: onInkChange,
              })
            : null,
          m("canvas", {
            "data-character-body": "",
            "data-character-ink": "",
            class: CANVAS_CLASS,
            style: { ...reachStyle(BODY_REACH), color },
            ontransitionend: onInkChange,
          }),
        ],
      );
    },
  };
}

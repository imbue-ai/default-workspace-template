/**
 * Runs a rig and paints it onto two canvases, the body and the pool of shade under it.
 *
 * Canvases rather than SVG because the body changes every frame. Rewriting an SVG path invalidates the page's own
 * paint, so whatever layer holds the character (the taskbar, the floating entry) is re-rasterized each frame from the
 * page's tile memory; when that runs short, the starved layer blinks. A 2D canvas is a compositor layer of its own,
 * drawn outside the tile manager, so a frame of the character re-rasterizes nothing else.
 *
 * Deliberately outside Mithril's redraw: the drawing changes every frame, and redrawing a component 60 times a second
 * to hand it a new frame is pure overhead. The component renders once, the loop paints. Mithril still owns
 * everything that changes at human speed -- colour and size.
 */
import type { BlobFrame, BlobRig } from "./rig";

/** A stretch of the character's own space, in radii about its resting centre (the resting body spans -1 to 1 on
 *  each axis, and y grows downward). */
export interface Reach {
  readonly left: number;
  readonly right: number;
  readonly top: number;
  readonly bottom: number;
}

/**
 * How far past its box the body canvas reaches. Motion spills past the box -- a jump rises more than three radii, a
 * landing's squash spreads to more than twice the width -- and a canvas cannot draw outside itself, so it is laid out
 * this much bigger than the box, centred on it. Measured from the rig driven through every pose, stacked jumps
 * included, with a margin over the furthest control point.
 */
export const BODY_REACH: Reach = { left: -2.6, right: 2.6, top: -3.6, bottom: 1.4 };

/**
 * Where the floor is, and the pool of shade on it, in radii.
 *
 * The floor sits a little below the body rather than against it: a shadow in contact says the character is resting
 * *on* the surface, and a visible gap is the whole difference between sitting and hovering. The pool is a radial
 * gradient rather than a blurred ellipse, since scaling a gradient softens its edge in proportion -- which is exactly
 * what a shadow spreading as it rises should do.
 */
const FLOOR = 1.22;
const SHADOW_RX = 0.7;
const SHADOW_RY = 0.17;
/** The alpha of the pool's ink at its middle, and where its fall-off bends. */
const SHADOW_ALPHA = 0.44;
const SHADOW_SHOULDER = { offset: 0.45, alpha: SHADOW_ALPHA * 0.62 };

/** The shadow canvas: the pool at its widest (the rig spreads it to under three times its rest size), on the floor. */
export const SHADOW_REACH: Reach = { left: -2.1, right: 2.1, top: 0.7, bottom: 1.75 };

/** What the canvases paint with, read from the page's styles (`readInk`). */
export interface CharacterInk {
  readonly body: string;
  readonly shadow: string;
  /** Drawn with hard edges, as an SVG shape is under `shape-rendering: crispEdges` (the one-bit themes ask for it). */
  readonly isCrisp: boolean;
}

/** The canvases a painter draws on. The shadow is its own element, so a caller can fade it on its own. */
export interface CharacterCanvases {
  readonly body: HTMLCanvasElement;
  readonly shadow: HTMLCanvasElement | null;
}

/**
 * The ink the canvases are styled with. A canvas paints nothing with its `color`, so the component sets each one's to
 * its ink (a theme's custom property, or a colour it was told), and this reads back what the page resolved.
 */
export function readInk(canvases: CharacterCanvases): CharacterInk {
  const body = getComputedStyle(canvases.body);
  // A keyword is case-insensitive, and the computed value is serialized in lowercase (`crispedges`).
  const shape = body.getPropertyValue("shape-rendering").toLowerCase();
  return {
    body: body.color,
    shadow: canvases.shadow === null ? "transparent" : getComputedStyle(canvases.shadow).color,
    isCrisp: shape === "crispedges" || shape === "optimizespeed",
  };
}

function widthOf(reach: Reach): number {
  return reach.right - reach.left;
}

function heightOf(reach: Reach): number {
  return reach.bottom - reach.top;
}

function contextOf(canvas: HTMLCanvasElement, isCrisp: boolean): CanvasRenderingContext2D {
  // A crisp body is thresholded through a readback every frame (`hardenEdges`), which a canvas kept in memory the
  // CPU can read is made for.
  const context = canvas.getContext("2d", { willReadFrequently: isCrisp });
  if (context === null) throw new Error("the character's canvas has no 2D context");
  return context;
}

/** Sets `canvas`'s backing store to `width` by `height` device pixels, leaving it alone (and its drawing kept) when it
 *  already is. */
function sizeBacking(canvas: HTMLCanvasElement, width: number, height: number): void {
  if (canvas.width !== width) canvas.width = width;
  if (canvas.height !== height) canvas.height = height;
}

/**
 * Every pixel of the body either fully in or fully out, at the half-covered line, which is where an aliased fill would
 * put it. Only the box the outline's points span (anchors and handles, which bound its curves) is read back, through
 * the transform the body was drawn with.
 */
function hardenEdges(context: CanvasRenderingContext2D, frame: BlobFrame): void {
  const drawn = context.getTransform();
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  for (const anchor of frame.anchors) {
    for (const [x, y] of [
      [anchor.x, anchor.y],
      [anchor.inX, anchor.inY],
      [anchor.outX, anchor.outY],
    ]) {
      const point = drawn.transformPoint({ x, y });
      left = Math.min(left, point.x);
      top = Math.min(top, point.y);
      right = Math.max(right, point.x);
      bottom = Math.max(bottom, point.y);
    }
  }
  const { width, height } = context.canvas;
  const x0 = Math.max(0, Math.floor(left) - 1);
  const y0 = Math.max(0, Math.floor(top) - 1);
  const x1 = Math.min(width, Math.ceil(right) + 1);
  const y1 = Math.min(height, Math.ceil(bottom) + 1);
  if (x1 <= x0 || y1 <= y0) return;
  const image = context.getImageData(x0, y0, x1 - x0, y1 - y0);
  const pixels = image.data;
  for (let i = 3; i < pixels.length; i += 4) pixels[i] = pixels[i] >= 128 ? 255 : 0;
  context.putImageData(image, x0, y0);
}

/**
 * Paints rig frames onto a character's canvases, at the size and pixel density it is told (`fit`), in the ink it is
 * told (`setInk`).
 */
export class CharacterPainter {
  private canvases: CharacterCanvases;
  private ink: CharacterInk = { body: "transparent", shadow: "transparent", isCrisp: false };
  /** Device pixels per radius; zero until it has been fitted to a box. */
  private pxPerRadius = 0;

  constructor(
    canvases: CharacterCanvases,
    private readonly radius: number,
  ) {
    this.canvases = canvases;
  }

  /** Draw on `canvases` from now on (the shadow comes and goes with the component's attrs). */
  bind(canvases: CharacterCanvases): void {
    this.canvases = canvases;
  }

  /** Size the canvases for a box `boxPx` CSS pixels wide, on a screen of `pixelRatio` device pixels to one. */
  fit(boxPx: number, pixelRatio: number): void {
    this.pxPerRadius = Math.max(0, (boxPx / 2) * pixelRatio);
    const { body, shadow } = this.canvases;
    sizeBacking(
      body,
      Math.ceil(widthOf(BODY_REACH) * this.pxPerRadius),
      Math.ceil(heightOf(BODY_REACH) * this.pxPerRadius),
    );
    if (shadow !== null) {
      sizeBacking(
        shadow,
        Math.ceil(widthOf(SHADOW_REACH) * this.pxPerRadius),
        Math.ceil(heightOf(SHADOW_REACH) * this.pxPerRadius),
      );
    }
  }

  setInk(ink: CharacterInk): void {
    this.ink = ink;
  }

  /** Paint `frame`, whose coordinates are in the rig's units (`radius` to a radius). */
  paint(frame: BlobFrame): void {
    this.paintBody(frame);
    if (this.canvases.shadow !== null) this.paintShadow(this.canvases.shadow, frame);
  }

  private paintBody(frame: BlobFrame): void {
    const context = contextOf(this.canvases.body, this.ink.isCrisp);
    const { width, height } = context.canvas;
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, width, height);
    const scale = this.pxPerRadius / this.radius;
    // The rig's origin is the resting centre, which sits `-left` radii in from the canvas's left edge.
    context.setTransform(scale, 0, 0, scale, -BODY_REACH.left * this.pxPerRadius, -BODY_REACH.top * this.pxPerRadius);
    context.translate(frame.shift.x, frame.shift.y);
    context.rotate(frame.tilt);
    context.fillStyle = this.ink.body;
    context.fill(new Path2D(frame.d));
    if (this.ink.isCrisp) hardenEdges(context, frame);
  }

  private paintShadow(canvas: HTMLCanvasElement, frame: BlobFrame): void {
    const context = contextOf(canvas, false);
    const { width, height } = context.canvas;
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.globalCompositeOperation = "source-over";
    context.globalAlpha = 1;
    context.clearRect(0, 0, width, height);
    // The pool's shape first, as alpha alone: a unit circle stretched to the ellipse and scaled about its own centre,
    // which is how far the rig says it has spread.
    const spread = frame.shadow.spread * this.pxPerRadius;
    context.setTransform(
      SHADOW_RX * spread,
      0,
      0,
      SHADOW_RY * spread,
      -SHADOW_REACH.left * this.pxPerRadius,
      (FLOOR - SHADOW_REACH.top) * this.pxPerRadius,
    );
    const pool = context.createRadialGradient(0, 0, 0, 0, 0, 1);
    pool.addColorStop(0, `rgba(0, 0, 0, ${SHADOW_ALPHA})`);
    pool.addColorStop(SHADOW_SHOULDER.offset, `rgba(0, 0, 0, ${SHADOW_SHOULDER.alpha})`);
    pool.addColorStop(1, "rgba(0, 0, 0, 0)");
    context.fillStyle = pool;
    context.beginPath();
    context.arc(0, 0, 1, 0, Math.PI * 2);
    context.fill();
    // Then the ink, kept only where the pool is, and as dark as the rig says: the canvas has no gradient over an
    // arbitrary colour's alpha, so the shape is drawn as coverage and the ink laid into it.
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.globalCompositeOperation = "source-in";
    context.globalAlpha = Math.min(1, Math.max(0, frame.shadow.weight));
    context.fillStyle = this.ink.shadow;
    context.fillRect(0, 0, width, height);
    context.globalCompositeOperation = "source-over";
    context.globalAlpha = 1;
  }
}

/**
 * The longest step the rig is ever asked to take, in seconds.
 *
 * A backgrounded tab stops getting frames and hands back one enormous gap on its return; fed to the springs whole,
 * that is not a slow frame but a teleport, and the body arrives inside out. Capping it means a character that was
 * away comes back mid-motion rather than wrong.
 */
const MAX_STEP = 1 / 15;

/** Steps `rig` on every frame and hands each frame to `paint`, until the returned function is called. */
export function driveCharacter(rig: BlobRig, paint: (frame: BlobFrame) => void): () => void {
  let handle = 0;
  let last = performance.now();

  // The frame's own timestamp is ignored in favour of the clock it is taken from: they are the same clock in a
  // browser, and this way the loop does not depend on getting one.
  const tick = (): void => {
    const now = performance.now();
    const dt = Math.min(Math.max((now - last) / 1000, 0), MAX_STEP);
    last = now;
    rig.step(dt);
    paint(rig.frame());
    handle = requestAnimationFrame(tick);
  };

  handle = requestAnimationFrame(tick);
  return () => cancelAnimationFrame(handle);
}

/** Simulated seconds run to bring a just-settled rig onto its held pose, and the step they are run in. `settle`
 *  zeroes every spring, so a pose applied after it is a target the springs still have to travel to; painting before
 *  they arrive would draw the character square rather than in its posture. */
const REST_CONVERGE_STEP = 1 / 60;
const REST_CONVERGE_FRAMES = 120;

/** Brings `rig` to rest in `pose` and paints that one frame -- the reduced-motion path. The CSS designs answer that
 *  preference by holding every pose still; a rig has to be told, since its motion is not an animation the sheet can
 *  stop. */
export function paintAtRest(rig: BlobRig, paint: (frame: BlobFrame) => void, pose?: (rig: BlobRig) => void): void {
  rig.settle();
  pose?.(rig);
  for (let i = 0; i < REST_CONVERGE_FRAMES; i++) rig.step(REST_CONVERGE_STEP);
  paint(rig.frame());
}

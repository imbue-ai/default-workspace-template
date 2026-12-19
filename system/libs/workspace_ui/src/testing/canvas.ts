/**
 * A 2D canvas for jsdom, which has none: a context that records what is drawn rather than drawing it, so a test reads
 * back what a canvas was last painted with. ``dom.ts`` installs it; a test reads it through ``drawnBody`` and
 * ``drawnShadow``.
 */

/** A path as the page built it: jsdom has no ``Path2D`` either, and what a test needs of one is its data. */
export class RecordedPath2D {
  constructor(readonly d: string = "") {}
}

/** What the last painted frame put on a character's body canvas. */
export interface DrawnBody {
  /** The outline, as path data in the rig's units. */
  readonly d: string;
  /** The body's shift, in the rig's units, and its lean, in degrees clockwise. */
  readonly x: number;
  readonly y: number;
  readonly tiltDeg: number;
  readonly fill: string;
}

/** What the last painted frame put on a character's shadow canvas. */
export interface DrawnShadow {
  /** The ink laid into the pool, and how strongly. */
  readonly ink: string;
  readonly alpha: number;
}

interface Painting {
  x: number;
  y: number;
  tilt: number;
  body: DrawnBody | null;
  shadow: DrawnShadow | null;
}

class RecordingContext2D {
  fillStyle: unknown = "#000000";
  globalAlpha = 1;
  globalCompositeOperation = "source-over";
  /** The frame being painted, since the last ``clearRect``; ``last`` is the one before it, finished. */
  private current: Painting = RecordingContext2D.blank();
  last: Painting | null = null;
  paintCount = 0;

  constructor(readonly canvas: HTMLCanvasElement) {}

  private static blank(): Painting {
    return { x: 0, y: 0, tilt: 0, body: null, shadow: null };
  }

  clearRect(): void {
    if (this.current.body !== null || this.current.shadow !== null) this.last = this.current;
    this.current = RecordingContext2D.blank();
    this.paintCount += 1;
  }

  setTransform(): void {
    this.current.x = 0;
    this.current.y = 0;
    this.current.tilt = 0;
  }

  translate(x: number, y: number): void {
    this.current.x += x;
    this.current.y += y;
  }

  rotate(radians: number): void {
    this.current.tilt += radians;
  }

  fill(path?: RecordedPath2D): void {
    if (path === undefined) return;
    this.current.body = {
      d: path.d,
      x: this.current.x,
      y: this.current.y,
      tiltDeg: (this.current.tilt * 180) / Math.PI,
      fill: String(this.fillStyle),
    };
    this.last = this.current;
  }

  fillRect(): void {
    // The ink laid into the pool's shape: the last step of a shadow.
    this.current.shadow = { ink: String(this.fillStyle), alpha: this.globalAlpha };
    this.last = this.current;
  }

  createRadialGradient(): { addColorStop: () => void } {
    return { addColorStop: () => undefined };
  }

  beginPath(): void {}
  arc(): void {}

  getImageData(_x: number, _y: number, width: number, height: number): { data: Uint8ClampedArray } {
    return { data: new Uint8ClampedArray(width * height * 4) };
  }

  putImageData(): void {}
}

const contexts = new WeakMap<HTMLCanvasElement, RecordingContext2D>();

/** Give every canvas the recording context (once ``HTMLCanvasElement`` exists: in a jsdom test). */
export function installRecordingCanvas(): void {
  if (typeof HTMLCanvasElement === "undefined") return;
  HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string) {
    if (kind !== "2d") return null;
    let context = contexts.get(this);
    if (context === undefined) {
      context = new RecordingContext2D(this);
      contexts.set(this, context);
    }
    return context;
  } as typeof HTMLCanvasElement.prototype.getContext;
  globalThis.Path2D ??= RecordedPath2D as unknown as typeof Path2D;
}

function recordingOf(canvas: Element | null): RecordingContext2D | null {
  return canvas instanceof HTMLCanvasElement ? (contexts.get(canvas) ?? null) : null;
}

/** The body the character in ``root`` was last painted with; null before its first frame. */
export function drawnBody(root: Element): DrawnBody | null {
  return recordingOf(root.querySelector("[data-character-body]"))?.last?.body ?? null;
}

/** The shadow the character in ``root`` was last painted with; null before its first frame, or with none. */
export function drawnShadow(root: Element): DrawnShadow | null {
  return recordingOf(root.querySelector("[data-character-shadow]"))?.last?.shadow ?? null;
}

/** How many frames the character in ``root`` has painted its body in. */
export function paintCount(root: Element): number {
  return recordingOf(root.querySelector("[data-character-body]"))?.paintCount ?? 0;
}

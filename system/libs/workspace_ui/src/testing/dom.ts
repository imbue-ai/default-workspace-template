/**
 * The DOM a mithril view test needs beyond jsdom: a requestAnimationFrame for mithril's redraw
 * scheduling, a ResizeObserver that never reports (jsdom lays nothing out), and a 2D canvas that
 * records what is drawn (``canvas.ts``). Imported before mithril, as the first import of a test file,
 * so the polyfills are in place when mithril reads the globals. Kept apart from ``mount.ts``, which
 * imports mithril.
 */

import { installRecordingCanvas } from "./canvas";

globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
  setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;

class SilentResizeObserver {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

globalThis.ResizeObserver ??= SilentResizeObserver as unknown as typeof ResizeObserver;

installRecordingCanvas();

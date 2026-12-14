/* ResizeHandle: the edge of a sidebar, dragged to set its width. A thin separator over the edge of its parent
 * (which must be positioned); a line in the primary shows under the pointer and on focus. The pointer is captured
 * for the drag, so it keeps coming here wherever it goes. The arrow keys step the width, and a double-click puts
 * the default back. The component holds no width: the caller owns it, and hears every change. */

import m from "mithril";
import { splitAttrs } from "./attrs";

export interface ResizeHandleAttrs extends m.Attributes {
  /** The edge of the parent the handle sits on. A handle on the left edge grows the width as it moves left. */
  edge: "right" | "left";
  /** The width now, in px. */
  width: number;
  min: number;
  max: number;
  /** The width changed, held to `min`..`max`: every move of a drag, and each key step. */
  onResize: (width: number) => void;
  /** The width is settled (the drag ended, or a key stepped it): the moment to save it. */
  onCommit?: (width: number) => void;
  /** A double-click: put the default width back, and save it. */
  onReset?: () => void;
  /** The width a drag starts from, when the parent may be drawn narrower than `width` (held back by the window's
   *  edge). Default: `width`. */
  drawnWidth?: (handle: HTMLElement) => number;
  /** What the handle resizes, for assistive tech ("Resize sidebar"). */
  label: string;
  /** Px per arrow-key press. Default 16. */
  step?: number;
  extra?: string;
}

const OWN_KEYS = [
  "edge",
  "width",
  "min",
  "max",
  "onResize",
  "onCommit",
  "onReset",
  "drawnWidth",
  "label",
  "step",
  "extra",
] as const;

const HANDLE_CLASS =
  "resize-handle absolute inset-y-0 z-content w-2 cursor-col-resize touch-none " +
  "after:absolute after:inset-y-0 after:left-1/2 after:w-0.5 after:-translate-x-1/2 after:bg-surface-primary-bold " +
  "after:opacity-0 after:transition-opacity after:duration-base hover:after:opacity-100 " +
  "focus-visible:after:opacity-100 focus-visible:outline-none";

const DEFAULT_STEP_PX = 16;

interface Drag {
  pointerId: number;
  startX: number;
  startWidth: number;
}

export const ResizeHandle: m.ClosureComponent<ResizeHandleAttrs> = () => {
  let drag: Drag | null = null;
  let lastWidth = 0;

  function held(attrs: ResizeHandleAttrs, width: number): number {
    return Math.round(Math.max(attrs.min, Math.min(width, attrs.max)));
  }

  function startWidth(attrs: ResizeHandleAttrs, handle: HTMLElement): number {
    return attrs.drawnWidth === undefined ? attrs.width : attrs.drawnWidth(handle);
  }

  return {
    view(vnode) {
      const attrs = vnode.attrs;
      const direction = attrs.edge === "right" ? 1 : -1;
      const endDrag = (event: PointerEvent & { redraw?: boolean }): void => {
        if (drag === null || event.pointerId !== drag.pointerId) {
          event.redraw = false;
          return;
        }
        drag = null;
        attrs.onCommit?.(lastWidth);
      };
      return m("div", {
        class: `${HANDLE_CLASS} ${attrs.edge === "right" ? "-right-1" : "-left-1"} ${attrs.extra ?? ""}`.trimEnd(),
        role: "separator",
        tabindex: 0,
        "aria-orientation": "vertical",
        "aria-label": attrs.label,
        "aria-valuenow": attrs.width,
        "aria-valuemin": attrs.min,
        "aria-valuemax": attrs.max,
        ...splitAttrs(attrs, OWN_KEYS),
        onpointerdown: (event: PointerEvent) => {
          if (event.button !== 0) return;
          event.preventDefault();
          event.stopPropagation();
          const handle = event.currentTarget as HTMLElement;
          handle.setPointerCapture?.(event.pointerId);
          lastWidth = startWidth(attrs, handle);
          drag = { pointerId: event.pointerId, startX: event.clientX, startWidth: lastWidth };
        },
        onpointermove: (event: PointerEvent & { redraw?: boolean }) => {
          if (drag === null || event.pointerId !== drag.pointerId) {
            event.redraw = false;
            return;
          }
          lastWidth = held(attrs, drag.startWidth + direction * (event.clientX - drag.startX));
          attrs.onResize(lastWidth);
        },
        onpointerup: endDrag,
        onpointercancel: endDrag,
        ondblclick: () => attrs.onReset?.(),
        onkeydown: (event: KeyboardEvent & { redraw?: boolean }) => {
          if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") {
            event.redraw = false;
            return;
          }
          event.preventDefault();
          const step = (event.key === "ArrowRight" ? 1 : -1) * direction * (attrs.step ?? DEFAULT_STEP_PX);
          const width = held(attrs, startWidth(attrs, event.currentTarget as HTMLElement) + step);
          attrs.onResize(width);
          attrs.onCommit?.(width);
        },
      });
    },
  };
};

/**
 * The toasts of ``models/toasts.ts``, stacked at the foot of the page, each going on its own. The stack is a live
 * region that stays mounted while empty: a screen reader announces a note added to a region it already knows, not
 * one that arrives with it.
 *
 * A toast takes no press unless the page offers ``onDismiss``: the shell's never stand between the user and what is
 * under them, while a page whose notes run longer (Files lists what failed) gives each a close button.
 */

import m from "mithril";

import type { Toast } from "../models/toasts";
import { Button } from "./Button";
import { icon } from "./icons";
import { bannerClass } from "./notice";

export interface ToastsAttrs {
  readonly toasts: readonly Toast[];
  /** Where the stack sits: ``fixed`` over the viewport, or ``absolute`` inside a layout, and how far up. */
  readonly placementClass: string;
  /** Give each toast a close button that calls this with its id. */
  readonly onDismiss?: (id: number) => void;
}

export const Toasts: m.Component<ToastsAttrs> = {
  view(vnode) {
    const { toasts, placementClass, onDismiss } = vnode.attrs;
    return m(
      "div",
      {
        role: "status",
        "aria-live": "polite",
        class:
          `toasts pointer-events-none inset-x-0 z-overlay flex flex-col items-center gap-2 px-4 ` + placementClass,
      },
      toasts.map((toast) =>
        m(
          "div",
          {
            key: toast.id,
            "data-toast": "",
            class:
              `${bannerClass("toast", "neutral-bold", { floating: true })} max-w-[min(480px,100%)] animate-[toast-rise_var(--duration-slow)_var(--ease-out)] ` +
              `whitespace-pre-line ${onDismiss === undefined ? "" : "pointer-events-auto"}`,
          },
          [
            m("span", { class: "min-w-0 flex-1" }, toast.message),
            onDismiss === undefined
              ? null
              : m(
                  Button,
                  {
                    variant: "ghost-inverse",
                    icon: true,
                    xs: true,
                    "aria-label": "Dismiss",
                    "data-toast-dismiss": "",
                    onclick: () => onDismiss(toast.id),
                  },
                  m.trust(icon("close", { size: 16 })),
                ),
          ],
        ),
      ),
    );
  },
};

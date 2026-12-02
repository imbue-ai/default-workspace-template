/**
 * Solo mode's one surface (the pull-out-window spec, section 7.5): the host the live-pages layer lays the
 * solo window's page over, filling the viewport. There is no backdrop, no chrome, and no taskbar: the chrome
 * that pulled the window out draws its own bar above this document. A window that is gone from the desktop
 * shows a short note instead of a page.
 */

import m from "mithril";
import { findWindow } from "../reducers/desktopState";
import type { DesktopStore } from "../store/DesktopStore";
import { BootFailureNotice, bootSpinner } from "./FailureLine";

export interface SoloViewAttrs {
  readonly store: DesktopStore;
  readonly windowId: string;
  /** The element the live pages are appended to, created once and never re-rendered. */
  readonly onPagesHostCreated: (host: HTMLElement) => void;
}

export const SoloView: m.Component<SoloViewAttrs> = {
  view(vnode) {
    const { store, windowId } = vnode.attrs;
    const state = store.getState();
    const isKnown = findWindow(state, windowId) !== null;
    const bootFailure = store.getBootFailure();
    return m(
      "div",
      {
        "data-solo-window": windowId,
        // Clipped, not hidden: a hidden box is a scroll container, which the page's scrollIntoView would scroll.
        class: "solo-view relative min-h-0 flex-1 overflow-clip",
      },
      [
        m("div", {
          class: "live-pages pointer-events-none absolute inset-0 outline-none [&>*]:pointer-events-auto",
          oncreate: (created: m.VnodeDOM) => vnode.attrs.onPagesHostCreated(created.dom as HTMLElement),
          onbeforeupdate: () => false,
        }),
        bootFailure !== null
          ? m(
              "div",
              { class: "flex h-full items-center justify-center" },
              m(BootFailureNotice, { failure: bootFailure, onReportBug: store.reportBugAction() }),
            )
          : !store.hasBootAnswered()
            ? m("div", { class: "flex h-full items-center justify-center" }, bootSpinner())
            : isKnown
              ? null
              : m(
                  "div",
                  {
                    "data-solo-window-gone": "",
                    class: "flex h-full items-center justify-center text-(length:--font-size-row) text-faint",
                  },
                  "This window is no longer open.",
                ),
      ],
    );
  },
};

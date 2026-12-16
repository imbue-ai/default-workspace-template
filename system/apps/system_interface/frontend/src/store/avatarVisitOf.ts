/**
 * The avatar's visit (``model/avatarVisit.ts``) over the store: the windows it watches for are this client's on the
 * active desktop, and a window is sized once the store draws it at its page's height. It hears of each change to the
 * store before the desktop is drawn, so a window's first drawing is already held.
 */

import { AvatarVisit } from "../model/avatarVisit";
import { shownWindowIdsOfApps } from "../reducers/desktopState";
import type { DesktopStore } from "./DesktopStore";

export function avatarVisitOf(
  store: DesktopStore,
  isMotionWelcome: () => boolean,
  redraw: () => void,
  schedule?: (callback: () => void, delayMs: number) => void,
): AvatarVisit {
  const visit = new AvatarVisit({
    shownWindowsOf: (apps) => shownWindowIdsOfApps(store.getState(), apps),
    isWindowSized: (windowId) => store.isWindowSized(windowId),
    isMotionWelcome,
    redraw,
    schedule,
  });
  store.subscribe(() => visit.noteDesktop());
  return visit;
}

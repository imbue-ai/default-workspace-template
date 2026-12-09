/**
 * What the shell does for the tour (``TourAction``), over the store. Each names no app: the avatar's window is the
 * pinned one whose pin declares the avatar style, and the onboarding checklist is whichever app registered the
 * message's type.
 */

import { frameFromPixels } from "../geometry/frames";
import type { PixelSize } from "../geometry/frames";
import type { Frame } from "../model/records";
import { ONBOARDING_CHECKLIST_MESSAGE_TYPE } from "../model/tourCards";
import type { TourAction } from "../model/tourCards";
import { avatarPinnedWindow } from "../reducers/desktopState";
import type { DesktopState } from "../reducers/desktopState";

/** What the tour's actions use of the desktop store, which imports this module for the checklist's frame. */
export interface TourActionStore {
  getState(): DesktopState;
  getBackdropSize(): PixelSize;
  showWindow(windowId: string): void;
  showRegisteredPageAt(type: string, frame: Frame): Promise<void>;
}

/** The width of a checklist window the shell opens, and its gap to the backdrop's left and bottom edges, in
 *  pixels. */
const ONBOARDING_CHECKLIST_WIDTH_PX = 260;
const ONBOARDING_CHECKLIST_INSET_PX = 16;
/** The height it opens at, before its page says how tall its list is (``shell:content-height``). */
const ONBOARDING_CHECKLIST_HEIGHT_PX = 220;

/** Where a checklist window the shell opens is put, in fractions of ``backdrop``: a small panel at the desktop's
 *  bottom-left, just above the taskbar, in front of the other windows, none of which is moved for it. A launcher
 *  row or a shortcut that opens one puts it here too (the store's ``launchByHand``). */
export function onboardingChecklistFrame(backdrop: PixelSize): Frame {
  const height = Math.min(ONBOARDING_CHECKLIST_HEIGHT_PX, backdrop.height);
  return frameFromPixels(
    {
      x: ONBOARDING_CHECKLIST_INSET_PX,
      y: Math.max(backdrop.height - ONBOARDING_CHECKLIST_INSET_PX - height, 0),
      width: ONBOARDING_CHECKLIST_WIDTH_PX,
      height,
    },
    backdrop,
  );
}

export function runTourAction(store: TourActionStore, action: TourAction): void {
  switch (action) {
    case "show-avatar-window": {
      const window = avatarPinnedWindow(store.getState());
      if (window !== null) store.showWindow(window.id);
      return;
    }
    case "show-onboarding-checklist":
      void store.showRegisteredPageAt(
        ONBOARDING_CHECKLIST_MESSAGE_TYPE,
        onboardingChecklistFrame(store.getBackdropSize()),
      );
      return;
  }
}

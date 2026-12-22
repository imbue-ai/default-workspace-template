/**
 * What the shell does for the tour (``TourAction``), over the store. Each names no app: the avatar's window is the
 * pinned one whose pin declares the avatar style, and the onboarding checklist is whichever app registered the
 * message's type. Introducing the checklist has the avatar visit its window as it comes on screen here
 * (``model/avatarVisit.ts``).
 */

import type { AvatarVisit } from "../model/avatarVisit";
import { ONBOARDING_CHECKLIST_MESSAGE_TYPE } from "../model/tourCards";
import type { TourAction } from "../model/tourCards";
import { appsShowingMessage, avatarPinnedWindow } from "../reducers/desktopState";
import type { DesktopStore } from "./DesktopStore";

export function runTourAction(store: DesktopStore, visit: AvatarVisit, action: TourAction): void {
  switch (action) {
    case "show-avatar-window": {
      const window = avatarPinnedWindow(store.getState());
      if (window !== null) store.showWindow(window.id);
      return;
    }
    case "show-onboarding-checklist":
      void store.showRegisteredPage(ONBOARDING_CHECKLIST_MESSAGE_TYPE);
      return;
    case "introduce-onboarding-checklist": {
      const apps = appsShowingMessage(store.getState(), ONBOARDING_CHECKLIST_MESSAGE_TYPE);
      visit.expect(apps, store.showRegisteredPage(ONBOARDING_CHECKLIST_MESSAGE_TYPE));
      return;
    }
  }
}

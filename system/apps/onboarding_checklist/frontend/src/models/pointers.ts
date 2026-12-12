/**
 * What a click on a checklist entry does: it shows the item's pointer, which whichever layer owns the thing
 * pointed at draws, or for connecting data sends the agent a request for help, or for the tour's item starts the
 * shell's show-around tour. The chat app draws the pointer at its New chat button, asked through the shell by a
 * message whose type the chat app registers; the Imbue Studio chrome draws the one in its share panel; the shell
 * draws the card popping out of the agent's avatar, and takes the request to the main chat. The page names no app.
 * The click itself is told to the shell first, which keeps it in its activity log: which entry, and whether it was
 * done.
 */

import type { ShellCoachCardPlace } from "@imbue/workspace-ui/src/app_contract";
import type { ChecklistItem } from "./ChecklistItems";
import type { ShareSettingsCoachMark } from "@imbue/workspace-ui/src/embed";
import { BUILD_APP_COACH_TEXT, CONNECT_DATA_REQUEST_TEXT } from "@imbue/workspace-ui/src/onboarding_pointers";

/** The message, sent through the shell, that asks for the pointer at the chat list's New chat button. */
export const SHOW_NEW_CHAT_POINTER_MESSAGE = "onboarding:show-new-chat-pointer";

/** The ways out of the page a pointer is asked for through. */
export interface PointerChannels {
  /** A message for whichever app registered ``type`` (``shell:message``). */
  readonly sendMessage: (type: string, fields: Readonly<Record<string, unknown>>) => void;
  /** A one-button card the shell draws (``shell:show-coach-card``). */
  readonly showCoachCard: (text: string, place: ShellCoachCardPlace) => void;
  /** The chrome's share panel, opened with a bubble at one of its controls (``minds:open-share-settings``). */
  readonly openShareSettings: (coachMark: ShareSettingsCoachMark) => void;
  /** A text the shell runs its launcher's first free-text row with, which sends it to the main chat and shows that
   *  chat (``shell:start-with-text``). */
  readonly startWithText: (text: string) => void;
  /** The shell's show-around tour, from its first card (``shell:start-tour``). */
  readonly startTour: () => void;
  /** The click on an entry, for the shell's activity log (``shell:onboarding-activity``). */
  readonly reportClick: (itemId: string, isDone: boolean) => void;
}

/** Whether a click on the item's entry can do its thing here: one of them needs a chrome that draws coach marks,
 *  and an item this page does not know has nothing to do. */
export function isPointerAvailable(itemId: string, showsCoachMarks: boolean): boolean {
  switch (itemId) {
    case "tour":
    case "new_chat":
    case "build_app":
    case "connect_data":
      return true;
    case "phone_access":
      return showsCoachMarks;
    default:
      return false;
  }
}

/** A click on an entry: the shell is told which entry and whether it was done, then the item's pointer is shown. */
export function pickItem(item: ChecklistItem, channels: PointerChannels): void {
  channels.reportClick(item.id, item.isDone);
  showPointer(item.id, channels);
}

/** Show the item's pointer, or for connecting data send the agent the request, or for the tour's item start the
 *  tour, done or not (a finished tour runs again). */
export function showPointer(itemId: string, channels: PointerChannels): void {
  switch (itemId) {
    case "tour":
      channels.startTour();
      return;
    case "new_chat":
      channels.sendMessage(SHOW_NEW_CHAT_POINTER_MESSAGE, {});
      return;
    case "phone_access":
      channels.openShareSettings("mobile-access");
      return;
    case "build_app":
      channels.showCoachCard(BUILD_APP_COACH_TEXT, { target: "avatar" });
      return;
    case "connect_data":
      channels.startWithText(CONNECT_DATA_REQUEST_TEXT);
      return;
    default:
      return;
  }
}

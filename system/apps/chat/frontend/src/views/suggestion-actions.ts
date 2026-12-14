/**
 * What a click on an action suggestion does (``models/NewChatSuggestions.ts``), and whether this page can do it.
 *
 * Most actions point the user at a control, and the layer that owns the control draws the bubble: the chat root for
 * its New chat button, this page for its own composer, and the chrome itself inside its share panel. The one about
 * connecting data instead sends the chat's agent a request for help, as a picked suggestion is sent. A suggestion
 * whose click needs a layer this page cannot reach is not offered.
 */

import { showCoachMark } from "@imbue/workspace-ui/src/components/CoachMark";
import { BUILD_APP_COACH_TEXT, CONNECT_DATA_REQUEST_TEXT } from "@imbue/workspace-ui/src/onboarding_pointers";
import { framingChatRoot } from "../embedApi";
import type { SuggestionAction } from "../models/Suggestions";
import { openShareSettingsWithCoachMark, showsCoachMarks } from "../shell";
import { focusComposer, submitSuggestion } from "./MessageInput";

// The composer's text area (``views/MessageInput.ts``), of which a page has one.
const COMPOSER_TEXTBOX_SELECTOR = ".message-input-textbox";

/** The chat root's coach mark at its New chat button, or null for a page no chat list frames, or one framed by a
 *  root loaded before it could draw the mark. */
function newChatCoachMarkOfRoot(): (() => void) | null {
  const root = framingChatRoot();
  if (root === null || typeof root.showNewChatCoachMark !== "function") return null;
  return () => root.showNewChatCoachMark();
}

/** Whether this page can do what ``action`` asks for. */
export function canRunSuggestionAction(action: SuggestionAction): boolean {
  switch (action) {
    case "new_chat_coach":
      return newChatCoachMarkOfRoot() !== null;
    case "phone_access":
      return showsCoachMarks();
    case "build_app_coach":
    case "connect_data_request":
      return true;
    default: {
      const unknown: never = action;
      throw new Error(`Unknown suggestion action: ${String(unknown)}`);
    }
  }
}

/** Do what a click on a suggestion carrying ``action`` asks for, in the chat ``chatId``. */
export function runSuggestionAction(action: SuggestionAction, chatId: string): void {
  switch (action) {
    case "new_chat_coach":
      newChatCoachMarkOfRoot()?.();
      return;
    case "phone_access":
      openShareSettingsWithCoachMark("mobile-access");
      return;
    case "build_app_coach": {
      const textbox = document.querySelector<HTMLElement>(COMPOSER_TEXTBOX_SELECTOR);
      if (textbox === null) return;
      showCoachMark({ anchor: textbox, text: BUILD_APP_COACH_TEXT });
      focusComposer();
      return;
    }
    case "connect_data_request":
      submitSuggestion(chatId, CONNECT_DATA_REQUEST_TEXT);
      return;
    default: {
      const unknown: never = action;
      throw new Error(`Unknown suggestion action: ${String(unknown)}`);
    }
  }
}

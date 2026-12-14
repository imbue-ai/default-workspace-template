/**
 * The Lounge's composer hint: the first time this browser shows the Lounge, a coach mark at its composer says how
 * to reach someone there. A room's messages go to no agent, which a person used to agent chats does not expect.
 *
 * Shown once per browser (``models/loungeHints.ts``), by the Lounge's own page once it is on screen. Showing it
 * records the hint at the Lounge's row (``root/loungeHints.ts``) as seen as well: whoever has the Lounge open has
 * found it. It never takes another coach mark's place, and waits for that one to go; one asked for while it is up
 * takes its place, as any mark does. It goes as any coach mark does, and when something is typed (an ``@`` opens
 * the mention list where the bubble sits) or a message is sent.
 */

import { isCoachMarkUp, showCoachMark } from "@imbue/workspace-ui/src/components/CoachMark";
import { hasSeenLoungeHint, isLounge, markLoungeHintSeen } from "../models/loungeHints";
import { addMessageSentListener, removeMessageSentListener } from "../models/Response";

export const LOUNGE_COMPOSER_HINT_TEXT =
  "Type @ to mention a person or an agent. An agent only replies when mentioned.";
// The composer's text area (``views/MessageInput.ts``), of which a page has one.
const COMPOSER_TEXTBOX_SELECTOR = ".message-input-textbox";

/** After a draw of a chat's page: show the hint when ``chat``, the page's own (undefined until the chat list names
 *  it), is the Lounge, the page is on screen, and this browser has not seen it. */
export function showLoungeComposerHintOnce(
  chat: { kind: string; title: string } | undefined,
  isPageShown: boolean,
): void {
  if (!isPageShown || chat === undefined || !isLounge(chat)) return;
  if (isCoachMarkUp() || hasSeenLoungeHint("composer")) return;
  const textbox = document.querySelector<HTMLElement>(COMPOSER_TEXTBOX_SELECTOR);
  if (textbox === null) return;
  const dismiss = (): void => hint.dismiss();
  const hint = showCoachMark({
    anchor: textbox,
    text: LOUNGE_COMPOSER_HINT_TEXT,
    onDismiss: () => {
      removeMessageSentListener(dismiss);
      textbox.removeEventListener("input", dismiss);
    },
  });
  addMessageSentListener(dismiss);
  textbox.addEventListener("input", dismiss);
  markLoungeHintSeen("composer");
  markLoungeHintSeen("row");
}

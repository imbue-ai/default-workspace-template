/**
 * The hint at the Lounge's row in the chat list: the first time this browser shows the list with the Lounge in it, a
 * coach mark at the row says what the room is for. The chat app makes the Lounge by itself once someone else is in
 * the workspace, so the row appears without the user having asked for it.
 *
 * Shown once per browser (``models/loungeHints.ts``), and only where the row can be seen: it waits for the shell to
 * show the root, for a dialog over the root to go, and in the phone layout for the user to open the list's drawer,
 * which it never opens itself. It never scrolls the list either: a Lounge nobody has written in sits at the end, and
 * bringing it into view would take the user away from the chats they opened the list for, so a row out of the list's
 * view is left alone until a draw finds it in view. It never takes another coach mark's place, one that is up or one still on its way to
 * the New chat button (in the phone layout that one opens the drawer this hint's row is in), and waits for that one
 * to go; one asked for while it is up takes its place, as any mark does. A Lounge that is the chat on screen is
 * explained at its composer instead, by its own page (``views/LoungeHint.ts``), which records this hint as seen too.
 */

import { isCoachMarkUp, showCoachMark } from "@imbue/workspace-ui/src/components/CoachMark";
import type { CoachMarkHandle } from "@imbue/workspace-ui/src/components/CoachMark";
import { hasSeenLoungeHint, markLoungeHintSeen } from "../models/loungeHints";
import { isNewChatCoachMarkOnItsWay, whenAtRest } from "./newChatCoachMark";

export const LOUNGE_ROW_HINT_TEXT =
  "The Lounge is a room for chatting with the other people in this workspace. " +
  "Messages here don't go to an agent unless you @mention one.";
// A row of the chat list (``ChatRail.ts``), the rail's or the drawer's, which names its chat in ``data-chat-id``.
const RAIL_ROW_SELECTOR = ".chat-rail-row";
// The part of the list that scrolls (``ChatRail.ts``).
const RAIL_LIST_SELECTOR = ".chat-rail-list";

/** Whether the whole height of ``row`` is within what its list shows now. Only the height: the drawer's slide moves
 *  the row and its list sideways together. */
function isInListView(row: HTMLElement): boolean {
  const list = row.closest(RAIL_LIST_SELECTOR);
  if (list === null) return true;
  const rowBox = row.getBoundingClientRect();
  const listBox = list.getBoundingClientRect();
  return rowBox.top >= listBox.top && rowBox.bottom <= listBox.bottom;
}

/** What the chat root tells the hint. */
export interface LoungeRowHintDeps {
  /** The Lounge's chat, or null while the list holds none. */
  loungeChatId: () => string | null;
  /** The chat the root shows, or null while its slot is empty. */
  shownChatId: () => string | null;
  /** Whether the root's own page can be seen: the shell shows it, and no dialog of the root is over it. */
  isRootInView: () => boolean;
}

export interface LoungeRowHint {
  /** After every draw of the root. */
  afterDraw(): void;
}

export function makeLoungeRowHint(deps: LoungeRowHintDeps, root: ParentNode = document): LoungeRowHint {
  let up: CoachMarkHandle | null = null;
  // While the row's place is awaited (the drawer's slide), so that the draws meanwhile start no second wait.
  let isPlacing = false;

  /** The Lounge's row when the hint is owed and can be seen there now, else null. */
  function rowToPointAt(): HTMLElement | null {
    if (hasSeenLoungeHint("row") || isCoachMarkUp() || isNewChatCoachMarkOnItsWay()) return null;
    if (!deps.isRootInView()) return null;
    const loungeChatId = deps.loungeChatId();
    if (loungeChatId === null || loungeChatId === deps.shownChatId()) return null;
    for (const row of root.querySelectorAll<HTMLElement>(RAIL_ROW_SELECTOR)) {
      if (row.dataset.chatId === loungeChatId) return isInListView(row) ? row : null;
    }
    return null;
  }

  async function pointAt(row: HTMLElement): Promise<void> {
    isPlacing = true;
    await whenAtRest(row);
    isPlacing = false;
    // Read again: the root went on drawing while the row came to rest.
    const rested = rowToPointAt();
    if (rested === null) return;
    up = showCoachMark({
      anchor: rested,
      text: LOUNGE_ROW_HINT_TEXT,
      onDismiss: () => {
        up = null;
      },
    });
    markLoungeHintSeen("row");
  }

  return {
    afterDraw() {
      if (up !== null) {
        // The Lounge came on screen some other way than by a click on its row (a click on a person in the desktop's
        // tray): its page explains it from here.
        const loungeChatId = deps.loungeChatId();
        if (loungeChatId !== null && loungeChatId === deps.shownChatId()) up.dismiss();
        return;
      }
      if (isPlacing) return;
      const row = rowToPointAt();
      if (row !== null) void pointAt(row);
    },
  };
}

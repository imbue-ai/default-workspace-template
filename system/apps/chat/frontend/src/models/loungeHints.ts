/**
 * What the Lounge's two one-time hints share: which chat is the Lounge, and which of the hints this browser has
 * shown. The hint at the Lounge's row is the chat root's (``root/loungeHints.ts``) and the one at its composer the
 * Lounge's own page's (``views/LoungeHint.ts``): two documents of one origin, so the record is kept per browser, in
 * storage, where both read it, and where each person sharing a workspace has their own.
 */

// The title the chat app makes the Lounge under (``lounge.py``), as the comparison below spells it.
const LOUNGE_TITLE = "lounge";

export type LoungeHint = "row" | "composer";

const STORAGE_KEYS: Readonly<Record<LoungeHint, string>> = {
  row: "chat-lounge-row-hint-seen",
  composer: "chat-lounge-composer-hint-seen",
};

// The hints shown from this page, for a browser that refuses storage.
const seenOnThisPage = new Set<LoungeHint>();

/** Whether ``chat`` is the Lounge the hints explain: the room so titled, whatever the case. The chat app's own
 *  Lounge can also be an agent chat carrying the title, which is no room for people and takes neither hint. */
export function isLounge(chat: { kind: string; title: string }): boolean {
  return chat.kind === "room" && chat.title.trim().toLowerCase() === LOUNGE_TITLE;
}

export function hasSeenLoungeHint(hint: LoungeHint): boolean {
  if (seenOnThisPage.has(hint)) return true;
  try {
    return window.localStorage.getItem(STORAGE_KEYS[hint]) !== null;
  } catch {
    return false;
  }
}

export function markLoungeHintSeen(hint: LoungeHint): void {
  seenOnThisPage.add(hint);
  try {
    window.localStorage.setItem(STORAGE_KEYS[hint], "true");
  } catch {
    // A browser that refuses storage shows the hint once per page instead.
  }
}

export function resetLoungeHintsForTests(): void {
  seenOnThisPage.clear();
}

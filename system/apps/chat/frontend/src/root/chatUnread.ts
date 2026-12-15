/**
 * Which chats have finished a turn the user has not looked at yet: the "done, come back to me"
 * mark the list shows, so a chat that answered while the user was elsewhere stands out from
 * one merely sitting idle.
 *
 * Read off the chat list: a chat whose status goes from working or background to anything but
 * those two is marked unless the root shows it on screen as the turn ends and the person touched
 * it during that turn, that is, clicked or typed while the root showed it at some point since the
 * turn started (or in the minute before, the send that started it). Being on screen is not
 * enough: the root shows whatever a show put in its window, a sleeping laptop's brief wakes
 * included, with nobody at it. The mark goes when the person touches the chat (a click or key
 * press while the root shows it, or picking it in the list), or when it is working or waiting on a
 * background task again (a new turn makes the old reply old news). A turn that ends to wait on a
 * background task (working to background) is not done: the task's report starts the next turn.
 * Kept per browser, in storage, so it survives a reload and every root of this browser agrees. A
 * root that does not show the chat (the hidden frame a pulled-out window leaves behind) marks its
 * finished turn too, so the root that saw the person there as the turn ended takes that mark off.
 */

const STORAGE_KEY = "chat-root-unread";

// The statuses of a chat that will go on by itself: a turn in flight, or one a pending task will start.
const BUSY_STATUSES: ReadonlySet<string> = new Set(["working", "background"]);

// How long before a turn is seen to start a touch still counts toward it: the person's send lands a moment before
// the chat list says the chat is working, and a chat woken from stopped takes a while longer.
export const SEND_GRACE_MS = 60_000;

let unreadChatIds = new Set<string>();
let lastStatusByChatId = new Map<string, string>();
// When this root first saw each busy chat's current run of work.
const busySinceMsByChatId = new Map<string, number>();
// When the person last clicked or typed while the root showed each chat.
const touchedAtMsByChatId = new Map<string, number>();
// The chats whose latest turn this root saw end on screen with the person there, until they are busy again.
const seenTurnChatIds = new Set<string>();

function load(): Set<string> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const parsed: unknown = raw === null ? [] : JSON.parse(raw);
    return new Set(Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === "string") : []);
  } catch {
    return new Set();
  }
}

function save(): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify([...unreadChatIds]));
  } catch {
    // A browser that refuses storage still gets the state for this page's lifetime.
  }
}

export function initChatUnread(): void {
  unreadChatIds = load();
  window.addEventListener("storage", (event: StorageEvent) => {
    if (event.key !== STORAGE_KEY) return;
    unreadChatIds = load();
    if (dropSeenTurnMarks()) save();
  });
}

/** Take off the marks another root put on turns this root saw the person there for; answers whether any went. */
function dropSeenTurnMarks(): boolean {
  let isChanged = false;
  for (const chatId of seenTurnChatIds) {
    if (unreadChatIds.delete(chatId)) isChanged = true;
  }
  return isChanged;
}

function isTouchedDuringTurn(chatId: string): boolean {
  const touchedAtMs = touchedAtMsByChatId.get(chatId);
  const busySinceMs = busySinceMsByChatId.get(chatId);
  return touchedAtMs !== undefined && busySinceMs !== undefined && touchedAtMs >= busySinceMs - SEND_GRACE_MS;
}

/** Fold one chat list push in: ``statusByChatId`` is every listed chat's status, and
 *  ``shownChatId`` the chat the root is showing on screen right now (null for none). */
export function noteStatuses(statusByChatId: ReadonlyMap<string, string>, shownChatId: string | null): void {
  const nowMs = Date.now();
  let isChanged = false;
  for (const [chatId, status] of statusByChatId) {
    const previous = lastStatusByChatId.get(chatId);
    const wasBusy = previous !== undefined && BUSY_STATUSES.has(previous);
    if (BUSY_STATUSES.has(status)) {
      if (!wasBusy) busySinceMsByChatId.set(chatId, nowMs);
      seenTurnChatIds.delete(chatId);
      if (unreadChatIds.delete(chatId)) isChanged = true;
    } else if (wasBusy) {
      if (chatId === shownChatId && isTouchedDuringTurn(chatId)) {
        seenTurnChatIds.add(chatId);
      } else {
        unreadChatIds.add(chatId);
        isChanged = true;
      }
      busySinceMsByChatId.delete(chatId);
    }
  }
  if (dropSeenTurnMarks()) isChanged = true;
  for (const chatId of unreadChatIds) {
    if (!statusByChatId.has(chatId)) {
      unreadChatIds.delete(chatId);
      isChanged = true;
    }
  }
  for (const known of [busySinceMsByChatId, touchedAtMsByChatId]) {
    for (const chatId of known.keys()) {
      if (!statusByChatId.has(chatId)) known.delete(chatId);
    }
  }
  for (const chatId of seenTurnChatIds) {
    if (!statusByChatId.has(chatId)) seenTurnChatIds.delete(chatId);
  }
  lastStatusByChatId = new Map(statusByChatId);
  if (isChanged) save();
}

export function isUnread(chatId: string): boolean {
  return unreadChatIds.has(chatId);
}

/** The person clicked or typed while the root showed ``chatId``: whatever it finished has been seen, and a turn
 *  under way is one they are there for. Answers whether that took a mark off. */
export function noteTouched(chatId: string): boolean {
  touchedAtMsByChatId.set(chatId, Date.now());
  const isMarkTaken = unreadChatIds.delete(chatId);
  if (isMarkTaken) save();
  return isMarkTaken;
}

/**
 * The chats with a finished turn the viewer has not seen (``GET /api/chats/unseen``), which the chat list marks
 * done. The chat app keeps what each person has seen: their input in a page of the chat (a press or a scroll), their
 * pick of it in the list, or their opening of its notification, so every page and device of theirs agrees, and a turn
 * that finished while none was open is still marked (the chat README's "Presence and seeing").
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { addUnseenUpdatedListener } from "./Chats";

let unseenChatIds: ReadonlySet<string> = new Set();
let unseenLoad: Promise<void> | null = null;
// A push that came while a read was out: its answer may predate the change, so another read follows it.
let isReadAgainWanted = false;
let isListening = false;

/** The chats whose latest finished turn the viewer has not seen. */
export function getUnseenChatIds(): ReadonlySet<string> {
  return unseenChatIds;
}

/** Read the viewer's unseen chats, and again on every ``unseen_updated`` push. */
export function watchUnseenChats(): Promise<void> {
  if (!isListening) {
    isListening = true;
    addUnseenUpdatedListener(() => void loadUnseenChats());
  }
  return loadUnseenChats();
}

function loadUnseenChats(): Promise<void> {
  if (unseenLoad !== null) {
    isReadAgainWanted = true;
    return unseenLoad;
  }
  unseenLoad = m
    .request<{ chat_ids: string[] }>({ method: "GET", url: apiUrl("/api/chats/unseen") })
    .then((answer) => {
      unseenChatIds = new Set(answer.chat_ids);
      m.redraw();
    })
    .catch((error: unknown) => {
      console.warn("Failed to load the unseen chats", error);
    })
    .finally(() => {
      unseenLoad = null;
      if (isReadAgainWanted) {
        isReadAgainWanted = false;
        void loadUnseenChats();
      }
    });
  return unseenLoad;
}

/** The viewer picked the chat in the list: they have seen it. Its mark goes at once, and the chat app is told. */
export function noteChatPicked(chatId: string): void {
  if (unseenChatIds.has(chatId)) {
    unseenChatIds = new Set([...unseenChatIds].filter((id) => id !== chatId));
  }
  void m
    .request({ method: "POST", url: apiUrl(`/api/chats/${encodeURIComponent(chatId)}/seen`) })
    .catch((error: unknown) => {
      console.warn(`Failed to tell the chat app chat ${chatId} was seen`, error);
    });
}

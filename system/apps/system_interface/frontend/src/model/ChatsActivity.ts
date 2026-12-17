/**
 * What every chat is doing (the multiplayer spec, section 6.4), as the chat app reports it to the shell and the
 * shell pushes it (`chats_activity`, on connect once reported and on every chat-list change): what the agent's
 * card lists under "Working on" and "Needs you", and what the phone bar's chat control marks.
 */

import type { ChatActivity } from "./records";

let chats: ChatActivity[] = [];

export function applyChatsActivity(next: ChatActivity[]): void {
  chats = next;
}

/** The chats the agent is working on: a turn in flight, or a background task about to start one. */
export function workingOn(): ChatActivity[] {
  return chats.filter((chat) => chat.status === "working" || chat.status === "background");
}

/** The chats waiting on the user: a permission request stands. */
export function needsYou(): ChatActivity[] {
  return chats.filter((chat) => chat.status === "attention");
}

/** What the phone bar's chat control marks: a chat waiting on the user, or one that stopped on an error. */
export type ChatAlert = "needs-you" | "error";

/** The chats' alert for the phone bar, or null for none: a chat waiting on the user outranks one that stopped on an
 *  error (the chat app reports an interrupted chat as one). A working chat is not one: the avatar's mood shows it. */
export function chatAlert(): ChatAlert | null {
  if (needsYou().length > 0) return "needs-you";
  if (chats.some((chat) => chat.status === "error")) return "error";
  return null;
}

/** Forget every report. Test-only. */
export function resetChatsActivityForTesting(): void {
  chats = [];
}

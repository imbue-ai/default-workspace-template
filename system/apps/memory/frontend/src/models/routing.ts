/**
 * Where things are: which page a path names (the list at ``/``, a memory at ``/notes/<note id>``, the recent changes
 * at ``/changes``), the title the window shows for it, and a chat's page on the chat app's own origin.
 */

import { deriveAppOrigin } from "@imbue/workspace-ui/src/origin";

export type Page = { kind: "list" } | { kind: "note"; noteId: string } | { kind: "changes" };

export const APP_TITLE = "Memory";

/** Where the server puts the chat app's origin label in the document (``memory_app/documents.py``). */
const CHAT_LABEL_META_NAME = "memory-chat-label";

export function pageOf(pathname: string): Page {
  const segments = pathname.split("/").filter((segment) => segment !== "");
  if (segments.length === 2 && segments[0] === "notes")
    return { kind: "note", noteId: decodeURIComponent(segments[1]) };
  if (segments.length === 1 && segments[0] === "changes") return { kind: "changes" };
  return { kind: "list" };
}

export function notePathOf(noteId: string): string {
  return `/notes/${encodeURIComponent(noteId)}`;
}

export const CHANGES_PATH = "/changes";

/** The path a page is served at. */
export function pathOf(page: Page): string {
  switch (page.kind) {
    case "list":
      return "/";
    case "note":
      return notePathOf(page.noteId);
    case "changes":
      return CHANGES_PATH;
  }
}

/** The title the window shows for a page; a memory's is its title once known. */
export function titleOf(page: Page, noteTitle: string | null): string {
  switch (page.kind) {
    case "list":
      return APP_TITLE;
    case "note":
      return noteTitle ?? page.noteId;
    case "changes":
      return "Recent changes";
  }
}

/** The chat's page on the chat app's origin: its minted label on this workspace's coordinate, or the bare name
 *  while the chat app has not registered. ``host`` and ``protocol`` default to this page's own. */
export function chatUrlOf(
  chatId: string,
  host: string = window.location.host,
  protocol: string = window.location.protocol,
): string {
  const label = document.querySelector(`meta[name="${CHAT_LABEL_META_NAME}"]`)?.getAttribute("content") ?? "";
  return `${deriveAppOrigin(label || "chat", host, protocol)}?chat=${encodeURIComponent(chatId)}`;
}

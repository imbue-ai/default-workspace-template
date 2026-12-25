/**
 * What the chat app injects into its document's head (``documents.py``): the chat's own
 * identity (and, on a subagent page, the agent and session it shows), its kind and whether it is
 * the welcome chat with its welcome unanswered, and the terminal app's origin label, so the page
 * reads them off itself rather than guessing them from the URL.
 */

/** The content of the document's ``name`` meta tag, or null for none. For what a model reads as well as views do, so
 *  it tolerates a test's document-less environment. */
function metaContentForModels(name: string): string | null {
  if (typeof document === "undefined" || typeof document.querySelector !== "function") return null;
  return document.querySelector(`meta[name="${name}"]`)?.getAttribute("content") ?? null;
}

/** The chat the chat document shows. */
export function getChatId(): string {
  return document.querySelector('meta[name="system-interface-chat-id"]')?.getAttribute("content") ?? "";
}

/** What the chat is: ``room`` for a room's page (which draws no model bar and tags the agent by mention), else ``agent``. */
export function getChatKind(): "agent" | "room" {
  return metaContentForModels("system-interface-chat-kind") === "room" ? "room" : "agent";
}

/** Whether the chat the document shows is the welcome chat, the one a first-run workspace opened on, with nothing
 *  yet answered to its welcome. */
export function isWelcomeUnanswered(): boolean {
  return metaContentForModels("system-interface-chat-welcome") === "true";
}

/** The agent whose session a subagent page shows; "" for a chat's own page. */
export function getChatAgentId(): string {
  return document.querySelector('meta[name="system-interface-chat-agent-id"]')?.getAttribute("content") ?? "";
}

/** The terminal app's origin label, which the chat app reads from the registry into the page. */
export function getTerminalOriginLabel(): string {
  return document.querySelector('meta[name="system-interface-terminal-label"]')?.getAttribute("content") ?? "";
}

/** The subagent session the chat document shows; "" for a chat's own page. */
export function getChatSessionId(): string {
  return document.querySelector('meta[name="system-interface-chat-session-id"]')?.getAttribute("content") ?? "";
}

/** Whether the document is a subagent view rather than a chat's own page. */
export function isSubagentPage(): boolean {
  // Read while a transcript is drawn, so it tolerates a test's document-less environment, as ``getChatKind`` does.
  if (typeof document === "undefined" || typeof document.querySelector !== "function") return false;
  return getChatSessionId() !== "";
}

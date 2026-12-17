/**
 * Memory changes, notes and a fake chat app behind ``fetch``, for the tests of the memory cards' store and view.
 */

import type { ChatMemoryChange, ChatMemoryChanges, MemoryNote } from "./MemoryChanges";

export const MEMORY_TEST_CHAT = "agent-memory-chat";

export const MEMORY_LIST_ROUTE = `GET /api/chats/${MEMORY_TEST_CHAT}/memory-changes`;

/** An agent saved the note "Tea" in the test chat. */
export function memoryChangeFixture(overrides: Partial<ChatMemoryChange> = {}): ChatMemoryChange {
  return {
    change_id: "change-1",
    kind: "added",
    title: "Tea",
    changed_at: "2026-12-17T10:00:00Z",
    after_event_id: "a-1",
    note_id: "tea",
    is_note_present: true,
    can_undo: false,
    undone_at: null,
    before_text: null,
    after_text: "# Tea\nLikes green tea.",
    ...overrides,
  };
}

/** The note behind ``memoryChangeFixture()``, as the note routes serve it. */
export function memoryNoteFixture(overrides: Partial<MemoryNote> = {}): MemoryNote {
  return {
    id: "tea",
    name: "tea",
    file_name: "tea.md",
    title: "Tea",
    summary: "Likes green tea",
    kind: "user",
    body: "Likes green tea.",
    why: "",
    how: "",
    links: [],
    raw: "---\nname: tea\ndescription: Likes green tea\n---\nLikes green tea.\n",
    version: "v1",
    is_index_only: false,
    ...overrides,
  };
}

/** What the listing route answers for the owner of a workspace whose Memory app is registered. */
export function memoryListingFixture(
  changes: ChatMemoryChange[],
  overrides: Partial<ChatMemoryChanges> = {},
): ChatMemoryChanges {
  return { changes, memory_app_label: "memory-abc123", is_read_only: false, ...overrides };
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** A request the page made: its method, path and parsed body. */
export interface SentRequest {
  method: string;
  path: string;
  body: unknown;
}

/** The chat app as the page reaches it through ``fetch``: each request is answered by the next answer queued for its
 *  route ("METHOD /path"), and recorded. A request with no answer queued fails the test. */
export class FakeChatApp {
  readonly sent: SentRequest[] = [];
  private readonly answersByRoute = new Map<string, (() => Promise<Response>)[]>();

  answer(route: string, ...answers: (() => Promise<Response>)[]): void {
    this.answersByRoute.set(route, [...(this.answersByRoute.get(route) ?? []), ...answers]);
  }

  readonly fetch = async (url: string, init: RequestInit = {}): Promise<Response> => {
    const method = init.method ?? "GET";
    const path = new URL(url, "http://chat.test").pathname;
    this.sent.push({ method, path, body: init.body === undefined ? undefined : JSON.parse(String(init.body)) });
    const next = this.answersByRoute.get(`${method} ${path}`)?.shift();
    if (next === undefined) throw new Error(`nothing queued for ${method} ${path}`);
    return next();
  };

  sentTo(route: string): SentRequest[] {
    return this.sent.filter((request) => `${request.method} ${request.path}` === route);
  }
}

/** Let the requests the page made answer. */
export async function settleMemoryRequests(): Promise<void> {
  for (let turn = 0; turn < 20; turn++) await new Promise((resolve) => setTimeout(resolve, 0));
}

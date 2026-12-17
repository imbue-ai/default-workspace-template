// @vitest-environment jsdom
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  type ChatMemoryChange,
  editMemoryDraft,
  getMemoryChangesKey,
  memoryCardEntryOf,
  memoryChangesOf,
  openMemoryEditor,
  rereadMemoryChanges,
  resetMemoryChangesForTests,
} from "./MemoryChanges";
import {
  FakeChatApp,
  MEMORY_LIST_ROUTE,
  MEMORY_TEST_CHAT,
  jsonResponse,
  memoryChangeFixture,
  memoryListingFixture,
  memoryNoteFixture,
  settleMemoryRequests,
} from "./memoryChangesFixture";

const CHAT = MEMORY_TEST_CHAT;
const LIST_ROUTE = MEMORY_LIST_ROUTE;
const change = memoryChangeFixture;
const note = memoryNoteFixture;
const listing = memoryListingFixture;
const json = jsonResponse;
const settle = settleMemoryRequests;

let app: FakeChatApp;

beforeEach(() => {
  resetMemoryChangesForTests();
  app = new FakeChatApp();
  vi.stubGlobal("fetch", app.fetch);
  vi.spyOn(m, "redraw").mockImplementation(() => undefined);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("reading a chat's memory changes", () => {
  it("reads the chat's changes once on the first ask, and has none until the read answers", async () => {
    app.answer(LIST_ROUTE, async () => json(listing([change()])));

    expect(memoryChangesOf(CHAT)).toEqual([]);
    expect(memoryChangesOf(CHAT)).toEqual([]);
    await settle();

    expect(app.sentTo(LIST_ROUTE)).toHaveLength(1);
    expect(memoryChangesOf(CHAT).map((known) => known.title)).toEqual(["Tea"]);
    expect(m.redraw).toHaveBeenCalled();
  });

  // The push names no chat: an edit in the Memory app can touch cards in several.
  it("reads every chat it was asked about again when the chat app says the memory changed, and only those", async () => {
    const otherChat = "agent-other-chat";
    app.answer(LIST_ROUTE, async () => json(listing([change()])));
    app.answer(`GET /api/chats/${otherChat}/memory-changes`, async () => json(listing([])));
    memoryChangesOf(CHAT);
    memoryChangesOf(otherChat);
    await settle();
    vi.mocked(m.redraw).mockClear();

    app.answer(LIST_ROUTE, async () => json(listing([change(), change({ change_id: "change-2", title: "Desk" })])));
    app.answer(`GET /api/chats/${otherChat}/memory-changes`, async () => json(listing([])));
    rereadMemoryChanges();
    await settle();

    expect(app.sentTo(LIST_ROUTE)).toHaveLength(2);
    expect(app.sentTo(`GET /api/chats/${otherChat}/memory-changes`)).toHaveLength(2);
    expect(app.sent).toHaveLength(4);
    expect(memoryChangesOf(CHAT).map((known) => known.title)).toEqual(["Tea", "Desk"]);
    expect(m.redraw).toHaveBeenCalled();
  });

  it("keeps the answer of the later read when an earlier read answers after it", async () => {
    let answerFirst: (response: Response) => void = () => undefined;
    app.answer(
      LIST_ROUTE,
      () => new Promise<Response>((resolve) => (answerFirst = resolve)),
      async () => json(listing([change({ title: "Newer" })])),
    );
    memoryChangesOf(CHAT);
    rereadMemoryChanges();
    await settle();
    expect(memoryChangesOf(CHAT).map((known) => known.title)).toEqual(["Newer"]);

    answerFirst(json(listing([change({ title: "Older" })])));
    await settle();

    expect(memoryChangesOf(CHAT).map((known) => known.title)).toEqual(["Newer"]);
  });

  // A read failure must not hide the cards the page already draws.
  it("keeps the changes it knows when a read fails, and reads again on the next push", async () => {
    app.answer(LIST_ROUTE, async () => json(listing([change()])));
    memoryChangesOf(CHAT);
    await settle();
    vi.spyOn(console, "warn").mockImplementation(() => undefined);

    app.answer(LIST_ROUTE, async () => json({ detail: "boom" }, 500));
    rereadMemoryChanges();
    await settle();
    expect(memoryChangesOf(CHAT).map((known) => known.title)).toEqual(["Tea"]);

    app.answer(LIST_ROUTE, async () => json(listing([change(), change({ change_id: "change-2", title: "Desk" })])));
    rereadMemoryChanges();
    await settle();
    expect(memoryChangesOf(CHAT).map((known) => known.title)).toEqual(["Tea", "Desk"]);
  });
});

describe("a card's editor", () => {
  it("keeps what the user typed when the chat's changes are read again", async () => {
    app.answer(LIST_ROUTE, async () => json(listing([change()])));
    app.answer("GET /api/memory/notes/tea", async () => json(note()));
    memoryChangesOf(CHAT);
    await settle();
    await openMemoryEditor(CHAT, "change-1");
    editMemoryDraft("change-1", { summary: "Prefers oolong now" });

    app.answer(LIST_ROUTE, async () => json(listing([change({ after_text: "# Tea\nLikes oolong." })])));
    rereadMemoryChanges();
    await settle();

    expect(memoryCardEntryOf("change-1").editor?.summary).toBe("Prefers oolong now");
    expect(memoryCardEntryOf("change-1").editor?.body).toBe("Likes green tea.");
  });
});

// The panel reuses the rows it built until their key changes; a change pushed to a chat whose transcript then stays
// quiet must still reach the rows, through this key.
describe("getMemoryChangesKey", () => {
  async function keyAfterReading(changes: ChatMemoryChange[]): Promise<string> {
    app.answer(LIST_ROUTE, async () => json(listing(changes)));
    rereadMemoryChanges();
    await settle();
    return getMemoryChangesKey(CHAT);
  }

  beforeEach(async () => {
    app.answer(LIST_ROUTE, async () => json(listing([change()])));
    memoryChangesOf(CHAT);
    await settle();
  });

  it("changes when a pushed read brings a card the chat did not have", async () => {
    const before = getMemoryChangesKey(CHAT);

    expect(await keyAfterReading([change(), change({ change_id: "change-2", title: "Desk" })])).not.toBe(before);
  });

  it("changes when a card moves to another message, and when one is dropped", async () => {
    const before = getMemoryChangesKey(CHAT);
    const moved = await keyAfterReading([change({ after_event_id: "a-2" })]);
    expect(moved).not.toBe(before);

    expect(await keyAfterReading([])).not.toBe(moved);
  });

  // What a card shows is read when it draws, so its rows need not be built again for it.
  it("stays the same when only what a card shows changed", async () => {
    const before = getMemoryChangesKey(CHAT);

    expect(await keyAfterReading([change({ undone_at: "2026-12-17T11:00:00Z", after_text: "# Tea" })])).toBe(before);
  });
});

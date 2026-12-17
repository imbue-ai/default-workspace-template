// @vitest-environment jsdom
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CHANGE_NOT_ANSWERED_SENTENCE } from "@imbue/workspace-ui/src/app_contract";
import {
  type ChatMemoryChange,
  REMOVAL_REFUSED_SENTENCE,
  memoryChangesOf,
  resetMemoryChangesForTests,
} from "../models/MemoryChanges";
import {
  FakeChatApp,
  MEMORY_LIST_ROUTE,
  MEMORY_TEST_CHAT,
  jsonResponse,
  memoryChangeFixture,
  memoryListingFixture,
  memoryNoteFixture,
  settleMemoryRequests,
} from "../models/memoryChangesFixture";
import { stubShellConnection } from "../shellConnectionFixture";
import {
  type MemoryCardHandlers,
  type MemoryCardState,
  MemoryRemoveDialog,
  memoryCardsOf,
  renderMemoryCard,
} from "./memory-card";

function change(overrides: Partial<ChatMemoryChange> = {}): ChatMemoryChange {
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

function cardState(changeOverrides: Partial<ChatMemoryChange> = {}, overrides: Partial<MemoryCardState> = {}) {
  const state: MemoryCardState = {
    change: change(changeOverrides),
    isReadOnly: false,
    isMemoryAppKnown: true,
    isShown: false,
    editor: null,
    isDiscardAsked: false,
    isBusy: false,
    failure: null,
    undoConflict: null,
    ...overrides,
  };
  return state;
}

function recordingHandlers(): MemoryCardHandlers & { calls: string[] } {
  const calls: string[] = [];
  return {
    calls,
    onToggleShown: () => calls.push("toggle-shown"),
    onOpenInMemory: () => calls.push("open-in-memory"),
    onEdit: () => calls.push("edit"),
    onSummaryInput: (summary) => calls.push(`summary:${summary}`),
    onBodyInput: (body) => calls.push(`body:${body}`),
    onSave: () => calls.push("save"),
    onCancelEdit: () => calls.push("cancel-edit"),
    onDiscardAnswer: (isDiscarded) => calls.push(`discard:${isDiscarded}`),
    onLoadNewVersion: () => calls.push("load-new-version"),
    onRemove: () => calls.push("remove"),
    onUndo: () => calls.push("undo"),
    onUndoAnyway: () => calls.push("undo-anyway"),
    onKeep: () => calls.push("keep"),
  };
}

function draw(state: MemoryCardState, handlers: MemoryCardHandlers = recordingHandlers()): HTMLElement {
  const root = document.createElement("div");
  m.render(root, renderMemoryCard(state, handlers));
  return root;
}

function lineOf(root: HTMLElement): string {
  return root.querySelector(".memory-card-line")?.textContent ?? "";
}

function buttonsOf(root: HTMLElement): string[] {
  return [...root.querySelectorAll("button")].map((button) => button.textContent ?? "");
}

/** The buttons that change the memory, which a card offers only to someone who may change it. */
const CHANGING_ACTIONS = ["Edit", "Undo", "Remove", "Restore"];

function changingActionsOf(root: HTMLElement): string[] {
  return buttonsOf(root).filter((label) => CHANGING_ACTIONS.includes(label));
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("renderMemoryCard: the card's line and what it offers", () => {
  it("says a new memory was saved, and offers Edit and Remove", () => {
    const root = draw(cardState({ kind: "added" }));

    expect(lineOf(root)).toBe("Saved to memory: Tea");
    expect(changingActionsOf(root)).toEqual(["Edit", "Remove"]);
  });

  it("says a memory was updated, and offers Edit, Undo and Remove", () => {
    const root = draw(cardState({ kind: "changed", can_undo: true, before_text: "# Tea" }));

    expect(lineOf(root)).toBe("Updated memory: Tea");
    expect(changingActionsOf(root)).toEqual(["Edit", "Undo", "Remove"]);
  });

  it("says a memory was deleted, and offers Restore alone", () => {
    const root = draw(
      cardState({ kind: "deleted", can_undo: true, note_id: null, is_note_present: false, after_text: null }),
    );

    expect(lineOf(root)).toBe("Deleted memory: Tea");
    expect(changingActionsOf(root)).toEqual(["Restore"]);
  });

  it("says the index was updated, without a title, and offers Undo alone", () => {
    const root = draw(
      cardState({ kind: "index", title: "Memory index", can_undo: true, note_id: null, is_note_present: false }),
    );

    expect(lineOf(root)).toBe("Updated the memory index");
    expect(changingActionsOf(root)).toEqual(["Undo"]);
  });

  it("says a change was undone, and offers nothing that changes it", () => {
    const root = draw(cardState({ kind: "changed", can_undo: false, undone_at: "2026-12-17T11:00:00Z" }));

    expect(lineOf(root)).toBe("Memory change undone");
    expect(changingActionsOf(root)).toEqual([]);
  });

  it.each(["added", "changed"] as const)(
    "says a %s memory that is gone was removed, still naming it, and offers nothing",
    (kind) => {
      const root = draw(cardState({ kind, note_id: null, is_note_present: false, can_undo: kind === "changed" }));

      expect(lineOf(root)).toBe("Removed from memory: Tea");
      expect(changingActionsOf(root)).toEqual([]);
      expect(buttonsOf(root)).not.toContain("Open in Memory");
    },
  );

  // The user's removal cleared the title and the text from every record of the note.
  it("says a memory the user removed was removed, with no title, no text and nothing to press", () => {
    const root = draw(
      cardState({
        kind: "changed",
        title: "",
        note_id: null,
        is_note_present: false,
        before_text: null,
        after_text: null,
      }),
    );

    expect(lineOf(root)).toBe("Removed from memory");
    expect(buttonsOf(root)).toEqual([]);
  });

  // A visitor, or anyone in a preview.
  it.each([
    ["added", {}],
    ["changed", { can_undo: true }],
    ["deleted", { can_undo: true, note_id: null, is_note_present: false }],
    ["index", { title: "Memory index", can_undo: true, note_id: null, is_note_present: false }],
  ] as const)("offers nothing that changes a %s memory to someone who may not change it", (kind, overrides) => {
    const root = draw(cardState({ kind, ...overrides }, { isReadOnly: true }));

    expect(changingActionsOf(root)).toEqual([]);
  });

  // What a visitor is served: the line, with no text and no note to open.
  it("shows a visitor the card's line alone", () => {
    const root = draw(cardState({ note_id: null, before_text: null, after_text: null }, { isReadOnly: true }));

    expect(lineOf(root)).toBe("Saved to memory: Tea");
    expect(buttonsOf(root)).toEqual([]);
  });

  it("offers to open the note in the Memory app only when the app is registered", () => {
    expect(buttonsOf(draw(cardState()))).toContain("Open in Memory");
    expect(buttonsOf(draw(cardState({}, { isMemoryAppKnown: false })))).not.toContain("Open in Memory");
  });

  // A failure says to try again; a card with nothing left to try must not say it.
  it("drops what went wrong once the card offers nothing to try again", () => {
    const failure = { message: "The memory index kept changing, so nothing was saved. Try again.", details: null };
    const live = draw(cardState({}, { failure: { ...failure, isHelpOwed: false } }));
    const gone = draw(
      cardState({ note_id: null, is_note_present: false }, { failure: { ...failure, isHelpOwed: false } }),
    );

    expect(live.querySelector(".memory-card-error")?.textContent).toBe(failure.message);
    expect(gone.querySelector(".memory-card-error")).toBeNull();
  });
});

describe("renderMemoryCard: the changed lines", () => {
  const before = ["# Tea", "", "Likes green tea.", "Brews it at 80C.", "Takes no sugar.", "Drinks it at 4pm."].join(
    "\n",
  );
  const after = before.replace("80C", "75C");

  function shownLines(root: HTMLElement): string[][] {
    return [...root.querySelectorAll(".memory-card-diff-line")].map((line) => [
      line.getAttribute("data-kind") ?? "",
      line.textContent ?? "",
    ]);
  }

  it("shows no lines until the user asks to see them", () => {
    const root = draw(cardState({ kind: "changed", before_text: before, after_text: after }));

    expect(shownLines(root)).toEqual([]);
    expect(buttonsOf(root)).toContain("Show changes");
  });

  it("shows the changed lines once opened, with the unchanged runs folded", () => {
    const root = draw(cardState({ kind: "changed", before_text: before, after_text: after }, { isShown: true }));

    expect(shownLines(root)).toEqual([
      ["fold", "2 unchanged lines"],
      ["same", "Likes green tea."],
      ["removed", "Brews it at 80C."],
      ["added", "Brews it at 75C."],
      ["same", "Takes no sugar."],
      ["fold", "1 unchanged line"],
    ]);
    expect(buttonsOf(root)).toContain("Hide changes");
  });

  // Notes are written by agents: a note's markup is its text, never the page's.
  it("shows markup in a note as text", () => {
    const markup = '<img src="x" onerror="window.pwned = true">';
    const root = draw(cardState({ after_text: `# Tea\n${markup}` }, { isShown: true }));

    expect(root.querySelector(".memory-card img")).toBeNull();
    expect(shownLines(root)).toContainEqual(["added", markup]);
  });
});

describe("the live card's actions", () => {
  const CHAT = MEMORY_TEST_CHAT;
  const NOTE_ROUTE = "/api/memory/notes/tea";
  const UNDO_ROUTE = "POST /api/memory-changes/change-1/undo";
  let app: FakeChatApp;
  let root: HTMLElement;

  /** Draw the chat's cards as the transcript does, and the removal question its panel mounts. */
  function draw(): void {
    m.render(root, [
      ...memoryCardsOf(CHAT).map((card) => m("div", { key: card.key }, card.render())),
      m("div", { key: "removal" }, m(MemoryRemoveDialog, { chatId: CHAT })),
    ]);
  }

  /** The chat's changes have been read, and its cards drawn. */
  async function showCards(changes: ChatMemoryChange[]): Promise<void> {
    app.answer(MEMORY_LIST_ROUTE, async () => jsonResponse(memoryListingFixture(changes)));
    memoryChangesOf(CHAT);
    await settleMemoryRequests();
    draw();
  }

  /** Let the requests answer, then draw what they left. */
  async function settle(): Promise<void> {
    await settleMemoryRequests();
    draw();
  }

  function press(label: string): void {
    const button = [...document.querySelectorAll("button")].find((candidate) => candidate.textContent === label);
    if (button === undefined) throw new Error(`no button "${label}" among ${buttonsOf(document.body).join(", ")}`);
    button.click();
    draw();
  }

  function field(name: "summary" | "body"): HTMLInputElement | HTMLTextAreaElement {
    const found = root.querySelector<HTMLInputElement | HTMLTextAreaElement>(`[data-field="${name}"]`);
    if (found === null) throw new Error(`no ${name} field`);
    return found;
  }

  function type(name: "summary" | "body", value: string): void {
    const input = field(name);
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    draw();
  }

  async function openEditor(): Promise<void> {
    app.answer(`GET ${NOTE_ROUTE}`, async () => jsonResponse(memoryNoteFixture()));
    press("Edit");
    await settle();
  }

  function shownText(): string {
    return document.body.textContent ?? "";
  }

  beforeEach(() => {
    resetMemoryChangesForTests();
    app = new FakeChatApp();
    vi.stubGlobal("fetch", app.fetch);
    vi.spyOn(m, "redraw").mockImplementation(() => undefined);
    root = document.createElement("div");
    document.body.append(root);
  });

  afterEach(() => {
    m.render(root, null);
    root.remove();
    vi.unstubAllGlobals();
  });

  it("saves the summary as edited, from the version read on opening, with the note's other fields unchanged", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();
    expect(field("summary").value).toBe("Likes green tea");

    type("summary", "Prefers oolong");
    app.answer(`PUT ${NOTE_ROUTE}`, async () => jsonResponse(memoryNoteFixture({ summary: "Prefers oolong" })));
    press("Save");
    await settle();

    expect(app.sentTo(`PUT ${NOTE_ROUTE}`).map((request) => request.body)).toEqual([
      {
        version: "v1",
        draft: { title: "Tea", summary: "Prefers oolong", kind: "user", body: "Likes green tea.", why: "", how: "" },
      },
    ]);
    expect(root.querySelector('[data-field="summary"]')).toBeNull();
  });

  it("asks for a summary, and sends nothing, when the summary is left blank", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();

    type("summary", "   ");
    press("Save");
    await settle();

    expect(root.querySelector(".memory-card-field-error")?.textContent).toBe("Add a one-line summary.");
    expect(app.sentTo(`PUT ${NOTE_ROUTE}`)).toEqual([]);
  });

  it("keeps what was typed when the memory changed meanwhile, and offers the new version", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();
    type("body", "Likes oolong, brewed short.");
    const newer = memoryNoteFixture({ summary: "Likes tea of any kind", body: "Any tea.", version: "v2" });
    app.answer(`PUT ${NOTE_ROUTE}`, async () =>
      jsonResponse({ detail: "This memory changed since it was opened.", note: newer }, 409),
    );

    press("Save");
    await settle();

    expect(shownText()).toContain("This memory changed while you were editing.");
    expect(field("body").value).toBe("Likes oolong, brewed short.");

    press("Load the new version");
    expect(field("summary").value).toBe("Likes tea of any kind");
    expect(field("body").value).toBe("Any tea.");
    app.answer(`PUT ${NOTE_ROUTE}`, async () => jsonResponse(newer));
    press("Save");
    await settle();
    expect(app.sentTo(`PUT ${NOTE_ROUTE}`).map((request) => (request.body as { version: string }).version)).toEqual([
      "v1",
      "v2",
    ]);
  });

  // What the user typed is kept unless they agree to throw it away, as in the Memory app's editor.
  it("asks before Cancel throws away what was typed, and keeps editing when told to", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();
    type("body", "Likes oolong, brewed short.");

    press("Cancel");
    expect(shownText()).toContain("Discard your changes?");
    expect(field("body").value).toBe("Likes oolong, brewed short.");

    press("Keep editing");
    expect(shownText()).not.toContain("Discard your changes?");
    expect(field("body").value).toBe("Likes oolong, brewed short.");

    press("Cancel");
    press("Discard");
    expect(root.querySelector('[data-field="body"]')).toBeNull();
  });

  it("asks before Cancel throws away an edited summary, even with the text untouched", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();
    type("summary", "Prefers oolong");

    press("Cancel");

    expect(shownText()).toContain("Discard your changes?");
    expect(field("summary").value).toBe("Prefers oolong");
  });

  // Enter must not land on Discard: the question opens on the answer that keeps what was typed.
  it("puts the focus on Keep editing when it asks", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();
    type("body", "Likes oolong, brewed short.");

    press("Cancel");

    expect(document.activeElement?.textContent).toBe("Keep editing");
  });

  it("closes an editor with nothing typed in it at once", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();

    press("Cancel");

    expect(shownText()).not.toContain("Discard your changes?");
    expect(root.querySelector('[data-field="body"]')).toBeNull();
  });

  // A line written straight into the index is given a file of its own while its card is open: the old id still
  // finds the note, and a save from the old version answers with the note it became.
  it("saves to the note a line of the index became, once its new version is loaded", async () => {
    await showCards([memoryChangeFixture({ note_id: "index-1a2b" })]);
    app.answer("GET /api/memory/notes/index-1a2b", async () =>
      jsonResponse(memoryNoteFixture({ id: "index-1a2b", version: "line-v1" })),
    );
    press("Edit");
    await settle();
    const converted = memoryNoteFixture({ id: "likes-green-tea", version: "file-v1" });
    app.answer("PUT /api/memory/notes/index-1a2b", async () =>
      jsonResponse({ detail: "This memory changed since it was opened.", note: converted }, 409),
    );
    press("Save");
    await settle();
    expect(shownText()).toContain("This memory changed while you were editing.");

    press("Load the new version");
    app.answer("PUT /api/memory/notes/likes-green-tea", async () => jsonResponse(converted));
    press("Save");
    await settle();

    expect(app.sentTo("PUT /api/memory/notes/likes-green-tea").map((request) => request.body)).toEqual([
      { version: "file-v1", draft: expect.objectContaining({ summary: "Likes green tea" }) },
    ]);
  });

  it("asks before removing, in the Memory app's words, then removes the note as it is now", async () => {
    await showCards([memoryChangeFixture()]);

    press("Remove");
    const dialog = document.querySelector(".modal-card");
    expect(dialog?.querySelector(".modal-title")?.textContent).toBe("Remove memory");
    expect([...(dialog?.querySelectorAll(".modal-message") ?? [])].map((line) => line.textContent)).toEqual([
      "Remove Tea from memory? This cannot be undone.",
      "Backups and earlier conversations may still contain it.",
    ]);
    expect(dialog?.querySelector(".modal-message strong")?.textContent).toBe("Tea");
    expect(buttonsOf(dialog as HTMLElement)).toEqual(["Cancel", "Remove"]);
    expect(app.sentTo(`DELETE ${NOTE_ROUTE}`)).toEqual([]);

    app.answer(`GET ${NOTE_ROUTE}`, async () => jsonResponse(memoryNoteFixture({ version: "v3" })));
    app.answer(`DELETE ${NOTE_ROUTE}`, async () => new Response(null, { status: 204 }));
    (dialog?.querySelector(".destroy-dialog-btn-destroy") as HTMLButtonElement).click();
    await settle();

    expect(app.sentTo(`DELETE ${NOTE_ROUTE}`).map((request) => request.body)).toEqual([{ version: "v3" }]);
    expect(document.querySelector(".modal-card")).toBeNull();
  });

  // The user must not think a memory is gone when it is still there.
  it("says a memory that changed while it was open was not removed, and removes the new version once loaded", async () => {
    await showCards([memoryChangeFixture()]);
    await openEditor();
    const newer = memoryNoteFixture({ summary: "Likes tea of any kind", version: "v2" });
    app.answer(`DELETE ${NOTE_ROUTE}`, async () =>
      jsonResponse({ detail: "This memory changed since it was opened.", note: newer }, 409),
    );

    press("Remove");
    (document.querySelector(".destroy-dialog-btn-destroy") as HTMLButtonElement).click();
    await settle();

    expect(root.querySelector(".memory-card-error")?.textContent).toBe(REMOVAL_REFUSED_SENTENCE);
    expect(buttonsOf(root)).toContain("Load the new version");

    press("Load the new version");
    app.answer(`DELETE ${NOTE_ROUTE}`, async () => new Response(null, { status: 204 }));
    press("Remove");
    (document.querySelector(".destroy-dialog-btn-destroy") as HTMLButtonElement).click();
    await settle();

    expect(app.sentTo(`DELETE ${NOTE_ROUTE}`).map((request) => request.body)).toEqual([
      { version: "v1" },
      { version: "v2" },
    ]);
  });

  // Only a 409 that carries the note means the memory changed; any other failure is said as such.
  it("says the workspace didn't answer when a removal got no answer, not that the memory changed", async () => {
    await showCards([memoryChangeFixture()]);
    app.answer(`GET ${NOTE_ROUTE}`, async () => jsonResponse(memoryNoteFixture()));
    app.answer(`DELETE ${NOTE_ROUTE}`, async () => {
      throw new TypeError("Failed to fetch");
    });

    press("Remove");
    (document.querySelector(".destroy-dialog-btn-destroy") as HTMLButtonElement).click();
    await settle();

    expect(root.querySelector(".memory-card-error")?.textContent).toBe(CHANGE_NOT_ANSWERED_SENTENCE);
    expect(changingActionsOf(root)).toEqual(["Edit", "Remove"]);
  });

  it("sends nothing when the removal is cancelled", async () => {
    await showCards([memoryChangeFixture()]);

    press("Remove");
    press("Cancel");
    await settle();

    expect(document.querySelector(".modal-card")).toBeNull();
    expect(app.sent.filter((request) => request.path !== `/api/chats/${CHAT}/memory-changes`)).toEqual([]);
  });

  it("says why an undo was refused, and undoes anyway only when asked to", async () => {
    const reason = "Changed again since: tea.md. Undoing now would also lose those later edits.";
    await showCards([memoryChangeFixture({ kind: "changed", can_undo: true, before_text: "# Tea" })]);
    app.answer(UNDO_ROUTE, async () => jsonResponse({ detail: reason }, 409));

    press("Undo");
    await settle();

    expect(shownText()).toContain(reason);
    expect(buttonsOf(root)).toEqual(expect.arrayContaining(["Undo anyway", "Keep it"]));
    expect(buttonsOf(root)).not.toContain("Undo");

    app.answer(UNDO_ROUTE, async () =>
      jsonResponse(memoryChangeFixture({ kind: "changed", undone_at: "2026-12-17T11:00:00Z" })),
    );
    press("Undo anyway");
    await settle();

    expect(app.sentTo(UNDO_ROUTE).map((request) => request.body)).toEqual([{ is_forced: false }, { is_forced: true }]);
    expect(lineOf(root)).toBe("Memory change undone");
  });

  it("leaves the change as it is when the user keeps it after a refused undo", async () => {
    await showCards([memoryChangeFixture({ kind: "changed", can_undo: true, before_text: "# Tea" })]);
    app.answer(UNDO_ROUTE, async () => jsonResponse({ detail: "Changed again since: tea.md." }, 409));
    press("Undo");
    await settle();

    press("Keep it");

    expect(shownText()).not.toContain("Changed again since");
    expect(buttonsOf(root)).toContain("Undo");
    expect(app.sentTo(UNDO_ROUTE)).toHaveLength(1);
  });

  it("says the workspace didn't answer when nothing answered, and keeps the card as it was", async () => {
    await showCards([memoryChangeFixture({ kind: "changed", can_undo: true, before_text: "# Tea" })]);
    app.answer(UNDO_ROUTE, async () => {
      throw new TypeError("Failed to fetch");
    });

    press("Undo");
    await settle();

    expect(root.querySelector(".memory-card-error")?.textContent).toBe(CHANGE_NOT_ANSWERED_SENTENCE);
    expect(lineOf(root)).toBe("Updated memory: Tea");
    expect(changingActionsOf(root)).toEqual(["Edit", "Undo", "Remove"]);
  });

  // A note removed elsewhere: the card turns to "Removed" once the chat's changes are read again.
  it("reads the chat's changes again when the note turns out to be gone", async () => {
    await showCards([memoryChangeFixture()]);
    app.answer(`GET ${NOTE_ROUTE}`, async () => jsonResponse({ detail: "There is no memory called 'tea'." }, 404));
    app.answer(MEMORY_LIST_ROUTE, async () =>
      jsonResponse(memoryListingFixture([memoryChangeFixture({ note_id: null, is_note_present: false })])),
    );

    press("Edit");
    await settle();

    expect(app.sentTo(MEMORY_LIST_ROUTE)).toHaveLength(2);
    expect(lineOf(root)).toBe("Removed from memory: Tea");
  });

  it("opens the note in the Memory app through the shell", async () => {
    const connection = stubShellConnection(false);
    await showCards([memoryChangeFixture()]);

    press("Open in Memory");

    expect(connection.openLink).toHaveBeenCalledExactlyOnceWith(
      `${window.location.protocol}//memory-abc123.${window.location.host}/notes/tea`,
    );
  });
});

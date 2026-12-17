/**
 * The memory changes agents made in each chat the page shows (``GET /api/chats/<chat-id>/memory-changes``), which
 * the chat draws as cards after the agent messages they follow, and each card's own state and requests: editing the
 * note's summary and text and removing it (``/api/memory/notes/<note-id>``), and undoing the change
 * (``POST /api/memory-changes/<change-id>/undo``).
 *
 * The page reads a chat's changes when it first asks for them, and again for every chat it asked about when the chat
 * app pushes ``memory_changes_updated``, which names no chat since one edit can touch cards in several.
 */

import m from "mithril";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { failureSentence, nonEmptyString } from "@imbue/workspace-ui/src/models/failure";
import { HttpError, requestJson } from "@imbue/workspace-ui/src/models/http";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";

/** What a change did: added, changed or deleted a note, or changed the index's other lines. */
export type MemoryChangeKind = "added" | "changed" | "deleted" | "index";

/** One change an agent made to the memory notes, as its card shows it (the chat app's ``ChatMemoryChange``). */
export interface ChatMemoryChange {
  change_id: string;
  kind: MemoryChangeKind;
  /** The note's title; empty once the user removed the note. */
  title: string;
  changed_at: string;
  /** The agent message the card is drawn after. */
  after_event_id: string;
  /** The note to open and edit; null when it is gone, or for a requester who may not open it. */
  note_id: string | null;
  is_note_present: boolean;
  /** Whether Undo (Restore, for a deleted note) is offered: the change did not add a note, and stands. */
  can_undo: boolean;
  undone_at: string | null;
  /** The note's text, or the index lines, before and after the change; null when absent or not shown. */
  before_text: string | null;
  after_text: string | null;
}

/** What the listing route answers: the chat's changes, oldest first. */
export interface ChatMemoryChanges {
  changes: readonly ChatMemoryChange[];
  /** The Memory app's origin label, for opening a note in it; null when it is not registered. */
  memory_app_label: string | null;
  /** The requester changes nothing here: a visitor, or anyone in a preview. */
  is_read_only: boolean;
}

interface ChatMemoryState {
  // The last listing read; null until a read answers.
  listing: ChatMemoryChanges | null;
  // Counts the reads asked for, so an answer that a later read has overtaken is dropped.
  latestRead: number;
}

const stateByChat = new Map<string, ChatMemoryState>();

function listingUrl(chatId: string): string {
  return apiUrl(`/api/chats/${encodeURIComponent(chatId)}/memory-changes`);
}

/** Read the chat's changes. A read that fails is warned about and keeps what was read before, which the next push
 *  reads again. */
async function readChat(chatId: string, state: ChatMemoryState): Promise<void> {
  const read = ++state.latestRead;
  try {
    const listing = await requestJson<ChatMemoryChanges>("GET", listingUrl(chatId));
    if (read !== state.latestRead) return;
    state.listing = listing;
  } catch (error) {
    if (read !== state.latestRead) return;
    console.warn(`Failed to read the memory changes of chat ${chatId}`, error);
    return;
  }
  m.redraw();
}

function stateOf(chatId: string): ChatMemoryState {
  let state = stateByChat.get(chatId);
  if (state === undefined) {
    state = { listing: null, latestRead: 0 };
    stateByChat.set(chatId, state);
    void readChat(chatId, state);
  }
  return state;
}

/** The chat's memory changes, oldest first, as last read; the first ask starts a read. */
export function memoryChangesOf(chatId: string): readonly ChatMemoryChange[] {
  return stateOf(chatId).listing?.changes ?? [];
}

/** Read the changes of every chat the page has asked about again: the chat app said the memory changed. */
export function rereadMemoryChanges(): void {
  for (const [chatId, state] of stateByChat) void readChat(chatId, state);
}

/** Changes when a card of the chat is added, moved to another message or dropped, for a view that caches the rows it
 *  placed the cards in; what a card shows is read when it draws. */
export function getMemoryChangesKey(chatId: string): string {
  return JSON.stringify(memoryChangesOf(chatId).map((known) => [known.change_id, known.after_event_id]));
}

/** One memory as the note routes serve it (``agent_memory``'s ``Note``). */
export interface MemoryNote {
  id: string;
  name: string;
  file_name: string;
  title: string;
  summary: string;
  kind: string;
  body: string;
  why: string;
  how: string;
  links: readonly string[];
  raw: string;
  /** What a save or a removal names, so a note changed elsewhere is not overwritten. */
  version: string;
  is_index_only: boolean;
}

/** Who is looking at the chat's changes, as its last read says: whether they may change them, and where the Memory
 *  app is. Read-only until a read answers. */
export function memoryAccessOf(chatId: string): { isReadOnly: boolean; memoryAppLabel: string | null } {
  const listing = stateByChat.get(chatId)?.listing ?? null;
  return { isReadOnly: listing?.is_read_only ?? true, memoryAppLabel: listing?.memory_app_label ?? null };
}

// The cards' own state.

/** A card's open editor: the note as it was read on opening, and the summary and text as typed. */
export interface MemoryEditor {
  note: MemoryNote;
  summary: string;
  body: string;
  /** Why the summary cannot be saved as it is; null when nothing is wrong with it. */
  fieldError: string | null;
  /** The memory as it is now, when it changed since the editor opened; null otherwise. */
  newVersion: MemoryNote | null;
}

/** What a card holds beyond its change, kept for the page's life: the transcript's rows are unmounted as they scroll
 *  away, and a card mounted again keeps what was typed in it. */
export interface MemoryCardEntry {
  /** The changed lines are shown. */
  isShown: boolean;
  editor: MemoryEditor | null;
  /** Cancel was pressed over typed text, and the card asks whether to throw it away. */
  isDiscardAsked: boolean;
  /** A request of the card's is in flight. */
  isBusy: boolean;
  /** Why the card's last request failed; null when it did not. */
  failure: ShownFailure | null;
  /** Why the last Undo was refused (the note changed since), while the card asks whether to undo anyway. */
  undoConflict: string | null;
}

const HTTP_BAD_REQUEST = 400;
const HTTP_NOT_FOUND = 404;
const HTTP_CONFLICT = 409;
const HTTP_SERVICE_UNAVAILABLE = 503;

export const EMPTY_SUMMARY_ERROR = "Add a one-line summary.";

/** What a card says when a removal was refused because the memory changed since it was read. */
export const REMOVAL_REFUSED_SENTENCE =
  "This memory changed meanwhile, so it wasn't removed. Look it over, then remove it again.";

const entryByChange = new Map<string, MemoryCardEntry>();

// The removal the page is asking the user to confirm.
let removalAsked: { chatId: string; changeId: string } | null = null;

function entryOf(changeId: string): MemoryCardEntry {
  let entry = entryByChange.get(changeId);
  if (entry === undefined) {
    entry = { isShown: false, editor: null, isDiscardAsked: false, isBusy: false, failure: null, undoConflict: null };
    entryByChange.set(changeId, entry);
  }
  return entry;
}

function noteUrl(noteId: string): string {
  return apiUrl(`/api/memory/notes/${encodeURIComponent(noteId)}`);
}

function undoUrl(changeId: string): string {
  return apiUrl(`/api/memory-changes/${encodeURIComponent(changeId)}/undo`);
}

/** The change as the chat's last read has it. */
function knownChange(chatId: string, changeId: string): ChatMemoryChange | null {
  return stateByChat.get(chatId)?.listing?.changes.find((known) => known.change_id === changeId) ?? null;
}

/** Put a change the chat app answered with in place of the one the chat's last read has. */
function replaceKnownChange(chatId: string, changed: ChatMemoryChange): void {
  const state = stateByChat.get(chatId);
  if (state === undefined || state.listing === null) return;
  state.listing = {
    ...state.listing,
    changes: state.listing.changes.map((known) => (known.change_id === changed.change_id ? changed : known)),
  };
}

function editorOf(note: MemoryNote): MemoryEditor {
  return { note, summary: note.summary, body: note.body, fieldError: null, newVersion: null };
}

function statusOf(error: unknown): number | null {
  return error instanceof HttpError ? error.status : null;
}

/** The note a 409 from the note routes answered with: the memory as it is now. */
function currentNoteOf(error: unknown): MemoryNote | null {
  if (statusOf(error) !== HTTP_CONFLICT) return null;
  const note = (error as HttpError).body?.note;
  return typeof note === "object" && note !== null ? (note as MemoryNote) : null;
}

/** A failed request in words: a refusal's own sentence (a 4xx, and the 503 of an index an agent kept writing), where
 *  the memory routes put sentences written for people; else the shared sentence for what failed. */
function failureOf(error: unknown, whatFailed: string): ShownFailure {
  const failure = describeRequestFailure(error);
  const detail = nonEmptyString(failure.body?.detail);
  const status = failure.status ?? 0;
  const isWorded = status === HTTP_SERVICE_UNAVAILABLE || (status >= 400 && status < 500);
  if (failure.cause === "reason" && detail !== null && isWorded) {
    return { message: detail, details: failure.details, isHelpOwed: false };
  }
  // The card's own buttons stay beside the failure, and are how it is tried again.
  return failureSentence(failure, whatFailed, { retry: "button" });
}

/**
 * Run one of a card's requests: busy while it is in flight, and its failure said on the card. ``onRefused`` takes a
 * refusal the action answers in its own way and says whether it did; a note or change that is gone closes the editor
 * and reads the chat's changes again, which turns the card to "Removed".
 */
async function runCardRequest(
  chatId: string,
  changeId: string,
  whatFailed: string,
  request: (entry: MemoryCardEntry) => Promise<void>,
  onRefused: (entry: MemoryCardEntry, error: unknown) => boolean = () => false,
): Promise<void> {
  const entry = entryOf(changeId);
  entry.isBusy = true;
  entry.failure = null;
  m.redraw();
  try {
    await request(entry);
  } catch (error) {
    if (onRefused(entry, error)) {
      // Answered by the action.
    } else if (statusOf(error) === HTTP_NOT_FOUND) {
      entry.editor = null;
      void readChat(chatId, stateOf(chatId));
    } else {
      entry.failure = failureOf(error, whatFailed);
    }
  } finally {
    entry.isBusy = false;
    m.redraw();
  }
}

/** A refusal of a save from the open editor: the memory changed since it was opened (409, with the note as it is
 *  now), or the draft cannot be saved as it is (400, in the sentence the editor shows). */
function takeEditorRefusal(entry: MemoryCardEntry, error: unknown): boolean {
  const editor = entry.editor;
  if (editor === null) return false;
  const current = currentNoteOf(error);
  if (current !== null) {
    editor.newVersion = current;
    return true;
  }
  if (statusOf(error) === HTTP_BAD_REQUEST) {
    editor.fieldError = failureOf(error, "").message;
    return true;
  }
  return false;
}

export function memoryCardEntryOf(changeId: string): Readonly<MemoryCardEntry> {
  return entryOf(changeId);
}

export function toggleMemoryChangeShown(changeId: string): void {
  const entry = entryOf(changeId);
  entry.isShown = !entry.isShown;
}

/** Open the change's note for editing, as it is now. */
export async function openMemoryEditor(chatId: string, changeId: string): Promise<void> {
  const noteId = knownChange(chatId, changeId)?.note_id ?? null;
  if (noteId === null) return;
  await runCardRequest(chatId, changeId, "This memory couldn't be opened", async (entry) => {
    entry.editor = editorOf(await requestJson<MemoryNote>("GET", noteUrl(noteId)));
    entry.isDiscardAsked = false;
  });
}

export function editMemoryDraft(changeId: string, typed: { summary?: string; body?: string }): void {
  const editor = entryOf(changeId).editor;
  if (editor === null) return;
  Object.assign(editor, typed);
}

/** Close the editor at once when nothing was typed in it, else ask first whether to throw away what was typed. */
export function closeMemoryEditor(changeId: string): void {
  const entry = entryOf(changeId);
  const editor = entry.editor;
  if (editor === null) return;
  if (editor.summary === editor.note.summary && editor.body === editor.note.body) entry.editor = null;
  else entry.isDiscardAsked = true;
}

/** Answer the question Cancel asked: throw away what was typed and close the editor, or keep editing. */
export function answerMemoryDiscard(changeId: string, isDiscarded: boolean): void {
  const entry = entryOf(changeId);
  entry.isDiscardAsked = false;
  if (isDiscarded) entry.editor = null;
}

/** Put the memory as it is now in the editor, in place of what was typed. */
export function loadNewMemoryVersion(changeId: string): void {
  const entry = entryOf(changeId);
  const newVersion = entry.editor?.newVersion ?? null;
  if (newVersion === null) return;
  entry.editor = editorOf(newVersion);
  entry.isDiscardAsked = false;
}

/** Save the summary and text as typed, from the version the editor opened, with the note's other fields as they
 *  were; a blank summary is refused here, with nothing sent. */
export async function saveMemoryEdit(chatId: string, changeId: string): Promise<void> {
  const editor = entryOf(changeId).editor;
  if (editor === null) return;
  if (editor.summary.trim() === "") {
    editor.fieldError = EMPTY_SUMMARY_ERROR;
    m.redraw();
    return;
  }
  editor.fieldError = null;
  const { note } = editor;
  const draft = {
    title: note.title,
    summary: editor.summary,
    kind: note.kind,
    body: editor.body,
    why: note.why,
    how: note.how,
  };
  await runCardRequest(
    chatId,
    changeId,
    "This memory couldn't be saved",
    async (entry) => {
      await requestJson<MemoryNote>("PUT", noteUrl(note.id), { version: note.version, draft });
      entry.editor = null;
    },
    takeEditorRefusal,
  );
}

export function askMemoryRemoval(chatId: string, changeId: string): void {
  removalAsked = { chatId, changeId };
  m.redraw();
}

/** The removal the page asks about in the chat, with the title it names; null when it asks none there. */
export function memoryRemovalAskedIn(chatId: string): { changeId: string; title: string } | null {
  if (removalAsked === null || removalAsked.chatId !== chatId) return null;
  const change = knownChange(chatId, removalAsked.changeId);
  return change === null ? null : { changeId: change.change_id, title: change.title };
}

/** Remove the note once the user confirmed it: from the version the open editor read, else from the note as it is
 *  now. A memory that changed meanwhile is offered again rather than removed. */
export async function answerMemoryRemoval(isConfirmed: boolean): Promise<void> {
  const asked = removalAsked;
  removalAsked = null;
  m.redraw();
  if (!isConfirmed || asked === null) return;
  const noteId = knownChange(asked.chatId, asked.changeId)?.note_id ?? null;
  if (noteId === null) return;
  await runCardRequest(
    asked.chatId,
    asked.changeId,
    "This memory couldn't be removed",
    async (entry) => {
      const note = entry.editor?.note ?? (await requestJson<MemoryNote>("GET", noteUrl(noteId)));
      await requestJson<void>("DELETE", noteUrl(note.id), { version: note.version });
      entry.editor = null;
    },
    (entry, error) => {
      // A removal refused because the memory changed says so, open editor or not; the editor offers the new version.
      const current = currentNoteOf(error);
      if (current === null) return false;
      if (entry.editor !== null) entry.editor.newVersion = current;
      entry.failure = { message: REMOVAL_REFUSED_SENTENCE, details: null, isHelpOwed: false };
      return true;
    },
  );
}

/** Undo the change (restore the note, for a deletion); one the note changed since is refused with the reason, until
 *  it is forced. */
export async function undoMemoryChange(chatId: string, changeId: string, isForced: boolean): Promise<void> {
  const isRestore = knownChange(chatId, changeId)?.kind === "deleted";
  const whatFailed = isRestore ? "This memory couldn't be restored" : "This change couldn't be undone";
  await runCardRequest(
    chatId,
    changeId,
    whatFailed,
    async (entry) => {
      const undone = await requestJson<ChatMemoryChange>("POST", undoUrl(changeId), { is_forced: isForced });
      entry.undoConflict = null;
      replaceKnownChange(chatId, undone);
    },
    (entry, error) => {
      if (statusOf(error) !== HTTP_CONFLICT) return false;
      entry.undoConflict = failureOf(error, whatFailed).message;
      return true;
    },
  );
}

/** Drop the question a refused Undo raised, keeping the change as it is. */
export function keepMemoryChange(changeId: string): void {
  entryOf(changeId).undoConflict = null;
}

export function resetMemoryChangesForTests(): void {
  stateByChat.clear();
  entryByChange.clear();
  removalAsked = null;
}

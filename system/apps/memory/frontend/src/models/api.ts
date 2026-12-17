/**
 * The Memory app's API (system/apps/memory/src/memory_app/server.py): the list of memories, one memory (the
 * agent_memory library's note routes), adding one, the recent changes, and undoing one. The shapes are the server's
 * models (``memory_app.data_types`` and ``agent_memory.data_types``).
 */

import { requestJson } from "@imbue/workspace-ui/src/models/http";

/** One memory as the list shows it. */
export interface NoteRow {
  note_id: string;
  title: string;
  summary: string;
  /** One of Claude Code's kinds (``metadata.type``), or whatever kind the file names. */
  kind: string;
  /** When the note's file last changed. */
  updated_at: string;
  /** The chat whose agent added the note; null when no chat is known to have added it. */
  saved_by_chat_id: string | null;
}

export interface MemoryListing {
  notes: NoteRow[];
  /** A preview, which refuses every change. */
  is_read_only: boolean;
}

/** One memory as the editor shows it. */
export interface Note {
  id: string;
  name: string;
  file_name: string;
  title: string;
  summary: string;
  kind: string;
  body: string;
  why: string;
  how: string;
  links: string[];
  /** The note exactly as saved: the file's text, or the index line. */
  raw: string;
  /** What a save or a removal names, so a note changed elsewhere is not overwritten. */
  version: string;
  is_index_only: boolean;
}

/** A memory's content as the editor submits it. */
export interface NoteDraft {
  title: string;
  summary: string;
  kind: string;
  body: string;
  why: string;
  how: string;
}

/** What a save or a removal from an old version answers (409): the note as it is now. */
export interface NoteChangedResponse {
  detail: string;
  note: Note;
}

export type ChangeKind = "added" | "changed" | "deleted" | "index";

/** One file a change touched: its text before and after (null: absent, or its text was removed). */
export interface ChangedFile {
  name: string;
  before: string | null;
  after: string | null;
  is_index_lines: boolean;
}

/** One change an agent made, as the recent changes list it. */
export interface MemoryChangeRow {
  change_id: string;
  changed_at: string;
  kind: ChangeKind;
  /** Empty once the user removed the note. */
  title: string;
  /** The chat whose agent made the change; null when no chat could be tied to it. */
  chat_id: string | null;
  /** The note the change belongs to, while it is there. */
  note_id: string | null;
  /** Whether Undo (or Restore, for a deleted note) is offered. */
  can_undo: boolean;
  undone_at: string | null;
  /** The user removed the note, clearing its text from the change. */
  is_text_removed: boolean;
  files: ChangedFile[];
}

export interface MemoryChangeListing {
  changes: MemoryChangeRow[];
}

const encode = encodeURIComponent;

function notePathOf(noteId: string): string {
  return `/api/memory/notes/${encode(noteId)}`;
}

export function fetchListing(): Promise<MemoryListing> {
  return requestJson("GET", "/api/memory");
}

export function fetchNote(noteId: string): Promise<Note> {
  return requestJson("GET", notePathOf(noteId));
}

export function addNote(draft: NoteDraft): Promise<Note> {
  return requestJson("POST", "/api/memory/notes", draft);
}

/** Save a memory from the version the editor opened; a 409's body is a ``NoteChangedResponse``. */
export function saveNote(noteId: string, version: string, draft: NoteDraft): Promise<Note> {
  return requestJson("PUT", notePathOf(noteId), { version, draft });
}

/** Remove a memory for good, from the version the page showed; a 409's body is a ``NoteChangedResponse``. */
export function removeNote(noteId: string, version: string): Promise<void> {
  return requestJson("DELETE", notePathOf(noteId), { version });
}

export function fetchChanges(): Promise<MemoryChangeListing> {
  return requestJson("GET", "/api/memory/changes");
}

/** Put the note back as it was before the change; ``isForced`` undoes it even though the note changed since. */
export function undoChange(changeId: string, isForced: boolean): Promise<MemoryChangeRow> {
  return requestJson("POST", `/api/memory/changes/${encode(changeId)}/undo`, { is_forced: isForced });
}

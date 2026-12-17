/** The API's records as the tests build them: one of each, patched per test. */

import type { MemoryChangeRow, MemoryListing, Note, NoteRow } from "../models/api";

export function rowOf(patch: Partial<NoteRow> = {}): NoteRow {
  return {
    note_id: "tea",
    title: "Tea",
    summary: "Likes green tea",
    kind: "user",
    updated_at: "2026-03-01T09:30:00+00:00",
    saved_by_chat_id: null,
    ...patch,
  };
}

export function listingOf(notes: NoteRow[], patch: Partial<MemoryListing> = {}): MemoryListing {
  return { notes, is_read_only: false, ...patch };
}

export function noteOf(patch: Partial<Note> = {}): Note {
  return {
    id: "tea",
    name: "tea",
    file_name: "tea.md",
    title: "Tea",
    summary: "Likes green tea",
    kind: "user",
    body: "The user likes green tea.",
    why: "",
    how: "",
    links: [],
    raw: "---\nname: tea\ndescription: Likes green tea\nmetadata:\n  type: user\n---\n\nThe user likes green tea.",
    version: "v1",
    is_index_only: false,
    ...patch,
  };
}

export function changeOf(patch: Partial<MemoryChangeRow> = {}): MemoryChangeRow {
  return {
    change_id: "20260301T093000-a1",
    changed_at: "2026-03-01T09:30:00+00:00",
    kind: "changed",
    title: "Tea",
    chat_id: "agent-1",
    note_id: "tea",
    can_undo: true,
    undone_at: null,
    is_text_removed: false,
    files: [
      { name: "tea.md", before: "The user likes tea.", after: "The user likes green tea.", is_index_lines: false },
    ],
    ...patch,
  };
}

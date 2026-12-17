/**
 * The list's search and type filter, and the words each type is shown with. The types are Claude Code's own
 * (``metadata.type``); a note may name a type of its own, which the list shows as it is and files under Other.
 */

import { matchesQuery } from "@imbue/workspace-ui/src/search";

import type { NoteRow } from "./api";

/** The types the app names, in the order the filter offers them, with their words. */
export const KNOWN_KINDS: readonly { kind: string; label: string }[] = [
  { kind: "user", label: "You" },
  { kind: "feedback", label: "Feedback" },
  { kind: "project", label: "Projects" },
  { kind: "reference", label: "References" },
];

/** The filter's value for every type the app does not name. */
export const OTHER_KIND = "other";

function isKnownKind(kind: string): boolean {
  return KNOWN_KINDS.some((known) => known.kind === kind);
}

/** A type's words: the app's for a type it names, the type itself for any other. */
export function kindLabel(kind: string): string {
  return KNOWN_KINDS.find((known) => known.kind === kind)?.label ?? kind;
}

/** The notes whose title or summary holds every word of ``query`` (any case), of type ``kind`` (``OTHER_KIND``:
 *  any type the app does not name; null: every type), in the order given. */
export function matchingNotes(notes: readonly NoteRow[], query: string, kind: string | null): NoteRow[] {
  return notes.filter((note) => {
    if (kind === OTHER_KIND ? isKnownKind(note.kind) : kind !== null && note.kind !== kind) return false;
    return matchesQuery(query, note.title, note.summary);
  });
}

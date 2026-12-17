/**
 * The list: every memory as a row that opens it, with a search, a type filter, "Add memory" and the way to the
 * recent changes. The search and the filter are the app's (``AppModel``), so a re-read keeps them.
 */

import m from "mithril";

import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { Button, buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";
import { emptyState, listRowClass, PAGE_COLUMN_CLASS, pageHeader } from "@imbue/workspace-ui/src/components/page";
import { SegmentedControl, type Segment } from "@imbue/workspace-ui/src/components/segmentedControl";

import type { MemoryListing, NoteRow } from "../models/api";
import { KNOWN_KINDS, kindLabel, matchingNotes, OTHER_KIND } from "../models/filter";
import { APP_TITLE, CHANGES_PATH, notePathOf } from "../models/routing";
import { whenText } from "../models/when";

export interface ListPageAttrs {
  listing: MemoryListing;
  query: string;
  /** The type the list is narrowed to (``OTHER_KIND``: the types the app does not name); null for every type. */
  kind: string | null;
  onQuery: (query: string) => void;
  onKind: (kind: string | null) => void;
  /** Empty the search and the filter. */
  onClearSearch: () => void;
  onAdd: () => void;
}

/** The filter's segment for every type, as the control's value: it takes strings only. */
const ALL_KINDS = "all";

const KIND_SEGMENTS: readonly Segment<string>[] = [
  { value: ALL_KINDS, label: "All" },
  ...KNOWN_KINDS.map(({ kind, label }) => ({ value: kind, label })),
  { value: OTHER_KIND, label: "Other" },
];

const KindFilter = SegmentedControl<string>();

function row(note: NoteRow): m.Vnode {
  return m(
    "a",
    {
      key: note.note_id,
      href: notePathOf(note.note_id),
      class: `memory-row grid gap-x-4 gap-y-1 px-3 py-3 ${listRowClass()} sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start`,
      "data-note": note.note_id,
    },
    [
      m("div", { class: "min-w-0" }, [
        m("div", { class: "type-title text-content" }, note.title),
        m("div", { class: "type-caption text-content-subtle" }, note.summary),
      ]),
      m("div", { class: "flex items-center gap-3 type-caption text-content-subtlest sm:justify-end" }, [
        m("span", { class: badgeClass("neutral") }, kindLabel(note.kind)),
        m("span", { class: "whitespace-nowrap" }, whenText(note.updated_at)),
      ]),
    ],
  );
}

function body(attrs: ListPageAttrs): m.Children {
  const { listing, query, kind, onClearSearch, onAdd } = attrs;
  if (listing.notes.length === 0) {
    return m(
      "div",
      { "data-empty": "" },
      emptyState(
        "py-10",
        "No memories yet.",
        "When an agent saves something to remember about you, your work or how you like things done, it shows up " +
          "here.",
        listing.is_read_only ? null : { label: "Add memory", onclick: onAdd },
      ),
    );
  }
  const shown = matchingNotes(listing.notes, query, kind);
  if (shown.length === 0) {
    return m(
      "div",
      { "data-no-match": "" },
      emptyState("py-10", "No memories match.", "", { label: "Clear search", onclick: onClearSearch }),
    );
  }
  return m("div", { class: "flex flex-col gap-0.5" }, shown.map(row));
}

export const ListPage: m.Component<ListPageAttrs> = {
  view({ attrs }) {
    const { listing, query, kind, onQuery, onKind, onAdd } = attrs;
    return m("div", { class: `${PAGE_COLUMN_CLASS} gap-6` }, [
      m("div", { class: "flex flex-wrap items-start justify-between gap-4" }, [
        pageHeader(APP_TITLE, "What the agents remember about you, across every chat."),
        m("div", { class: "flex gap-2" }, [
          m("a", { href: CHANGES_PATH, class: buttonClass("secondary"), "data-changes-link": "" }, "Recent changes"),
          listing.is_read_only
            ? null
            : m(Button, { variant: "primary", onclick: onAdd, "data-add": "" }, "Add memory"),
        ]),
      ]),
      listing.notes.length === 0
        ? null
        : m("div", { class: "flex flex-wrap items-center gap-3" }, [
            m("input", {
              class: inputClass({ extra: "max-w-[360px]" }),
              type: "search",
              value: query,
              placeholder: "Search memories",
              "aria-label": "Search memories",
              "data-search": "",
              oninput: (event: Event) => onQuery((event.target as HTMLInputElement).value),
            }),
            m(KindFilter, {
              label: "Type",
              segments: KIND_SEGMENTS,
              value: kind ?? ALL_KINDS,
              onSelect: (value: string) => onKind(value === ALL_KINDS ? null : value),
            }),
          ]),
      body(attrs),
    ]);
  },
};

/**
 * A memory: its title, type, summary and text, when it last changed, the chat that saved it when that is known, the
 * saved file rendered as it is, and Edit and Remove. Edit puts the form in place of the text. A memory that is gone says so.
 */

import m from "mithril";

import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { breadcrumb } from "@imbue/workspace-ui/src/components/breadcrumb";
import { DISCLOSURE_TRIGGER_CLASS, disclosureChevron } from "@imbue/workspace-ui/src/components/disclosure";
import {
  emptyState,
  LINK_CLASS,
  PAGE_COLUMN_CLASS,
  SECTION_HEADING_CLASS,
} from "@imbue/workspace-ui/src/components/page";

import type { Note, NoteDraft, NoteRow } from "../models/api";
import { kindLabel } from "../models/filter";
import { chatUrlOf } from "../models/routing";
import { renderSavedFile } from "../models/savedFile";
import { whenText } from "../models/when";
import { NoteForm, type NoteFormState } from "./NoteForm";

export interface NotePageAttrs {
  note: Note;
  /** The memory's row in the list (when it changed, the chat that saved it); null when the list has none. */
  row: NoteRow | null;
  isReadOnly: boolean;
  /** The open editor; null while the memory is only shown. */
  form: NoteFormState | null;
  isBusy: boolean;
  onEdit: () => void;
  onRemove: () => void;
  /** The way back was pressed: the app asks first when the editor holds unsaved text. */
  onLeave: (event: MouseEvent) => void;
  onFormChange: (draft: NoteDraft) => void;
  onSave: () => void;
  onCancelEdit: () => void;
  onLoadNewVersion: () => void;
}

function wayBack(onLeave: ((event: MouseEvent) => void) | undefined): m.Vnode {
  return breadcrumb([{ label: "All memories", href: "/", onclick: onLeave, attrs: { "data-back": "" } }], {
    trail: true,
    extra: "-ml-1.5",
  });
}

function textSection(heading: string, text: string, marker: string): m.Vnode | null {
  if (text.trim() === "") return null;
  return m("section", { class: "flex flex-col gap-1", [marker]: "" }, [
    m("h2", { class: SECTION_HEADING_CLASS }, heading),
    m("p", { class: "type-body whitespace-pre-wrap text-content" }, text),
  ]);
}

function facts(row: NoteRow | null): m.Vnode | null {
  if (row === null) return null;
  return m("dl", { class: "grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 type-caption" }, [
    m("dt", { class: "text-content-subtlest" }, "Last changed"),
    m("dd", { class: "text-content" }, whenText(row.updated_at)),
    row.saved_by_chat_id === null ? null : m("dt", { class: "text-content-subtlest" }, "Saved by"),
    row.saved_by_chat_id === null
      ? null
      : m(
          "dd",
          m("a", { href: chatUrlOf(row.saved_by_chat_id), class: LINK_CLASS, "data-saved-by": "" }, "Open its chat"),
        ),
  ]);
}

/** The file as it is on disk, in its native format: its front matter's fields as written, then its markdown
 *  rendered (sanitized: nothing in it runs or loads). */
function savedFile(note: Note): m.Vnode {
  const { frontMatter, bodyHtml } = renderSavedFile(note.raw);
  return m("details", { "data-raw": "" }, [
    m("summary", { class: `${DISCLOSURE_TRIGGER_CLASS} h-control-sm list-none px-1 type-caption` }, [
      disclosureChevron("auto"),
      "Show the saved file",
    ]),
    m("div", { class: "mt-1 flex flex-col gap-3 rounded-md border border-border-subtle p-3" }, [
      frontMatter === null
        ? null
        : m(
            "pre",
            {
              class: "rounded-md bg-surface-sunken p-3 type-caption type-literal whitespace-pre-wrap text-content",
              "data-front-matter": "",
            },
            frontMatter,
          ),
      m("div", { class: "markdown-content" }, m.trust(bodyHtml)),
    ]),
  ]);
}

export const NotePage: m.Component<NotePageAttrs> = {
  view({ attrs }) {
    const { note, row, isReadOnly, form, isBusy, onEdit, onRemove, onLeave } = attrs;
    return m("div", { class: `${PAGE_COLUMN_CLASS} gap-5` }, [
      wayBack(onLeave),
      m("header", { class: "flex flex-col gap-2" }, [
        m("div", { class: "flex flex-wrap items-center gap-3" }, [
          m("h1", { class: "type-display text-content" }, note.title),
          m("span", { class: badgeClass("neutral") }, kindLabel(note.kind)),
        ]),
        m("p", { class: "type-body text-content-subtle" }, note.summary),
      ]),
      form !== null
        ? m(NoteForm, {
            form,
            isSaving: isBusy,
            buttons: { submitLabel: "Save", onCancel: attrs.onCancelEdit },
            onChange: attrs.onFormChange,
            onSave: attrs.onSave,
            onLoadNewVersion: attrs.onLoadNewVersion,
          })
        : [
            facts(row),
            isReadOnly
              ? null
              : m("div", { class: "flex flex-wrap gap-2", "data-controls": "" }, [
                  m(Button, { disabled: isBusy, onclick: onEdit, "data-edit": "" }, "Edit"),
                  m(
                    Button,
                    { variant: "ghost-destructive", disabled: isBusy, onclick: onRemove, "data-remove": "" },
                    "Remove",
                  ),
                ]),
            textSection("What to remember", note.body, "data-body"),
            textSection("Why", note.why, "data-why"),
            textSection("How to apply it", note.how, "data-how"),
            savedFile(note),
          ],
    ]);
  },
};

/** A memory's page whose memory is gone (removed, or never there). */
export const MissingNote: m.Component = {
  view() {
    return m("div", { class: `${PAGE_COLUMN_CLASS} gap-5`, "data-missing": "" }, [
      wayBack(undefined),
      emptyState("py-10", "This memory is no longer here.", "It may have been removed, here or from a chat."),
    ]);
  },
};

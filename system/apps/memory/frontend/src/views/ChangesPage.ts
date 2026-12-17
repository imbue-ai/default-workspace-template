/**
 * The recent changes: every change an agent made to the memories, newest first, those no chat could be tied to
 * included, each in the words of the chat's memory card, with the chat that made it, Undo (Restore for a deleted
 * memory), and the files as they were before and after. A change to a memory the user removed keeps no text.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { breadcrumb } from "@imbue/workspace-ui/src/components/breadcrumb";
import { DISCLOSURE_TRIGGER_CLASS, disclosureChevron } from "@imbue/workspace-ui/src/components/disclosure";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { emptyState, LINK_CLASS, PAGE_COLUMN_CLASS, pageHeader } from "@imbue/workspace-ui/src/components/page";

import type { ChangedFile, MemoryChangeListing, MemoryChangeRow } from "../models/api";
import { chatUrlOf, notePathOf } from "../models/routing";
import { whenText } from "../models/when";

/** An undo the server refused because the memory changed since, with its reason. */
export interface UndoConflict {
  changeId: string;
  reason: string;
}

export interface ChangesPageAttrs {
  listing: MemoryChangeListing;
  isReadOnly: boolean;
  isBusy: boolean;
  conflict: UndoConflict | null;
  onUndo: (change: MemoryChangeRow, isForced: boolean) => void;
  /** Leave a refused undo as it is. */
  onKeep: () => void;
}

const LINE_START: Record<MemoryChangeRow["kind"], string> = {
  added: "Saved to memory: ",
  changed: "Updated memory: ",
  deleted: "Deleted memory: ",
  index: "",
};

/** What the change did, as the chat's card says it; the title links the memory while it is there. */
function line(change: MemoryChangeRow): m.Children {
  if (change.is_text_removed) return "Removed from memory";
  if (change.kind === "index") return "Updated the memory index";
  const title =
    change.note_id === null
      ? change.title
      : m("a", { href: notePathOf(change.note_id), class: LINK_CLASS }, change.title);
  return [LINE_START[change.kind], title];
}

function side(label: string, text: string | null): m.Vnode {
  return m("div", { class: "flex min-w-0 flex-col gap-1" }, [
    m("span", { class: "type-caption text-content-subtlest" }, label),
    text === null
      ? m("span", { class: "type-caption text-content-subtle" }, "Not there")
      : m(
          "pre",
          { class: "rounded-md bg-surface-sunken p-3 type-caption type-literal whitespace-pre-wrap text-content" },
          text,
        ),
  ]);
}

function changedFile(file: ChangedFile): m.Vnode {
  return m("div", { class: "flex flex-col gap-2" }, [
    m(
      "div",
      { class: "type-caption type-literal text-content-subtle" },
      file.is_index_lines ? "MEMORY.md" : file.name,
    ),
    m("div", { class: "grid gap-3 sm:grid-cols-2" }, [side("Before", file.before), side("After", file.after)]),
  ]);
}

function changedFiles(change: MemoryChangeRow): m.Vnode | null {
  if (change.is_text_removed || change.files.length === 0) return null;
  return m("details", [
    m("summary", { class: `${DISCLOSURE_TRIGGER_CLASS} h-control-sm list-none px-1 type-caption` }, [
      disclosureChevron("auto"),
      "Show the change",
    ]),
    m("div", { class: "mt-2 flex flex-col gap-3" }, change.files.map(changedFile)),
  ]);
}

function changeRow(change: MemoryChangeRow, attrs: ChangesPageAttrs): m.Vnode {
  const { isReadOnly, isBusy, conflict, onUndo, onKeep } = attrs;
  const isRefused = conflict !== null && conflict.changeId === change.change_id;
  const canUndo = change.can_undo && !isReadOnly && !change.is_text_removed;
  return m(
    "div",
    {
      // Keyed, so a change arriving above an open "Show the change" leaves it open on its own row.
      key: change.change_id,
      class: "change-row flex flex-col gap-2 border-b border-border-subtle px-3 py-3",
      "data-change": change.change_id,
    },
    [
      m("div", { class: "flex items-start justify-between gap-4" }, [
        m("div", { class: "flex min-w-0 flex-col gap-0.5" }, [
          m("p", { class: "type-body text-content", "data-line": "" }, line(change)),
          m("p", { class: "flex flex-wrap gap-x-3 type-caption text-content-subtle" }, [
            m("span", whenText(change.changed_at)),
            change.chat_id === null
              ? m("span", "Not tied to a chat")
              : m("a", { href: chatUrlOf(change.chat_id), class: LINK_CLASS, "data-chat": "" }, "Open its chat"),
            change.undone_at === null
              ? null
              : m("span", `Undone ${whenText(change.undone_at, new Date(), undefined, true)}`),
          ]),
        ]),
        canUndo && !isRefused
          ? m(
              "div",
              m(
                Button,
                { sm: true, disabled: isBusy, onclick: () => onUndo(change, false), "data-undo": "" },
                change.kind === "deleted" ? "Restore" : "Undo",
              ),
            )
          : null,
      ]),
      isRefused
        ? m("div", { class: bannerClass("undo-conflict", "warning", { block: true }), "data-undo-conflict": "" }, [
            m("p", conflict.reason),
            m("div", { class: "mt-2 flex gap-2" }, [
              m(Button, { sm: true, disabled: isBusy, onclick: () => onUndo(change, true) }, "Undo anyway"),
              m(Button, { sm: true, variant: "ghost", onclick: onKeep }, "Keep it"),
            ]),
          ])
        : null,
      changedFiles(change),
    ],
  );
}

export const ChangesPage: m.Component<ChangesPageAttrs> = {
  view({ attrs }) {
    const { changes } = attrs.listing;
    return m("div", { class: `${PAGE_COLUMN_CLASS} gap-5` }, [
      breadcrumb([{ label: "All memories", href: "/" }], { trail: true, extra: "-ml-1.5" }),
      pageHeader("Recent changes", "Every change an agent made to your memories, newest first."),
      changes.length === 0
        ? m(
            "div",
            { "data-empty": "" },
            emptyState(
              "py-10",
              "No changes yet.",
              "When an agent saves, changes or deletes a memory, it shows up here.",
            ),
          )
        : m(
            "div",
            { class: "flex flex-col" },
            changes.map((change) => changeRow(change, attrs)),
          ),
    ]);
  },
};

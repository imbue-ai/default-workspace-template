/**
 * The memory card: a memory an agent saved, changed or deleted in this chat, drawn after the agent message it
 * followed, from which the user edits the memory's summary and text, undoes the change or removes the memory.
 *
 * Same seam as the secret card: `MemoryCard` is the live component, which reads the change and the card's state from
 * the page-wide store (models/MemoryChanges.ts) and hands it its actions, and `renderMemoryCard` is the pure renderer
 * the tests drive directly. The state lives in the store, never in the component: the transcript's rows are
 * unmounted as they scroll away, and a card mounted again keeps what was typed in it.
 */

import m from "mithril";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { DestroyConfirmDialog } from "@imbue/workspace-ui/src/DestroyConfirmDialog";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { FailureRemedies } from "@imbue/workspace-ui/src/components/FailureButtons";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { FIELD_ERROR_CLASS, inputClass } from "@imbue/workspace-ui/src/components/Input";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { deriveAppOrigin } from "@imbue/workspace-ui/src/origin";
import { FIELD_PART } from "@imbue/workspace-ui/src/themes/parts";
import {
  type ChatMemoryChange,
  type MemoryEditor,
  answerMemoryDiscard,
  answerMemoryRemoval,
  askMemoryRemoval,
  closeMemoryEditor,
  editMemoryDraft,
  keepMemoryChange,
  loadNewMemoryVersion,
  memoryAccessOf,
  memoryCardEntryOf,
  memoryChangesOf,
  memoryRemovalAskedIn,
  openMemoryEditor,
  saveMemoryEdit,
  toggleMemoryChangeShown,
  undoMemoryChange,
} from "../models/MemoryChanges";
import { getShellConnection } from "../shellConnection";
import type { AnchoredCard } from "./anchored-cards";
import { type DiffLineKind, lineDiff } from "./line-diff";

/** Everything the card draws: its change, who is looking, and the card's own state (``MemoryCardEntry``). */
export interface MemoryCardState {
  change: ChatMemoryChange;
  /** The user changes nothing here: a visitor, or anyone in a preview. */
  isReadOnly: boolean;
  /** The Memory app is registered, so a note that is there can be opened in it. */
  isMemoryAppKnown: boolean;
  isShown: boolean;
  editor: MemoryEditor | null;
  isDiscardAsked: boolean;
  isBusy: boolean;
  failure: ShownFailure | null;
  undoConflict: string | null;
}

export interface MemoryCardHandlers {
  onToggleShown: () => void;
  onOpenInMemory: () => void;
  onEdit: () => void;
  onSummaryInput: (summary: string) => void;
  onBodyInput: (body: string) => void;
  onSave: () => void;
  onCancelEdit: () => void;
  onDiscardAnswer: (isDiscarded: boolean) => void;
  onLoadNewVersion: () => void;
  onRemove: () => void;
  onUndo: () => void;
  onUndoAnyway: () => void;
  onKeep: () => void;
}

const CARD_CLASS = cardClass({ extra: "memory-card max-w-[560px] px-3.5 py-3" });

/** How the card stands: what its line says, with which icon, and whether the note can still be changed from it. */
interface CardStanding {
  words: string;
  /** The title after the words; null for a line that names none. */
  title: string | null;
  iconName: "check" | "edit" | "trash" | "list" | "refresh" | "close";
  /** The change stands and its note was not removed since: the user may act on it, as its kind allows. */
  isLive: boolean;
}

function standingOf(change: ChatMemoryChange): CardStanding {
  // The user's removal cleared the title of every record of the note.
  if (change.title === "" && !change.is_note_present) {
    return { words: "Removed from memory", title: null, iconName: "close", isLive: false };
  }
  if (change.undone_at !== null) {
    return { words: "Memory change undone", title: null, iconName: "refresh", isLive: false };
  }
  switch (change.kind) {
    case "added":
    case "changed":
      if (!change.is_note_present) {
        return { words: "Removed from memory: ", title: change.title, iconName: "close", isLive: false };
      }
      return change.kind === "added"
        ? { words: "Saved to memory: ", title: change.title, iconName: "check", isLive: true }
        : { words: "Updated memory: ", title: change.title, iconName: "edit", isLive: true };
    case "deleted":
      return { words: "Deleted memory: ", title: change.title, iconName: "trash", isLive: true };
    case "index":
      return { words: "Updated the memory index", title: null, iconName: "list", isLive: true };
  }
}

function hasText(change: ChatMemoryChange): boolean {
  return change.before_text !== null || change.after_text !== null;
}

function renderLine(standing: CardStanding): m.Vnode {
  return m("div", { class: "memory-card-head flex items-center gap-1.5 text-content" }, [
    m.trust(icon(standing.iconName, { size: 16, className: "memory-card-icon shrink-0 text-content-subtle" })),
    m("span", { class: "memory-card-line min-w-0 type-body" }, [
      standing.words,
      standing.title === null ? null : m("span", { class: "memory-card-title font-bold" }, standing.title),
    ]),
  ]);
}

/** The buttons under the line: show the changed lines and open the note, then what changes the memory, which a
 *  card offers only while the change stands and the user may change it. */
function renderActions(state: MemoryCardState, standing: CardStanding, handlers: MemoryCardHandlers): m.Vnode | null {
  const { change } = state;
  const canChange = standing.isLive && !state.isReadOnly;
  const isNote = change.kind === "added" || change.kind === "changed";
  const buttons = [
    hasText(change)
      ? m(
          Button,
          { variant: "ghost", sm: true, extra: "memory-card-toggle", onclick: () => handlers.onToggleShown() },
          state.isShown ? "Hide changes" : "Show changes",
        )
      : null,
    state.isMemoryAppKnown && change.note_id !== null
      ? m(
          Button,
          { variant: "ghost", sm: true, extra: "memory-card-open", onclick: () => handlers.onOpenInMemory() },
          "Open in Memory",
        )
      : null,
    canChange && isNote && state.editor === null
      ? m(
          Button,
          { variant: "ghost", sm: true, extra: "memory-card-edit", disabled: state.isBusy, onclick: handlers.onEdit },
          "Edit",
        )
      : null,
    canChange && change.can_undo && state.undoConflict === null
      ? m(
          Button,
          { variant: "ghost", sm: true, extra: "memory-card-undo", disabled: state.isBusy, onclick: handlers.onUndo },
          change.kind === "deleted" ? "Restore" : "Undo",
        )
      : null,
    canChange && isNote
      ? m(
          Button,
          {
            variant: "ghost-destructive",
            sm: true,
            extra: "memory-card-remove",
            disabled: state.isBusy,
            onclick: handlers.onRemove,
          },
          "Remove",
        )
      : null,
  ].filter((button) => button !== null);
  return buttons.length === 0
    ? null
    : m("div", { class: "memory-card-actions mt-2 flex flex-wrap items-center gap-1" }, buttons);
}

const NO_BREAK_SPACE = String.fromCharCode(0xa0);

// Colour carries what changed (no "+"/"-" marks): new lines on the success surface, gone ones on the danger surface
// and struck through.
const DIFF_LINE_CLASS: Record<DiffLineKind, string> = {
  same: "text-content-subtle",
  removed: "bg-surface-danger text-content-on-danger line-through",
  added: "bg-surface-success text-content-on-success",
  fold: "text-content-subtlest italic",
};

function renderChangedLines(change: ChatMemoryChange): m.Vnode {
  return m(
    "div",
    {
      class:
        "memory-card-diff mt-2 flex flex-col rounded-md bg-surface-sunken p-2 type-literal whitespace-pre-wrap " +
        "wrap-anywhere",
    },
    lineDiff(change.before_text, change.after_text).map(([kind, text]) =>
      m(
        "div",
        { class: `memory-card-diff-line rounded-sm px-1 ${DIFF_LINE_CLASS[kind]}`, "data-kind": kind },
        // A blank line keeps its height.
        text === "" ? NO_BREAK_SPACE : text,
      ),
    ),
  );
}

function labelled(label: string, control: m.Vnode): m.Vnode {
  return m("label", { class: "flex flex-col gap-1" }, [
    m("span", { class: "type-label text-content" }, label),
    control,
  ]);
}

/** The editor of the note's summary and text, with the memory as it is now on offer when it changed meanwhile. */
function renderEditor(editor: MemoryEditor, state: MemoryCardState, handlers: MemoryCardHandlers): m.Vnode {
  return m(
    "form",
    {
      class: "memory-card-editor mt-2.5 flex flex-col gap-2",
      onsubmit: (event: Event) => {
        event.preventDefault();
        handlers.onSave();
      },
    },
    [
      editor.newVersion === null
        ? null
        : m("div", { class: bannerClass("memory-card-conflict", "warning", { block: true }) }, [
            m("p", "This memory changed while you were editing. What you typed is still here."),
            m(
              Button,
              { sm: true, extra: "mt-2", disabled: state.isBusy, onclick: handlers.onLoadNewVersion },
              "Load the new version",
            ),
          ]),
      m("div", { class: "flex flex-col" }, [
        labelled(
          "Summary",
          m("input", {
            class: inputClass(),
            ...FIELD_PART,
            type: "text",
            value: editor.summary,
            "data-field": "summary",
            disabled: state.isBusy,
            oninput: (event: Event) => handlers.onSummaryInput((event.target as HTMLInputElement).value),
          }),
        ),
        editor.fieldError === null
          ? null
          : m("p", { class: `memory-card-field-error ${FIELD_ERROR_CLASS}` }, editor.fieldError),
      ]),
      labelled(
        "What to remember",
        m("textarea", {
          class: inputClass({ multiline: true }),
          ...FIELD_PART,
          rows: 4,
          value: editor.body,
          "data-field": "body",
          disabled: state.isBusy,
          oninput: (event: Event) => handlers.onBodyInput((event.target as HTMLTextAreaElement).value),
        }),
      ),
      state.isDiscardAsked
        ? renderDiscardQuestion(handlers)
        : m("div", { class: "flex items-center gap-2" }, [
            m(Button, { variant: "primary", sm: true, type: "submit", disabled: state.isBusy }, "Save"),
            m(Button, { sm: true, disabled: state.isBusy, onclick: handlers.onCancelEdit }, "Cancel"),
          ]),
    ],
  );
}

/** Asked before Cancel throws away what was typed, in the Memory app editor's words; keeping on editing leads. */
function renderDiscardQuestion(handlers: MemoryCardHandlers): m.Vnode {
  return m("div", { class: bannerClass("memory-card-discard", "warning", { block: true }) }, [
    m("p", [m("strong", "Discard your changes?"), " What you typed in this memory has not been saved."]),
    m("div", { class: "mt-2 flex items-center gap-2" }, [
      m(
        Button,
        {
          sm: true,
          oncreate: (buttonVnode) => (buttonVnode.dom as HTMLButtonElement).focus(),
          onclick: () => handlers.onDiscardAnswer(false),
        },
        "Keep editing",
      ),
      m(Button, { variant: "destructive", sm: true, onclick: () => handlers.onDiscardAnswer(true) }, "Discard"),
    ]),
  ]);
}

/** The ask after a refused Undo: why it was refused, then undoing anyway (which also throws away the later edits, so
 *  it reads as destructive) or keeping the change. */
function renderUndoConflict(reason: string, state: MemoryCardState, handlers: MemoryCardHandlers): m.Vnode {
  return m("div", { class: "memory-card-undo-conflict mt-2 flex flex-col gap-2" }, [
    m("p", { class: "type-caption text-content-subtle" }, reason),
    m("div", { class: "flex flex-wrap items-center gap-2" }, [
      m(
        Button,
        { variant: "destructive", sm: true, disabled: state.isBusy, onclick: handlers.onUndoAnyway },
        state.change.kind === "deleted" ? "Restore anyway" : "Undo anyway",
      ),
      m(Button, { sm: true, disabled: state.isBusy, onclick: handlers.onKeep }, "Keep it"),
    ]),
  ]);
}

function renderFailure(failure: ShownFailure): m.Vnode {
  return m("div", { class: "mt-2 flex flex-col gap-1" }, [
    m("div", { class: `memory-card-error ${FIELD_ERROR_CLASS}` }, failure.message),
    m("div", { class: "type-caption text-content-subtle" }, m(SeeDetails, { details: failure.details })),
    m(FailureRemedies, { connection: getShellConnection(), failure, sm: true, variant: "secondary" }),
  ]);
}

/** The card, from its state: its line, its buttons, then the editor, the question a refused Undo raised, what went
 *  wrong, and (when shown) the changed lines. */
export function renderMemoryCard(state: MemoryCardState, handlers: MemoryCardHandlers): m.Vnode {
  const standing = standingOf(state.change);
  const canChange = standing.isLive && !state.isReadOnly;
  return m("div", { class: CARD_CLASS }, [
    renderLine(standing),
    renderActions(state, standing, handlers),
    canChange && state.editor !== null ? renderEditor(state.editor, state, handlers) : null,
    canChange && state.undoConflict !== null ? renderUndoConflict(state.undoConflict, state, handlers) : null,
    // A card with nothing left to try again drops what went wrong.
    canChange && state.failure !== null ? renderFailure(state.failure) : null,
    state.isShown && hasText(state.change) ? renderChangedLines(state.change) : null,
  ]);
}

/** Ask the shell to open ``url``, as the window of the app it belongs to. */
function openLink(url: string): void {
  const connection = getShellConnection();
  if (connection !== null) connection.openLink(url);
  else window.open(url, "_blank", "noopener");
}

/** The live card for one change: the change as the chat's last read has it, and the card's state from the store. */
export function MemoryCard(): m.Component<{ chatId: string; change: ChatMemoryChange }> {
  return {
    view(vnode) {
      const { chatId } = vnode.attrs;
      const changeId = vnode.attrs.change.change_id;
      const change = memoryChangesOf(chatId).find((known) => known.change_id === changeId) ?? vnode.attrs.change;
      const { isReadOnly, memoryAppLabel } = memoryAccessOf(chatId);
      const handlers: MemoryCardHandlers = {
        onToggleShown: () => toggleMemoryChangeShown(changeId),
        onOpenInMemory: () => {
          if (memoryAppLabel === null || change.note_id === null) return;
          openLink(`${deriveAppOrigin(memoryAppLabel)}notes/${encodeURIComponent(change.note_id)}`);
        },
        onEdit: () => void openMemoryEditor(chatId, changeId),
        onSummaryInput: (summary) => editMemoryDraft(changeId, { summary }),
        onBodyInput: (body) => editMemoryDraft(changeId, { body }),
        onSave: () => void saveMemoryEdit(chatId, changeId),
        onCancelEdit: () => closeMemoryEditor(changeId),
        onDiscardAnswer: (isDiscarded) => answerMemoryDiscard(changeId, isDiscarded),
        onLoadNewVersion: () => loadNewMemoryVersion(changeId),
        onRemove: () => askMemoryRemoval(chatId, changeId),
        onUndo: () => void undoMemoryChange(chatId, changeId, false),
        onUndoAnyway: () => void undoMemoryChange(chatId, changeId, true),
        onKeep: () => keepMemoryChange(changeId),
      };
      return renderMemoryCard(
        { change, isReadOnly, isMemoryAppKnown: memoryAppLabel !== null, ...memoryCardEntryOf(changeId) },
        handlers,
      );
    },
  };
}

/** The chat's memory changes as cards, each after the agent message it follows (see anchored-cards), oldest first. */
export function memoryCardsOf(chatId: string): readonly AnchoredCard[] {
  return memoryChangesOf(chatId).map((change) => ({
    key: `memory-${change.change_id}`,
    afterEventId: change.after_event_id,
    render: () => m("div", { class: "memory-card-slot" }, m(MemoryCard, { chatId, change })),
  }));
}

/** The question Remove asks before a memory goes for good, in the Memory app's words. Mounted outside the card, so
 *  it stays up while the card scrolls out of the transcript's window. */
export function MemoryRemoveDialog(): m.Component<{ chatId: string }> {
  return {
    view(vnode) {
      const asked = memoryRemovalAskedIn(vnode.attrs.chatId);
      if (asked === null) return null;
      return m(DestroyConfirmDialog, {
        agentName: asked.title,
        title: "Remove memory",
        question: ["Remove ", m("strong", asked.title), " from memory? This cannot be undone."],
        details: "Backups and earlier conversations may still contain it.",
        confirmLabel: "Remove",
        onConfirm: () => void answerMemoryRemoval(true),
        onCancel: () => void answerMemoryRemoval(false),
      });
    },
  };
}

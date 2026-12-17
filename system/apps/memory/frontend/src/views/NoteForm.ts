/**
 * The form a memory is added and edited with (title, type, summary, what to remember, and why and how to apply it),
 * and the question asked before what was typed in it is thrown away. The form's state is the app's
 * (``AppModel``), so a re-read never touches what was typed.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { FIELD_ERROR_CLASS, inputClass } from "@imbue/workspace-ui/src/components/Input";
import { MODAL_MESSAGE_CLASS, Modal } from "@imbue/workspace-ui/src/components/Modal";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { SegmentedControl, type Segment } from "@imbue/workspace-ui/src/components/segmentedControl";

import type { Note, NoteDraft } from "../models/api";
import { KNOWN_KINDS } from "../models/filter";

export interface NoteFormState {
  draft: NoteDraft;
  /** Why the server refused the draft, in its own sentence; null when it was not refused. */
  error: string | null;
  /** The memory as it is now, when it changed since the form opened; null otherwise. */
  newVersion: Note | null;
  /** The type the memory had when the form opened, offered even when the app does not name it. */
  originalKind: string;
}

/** The form's own Save and Cancel row, under its fields. */
export interface OwnButtons {
  submitLabel: string;
  onCancel: () => void;
}

/** Buttons drawn outside the form (a dialog's action row), which name it by this id; the form draws none. */
export interface OutsideButtons {
  formId: string;
}

export interface NoteFormAttrs {
  form: NoteFormState;
  isSaving: boolean;
  buttons: OwnButtons | OutsideButtons;
  onChange: (draft: NoteDraft) => void;
  onSave: () => void;
  /** Put the memory as it is now in the form, in place of what was typed. */
  onLoadNewVersion: () => void;
}

/** The form's draft of ``note``: its own fields, its type kept as it is. */
export function draftOf(note: Note): NoteDraft {
  return {
    title: note.title,
    summary: note.summary,
    kind: note.kind,
    body: note.body,
    why: note.why,
    how: note.how,
  };
}

const KindChoice = SegmentedControl<string>();

/** The app's types, then the memory's own when the app does not name it (shown as it is). */
function kindSegments(originalKind: string): Segment<string>[] {
  const segments: Segment<string>[] = KNOWN_KINDS.map(({ kind, label }) => ({ value: kind, label }));
  if (!KNOWN_KINDS.some((known) => known.kind === originalKind)) {
    segments.push({ value: originalKind, label: originalKind });
  }
  return segments;
}

function labelled(label: string, control: m.Children): m.Vnode {
  return m("label", { class: "flex flex-col gap-1" }, [
    m("span", { class: "type-label text-content" }, label),
    control,
  ]);
}

export const NoteForm: m.Component<NoteFormAttrs> = {
  view({ attrs: { form, isSaving, buttons, onChange, onSave, onLoadNewVersion } }) {
    const { draft } = form;
    // Read at the event, not at the draw: two edits between redraws both land.
    const edit = (patch: Partial<NoteDraft>): void => onChange({ ...form.draft, ...patch });
    const textField = (name: keyof NoteDraft, label: string, rows: number | null): m.Vnode =>
      labelled(
        label,
        m(rows === null ? "input" : "textarea", {
          class: inputClass({ multiline: rows !== null }),
          ...(rows === null ? { type: "text" } : { rows }),
          value: draft[name],
          "data-field": name,
          oninput: (event: Event) => edit({ [name]: (event.target as HTMLInputElement).value }),
        }),
      );
    return m(
      "form",
      {
        class: "note-form flex flex-col gap-4",
        id: "formId" in buttons ? buttons.formId : undefined,
        onsubmit: (event: Event) => {
          event.preventDefault();
          onSave();
        },
      },
      [
        form.newVersion === null
          ? null
          : m("div", { class: bannerClass("note-conflict", "warning", { block: true }), "data-conflict": "" }, [
              m("p", "This memory changed while you were editing. What you typed is still here."),
              m(Button, { sm: true, extra: "mt-2", onclick: onLoadNewVersion }, "Load the new version"),
            ]),
        textField("title", "Title", null),
        m("div", { class: "flex flex-col gap-1" }, [
          m("span", { class: "type-label text-content" }, "Type"),
          m(KindChoice, {
            label: "Type",
            segments: kindSegments(form.originalKind),
            value: draft.kind,
            onSelect: (kind: string) => edit({ kind }),
            extra: "self-start",
          }),
        ]),
        textField("summary", "Summary", null),
        textField("body", "What to remember", 5),
        textField("why", "Why (optional)", 2),
        textField("how", "How to apply it (optional)", 2),
        form.error === null ? null : m("p", { class: FIELD_ERROR_CLASS, "data-form-error": "" }, form.error),
        "formId" in buttons
          ? null
          : m("div", { class: "flex gap-2" }, [
              m(
                Button,
                { variant: "primary", type: "submit", disabled: isSaving, "data-save": "" },
                buttons.submitLabel,
              ),
              m(Button, { onclick: buttons.onCancel, "data-cancel": "" }, "Cancel"),
            ]),
      ],
    );
  },
};

/** Asked before the typed text of an open form is thrown away; Escape and a press outside keep editing. */
export const DiscardDialog: m.Component<{ onAnswer: (isDiscarded: boolean) => void }> = {
  view({ attrs: { onAnswer } }) {
    return m(
      Modal,
      {
        onDismiss: () => onAnswer(false),
        onEscape: () => onAnswer(false),
        title: "Discard your changes?",
        actions: [
          m(
            Button,
            {
              oncreate: (buttonVnode) => (buttonVnode.dom as HTMLButtonElement).focus(),
              onclick: () => onAnswer(false),
              "data-keep-editing": "",
            },
            "Keep editing",
          ),
          m(Button, { variant: "destructive", onclick: () => onAnswer(true), "data-discard": "" }, "Discard"),
        ],
      },
      m("p", { class: MODAL_MESSAGE_CLASS }, "What you typed in this memory has not been saved."),
    );
  },
};

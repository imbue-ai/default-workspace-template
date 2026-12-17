/**
 * The questions the app stops to ask: whether to delete, what to do about names already taken by an upload, what
 * to call a file renamed from its own page, and what to call something new made where it can't be renamed in place.
 * Each is a promise its caller awaits; one dialog shows at a time.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { FIELD_ERROR_CLASS, inputClass } from "@imbue/workspace-ui/src/components/Input";
import { MODAL_MESSAGE_CLASS, Modal } from "@imbue/workspace-ui/src/components/Modal";

import type { Entry } from "../models/server";
import type { ConflictChoice, NameCheck } from "../models/FilesModel";
import { invalidNameReason, stemLength } from "../models/paths";

type Dialog =
  | { kind: "delete"; entries: readonly Entry[]; resolve: (confirmed: boolean) => void }
  | { kind: "replace"; names: readonly string[]; resolve: (choice: ConflictChoice) => void }
  | {
      kind: "rename";
      name: string;
      /** Whether it names something about to be made, which takes the suggested name as an answer too. */
      isNew: boolean;
      title: string;
      draft: string;
      error: string | null;
      /** Why a submitted name cannot be used (one already taken there), said under the field. */
      check: NameCheck;
      /** A submitted name is being checked. */
      isChecking: boolean;
      resolve: (name: string | null) => void;
    };

/** How many names a dialog lists before it says "and N more". */
const LISTED_NAMES = 5;

function listedNames(names: readonly string[]): m.Children {
  const shown = names.slice(0, LISTED_NAMES);
  const more = names.length - shown.length;
  return m("ul.files-dialog-names.mb-4.list-none.p-0.type-body.text-content-subtle", [
    shown.map((name) => m("li.truncate", { key: name }, name)),
    more > 0 ? m("li", `and ${more} more`) : null,
  ]);
}

export class Dialogs {
  current: Dialog | null = null;

  confirmDelete(entries: readonly Entry[]): Promise<boolean> {
    return new Promise((resolve) => this.show({ kind: "delete", entries, resolve }));
  }

  confirmReplace(names: readonly string[]): Promise<ConflictChoice> {
    return new Promise((resolve) => this.show({ kind: "replace", names, resolve }));
  }

  /** Ask for a new name for `name`, held to `check`; null when the user backs out. */
  askName(name: string, check: NameCheck): Promise<string | null> {
    return this.askForName(name, false, "Rename", check);
  }

  /** Ask what to call a new folder or file, `suggested` filled in, held to `check`; null when the user backs out. */
  askNewName(suggested: string, isFolder: boolean, check: NameCheck): Promise<string | null> {
    return this.askForName(suggested, true, isFolder ? "New Folder" : "New File", check);
  }

  private askForName(name: string, isNew: boolean, title: string, check: NameCheck): Promise<string | null> {
    return new Promise((resolve) =>
      this.show({ kind: "rename", name, isNew, title, draft: name, error: null, check, isChecking: false, resolve }),
    );
  }

  private show(dialog: Dialog): void {
    this.dismiss();
    this.current = dialog;
    m.redraw();
  }

  /** Close whatever is open, answering it as a cancel. */
  dismiss(): void {
    const dialog = this.current;
    if (dialog === null) return;
    this.current = null;
    if (dialog.kind === "delete") dialog.resolve(false);
    else if (dialog.kind === "replace") dialog.resolve("cancel");
    else dialog.resolve(null);
  }

  private answer(settle: () => void): void {
    this.current = null;
    settle();
  }

  view(): m.Children {
    const dialog = this.current;
    if (dialog === null) return null;
    const dismiss = (): void => this.dismiss();
    if (dialog.kind === "delete") {
      const names = dialog.entries.map((entry) => entry.name);
      const title = names.length === 1 ? `Delete "${names[0]}"?` : `Delete ${names.length} items?`;
      return m(
        Modal,
        {
          title,
          onDismiss: dismiss,
          onEscape: dismiss,
          card: { "data-dialog": "delete", role: "alertdialog" },
          actions: [
            m(Button, { onclick: dismiss }, "Cancel"),
            m(
              Button,
              {
                variant: "destructive",
                "data-dialog-action": "confirm",
                oncreate: ({ dom }: { dom: Element }) => (dom as HTMLElement).focus(),
                onclick: () => this.answer(() => dialog.resolve(true)),
              },
              "Delete",
            ),
          ],
        },
        [
          names.length > 1 ? listedNames(names) : null,
          m("p", { class: MODAL_MESSAGE_CLASS }, "This can't be undone."),
        ],
      );
    }
    if (dialog.kind === "replace") {
      const title =
        dialog.names.length === 1
          ? `"${dialog.names[0]}" already exists here`
          : `${dialog.names.length} items already exist here`;
      return m(
        Modal,
        {
          title,
          onDismiss: dismiss,
          onEscape: dismiss,
          width: 460,
          card: { "data-dialog": "replace", role: "alertdialog" },
          actions: [
            m(Button, { onclick: dismiss }, "Cancel"),
            m(
              Button,
              { "data-dialog-action": "keep-both", onclick: () => this.answer(() => dialog.resolve("keep-both")) },
              "Keep both",
            ),
            m(
              Button,
              {
                variant: "primary",
                "data-dialog-action": "replace",
                oncreate: ({ dom }: { dom: Element }) => (dom as HTMLElement).focus(),
                onclick: () => this.answer(() => dialog.resolve("replace")),
              },
              "Replace",
            ),
          ],
        },
        [
          dialog.names.length > 1 ? listedNames(dialog.names) : null,
          m(
            "p",
            { class: MODAL_MESSAGE_CLASS },
            "Replace what's there with what you're adding, or keep both by giving the new ones a number.",
          ),
        ],
      );
    }
    const submit = async (): Promise<void> => {
      if (dialog.isChecking) return;
      const name = dialog.draft.trim();
      if (name === dialog.name && !dialog.isNew) {
        this.answer(() => dialog.resolve(null));
        return;
      }
      const problem = invalidNameReason(name);
      if (problem !== null) {
        dialog.error = problem;
        return;
      }
      dialog.isChecking = true;
      const taken = await dialog.check(name);
      dialog.isChecking = false;
      // Closed while the name was checked.
      if (this.current !== dialog) return;
      if (taken !== null) {
        dialog.error = taken;
        m.redraw();
        return;
      }
      this.answer(() => dialog.resolve(name));
    };
    const action = dialog.isNew ? "create" : "rename";
    return m(
      Modal,
      {
        title: dialog.title,
        onDismiss: dismiss,
        onEscape: dismiss,
        card: { "data-dialog": dialog.isNew ? "new-name" : "rename" },
        actions: [
          m(Button, { onclick: dismiss }, "Cancel"),
          m(
            Button,
            {
              variant: "primary",
              "data-dialog-action": action,
              disabled: dialog.isChecking,
              onclick: () => void submit(),
            },
            dialog.isNew ? "Create" : "Rename",
          ),
        ],
      },
      [
        m("input", {
          class: inputClass(),
          value: dialog.draft,
          "aria-label": dialog.isNew ? "Name" : "New name",
          "aria-invalid": dialog.error === null ? "false" : "true",
          oncreate: ({ dom }: { dom: Element }) => {
            const input = dom as HTMLInputElement;
            input.focus();
            input.setSelectionRange(0, stemLength(dialog.name));
          },
          oninput: (event: InputEvent) => {
            dialog.draft = (event.target as HTMLInputElement).value;
            dialog.error = null;
          },
          onkeydown: (event: KeyboardEvent) => {
            if (event.key === "Enter") void submit();
          },
        }),
        m("p", { class: `${FIELD_ERROR_CLASS} mb-2 min-h-4` }, dialog.error ?? ""),
      ],
    );
  }
}

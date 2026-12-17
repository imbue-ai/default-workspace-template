/**
 * The chat root's question before a list action that cannot be taken back, asked in a dialog over the list in place
 * of a browser confirm.
 */

import m from "mithril";
import { DestroyConfirmDialog } from "@imbue/workspace-ui/src/DestroyConfirmDialog";

/** A question before a list action: Cancel, Escape and the backdrop leave things as they are. */
export interface RootConfirm {
  readonly title: string;
  readonly question: m.Children;
  readonly details?: string;
  readonly confirmLabel: string;
  readonly onConfirm: () => void;
}

let asked: { readonly id: number; readonly confirm: RootConfirm } | null = null;
let nextId = 1;

/** Ask ``question`` over the list, in place of one already up. */
export function askRootConfirm(question: RootConfirm): void {
  asked = { id: nextId, confirm: question };
  nextId += 1;
  m.redraw();
}

/** Whether the question is up, so what lies under it leaves Escape to it. */
export function isRootConfirmUp(): boolean {
  return asked !== null;
}

/** Mounted once by the chat root, over everything else but its toasts. */
export function RootConfirmView(): m.Component {
  return {
    view() {
      if (asked === null) return null;
      const { id, confirm: question } = asked;
      const close = (): void => {
        asked = null;
      };
      // In a keyed list, so a question asked in place of another mounts afresh and takes the focus.
      return [
        m(DestroyConfirmDialog, {
          key: id,
          agentName: "",
          title: question.title,
          question: question.question,
          details: question.details,
          confirmLabel: question.confirmLabel,
          onCancel: close,
          onConfirm: () => {
            close();
            question.onConfirm();
          },
        }),
      ];
    },
  };
}

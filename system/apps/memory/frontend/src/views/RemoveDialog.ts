/**
 * The question Remove asks before a memory goes for good, in the chat's memory card's words: it names the memory,
 * says there is no undo, and says where copies may stay.
 */

import m from "mithril";

import { DestroyConfirmDialog } from "@imbue/workspace-ui/src/DestroyConfirmDialog";

export interface RemoveDialogAttrs {
  title: string;
  onAnswer: (isConfirmed: boolean) => void;
}

export const RemoveDialog: m.Component<RemoveDialogAttrs> = {
  view({ attrs: { title, onAnswer } }) {
    return m(DestroyConfirmDialog, {
      agentName: title,
      title: "Remove memory",
      question: ["Remove ", m("strong", title), " from memory? This cannot be undone."],
      details: "Backups and earlier conversations may still contain it.",
      confirmLabel: "Remove",
      onConfirm: () => onAnswer(true),
      onCancel: () => onAnswer(false),
    });
  },
};

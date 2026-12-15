/**
 * A chat document's toasts (the chat root's and a chat page's each have their own): a failed action on a chat that
 * is not told in that chat's composer, such as a stop, restart, rename or delete from the chat list, a button on a
 * chat's failure page that failed again, or a new chat that could not be started. Each is a lasting toast, since it
 * can land after the person has moved to another chat, and its sentence names the chat it is about for the same
 * reason. See details, the toast's own buttons and, for a failure that owes help, "Ask an agent to fix this" (or
 * "Report a bug" where no agent can be asked) come from the shared ``Toasts``.
 */

import m from "mithril";
import type { ShellConnection } from "@imbue/workspace-ui/src/app_contract";
import { Toasts, askAgentFromToasts } from "@imbue/workspace-ui/src/components/toasts";
import { ToastQueue } from "@imbue/workspace-ui/src/models/toasts";
import type { ToastAction } from "@imbue/workspace-ui/src/models/toasts";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { describeNewChatFailure } from "./views/composer-failures";
import { plainFailureSentence } from "./views/failure-lines";
import type { FailureLines } from "./views/failure-lines";

export const chatToasts = new ToastQueue(() => m.redraw());

export interface ChatFailureToastOptions {
  /** The toast's own ways forward ("Try again"), in order. */
  readonly actions?: readonly ToastAction[];
  /** Offer no agent: the ask would go through what failed. */
  readonly isAgentWithheld?: boolean;
}

/** Raise a lasting toast for ``lines``, a failure whose sentence names the chat it is about. */
export function toastChatFailure(lines: FailureLines, options: ChatFailureToastOptions = {}): void {
  chatToasts.show(plainFailureSentence(lines), {
    isLasting: true,
    details: lines.details,
    isHelpOwed: lines.isHelpOwed,
    actions: options.actions ?? [],
    isAgentWithheld: options.isAgentWithheld,
  });
}

/** A toast's "Try again", which runs ``run`` again; the toast goes when it is pressed. */
export function tryAgainToastAction(run: () => void): ToastAction {
  return { label: "Try again", run };
}

/** A "Start a new chat" that was refused or got no answer, wherever it was pressed, with ``retry`` to start it again.
 *  A create nothing answered may have made the chat, so it is not offered again. */
export function toastNewChatFailure(error: unknown, retry: () => Promise<void>): void {
  const isRepeatable = describeRequestFailure(error).cause !== "not_answered";
  toastChatFailure(describeNewChatFailure(error, "button"), {
    actions: isRepeatable
      ? [tryAgainToastAction(() => void retry().catch((again) => toastNewChatFailure(again, retry)))]
      : [],
  });
}

export interface ChatToastsAttrs {
  /** The document's connection to the shell; null before it connects. */
  readonly connection: Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug"> | null;
}

/** The document's toast stack, at the foot of the window. */
export const ChatToasts: m.Component<ChatToastsAttrs> = {
  view(vnode) {
    const { connection } = vnode.attrs;
    return m(Toasts, {
      toasts: chatToasts.current(),
      placementClass: "fixed bottom-6",
      onDismiss: (id) => chatToasts.dismiss(id),
      onHold: (id) => chatToasts.hold(id),
      onAskAgent: askAgentFromToasts(connection),
      onReportBug:
        connection !== null && connection.canReportBug() ? (failure) => connection.reportBug(failure) : null,
    });
  },
};

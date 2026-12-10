/**
 * The toasts of ``models/toasts.ts``, stacked at the foot of the page. A toast is a floating ``neutral-bold`` banner
 * (``notice.ts``). The stack is a live region that stays mounted while empty: a screen reader announces a note added
 * to a region it already knows, not one that arrives with it.
 *
 * A plain toast goes on its own and, without details, takes no press unless the page also sets ``closesPlainToasts``:
 * the shell's never stand between the user and what is under them, while a page whose notes run longer (Files lists
 * what failed) gives each a close button. A plain toast with details takes presses either way, for its "See details"
 * and close button; opening the details holds it up (``onHold``). A lasting toast (one that stays until dismissed)
 * takes presses and carries a close button wherever the page offers ``onDismiss``. A lasting toast whose failure
 * owes help gets "Report a bug" while the page gives ``onReportBug`` (unless its caller withheld it), decided as it
 * draws: whether the embedder opens a bug report can be learned after the toast went up.
 *
 * Keep every utility name a contiguous literal.
 */

import m from "mithril";

import type { ReportedFailure } from "../app_contract";
import { REPORT_A_BUG_LABEL } from "../models/failure";
import type { Toast, ToastAction } from "../models/toasts";
import { Button } from "./Button";
import { SeeDetails } from "./SeeDetails";
import { icon } from "./icons";
import { bannerClass } from "./notice";

export interface ToastsAttrs {
  readonly toasts: readonly Toast[];
  /** Where the stack sits: ``fixed`` over the viewport, or ``absolute`` inside a layout, and how far up. */
  readonly placementClass: string;
  /** Dismiss the toast with this id: a lasting toast's close button and its buttons call it. */
  readonly onDismiss?: (id: number) => void;
  /** Give each plain toast a close button too (it calls ``onDismiss``). */
  readonly closesPlainToasts?: boolean;
  /** Keep a plain toast up until dismissed: its reader opened its details. */
  readonly onHold?: (id: number) => void;
  /** Open the bug report about a toast's failure that owes help; absent or null where none can be opened now. */
  readonly onReportBug?: ((failure: ReportedFailure) => void) | null;
}

const TOAST_PLACEMENT =
  "max-w-[min(480px,100%)] animate-[toast-rise_var(--duration-slow)_var(--ease-out)] whitespace-pre-line";
// A toast of one line: the banner's row, the message beside its close button.
const ROW_TOAST = `${bannerClass("toast", "neutral-bold", { floating: true })} ${TOAST_PLACEMENT}`;
// A toast with more under its message (See details, buttons): the banner's block, its parts stacked.
const BLOCK_TOAST = `${bannerClass("toast", "neutral-bold", { floating: true, block: true })} flex flex-col gap-1.5 ${TOAST_PLACEMENT}`;

function closeButton(toast: Toast, onDismiss: (id: number) => void): m.Vnode {
  return m(
    Button,
    {
      variant: "ghost-inverse",
      icon: true,
      xs: true,
      extra: "toast-close",
      "aria-label": "Dismiss",
      "data-toast-dismiss": "",
      onclick: () => onDismiss(toast.id),
    },
    m.trust(icon("close", { size: 16 })),
  );
}

/** The message and, when the toast can be dismissed, its close button. */
function toastHead(toast: Toast, onDismiss: ((id: number) => void) | null): m.Children {
  return [
    m("span", { class: "toast-message min-w-0 flex-1" }, toast.message),
    onDismiss === null ? null : closeButton(toast, onDismiss),
  ];
}

function plainToast(
  toast: Toast,
  onDismiss: ((id: number) => void) | null,
  onHold: ((id: number) => void) | null,
): m.Vnode {
  if (toast.details === null) {
    return m(
      "div",
      { key: toast.id, "data-toast": "", class: `${ROW_TOAST} ${onDismiss === null ? "" : "pointer-events-auto"}` },
      toastHead(toast, onDismiss),
    );
  }
  return m("div", { key: toast.id, "data-toast": "", class: `${BLOCK_TOAST} pointer-events-auto` }, [
    m("div", { class: "toast-head flex items-start gap-3" }, toastHead(toast, onDismiss)),
    m(SeeDetails, { details: toast.details, onInverse: true, onOpen: () => onHold?.(toast.id) }),
  ]);
}

function lastingToast(
  toast: Toast,
  onDismiss: ((id: number) => void) | null,
  onReportBug: ((failure: ReportedFailure) => void) | null,
): m.Vnode {
  const reportBug: ToastAction | null =
    toast.isBugReportOffered && onReportBug !== null
      ? {
          label: REPORT_A_BUG_LABEL,
          icon: "bug",
          run: () => onReportBug({ message: toast.message, details: toast.details }),
        }
      : null;
  const actions = reportBug === null ? toast.actions : [...toast.actions, reportBug];
  return m(
    "div",
    {
      key: toast.id,
      "data-toast": "",
      class: `${BLOCK_TOAST} toast--lasting pointer-events-auto w-[min(480px,100%)]`,
    },
    [
      m("div", { class: "toast-head flex items-start gap-3" }, toastHead(toast, onDismiss)),
      m(SeeDetails, { details: toast.details, onInverse: true }),
      actions.length === 0
        ? null
        : m(
            "div",
            { class: "toast-actions flex flex-wrap gap-1" },
            actions.map((action) =>
              m(
                Button,
                {
                  variant: "ghost-inverse",
                  sm: true,
                  iconStart: action.icon,
                  extra: action === reportBug ? "toast-action report-bug" : "toast-action",
                  // A retry or a resolving button has done the note's job, and a retry that fails again leaves a new
                  // one; Report a bug hands the failure on and leaves it up for its other buttons.
                  onclick: () => {
                    if (action !== reportBug) onDismiss?.(toast.id);
                    action.run();
                  },
                },
                action.label,
              ),
            ),
          ),
    ],
  );
}

export const Toasts: m.Component<ToastsAttrs> = {
  view(vnode) {
    const { toasts, placementClass, onDismiss, closesPlainToasts, onHold, onReportBug } = vnode.attrs;
    const plainDismiss = (toast: Toast): ((id: number) => void) | null =>
      onDismiss !== undefined && (closesPlainToasts === true || toast.details !== null) ? onDismiss : null;
    return m(
      "div",
      {
        role: "status",
        "aria-live": "polite",
        class: `toasts pointer-events-none inset-x-0 z-overlay flex flex-col items-center gap-2 px-4 ${placementClass}`,
      },
      toasts.map((toast) =>
        toast.isLasting
          ? lastingToast(toast, onDismiss ?? null, onReportBug ?? null)
          : plainToast(toast, plainDismiss(toast), onHold ?? null),
      ),
    );
  },
};

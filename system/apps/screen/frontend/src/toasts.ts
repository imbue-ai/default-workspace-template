/** The viewer's toasts (workspace_ui's ``Toasts``), at the foot of the window: a failed action is said here, lasting,
 *  with "See details" and what the shell framing the page can give ("Ask an agent to fix this", else "Report a
 *  bug"). The overlay that offered the action stays as it was, its button there to press again. */

import m from "mithril";

import { Toasts, askAgentFromToasts } from "@imbue/workspace-ui/src/components/toasts";
import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import type { Failure } from "@imbue/workspace-ui/src/models/failure";
import { ToastQueue } from "@imbue/workspace-ui/src/models/toasts";
import type { FailureHost } from "./overlays";
import { START_FAILED_STEM } from "./overlays";
import { postStart } from "./service_client";

export class ScreenToasts {
  readonly element = document.createElement("div");
  private readonly queue = new ToastQueue(() => m.redraw());
  private host: FailureHost | null = null;

  constructor() {
    m.mount(this.element, {
      view: () => {
        const host = this.host;
        return m(Toasts, {
          toasts: this.queue.current(),
          placementClass: "fixed bottom-4",
          onDismiss: (id) => this.queue.dismiss(id),
          onHold: (id) => this.queue.hold(id),
          onAskAgent: askAgentFromToasts(host),
          onReportBug: host !== null && host.canReportBug() ? (failure) => host.reportBug(failure) : null,
        });
      },
    });
  }

  /** The shell connection the toasts' remedies go through; read as they draw. */
  setHost(host: FailureHost): void {
    this.host = host;
  }

  /** A Start (or Try again) the service refused or nothing answered; the agent is told why the Screen had stopped
   *  as well. No "Try again" on the toast: the overlay's own button is still there. */
  showStartFailure(failure: Failure, stopReason: string | null): void {
    const told = failureSentence(failure, START_FAILED_STEM, { retry: "button" });
    const context = [told.details, stopReason].filter((part): part is string => part !== null && part.trim() !== "");
    this.queue.show(told.message, {
      isLasting: true,
      details: told.details,
      isHelpOwed: told.isHelpOwed,
      agentRequest: {
        // The server's own sentence is what the person read; any other names what failed without "Try again".
        whatFailed: failure.cause === "user_facing" ? told.message : START_FAILED_STEM,
        details: context.length === 0 ? null : context.join("\n"),
      },
    });
  }
}

/** The overlay's Start (or Try again): the service starts the stack, whose state then moves the overlay on; a
 *  refusal, or no answer, is a toast. */
export async function pressStart(toasts: ScreenToasts, stopReason: string | null): Promise<void> {
  const failure = await postStart();
  if (failure !== null) toasts.showStartFailure(failure, stopReason);
}

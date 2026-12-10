/**
 * Failure helpers for the frontend tests: a refusal as the REST helper throws it, and a connection for the shared
 * failure state the shell draws in its own page.
 */

import { readFailure } from "@imbue/workspace-ui/src/models/failure";
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import type { FailureConnection } from "../store/DesktopStore";

/** The error the REST helper throws for ``status`` answered with ``body`` to a change. */
export function refusedWith(status: number, body: unknown, rawText: string | null = null): HttpError {
  return new HttpError(readFailure({ status, body, rawText, requestKind: "change" }));
}

/** A failure state's connection as the store's ``failureConnection`` is where an agent can be asked (``canAsk``),
 *  recording what each ask sent, which every one answers as opened. */
export function recordingFailureConnection(canAsk = true): FailureConnection & { readonly asks: string[] } {
  const asks: string[] = [];
  return {
    asks,
    hasShell: () => canAsk,
    askAgent: async (text) => {
      asks.push(text);
      return { isOpened: true };
    },
    canReportBug: () => false,
    reportBug: () => undefined,
  };
}

/**
 * What the chat page says about a failed request: the sentences on screen and what goes behind "See details". Each
 * surface names what failed and ``failureSentence`` words it; a surface whose request nothing answered may say what
 * that leaves unknown in its own words ("The agent may not have stopped.") in place of the general sentence.
 */

import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import type { Failure, RequestKind, RetryMeans } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";

export interface FailureLines {
  /** The paragraphs on screen, in order; empty entries are dropped. */
  readonly body: readonly (string | null)[];
  /** What goes behind "See details"; null when there is nothing beyond the body. */
  readonly details: string | null;
  /** The failure owes the person more help than its own words give, so the surface offers an agent for it (a bug
   *  report where no agent can be asked). */
  readonly isHelpOwed: boolean;
}

export interface FailureLinesOptions {
  readonly requestKind?: RequestKind;
  /** The surface's own sentence for a request nothing answered. */
  readonly notAnswered?: string;
  /** How the person can try it again, which decides whether the sentence says to (``failureSentence``). */
  readonly retry?: RetryMeans;
}

/** ``error`` worded by ``failureSentence`` with ``whatFailed`` as its stem, or ``notAnswered`` when nothing answered. */
export function plainFailureLines(
  error: unknown,
  whatFailed: string,
  options: FailureLinesOptions = {},
): FailureLines {
  return plainFailureLinesOf(describeRequestFailure(error, options.requestKind ?? "change"), whatFailed, options);
}

/** ``plainFailureLines`` for a failure already read. */
export function plainFailureLinesOf(
  failure: Failure,
  whatFailed: string,
  options: FailureLinesOptions = {},
): FailureLines {
  if (failure.cause === "not_answered" && options.notAnswered !== undefined) {
    return { body: [options.notAnswered], details: failure.details, isHelpOwed: false };
  }
  const told = failureSentence(failure, whatFailed, { retry: options.retry });
  return { body: [told.message], details: told.details, isHelpOwed: told.isHelpOwed };
}

/** The non-empty ``lines`` of a "See details" text, joined; null when every one is empty. */
export function joinDetailLines(lines: readonly (string | null)[]): string | null {
  const kept = lines.map((line) => (line ?? "").trim()).filter((line) => line !== "");
  return kept.length === 0 ? null : kept.join("\n");
}

/** The one-paragraph sentence of ``plainFailureLines``, for a surface with room for a single line. */
export function plainFailureSentence(lines: FailureLines): string {
  return lines.body.filter((line): line is string => line !== null && line !== "").join(" ");
}

/** ``lines`` as ``FailureRemedies`` takes a failure: the sentence on screen, its details, and whether it owes
 *  help. */
export function shownFailureOfLines(lines: FailureLines): ShownFailure {
  return { message: plainFailureSentence(lines), details: lines.details, isHelpOwed: lines.isHelpOwed };
}

/** What the overlay tests and the toast tests share: a stand-in shell connection and a reading of the overlay. */

import type { ReportedFailure, StartOutcome } from "@imbue/workspace-ui/src/app_contract";
import type { FailureHost, Overlays } from "../overlays";

/** A shell connection as the overlay's buttons see it, recording what they asked of it. */
export function fakeHost(fields: { hasShell?: boolean; canReportBug?: boolean } = {}): FailureHost & {
  started: string[];
  /** Settles each ask in turn, as the shell's reply would. */
  answers: ((outcome: StartOutcome) => void)[];
  reports: ReportedFailure[];
} {
  const host = {
    started: [] as string[],
    answers: [] as ((outcome: StartOutcome) => void)[],
    reports: [] as ReportedFailure[],
    hasShell: () => fields.hasShell ?? true,
    canReportBug: () => fields.canReportBug ?? true,
    askAgent: (text: string) => {
      host.started.push(text);
      return new Promise<StartOutcome>((resolve) => host.answers.push(resolve));
    },
    reportBug: (failure: ReportedFailure) => void host.reports.push(failure),
  };
  return host;
}

/** What the overlay draws: a state's title and line, or the shared failure state's sentence (``failure``), what
 *  "See details" holds, and the buttons on offer. */
export function shown(overlays: Overlays): {
  title: string | null;
  body: string | null;
  failure: string | null;
  details: string | null;
  buttons: string[];
} {
  const element = overlays.element;
  const visible = (selector: string): string | null => {
    const found = element.querySelector<HTMLElement>(selector);
    return found === null || found.hidden ? null : (found.textContent ?? null);
  };
  return {
    title: visible("[data-screen-overlay-title]"),
    body: visible("[data-screen-overlay-body]"),
    failure: element.querySelector(".failure-state .failure-state-message")?.textContent ?? null,
    details: element.querySelector(".see-details pre")?.textContent ?? null,
    buttons: Array.from(element.querySelectorAll<HTMLButtonElement>("button"))
      .filter((button) => !button.hidden)
      .map((button) => button.textContent ?? ""),
  };
}

/**
 * What the page shows where the desktop would be while the workspace has not answered its startup reads: the spinner
 * of a read on its way, and, once one went unanswered and is being tried again, the shared failure state saying so,
 * which offers "Report a bug" once the wait has gone on for a while. An agent is never offered: the ask would go
 * through the workspace that is not answering.
 */

import m from "mithril";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import type { FailureConnection } from "../store/DesktopStore";

/** The spinner of a startup read on its way. */
export function bootSpinner(): m.Vnode {
  return m("span", { "data-boot-spinner": "", class: "spinner text-content-subtlest", "aria-label": "Loading" });
}

/** The spinner over the failure state of a startup read being tried again; ``connection`` is null before the page
 *  has a store to open a bug report through. */
export function bootNotice(failure: ShownFailure, connection: FailureConnection | null): m.Vnode {
  return m("div", { "data-boot-notice": "", class: "flex flex-col items-center gap-3 px-4" }, [
    bootSpinner(),
    m(FailureState, { connection, failure, isAgentWithheld: true }),
  ]);
}

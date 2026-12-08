/** A run's whole log, as is, under the same navigation as the run's page. */

import m from "mithril";

import type { RunRecord } from "../models/api";
import { routinePathOf, runPathOf } from "../models/routing";
import { CRUMB_LINK_CLASS, PAGE_COLUMN_CLASS, pageHeader } from "@imbue/workspace-ui/src/components/page";

export interface LogPageAttrs {
  run: RunRecord;
  log: string;
  routineTitle: string;
}

export const LogPage: m.Component<LogPageAttrs> = {
  view({ attrs: { run, log, routineTitle } }) {
    return m("div", { class: `${PAGE_COLUMN_CLASS} gap-5` }, [
      m("nav", { class: "type-caption" }, [
        m("a", { href: "/", class: CRUMB_LINK_CLASS }, "All routines"),
        m("span", { class: "mx-2 text-content-subtlest" }, "/"),
        m("a", { href: routinePathOf(run.routine_id), class: CRUMB_LINK_CLASS }, routineTitle),
        m("span", { class: "mx-2 text-content-subtlest" }, "/"),
        m(
          "a",
          { href: runPathOf(run.routine_id, run.run_id), class: CRUMB_LINK_CLASS },
          `${run.outcome_text}, ${run.when_text}`,
        ),
      ]),
      pageHeader("Whole log"),
      m(
        "pre",
        {
          class:
            "rounded-md bg-surface-inverse p-3 type-caption type-literal whitespace-pre-wrap text-content-inverse",
          "data-log": "",
        },
        log === "" ? "Nothing was printed." : log,
      ),
    ]);
  },
};

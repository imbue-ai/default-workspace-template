/**
 * The list: a summary strip, a field to describe a routine to add, and one row per routine, problems first,
 * grouped by the app a routine belongs to.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";

import { appOf, type RoutineListing, type RoutineRow } from "../models/api";
import { routinePathOf } from "../models/routing";
import { healthPill } from "./healthPill";
import {
  emptyState,
  LIST_ROW_CLASS,
  PAGE_COLUMN_CLASS,
  pageHeader,
  SECTION_HEADING_CLASS,
  statTile,
} from "@imbue/workspace-ui/src/components/page";

export interface ListPageAttrs {
  listing: RoutineListing;
  onStartWithText: (text: string) => void;
}

export const WORKSPACE_GROUP = "Workspace";
export const ADD_PREFIX = "Add a routine: ";

/** The rows under each group heading, in the listing's order: one group per app, headed by its display
 * name, then the workspace's own rows last. Grouped by the app's name, so an app called "Workspace" or two
 * apps sharing a display name stay apart. */
export function groupRows(rows: readonly RoutineRow[], appNames: Record<string, string>): [string, RoutineRow[]][] {
  const byApp = new Map<string | null, RoutineRow[]>();
  for (const row of rows) {
    const app = appOf(row);
    const group = byApp.get(app) ?? [];
    group.push(row);
    byApp.set(app, group);
  }
  const ordered: [string, RoutineRow[]][] = [];
  for (const [app, members] of byApp) {
    if (app !== null) ordered.push([appNames[app] ?? app, members]);
  }
  const workspace = byApp.get(null);
  if (workspace !== undefined) ordered.push([WORKSPACE_GROUP, workspace]);
  return ordered;
}

function row(routine: RoutineRow): m.Vnode {
  return m(
    "a",
    {
      href: routinePathOf(routine.routine_id),
      class: `routine-row grid gap-x-4 gap-y-1 px-3 py-3 ${LIST_ROW_CLASS} sm:grid-cols-[minmax(0,1fr)_200px_180px] sm:items-start`,
      "data-routine": routine.routine_id,
    },
    [
      m("div", { class: "min-w-0" }, [
        m("div", { class: "type-title text-content" }, routine.title),
        m("div", { class: "type-caption text-content-subtle" }, routine.what),
      ]),
      m("div", { class: "type-caption text-content-subtle" }, [
        m("div", routine.schedule_text),
        routine.next_run_text === ""
          ? null
          : m("div", { class: "text-content-subtlest" }, `Next: ${routine.next_run_text}`),
      ]),
      m("div", { class: "flex flex-col items-start gap-1 type-caption text-content-subtle" }, [
        healthPill(routine),
        routine.health_detail === "" ? null : m("div", { class: "text-content-subtlest" }, routine.health_detail),
        m("div", { class: "text-content-subtlest" }, routine.last_run_text),
        routine.last_run !== null && routine.last_run.summary !== ""
          ? m("div", { class: "truncate text-content-subtlest" }, routine.last_run.summary)
          : null,
        routine.last_run !== null && routine.last_run.warnings.includes("RESTARTED_PREVIOUS_RUN")
          ? m(
              "div",
              { class: "text-content-warning", "data-warning": "" },
              "The previous run was still going and was cut off.",
            )
          : null,
      ]),
    ],
  );
}

export const ListPage: m.ClosureComponent<ListPageAttrs> = () => {
  // The field's text outlives a redraw (every poll is one), so it lives in the closure, not the view.
  let draft = "";
  return {
    view({ attrs: { listing, onStartWithText } }) {
      const submit = (): void => {
        const text = draft.trim();
        if (text === "") return;
        onStartWithText(ADD_PREFIX + text);
        draft = "";
      };
      const { summary } = listing;
      return m("div", { class: `${PAGE_COLUMN_CLASS} gap-6` }, [
        pageHeader("Routines", "Everything in your workspace that runs on its own."),
        m(
          "form",
          {
            class: "flex gap-2",
            "data-add-form": "",
            onsubmit: (event: Event) => {
              event.preventDefault();
              submit();
            },
          },
          [
            m("input", {
              class: inputClass(),
              type: "text",
              value: draft,
              placeholder: "Describe a routine to add: every weekday at 8, summarize my inbox",
              "aria-label": "Describe a routine to add",
              "data-add-input": "",
              oninput: (event: Event) => {
                draft = (event.target as HTMLInputElement).value;
              },
            }),
            m(Button, { variant: "primary", type: "submit" }, "Add"),
          ],
        ),
        m("div", { class: "flex gap-7 border-b border-border-subtle pb-4", "data-summary": "" }, [
          statTile(summary.total, "Routines", false),
          statTile(summary.needs_attention, "Need attention", summary.needs_attention > 0),
          statTile(summary.running, "Running", false),
          statTile(summary.next_run_text, "Next run", false),
        ]),
        listing.routines.length === 0
          ? m(
              "div",
              { "data-empty": "" },
              emptyState("py-10", "Nothing runs on its own yet. Describe one above to add it."),
            )
          : groupRows(listing.routines, listing.app_names).map(([heading, rows]) =>
              m("section", { "data-group": heading, class: "flex flex-col gap-0.5" }, [
                m("h2", { class: `${SECTION_HEADING_CLASS} mt-2 mb-1 px-3` }, heading),
                rows.map(row),
              ]),
            ),
      ]);
    },
  };
};

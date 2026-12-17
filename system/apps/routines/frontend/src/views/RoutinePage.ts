/** A routine: its definition in plain words, the controls, and its run history. */

import m from "mithril";

import { Button, buttonClass } from "@imbue/workspace-ui/src/components/Button";

import { appOf, type Outcome, type RoutineDetail, type RunRecord } from "../models/api";
import { chatUrlOf } from "../models/chatLink";
import { runPathOf } from "../models/routing";
import { healthPill } from "./healthPill";
import { breadcrumb } from "@imbue/workspace-ui/src/components/breadcrumb";
import {
  EMPTY_NOTE_CLASS,
  LIST_ROW_CLASS,
  PAGE_COLUMN_CLASS,
  SECTION_HEADING_CLASS,
} from "@imbue/workspace-ui/src/components/page";

/** The run history's columns: when, how it started, the result, how long it took, and the summary. */
const RUN_COLUMNS = "sm:grid-cols-[140px_90px_120px_100px_minmax(0,1fr)]";

export interface RoutinePageAttrs {
  detail: RoutineDetail;
  isBusy: boolean;
  onRunNow: () => void;
  onToggleEnabled: () => void;
  onChangeSchedule: () => void;
  /** Drop the user's schedule for a routine an app owns, so it runs on the app's again. */
  onUseAppSchedule: () => void;
  onFix: () => void;
  onRemove: () => void;
}

const OUTCOME_CLASS: Record<Outcome, string> = {
  SUCCEEDED: "text-content-success",
  FAILED: "text-content-danger",
  TIMED_OUT: "text-content-danger",
  INTERRUPTED: "text-content-warning",
  // Paused for the workspace's update, and run again after it: nothing went wrong.
  PAUSED: "text-content-subtle",
};

/** One run as a row that is a link to its page, like a routine's row on the list (its chat is linked there). */
function runRow(run: RunRecord): m.Vnode {
  // A run still going has no outcome to colour yet.
  const outcomeClass = run.outcome === null ? "text-content" : OUTCOME_CLASS[run.outcome];
  return m(
    "a",
    {
      href: runPathOf(run.routine_id, run.run_id),
      class: `run-row grid gap-x-4 gap-y-1 px-3 py-2 type-caption ${LIST_ROW_CLASS} ${RUN_COLUMNS} sm:items-start`,
      "data-run": run.run_id,
    },
    [
      m("div", { class: "whitespace-nowrap text-content" }, run.when_text),
      m("div", { class: "whitespace-nowrap text-content-subtle" }, run.trigger === "MANUAL" ? "manual" : "automatic"),
      m("div", { class: `font-bold whitespace-nowrap ${outcomeClass}` }, run.outcome_text),
      m("div", { class: "whitespace-nowrap text-content-subtle" }, run.duration_text),
      m("div", { class: "min-w-0 text-content-subtle" }, [
        run.summary,
        run.warnings.includes("RESTARTED_PREVIOUS_RUN")
          ? m("span", { class: "ml-2 text-content-warning" }, "The previous run was still going and was cut off.")
          : null,
      ]),
    ],
  );
}

export const RoutinePage: m.Component<RoutinePageAttrs> = {
  view({ attrs: { detail, isBusy, onRunNow, onToggleEnabled, onChangeSchedule, onUseAppSchedule, onFix, onRemove } }) {
    const { row, definition } = detail;
    const chatId = row.chat_id;
    const app = appOf(row);
    const isBroken = definition === null;
    const needsFixing =
      row.health === "FAILING" || row.health === "OVERDUE" || row.health === "BROKEN" || row.health === "NEEDS_USER";
    return m("div", { class: `${PAGE_COLUMN_CLASS} gap-5` }, [
      breadcrumb([{ label: "All routines", href: "/" }], { trail: true, extra: "-ml-1.5" }),
      m("header", { class: "flex flex-col gap-2" }, [
        m("div", { class: "flex flex-wrap items-center gap-3" }, [
          m("h1", { class: "type-display text-content" }, row.title),
          healthPill(row),
        ]),
        m("p", { class: "type-body text-content-subtle" }, row.what),
        row.health_detail === ""
          ? null
          : m("p", { class: "type-caption text-content-subtle", "data-health-detail": "" }, row.health_detail),
      ]),
      m("dl", { class: "grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 type-caption" }, [
        m("dt", { class: "text-content-subtlest" }, "Schedule"),
        m("dd", { class: "text-content" }, [
          row.schedule_text,
          row.next_run_text === "" ? "" : ` (next: ${row.next_run_text})`,
          row.has_schedule_override
            ? m(
                "div",
                { class: "text-content-subtle", "data-schedule-override": "" },
                `You changed this. The app's own schedule: ${row.app_schedule_text}.`,
              )
            : null,
        ]),
        m("dt", { class: "text-content-subtlest" }, "Last run"),
        m("dd", { class: "text-content" }, row.last_run_text),
        m(
          "dt",
          { class: "text-content-subtlest" },
          isBroken ? "Problem" : row.kind === "SKILL" ? "Runs the skill" : "Runs",
        ),
        m(
          "dd",
          { class: "type-literal text-content" },
          isBroken ? row.error : row.kind === "SKILL" ? `/${row.skill}` : row.command.join(" "),
        ),
        app === null ? null : m("dt", { class: "text-content-subtlest" }, "App"),
        app === null ? null : m("dd", { class: "text-content" }, app),
        m("dt", { class: "text-content-subtlest" }, "Definition"),
        m("dd", { class: "type-literal text-content" }, detail.definition_path),
      ]),
      row.is_schedule_only
        ? m(
            "p",
            { class: "type-caption text-content-subtle", "data-app-owned": "" },
            `This routine is part of the app ${row.owning_app}. You can change its schedule and turn it on or ` +
              "off here; anything else about it, removing it included, is a change to the app.",
          )
        : null,
      m("div", { class: "flex flex-wrap gap-2", "data-controls": "" }, [
        needsFixing
          ? m(Button, { variant: "primary", disabled: isBusy, onclick: onFix, "data-fix": "" }, "Fix it")
          : null,
        m(
          Button,
          { disabled: isBusy || isBroken || row.is_running, onclick: onRunNow, "data-run-now": "" },
          row.is_running ? "Running" : "Run now",
        ),
        m(
          Button,
          { disabled: isBusy || isBroken, onclick: onToggleEnabled, "data-toggle": "" },
          row.is_enabled ? "Turn off" : "Turn on",
        ),
        m(
          Button,
          { disabled: isBusy || isBroken, onclick: onChangeSchedule, "data-change-schedule": "" },
          "Change schedule",
        ),
        row.has_schedule_override
          ? m(
              Button,
              { disabled: isBusy, onclick: onUseAppSchedule, "data-use-app-schedule": "" },
              "Back to the app's schedule",
            )
          : null,
        chatId === null
          ? null
          : m("a", { href: chatUrlOf(chatId), class: buttonClass(), "data-open-chat": "" }, "Open its chat"),
        row.is_schedule_only
          ? null
          : m(
              Button,
              { variant: "ghost-destructive", disabled: isBusy, onclick: onRemove, "data-remove": "" },
              "Remove",
            ),
      ]),
      m("section", [
        m("h2", { class: `${SECTION_HEADING_CLASS} mb-1` }, "Runs"),
        detail.runs.length === 0
          ? m("p", { class: EMPTY_NOTE_CLASS, "data-no-runs": "" }, "No runs yet.")
          : m("div", { class: "flex flex-col gap-0.5" }, [
              m(
                "div",
                {
                  class: `hidden gap-x-4 px-3 pb-1 type-caption text-content-subtlest sm:grid ${RUN_COLUMNS}`,
                },
                ["When", "Started", "Result", "Took", "Summary"].map((heading) => m("div", heading)),
              ),
              detail.runs.map(runRow),
            ]),
      ]),
    ]);
  },
};

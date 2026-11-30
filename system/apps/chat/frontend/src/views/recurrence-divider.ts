/**
 * Where a recurrence of a recurring chat begins: a rule across the conversation carrying the recurrence's number and
 * when it began (spec 10.1), drawn as a row of its own above the stretch of the recurrence's first agent. The chat
 * app decides where a recurrence begins and puts it on the switch (`recurrence_start`); the page only draws it.
 */

import m from "mithril";
import type { RecurrenceStart } from "../models/Response";

/** The divider's words: its title, and its start time in the user's locale. Both are proposals to the owner. */
export function recurrenceDividerWords(start: RecurrenceStart): { title: string; startedAt: string } {
  return {
    title: `Recurrence ${start.recurrence}`,
    startedAt: new Date(start.started_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }),
  };
}

/** The divider as a row of the message list, its root carrying `key` as its DOM id so the list can measure it. */
export function renderRecurrenceDivider(key: string, start: RecurrenceStart): m.Vnode {
  const words = recurrenceDividerWords(start);
  return m(
    "div",
    {
      id: key,
      key,
      class: "recurrence-divider mb-5 flex items-center gap-3 font-mono text-[11px] text-faint",
      role: "separator",
    },
    [
      m("span", { class: "h-0 flex-1 border-t border-subtle", "aria-hidden": "true" }),
      m("span", { class: "recurrence-divider__title" }, words.title),
      m("time", { class: "recurrence-divider__time", datetime: start.started_at }, words.startedAt),
      m("span", { class: "h-0 flex-1 border-t border-subtle", "aria-hidden": "true" }),
    ],
  );
}

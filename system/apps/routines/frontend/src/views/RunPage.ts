/** A run: what the finished event says, the links it left, and its log as is. */

import m from "mithril";

import type { RunDetail } from "../models/api";
import { chatUrlOf } from "../models/chatLink";
import { logPathOf, routinePathOf } from "../models/routing";
import { breadcrumb } from "@imbue/workspace-ui/src/components/breadcrumb";
import {
  LINK_CLASS,
  PAGE_COLUMN_CLASS,
  pageHeader,
  SECTION_HEADING_CLASS,
} from "@imbue/workspace-ui/src/components/page";

export interface RunPageAttrs {
  detail: RunDetail;
  routineTitle: string;
}

/** Whether the log's view reaches its end (within a pixel of rounding). */
function isScrolledToEnd(log: Element): boolean {
  return log.scrollTop + log.clientHeight >= log.scrollHeight - 1;
}

export const RunPage: m.ClosureComponent<RunPageAttrs> = () => {
  // Whether the reader was at the log's end before the last re-read patched it: a run that is going grows
  // the log under them, and the end stays in view unless they scrolled up to read something.
  let wasLogAtEnd = true;
  return {
    view({ attrs: { detail, routineTitle } }) {
      const { run } = detail;
      return m("div", { class: `${PAGE_COLUMN_CLASS} gap-5` }, [
        breadcrumb(
          [
            { label: "All routines", href: "/" },
            { label: routineTitle, href: routinePathOf(run.routine_id) },
          ],
          { trail: true, extra: "-ml-1.5" },
        ),
        m("div", { class: "flex flex-col gap-1" }, [
          pageHeader(`${run.outcome_text}, ${run.when_text}`, [
            run.requesting_chat_id !== null
              ? "Started from a chat"
              : run.trigger === "MANUAL"
                ? "Started by you"
                : "Started on its schedule",
            run.duration_text === "" ? "" : `, took ${run.duration_text}`,
            run.exit_code === null ? "" : `, exit code ${run.exit_code}`,
          ]),
          run.summary === "" ? null : m("p", { class: "type-body text-content", "data-summary": "" }, run.summary),
          run.warnings.includes("RESTARTED_PREVIOUS_RUN")
            ? m(
                "p",
                { class: "type-caption text-content-warning" },
                "The previous run was still going and was cut off so this one could start.",
              )
            : null,
        ]),
        detail.links.length === 0 && run.chat_id === null && run.requesting_chat_id === null
          ? null
          : m("ul", { class: "flex flex-wrap gap-3 type-caption" }, [
              run.chat_id === null
                ? null
                : m("li", m("a", { href: chatUrlOf(run.chat_id), class: LINK_CLASS }, "Open its chat")),
              run.requesting_chat_id === null
                ? null
                : m(
                    "li",
                    m(
                      "a",
                      { href: chatUrlOf(run.requesting_chat_id), class: LINK_CLASS },
                      "Open the chat that started it",
                    ),
                  ),
              detail.links.map((link) => m("li", m("a", { href: link.url, class: LINK_CLASS }, link.label))),
            ]),
        m("section", [
          m("div", { class: "flex items-baseline justify-between" }, [
            m("h2", { class: `${SECTION_HEADING_CLASS} mb-1` }, "Log"),
            m("a", { href: logPathOf(run.routine_id, run.run_id), class: `type-caption ${LINK_CLASS}` }, "Whole log"),
          ]),
          detail.is_log_truncated
            ? m("p", { class: "type-caption text-content-subtlest" }, "Only the end is shown here.")
            : null,
          m(
            "pre",
            {
              class:
                "max-h-[70vh] overflow-auto rounded-md bg-surface-inverse p-3 type-caption type-literal whitespace-pre-wrap text-content-inverse",
              "data-log": "",
              oncreate: ({ dom }) => {
                dom.scrollTop = dom.scrollHeight;
              },
              onbeforeupdate: (_vnode, old) => {
                wasLogAtEnd = isScrolledToEnd(old.dom);
              },
              onupdate: ({ dom }) => {
                if (wasLogAtEnd) dom.scrollTop = dom.scrollHeight;
              },
            },
            detail.log === "" ? "Nothing was printed." : detail.log,
          ),
        ]),
      ]);
    },
  };
};

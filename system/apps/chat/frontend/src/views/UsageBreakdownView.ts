/**
 * Where a chat's tokens went, as it opens inside the context card ("See breakdown"). "Where it went" first: this
 * conversation, then each helper (sub-agent) it started, which opens that helper's conversation. Then by account
 * (when the chat ran on more than one) and by model (when its main conversation ran more than one), one row each:
 * the stretches the server splits at agent changes and account switches are summed under their name. Every row carries
 * its tokens line or "not reported". At the bottom, the raw records the figures were built from: one row per
 * counted reply, newest first, each opening onto the transcript lines merged into it as JSON.
 *
 * By account and by model cover the main conversation; the total adds the helpers, so nothing is counted twice.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import type { ChatUsageBreakdown, HelperUsageRow, TokenCounts, UsageRecord } from "../models/UsageBreakdown";
import {
  countsLine,
  coverageOf,
  ESTIMATE_NOTE,
  HELPER_PARTIAL_NOTE,
  isCostShort,
  PARTIAL_NOTE,
  fetchUsageRecords,
  openUsageBreakdown,
  recordTime,
  retryUsageBreakdown,
  shortDate,
  usageBreakdownError,
} from "../models/UsageBreakdown";
import { formatTokens } from "../models/Usage";
import { openSubagentView } from "../shell";
import type { FailureLines } from "./failure-lines";
import { plainFailureLines, plainFailureLinesOf, plainFailureSentence } from "./failure-lines";
import * as css from "./usageMeterStyles";

/** How many records show before "Show all". */
export const RECORDS_SHOWN = 50;

const BREAKDOWN_FAILED = "This chat's usage couldn't be counted";
const RECORDS_FAILED = "The usage records couldn't be loaded";

/** A read that failed: why, what lies under it behind "See details", and the way to ask again. */
function failedRead(marker: string, lines: FailureLines, retryMarker: string, onRetry: () => void): m.Vnode {
  return m("div", { class: `${marker} ${css.READ_ERROR}` }, [
    m("p", { class: css.READ_ERROR_TEXT }, plainFailureSentence(lines)),
    m(SeeDetails, { details: lines.details }),
    m(Button, { variant: "quiet", extra: retryMarker, onclick: onRetry }, "Try again"),
  ]);
}

function section(title: string, marker: string, rows: m.Children[]): m.Vnode {
  return m("section", { class: `${marker} ${css.PANEL_SECTION}` }, [
    m("h3", { class: css.PANEL_SECTION_HEAD }, title),
    rows,
  ]);
}

function plainRow(name: m.Children, value: string, marker = ""): m.Vnode {
  return m("div", { class: `${css.PANEL_ROW}${marker === "" ? "" : ` ${marker}`}` }, [
    m("span", { class: css.PANEL_ROW_NAME }, name),
    m("span", { class: css.PANEL_ROW_VALUE }, value),
  ]);
}

/** A helper's row: it opens the helper's conversation, the view its card in the transcript opens. A helper with no
 *  session to open is a plain row. */
function helperRow(chatId: string, helper: HelperUsageRow, onOpened: () => void): m.Vnode {
  if (helper.session_id === "") return plainRow(helper.title, countsLine(helper.tokens), "usage-panel-helper-plain");
  return m(
    "button",
    {
      type: "button",
      class: css.PANEL_ROW_BUTTON,
      "data-helper-session": helper.session_id,
      onclick: () => {
        onOpened();
        openSubagentView(chatId, helper.session_id, helper.agent_id);
      },
    },
    [
      m("span", { class: css.PANEL_ROW_NAME }, helper.title),
      m("span", { class: css.PANEL_ROW_VALUE }, countsLine(helper.tokens)),
    ],
  );
}

/** The sum of `counts`, leaving out the ones not reported; null when none were. A cost is summed over the counts
 *  that report one, and null when none does. */
export function sumCounts(counts: readonly (TokenCounts | null)[]): TokenCounts | null {
  const reported = counts.filter((entry): entry is TokenCounts => entry !== null);
  if (reported.length === 0) return null;
  const costs = reported
    .map((entry) => entry.cost_usd)
    .filter((cost): cost is number => cost !== null && cost !== undefined);
  return {
    input_tokens: reported.reduce((total, entry) => total + entry.input_tokens, 0),
    output_tokens: reported.reduce((total, entry) => total + entry.output_tokens, 0),
    cached_tokens: reported.reduce((total, entry) => total + entry.cached_tokens, 0),
    cost_usd: costs.length === 0 ? null : costs.reduce((total, cost) => total + cost, 0),
    is_cost_estimated: costs.length > 0 && reported.some((entry) => entry.is_cost_estimated === true),
  };
}

/** One row per distinct `nameOf`, in first-seen order, with the tokens of every entry that shares it, and whether
 *  any of them is short of a cost (`isShort`). The server splits a chat's usage by agent and at every account
 *  switch; the panel shows one line per account and per model, so the same name never appears twice. Exported for
 *  tests. */
export function groupRows<T>(
  entries: readonly T[],
  nameOf: (entry: T) => string,
  countsOf: (entry: T) => TokenCounts | null,
  isShort: (entry: T) => boolean = () => false,
): { name: string; tokens: TokenCounts | null; isCostShort: boolean }[] {
  const groups = new Map<string, T[]>();
  for (const entry of entries) {
    const name = nameOf(entry);
    groups.set(name, [...(groups.get(name) ?? []), entry]);
  }
  return [...groups.entries()].map(([name, members]) => ({
    name,
    tokens: sumCounts(members.map(countsOf)),
    isCostShort: members.some(isShort),
  }));
}

/** The panel's sections for `breakdown`; exported for tests. */
export function usagePanelSections(
  chatId: string,
  breakdown: ChatUsageBreakdown,
  onHelperOpened: () => void = () => undefined,
): m.Children[] {
  const accounts = groupRows(
    breakdown.agents,
    (agent) => agent.account_label,
    (agent) => agent.tokens,
    isCostShort,
  );
  const isMainShort = breakdown.agents.some(isCostShort);
  const models = groupRows(
    breakdown.models,
    (model) => model.label,
    (model) => model.tokens,
  );
  return [
    section("Where it went", "usage-where", [
      plainRow(
        "This conversation",
        countsLine(breakdown.main_total, true, coverageOf(breakdown.main_total, isMainShort)),
        "usage-panel-main",
      ),
      ...breakdown.helpers.map((helper) => helperRow(chatId, helper, onHelperOpened)),
    ]),
    accounts.length > 1
      ? section(
          "By account",
          "usage-by-agent",
          accounts.map((account) =>
            plainRow(account.name, countsLine(account.tokens, true, coverageOf(account.tokens, account.isCostShort))),
          ),
        )
      : null,
    models.length > 1
      ? section(
          "By model",
          "usage-by-model",
          models.map((model) => plainRow(model.name, countsLine(model.tokens))),
        )
      : null,
    breakdown.total?.is_cost_estimated === true ? m("div", { class: css.CONTEXT_NOTE }, ESTIMATE_NOTE) : null,
    // A cost marked as leaving replies out says what the mark means; when only a helper's does, which helper is not
    // known, so the note says that instead.
    isMainShort
      ? m("div", { class: css.PARTIAL_NOTE }, PARTIAL_NOTE)
      : breakdown.is_cost_partial === true
        ? m("div", { class: css.PARTIAL_NOTE }, HELPER_PARTIAL_NOTE)
        : null,
  ];
}

function tokenCell(value: number | undefined): m.Vnode {
  return m("td", { class: css.RAW_CELL_NUMBER }, value === undefined ? "" : formatTokens(value));
}

/** The records table: one row per counted reply; a row opens onto its raw lines, by a click anywhere on it or by
 *  the button in its first cell. Exported for tests. */
export function rawRecordsTable(
  records: UsageRecord[],
  expandedKeys: ReadonlySet<string>,
  onToggle: (key: string) => void,
): m.Vnode {
  const heads: [string, boolean][] = [
    ["Time", false],
    ["Model", false],
    ["Where", false],
    ["In", true],
    ["Out", true],
    ["Cached", true],
  ];
  return m(
    "div",
    { class: css.RAW_SCROLL },
    m("table", { class: css.RAW_TABLE }, [
      m(
        "thead",
        m(
          "tr",
          heads.map(([head, isNumber]) =>
            m("th", { class: isNumber ? css.RAW_HEAD_CELL_NUMBER : css.RAW_HEAD_CELL }, head),
          ),
        ),
      ),
      m(
        "tbody",
        records.flatMap((record) => {
          const rowKey = `${record.agent_id}:${record.helper_session_id ?? ""}:${record.key}`;
          const isExpanded = expandedKeys.has(rowKey);
          const tokens = record.tokens;
          const merged = record.raw.length > 1 ? `${record.raw.length} lines` : null;
          const time = recordTime(record.timestamp);
          const rows: m.Vnode[] = [
            m(
              "tr",
              // A click anywhere on the row opens it; the button in its first cell is the way in from the keyboard,
              // and its click reaches the row like any other.
              { key: rowKey, class: css.RAW_ROW, onclick: () => onToggle(rowKey) },
              [
                m(
                  "td",
                  { class: css.RAW_CELL },
                  m(
                    "button",
                    {
                      type: "button",
                      class: css.RAW_ROW_TOGGLE,
                      "aria-expanded": isExpanded ? "true" : "false",
                      // A reply with no time has no words to read out, so its button is named for what it opens.
                      "aria-label": time === "" ? "Show what the transcript recorded" : undefined,
                    },
                    time,
                  ),
                ),
                m("td", { class: css.RAW_CELL }, [
                  record.model_label ?? record.model ?? "",
                  merged === null ? null : m("span", { class: css.RAW_MERGED }, `(${merged})`),
                ]),
                m("td", { class: css.RAW_CELL_WHERE, title: record.where }, record.where),
                ...(tokens === null
                  ? [m("td", { class: css.RAW_CELL_NUMBER, colspan: 3 }, "not reported")]
                  : [
                      tokenCell(tokens.input_tokens),
                      tokenCell(tokens.output_tokens),
                      tokenCell(tokens.cached_tokens),
                    ]),
              ],
            ),
          ];
          if (isExpanded) {
            rows.push(
              m(
                "tr",
                { key: `${rowKey}:raw` },
                m(
                  "td",
                  { class: css.RAW_DETAIL_CELL, colspan: heads.length },
                  // The app's own code block (rendered markdown's): its monospace, its frame, and its sideways
                  // scroll, so a long line scrolls rather than wrapping.
                  m(
                    "div",
                    { class: "markdown-content usage-raw-json" },
                    m("pre", m("code", JSON.stringify(record.raw, null, 2))),
                  ),
                ),
              ),
            );
          }
          return rows;
        }),
      ),
    ]),
  );
}

/** The breakdown as it opens inside the context card: where the chat's tokens went, by agent and by model when
 *  there is more than one, and the raw records behind them. `onHelperOpened` runs when a helper's conversation is
 *  opened from it, so the card can close behind it. */
export function UsageBreakdownView(): m.Component<{ chatId: string; onHelperOpened: () => void }> {
  let records: UsageRecord[] | null = null;
  let recordsError: FailureLines | null = null;
  let isShowingRaw = false;
  let isShowingAll = false;
  const expandedKeys = new Set<string>();

  async function showRaw(chatId: string): Promise<void> {
    isShowingRaw = true;
    recordsError = null;
    try {
      records = (await fetchUsageRecords(chatId)).records;
    } catch (error) {
      recordsError = plainFailureLines(error, RECORDS_FAILED, { requestKind: "read", retry: "button" });
    }
    m.redraw();
  }

  function toggle(key: string): void {
    if (expandedKeys.has(key)) expandedKeys.delete(key);
    else expandedKeys.add(key);
  }

  function rawSection(chatId: string): m.Children {
    if (!isShowingRaw) {
      return m(
        "button",
        { type: "button", class: css.PANEL_RAW_LINK, onclick: () => void showRaw(chatId) },
        "View raw usage records",
      );
    }
    if (recordsError !== null) {
      return failedRead("usage-records-error", recordsError, "usage-records-retry", () => void showRaw(chatId));
    }
    if (records === null) return m("p", { class: "type-caption text-content-subtlest" }, "Loading records...");
    const shown = isShowingAll ? records : records.slice(0, RECORDS_SHOWN);
    return section("Raw usage records", "usage-raw-records", [
      m(
        "p",
        { class: "type-caption text-content-subtlest" },
        `${records.length} replies, newest first. Click one for what the transcript recorded.`,
      ),
      rawRecordsTable(shown, expandedKeys, toggle),
      shown.length < records.length
        ? m(
            "button",
            { type: "button", class: css.RAW_SHOW_ALL, onclick: () => (isShowingAll = true) },
            `Show all ${records.length}`,
          )
        : null,
    ]);
  }

  return {
    oninit(vnode) {
      // Opened again after a failed read: ask again, since an idle chat's totals would never move to.
      retryUsageBreakdown(vnode.attrs.chatId);
    },
    view(vnode) {
      const { chatId, onHelperOpened } = vnode.attrs;
      const breakdown = openUsageBreakdown(chatId);
      const error = breakdown === null ? usageBreakdownError(chatId) : null;
      return m("div", { class: css.BREAKDOWN }, [
        error !== null
          ? failedRead(
              "usage-breakdown-error",
              plainFailureLinesOf(error, BREAKDOWN_FAILED, { retry: "button" }),
              "usage-breakdown-retry",
              () => retryUsageBreakdown(chatId),
            )
          : breakdown === null
            ? m("p", { class: "type-caption text-content-subtlest" }, "Counting...")
            : [
                // No whole-chat total: the rows below say where it went. Only when the chat started is said over them.
                shortDate(breakdown.first_reply_at) === ""
                  ? null
                  : m("div", { class: `${css.PANEL_SUBLINE} mb-2` }, `Since ${shortDate(breakdown.first_reply_at)}`),
                usagePanelSections(chatId, breakdown, onHelperOpened),
              ],
        rawSection(chatId),
      ]);
    },
  };
}

/**
 * Where a chat's tokens went. The running totals (the backend's ``ChatUsageTotals``) come with the chat's snapshot
 * (``active_agent.usage_totals``): the token count the context indicator shows where it has no ring, whether the
 * context card offers a breakdown, each sub-agent card's tokens and each switch marker's read them, with no fetch. The full breakdown (``ChatUsageBreakdown``, from ``GET /api/chats/<id>/usage``:
 * by agent and account, by model and by helper) is fetched only while it is open, and again only when the pushed
 * totals move (or, after a failed read, when it is opened again or the user tries again); the raw per-reply records
 * behind it (``/usage/records``) only when asked for.
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import type { Failure } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { getChatById } from "./Chats";
import { findModelLabel } from "./HarnessCatalog";
import type { AssistantMessageEvent, TranscriptEvent } from "./Response";
import { getEventsForChat, getRenderVersion } from "./Response";
import type { BillingKind } from "./Usage";
import { formatClock, formatCost, formatTokens } from "./Usage";

export interface TokenCounts {
  // New input: fresh input plus cache writes.
  input_tokens: number;
  output_tokens: number;
  // Input re-read from the prompt cache.
  cached_tokens: number;
  // What the replies cost, in US dollars: reported where the harness prices each reply, else a list-price estimate;
  // null where neither is known.
  cost_usd: number | null;
  // Whether that cost includes list-price estimates (shown as "~$1.20").
  is_cost_estimated?: boolean;
}

/** A cost as the usage rows show it: "~$1.20" when it is (partly) a list-price estimate, "$1.20+" when it leaves
 *  out replies that report no cost. */
export function costText(usd: number, isEstimated: boolean | undefined, isPartial = false): string {
  const shown = isEstimated === true ? `~${formatCost(usd)}` : formatCost(usd);
  return isPartial ? `${shown}+` : shown;
}

/** What the card and panel say under an estimated cost. */
export const ESTIMATE_NOTE = "~ estimated from public list prices.";

/** What the panel says under a cost marked as leaving replies out. */
export const PARTIAL_NOTE = "+ leaves out replies that report no cost.";

/** What the panel says when only a helper's cost leaves replies out: the helpers' rows carry no mark of their own. */
export const HELPER_PARTIAL_NOTE = "Some helpers' replies report no cost, so their costs leave those out.";

/** How much of a row's cost is known: all of it, some ("$1.20+"), or none on an account billed per use ("cost not
 *  reported"). */
export type CostCoverage = "whole" | "partial" | "missing";

/** One agent on one account: an agent that moved account has a row per account, split at the move. */
export interface AgentUsageRow {
  agent_id: string;
  harness: string;
  account_id?: string | null;
  account_label: string;
  // How the account is paid for; its tokens carry a cost only when it is "per_use".
  billing?: BillingKind | null;
  is_active: boolean;
  last_model: string | null;
  // Null: its replies report no usage ("not reported").
  tokens: TokenCounts | null;
  // On a per-use account, its replies report no cost: the chat's cost leaves it out.
  is_cost_missing?: boolean;
  // On a per-use account, some of its replies report no cost: its cost leaves them out.
  is_cost_partial?: boolean;
}

export interface ModelUsageRow {
  model: string;
  label: string;
  agent_id: string;
  account_label: string;
  tokens: TokenCounts | null;
}

export interface HelperUsageRow {
  session_id: string;
  agent_id: string;
  title: string;
  agent_type: string;
  is_running: boolean;
  tokens: TokenCounts | null;
}

export interface ChatUsageBreakdown {
  first_reply_at: string | null;
  // The whole chat, helpers included.
  total: TokenCounts | null;
  // The main conversation alone.
  main_total: TokenCounts | null;
  // The total's cost leaves out a per-use account or helper that reports no cost, or some of their replies.
  is_cost_partial?: boolean;
  agents: AgentUsageRow[];
  models: ModelUsageRow[];
  helpers: HelperUsageRow[];
}

/** One agent's figures over every account it ran on: what a switch marker says it used. */
export interface AgentTotal {
  agent_id: string;
  account_label: string;
  last_model: string | null;
  tokens: TokenCounts | null;
}

/** The chat's running totals, pushed with its snapshot (the backend's ``ChatUsageTotals``). */
export interface ChatUsageTotals {
  // The whole chat, helpers included; its cost is the per-use accounts' only.
  total: TokenCounts | null;
  is_cost_partial: boolean;
  agents: AgentTotal[];
  helpers: { session_id: string; tokens: TokenCounts | null }[];
  // More to show than one row: several accounts or agents, several models, or a helper.
  has_breakdown: boolean;
}

/** One transcript line of a reply, its usage exactly as recorded. */
export interface UsageRawLine {
  event_id: string;
  timestamp: string | null;
  model: string | null;
  usage: Record<string, unknown> | null;
}

/** One counted reply (the backend's ``UsageRecord``): the lines the totals count as one, newest first. */
export interface UsageRecord {
  agent_id: string;
  helper_session_id: string | null;
  // "This conversation", or the helper's title.
  where: string;
  // What the reply is counted by: its response id, else its event id.
  key: string;
  api_message_id: string | null;
  model: string | null;
  model_label: string | null;
  timestamp: string | null;
  tokens: TokenCounts | null;
  raw: UsageRawLine[];
}

interface Entry {
  breakdown: ChatUsageBreakdown | null;
  // The pushed totals the breakdown was last asked for against, whether or not that read landed; totals that moved
  // since ask again. A failed read keeps it too, so it is not retried on every draw: only once the totals move, the
  // breakdown is opened again, or the user asks (`retryUsageBreakdown`).
  fetchedKey: string | null;
  inFlight: boolean;
  // Why the last read failed, or null when it landed.
  error: Failure | null;
}

const entries = new Map<string, Entry>();

/** The chat's running totals as its snapshot last carried them, or null before the app has them. */
export function usageTotals(chatId: string): ChatUsageTotals | null {
  return getChatById(chatId)?.active_agent.usage_totals ?? null;
}

/** What moves when the breakdown may have: the pushed totals, and the agent the chat runs on. */
function totalsKey(chatId: string): string {
  return JSON.stringify([getChatById(chatId)?.active_agent.agent_id ?? "", usageTotals(chatId)]);
}

async function fetchBreakdown(chatId: string, key: string, entry: Entry): Promise<void> {
  entry.inFlight = true;
  entry.fetchedKey = key;
  try {
    entry.breakdown = await m.request<ChatUsageBreakdown>({
      method: "GET",
      url: apiUrl(`/api/chats/${encodeURIComponent(chatId)}/usage`),
    });
    entry.error = null;
  } catch (error) {
    // The last breakdown stays as it was, until the read is tried again.
    entry.error = describeRequestFailure(error, "read");
  } finally {
    entry.inFlight = false;
  }
}

/** The chat's full breakdown for the view that shows it while it is open: the last one fetched (null before the
 *  first lands), fetching it on the first call and again only once the pushed totals have moved. Nothing polls:
 *  only an open breakdown calls this. */
export function openUsageBreakdown(chatId: string): ChatUsageBreakdown | null {
  let entry = entries.get(chatId);
  if (entry === undefined) {
    entry = { breakdown: null, fetchedKey: null, inFlight: false, error: null };
    entries.set(chatId, entry);
  }
  const key = totalsKey(chatId);
  if (key !== entry.fetchedKey && !entry.inFlight) void fetchBreakdown(chatId, key, entry).then(() => m.redraw());
  return entry.breakdown;
}

/** Ask for the chat's breakdown again at its next draw, after a failed read: an idle chat's totals never move, so
 *  reopening the breakdown or "Try again" is what asks. The error gives way to "Counting..." meanwhile. Nothing
 *  happens while a read is in flight or when the last one landed. */
export function retryUsageBreakdown(chatId: string): void {
  const entry = entries.get(chatId);
  if (entry === undefined || entry.inFlight || entry.error === null) return;
  entry.fetchedKey = null;
  entry.error = null;
}

/** Why the chat's last breakdown read failed, or null when it landed or has not been tried. */
export function usageBreakdownError(chatId: string): Failure | null {
  return entries.get(chatId)?.error ?? null;
}

/** Forget every fetched breakdown (tests). */
export function resetUsageBreakdowns(): void {
  entries.clear();
}

/** Seed a chat's breakdown without a fetch (tests). */
export function setUsageBreakdownForTest(chatId: string, breakdown: ChatUsageBreakdown): void {
  entries.set(chatId, { breakdown, fetchedKey: totalsKey(chatId), inFlight: false, error: null });
}

/** The raw per-reply records behind the chat's usage. */
export function fetchUsageRecords(chatId: string): Promise<{ records: UsageRecord[] }> {
  return m.request<{ records: UsageRecord[] }>({
    method: "GET",
    url: apiUrl(`/api/chats/${encodeURIComponent(chatId)}/usage/records`),
  });
}

/** Whether the chat's breakdown has anything to show beyond one row: several accounts or agents, several models,
 *  or a helper. Read off the pushed totals, so it needs no fetch. */
export function hasBreakdown(chatId: string): boolean {
  return usageTotals(chatId)?.has_breakdown === true;
}

/** "281k in · 18k out · 25.3M cached", then " · $1.20" where a cost is reported; with `withCached` false only in
 *  and out (and the cost). A cost that leaves replies out is marked ("$1.20+"), and one billed per use with none at
 *  all says so ("cost not reported"). "not reported" for null. */
export function countsLine(counts: TokenCounts | null, withCached = true, coverage: CostCoverage = "whole"): string {
  if (counts === null) return "not reported";
  const parts = [`${formatTokens(counts.input_tokens)} in`, `${formatTokens(counts.output_tokens)} out`];
  if (withCached) parts.push(`${formatTokens(counts.cached_tokens)} cached`);
  if (counts.cost_usd !== null && counts.cost_usd !== undefined) {
    parts.push(costText(counts.cost_usd, counts.is_cost_estimated, coverage !== "whole"));
  } else if (coverage === "missing") {
    parts.push("cost not reported");
  }
  return parts.join(" · ");
}

/** How much of `counts`' cost is known, when some of the rows it sums are short of one: none of it when it has no
 *  cost, else part of it. */
export function coverageOf(counts: TokenCounts | null, isShort: boolean): CostCoverage {
  if (!isShort) return "whole";
  return counts?.cost_usd === null || counts?.cost_usd === undefined ? "missing" : "partial";
}

/** Whether an agent's row is short of a cost: on an account billed per use, some or all of its replies carry none. */
export function isCostShort(row: AgentUsageRow): boolean {
  return row.is_cost_missing === true || row.is_cost_partial === true;
}

/** One reply's tokens as the meter counts them, or null when the reply reports none. */
export function replyCounts(event: AssistantMessageEvent): TokenCounts | null {
  const usage = event.usage;
  if (usage === null || usage === undefined) return null;
  return {
    input_tokens: (usage.input_tokens ?? 0) + (usage.cache_write_tokens ?? 0),
    output_tokens: usage.output_tokens ?? 0,
    cached_tokens: usage.cache_read_tokens ?? 0,
    cost_usd: typeof usage.cost_usd === "number" ? usage.cost_usd : null,
  };
}

/** The date a model id can end in: one stamp ("20250514") or a dashed date ("2024-08-06", split into three parts). */
function dateSuffixLength(parts: readonly string[]): number {
  const last = parts.length - 1;
  if (last >= 1 && /^\d{8}$/.test(parts[last])) return 1;
  if (last >= 3 && /^\d{4}$/.test(parts[last - 2]) && /^\d{2}$/.test(parts[last - 1]) && /^\d{2}$/.test(parts[last])) {
    return 3;
  }
  return 0;
}

/** A model id with no catalog entry made readable: "gpt-6-luna" -> "GPT-6 Luna", "gemini-4-hydrogen" ->
 *  "Gemini 4 Hydrogen", "claude-opus-4-8" -> "Claude Opus 4.8"; a vendor's prefix, an @ version tag and a trailing
 *  date are dropped ("anthropic/claude-sonnet-4.5" -> "Claude Sonnet 4.5", "claude-sonnet-4-5@20250929" ->
 *  "Claude Sonnet 4.5", "gpt-4o-2024-08-06" -> "GPT-4o"). Codex's and Antigravity's models come from each account's
 *  own list, not a fixed catalog. The backend's ``readable_model_id`` is its twin; both run the cases in
 *  ``system/testdata/model_labels/cases.json``. */
export function readableModelId(modelId: string): string {
  // The vendor is everything up to the last "/" (a router's "anthropic/..."); a tag is everything from the "@" on
  // (Vertex's "...@20250929").
  const bare = modelId.slice(modelId.lastIndexOf("/") + 1).split("@")[0];
  const parts = bare.split(/[-_]/).filter((part) => part !== "");
  const words: string[] = [];
  for (const word of parts.slice(0, parts.length - dateSuffixLength(parts))) {
    // A version split into short parts ("4-8") reads as one number ("4.8").
    const previous = words.length > 0 ? words[words.length - 1] : "";
    if (/^\d{1,2}$/.test(word) && /^\d{1,2}(\.\d{1,2})*$/.test(previous))
      words[words.length - 1] = `${previous}.${word}`;
    else words.push(word);
  }
  if (words.length === 0) return modelId;
  const shown = words.map((word) => (/^gpt$/i.test(word) ? "GPT" : word.charAt(0).toUpperCase() + word.slice(1)));
  if (shown[0] === "GPT" && shown.length > 1) return [`GPT-${shown[1]}`, ...shown.slice(2)].join(" ");
  return shown.join(" ");
}

/** The last line of each response on a chat's loaded transcript, by agent and response id, and what it was built
 *  from: rebuilt only once the transcript has changed. */
interface LastLines {
  events: readonly TranscriptEvent[];
  length: number;
  version: number;
  byKey: Map<string, AssistantMessageEvent>;
}

const lastLinesByChat = new Map<string, LastLines>();

function responseKey(event: AssistantMessageEvent, responseId: string): string {
  return `${event.agent_id ?? ""}\u0000${responseId}`;
}

/** The line a reply is counted by: the last line on the chat's transcript sharing its response id, as the backend's
 *  records count it (a response's earlier lines carry its usage so far, its last the whole). The reply itself when
 *  it has no response id or the transcript does not hold it (a helper's own view). */
export function countedLineOf(chatId: string, event: AssistantMessageEvent): AssistantMessageEvent {
  const responseId = event.api_message_id;
  if (responseId === undefined || responseId === "") return event;
  const events = getEventsForChat(chatId);
  const version = getRenderVersion(chatId);
  let lastLines = lastLinesByChat.get(chatId);
  if (
    lastLines === undefined ||
    lastLines.events !== events ||
    lastLines.length !== events.length ||
    lastLines.version !== version
  ) {
    const byKey = new Map<string, AssistantMessageEvent>();
    for (const line of events) {
      if (line.type === "assistant_message" && line.api_message_id !== undefined && line.api_message_id !== "") {
        byKey.set(responseKey(line, line.api_message_id), line);
      }
    }
    lastLines = { events, length: events.length, version, byKey };
    lastLinesByChat.set(chatId, lastLines);
  }
  return lastLines.byKey.get(responseKey(event, responseId)) ?? event;
}

/** The harness a reply came from, when the chat can tell: its active agent's, for a reply of that agent. */
function harnessOfReply(chatId: string, event: AssistantMessageEvent): string | null {
  const agent = getChatById(chatId)?.active_agent;
  if (agent === undefined) return null;
  return event.agent_id === undefined || event.agent_id === agent.agent_id ? agent.harness : null;
}

/** The quiet line under a reply: "Opus 5.5 · 2.1k in · 640 out · 38k cached", from the line the reply is counted by;
 *  null when it reports no usage. */
export function replyUsageLine(event: AssistantMessageEvent, chatId: string): string | null {
  const counted = countedLineOf(chatId, event);
  const counts = replyCounts(counted);
  if (counts === null) return null;
  const model = counted.model && counted.model !== "<synthetic>" && counted.model !== "unknown" ? counted.model : null;
  const label =
    model === null ? null : (findModelLabel(model, harnessOfReply(chatId, counted)) ?? readableModelId(model));
  return label === null ? countsLine(counts) : `${label} · ${countsLine(counts)}`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** A date as the panel shows it, in local time: "Dec 12". Empty for none or an unparseable one. */
export function shortDate(iso: string | null): string {
  if (iso === null) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : `${MONTHS[date.getMonth()]} ${date.getDate()}`;
}

/** A reply's time as the records table shows it, in local time: "Dec 14, 12:50pm". Empty for none. */
export function recordTime(iso: string | null): string {
  if (iso === null) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return `${MONTHS[date.getMonth()]} ${date.getDate()}, ${formatClock(date)}`;
}

/** A sub-agent session's tokens, from the chat's pushed totals; null until they have it. */
export function helperUsage(chatId: string, sessionId: string): { tokens: TokenCounts | null } | null {
  return usageTotals(chatId)?.helpers.find((helper) => helper.session_id === sessionId) ?? null;
}

/** An agent's figures over every account it ran on, from the chat's pushed totals; null until they have it. */
export function agentTotal(chatId: string, agentId: string): AgentTotal | null {
  return usageTotals(chatId)?.agents.find((agent) => agent.agent_id === agentId) ?? null;
}

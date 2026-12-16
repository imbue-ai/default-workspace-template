/**
 * The composer's usage meter: the figures the chat app derives for a chat's active agent (the backend's
 * ``AgentUsage``, on ``active_agent.usage``) and the pure helpers that word them. Every field is nullable, and
 * the whole payload is null when the agent's harness reports no usage: the meter is hidden then, never 0%.
 */

/** One limit of the user's plan (the backend's ``UsageMeter``). */
export interface UsageMeter {
  // The limit's id: its window ("five_hour", "seven_day", ...), or the window and the provider's own name for a quota
  // that shares one ("seven_day:gemini-weekly"). Only ever compared whole: what the card calls it is `label`.
  key: string;
  // What the card calls it ("5-hour", "Weekly").
  label: string;
  // What `used_pct` measures; "percent" for every plan limit so far.
  unit: string;
  // How much of the limit is used, 0-100.
  used_pct: number;
  // When the limit resets (epoch seconds), or null when not reported.
  resets_at: number | null;
  // Where this limit is heading at the recent pace; null until there are enough readings.
  forecast: UsageForecast | null;
}

/** Where the worst limit is heading at the recent pace. */
export interface UsageForecast {
  // When it reaches 100% (epoch seconds), or null when it lasts until it resets.
  runs_out_at: number | null;
}

export interface AgentUsage {
  meters: UsageMeter[];
  // The key of the meter closest to running out, or null with no meters.
  worst_key: string | null;
  // How full the context window is, 0-100; null when not reported.
  context_used_pct: number | null;
  // The harness session's cost as it reports it (claude's status line), in US dollars; null when not reported.
  session_cost_usd: number | null;
  // This chat's tokens: new in (fresh + cache write), out, and cached (re-read from the prompt cache).
  chat_input_tokens: number | null;
  chat_output_tokens: number | null;
  chat_cached_tokens: number | null;
  // How the agent's account is paid for: "per_use" (billed for what it uses), "subscription", or null when unknown.
  billing: BillingKind | null;
  // What this chat's replies on the current account cost: each reply's reported cost, else its list-price estimate;
  // null when no reply has either.
  chat_cost_usd: number | null;
  // How many replies have a cost, and what the latest one cost.
  chat_costed_replies: number;
  last_reply_cost_usd: number | null;
  // Whether those costs include list-price estimates.
  is_chat_cost_estimated?: boolean;
  // Whether those costs leave out replies that reported usage but no cost (none could be priced).
  is_chat_cost_partial?: boolean;
}

export type BillingKind = "per_use" | "subscription";

/** The context window turns amber from 80% (`CONTEXT_WARNING_PCT`) and red from 95%, when it is about to be
 *  summarized. */
export function contextLevel(usedPct: number): UsageLevel {
  if (usedPct >= 95) return "danger";
  if (usedPct >= CONTEXT_WARNING_PCT) return "warning";
  return "normal";
}

/** The plan usage indicator appears in the model bar from here: below it the limits are not worth a glance. */
export const USAGE_HIGH_PCT = 75;

/** Dollars as the billing rows show them: "$4.10"; under a cent two significant digits with no trailing zeros
 *  ("$0.0042", "$0.005"), and "<$0.0001" below that; "$0" for nothing. */
export function formatCost(usd: number): string {
  if (usd === 0) return "$0";
  if (Math.abs(usd) < 0.0001) return "<$0.0001";
  if (Math.abs(usd) < 0.01) return `$${String(Number(usd.toPrecision(2)))}`;
  return `$${usd.toFixed(2)}`;
}

export type UsageLevel = "normal" | "warning" | "danger";

/** Amber from 75%, red from 90%. */
export function limitLevel(usedPct: number): UsageLevel {
  if (usedPct >= 90) return "danger";
  if (usedPct >= 75) return "warning";
  return "normal";
}

/** The context window turns amber from 80%. */
export const CONTEXT_WARNING_PCT = 80;

/** The banner over the composer shows from this much of the worst limit. */
export const BANNER_PCT = 90;

/** The meters whose window has not reset by `now`: once a limit's reset time passes, its last percentage says nothing
 *  about the new window, so it is dropped until a chat learns the new figure. */
export function liveMeters(usage: AgentUsage | null | undefined, now: Date = new Date()): UsageMeter[] {
  if (usage === null || usage === undefined) return [];
  return usage.meters.filter((meter) => meter.resets_at === null || meter.resets_at * 1000 > now.getTime());
}

/** The live meter closest to running out, or null when there is none. */
export function worstMeter(usage: AgentUsage | null | undefined, now: Date = new Date()): UsageMeter | null {
  const meters = liveMeters(usage, now);
  if (meters.length === 0) return null;
  return meters.reduce((worst, meter) => (meter.used_pct > worst.used_pct ? meter : worst));
}

/** When the next live meter resets (ms since the epoch), so a view can redraw then; null when none does. */
export function nextResetAt(usage: AgentUsage | null | undefined, now: Date = new Date()): number | null {
  const resets = liveMeters(usage, now)
    .map((meter) => meter.resets_at)
    .filter((at): at is number => at !== null);
  return resets.length === 0 ? null : Math.min(...resets) * 1000;
}

/** A percentage as the meter shows it: whole numbers, never below 0. */
export function formatPct(value: number): string {
  return `${Math.max(0, Math.round(value))}%`;
}

/** A token count, short: 980, 18k, 412k, 1.1M. Rounded before its unit is chosen, so 999,600 reads "1M", never
 *  "1000k". */
export function formatTokens(count: number): string {
  const whole = Math.max(0, Math.round(count));
  if (whole < 1000) return String(whole);
  const thousands = whole < 10_000 ? Number((whole / 1000).toFixed(1)) : Math.round(whole / 1000);
  if (thousands < 1000) return `${thousands}k`;
  return `${Number((whole / 1_000_000).toFixed(1))}M`;
}

/** A clock time in the browser's local time, lower-case and without ":00": "2:50pm", "9am". */
export function formatClock(date: Date): string {
  const hours = date.getHours();
  const minutes = date.getMinutes();
  const suffix = hours < 12 ? "am" : "pm";
  const hour12 = hours % 12 === 0 ? 12 : hours % 12;
  return minutes === 0 ? `${hour12}${suffix}` : `${hour12}:${String(minutes).padStart(2, "0")}${suffix}`;
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function isSameDay(first: Date, second: Date): boolean {
  return (
    first.getFullYear() === second.getFullYear() &&
    first.getMonth() === second.getMonth() &&
    first.getDate() === second.getDate()
  );
}

/** How long until `target`, coarse: "35 min", "2 h 10 min", "3 h". */
export function formatDuration(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/** The meter's reset line: "Resets in 2 h 10 min (2:50pm)" later today, "Resets Mon 9:00am" further out. */
export function resetText(resetsAt: number | null, now: Date): string | null {
  if (resetsAt === null) return null;
  const at = new Date(resetsAt * 1000);
  const secondsLeft = (at.getTime() - now.getTime()) / 1000;
  if (secondsLeft <= 0) return "Resets any moment";
  if (isSameDay(at, now)) return `Resets in ${formatDuration(secondsLeft)} (${formatClock(at)})`;
  const minutes = String(at.getMinutes()).padStart(2, "0");
  const hour12 = at.getHours() % 12 === 0 ? 12 : at.getHours() % 12;
  return `Resets ${WEEKDAYS[at.getDay()]} ${hour12}:${minutes}${at.getHours() < 12 ? "am" : "pm"}`;
}

/** When a limit resets, as the banner says it: "2:50pm" today, "Mon 9am" further out. */
export function resetMoment(resetsAt: number, now: Date): string {
  const at = new Date(resetsAt * 1000);
  return isSameDay(at, now) ? formatClock(at) : `${WEEKDAYS[at.getDay()]} ${formatClock(at)}`;
}

/** A limit's pace line; null without a forecast. `isRunningOut` is the amber case. */
export function paceLine(meter: UsageMeter, now: Date): { text: string; isRunningOut: boolean } | null {
  const forecast = meter.forecast;
  if (forecast === null || forecast === undefined) return null;
  if (forecast.runs_out_at === null) return { text: "At this pace it lasts until the reset.", isRunningOut: false };
  const at = new Date(forecast.runs_out_at * 1000);
  const when = isSameDay(at, now) ? formatClock(at) : `${WEEKDAYS[at.getDay()]} ${formatClock(at)}`;
  return { text: `At this pace you'll reach it around ${when}, before the reset.`, isRunningOut: true };
}

/** Whose plan the limits are, by the chat's harness: "Claude" for Claude Code, "ChatGPT" for Codex. */
export function planProviderName(harness: string): string {
  if (harness === "claude") return "Claude";
  if (harness === "codex") return "ChatGPT";
  return harness.charAt(0).toUpperCase() + harness.slice(1);
}

/** A limit inside a sentence, after "your Claude": "5-hour limit", "weekly limit". */
export function limitPhrase(meter: UsageMeter): string {
  return `${meter.label.charAt(0).toLowerCase()}${meter.label.slice(1)} limit`;
}

/** The banner's sentence when the worst limit is at or past `BANNER_PCT`, else null. */
export function limitBannerText(usage: AgentUsage | null | undefined, provider: string, now: Date): string | null {
  const worst = worstMeter(usage, now);
  if (worst === null || worst.used_pct < BANNER_PCT) return null;
  const reset =
    worst.resets_at === null
      ? ""
      : ` Resets ${isSameDayEpoch(worst.resets_at, now) ? "at " : ""}${resetMoment(worst.resets_at, now)}.`;
  return `You've used ${formatPct(worst.used_pct)} of your ${provider} ${limitPhrase(worst)}.${reset}`;
}

function isSameDayEpoch(epochSeconds: number, now: Date): boolean {
  return isSameDay(new Date(epochSeconds * 1000), now);
}

/* The pulsing "working" dot, shared so the pulse timing and colour cannot
 * drift between its call sites; size is per-site via `extra`. The
 * agent-activity-pulse keyframes live in base.css. */

/** The dot's colour: `accent` is work in progress, drawn in the primary; `warning` is waiting on something to
 *  come up. */
export type ActivityDotTone = "accent" | "warning";

const TONE_CLASS: Record<ActivityDotTone, string> = {
  accent: "bg-surface-primary-bold",
  warning: "bg-surface-warning-bold",
};

export function activityDotClass(extra = "", tone: ActivityDotTone = "accent"): string {
  const parts = [
    `shrink-0 rounded-full ${TONE_CLASS[tone]} animate-[agent-activity-pulse_1.4s_ease-in-out_infinite] motion-reduce:animate-none`,
  ];
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

/** What a still dot says: the primary for the current or active one, success for live, warning, danger, and neutral
 *  for nothing to report. */
export type StatusDotTone = "primary" | "success" | "warning" | "danger" | "neutral";

export interface StatusDotOptions {
  /** 6px instead of the default 8px. */
  size?: "sm" | "md";
  /** A dashed ring with no fill, whatever the tone: a state that is expected but not here yet (an invited
   *  person). */
  dashed?: boolean;
  extra?: string;
}

const STATUS_FILL: Record<StatusDotTone, string> = {
  primary: "bg-surface-primary-bold",
  success: "bg-surface-success-bold",
  warning: "bg-surface-warning-bold",
  danger: "bg-surface-danger-bold",
  neutral: "bg-content-subtlest",
};

// The ring of a dot with no fill: one edge colour for every tone, since the dash is what it says.
const STATUS_RING = "border border-dashed border-border-strong";

/** A still status dot, for a state that holds (online, failed, unread). The pulsing one is `activityDotClass`. */
export function statusDotClass(tone: StatusDotTone, options: StatusDotOptions = {}): string {
  const { size = "md", dashed = false, extra = "" } = options;
  const parts = [
    "status-dot inline-block shrink-0 rounded-full",
    size === "sm" ? "size-1.5" : "size-2",
    dashed ? STATUS_RING : STATUS_FILL[tone],
  ];
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

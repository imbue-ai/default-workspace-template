/* Badge.
 * One small label chip (docs/system/design-system.md): caption text at 13/16, radius sm, 18 tall, on its tone's
 * subtle pair with no edge. Four tones; mono for id-like labels (a model id, an agent type).
 *
 * A class builder, not a component, on purpose: badge call sites are static <span>s with no states or behavior.
 *
 * The leading `badge` class is a bare marker (no styling): a hook for tests and the inspector. The Tailwind
 * scanner reads utility names from the literals in this file: keep every utility name a contiguous literal. */

export type BadgeTone = "neutral" | "success" | "warning" | "danger";

export interface BadgeOptions {
  mono?: boolean;
  extra?: string;
}

const BADGE_BASE = "badge inline-flex h-4.5 items-center gap-1 rounded-sm px-1.5 type-caption-tight whitespace-nowrap";

const BADGE_TONES: Record<BadgeTone, string> = {
  neutral: "bg-surface-neutral text-content-on-neutral",
  success: "bg-surface-success text-content-on-success",
  warning: "bg-surface-warning text-content-on-warning",
  danger: "bg-surface-danger text-content-on-danger",
};

export function badgeClass(tone: BadgeTone, options: BadgeOptions = {}): string {
  const { mono = false, extra = "" } = options;
  const parts = [BADGE_BASE, BADGE_TONES[tone]];
  if (mono) parts.push("type-literal");
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

export type CountPillTone = "neutral" | "primary" | "warning" | "danger";

export interface CountPillOptions {
  tone?: CountPillTone;
  /** 18px (beside a label), or 24px (standing alone on a bar). Default sm. */
  size?: "sm" | "md";
  extra?: string;
}

const COUNT_PILL_BASE = "count-pill inline-flex shrink-0 items-center justify-center rounded-full tabular-nums";

const COUNT_PILL_TONES: Record<CountPillTone, string> = {
  neutral: "bg-surface-neutral text-content-on-neutral",
  primary: "bg-surface-primary-bold text-content-on-primary",
  warning: "bg-surface-warning text-content-on-warning",
  danger: "bg-surface-danger text-content-on-danger",
};

/** A count on its own (open windows, unread chats): a pill that is a circle at one digit and widens with more. */
export function countPillClass(options: CountPillOptions = {}): string {
  const { tone = "neutral", size = "sm", extra = "" } = options;
  const parts = [
    COUNT_PILL_BASE,
    size === "md" ? "h-6 min-w-6 px-1.5 type-caption" : "h-4.5 min-w-4.5 px-1 type-caption-tight",
    COUNT_PILL_TONES[tone],
  ];
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

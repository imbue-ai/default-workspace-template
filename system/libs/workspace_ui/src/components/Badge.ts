/* Badge.
 * One small label chip (docs/system/design-system.md): caption text at 12/14, radius sm, 18 tall, on its tone's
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

const BADGE_BASE =
  "badge inline-flex h-4.5 items-center gap-1 rounded-sm px-1.5 type-caption leading-tight whitespace-nowrap";

const BADGE_TONES: Record<BadgeTone, string> = {
  neutral: "bg-neutral-subtle-surface text-neutral-subtle-content",
  success: "bg-success-subtle-surface text-success-subtle-content",
  warning: "bg-warning-subtle-surface text-warning-subtle-content",
  danger: "bg-danger-subtle-surface text-danger-subtle-content",
};

export function badgeClass(tone: BadgeTone, options: BadgeOptions = {}): string {
  const { mono = false, extra = "" } = options;
  const parts = [BADGE_BASE, BADGE_TONES[tone]];
  if (mono) parts.push("type-literal");
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

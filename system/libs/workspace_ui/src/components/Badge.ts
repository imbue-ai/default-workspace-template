import { TEXT_HELPER_SIZE } from "./typography";

/* Badge.
 * One small-label chip, sized off the helper type token. Neutral/accent are
 * outline chips on a surface fill; the status tones carry a light tinted
 * fill. mono for id-like labels (model id, agent type).
 *
 * A class builder, not a component, on purpose: badge call sites are static
 * <span>s with no states or behavior, so a wrapper would be pure ceremony.
 * Revisit if badges multiply the way buttons did.
 *
 * The leading `badge` class is a bare marker (no styling): a hook for tests
 * and the inspector. The Tailwind scanner reads utility names from the
 * literals in this file: keep every utility name a contiguous literal. */

export type BadgeTone = "neutral" | "accent" | "danger" | "warning" | "success";

export interface BadgeOptions {
  mono?: boolean;
  extra?: string;
}

// Border colour comes from the tone, never the base -- same
// one-utility-per-property rule as the button builder in Button.ts.
const BADGE_BASE =
  "badge inline-flex items-center gap-1 px-2 py-0.5 " +
  `${TEXT_HELPER_SIZE} font-regular leading-[1.4] whitespace-nowrap ` +
  "border rounded-md";

const BADGE_TONES: Record<BadgeTone, string> = {
  neutral: "bg-surface-raised text-content-secondary border-default",
  accent: "bg-surface-raised text-primary-surface border-selected",
  danger: "bg-danger-subtle-surface text-danger-surface border-transparent",
  warning: "bg-warning-subtle-surface text-warning-surface border-transparent",
  success: "bg-success-subtle-surface text-success-surface border-transparent",
};

export function badgeClass(tone: BadgeTone, options: BadgeOptions = {}): string {
  const { mono = false, extra = "" } = options;
  const parts = [BADGE_BASE, BADGE_TONES[tone]];
  if (mono) parts.push("font-mono");
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

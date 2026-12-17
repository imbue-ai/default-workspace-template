/* Banner (docs/system/design-system.md). Radius lg, sides 12, body text, on its tone's pair: the subtle one, or
 * the inverse surface for `neutral-bold`. It sits in the page with no edge and no shadow; `floating` lifts it onto
 * the overlay shadow, and a toast is that: a floating neutral-bold banner (components/toasts.ts stacks them), which
 * also takes a hairline edge in the inverse surface's subtle text colour, so it stands off a dark surface under it
 * (the Screen's cover), where its shadow does not show.
 * The marker is a bare class (like `btn`) so tests can find each banner. Keep every utility name a contiguous
 * literal. */

export type NoticeTone = "neutral" | "neutral-bold" | "success" | "warning" | "danger";

const NOTICE_SHAPE = "flex items-center gap-3 rounded-(--desk-toast-radius,var(--radius-lg)) px-3 type-body";
const NOTICE_BASE = `${NOTICE_SHAPE} py-2`;
// A banner inside a toolbar row: a small button's height (28) plus 2 of padding, so it sits in a 36 or 40 row.
const COMPACT_BANNER = `${NOTICE_SHAPE} h-8 py-0.5 pr-0.5 whitespace-nowrap`;

// A banner of several lines or blocks: the banner's shape without the row, so what is inside stacks.
const BLOCK_BANNER = "rounded-(--desk-toast-radius,var(--radius-lg)) px-3 py-2 type-body";

const BANNER_TONES: Record<NoticeTone, string> = {
  neutral: "bg-surface-neutral text-content-on-neutral",
  "neutral-bold": "bg-surface-inverse text-content-inverse",
  success: "bg-surface-success text-content-on-success",
  warning: "bg-surface-warning text-content-on-warning",
  danger: "bg-surface-danger text-content-on-danger",
};

export interface BannerOptions {
  /** One line inside a toolbar, holding at most a small button at its end. */
  compact?: boolean;
  /** Content that stacks (a heading over a paragraph, a list) instead of one row of items. Wins over `compact`. */
  block?: boolean;
  /** Above the page instead of in it: the overlay shadow. */
  floating?: boolean;
}

/** A banner on its tone's pair: in the page, or floating over it. */
export function bannerClass(marker: string, tone: NoticeTone, options: BannerOptions = {}): string {
  const shape = options.block === true ? BLOCK_BANNER : options.compact === true ? COMPACT_BANNER : NOTICE_BASE;
  const lift =
    options.floating !== true
      ? ""
      : tone === "neutral-bold"
        ? " shadow-overlay ring-1 ring-content-inverse-subtle"
        : " shadow-overlay";
  return `${marker} ${shape} ${BANNER_TONES[tone]}${lift}`;
}

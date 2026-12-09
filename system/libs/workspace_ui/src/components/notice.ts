/* Notice: the toast and the banner, one component (docs/system/design-system.md). Radius lg, sides 12, body text.
 *   - A toast floats: the inverse surface and the overlay shadow (components/toasts.ts stacks them).
 *   - A banner sits in the page: its tone's subtle pair, no edge and no shadow.
 * The marker is a bare class (like `btn`) so tests can find each notice. Keep every utility name a contiguous
 * literal. */

export type NoticeTone = "neutral" | "success" | "warning" | "danger";

const NOTICE_SHAPE = "flex items-center gap-3 rounded-(--desk-toast-radius,var(--radius-lg)) px-3 type-body";
const NOTICE_BASE = `${NOTICE_SHAPE} py-2`;
// A banner inside a toolbar row: a small button's height (28) plus 2 of padding, so it sits in a 36 or 40 row.
const COMPACT_BANNER = `${NOTICE_SHAPE} h-8 py-0.5 pr-0.5 whitespace-nowrap`;

// A banner of several lines or blocks: the banner's shape without the row, so what is inside stacks.
const BLOCK_BANNER = "rounded-(--desk-toast-radius,var(--radius-lg)) px-3 py-2 type-body";

const BANNER_TONES: Record<NoticeTone, string> = {
  neutral: "bg-surface-neutral text-content-on-neutral",
  success: "bg-surface-success text-content-on-success",
  warning: "bg-surface-warning text-content-on-warning",
  danger: "bg-surface-danger text-content-on-danger",
};

const TOAST_CLASS = "bg-surface-inverse text-content-inverse shadow-overlay";

export interface BannerOptions {
  /** One line inside a toolbar, holding at most a small button at its end. */
  compact?: boolean;
  /** Content that stacks (a heading over a paragraph, a list) instead of one row of items. Wins over `compact`. */
  block?: boolean;
}

/** A banner: in the page, on its tone's subtle pair. */
export function bannerClass(marker: string, tone: NoticeTone, options: BannerOptions = {}): string {
  const shape = options.block === true ? BLOCK_BANNER : options.compact === true ? COMPACT_BANNER : NOTICE_BASE;
  return `${marker} ${shape} ${BANNER_TONES[tone]}`;
}

/** A toast: floating, on the inverse surface. */
export function toastClass(marker: string): string {
  return `${marker} ${NOTICE_BASE} ${TOAST_CLASS}`;
}

/**
 * The usage indicators' class strings: the context window ring beside the model chip and the plan usage chip that
 * joins it when a limit runs high, the cards they open, the banner over the composer, and the breakdown panel. Every colour comes from the semantic utility layer (the theme's tokens), and the bars are the shared
 * `meter`; `style-modules.test.ts` checks every colour named here resolves to a token.
 */

import { SECTION_HEADING_CLASS } from "@imbue/workspace-ui/src/components/page";

// The indicators
/** Quiet like the model chip beside them: no frame at rest, the neutral hover fill, a small control's height. */
const INDICATOR =
  "flex h-control-sm shrink-0 items-center gap-1.5 rounded-full px-2 type-caption tabular-nums " +
  "text-content-subtle hover:bg-neutral-hover aria-expanded:bg-neutral-hover focus-ring-gap";
/** The context window ring: always there while the agent reports how full its context is. */
export const RING_BUTTON = `context-ring ${INDICATOR}`;
/** The usage ring beside it: only while a plan limit runs high, its figure in that limit's warning colour. */
export const PLAN_BUTTON = `plan-usage-ring ${INDICATOR}`;
export const PLAN_PCT_WARNING = "plan-usage-pct text-content-warning";
export const PLAN_PCT_DANGER = "plan-usage-pct text-content-danger";
export const RING_SVG = "shrink-0 -rotate-90";
export const RING_TRACK = "stroke-surface-neutral";
export const RING_ARC_NORMAL = "stroke-surface-primary-bold";
export const RING_ARC_WARNING = "stroke-surface-warning-bold";
export const RING_ARC_DANGER = "stroke-surface-danger-bold";
export const RING_PCT = "context-ring-pct text-content";
/** On an account billed per use, what that account has cost in the chat, after the context figure. */
export const COST_LABEL = "context-ring-cost text-content-subtle";
/** The token count that takes the ring's place when neither the context fill nor a cost is reported. */
export const TOKENS_LABEL = "context-ring-tokens text-content-subtle";

// The card
/** Above everything else, so a press anywhere outside the card closes it without landing on what is under it. */
export const SHEET = "usage-card-sheet fixed inset-0 z-popover cursor-default";
/** The card takes focus as it opens so a keyboard can reach its contents; the card itself is no control, so it draws
 *  no ring of its own. */
export const CARD_EXTRA =
  "usage-card fixed z-popover max-w-[calc(100vw-16px)] overflow-y-auto px-4 py-3.5 focus:outline-none";
export const CARD_NARROW = "w-[340px]";

export const METER = "usage-meter mb-3 last:mb-0";
export const METER_LABEL = "flex items-baseline justify-between gap-2.5 type-body tabular-nums text-content";
export const METER_VALUE = "type-label";
export const METER_BAR = "my-1.5";
export const METER_SUB = "type-caption tabular-nums text-content-subtlest";
export const PACE_OK = "usage-pace type-caption text-content-subtlest";
export const PACE_RUNNING_OUT = "usage-pace usage-pace-running-out type-caption text-content-warning";

export const ROW = "flex justify-between gap-3 py-0.5 type-body tabular-nums";
export const ROW_LABEL = "flex items-center gap-1 text-content-subtle";
export const ROW_VALUE = "text-content";
export const CONTEXT = "context-window";
export const CONTEXT_NOTE = "context-window-note type-caption text-content-subtlest";

export const TIP =
  "usage-tip mt-3 flex items-center gap-2.5 rounded-lg bg-surface-sunken px-3 py-2 type-caption text-content";
export const FOOT = "usage-foot mt-2.5 type-caption text-content-subtlest";

/** "See breakdown" at the foot of the card: a quiet link, right-aligned. */
export const BREAKDOWN_LINK_ROW = "flex justify-end";
export const BREAKDOWN_LINK =
  "usage-see-breakdown cursor-pointer rounded-sm type-caption text-content-accent hover:underline focus-ring-gap";

// The breakdown, inside the context card
/** The card widens while the breakdown is open, so its rows and the records table have room; never past the
 *  viewport's width less a margin. */
export const CARD_WIDE = "usage-card--wide w-[460px]";
export const BREAKDOWN = "usage-breakdown mt-2.5 border-t border-border-subtle pt-2.5";
export const PANEL_SUBLINE = "usage-panel-subline mt-0.5 type-caption tabular-nums text-content-subtlest";
export const PANEL_SECTION = "mb-4";
/** A section's head, in sentence case: the shared section heading. */
export const PANEL_SECTION_HEAD = `mb-1.5 ${SECTION_HEADING_CLASS}`;
export const PANEL_ROW = "usage-panel-row flex items-baseline justify-between gap-3 py-1 type-body";
export const PANEL_ROW_BUTTON =
  "usage-panel-row usage-panel-helper -mx-1.5 flex w-[calc(100%+12px)] cursor-pointer items-baseline " +
  "justify-between gap-3 rounded-md px-1.5 py-1 text-left type-body hover:bg-neutral-hover focus-ring-gap";
export const PANEL_ROW_NAME = "flex min-w-0 flex-col text-content";
/** The row's second line under its name: an agent's dates, a model's account. */
export const PANEL_ROW_DETAIL = "type-caption text-content-subtlest";
export const PANEL_ROW_VALUE =
  "usage-panel-tokens shrink-0 whitespace-nowrap type-caption tabular-nums text-content-subtle";
export const PANEL_RAW_LINK =
  "usage-panel-raw-link cursor-pointer rounded-sm type-caption text-content-subtlest hover:text-content-subtle " +
  "hover:underline focus-ring-gap";

// The raw records
/** The table scrolls sideways on its own below its least readable width, so no column is squeezed to nothing. */
export const RAW_SCROLL = "usage-raw mt-2 overflow-x-auto";
export const RAW_TABLE = "usage-raw-table w-full min-w-[560px] type-caption tabular-nums";
/** A column head: the caption role on the cell itself, so it is not drawn bold as a table head is by default. */
export const RAW_HEAD_CELL = "py-1 pr-3 text-left type-caption whitespace-nowrap text-content-subtlest";
export const RAW_HEAD_CELL_NUMBER = "py-1 pr-3 text-right type-caption whitespace-nowrap text-content-subtlest";
export const RAW_ROW = "usage-raw-row cursor-pointer border-t border-border-subtle hover:bg-neutral-hover";
/** The button in a record's first cell that opens its raw lines from the keyboard; a click anywhere on the row
 *  reaches it too. */
export const RAW_ROW_TOGGLE = "usage-raw-toggle cursor-pointer rounded-sm text-left focus-ring-gap";
export const RAW_CELL = "py-1.5 pr-3 align-top whitespace-nowrap text-content-subtle";
export const RAW_CELL_WHERE = "max-w-[180px] truncate py-1.5 pr-3 align-top text-content-subtle";
export const RAW_CELL_NUMBER = "py-1.5 pr-3 align-top whitespace-nowrap text-right text-content";
export const RAW_MERGED = "ml-1 text-content-subtlest";
/** The expanded record: the whole row's width, its JSON in the app's own code block, scrolling sideways in it. */
export const RAW_DETAIL_CELL = "usage-raw-detail pb-2";
export const RAW_SHOW_ALL =
  "usage-raw-show-all mt-2 cursor-pointer rounded-sm type-caption text-content-accent hover:underline focus-ring-gap";

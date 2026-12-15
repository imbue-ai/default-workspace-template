/**
 * The provider chooser's own class strings: the layout and the few looks that
 * are genuinely particular to this flow.
 *
 * Everything with a shared recipe behind it is NOT here -- buttons come from
 * `components/Button`, text fields from `components/Input`, the panel frame from
 * `components/Modal`, the key picker from `components/menu`, colour from the
 * semantic utility layer and size from the `type-*` roles. What remains below is
 * the residue: the panel sizes, the row shapes the flow lists things in, and
 * the verdict screen.
 *
 * A note for anyone extending this: nothing here is exempt from the design
 * system. An earlier pass carried this flow's styling over wholesale from a
 * design prototype, which left it speaking a private vocabulary -- its own
 * button, its own input, its own scrim, its own stacking layers -- beside an app
 * that already had all four. If a look you need exists in `components/`, use it;
 * if it does not, add it there rather than here.
 */

import { LINK_IN_TEXT_CLASS } from "@imbue/workspace-ui/src/components/page";
import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { FIELD_ERROR_CLASS, FIELD_HELP_CLASS } from "@imbue/workspace-ui/src/components/Input";
import { MODAL_TITLE_CLASS } from "@imbue/workspace-ui/src/components/Modal";
import { popoverCardClass } from "@imbue/workspace-ui/src/components/popover";

/** The workspace's modal-card chrome (see MODAL_CARD_CLASS in components/Modal.ts) minus its
 *  fixed width and padding -- the panel carries the width and pads its own regions. */
export const MODAL = popoverCardClass(
  "overflow-hidden animate-[modal-card-in_var(--duration-slow)_var(--ease-emphasized)]",
);
/** The panel's frame.
 *
 *  ONE width for every screen, so drilling in and backing out never resizes the dialog
 *  sideways -- 460px, near the shared modal card's 420 (MODAL_CARD_CLASS), and wearing its
 *  `max-w-[90vw]` so a narrow viewport shrinks the panel rather than hanging it off the edge.
 *  Only HEIGHT is per-screen now; see `panelBody`.
 *
 *  Height is CONTENT-driven, not set: the overlay centers rather than stretches, the body has
 *  no height of its own, and the footer sits outside the scroll region -- so the panel is
 *  exactly header + content + footer until the content passes its screen's cap, at which point
 *  the body scrolls and the panel stops growing. */
export const PANEL = "flex w-[460px] max-w-[90vw] flex-col";

/** The body's shared part. Its ceiling comes from `panelBody`, because how much room a screen
 *  deserves is a fact about that screen. */
const BODY = "overflow-y-auto overscroll-contain px-4 pb-3 pt-1";

export type PanelScreen = "status" | "menu" | "form" | "chooser" | "laneTiles";

/** Each screen's body ceiling. Height is the axis that still varies: a confirmation is a
 *  sentence, a method list is a column of rows, and the lane list is the tallest thing the
 *  flow ever shows -- a method list has no business being as tall as the catalog.
 *
 *  Each is `min(px, vh)` so the tallest screen still fits a laptop; the lane rows' FLOOR is
 *  clamped the same way, or on a short viewport a floor above the ceiling would push the panel
 *  off the bottom of the screen. */
export function panelBody(screen: PanelScreen): string {
  return {
    status: `${BODY} max-h-[min(320px,60vh)]`,
    menu: `${BODY} max-h-[min(420px,62vh)]`,
    form: `${BODY} max-h-[min(480px,62vh)]`,
    // The lane rows, where the flow returns outside Add another AI, so they also keep a floor: a
    // panel that shrinks under the pointer on the way back reads as something having gone wrong.
    chooser: `${BODY} max-h-[min(560px,62vh)] min-h-[min(380px,45vh)]`,
    // The first run's Add another AI: no floor, which would only pad its tiles with white space.
    laneTiles: `${BODY} max-h-[min(560px,62vh)]`,
  }[screen];
}

export const HEADER = "flex items-center gap-1.5 px-4 pb-3 pt-3";
export const TITLE = MODAL_TITLE_CLASS;

export const ROW_STACK = "flex flex-col gap-2";
/** The first run's "Add another AI": its lanes as the provider page's tiles, two to a row past a phone's width. */
export const LANE_TILE_GRID = "grid grid-cols-1 gap-2 sm:grid-cols-2";

/** A lane row: the whole provider, as something to walk into. A card you press, because the row IS the
 *  affordance -- there is no other control on it. */
export const CHOOSER_ROW = cardClass({ interactive: true, extra: "flex w-full items-center gap-2 p-3" });
/** Reserved even when a lane has no mark, so every label lines up. */
export const CHOOSER_ROW_MARK = "flex w-11 shrink-0 items-center justify-center";
export const CHOOSER_ROW_TEXT = "min-w-0 flex-1";
export const CHOOSER_ROW_NAME = "block type-title text-content";
export const CHOOSER_ROW_BODY = "mt-0.5 block type-body text-content";
export const CHEVRON = "shrink-0 text-content-subtlest";

/** One sign-in method inside a lane. The chooser row's shape at one step less weight, since
 *  by here the provider is settled and only the method is in question. */
export const OPTION_ROW = `${CHOOSER_ROW} justify-between`;
export const OPTION_ROW_NAME = "type-label text-content";
export const OPTION_ROW_DESC = "mt-0.5 type-caption text-content-subtle";

export const SECTION_LABEL = "mb-3.5 type-label text-content-subtle";
/** The break above a section that is an aside to the one before it, with equal air on both
 *  sides so the rule reads as a gap rather than as the lid on what follows.
 *
 *  DASHED, where the card's own section rules are solid: a solid line would split the screen
 *  into two halves of equal standing, and the fallbacks under it are not that -- they are the
 *  footnote to a method the screen has already picked out. */
export const SECTION_BREAK = "mt-6 border-t border-dashed border-border pt-6";
export const LEAD = "mb-4 type-body text-content";
/** A link inside the lead. Where to GET the key, said in the sentence that explains the screen
 *  rather than promoted to a numbered step -- "go to a website if you have not already" is not
 *  half of a two-part procedure. */
export const LEAD_LINK = LINK_IN_TEXT_CLASS;
/** Something to do on the provider's side before the sign-in can work. Under the lead, in full
 *  colour rather than a hint's faint, because skipping it fails the sign-in. */
export const NOTE =
  "-mt-2 mb-4 type-caption text-content " +
  "[&_a]:text-content-accent [&_a]:underline [&_a]:underline-offset-2 [&_a]:hover:text-accent-hover " +
  "[&_a]:active:text-accent-pressed";

/** The right-hand end of the header: the harness line and the close button, as one group.
 *
 *  ONE `ml-auto`, on the pair. Giving each of them their own makes them fight: the first
 *  pushes the label right, the second pushes the button further still, and the label is left
 *  stranded in the gap between them. */
export const HEADER_END = "ml-auto flex shrink-0 items-center gap-4";
/** Which harness this sign-in will run on. Provider -> harness is fixed, so it is a fact the
 *  screen states rather than a control -- and helper size, not body, because it sits beside
 *  the heading as an aside rather than reading as a second title. */
export const RUNS_ON = "inline-flex shrink-0 items-baseline gap-1.5 type-caption";
export const RUNS_ON_PREFIX = "text-content-subtlest";
/** The harness is the fact worth reading here, so it carries the weight and the full contrast;
 *  "Runs on" is just the label in front of it. */
export const RUNS_ON_NAME = "font-bold text-content";

/** A step block, and the desaturation put on the one you are past. */
export const STEP = "mb-4 transition-all duration-slow ease-out";
export const STEP_LAST = "transition-all duration-slow ease-out";
export const STEP_DIMMED = "grayscale opacity-dimmed";
export const STEP_LABEL = "mb-2 flex items-center gap-2 type-label text-content";
export const STEP_NUM =
  "inline-flex size-4.5 items-center justify-center rounded-full bg-surface-primary-bold " +
  "type-caption font-medium text-content-on-primary";

export const FIELD_ROW = "flex items-center gap-2";

/** The screen's actions under the body, right-aligned. */
export const FOOTER = "px-4 pb-3 pt-3";
export const FOOTER_ROW = "flex flex-wrap justify-end gap-2";
/** The browser wait's two ways forward, side by side. */
export const RELAY_ACTIONS = "mt-4 flex flex-wrap gap-2";

/** Secondary prose under a field or step. */
export const HINT = FIELD_HELP_CLASS;
/** The same line saying what went wrong. */
export const HINT_ERROR = FIELD_ERROR_CLASS;
export const HINT_ACTION = `${LINK_IN_TEXT_CLASS} cursor-pointer rounded-sm`;

/** Shown when a clipboard write was refused, so the value is still reachable by hand. */
export const RAW_VALUE =
  "mt-2 select-all break-all rounded-md border border-border bg-surface-sunken p-2 " +
  "type-caption type-literal text-content";

/** The device flow's one-time code. Label weight in the literal face: legible enough to read aloud and retype, and
 *  level with the copy button beside it. */
export const CODE =
  "flex-1 rounded-md bg-surface-sunken p-2 text-center type-label type-literal text-content select-all";

/** verifying / success / error, one shape for all three.
 *
 *  The verdict reads as a label over its detail line rather than as a second title: the modal
 *  header already names the screen, so the verdict only has to state the outcome. */
export const STATUS = "flex flex-col items-center px-2 py-8 text-center";
const STATUS_DISC = "mb-3 flex size-12 items-center justify-center rounded-full";
export const STATUS_DISC_PENDING = STATUS_DISC;
export const STATUS_DISC_SUCCESS = `${STATUS_DISC} bg-surface-success text-content-success`;
export const STATUS_DISC_ERROR = `${STATUS_DISC} bg-surface-danger text-content-danger`;
export const STATUS_TITLE = "type-label text-content";
export const STATUS_DETAIL = "mt-1.5 max-w-[340px] type-body text-content-subtle";
/** The provider's own mark, under the success check -- so "signed in" names WHICH. */
export const STATUS_MARK = "mt-3 flex items-center justify-center gap-2 type-caption text-content-subtlest";

/** A signed-in account: the chooser row's frame without its affordances, because the row is a
 *  listed fact rather than somewhere to navigate. Its actions carry the interactivity. */
export const ACCOUNT_ROW = cardClass({ extra: "flex w-full items-center gap-2 p-3 text-left" });
/** The same row when the chooser was opened to pick an account: the whole row picks it, as a
 *  lane row walks into its lane, while its own actions stay on top and keep their clicks. The
 *  card's pressed states and its 2px-clear focus ring, worn for the pick target inside it. */
export const ACCOUNT_ROW_PICKABLE =
  `${ACCOUNT_ROW} relative transition-colors duration-base ease-out ` +
  "has-[.account-pick:enabled]:hover:bg-neutral-hover has-[.account-pick:enabled]:active:bg-neutral-pressed " +
  "has-[.account-pick:focus-visible]:outline-2 has-[.account-pick:focus-visible]:outline-offset-2 " +
  "has-[.account-pick:focus-visible]:outline-border-focused";
/** The pick target. Its `after` box stretches over the whole row, so a click anywhere on the
 *  row that is not one of the actions lands here. */
export const ACCOUNT_PICK =
  "account-pick flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left outline-none " +
  "after:absolute after:inset-0 after:rounded-xl after:content-[''] disabled:cursor-default";
/** Raises an action above the pick target's stretched box. */
export const ACCOUNT_ACTION = "relative";
export const ACCOUNT_NEUTRAL_NOTE = "shrink-0 type-caption text-content-subtle";
export const ACCOUNT_FAILING_NOTE = "shrink-0 type-caption text-content-danger";

/** On the root of a dialog the first run's provider page opens: the page fades into its own ground behind the
 *  dialog, in place of the workspace's scrim (`.first-run-dialog` in style.css). */
export const FIRST_RUN_DIALOG = "first-run-dialog";

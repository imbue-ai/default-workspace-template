/**
 * The model/provider menu's own class strings: what is left after the shared menu.
 *
 * The menu's frame, rows, divider, sheet and submenus are the workspace's `Menu`
 * (`components/menu`), so this menu behaves and dresses like the tab menu and the
 * rail's row menus. What lives here is the part no other menu has.
 *
 * Every colour, size and elevation below comes from the semantic utility layer,
 * the `type-*` roles and the shadow tokens. Tailwind v4 emits nothing for an
 * unknown utility, so a name this app does not define is a silent no-op;
 * `style-modules.test.ts` guards against that.
 *
 * Two utilities for the same property on one element are settled by the order
 * Tailwind emits them in, not the order the caller wrote them. Where a recipe
 * below could collide with one a caller adds, it takes the value as an argument
 * or leaves it to a wrapper rather than trusting the class string's order.
 */

import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { MENU_ROW_FOCUS, MENU_ROW_SLAB } from "@imbue/workspace-ui/src/components/menu";

// The menu
/** The menu and its submenus are one width: a submenu narrower than the menu it slides out of
 *  reads as a mistake at the seam where they meet. */
export const MENU_WIDTH = 300;

/** Show ten rows before the model list starts scrolling. Fewer and a long catalog reads as a
 *  keyhole; many more and the submenu is a wall. */
const SUBMENU_ROW_HEIGHT = 32;
const SUBMENU_VISIBLE_ROWS = 10;
/** The submenu card's border and vertical padding, above and below the rows. */
const SUBMENU_CHROME = 2 * (1 + 4);
/** The shared field's 34px plus `SEARCH_WRAP`'s `mb-1.5` under it. */
const SEARCH_FIELD_HEIGHT = 34 + 6;
export const MODEL_SUBMENU_MAX_HEIGHT =
  SUBMENU_CHROME + SUBMENU_VISIBLE_ROWS * SUBMENU_ROW_HEIGHT + SEARCH_FIELD_HEIGHT;

// The composer trigger
export const TRIGGER =
  "flex h-control-sm items-center gap-1 rounded-lg px-2 type-caption whitespace-nowrap focus-ring-gap " +
  "text-content-faint transition-colors duration-base ease-out hover:bg-neutral-hover hover:text-content-secondary " +
  "active:bg-neutral-pressed cursor-pointer disabled:cursor-not-allowed disabled:opacity-disabled";
/** The trigger's shape with nothing to open: a chat with no agent yet names its account. */
export const PROVISIONAL_CHIP =
  "flex h-control-sm items-center rounded-lg px-2 type-caption whitespace-nowrap text-content-faint";
/** The separators between the chip's parts, in the values' own faint colour. */
export const TRIGGER_DOT = "text-content-faint";

/** The "next" badge: the mark on whatever states the account this chat's next message switches
 *  to. One recipe wherever it is drawn, since it is one mark; each site adds its own spacing
 *  for the text it sits beside. */
export const NEXT_BADGE = badgeClass("neutral");

// The rows that are not plain rows
/** A row that holds a control rather than a value: the same height and padding as the shared
 *  row, without its highlight -- a slider is not something one picks. */
export const ROW_STATIC = "flex h-row items-center gap-2 px-3";
/** Labels sit at the values' own size, one colour step back -- the menu reads as a spec sheet. */
export const ROW_LABEL = "text-content-secondary";
export const ROW_VALUE_STATIC = "ml-auto flex items-center gap-2";
/** The disclosure arrow on a row that opens a chooser of its own rather than a submenu -- the
 *  shared menu draws its own on the rows it owns, and this is the same glyph at the same
 *  weight, so the two kinds of row read alike. */
export const ROW_CHEVRON = "shrink-0 text-content-faint";
/** Marks a row group as a tooltip host. */
export const ROW_WRAP = "group/conn relative";

// The effort slider
export const EFFORT_VALUE = "type-caption text-content";
/** Wraps the track so the level dots can be positioned over it; a bare slider gives no clue
 *  where the levels are. */
export const SLIDER_WRAP = "relative flex h-4 w-32 items-center";
/** Inset by half the thumb's width on each side, so the ticks span the thumb's real travel and
 *  every one of them is a position the ball lands on: a range input's thumb CENTER travels from
 *  `thumbWidth/2` to `width - thumbWidth/2`, never to the track's actual edges. */
export const SLIDER_TICKS = "pointer-events-none absolute inset-x-1.5 top-1/2 z-1";
/** A dot at each level, sitting ON the track (hence the container's `z-1`) rather than behind
 *  it: a 2px mark behind a 6px track is not a faint dot, it is no dot at all.
 *
 *  Placed by its CENTRE -- `left` at the level's own fraction of the thumb's travel, pulled back
 *  half its own width -- since laying the dots out with `justify-between` would space their
 *  BOXES, and at 2px wide the difference is half the dot.
 *
 *  The dot under the thumb is not drawn at all; see `effortRow`. */
const SLIDER_TICK_SHAPE = "absolute top-0 size-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full";
/** A dot below the thumb, over the filled part of the track: the surface colour, since what it
 *  is drawn on is the green rather than the track. */
export const SLIDER_TICK_ON_FILL = `${SLIDER_TICK_SHAPE} bg-surface-raised`;
/** A dot above the thumb, over the unfilled track. */
export const SLIDER_TICK_ON_TRACK = `${SLIDER_TICK_SHAPE} bg-content-secondary`;
/** The thumb is the switch's knob: the raised surface with the strong edge, so it is found at rest on a light
 *  track. */
export const SLIDER =
  "relative h-1.5 w-full cursor-pointer appearance-none rounded-full focus-ring-gap " +
  "disabled:cursor-not-allowed disabled:opacity-disabled " +
  "[&::-moz-range-thumb]:size-3 [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border " +
  "[&::-moz-range-thumb]:border-strong [&::-moz-range-thumb]:bg-surface-raised [&::-moz-range-thumb]:shadow-raised " +
  "[&::-webkit-slider-thumb]:size-3 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full " +
  "[&::-webkit-slider-thumb]:border [&::-webkit-slider-thumb]:border-strong " +
  "[&::-webkit-slider-thumb]:bg-surface-raised [&::-webkit-slider-thumb]:shadow-raised";

// The phone layout
/** The button at the composer's left that opens the card in the phone layout: as tall as the
 *  composer's one-line box, and lit while its card is up. */
export const SETTINGS_BUTTON =
  "flex h-touch w-10 shrink-0 items-center justify-center rounded-lg text-content-secondary transition-colors " +
  "duration-base ease-out hover:bg-neutral-hover hover:text-content active:bg-neutral-pressed focus-ring-gap " +
  "aria-expanded:bg-neutral-pressed aria-expanded:text-content cursor-pointer";
/** The effort segments' row: the label over the segments, since the levels side by side need
 *  the card's whole width. */
export const EFFORT_SEGMENTS_ROW = "flex flex-col items-stretch gap-2 px-3 pt-1 pb-2";
/** A segmented control's well and segments, dressed as the shared `SegmentedControl` (an outlined well, control
 *  text, the chosen one on the neutral subtle pair), at the widths this menu needs: a level per column across the
 *  phone card, and fixed-width choices that end a row. */
const SEGMENTS_WELL = "flex gap-0.5 rounded-md border border-default p-0.5";
const SEGMENT_SHAPE =
  `flex min-w-0 items-center justify-center rounded-sm type-control transition-colors duration-base ease-out ` +
  `${MENU_ROW_FOCUS} disabled:cursor-not-allowed disabled:opacity-disabled`;
const SEGMENT_OFF =
  "text-content-secondary hover:bg-neutral-hover hover:text-content active:bg-neutral-pressed cursor-pointer";
const SEGMENT_ON = "bg-neutral-subtle-surface text-neutral-subtle-content";
export const EFFORT_SEGMENTS = SEGMENTS_WELL;
const EFFORT_SEGMENT_SHAPE = `${SEGMENT_SHAPE} h-control-md flex-1`;
export const EFFORT_SEGMENT = `${EFFORT_SEGMENT_SHAPE} ${SEGMENT_OFF}`;
export const EFFORT_SEGMENT_ON = `${EFFORT_SEGMENT_SHAPE} ${SEGMENT_ON}`;

// The switch
/** The shared `Switch`'s look (28 by 16, the knob 2px in from either end), drawn as a picture inside a control that
 *  is the switch itself -- a row, or the Source view toggle with its label -- since a button cannot hold another.
 *  The track; its colour is `SWITCH_ON` / `SWITCH_OFF` below. */
export const SWITCH_TRACK =
  "relative inline-flex h-4 w-7 shrink-0 items-center rounded-full p-0.5 transition-colors duration-base ease-out";

/** The knob, already at the position `on` puts it in. */
export function switchKnobClass(on: boolean): string {
  return (
    "size-3 rounded-full bg-surface-raised shadow-raised transition-transform duration-base ease-out " +
    (on ? "translate-x-3" : "translate-x-0")
  );
}

export const SWITCH_ON = "bg-primary-surface";
export const SWITCH_OFF = "bg-(--border-strong)";

// The submenus' own content
/** The search field at the head of the model list. The wrapper positions the magnifier over the
 *  field's own left padding; the field itself is the shared `inputClass`, so its frame, focus
 *  ring and placeholder match every other text field in the workspace. The margin is BELOW it,
 *  separating it from the list it filters -- above it the submenu's own padding is the gap. */
export const SEARCH_WRAP = "relative mx-1.5 mb-1.5";
export const SEARCH_ICON = "pointer-events-none absolute left-2.5 top-1/2 z-(--layer-content) -translate-y-1/2 text-content-faint";
/** Room for the magnifier. */
export const SEARCH_INPUT_EXTRA = "py-0 pl-8";
/** The list under the search field, the part of the submenu that scrolls. A slim, always-visible
 *  track, because an overlay scrollbar that only appears mid-scroll says nothing about there
 *  being more until it is too late (the track's own rules are in style.css). */
export const SUBMENU_SCROLL = "model-submenu-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain";

/** The shared row shape for the rows this menu draws itself: the menu's own slab and focus
 *  ring (the reasoning for each part lives with them), and the selected row keeps a steady
 *  fill. */
const SUBMENU_ROW_SHAPE = `flex h-row items-center gap-1.5 ${MENU_ROW_SLAB} text-left ${MENU_ROW_FOCUS}`;
/** An ACCOUNT row reserves its right edge for the star, the rename pencil and the bin, which are
 *  positioned against the row's WRAPPER rather than the row, so they stay put while the
 *  highlight insets around them, and the provider name never reflows when they appear. 80px is
 *  the outermost of the three at its far edge (`right-15` plus its own 20px). Model rows carry
 *  only the tick and reserve nothing, or the reserve would truncate every model name for
 *  controls never drawn on them. */
const ACCOUNT_ROW_BASE = `${SUBMENU_ROW_SHAPE} pr-20`;
export const SUBMENU_ROW = `${SUBMENU_ROW_SHAPE} text-content hover:bg-neutral-hover active:bg-neutral-pressed cursor-pointer`;
export const SUBMENU_ROW_SELECTED = `${SUBMENU_ROW_SHAPE} bg-neutral-pressed text-content cursor-pointer`;
/** Lit from the WRAPPER, not the row button. The star, the pencil and the bin are SIBLINGS of
 *  that button, so a pointer on one of them is not on the row by CSS's reckoning -- and the
 *  row would drop its highlight at exactly the moment the pointer arrived at the controls that
 *  highlight had just revealed. */
export const ACCOUNT_ROW = `${ACCOUNT_ROW_BASE} text-content group-hover/conn:bg-neutral-hover active:bg-neutral-pressed cursor-pointer`;
export const ACCOUNT_ROW_SELECTED = `${ACCOUNT_ROW_BASE} bg-neutral-pressed text-content cursor-pointer`;
export const SUBMENU_ROW_NAME = "truncate";
export const SUBMENU_ROW_SUB = "type-caption text-content-faint";
/** The MODEL row's tick: the last thing in the row, pushed out by `ml-auto` and so landing on
 *  the row's own `px-2` padding edge -- which is where the account rows' pinned tick sits too,
 *  13px in from the submenu's edge, so the two lists' ticks share one line. Both ticks stand
 *  centred in the same 20x20 box the row's control buttons do, so every mark at a row's end
 *  shares a centre line however it is drawn. */
export const SUBMENU_CHECK = "ml-auto inline-flex h-5 w-5 shrink-0 items-center justify-center text-primary-surface";
/** The same tick on a row that also carries controls: pinned to the row's right edge as a
 *  SIBLING of the button, since buttons cannot nest.
 *
 *  It stands down while the row is hovered, so the controls can end flush with the row: what it
 *  says is still said by the row's own selected fill, and it comes straight back when the
 *  pointer leaves. */
export const SUBMENU_CHECK_PINNED =
  "pointer-events-none absolute right-3 top-1/2 inline-flex h-5 w-5 -translate-y-1/2 items-center " +
  "justify-center text-primary-surface group-hover/conn:hidden";
export const SUBMENU_EMPTY = "type-caption text-content-faint px-3 py-2";
/** "+ Add a provider" under the account list: the shared row, one colour step back. */
export const SUBMENU_ADD = `${SUBMENU_ROW_SHAPE} gap-2 text-content-secondary hover:bg-neutral-hover active:bg-neutral-pressed cursor-pointer`;

// The fast-mode submenu
/** A fast-mode row runs to two lines: what separates the modes is not their names but what each
 *  one does, and that line cannot ride the row's own. Hence the shared slab and focus ring with
 *  padding in place of the fixed height. Keep each line short enough to hold at `MENU_WIDTH`, so
 *  the rows stay one height.
 *
 *  No width of its own: the slab carries one, and a second beside it would put this row's
 *  trailing tick in a different lane from every other row's. */
const FAST_ROW_SHAPE = `flex items-center gap-1.5 py-1.5 ${MENU_ROW_SLAB} text-left ${MENU_ROW_FOCUS}`;
export const FAST_ROW = `${FAST_ROW_SHAPE} text-content hover:bg-neutral-hover active:bg-neutral-pressed cursor-pointer`;
export const FAST_ROW_SELECTED = `${FAST_ROW_SHAPE} bg-neutral-pressed text-content cursor-pointer`;
/** The mode and its sentence, stacked. `min-w-0` so the sentence wraps inside the row instead of
 *  widening it. */
export const FAST_ROW_TEXT = "flex min-w-0 flex-col";
export const FAST_ROW_DETAIL = "type-caption text-content-faint";
/** The turn-limit field's row. `whitespace-nowrap` because the words either side of the field
 *  are one sentence, and a menu row is one line. */
export const FAST_LIMIT_ROW = `fast-mode-limit ${ROW_STATIC} whitespace-nowrap text-content-secondary`;
/** The field's box. The width lives HERE rather than in the field's own `extra`, because the
 *  shared input recipe is already `w-full`; a box the field fills is the caller's either way. */
export const FAST_LIMIT_FIELD = "inline-flex w-[72px] shrink-0";
/** The steppers stay out. Chromium's user-agent sheet fades `::-webkit-inner-spin-button` to
 *  nothing until the field is hovered or focused, which leaves a number field looking like a
 *  text field; an author `opacity` outranks it.
 *
 *  Their margin, not the field's padding, is what holds the digits off them: the arrows are the
 *  last box in the content area and the number is right-aligned against them, so padding moves
 *  the pair together. */
export const FAST_LIMIT_INPUT_EXTRA =
  "fast-limit-input h-6 px-2 py-0 text-right type-body " +
  "[&::-webkit-inner-spin-button]:opacity-100 [&::-webkit-inner-spin-button]:ml-1.5";
/** "New chats start with" and the choices it can name, at the foot of the fast-mode and
 *  auto-compact submenus. Laid out like the limit row, so the settings under the choices read as
 *  a set; `whitespace-nowrap` because the label and the segments are one line. */
export const DEFAULT_ROW = `${ROW_STATIC} whitespace-nowrap`;
/** The default row's segments: the segmented control at its own size, which ends a row the height of the
 *  others, since a 24px segment in a 2px-padded, bordered well is 30px of the row's 32. A fixed width per segment,
 *  so the choices line up from row to row. */
export const DEFAULT_SEGMENTS = `${SEGMENTS_WELL} ml-auto shrink-0`;
const DEFAULT_SEGMENT_SHAPE = `${SEGMENT_SHAPE} h-6 w-10`;
export const DEFAULT_SEGMENT = `${DEFAULT_SEGMENT_SHAPE} ${SEGMENT_OFF}`;
export const DEFAULT_SEGMENT_ON = `${DEFAULT_SEGMENT_SHAPE} ${SEGMENT_ON}`;

/** The sign-out control: a SIBLING of the row button (buttons cannot nest), floated over the
 *  row's reserved right padding. It takes the row's LAST lane, the one the tick occupies at
 *  rest. */
export const ROW_TRASH =
  "absolute right-3 top-1/2 hidden h-5 w-5 -translate-y-1/2 cursor-pointer items-center " +
  "justify-center rounded-xs text-content-faint transition-colors duration-base ease-out hover:bg-neutral-hover " +
  "hover:text-danger-surface active:bg-neutral-pressed focus-ring-inside group-hover/conn:inline-flex";
/** The rename control: a SIBLING of the row button like the bin, one slot further in, so each
 *  control keeps its own lane and none of them ever displaces another. */
export const ROW_PENCIL =
  "absolute right-9 top-1/2 hidden h-5 w-5 -translate-y-1/2 cursor-pointer items-center " +
  "justify-center rounded-xs text-content-faint transition-colors duration-base ease-out hover:bg-neutral-hover " +
  "hover:text-content active:bg-neutral-pressed focus-ring-inside group-hover/conn:inline-flex";
/** The default toggle, in the outermost lane, shown on hover like the pencil and the bin. */
export const ROW_STAR =
  "absolute right-15 top-1/2 hidden h-5 w-5 -translate-y-1/2 cursor-pointer items-center " +
  "justify-center rounded-xs text-content-faint transition-colors duration-base ease-out hover:bg-neutral-hover " +
  "hover:text-content active:bg-neutral-pressed focus-ring-inside group-hover/conn:inline-flex";
/** The star of the account new chats open on: visible whether or not the row is hovered, since
 *  it is a fact about the account rather than a control that only matters under a pointer.
 *
 *  Its resting lane depends on whether the row also carries a tick: BESIDE the tick, one lane
 *  in, when there is one, and the last lane itself when there is not, so the row's marks always
 *  end flush with it. On hover it steps out to the control lane it shares with the pencil and
 *  the bin either way.
 *
 *  `fill-current` rather than the icon's own `filled`, which drops the stroke and so draws a
 *  star a stroke-width smaller all round than the outline beside it. */
export function rowStarPinnedClass(hasTick: boolean): string {
  return (
    `absolute ${hasTick ? "right-9" : "right-3"} group-hover/conn:right-15 top-1/2 inline-flex ` +
    "h-5 w-5 -translate-y-1/2 cursor-pointer items-center justify-center rounded-xs text-primary-surface " +
    "transition-colors duration-base ease-out hover:bg-neutral-hover hover:text-content active:bg-neutral-pressed " +
    "focus-ring-inside [&>svg]:fill-current"
  );
}
/** The row mid-rename: the field takes the whole row, since every control is hidden while it
 *  is up. The wrapper insets the bordered field from the card's full-bleed edges; the field
 *  keeps the row's height, so nothing shifts on the way in or out. */
export const ROW_RENAME_WRAP = `${ROW_WRAP} px-1.5`;
export const ROW_RENAME_INPUT =
  "h-row w-full rounded-lg border border-default bg-surface-raised px-2 type-body text-content focus-ring-edge";

/* No tooltip classes here: a CSS bubble inside the menu is clipped by the submenu's
 * `overflow-hidden`, and the menu and the submenu are fixed boxes that are each their own
 * stacking context, so a bubble in one cannot rise above the other. Rows spread
 * `hoverTooltipAttrs(...)` from `hoverTooltip.ts` instead: a single fixed bubble on <body>.
 */

import m from "mithril";
import { splitAttrs } from "./attrs";
import { icon as drawIcon, type IconName } from "./icons";

/* Button.
 * One button system: the class recipe (buttonClass) and the component that
 * carries it (Button).
 *
 * `m(Button, {...})` is the default way to make a button: it renders a real
 * <button type="button"> and passes every attr it doesn't consume (onclick,
 * disabled, title, aria-*, data-*) through to the element. Use buttonClass()
 * directly only where a component can't go: a non-button element that must
 * read as a button, or DOM built outside mithril.
 *
 * The Tailwind scanner reads utility names from the literals in this file
 * (base.css's `@source` covers every .ts file): keep every utility name a
 * contiguous literal -- never build one by string interpolation. */

export type ButtonVariant =
  | "primary"
  | "secondary"
  | "ghost"
  | "destructive"
  | "ghost-destructive"
  | "inverse"
  | "primary-inverse"
  | "secondary-inverse"
  | "ghost-inverse"
  | "quiet";

export interface ButtonOptions {
  /** 28px tall, 12px sides. */
  sm?: boolean;
  /** The smallest step, icon-only (20px box: a toast's close). Wins over `sm`; requires `icon`. */
  xs?: boolean;
  /** The touch target: 44px tall (a 44px square with `icon`), radius lg. For a control of the phone layout or a
   *  touch bar. Wins over `sm` and `xs`. `"auto"` keeps the button's own size and takes the touch target only
   *  inside a touch layout (under an ancestor carrying `data-touch`). */
  touch?: boolean | "auto";
  /** A ghost whose glyph turns danger under the pointer: a row's bin. Ghost only. */
  hoverTone?: "danger";
  icon?: boolean;
  /** The icon the label follows. The Button draws it (16px) and tightens its left side (10px, 8 when small), so
   *  the icon sits as far from the edge as the words do from theirs. `true` is for buttonClass() on an element
   *  that draws the icon itself. */
  iconStart?: IconName | boolean;
  /** The icon that follows the label (a menu trigger's chevron, a link out): drawn after it, with the right
   *  side tightened the same way. */
  iconEnd?: IconName | boolean;
  round?: boolean;
  /** Toggled on: the selected fill (the primary's lightest tint). An icon ghost with `selected` is the on/off
   *  toggle recipe. */
  selected?: boolean;
  /** The neutral pressed fill, held, for an on/off control whose "on" should not read as the primary: the
   *  composer's mic while it listens. Wins over `selected`. */
  pressed?: boolean;
  /** Non-interactive without `disabled`: resting look, default cursor, no hover/press. The element stays enabled so
   *  a hover tooltip can explain why; the component marks it aria-disabled for assistive tech. */
  readonly?: boolean;
  block?: boolean;
  extra?: string;
}

// The spec's button (docs/system/design-system.md): 36 tall (small 28, icon-only 20, touch 44), sides 14 (small 12), radius
// lg (md small, sm at 20), control text, centred on the line. Every property is emitted once, resolved in the builder: two utilities on one property
// tie-break by their order in the compiled bundle, not by class order.
const BTN_BASE =
  "btn inline-flex shrink-0 items-center justify-center gap-1.5 align-middle whitespace-nowrap " +
  "transition-[color,background-color,border-color] duration-base ease-out " +
  "disabled:opacity-disabled disabled:cursor-not-allowed";
// The box every variant but `quiet` has: control text, an edge, and the 1px press.
const BTN_BOXED = "type-control border not-disabled:not-aria-disabled:active:translate-y-px";
// The quiet variant: words that act, set in a line of text. No fill at any state, no box, and so no size: caption
// text that darkens a step on hover and another on press.
const BTN_QUIET =
  "type-caption rounded-sm p-0 focus-ring-gap bg-transparent text-content-subtlest not-disabled:not-aria-disabled:hover:text-content-subtle not-disabled:not-aria-disabled:active:text-content";

// Cursor and the aria-disabled treatment: an interactive button dims when a caller marks it aria-disabled, but a
// readonly one keeps its resting look -- readonly IS the aria-disabled state, worn deliberately and explained by a
// tooltip. The variants' hover and pressed fills are guarded off aria-disabled, so marking the element silences
// them; a readonly recipe also leaves them out, so an element that takes `buttonClass()` without the Button's
// aria-disabled stays still too.
const BTN_INTERACTIVE = "cursor-pointer aria-disabled:opacity-disabled aria-disabled:cursor-not-allowed";
const BTN_READONLY = "cursor-default";

// Hover and pressed are the colour's own computed states. A bordered button's focus ring takes its edge; a filled
// or bare one's stands 2px clear.
const BTN_VARIANTS: Record<Exclude<ButtonVariant, "quiet">, string> = {
  primary:
    "focus-ring-gap bg-surface-primary-bold text-content-on-primary border-transparent not-disabled:not-aria-disabled:hover:bg-primary-hover not-disabled:not-aria-disabled:active:bg-primary-pressed",
  secondary:
    "focus-ring-edge bg-surface-raised text-content border-border not-disabled:not-aria-disabled:hover:bg-neutral-hover not-disabled:not-aria-disabled:active:bg-neutral-pressed",
  ghost:
    "focus-ring-gap bg-transparent text-content-subtle border-transparent not-disabled:not-aria-disabled:hover:bg-neutral-hover not-disabled:not-aria-disabled:hover:text-content not-disabled:not-aria-disabled:active:bg-neutral-pressed",
  destructive:
    "focus-ring-gap bg-surface-danger-bold text-content-inverse border-transparent not-disabled:not-aria-disabled:hover:bg-danger-hover not-disabled:not-aria-disabled:active:bg-danger-pressed",
  "ghost-destructive":
    "focus-ring-gap bg-transparent text-content-danger border-transparent not-disabled:not-aria-disabled:hover:bg-neutral-hover not-disabled:not-aria-disabled:active:bg-neutral-pressed",
  // A solid neutral: the composer's stop, a dark action on a light page.
  inverse:
    "focus-ring-gap bg-surface-inverse text-content-inverse border-transparent not-disabled:not-aria-disabled:hover:bg-inverse-hover not-disabled:not-aria-disabled:active:bg-inverse-pressed",
  // The primary and secondary of a dark surface (a toast, a dark cover), where the workspace colour may not read: a
  // light fill in the inverse surface's text colour, and an edge in its subtle text colour. The focus ring takes the
  // surface's text colour, as the ghost's does.
  "primary-inverse":
    "focus-ring-gap [--focus-color:var(--color-content-inverse)] bg-surface text-content border-transparent not-disabled:not-aria-disabled:hover:bg-neutral-hover not-disabled:not-aria-disabled:active:bg-neutral-pressed",
  "secondary-inverse":
    "focus-ring-edge [--focus-color:var(--color-content-inverse)] bg-transparent text-content-inverse border-content-inverse-subtle not-disabled:not-aria-disabled:hover:bg-inverse-hover not-disabled:not-aria-disabled:active:bg-inverse-pressed",
  // Bare, for controls on a dark surface (the lightbox's scrim): the inverse family's text and states.
  // On the dark toast the ring takes the toast's text colour, which reads there where the primary may not.
  "ghost-inverse":
    "focus-ring-gap [--focus-color:var(--color-content-inverse)] bg-transparent text-content-inverse-subtle border-transparent not-disabled:not-aria-disabled:hover:bg-inverse-hover not-disabled:not-aria-disabled:hover:text-content-inverse not-disabled:not-aria-disabled:active:bg-inverse-pressed",
};

// The selected palette replaces the variant's colours outright -- the builder resolves the conflict in code instead
// of leaning on the cascade. Exported for the one decorative copy of a selected control (the fast-mode modal's
// inline illustration), so its tint cannot drift from the real thing. No edge: the fill alone says "on".
export const BTN_SELECTED = "focus-ring-gap bg-surface-selected text-content border-transparent";
// The neutral counterpart: the ghost variant's own pressed fill, held.
export const BTN_PRESSED = "focus-ring-gap bg-neutral-pressed text-content border-transparent";
// The ghost with `hoverTone: "danger"`: the same fills, the hover's text in the danger colour.
const BTN_GHOST_DANGER_HOVER =
  "focus-ring-gap bg-transparent text-content-subtle border-transparent not-disabled:not-aria-disabled:hover:bg-neutral-hover not-disabled:not-aria-disabled:hover:text-content-danger not-disabled:not-aria-disabled:active:bg-neutral-pressed";

const STATE_GUARD = "not-disabled:not-aria-disabled:";

/** The recipe without its hover and pressed states. */
function withoutStates(recipe: string): string {
  return recipe
    .split(" ")
    .filter((utility) => !utility.startsWith(STATE_GUARD))
    .join(" ");
}

export function buttonClass(variant: ButtonVariant = "secondary", options: ButtonOptions = {}): string {
  const {
    sm = false,
    xs = false,
    touch = false,
    icon = false,
    iconStart = false,
    iconEnd = false,
    round = false,
    selected = false,
    pressed = false,
    readonly = false,
    block = false,
    hoverTone,
    extra = "",
  } = options;
  const isTouch = touch === true;
  if (xs && !icon) {
    throw new Error("buttonClass: xs is an icon-only size (pass icon: true)");
  }
  // `btn--<variant>` is a bare marker like `btn` (tests find "the primary button" by it) -- interpolating it is
  // fine because it is not a utility the scanner needs to see.
  const lead = [BTN_BASE, readonly ? BTN_READONLY : BTN_INTERACTIVE, `btn--${variant}`];
  const tail: string[] = [];
  if (block) tail.push("w-full");
  if (extra !== "") tail.push(extra);
  if (variant === "quiet") return [...lead, readonly ? withoutStates(BTN_QUIET) : BTN_QUIET, ...tail].join(" ");
  const size = icon
    ? isTouch
      ? "size-control-touch p-0"
      : xs
        ? "size-control-xs p-0"
        : sm
          ? "size-control-sm p-0"
          : "size-control-md p-0"
    : isTouch
      ? "h-control-touch px-3.5"
      : sm
        ? "h-control-sm px-3"
        : "h-control-md px-3.5";
  const sized = [size];
  if (iconStart !== false && !icon) sized.push(sm && !isTouch ? "pl-2" : "pl-2.5");
  if (iconEnd !== false && !icon) sized.push(sm && !isTouch ? "pr-2" : "pr-2.5");
  // The corner steps down with the height: 44 and 36 lg, 28 md, 20 sm.
  sized.push(round ? "rounded-full" : isTouch ? "rounded-lg" : xs ? "rounded-sm" : sm ? "rounded-md" : "rounded-lg");
  if (touch === "auto") {
    if (icon) {
      sized.push("in-data-touch:size-control-touch");
    } else {
      // Each side on its own, so a side tightened for its icon stays tightened at the touch size.
      sized.push("in-data-touch:h-control-touch");
      sized.push(iconStart !== false ? "in-data-touch:pl-2.5" : "in-data-touch:pl-3.5");
      sized.push(iconEnd !== false ? "in-data-touch:pr-2.5" : "in-data-touch:pr-3.5");
    }
    if (!round) sized.push("in-data-touch:rounded-lg");
  }
  const colours = pressed
    ? BTN_PRESSED
    : selected
      ? BTN_SELECTED
      : variant === "ghost" && hoverTone === "danger"
        ? BTN_GHOST_DANGER_HOVER
        : BTN_VARIANTS[variant];
  const boxed = [BTN_BOXED, ...sized, colours].join(" ");
  return [...lead, readonly ? withoutStates(boxed) : boxed, ...tail].join(" ");
}

/** The contract part a button is (docs/system/blueprint/workspace-themes/, section 4.2), for an element that
 *  takes `buttonClass()` without being a `Button`. */
export function buttonPartAttrs(
  variant: ButtonVariant,
  isIcon: boolean,
): { readonly "data-part": "button"; readonly "data-variant": ButtonVariant; readonly "data-shape": "icon" | "text" } {
  return { "data-part": "button", "data-variant": variant, "data-shape": isIcon ? "icon" : "text" };
}

interface ButtonAttrs extends m.Attributes, ButtonOptions {
  variant?: ButtonVariant;
}

const OWN_KEYS = [
  "variant",
  "sm",
  "xs",
  "touch",
  "icon",
  "iconStart",
  "iconEnd",
  "round",
  "selected",
  "pressed",
  "readonly",
  "block",
  "hoverTone",
  "extra",
] as const;

export function Button(): m.Component<ButtonAttrs> {
  return {
    view(vnode) {
      const {
        variant = "secondary",
        sm,
        xs,
        touch,
        icon,
        iconStart,
        iconEnd,
        round,
        selected,
        pressed,
        readonly,
        block,
        hoverTone,
        extra,
      } = vnode.attrs;
      // The passthrough spread comes after `type` (so a caller can still opt
      // into type="submit" if a form ever appears) and after the readonly
      // aria-disabled default (so an explicit caller value wins).
      return m(
        "button",
        {
          type: "button",
          class: buttonClass(variant, {
            sm,
            xs,
            touch,
            icon,
            iconStart,
            iconEnd,
            round,
            selected,
            pressed,
            readonly,
            block,
            hoverTone,
            extra,
          }),
          // A quiet button is words in a line, not the push button a theme dresses, so it carries no part.
          ...(variant === "quiet" ? null : buttonPartAttrs(variant, icon === true)),
          ...(readonly === true ? { "aria-disabled": "true" } : null),
          ...splitAttrs(vnode.attrs, OWN_KEYS),
        },
        typeof iconStart === "string" || typeof iconEnd === "string"
          ? [
              typeof iconStart === "string" ? m.trust(drawIcon(iconStart, { size: 16 })) : null,
              vnode.children,
              typeof iconEnd === "string" ? m.trust(drawIcon(iconEnd, { size: 16 })) : null,
            ]
          : vnode.children,
      );
    },
  };
}

/* Input.
 * One text-field style for <input> / <textarea>. Options: mono (id/token-like
 * fields), withAction (reserves room for a trailing inline action button),
 * extra. Text fields are always focus-visible, so the ring also shows on
 * click. Genuinely special fields stay bespoke.
 *
 * A class builder, not a component, on purpose: the recipe spans two element
 * types that differ in their attribute surface, and there is no invariant a
 * wrapper would enforce -- a component would be an `as:` prop and ceremony.
 * Revisit if text fields multiply the way buttons did.
 *
 * The leading `input` class is a bare marker (no styling): a hook for tests,
 * for any contextual stylesheet rule, and for the inspector. The Tailwind
 * scanner reads utility names from the literals in this file: keep every
 * utility name a contiguous literal. */

export interface InputOptions {
  /** A literal value (a key, a path, an id): the mono face. */
  mono?: boolean;
  /** A <textarea>: grows with its rows instead of the field's one-line height. */
  multiline?: boolean;
  withAction?: boolean;
  /** A name edited where it stands (a row being renamed): no height of its own, 4px sides and the sm corner, so
   *  the row keeps its size. Sets aside `multiline` and `withAction`. */
  inline?: boolean;
  /** With `inline`: caption text, for a name set smaller than the body. */
  compact?: boolean;
  /** With `inline`: no width of its own, so `extra` can give it one (`w-36`). */
  fit?: boolean;
  extra?: string;
}

// The spec's field: 36 tall, sides 12, text centred by the height (never by padding), body text, radius lg, the
// default edge darkening on hover. Focus takes the edge; an invalid field's edge and ring are red.
const INPUT_BASE =
  "input block w-full px-3 type-body text-content placeholder:text-content-subtlest " +
  "bg-surface-raised border border-border rounded-lg focus-ring-edge " +
  "transition-[border-color] duration-base ease-out " +
  "not-disabled:hover:border-border-strong aria-invalid:border-border-danger aria-invalid:hover:border-border-danger " +
  "disabled:opacity-disabled disabled:cursor-not-allowed";
const SINGLE_LINE_CLASS = "h-control-md";
const MULTILINE_CLASS = "min-h-control-md py-1.5";
const INLINE_INPUT =
  "input block min-w-0 px-1 text-content placeholder:text-content-subtlest " +
  "bg-surface-raised border border-border rounded-sm focus-ring-edge " +
  "aria-invalid:border-border-danger disabled:opacity-disabled disabled:cursor-not-allowed";

export function inputClass(options: InputOptions = {}): string {
  const {
    mono = false,
    multiline = false,
    withAction = false,
    inline = false,
    compact = false,
    fit = false,
    extra = "",
  } = options;
  const parts = inline
    ? [INLINE_INPUT, compact ? "type-caption" : "type-body"]
    : [INPUT_BASE, multiline ? MULTILINE_CLASS : SINGLE_LINE_CLASS];
  if (inline && !fit) parts.push("w-full");
  if (mono) parts.push("type-literal");
  if (withAction && !inline) parts.push("pr-16");
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

export interface FieldShellOptions {
  /** The danger edge and ring, for a shell whose input is invalid. */
  invalid?: boolean;
  /** 44px tall, for the phone layout or a touch bar. */
  touch?: boolean;
  /** A shell around a field that grows with its lines: at least the control's height, its own 6px above and
   *  below, and what stands beside the field (a leading mark, trailing buttons) held to the bottom line. */
  multiline?: boolean;
  /** Wears the focus ring whether or not anything inside has focus: a field whose list is open. */
  open?: boolean;
  extra?: string;
}

const FIELD_SHELL =
  "field-shell flex gap-2 px-3 text-content bg-surface-raised border rounded-lg " +
  "transition-[border-color] duration-base ease-out focus-within:outline-2 focus-within:-outline-offset-1 " +
  "has-disabled:opacity-disabled";
const FIELD_SHELL_VALID = "border-border hover:border-border-strong focus-within:outline-border-focused";
const FIELD_SHELL_INVALID = "border-border-danger focus-within:outline-border-danger";
const FIELD_SHELL_OPEN = "outline-2 -outline-offset-1 outline-border-focused";

/** A field that holds more than its input (a leading glyph, a trailing button, chips): the wrapper wears the
 *  field's edge, surface and corner, and takes the focus ring while anything inside it has focus. The input inside
 *  is `BARE_INPUT_CLASS`. */
export function fieldShellClass(options: FieldShellOptions = {}): string {
  const { invalid = false, touch = false, multiline = false, open = false, extra = "" } = options;
  const parts = [
    FIELD_SHELL,
    multiline
      ? touch
        ? "min-h-control-touch items-end py-1.5"
        : "min-h-control-md items-end py-1.5"
      : touch
        ? "h-control-touch items-center"
        : "h-control-md items-center",
    invalid ? FIELD_SHELL_INVALID : FIELD_SHELL_VALID,
  ];
  if (open) parts.push(FIELD_SHELL_OPEN);
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

/** The input inside a `fieldShellClass` wrapper: the field's text and placeholder, and nothing of its own to draw. */
export const BARE_INPUT_CLASS =
  "min-w-0 flex-1 bg-transparent type-body text-content outline-none placeholder:text-content-subtlest";

/** The line under a field that says what is wrong with its value. */
export const FIELD_ERROR_CLASS = "type-caption mt-1 text-content-danger";
/** The line under a field that says what it is for. */
export const FIELD_HELP_CLASS = "type-caption mt-1 text-content-subtle";

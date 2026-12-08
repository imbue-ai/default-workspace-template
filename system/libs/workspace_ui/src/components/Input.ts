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

export function inputClass(options: InputOptions = {}): string {
  const { mono = false, multiline = false, withAction = false, extra = "" } = options;
  const parts = [INPUT_BASE, multiline ? MULTILINE_CLASS : SINGLE_LINE_CLASS];
  if (mono) parts.push("type-literal");
  if (withAction) parts.push("pr-16");
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

import m from "mithril";
import { icon } from "./icons";
import { splitAttrs } from "./attrs";
import { CHECKBOX_PART } from "../themes/parts";

/* Checkbox (docs/system/design-system.md): 16 square, a 4px corner of its own, the strong edge while empty, the primary once
 * ticked, with a 12px tick in the primary's text colour. A real <input type="checkbox"> drawn over, so it keeps
 * the browser's keyboard and form behaviour; its focus ring stands 2px clear.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal. */

const BOX_CLASS = "checkbox relative inline-flex size-icon shrink-0 items-center justify-center";
const INPUT_CLASS =
  "peer absolute inset-0 m-0 size-icon cursor-pointer appearance-none rounded-[4px] border transition-colors " +
  "duration-base ease-out focus-ring-gap disabled:cursor-not-allowed disabled:opacity-disabled";
const INPUT_EMPTY_CLASS = "border-border-strong bg-surface-raised hover:bg-neutral-hover";
const INPUT_TICKED_CLASS = "border-transparent bg-surface-primary-bold hover:bg-primary-hover";
const TICK_CLASS = "pointer-events-none relative flex text-content-on-primary";

export interface CheckboxAttrs extends m.Attributes {
  checked: boolean;
  onchange: (event: Event) => void;
}

/** The checkbox; every attr it doesn't take (disabled, aria-label, id, name) goes to the <input>. */
export function Checkbox(): m.Component<CheckboxAttrs> {
  return {
    view({ attrs }) {
      const rest = splitAttrs(attrs, ["checked", "onchange", "class"] as const);
      return m("span", { class: BOX_CLASS, ...CHECKBOX_PART }, [
        m("input", {
          type: "checkbox",
          checked: attrs.checked,
          onchange: attrs.onchange,
          class: `${INPUT_CLASS} ${attrs.checked ? INPUT_TICKED_CLASS : INPUT_EMPTY_CLASS}`,
          ...rest,
        }),
        attrs.checked ? m("span", { class: TICK_CLASS }, m.trust(icon("check", { size: 12, strokeWidth: 3 }))) : null,
      ]);
    },
  };
}

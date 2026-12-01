import m from "mithril";
import { splitAttrs } from "./attrs";
import { SWITCH_PART } from "../themes/parts";

/* Switch: an on/off that takes effect at once (a setting), where a checkbox is a choice to submit. 28 by 16, a
 * round track on the strong edge's colour while off and the primary while on, its knob the raised surface.
 * A real <button role="switch"> with aria-checked, so it reads and keys like one; its focus ring stands 2px clear.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal. */

const TRACK_CLASS =
  "switch relative inline-flex h-4 w-7 shrink-0 cursor-pointer items-center rounded-full p-0.5 transition-colors " +
  "duration-base ease-out focus-ring-gap disabled:cursor-not-allowed disabled:opacity-disabled";
const TRACK_OFF_CLASS = "bg-(--border-strong)";
const TRACK_ON_CLASS = "bg-primary-surface hover:bg-primary-hover";
const KNOB_CLASS = "size-3 rounded-full bg-surface-raised shadow-raised transition-transform duration-base ease-out";

export interface SwitchAttrs extends m.Attributes {
  checked: boolean;
  onchange: (checked: boolean) => void;
}

export function Switch(): m.Component<SwitchAttrs> {
  return {
    view({ attrs }) {
      const rest = splitAttrs(attrs, ["checked", "onchange", "class"] as const);
      return m(
        "button",
        {
          type: "button",
          role: "switch",
          "aria-checked": attrs.checked ? "true" : "false",
          ...SWITCH_PART,
          class: `${TRACK_CLASS} ${attrs.checked ? TRACK_ON_CLASS : TRACK_OFF_CLASS}`,
          onclick: () => attrs.onchange(!attrs.checked),
          ...rest,
        },
        m("span", { class: `${KNOB_CLASS} ${attrs.checked ? "translate-x-3" : "translate-x-0"}` }),
      );
    },
  };
}

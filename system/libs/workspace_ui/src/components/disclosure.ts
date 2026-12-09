/* Disclosure: a row that opens what is under it, and the chevron that says which way it is. The chevron points
 * right while closed and turns down as it opens. Keep every utility name a contiguous literal. */

import m from "mithril";
import { icon } from "./icons";

/** The trigger of a disclosure: a full-width quiet row, its chevron and label side by side. Put `aria-expanded` on
 *  the element. */
export const DISCLOSURE_TRIGGER_CLASS =
  "flex w-full cursor-pointer items-center gap-1 rounded-md text-left text-content-subtle transition-colors " +
  "duration-base ease-out hover:text-content focus-ring-inside";

const CHEVRON_CLASS = "inline-flex shrink-0 transition-transform duration-base ease-out";

export interface DisclosureChevronOptions {
  /** The glyph's side in px, on the icon scale. Default 14. */
  size?: 12 | 14 | 16;
  extra?: string;
}

export function disclosureChevron(expanded: boolean, options: DisclosureChevronOptions = {}): m.Vnode {
  const parts = [CHEVRON_CLASS];
  if (expanded) parts.push("rotate-90");
  if (options.extra !== undefined && options.extra !== "") parts.push(options.extra);
  return m(
    "span",
    { class: parts.join(" "), "aria-hidden": "true", "data-disclosure-chevron": expanded ? "open" : "closed" },
    m.trust(icon("chevron-right", { size: options.size ?? 14 })),
  );
}

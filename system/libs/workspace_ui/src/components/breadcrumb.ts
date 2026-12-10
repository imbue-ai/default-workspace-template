/* Breadcrumb: the trail from the top of a place to where the page is. Each step back is a small ghost button; the
 * last crumb is where you are, in bold, and leads nowhere. Chevrons stand between them. A `trail` is the way back
 * alone, for a page whose own title stands right under it. Keep every utility name a
 * contiguous literal. */

import m from "mithril";
import { buttonClass } from "./Button";
import { icon } from "./icons";

export interface Crumb {
  label: m.Children;
  /** Where the crumb leads; a crumb with neither this nor `onclick` is plain text. */
  href?: string;
  onclick?: (event: MouseEvent) => void;
  /** Where the page is. Default: the last crumb. */
  current?: boolean;
  /** Attributes for the crumb's own element (a drop target's handlers, a data attribute). */
  attrs?: m.Attributes;
}

export interface BreadcrumbOptions {
  /** What the trail is, for assistive tech. Default "Breadcrumb". */
  label?: string;
  /** Only the steps back: no crumb is where the page is. */
  trail?: boolean;
  /** Classes for the list. */
  extra?: string;
  /** Classes for the `<nav>` around it (a scroll strip, a negative margin that lines the first crumb up). */
  navExtra?: string;
}

/** The crumb's own attributes, with its classes added to the recipe's instead of replacing them. */
function withRecipe(recipe: string, attrs: m.Attributes | undefined): m.Attributes {
  if (attrs === undefined) return { class: recipe };
  const { class: own, className, ...rest } = attrs;
  const more = [own, className].filter((value) => typeof value === "string" && value !== "").join(" ");
  return { ...rest, class: more === "" ? recipe : `${recipe} ${more}` };
}

const LIST_CLASS = "breadcrumb flex min-w-0 items-center";
const ITEM_CLASS = "flex min-w-0 items-center";
const SEPARATOR_CLASS = "inline-flex shrink-0 text-content-subtlest";
// Tighter sides than a button standing alone: the chevrons already part the crumbs.
// A button holds its width; a crumb gives way, so a long name is cut short where the trail runs out of room.
const LINK_CLASS = buttonClass("ghost", { sm: true, extra: "min-w-0 shrink! px-1.5!" });
const PLAIN_CLASS = "min-w-0 truncate px-1.5 type-control text-content-subtle";
const CURRENT_CLASS = "min-w-0 truncate px-1.5 type-control font-bold text-content";

export function breadcrumb(crumbs: readonly Crumb[], options: BreadcrumbOptions = {}): m.Vnode {
  const isTrail = options.trail === true;
  const hasMarked = crumbs.some((crumb) => crumb.current === true);
  const navClass =
    options.navExtra === undefined || options.navExtra === "" ? "min-w-0" : `min-w-0 ${options.navExtra}`;
  const listClass =
    options.extra === undefined || options.extra === "" ? LIST_CLASS : `${LIST_CLASS} ${options.extra}`;
  return m(
    "nav",
    { "aria-label": options.label ?? "Breadcrumb", class: navClass },
    m(
      "ol",
      { class: listClass },
      crumbs.map((crumb, index) => {
        const isCurrent = !isTrail && (hasMarked ? crumb.current === true : index === crumbs.length - 1);
        const label = m("span", { class: "truncate" }, crumb.label);
        const body = isCurrent
          ? m(
              "span",
              { "aria-current": "page", "data-crumb": "current", ...withRecipe(CURRENT_CLASS, crumb.attrs) },
              label,
            )
          : crumb.href !== undefined
            ? m(
                "a",
                { href: crumb.href, onclick: crumb.onclick, "data-crumb": "", ...withRecipe(LINK_CLASS, crumb.attrs) },
                label,
              )
            : crumb.onclick !== undefined
              ? m(
                  "button",
                  { type: "button", onclick: crumb.onclick, "data-crumb": "", ...withRecipe(LINK_CLASS, crumb.attrs) },
                  label,
                )
              : m("span", { "data-crumb": "", ...withRecipe(PLAIN_CLASS, crumb.attrs) }, label);
        return m("li", { class: ITEM_CLASS }, [
          index === 0
            ? null
            : m(
                "span",
                { class: SEPARATOR_CLASS, "aria-hidden": "true" },
                m.trust(icon("chevron-right", { size: 16 })),
              ),
          body,
        ]);
      }),
    ),
  );
}

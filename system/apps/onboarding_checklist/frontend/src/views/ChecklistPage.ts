/**
 * The Onboarding checklist page: a plain, compact list of the items in order, one row each. A done item's mark is
 * a filled circle holding a check, and its words are crossed off; an item that turns done while the page is open
 * has its check pop in (not under reduced motion). A row whose pointer can be shown here is a button, and a click
 * shows the pointer whether or not the item is done; a row whose pointer cannot be shown is listed plain. The page
 * is its own scroller, since the shared base styles pin the body to the viewport, and its content is a box of its
 * own, whose height the page reports so the shell can fit a window to it.
 * Markers the tests use: ``data-checklist-content``, ``data-checklist-item`` (the item's id), ``data-done``,
 * ``data-checklist-check``, ``data-checklist-label``.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ChecklistItem } from "../models/ChecklistItems";
import { isPointerAvailable } from "../models/pointers";

/** What the page reports to the shell as its window's title. */
export const PAGE_TITLE = "Onboarding checklist";

/** The attribute on the box that holds the list, whose height is what the page needs. */
export const CONTENT_ATTRIBUTE = "data-checklist-content";

const CHECK_GLYPH_SIZE = 11;
const ROW_CLASS = "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left type-body";

export interface ChecklistPageAttrs {
  /** The items in order; null until they have been read. */
  readonly items: readonly ChecklistItem[] | null;
  /** Whether a chrome stands above the page that draws coach marks on its own controls. */
  readonly showsCoachMarks: boolean;
  /** Show the pointer of the item with this id. */
  readonly onPick: (itemId: string) => void;
}

/** The mark at the head of a row: a filled circle holding a check for a done item, an empty circle otherwise. A
 *  check that ``pops`` plays its entrance. */
function checkMark(isDone: boolean, pops: boolean): m.Vnode {
  return m(
    "span",
    {
      "aria-hidden": "true",
      "data-checklist-check": "",
      class:
        "flex size-4 shrink-0 items-center justify-center rounded-full border " +
        (isDone ? "border-success bg-success text-on-accent" : "border-strong"),
    },
    isDone
      ? m(
          "span",
          { class: pops ? "checklist-check-pop flex" : "flex" },
          m.trust(icon("check", { size: CHECK_GLYPH_SIZE })),
        )
      : null,
  );
}

function itemRow(item: ChecklistItem, attrs: ChecklistPageAttrs, pops: boolean): m.Vnode {
  const content = [
    checkMark(item.isDone, pops),
    m(
      "span",
      {
        "data-checklist-label": "",
        class: "min-w-0 flex-1 " + (item.isDone ? "text-secondary line-through" : "text-primary"),
      },
      item.label,
    ),
  ];
  const marks = { "data-checklist-item": item.id, "data-done": item.isDone ? "true" : "false" };
  if (!isPointerAvailable(item.id, attrs.showsCoachMarks)) {
    return m("li", { key: item.id }, m("div", { ...marks, class: ROW_CLASS }, content));
  }
  return m(
    "li",
    { key: item.id },
    m(
      "button",
      {
        ...marks,
        type: "button",
        class: `${ROW_CLASS} cursor-pointer hover:bg-fill-hover`,
        onclick: () => attrs.onPick(item.id),
      },
      content,
    ),
  );
}

export function ChecklistPage(): m.Component<ChecklistPageAttrs> {
  // The items this page has shown not done: one of them turning done pops its check in, which an item that was
  // already done when the page loaded does not.
  const seenNotDone = new Set<string>();
  return {
    view(vnode) {
      const { items } = vnode.attrs;
      const rows =
        items === null
          ? null
          : items.map((item) => {
              if (!item.isDone) seenNotDone.add(item.id);
              return itemRow(item, vnode.attrs, item.isDone && seenNotDone.has(item.id));
            });
      return m(
        "div",
        { class: "onboarding-checklist-page h-svh w-full overflow-y-auto bg-surface" },
        m(
          "div",
          { [CONTENT_ATTRIBUTE]: "", class: "px-2 pt-0.5 pb-2" },
          rows === null ? null : m("ul", { class: "m-0 flex list-none flex-col gap-0.5 p-0" }, rows),
        ),
      );
    },
  };
}

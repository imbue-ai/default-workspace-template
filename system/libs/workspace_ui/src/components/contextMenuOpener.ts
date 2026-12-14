/**
 * The element menu's opener for a Mithril page: the ``open`` that ``installElementContextMenu``
 * takes, backed by the shared Menu so the page's element menu looks like every other menu on
 * the page. The menu portals to <body> through its own render root, so the page's mounted tree
 * needs no slot for it; the owner disposes it when the page goes.
 */

import m from "mithril";

import type { ContextMenuPoint } from "../context_menu";
import type { ContextMenuRow, ContextMenuSubmenuChildRow } from "../context_menu_rows";
import { anchorForPoint } from "../menu-position";
import { createMenu, type Menu, type MenuRow } from "./menu";

/** The shared Menu's row kinds the element menu leaves out on purpose: each holds a Mithril view, a value with
 *  nothing to pick, or a section's label over rows, none of which a right-click menu's rows need. */
type MenuOnlyRowKind = "value" | "custom" | "section" | "header";

type MustBeNever<Kind extends never> = Kind;

/** Fails the build when the shared Menu gains a row kind the element menu neither takes nor names above, so a new
 *  kind is given to every app's right-click menu, or left out, by decision. */
export type UnplacedMenuRowKind = MustBeNever<Exclude<MenuRow["kind"], ContextMenuRow["kind"] | MenuOnlyRowKind>>;

function closingOnToggle(row: ContextMenuSubmenuChildRow, close: () => void): ContextMenuSubmenuChildRow {
  if (row.kind !== "check") return row;
  return {
    ...row,
    onToggle: () => {
      row.onToggle();
      close();
    },
  };
}

/**
 * The element menu's rows as the shared Menu takes them for a right-click menu. A check row's pick closes the menu
 * here, as it does in the framework-free renderer: the shared Menu's own check row stays up for another toggle,
 * which a page without the framework cannot offer, and which rows captured at the right-click would answer with
 * the mark they were captured with.
 */
export function menuRowsOfContextMenu(rows: readonly ContextMenuRow[], close: () => void): MenuRow[] {
  return rows.map((row) =>
    row.kind === "submenu"
      ? { ...row, rows: () => row.rows().map((child) => closingOnToggle(child, close)) }
      : closingOnToggle(row, close),
  );
}

export interface ContextMenuOpener {
  /** What ``installElementContextMenu`` calls with the rows and the pointer. */
  open(rows: readonly ContextMenuRow[], point: ContextMenuPoint): void;
  /** The menu, for a test or an owner that closes it. */
  readonly menu: Menu;
  /** Close, drop the render root, and free the menu's listeners. */
  dispose(): void;
}

/** A menu of its own with a render root of its own, drawn as ``element-context-menu``. */
export function createContextMenuOpener(ownerDocument: Document = document): ContextMenuOpener {
  const root = ownerDocument.createElement("div");
  root.setAttribute("data-context-menu-root", "");
  ownerDocument.body.appendChild(root);
  let rows: readonly MenuRow[] = [];
  const render = (): void => m.render(root, menu.render(rows));
  const menu = createMenu({
    placement: "below",
    minWidth: 200,
    extraClass: "element-context-menu",
    redraw: render,
  });
  return {
    menu,
    open(nextRows, point) {
      rows = menuRowsOfContextMenu(nextRows, () => menu.close());
      menu.open(anchorForPoint(point.x, point.y));
    },
    dispose() {
      menu.dispose();
      m.render(root, null);
      root.remove();
    },
  };
}

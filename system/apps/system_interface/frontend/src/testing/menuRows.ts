/**
 * Rows of the shared menu, drawn for a jsdom test: the menu held open, so a test can press one row after another
 * and read the card the rows make. Only after ``testing/dom``, which polyfills what mithril reads.
 */

import m from "mithril";
import { createMenu, type MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { mountView } from "@imbue/workspace-ui/src/testing/mount";

const ANCHOR = { left: 100, right: 140, top: 500, bottom: 540, width: 40 };

/** Mount a menu showing ``rows()``; it opens again after a row's press closes it. Answers the root. */
export function mountMenuRows(rows: () => readonly MenuRow[]): HTMLElement {
  const menu = createMenu({ placement: "above", align: "end", width: 216 });
  return mountView(() => {
    if (!menu.isOpen()) menu.open(ANCHOR);
    return menu.render(rows());
  });
}

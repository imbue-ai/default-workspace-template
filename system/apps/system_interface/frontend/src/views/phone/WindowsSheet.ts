/**
 * The phone's windows sheet (plan-phone-interface.md): every window of every desktop as one list, icon and title
 * only, in the order ``reducers/phone`` gives. A tap shows the window; each row's X closes it for everyone (the
 * pinned window has none, since it is never closed) and its kebab opens the window's menu. "Close all" closes
 * every other window after the owner confirms; past ``WINDOW_SEARCH_THRESHOLD`` windows a field filters the rows
 * by title and app. Where the bar has no plus, the list is led by a row that opens the start sheet.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { BARE_INPUT_CLASS, fieldShellClass } from "@imbue/workspace-ui/src/components/Input";
import { MODAL_TITLE_CLASS } from "@imbue/workspace-ui/src/components/Modal";
import { listRowClass } from "@imbue/workspace-ui/src/components/page";
import { matchesQuery } from "@imbue/workspace-ui/src/search";
import type { AvatarState } from "../../reducers/desktopState";
import type { PhoneWindowRow } from "../../reducers/phone";
import { glyph } from "../glyphs";
import { windowName } from "../windowName";
import { Sheet } from "./Sheet";
import { START_SHEET_TITLE } from "./StartSheet";
import { windowIcon } from "./windowIcon";

const ROW_GLYPH_SIZE = 32;
const ACTION_GLYPH_SIZE = 16;
const OPEN_SOMETHING_GLYPH_SIZE = 20;
/** Past this many windows the sheet offers a field to find one. */
export const WINDOW_SEARCH_THRESHOLD = 6;

export interface WindowsSheetAttrs {
  readonly rows: readonly PhoneWindowRow[];
  readonly shownWindowId: string | null;
  readonly avatar: AvatarState;
  readonly query: string;
  readonly onQuery: (query: string) => void;
  readonly onShow: (windowId: string) => void;
  readonly onClose: (windowId: string) => void;
  readonly onMenu: (windowId: string, target: HTMLElement) => void;
  readonly onCloseAll: () => void;
  /** Open the start sheet in this one's place; null where the bar's own plus does. */
  readonly onOpenSomething: (() => void) | null;
  readonly onDismiss: () => void;
}

export const WindowsSheet: m.Component<WindowsSheetAttrs> = {
  view(vnode) {
    const {
      rows,
      shownWindowId,
      avatar,
      query,
      onQuery,
      onShow,
      onClose,
      onMenu,
      onCloseAll,
      onOpenSomething,
      onDismiss,
    } = vnode.attrs;
    const closable = rows.filter((row) => !row.window.is_pinned).length;
    const isSearchOffered = rows.length > WINDOW_SEARCH_THRESHOLD;
    // A query left from when the field was offered narrows nothing once it is gone.
    const filter = isSearchOffered ? query.trim() : "";
    const shown = rows.filter((row) => matchesQuery(filter, row.title, row.app?.display_name ?? "", row.window.app));
    return m(
      Sheet,
      {
        name: "windows",
        onDismiss,
        head: m("div", { class: "flex items-center justify-between px-4 pt-1.5 pb-2.5" }, [
          m("h2", { class: MODAL_TITLE_CLASS }, "Windows"),
          m(
            Button,
            {
              variant: "ghost-destructive",
              extra: "min-h-control-touch",
              "data-phone-close-all": "",
              disabled: closable === 0,
              onclick: onCloseAll,
            },
            "Close all",
          ),
        ]),
      },
      [
        isSearchOffered
          ? m("label", { class: fieldShellClass({ touch: true, extra: "mx-3 mb-1.5 shrink-0" }) }, [
              m("span", { class: "flex text-content-subtlest" }, m.trust(icon("search", { size: 20 }))),
              m("input", {
                "data-phone-window-search": "",
                type: "search",
                placeholder: "Find a window",
                value: query,
                class: BARE_INPUT_CLASS,
                oninput: (event: InputEvent) => onQuery((event.target as HTMLInputElement).value),
              }),
            ])
          : null,
        onOpenSomething === null
          ? null
          : m(
              "button",
              {
                type: "button",
                "data-phone-open-something": "",
                class: listRowClass({
                  extra:
                    "phone-window-row mx-2 flex h-(--desk-phone-row-height) shrink-0 items-center gap-3 pr-1 pl-2 text-left",
                }),
                onclick: onOpenSomething,
              },
              [
                m(
                  "span",
                  { class: "flex size-(--desk-phone-row-icon) shrink-0 items-center justify-center text-content" },
                  m.trust(glyph("plus", OPEN_SOMETHING_GLYPH_SIZE)),
                ),
                m("span", { class: "min-w-0 flex-1 truncate type-body text-content" }, START_SHEET_TITLE),
              ],
            ),
        m(
          "div",
          { class: "phone-window-list min-h-0 flex-1 overflow-y-auto pt-1 pb-(--desk-phone-safe-bottom)" },
          shown.map((row) =>
            m(
              "div",
              {
                key: row.window.id,
                "data-phone-window-row": row.window.id,
                "data-current": row.window.id === shownWindowId ? "true" : "false",
                role: "button",
                tabindex: 0,
                "aria-current": row.window.id === shownWindowId ? "true" : undefined,
                class: listRowClass({
                  current: row.window.id === shownWindowId,
                  extra: "phone-window-row mx-2 flex h-(--desk-phone-row-height) items-center gap-3 pr-1 pl-2",
                }),
                onclick: () => onShow(row.window.id),
                // A row is a button to the keyboard too; its X and kebab, whose keys bubble here, are their own.
                onkeydown: (event: KeyboardEvent) => {
                  if (event.target !== event.currentTarget || (event.key !== "Enter" && event.key !== " ")) return;
                  event.preventDefault();
                  onShow(row.window.id);
                },
              },
              [
                windowIcon(row.window, row.app, avatar, "size-(--desk-phone-row-icon)", ROW_GLYPH_SIZE),
                m("span", { class: "min-w-0 flex-1 truncate type-body text-content" }, windowName(row.app, row.title)),
                m(
                  Button,
                  {
                    variant: "ghost",
                    icon: true,
                    touch: true,
                    round: true,
                    "data-phone-window-menu": row.window.id,
                    "aria-label": `Menu of ${row.title}`,
                    onclick: (event: MouseEvent) => {
                      event.stopPropagation();
                      onMenu(row.window.id, event.currentTarget as HTMLElement);
                    },
                  },
                  m.trust(glyph("kebab", ACTION_GLYPH_SIZE)),
                ),
                row.window.is_pinned
                  ? // Where the X would be, so the kebabs line up down the list.
                    m("span", { class: "size-control-touch shrink-0" })
                  : m(
                      Button,
                      {
                        variant: "ghost",
                        icon: true,
                        touch: true,
                        round: true,
                        "data-phone-window-close": row.window.id,
                        "aria-label": `Close ${row.title}`,
                        onclick: (event: MouseEvent) => {
                          event.stopPropagation();
                          onClose(row.window.id);
                        },
                      },
                      m.trust(icon("close", { size: ACTION_GLYPH_SIZE })),
                    ),
              ],
            ),
          ),
        ),
      ],
    );
  },
};

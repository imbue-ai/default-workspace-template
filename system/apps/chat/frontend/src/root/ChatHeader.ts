/**
 * The chat root's header in the phone layout: a list button that opens the chats' drawer, the
 * title of the chat on screen, and a kebab offering what a right-click on that chat's row in the
 * list offers: its verbs, and the reference rows, about the title here. A rename from here is
 * typed in place of the title; while the drawer is open, the row there holds the field instead.
 * On a touchscreen the bar is a finger's height; under a mouse it is as dense as the rest of the
 * desktop's chrome.
 */

import m from "mithril";
import { buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { createMenu } from "@imbue/workspace-ui/src/components/menu";
import type { ContextMenuRow } from "@imbue/workspace-ui/src/context_menu_rows";
import { listGlyph } from "../glyphs";
import {
  BAR_ICON_BUTTON_CLASS,
  isRenaming,
  noteRowMenuContext,
  referenceRowsFor,
  renameField,
  rowMenuRows,
} from "./ChatRail";
import type { RowMenuContext, RowReferenceContext } from "./ChatRail";
import type { ChatRow } from "./rows";

export interface ChatHeaderAttrs {
  /** The chat on screen, or null with none selected. */
  row: ChatRow | null;
  /** What the kebab's rows need of the root, as the list's own menu does. */
  context: RowMenuContext & RowReferenceContext;
  /** Whether the drawer is open over the header. */
  isListOpen: boolean;
  onOpenList: () => void;
  /** Whether the bar takes the finger's size, on a touchscreen. */
  isTouch: boolean;
}

/** The bar's buttons under a mouse, smaller than the touchscreen's ``BAR_ICON_BUTTON_CLASS``: small ghost icon
 *  buttons. */
const DENSE_BAR_ICON_BUTTON_CLASS = buttonClass("ghost", { icon: true, sm: true, extra: "flex-none" });

export function ChatHeader(): m.Component<ChatHeaderAttrs> {
  const menu = createMenu({
    placement: "below",
    align: "end",
    role: "menu",
    minWidth: 144,
    extraClass: "chat-header-menu",
  });
  // The reference rows of the menu now open, built as it opens.
  let referenceRows: ContextMenuRow[] = [];

  return {
    onremove() {
      menu.dispose();
    },
    view({ attrs }) {
      noteRowMenuContext(attrs.context);
      const { row } = attrs;
      const triggerAttrs = menu.triggerAttrs();
      const barButtonClass = attrs.isTouch ? BAR_ICON_BUTTON_CLASS : DENSE_BAR_ICON_BUTTON_CLASS;
      return m(
        "header",
        {
          class: [
            "chat-header flex flex-none items-center gap-1 border-b border-border bg-surface",
            attrs.isTouch ? "h-control-touch pr-2 pl-1.5" : "h-control-md pr-1 pl-1",
          ].join(" "),
        },
        [
          m(
            "button",
            {
              type: "button",
              class: `chat-header-list ${barButtonClass}`,
              "aria-label": "Chats",
              "data-chat-header-list": "",
              onclick: () => attrs.onOpenList(),
            },
            listGlyph(20),
          ),
          row !== null && !attrs.isListOpen && isRenaming(row.chatId)
            ? m("span", { class: "ml-1 flex min-w-0 flex-1" }, renameField(row))
            : m(
                "span",
                {
                  class: "chat-header-title ml-1 min-w-0 flex-1 truncate type-title text-content",
                },
                row?.title ?? "Chats",
              ),
          row !== null
            ? m(
                "button",
                {
                  type: "button",
                  class: `chat-header-menu-button ${barButtonClass}`,
                  "aria-label": "Chat actions",
                  "data-chat-header-menu": "",
                  ...triggerAttrs,
                  onclick: (event: MouseEvent) => {
                    const button = event.currentTarget as HTMLElement;
                    const title = button.closest(".chat-header")?.querySelector(".chat-header-title") ?? button;
                    const box = button.getBoundingClientRect();
                    const x = box.left + box.width / 2;
                    const y = box.top + box.height / 2;
                    referenceRows = referenceRowsFor(attrs.context, title, {
                      clientX: x,
                      clientY: y,
                      pageX: x + window.scrollX,
                      pageY: y + window.scrollY,
                    });
                    (triggerAttrs.onclick as (event: MouseEvent) => void)(event);
                  },
                },
                m.trust(icon("kebab", { size: attrs.isTouch ? 20 : 16 })),
              )
            : null,
          row !== null ? menu.view(rowMenuRows(attrs.context, row, referenceRows)) : null,
        ],
      );
    },
  };
}

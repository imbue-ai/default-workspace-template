/**
 * The launcher field at the taskbar's left (launcher-and-getting-started plan section 4.1): a
 * one-row text area whose focus opens the menu and whose typing filters it. Shift+Enter breaks
 * the line and the field grows with its text (to a cap, then scrolls), so a longer message can be
 * written here; with a line break in it the text is a message, and the menu offers the free-text
 * rows alone. The field grows upward out of a one-row footprint in the taskbar, over the backdrop,
 * and tells its owner how far it rose so the menu can sit above it. Its keys are the menu's (plan
 * section 4.8): the arrows move the highlight (the caret, once the text has lines), Enter runs the
 * highlight, Ctrl+Enter (Cmd+Enter on a Mac) runs the secondary text action, and Escape clears the
 * text, then closes. While a text sent from it is on its way the field holds that text and turns a
 * spinner: it takes no key and opens no menu, so the text can neither change nor be sent twice.
 */

import type { ChordKeyEvent } from "@imbue/workspace-ui/src/keybindings";
import { matchesShellKeybinding } from "../model/keybindings";
import m from "mithril";
import { partAttrs } from "@imbue/workspace-ui/src/themes/parts";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { isMessageText } from "../reducers/launcherRows";
import { glyph } from "./glyphs";

export const LAUNCHER_PLACEHOLDER = "Open an app or send a message";
export const LAUNCHER_SENDING_LABEL = "Sending";
const FIELD_GLYPH_SIZE = 14;
/** The field's own emblem: a plus rather than a magnifier, since the field starts things at least as
 *  often as it finds them. The same size and the same weight as the plus a free-text row wears in the
 *  menu above -- one mark in two places, not two marks. */
const FIELD_MARK_SIZE = 20;
/** Past this many lines the field scrolls rather than growing. */
export const MAX_FIELD_LINES = 8;

export interface LauncherFieldAttrs {
  readonly query: string;
  readonly isOpen: boolean;
  /** The field's text is on its way to an app. */
  readonly isSending: boolean;
  readonly onOpen: () => void;
  readonly onClose: () => void;
  readonly onQuery: (query: string) => void;
  /** Move the highlight one enabled row down (1) or up (-1), wrapping. */
  readonly onMoveHighlight: (delta: number) => void;
  /** Run the highlighted row. */
  readonly onRunHighlight: () => void;
  /** Run the secondary text action, whatever is highlighted. */
  readonly onRunSecondary: () => void;
  /** How far the field stands above its one-row height, in px, each time that changes. */
  readonly onRise: (risePx: number) => void;
}

/** Whether a key press is the secondary action's chord: the resolved `launcher-secondary-send`
 *  binding, Ctrl+Enter / Cmd+Enter until anything else is assigned. */
export function isSecondaryChord(event: ChordKeyEvent): boolean {
  return matchesShellKeybinding(event, "launcher-secondary-send", ["ctrl+enter", "meta+enter"]);
}

/** Whether a key press is the line break: Enter with Shift and nothing else. */
export function isLineBreakChord(
  event: Pick<KeyboardEvent, "key" | "shiftKey" | "ctrlKey" | "metaKey" | "altKey">,
): boolean {
  return event.key === "Enter" && event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey;
}

/** Size the text area to its text: one line until it has more, and at most MAX_FIELD_LINES before it scrolls.
 *  Answers how far it stands above one row, in px; 0 where nothing can be measured (a DOM without layout). */
function fitField(field: HTMLTextAreaElement): number {
  field.style.height = "";
  const lineHeight = Number.parseFloat(getComputedStyle(field).lineHeight);
  if (field.scrollHeight === 0 || Number.isNaN(lineHeight)) return 0;
  // With no height set, the one-row text area is its line plus its padding.
  const oneRowHeight = field.offsetHeight;
  const cap = lineHeight * MAX_FIELD_LINES + Math.max(0, oneRowHeight - lineHeight);
  const height = Math.min(Math.max(field.scrollHeight, oneRowHeight), cap);
  field.style.height = `${height}px`;
  return height - oneRowHeight;
}

export function LauncherField(): m.Component<LauncherFieldAttrs> {
  // The rise last told to the owner, told again only when it changes (a redraw follows each telling).
  let reportedRise = 0;

  function fit(area: HTMLTextAreaElement, attrs: LauncherFieldAttrs): void {
    const rise = fitField(area);
    if (rise === reportedRise) return;
    reportedRise = rise;
    attrs.onRise(rise);
  }

  return {
    view(vnode) {
      const { query, isOpen, isSending, onOpen, onClose, onQuery } = vnode.attrs;
      // What stands at the field's right: the spinner while its text is on its way, else the clear button.
      const trailing = isSending
        ? m("span", {
            role: "status",
            "aria-label": LAUNCHER_SENDING_LABEL,
            class: "launcher-sending spinner spinner--sm",
          })
        : query === ""
          ? null
          : m(
              Button,
              {
                variant: "ghost",
                icon: true,
                xs: true,
                "aria-label": "Clear",
                extra: "launcher-clear",
                onclick: () => onQuery(""),
              },
              m.trust(icon("close", { size: FIELD_GLYPH_SIZE })),
            );
      const field = m(
        "div",
        {
          "data-launcher-field": "",
          "data-sending": isSending ? "" : undefined,
          "aria-busy": isSending ? "true" : undefined,
          ...partAttrs("launcher-field"),
          class:
            // Fully round, and padded so its mark lands under the mark of the menu row above it: a
            // card row's glyph sits 14px inside the card's border, so the field's mark wants 14 too.
            "launcher-field absolute inset-x-0 bottom-0 flex min-h-control-md items-end gap-2 rounded-full " +
            // A heavier edge than a panel seam: this is a control you type into, and it has to read
            // as one against a bar of the same colour. Open is the focus ring on that edge, as a
            // focused field's is.
            "border border-strong bg-surface-raised pr-2.5 pl-3.5 " +
            (isOpen ? "outline-2 -outline-offset-1 outline-selected" : ""),
        },
        [
          // The field's one-row height inside its edge, so the mark stays on the first line as the field grows.
          m(
            "span",
            { class: "flex h-8 shrink-0 items-center text-content-faint" },
            m.trust(glyph("plus", FIELD_MARK_SIZE)),
          ),
          m("textarea", {
            rows: 1,
            "aria-label": LAUNCHER_PLACEHOLDER,
            placeholder: LAUNCHER_PLACEHOLDER,
            value: query,
            readonly: isSending,
            class:
              // Body text: this is a line being written. Its one line centred in the field's one row: body's 20px
              // line and 6px above and below fill the 32 inside the edge. Quieter while it is being sent.
              "launcher-input min-w-0 flex-1 resize-none overflow-y-auto bg-transparent py-1.5 " +
              "type-body outline-none placeholder:text-content-faint " +
              (isSending ? "text-content-secondary" : "text-content"),
            oncreate: (created: m.VnodeDOM) => fit(created.dom as HTMLTextAreaElement, vnode.attrs),
            // A row that ran closed the menu under a focused field: the focus goes with it, so the next keys do not
            // land in the field, and a click on the field (already focused, so no focus event) opens the menu again.
            onupdate: (updated: m.VnodeDOM) => {
              fit(updated.dom as HTMLTextAreaElement, vnode.attrs);
              if (!vnode.attrs.isOpen && document.activeElement === updated.dom)
                (updated.dom as HTMLTextAreaElement).blur();
            },
            onfocus: isSending ? undefined : onOpen,
            onclick: isSending ? undefined : onOpen,
            oninput: (event: InputEvent) => {
              onQuery((event.target as HTMLTextAreaElement).value);
              onOpen();
            },
            onkeydown: (event: KeyboardEvent) => {
              if (isSending) return;
              if (event.key === "Escape") {
                // Handled here in two steps; the document's Escape (which closes the launcher) must not see it.
                event.preventDefault();
                event.stopPropagation();
                if (query !== "") onQuery("");
                else {
                  (event.target as HTMLTextAreaElement).blur();
                  onClose();
                }
                return;
              }
              if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                // With lines in the text the arrows are the caret's, as in any text area.
                if (isMessageText(query)) return;
                event.preventDefault();
                onOpen();
                vnode.attrs.onMoveHighlight(event.key === "ArrowDown" ? 1 : -1);
                return;
              }
              if (isLineBreakChord(event)) return;
              if (isSecondaryChord(event)) {
                event.preventDefault();
                vnode.attrs.onRunSecondary();
                return;
              }
              if (event.key === "Enter") {
                event.preventDefault();
                vnode.attrs.onRunHighlight();
              }
            },
          }),
          trailing === null ? null : m("span", { class: "flex h-control-md shrink-0 items-center" }, trailing),
        ],
      );
      // The field keeps a one-row footprint and grows upward out of it, so the taskbar's height and its entries'
      // places hold whatever the text's length. The slot is a flex item in the taskbar's flow.
      return m(
        "div",
        { class: "launcher-field-slot relative h-control-md w-(--desk-launcher-field-width) max-w-[40vw] shrink-0" },

        field,
      );
    },
  };
}

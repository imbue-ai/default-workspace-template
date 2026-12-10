/**
 * The workspace's dropdown: a form control that picks ONE value from a list. It wears the
 * menu's floating card and row shape, but picking an option only ever selects it -- no verbs,
 * no side effects, no controls on the rows, no submenus.
 *
 * It opens on a click and closes on a pick, a press outside, or Escape, behind an invisible
 * sheet so a press that closes it never also lands on the field underneath. It portals to
 * <body> on `--layer-popover`, above the modal overlays, so one opened inside a modal paints over
 * it.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility
 * name a contiguous literal.
 */

import m from "mithril";
import { MENU_ITEM_PART, MENU_PART, partAttrs } from "../themes/parts";

import { icon } from "./icons";
import { MENU_ROW_FOCUS, MENU_ROW_SLAB, menuCardClass } from "./menu";
import { placeMenu, type MenuAnchor } from "../menu-position";
import { Portal } from "../portal";

export interface DropdownOption<V extends string> {
  value: V;
  label: string;
  /** A quieter qualifier shown beside the label on the trigger once picked. */
  detail?: string;
}

export interface DropdownAttrs<V extends string> {
  options: readonly DropdownOption<V>[];
  /** The picked value, or null for none yet. */
  value: V | null;
  /** What the trigger reads while nothing is picked. */
  placeholder: string;
  onSelect: (value: V) => void;
  "aria-label"?: string;
  /** The id of the label that names the field, when it has one on the page (a dialog's `MODAL_LABEL_CLASS`
   *  line). */
  labelledBy?: string;
  /** The trigger's own id, so a `<label for>` can point at it. */
  id?: string;
  /** 28px tall with the md corner and caption text, for a toolbar or a dense row. */
  sm?: boolean;
  disabled?: boolean;
  /** A width class for the trigger in place of the full width of its container (`w-32`). */
  width?: string;
  /** More classes for the trigger (a marker a test or a stylesheet finds it by). */
  extra?: string;
}

/** Marks the trigger, the sheet and the list: `[data-dropdown-part="list"]`. */
export const DROPDOWN_PART_ATTR = "data-dropdown-part";
/** Marks an option by its value. */
export const DROPDOWN_OPTION_ATTR = "data-dropdown-option";

/** The field-shaped trigger. Sized and framed like a text input (see `inputClass`), so a
 *  dropdown and the field beside it read as one form. */
const TRIGGER_CLASS =
  "flex items-center justify-between gap-2 border border-border bg-surface-raised " +
  "text-left transition-[border-color] duration-base ease-out " +
  "not-disabled:hover:border-border-strong focus-ring-edge cursor-pointer " +
  "disabled:opacity-disabled disabled:cursor-not-allowed";
// The chevron side is tighter than the words side, as a trailing icon is on a button.
const TRIGGER_MD_CLASS = "h-control-md rounded-lg pr-2 pl-3 type-body";
const TRIGGER_SM_CLASS = "h-control-sm rounded-md pr-1.5 pl-2 type-caption";
const TRIGGER_VALUE_CLASS = "flex min-w-0 items-baseline gap-2";
const TRIGGER_LABEL_CLASS = "truncate text-content";
const TRIGGER_DETAIL_CLASS = "shrink-0 type-literal type-caption text-content-subtlest";
const TRIGGER_EMPTY_CLASS = "text-content-subtlest";
const CARET_CLASS = "shrink-0 text-content-subtlest transition-transform duration-base ease-out";
const CARET_OPEN_CLASS = "rotate-180";

/** The sheet under the open list. `dropdown-sheet` is a bare marker with no CSS attached. */
const SHEET_CLASS = "dropdown-sheet fixed inset-0 z-popover cursor-default";
/** The list wears the shared floating-card chrome, and scrolls once it outgrows its cap. */
const LIST_CLASS = menuCardClass("fixed max-h-[280px] overflow-y-auto overscroll-contain");
/** The shared menu row shape -- the menu's own slab and focus ring -- minus its hover: the
 *  picked row keeps its steady selected fill, so only the idle variant hovers. */
const OPTION_CLASS = `flex h-control-row cursor-pointer items-center justify-between gap-3 ${MENU_ROW_SLAB} text-left ${MENU_ROW_FOCUS}`;
const OPTION_IDLE_CLASS = "hover:bg-neutral-hover active:bg-neutral-pressed";
const OPTION_PICKED_CLASS = "bg-surface-selected";
const OPTION_LABEL_CLASS = "truncate type-body";
const OPTION_LABEL_PICKED_CLASS = "truncate type-body text-content";

export function Dropdown<V extends string>(): m.Component<DropdownAttrs<V>> {
  // Open iff non-null: where the trigger was when it was pressed, which the list hangs under.
  let anchor: MenuAnchor | null = null;

  function onKeydown(event: KeyboardEvent): void {
    if (event.key !== "Escape" || anchor === null) return;
    // Ours alone: a dropdown open inside a modal is the thing Escape closes, not the modal.
    event.stopImmediatePropagation();
    event.preventDefault();
    close();
    m.redraw();
  }

  function open(next: MenuAnchor): void {
    if (anchor === null) window.addEventListener("keydown", onKeydown, true);
    anchor = next;
  }

  function close(): void {
    if (anchor === null) return;
    window.removeEventListener("keydown", onKeydown, true);
    anchor = null;
  }

  function list(attrs: DropdownAttrs<V>, at: MenuAnchor): m.Vnode {
    const place = (vnode: m.VnodeDOM): void => {
      const element = vnode.dom as HTMLElement;
      const rect = element.getBoundingClientRect();
      const position = placeMenu(
        at,
        { width: rect.width, height: rect.height },
        { width: window.innerWidth, height: window.innerHeight },
        "below",
      );
      element.style.left = `${position.left}px`;
      element.style.top = `${position.top}px`;
    };
    return m(
      "div",
      {
        class: LIST_CLASS,
        ...MENU_PART,
        role: "listbox",
        [DROPDOWN_PART_ATTR]: "list",
        // As wide as the field it drops from, so the two read as one control.
        style: `left: 0; top: 0; width: ${at.width}px;`,
        oncreate: place,
        onupdate: place,
      },
      attrs.options.map((option) => {
        const isPicked = option.value === attrs.value;
        return m(
          "button",
          {
            type: "button",
            key: option.value,
            role: "option",
            "aria-selected": isPicked ? "true" : "false",
            [DROPDOWN_OPTION_ATTR]: option.value,
            ...MENU_ITEM_PART,
            class: `${OPTION_CLASS} ${isPicked ? OPTION_PICKED_CLASS : OPTION_IDLE_CLASS}`,
            onclick: (event: MouseEvent) => {
              event.stopPropagation();
              close();
              attrs.onSelect(option.value);
            },
          },
          [
            m("span", { class: isPicked ? OPTION_LABEL_PICKED_CLASS : OPTION_LABEL_CLASS }, option.label),
            isPicked ? m.trust(icon("check", { size: 16, strokeWidth: 2.5 })) : null,
          ],
        );
      }),
    );
  }

  return {
    onremove() {
      close();
    },
    view(vnode) {
      const attrs = vnode.attrs;
      const picked = attrs.options.find((option) => option.value === attrs.value) ?? null;
      const isOpen = anchor !== null;
      return [
        m(
          "button",
          {
            type: "button",
            class: [
              TRIGGER_CLASS,
              attrs.width ?? "w-full",
              attrs.sm === true ? TRIGGER_SM_CLASS : TRIGGER_MD_CLASS,
              attrs.extra ?? "",
            ]
              .join(" ")
              .trimEnd(),
            id: attrs.id,
            disabled: attrs.disabled === true,
            ...partAttrs("select"),
            role: "combobox",
            "aria-haspopup": "listbox",
            "aria-expanded": isOpen ? "true" : "false",
            "aria-label": attrs["aria-label"],
            "aria-labelledby": attrs.labelledBy,
            [DROPDOWN_PART_ATTR]: "trigger",
            onclick: (event: MouseEvent) => {
              event.stopPropagation();
              if (isOpen) close();
              else open((event.currentTarget as HTMLElement).getBoundingClientRect());
            },
          },
          [
            picked !== null
              ? m("span", { class: TRIGGER_VALUE_CLASS }, [
                  m("span", { class: TRIGGER_LABEL_CLASS }, picked.label),
                  picked.detail === undefined ? null : m("span", { class: TRIGGER_DETAIL_CLASS }, picked.detail),
                ])
              : m("span", { class: TRIGGER_EMPTY_CLASS }, attrs.placeholder),
            m(
              "span",
              { class: `${CARET_CLASS} ${isOpen ? CARET_OPEN_CLASS : ""}` },
              m.trust(icon("chevron-down", { size: 16 })),
            ),
          ],
        ),
        anchor === null
          ? null
          : m(Portal, {
              children: [
                m("div", {
                  class: SHEET_CLASS,
                  [DROPDOWN_PART_ATTR]: "sheet",
                  // Mouse DOWN, not click: a click fires wherever the press ENDED, and a press
                  // released past the list's edge is not a dismissal.
                  onmousedown: (event: MouseEvent) => {
                    event.preventDefault();
                    event.stopPropagation();
                    close();
                    m.redraw();
                  },
                }),
                list(attrs, anchor),
              ],
            }),
      ];
    },
  };
}

/**
 * The composer's "+": a small menu above it of what the user can bring into the chat. "Connect your data" asks the
 * chat's agent for help connecting the user's data, and is left out of a room, where a message reaches an agent only
 * when it tags one. "Attach files" opens the file picker.
 *
 * The shared menu opens and closes the card. What a keyboard needs is added here, since the card is portalled to
 * <body> and so is out of the tab order: Enter or Space on the "+" opens it with focus on its first row, the arrow
 * keys (and Home and End) move between the rows, Tab leaves it from the "+", and closing it hands focus back to the
 * "+".
 *
 * The "+" is marked as the control the show-around tour's connect card points at (``composer-plus``).
 */

import m from "mithril";
import { tourTargetAttrs } from "@imbue/workspace-ui/src/app_contract";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { createMenu } from "@imbue/workspace-ui/src/components/menu";
import type { MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { isHandledByInputMethod } from "@imbue/workspace-ui/src/keybindings";

/** The card's marker, for tests and for finding its rows. */
const MENU_CLASS = "composer-add-menu";
const ROW_SELECTOR = `.${MENU_CLASS} [role="menuitem"]`;

/** The card hangs from the composer's box rather than from the "+", which moves down a row once the message runs
 *  to several lines or carries attachments: anchored to the "+", the card would cover them. Lined up with the box's
 *  left edge, the rows' icons sit under the "+" glyph. */
const COMPOSER_BOX_SELECTOR = ".message-input-box";

function menuAnchorOf(button: HTMLElement): HTMLElement {
  return button.closest<HTMLElement>(COMPOSER_BOX_SELECTOR) ?? button;
}

const MENU_MIN_WIDTH_PX = 180;

/** Lit while its menu is up. */
const OPEN_CLASS = "aria-expanded:bg-neutral-hover aria-expanded:text-content";

type RowEnd = "first" | "last";

/** The row an arrow, Home or End moves focus to from row ``at`` (-1: from the "+"), wrapping at the ends. */
function rowAfterKey(key: string, at: number, count: number): number | null {
  switch (key) {
    case "ArrowDown":
      return at === -1 ? 0 : (at + 1) % count;
    case "ArrowUp":
      return at <= 0 ? count - 1 : at - 1;
    case "Home":
      return 0;
    case "End":
      return count - 1;
    default:
      return null;
  }
}

export interface ComposerAddMenuAttrs {
  isDisabled: boolean;
  /** Where the "+" sits in the composer's row. */
  extra: string;
  /** Sends the agent a request for help connecting the user's data; null in a room, where the request would reach
   *  no agent, which leaves the row out. */
  onConnectData: (() => void) | null;
  onAttachFiles: () => void;
}

export function ComposerAddMenu(): m.Component<ComposerAddMenuAttrs> {
  let trigger: HTMLElement | null = null;
  // The row a keyboard open puts focus on, once the card is drawn.
  let focusOnDraw: RowEnd | null = null;

  function rowElements(): HTMLElement[] {
    return [...document.querySelectorAll<HTMLElement>(ROW_SELECTOR)];
  }

  function focusRowAt(end: RowEnd): void {
    const elements = rowElements();
    elements[end === "first" ? 0 : elements.length - 1]?.focus();
  }

  function onKeydown(event: KeyboardEvent): void {
    if (isHandledByInputMethod(event)) return;
    const elements = rowElements();
    const at = elements.indexOf(document.activeElement as HTMLElement);
    if (at === -1 && document.activeElement !== trigger) return;
    if (event.key === "Tab") {
      // Closing hands focus to the "+", and the Tab then moves on from there.
      menu.close();
      return;
    }
    const next = rowAfterKey(event.key, at, elements.length);
    if (next === null) return;
    event.preventDefault();
    event.stopPropagation();
    elements[next]?.focus();
  }

  const menu = createMenu({
    placement: "above",
    minWidth: MENU_MIN_WIDTH_PX,
    extraClass: MENU_CLASS,
    onOpen: () => window.addEventListener("keydown", onKeydown, true),
    onClose: () => {
      window.removeEventListener("keydown", onKeydown, true);
      focusOnDraw = null;
      const focused = document.activeElement;
      if (focused !== null && focused.closest(`.${MENU_CLASS}`) !== null) trigger?.focus();
    },
  });

  function menuItems(onConnectData: (() => void) | null, onAttachFiles: () => void): MenuRow[] {
    const shown: MenuRow[] = [];
    if (onConnectData !== null) {
      shown.push({
        kind: "action",
        key: "connect-data",
        label: "Connect your data",
        icon: "key",
        onSelect: onConnectData,
      });
    }
    shown.push({
      kind: "action",
      key: "attach-files",
      label: "Attach files",
      icon: "attach",
      onSelect: onAttachFiles,
    });
    return shown;
  }

  function keepTrigger(vnode: m.VnodeDOM): void {
    trigger = vnode.dom as HTMLElement;
    if (focusOnDraw !== null && menu.isOpen()) {
      focusRowAt(focusOnDraw);
      focusOnDraw = null;
    }
  }

  return {
    onupdate(vnode) {
      if (vnode.attrs.isDisabled) menu.close();
    },
    onremove() {
      menu.dispose();
      trigger = null;
    },
    view(vnode) {
      const { isDisabled, extra, onConnectData, onAttachFiles } = vnode.attrs;
      return [
        m(
          Button,
          {
            variant: "ghost",
            icon: true,
            sm: true,
            extra: `message-input-add-button ${OPEN_CLASS} ${extra}`,
            ...menu.triggerAttrs(),
            onclick: (event: MouseEvent) => {
              event.stopPropagation();
              menu.toggle(menuAnchorOf(event.currentTarget as HTMLElement));
            },
            ...hoverTooltipAttrs("Add", "above"),
            "aria-label": "Add",
            ...tourTargetAttrs("composer-plus"),
            disabled: isDisabled,
            // Enter and Space go on to click the "+", which opens the menu; an arrow opens it here.
            onkeydown: (event: KeyboardEvent) => {
              if (menu.isOpen() || isHandledByInputMethod(event)) return;
              if (event.key === "Enter" || event.key === " ") focusOnDraw = "first";
              else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                focusOnDraw = event.key === "ArrowDown" ? "first" : "last";
                menu.open(menuAnchorOf(event.currentTarget as HTMLElement));
              }
            },
            oncreate: keepTrigger,
            onupdate: keepTrigger,
          },
          m.trust(icon("plus", { size: 16, strokeWidth: 1.75 })),
        ),
        menu.view(menuItems(onConnectData, onAttachFiles)),
      ];
    },
  };
}

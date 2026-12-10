/**
 * One taskbar entry (plan section 4.10): a window of the active desktop, drawn as the app's own icon
 * tile with the window's title beside it, dimmed while minimized, the focused one marked. A click
 * restores and raises, minimizes the focused window, or raises; a right click or long press opens
 * the entry's menu. A pinned window's entry is a plain entry like every other window's: the avatar
 * creature lives in the tray or floats (the multiplayer spec, section 6.4), never in the bar.
 *
 * The icon says which app and the title says which window, so neither has to do both: the icon is
 * smaller than the entry, and the title takes the room that leaves, truncated where the bar runs
 * out. The hover bubble carries the whole of a truncated one.
 */

import m from "mithril";
import { partAttrs } from "@imbue/workspace-ui/src/themes/parts";
import { targetElementOf } from "@imbue/workspace-ui/src/context_menu_rows";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { TaskbarEntry as TaskbarEntryRecord } from "../reducers/desktopState";
import { appGlyph, previewOutlineGlyph } from "./glyphs";

/** The intrinsic size the glyph markup carries; the drawing fills the tile (``[&>svg]:size-full``). */
const ENTRY_GLYPH_MARKUP_SIZE = 48;
const DETACHED_GLYPH_SIZE = 12;

export interface TaskbarEntryAttrs {
  readonly entry: TaskbarEntryRecord;
  readonly isMenuOpen: boolean;
  readonly onClick: () => void;
  readonly onContextMenu: (x: number, y: number, target: Element) => void;
}

export const TaskbarEntry: m.Component<TaskbarEntryAttrs> = {
  view(vnode) {
    const { entry, isMenuOpen, onClick, onContextMenu } = vnode.attrs;
    // Out of sight here either way: minimized, or shown in a desktop window of the chrome's own.
    const isDimmed = entry.isMinimized || entry.isDetached;
    const look = entry.look;
    return m(
      "button",
      {
        type: "button",
        "data-taskbar-entry": entry.window.id,
        "data-pinned": entry.isPinned ? "true" : "false",
        "data-pinned-entry": look === null ? undefined : entry.window.app,
        "data-entry-mode": look === null ? undefined : "bar",
        "data-minimized": entry.isMinimized ? "true" : "false",
        "data-detached": entry.isDetached ? "true" : "false",
        "data-focused": entry.isFocused ? "true" : "false",
        ...partAttrs("taskbar-entry"),
        "aria-pressed": entry.isFocused ? "true" : "false",
        // The visible title names it; this is the same string, so a reader is told what a looker can see.
        "aria-label": entry.title,
        class:
          // A labelled chip: the icon and the name sit in it, and the chip is what carries the
          // states. Control text, like the window's title it names.
          "taskbar-entry group relative flex h-(--desk-taskbar-entry-size) min-w-(--desk-touch-target) max-w-48 " +
          // The icon sits as far from the chip's left edge as from its top and bottom. 8 on the right: the name
          // ends where the chip does otherwise, and a title cut off mid-word wants somewhere to stop.
          "shrink-0 items-center gap-1.5 rounded-(--desk-taskbar-entry-radius) py-1 pr-2 " +
          "pl-[calc((var(--desk-taskbar-entry-size)-var(--desk-taskbar-entry-icon))/2)] type-control " +
          "select-none touch-pan-x focus-ring-gap " +
          // The chrome's own two control tints and nothing else: the hover one under the pointer, the
          // pressed one held for the window you are in (and for the entry whose menu is open, which is the
          // same statement about the same chip). No border, no elevation -- a tint is the whole of it.
          (entry.isFocused || isMenuOpen
            ? "bg-neutral-pressed "
            : "hover:bg-neutral-hover active:bg-neutral-pressed ") +
          // A window's name is a name whichever window you are in: the tint says which is focused and
          // the text stays out of it. Faint is a different thing -- the window is out of sight, not
          // merely not in front -- and it lifts under the pointer, which is the one moment the entry
          // is being read rather than scanned.
          (isDimmed ? "text-content-subtlest hover:text-content " : "text-content "),
        // The bubble carries the whole of a title the chip had to cut short.
        ...hoverTooltipAttrs(entry.title, "above"),
        onclick: onClick,
        oncontextmenu: (event: MouseEvent) => {
          event.preventDefault();
          onContextMenu(event.clientX, event.clientY, targetElementOf(event));
        },
      },
      [
        m(
          "span",
          {
            // The icon brings its own tile (`docs/system/app-icons.md`), so this box paints nothing
            // and pads nothing: a surface behind it would frame the tile in a second one, and the
            // corner is the tile's own 32 per cent. The chip around it carries the states; what is
            // left here is the fade for a window that is out of sight.
            class:
              "flex size-(--desk-taskbar-entry-icon) shrink-0 items-center " +
              // The cast is a theme's to give, the same in every state, selected included: the tint
              // behind the icon is what says selected, and the icon has no reason to sit
              // differently on it.
              "justify-center shadow-(--desk-taskbar-entry-shadow) rounded-squircle [&>svg]:size-full " +
              (isDimmed ? "opacity-dimmed group-hover:opacity-100" : ""),
          },
          // A preview frame's window wears the outline its title bar does.
          m.trust(
            entry.app?.window.title_bar === "preview"
              ? previewOutlineGlyph(ENTRY_GLYPH_MARKUP_SIZE)
              : appGlyph(entry.app, ENTRY_GLYPH_MARKUP_SIZE),
          ),
        ),
        m("span", { class: "taskbar-entry-title min-w-0 truncate" }, entry.title),
        // The mark of a window shown in its own desktop window, so the dimmed entry is not read as
        // minimized.
        entry.isDetached
          ? m(
              "span",
              { class: "flex shrink-0 items-center text-content-subtlest", "aria-label": "In its own window" },
              m.trust(icon("external-link", { size: DETACHED_GLYPH_SIZE })),
            )
          : null,
      ],
    );
  },
};

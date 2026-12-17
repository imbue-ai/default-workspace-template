/**
 * One shortcut on the backdrop: the app's icon over its label in the cell the grid gave it
 * (``data-shortcut="<app>:<launch>"``, ``data-cell="<column>,<row>"``). A single click selects
 * and a double click, Enter, or Space runs; on touch a tap runs (there is no selection step); a
 * right click or long press asks for the menu. The drag is the gesture layer's, bound by the
 * ``data-shortcut`` attribute, so nothing here listens to pointer movement; the one being dragged is
 * the icon ITSELF, translated out of its own cell (``data-lifted``) rather than copied into a ghost, and
 * whichever shortcut it is held over slides aside -- for the length of that drag only -- so the one in the
 * hand has somewhere to land. While the page has
 * no app list yet, a shortcut whose app it cannot look up draws as connecting
 * (``data-connecting="true"``) rather than as an unknown app.
 */

import m from "mithril";
import { partAttrs } from "@imbue/workspace-ui/src/themes/parts";
import { targetElementOf } from "@imbue/workspace-ui/src/context_menu_rows";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import type { PixelPoint, PixelRect } from "../geometry/frames";
import type { AppRecord, DesktopShortcut, GridCell } from "../model/records";
import { appShortcutsOf, launchPathOf } from "../model/launch";
import { shortcutKey } from "../model/records";
import { appGlyph } from "./glyphs";
import { rectStyle } from "./pixelStyle";

/** The intrinsic width and height the glyph markup carries; the drawing is sized by its token-sized box
 *  (``[&>svg]:size-full``), so the theme's ``--desk-icon-size`` governs. */
export const ICON_MARKUP_SIZE = 48;

export interface ShortcutIconAttrs {
  readonly shortcut: DesktopShortcut;
  readonly cell: GridCell;
  readonly rect: PixelRect;
  readonly app: AppRecord | undefined;
  /** Whether an app list has landed: an unknown app before that is the page still connecting, not a missing app. */
  readonly isAppsLoaded: boolean;
  /** Whether the app is stopped and nothing brings it back on a request (the shell's parker answers for a
   *  stoppable one, which draws as ready): drawn faint, with a tooltip saying so. */
  readonly isStopped: boolean;
  readonly isSelected: boolean;
  /** How far a drag has carried this icon out of its cell, or null when it is resting: the icon in the hand
   *  is drawn in the cell it was lifted from and translated by this, at full strength and above everything. */
  readonly lift: PixelPoint | null;
  /** Whether a drag is making room right now: only then does an icon slide between cells, and only where
   *  the platform welcomes motion. Outside a drag a cell changes because the grid was re-fitted -- a desktop
   *  switch, or a resize, which re-fits it on every frame of the drag. */
  readonly isSliding: boolean;
  /** A click runs the shortcut instead of selecting it (touch: a finger has no double tap worth asking for). */
  readonly isRunOnClick: boolean;
  readonly onSelect: () => void;
  readonly onRun: () => void;
  readonly onContextMenu: (x: number, y: number, target: Element) => void;
}

/** What a shortcut reads: its app's name, whatever its mode ("Terminal"), as the launcher tile reads the launch
 *  path's label; a default shortcut after the app's first reads its launch path's label ("Browser" beside "Screen"),
 *  so an app's own shortcuts can be told apart. One whose app is gone reads the name it was made with. */
export function shortcutLabel(shortcut: DesktopShortcut, app: AppRecord | undefined): string {
  if (app === undefined) return shortcut.app_display_name ?? shortcut.target.app;
  const declaredIndex = appShortcutsOf(app).findIndex((own) => own.launch === shortcut.target.launch);
  if (declaredIndex <= 0) return app.display_name;
  return launchPathOf(app, shortcut.target.launch)?.label ?? app.display_name;
}

export const CONNECTING_TOOLTIP = "Connecting to the workspace...";

/** The three properties a lift writes, spelled once for the render and the paint. */
export interface LiftStyle {
  readonly transform: string;
  readonly transition: string;
  readonly zIndex: string;
}

/** The icon tile over the label: what a shortcut draws inside its cell. The whole thing is what a drag
 *  carries, so the tile forgoes its own hover growth while lifted rather than compounding it with the lift. */
function shortcutContent(
  app: AppRecord | undefined,
  label: string,
  isLifted: boolean,
  isSelected: boolean,
): m.Children {
  return [
    m(
      "span",
      {
        // The icon brings its own tile (`docs/system/app-icons.md`): a flat background over the
        // whole 48, with the same 32 per cent corner `--desk-icon-radius` computes. So this box
        // paints nothing and pads nothing -- it is the shadow's shape and the hover's handle, and
        // the drawing fills it edge to edge.
        //
        // The hover is the tile growing, which moves nothing around it. Selected is a see-through
        // band around the tile, drawn where the shadow would be: the two are one box-shadow, and a
        // tile wearing the band casts nothing. The veil follows the wallpaper as the name does
        // (`--desk-shortcut-selected-veil`), so it shows where a fixed fill can vanish into one.
        class:
          "shortcut-icon relative flex h-(--desk-icon-size) w-(--desk-icon-size) items-center justify-center " +
          "rounded-(--desk-icon-radius) [&>svg]:size-full " +
          (isLifted
            ? "shadow-(--desk-icon-shadow-lifted)"
            : (isSelected ? "ring-4 ring-(--desk-shortcut-selected-veil)" : "shadow-(--desk-icon-shadow)") +
              " transition-transform group-hover:scale-110"),
      },
      m.trust(appGlyph(app, ICON_MARKUP_SIZE)),
    ),
    // The shadow is the wrapper's filter rather than the text's own: clamping the name to two
    // lines makes its box clip what overflows, and a text-shadow inside that box is cut off at
    // its edges. A filter paints the same silhouette from outside the clip. A selected name sits
    // on a patch of the same veil, in its usual ink, and casts nothing: the patch is what sets it
    // off the wallpaper. The patch's sides reach past the box by their own padding, so a name
    // wraps where it did without one, and `hugWrappedLines` narrows the box of a name that wraps.
    m(
      "span",
      {
        ...partAttrs("shortcut-label"),
        class:
          "shortcut-label relative -mx-2 flex w-[calc(100%+var(--spacing)*4)] justify-center " +
          (isSelected ? "" : "[filter:var(--desk-shortcut-label-shadow)]"),
      },
      m(
        "span",
        {
          class:
            "line-clamp-2 max-w-full rounded-md px-2 py-0.5 type-control " +
            "[--text-control--font-weight:var(--font-weight-bold)] text-(--desk-shortcut-label-color) " +
            (isSelected ? "bg-(--desk-shortcut-selected-veil)" : ""),
          oncreate: (vnode: m.VnodeDOM) => hugWrappedLines(vnode.dom as HTMLElement),
          onupdate: (vnode: m.VnodeDOM) => hugWrappedLines(vnode.dom as HTMLElement),
        },
        label,
      ),
    ),
  ];
}

/** Narrow a name's box to its widest line. A box whose text wraps is as wide as the room it was given,
 *  whatever the lines came to, so a patch behind it (a selected name's, or a theme's own) would stand out
 *  past a short pair of lines ("Style" over "Guide"); no style asks for the width of the lines themselves,
 *  so they are measured. Once per name, room and set of fonts: a redraw that changed none of them measures
 *  nothing. The lines are read on screen, where a lifted icon is drawn larger, and taken back to the box's
 *  own scale. */
export function hugWrappedLines(box: HTMLElement): void {
  redrawOnceFontsLoad();
  const room = box.parentElement?.clientWidth ?? 0;
  const measured = `${box.textContent}|${room}|${document.fonts?.status ?? ""}`;
  if (box.dataset.hugged === measured) return;
  box.style.width = "";
  if (box.offsetWidth === 0) return;
  box.dataset.hugged = measured;
  const text = document.createRange();
  text.selectNodeContents(box);
  const lines = typeof text.getClientRects === "function" ? [...text.getClientRects()] : [];
  if (lines.length < 2) return;
  const scale = box.getBoundingClientRect().width / box.offsetWidth;
  const widest = Math.max(...lines.map((line) => line.width)) / scale;
  const style = getComputedStyle(box);
  const sides = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
  box.style.width = `${Math.ceil(widest + sides)}px`;
}

let isAwaitingFonts = false;

/** A name measured in a stand-in font wraps differently in its own: nothing redraws when the font arrives, so one
 *  redraw is asked for then, and the names measure again under the new set of fonts. */
function redrawOnceFontsLoad(): void {
  if (isAwaitingFonts || document.fonts?.status !== "loading") return;
  isAwaitingFonts = true;
  void document.fonts.ready.then(() => {
    isAwaitingFonts = false;
    m.redraw();
  });
}

/** The hover text a shortcut owes: why it is faint, or nothing when it is ready. */
export function shortcutTooltip(label: string, isStopped: boolean, isConnecting: boolean): string | null {
  if (isConnecting) return CONNECTING_TOOLTIP;
  return isStopped ? `${label}: not running` : null;
}

/** What being in the hand comes to, spelled once for the render and for the per-frame paint of the drag:
 *  the icon translated out of its cell and grown, over everything, with nothing eased so it tracks the
 *  pointer exactly. Resting (``null``) clears all three. */
export function liftStyle(lift: PixelPoint | null): LiftStyle {
  if (lift === null) return { transform: "", transition: "", zIndex: "" };
  return {
    transform: `translate(${lift.x}px, ${lift.y}px) scale(var(--desk-shortcut-lift-scale))`,
    transition: "none",
    zIndex: "var(--layer-floating)",
  };
}

/** Write the lift onto an icon outside any redraw. */
export function applyLiftStyle(element: HTMLElement, lift: PixelPoint | null): void {
  Object.assign(element.style, liftStyle(lift));
}

/** Write a dropped icon's landing straight onto it: the cell it landed in, the lift cleared, and the slide
 *  off for this one frame -- the hand left it at that cell, so sliding it over from the cell it was picked up
 *  in would take it backwards. The next render writes the same box and lets the slide back on. */
export function applyDropStyle(element: HTMLElement, rect: PixelRect): void {
  Object.assign(element.style, rectStyle(rect), { transform: "", transition: "none", zIndex: "" });
}

export function ShortcutIcon(): m.Component<ShortcutIconAttrs> {
  return {
    view(vnode) {
      const {
        shortcut,
        cell,
        rect,
        app,
        isAppsLoaded,
        isSelected,
        lift,
        isSliding,
        isRunOnClick,
        isStopped,
        onSelect,
        onRun,
        onContextMenu,
      } = vnode.attrs;
      const key = shortcutKey(shortcut.target.app, shortcut.target.launch);
      const label = shortcutLabel(shortcut, app);
      const isConnecting = app === undefined && !isAppsLoaded;
      return m(
        "button",
        {
          type: "button",
          "data-shortcut": key,
          "data-cell": `${cell.column},${cell.row}`,
          "data-connecting": isConnecting ? "true" : null,
          "data-lifted": lift === null ? null : "true",
          "aria-pressed": isSelected ? "true" : "false",
          ...partAttrs("shortcut"),
          class:
            "shortcut group absolute flex cursor-grab flex-col items-center justify-start " +
            "px-(--desk-cell-gap) text-center outline-none touch-none select-none " +
            // An icon that is not in the hand slides between cells, which is how the desktop shows where the
            // one in the hand would land. The one in the hand is not transitioned at all: it tracks the pointer.
            (isSliding && lift === null
              ? "motion-safe:transition-[left,top] duration-(--desk-shortcut-slide) ease-out "
              : "") +
            (isStopped || isConnecting ? "text-content-subtlest" : "text-content"),
          style: { ...rectStyle(rect), ...liftStyle(lift) },
          ...hoverTooltipAttrs(shortcutTooltip(label, isStopped, isConnecting)),
          onclick: isRunOnClick ? onRun : onSelect,
          // A double tap's dblclick follows two clicks that already ran the shortcut.
          ondblclick: (event: MouseEvent) => {
            event.preventDefault();
            if (!isRunOnClick) onRun();
          },
          onkeydown: (event: KeyboardEvent) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              onRun();
            }
          },
          oncontextmenu: (event: MouseEvent) => {
            event.preventDefault();
            onContextMenu(event.clientX, event.clientY, targetElementOf(event));
          },
        },
        // The box wraps the icon and the name, and starts at the cell's top: every icon then sits
        // on one line across the grid and every name starts on one, whatever wraps to a second
        // line. What the cell leaves under it is the gap to the shortcut below.
        m(
          "span",
          {
            class:
              "shortcut-highlight flex w-full flex-col items-center gap-2.5 rounded-md p-1 " +
              "group-focus-visible:outline-2 group-focus-visible:outline-border-focused",
          },
          shortcutContent(app, label, lift !== null, isSelected),
        ),
      );
    },
  };
}

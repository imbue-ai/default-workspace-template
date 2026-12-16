/**
 * The floating entries (pinned-taskbar-entries plan section 4.2): a pinned entry a client popped out of
 * the bar, drawn in a layer above every window and live page inside the backdrop's stacking context,
 * at the theme's sticky level. The layer is inert; only each entry's own box takes a press. An entry is a
 * square button at the client's stored position (the drag is the gesture layer's, bound by
 * ``data-pinned-entry``) showing whether its window is shown or minimized the way the bar entry does. In
 * ``plain`` style it draws the app's icon, which brings its own tile; in ``avatar`` style, the workspace's
 * avatar wearing the current mood. Neither is given a tile of the chrome's own. The avatar is held out of sight
 * while a page draws the agent's character itself, or the character flies here from a page
 * (``shell:avatar-hold``, ``shell:avatar-flight``): laid out where it is, so a flight can find it, but unseen and
 * out of reach. While it visits a window (``model/avatarVisit.ts``) it is drawn there, spinning out and in
 * (``avatarSpin.ts``), at rest and with no shadow on the floor, and what it says is drawn at its right
 * (``AvatarSpeech``).
 */

import m from "mithril";
import { targetElementOf } from "@imbue/workspace-ui/src/context_menu_rows";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import type { PixelRect } from "../geometry/frames";
import type { AvatarSpin } from "../model/avatarVisit";
import type { AvatarState, TaskbarEntry } from "../reducers/desktopState";
import { entryStyleParts } from "./AvatarImage";
import { AvatarSpeech } from "./AvatarSpeech";
import { showAvatarSpin, stopAvatarSpin } from "./avatarSpin";
import { rectStyle } from "./pixelStyle";

/** The intrinsic size the glyph markup carries; the drawing fills the tile (``[&>svg]:size-full``). */
const FLOATING_GLYPH_MARKUP_SIZE = 32;

/** The floating avatar's drawing while it is the agent's character: where a page's character flies to. */
export const FLOATING_CHARACTER_SELECTOR =
  '[data-floating-entries] [data-pinned-entry][data-entry-style="avatar"] [data-avatar-kind="character"]';

/** The avatar's visit to a window as this redraw draws it. */
export interface FloatingAvatarVisit {
  /** Where the avatar is drawn at the window, or null while it is at home. */
  readonly rect: PixelRect | null;
  readonly spin: AvatarSpin | null;
  /** Every line the visit says, and the one said now (null between lines). */
  readonly lines: readonly string[];
  readonly line: string | null;
}

export interface FloatingEntriesAttrs {
  readonly entries: readonly TaskbarEntry[];
  readonly avatar: AvatarState;
  /** Whether the avatar is held out of sight. */
  readonly isAvatarHeld: boolean;
  /** Raised as a page's character lands as the avatar, which the avatar answers with a landing. */
  readonly avatarLandingCount: number;
  /** The avatar's visit to a window, or null with none under way. */
  readonly avatarVisit: FloatingAvatarVisit | null;
  /** Where each entry's box is, in backdrop pixels (the drag's rectangle while one moves it). */
  readonly rectOf: (entry: TaskbarEntry) => PixelRect;
  readonly openMenuWindowId: string | null;
  readonly onClick: (windowId: string) => void;
  readonly onContextMenu: (windowId: string, x: number, y: number, target: Element) => void;
}

/** The bubble of the avatar's visit, while the avatar is drawn at the window. */
function speechOf(attrs: FloatingEntriesAttrs): m.Children {
  const visit = attrs.avatarVisit;
  if (visit === null || visit.rect === null) return null;
  return m(AvatarSpeech, { avatar: visit.rect, lines: visit.lines, line: visit.line });
}

export const FloatingEntries: m.Component<FloatingEntriesAttrs> = {
  view(vnode) {
    const attrs = vnode.attrs;
    return m(
      "div",
      { "data-floating-entries": "", class: "floating-entries pointer-events-none absolute inset-0 z-floating" },
      attrs.entries.map((entry) => {
        const style = entry.look?.style ?? "plain";
        const visit = style === "avatar" ? attrs.avatarVisit : null;
        const awayRect = visit?.rect ?? null;
        const rect = awayRect ?? attrs.rectOf(entry);
        const isMenuOpen = attrs.openMenuWindowId === entry.window.id;
        const parts = entryStyleParts(
          entry,
          attrs.avatar,
          FLOATING_GLYPH_MARKUP_SIZE,
          "size-full",
          attrs.avatarLandingCount,
          // Visiting, it is not shown at work: it has come to say something.
          awayRect === null ? null : "idle",
        );
        const { isAvatar, tooltip } = parts;
        const spin = isAvatar ? (visit?.spin ?? null) : null;
        return m(
          "button",
          {
            key: entry.window.id,
            type: "button",
            "data-pinned-entry": entry.window.app,
            "data-entry-mode": "floating",
            "data-entry-style": style,
            ...parts.attrs,
            "data-minimized": entry.isMinimized ? "true" : "false",
            "data-detached": entry.isDetached ? "true" : "false",
            "data-focused": entry.isFocused ? "true" : "false",
            "aria-pressed": entry.isFocused ? "true" : "false",
            "aria-label": tooltip,
            "data-held": isAvatar && attrs.isAvatarHeld ? "true" : undefined,
            "data-avatar-away": awayRect === null ? undefined : "true",
            class:
              "floating-entry pointer-events-auto absolute flex cursor-pointer items-center justify-center " +
              "touch-none select-none focus-ring-gap " +
              (isAvatar
                ? "rounded-xl border-0 bg-transparent p-0 [&>img]:size-full "
                : // The icon brings its own tile (`docs/system/app-icons.md`), so this box paints nothing and
                  // pads nothing, the way a backdrop shortcut does not: a surface and 8px of padding around a
                  // tile framed it in a second one, which is the pale edge the avatar loses when it is
                  // switched to the icon. The corner is the tile's own 32 per cent rather than a fixed
                  // radius, so the shadow traces the drawing at whatever size the entry is. The hover is the
                  // tile growing and the open menu is a ring, since a tint behind the tile cannot be seen.
                  // The text colour still matters: the built-in glyph for a window whose app the registry no
                  // longer has is the one drawing here that takes it.
                  "rounded-squircle border-0 bg-transparent p-0 [&>svg]:size-full transition-transform " +
                  "hover:scale-110 " +
                  (entry.isFocused ? "text-content shadow-overlay " : "text-content-subtle shadow-raised ")) +
              // Out of sight here either way: minimized, or shown in a desktop window of the chrome's own.
              // Not the avatar, though: dimming a character reads as unwell rather than as put away.
              (!isAvatar && (entry.isMinimized || entry.isDetached) ? "opacity-dimmed " : "") +
              (isMenuOpen && !isAvatar ? "outline-2 outline-offset-2 outline-border-focused " : "") +
              (isAvatar && attrs.isAvatarHeld ? "invisible" : ""),
            style: rectStyle(rect),
            // Above for the avatar: it floats just over the taskbar, and the shared flip only fires
            // on viewport overflow, so the below placement would land the bubble on the bar.
            ...hoverTooltipAttrs(tooltip, isAvatar ? "above" : "below"),
            oncreate: (created: m.VnodeDOM) => showAvatarSpin(created.dom as HTMLElement, spin),
            onupdate: (updated: m.VnodeDOM) => showAvatarSpin(updated.dom as HTMLElement, spin),
            onremove: (removed: m.VnodeDOM) => stopAvatarSpin(removed.dom),
            onclick: () => attrs.onClick(entry.window.id),
            oncontextmenu: (event: MouseEvent) => {
              event.preventDefault();
              attrs.onContextMenu(entry.window.id, event.clientX, event.clientY, targetElementOf(event));
            },
          },
          parts.image,
        );
      }),
      speechOf(attrs),
    );
  },
};

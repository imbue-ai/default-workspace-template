/**
 * A window's icon on the phone (the pill, the windows sheet's rows): the workspace's avatar for a pinned window
 * whose pin draws it, else the window's glyph (a preview frame's outline, or the app's own). The bar's chat control
 * is the avatar alone.
 */

import m from "mithril";
import type { AppRecord, WindowRecord } from "../../model/records";
import type { AvatarState } from "../../reducers/desktopState";
import { AvatarImage } from "../AvatarImage";
import { windowGlyph } from "../glyphs";

const ICON_BOX_CLASS = "flex shrink-0 items-center justify-center overflow-hidden [&>svg]:size-full";

/** The workspace's avatar in a round box that ``sizeClass`` sizes (and names, where a caller needs to). */
export function avatarIcon(avatar: AvatarState, sizeClass: string): m.Children {
  return m(
    "span",
    { class: `${sizeClass} ${ICON_BOX_CLASS} rounded-full bg-surface-raised` },
    m(AvatarImage, {
      design: avatar.design,
      defaultDesign: avatar.defaultDesign,
      mood: avatar.status.mood,
      class: "size-full object-contain",
    }),
  );
}

/** ``sizeClass`` sizes the box (and names it, where a caller needs to); ``glyphSize`` is the glyph's px. */
export function windowIcon(
  window: WindowRecord,
  app: AppRecord | undefined,
  avatar: AvatarState,
  sizeClass: string,
  glyphSize: number,
): m.Children {
  if (window.is_pinned && app?.pin?.style === "avatar") return avatarIcon(avatar, sizeClass);
  return m(
    "span",
    { class: `${sizeClass} ${ICON_BOX_CLASS} rounded-(--desk-icon-radius)` },
    m.trust(windowGlyph(app, glyphSize)),
  );
}

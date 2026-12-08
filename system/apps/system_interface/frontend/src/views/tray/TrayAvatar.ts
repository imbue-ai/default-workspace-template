/**
 * One picture in the tray (the multiplayer spec, section 6.2): a person's profile picture, a monogram on their
 * colour when there is none, an invited email's dashed circle with an envelope, a visiting agent's monogram
 * tile, or the neutral silhouette of the owner of a workspace that has not shared (section 6.3). Drawn at the size
 * the caller gives, faded while the entry is not here.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { RosterParticipant } from "../../model/records";
import { OWNER_KEY, monogramOf } from "../../model/Roster";

/** How an entry that is not here is drawn: at the disabled opacity, over the bar's surface so a faded face never
 *  shows the one behind it. */
const DISCONNECTED_CLASS = "opacity-disabled ";

export interface TrayAvatarAttrs {
  readonly entry: RosterParticipant;
  readonly sizePx: number;
  readonly isFaded: boolean;
}

const ENVELOPE_GLYPH_SIZE = 16;
const SILHOUETTE_GLYPH_SIZE = 20;
const BASE_CLASS = "tray-avatar flex shrink-0 items-center justify-center overflow-hidden select-none ";
/** A monogram, in place of a picture: caption at medium. */
const MONOGRAM_CLASS = "type-caption font-medium ";

export const TrayAvatar: m.ClosureComponent<TrayAvatarAttrs> = () => {
  // The picture URL whose load failed: the monogram stands in for it (a profile URL can 404 or expire),
  // until the roster offers a different URL, which is tried afresh.
  let failedUrl: string | null = null;
  return {
    view(vnode) {
      const { entry, sizePx, isFaded } = vnode.attrs;
      const style: Record<string, string> = { width: `${sizePx}px`, height: `${sizePx}px` };
      const base = BASE_CLASS + (isFaded ? DISCONNECTED_CLASS : "");
      if (entry.kind === "invited") {
        return m(
          "span",
          {
            class: `${base}rounded-full border border-dashed border-border-strong bg-surface-raised text-content-subtlest`,
            style,
            "data-tray-avatar": "invited",
          },
          m.trust(icon("mail", { size: ENVELOPE_GLYPH_SIZE })),
        );
      }
      if (entry.kind === "visiting_agent") {
        return m(
          "span",
          {
            class: `${base}${MONOGRAM_CLASS}rounded-squircle bg-surface-sunken text-content-subtle`,
            style,
            "data-tray-avatar": "visiting-agent",
          },
          monogramOf(entry),
        );
      }
      if (entry.key === OWNER_KEY) {
        return m(
          "span",
          {
            class: `${base}rounded-full bg-surface-sunken text-content-subtle`,
            style,
            "data-tray-avatar": "owner",
          },
          m.trust(icon("user", { size: SILHOUETTE_GLYPH_SIZE })),
        );
      }
      // An empty URL is no picture, and a URL that failed to load falls back to the monogram too.
      const pictureUrl = entry.profile_picture_url || null;
      const hasPicture = pictureUrl !== null && pictureUrl !== failedUrl;
      if (!hasPicture) style["--fill-color"] = entry.color;
      return m(
        "span",
        {
          class:
            `${base}${MONOGRAM_CLASS}rounded-full ` +
            (hasPicture ? "bg-surface-raised text-content-subtle" : "bg-fill text-content-on-fill"),
          style,
          "data-tray-avatar": "person",
        },
        hasPicture
          ? m("img", {
              class: "h-full w-full object-cover",
              src: pictureUrl,
              alt: monogramOf(entry),
              draggable: false,
              onerror: () => {
                failedUrl = pictureUrl;
              },
            })
          : monogramOf(entry),
      );
    },
  };
};

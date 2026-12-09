/**
 * One picture in the tray (the multiplayer spec, section 6.2), as the shared avatar draws it: a person's profile
 * picture or their monogram on their colour, an invited email's dashed circle with an envelope, a visiting agent's
 * monogram tile, or the neutral silhouette of the owner of a workspace that has not shared (section 6.3). Drawn at
 * the size the caller gives, faded while the entry is not here.
 */

import m from "mithril";
import { Avatar } from "@imbue/workspace-ui/src/components/Avatar";
import type { RosterParticipant } from "../../model/records";
import { OWNER_KEY } from "../../model/Roster";

export interface TrayAvatarAttrs {
  readonly entry: RosterParticipant;
  readonly sizePx: number;
  readonly isFaded: boolean;
}

type TrayAvatarKind = "invited" | "visiting-agent" | "owner" | "person";

function kindOf(entry: RosterParticipant): TrayAvatarKind {
  if (entry.kind === "invited") return "invited";
  if (entry.kind === "visiting_agent") return "visiting-agent";
  return entry.key === OWNER_KEY ? "owner" : "person";
}

export const TrayAvatar: m.Component<TrayAvatarAttrs> = {
  view(vnode) {
    const { entry, sizePx, isFaded } = vnode.attrs;
    const kind = kindOf(entry);
    const isPerson = kind === "person";
    return m(Avatar, {
      name: entry.display_name,
      email: entry.email,
      pictureUrl: isPerson ? entry.profile_picture_url : null,
      color: isPerson ? entry.color : null,
      size: sizePx,
      shape: kind === "visiting-agent" ? "squircle" : "circle",
      variant: kind === "invited" ? "invited" : "person",
      glyph: kind === "owner" ? "user" : undefined,
      extra: isFaded ? "opacity-disabled" : "",
      "data-tray-avatar": kind,
    });
  },
};

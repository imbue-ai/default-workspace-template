/**
 * A participant's picture, as every surface of the chat draws it: the workspace's `Avatar`, named by a tooltip,
 * and the gutter a turn's face stands in.
 */

import m from "mithril";
import { Avatar, type AvatarAttrs } from "@imbue/workspace-ui/src/components/Avatar";

/** The side of the face beside a turn's bubble, the agent's or another person's. The face and the gap beside it make
 *  up `--width-face-gutter` in style.css. */
export const TURN_FACE_SIZE_PX = 24;

/** The column a turn's bubble starts in: one face and the gap beside it in from the row's edge (`--width-face-gutter`
 *  in style.css). A margin, so a row in the message list's stretching flex column keeps the column's right edge. */
export const FACE_COLUMN_CLASS = "ml-(--width-face-gutter)";

/** The composer column's set-in by the face gutter, so the box and what stands about it start where an agent's
 *  bubbles do; none where the gutter holds something of its own instead (``isGutterHeld``: the phone layout's
 *  tools button beside the composer). Leads with a space, to append to a class list. */
export function faceGutterInset(isGutterHeld: boolean): string {
  return isGutterHeld ? "" : " pl-(--width-face-gutter)";
}

export interface ParticipantPictureAttrs {
  readonly name: string;
  readonly pictureUrl: string | null;
  /** The frame's side, in CSS px. */
  readonly size: number;
  /** The participant's roster colour, the monogram's fill; null or absent for the neutral fill. */
  readonly color?: string | null;
  readonly extra?: string;
}

export function participantPicture(attrs: ParticipantPictureAttrs): m.Vnode<AvatarAttrs> {
  return m(Avatar, {
    name: attrs.name,
    pictureUrl: attrs.pictureUrl,
    color: attrs.color,
    size: attrs.size,
    extra: attrs.extra,
    tooltip: true,
    "data-participant-picture": "",
  });
}

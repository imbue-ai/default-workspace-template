/**
 * A participant's picture, as every surface of the chat draws it: their profile picture in a round frame, or a
 * monogram of their name when they have none (an invited email, a visiting agent, the owner of an unshared
 * workspace) or when the picture's URL would not load (a profile URL can 404 or expire). The monogram sits on the
 * participant's roster colour, as the desktop's tray draws it, so a person without a picture looks the same on
 * every surface; with no colour known it sits on a neutral fill.
 */

import m from "mithril";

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

/** The first letter of a name, uppercased; "?" for an empty one. */
export function monogramOf(name: string): string {
  const first = name.trim().slice(0, 1);
  return first ? first.toUpperCase() : "?";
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

const ParticipantPicture: m.ClosureComponent<ParticipantPictureAttrs> = () => {
  // The picture URL whose load failed: the monogram stands in for it, until a different URL is tried afresh.
  let failedUrl: string | null = null;
  return {
    view(vnode) {
      const attrs = vnode.attrs;
      // An empty URL is no picture, and a URL that failed to load falls back to the monogram too.
      const pictureUrl = attrs.pictureUrl || null;
      const hasPicture = pictureUrl !== null && pictureUrl !== failedUrl;
      const color = attrs.color ?? null;
      const isColored = !hasPicture && color !== null;
      // The size is the caller's geometry and the colour is the person's own (data), so both ride inline; the
      // monogram is caption at medium, or micro on a picture too small to hold it.
      const style =
        `width: ${attrs.size}px; height: ${attrs.size}px` + (isColored ? `; background-color: ${color}` : "");
      const monogramRole = attrs.size >= TURN_FACE_SIZE_PX ? "type-caption" : "type-micro";
      return m(
        "span",
        {
          class:
            `participant-picture flex shrink-0 select-none items-center justify-center overflow-hidden rounded-full ${monogramRole} font-medium ` +
            (isColored ? "text-primary-content " : "bg-neutral-subtle-surface text-content-secondary ") +
            (attrs.extra ?? ""),
          style,
          title: attrs.name,
          "data-participant-picture": "",
        },
        hasPicture
          ? m("img", {
              class: "h-full w-full object-cover",
              src: pictureUrl,
              alt: monogramOf(attrs.name),
              onerror: () => {
                failedUrl = pictureUrl;
              },
            })
          : monogramOf(attrs.name),
      );
    },
  };
};

export function participantPicture(attrs: ParticipantPictureAttrs): m.Vnode<ParticipantPictureAttrs> {
  return m(ParticipantPicture, attrs);
}

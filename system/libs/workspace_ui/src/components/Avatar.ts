/* Avatar: one participant's picture, drawn the same on every surface. Their profile picture in a round frame; a
 * monogram of their name when they have none or its URL will not load (a profile URL can 404 or expire). The
 * monogram sits on the person's own colour, or on the neutral fill when no colour is known.
 *
 * The size is the caller's geometry and the colour is the person's (data), so both go inline. Keep every utility
 * name a contiguous literal. */

import m from "mithril";
import { partAttrs } from "../themes/parts";
import { splitAttrs } from "./attrs";
import { hoverTooltipAttrs } from "./hoverTooltip";
import { icon, type IconName, type IconSize } from "./icons";

/** Up to two initials: the first letters of the first and last words of the name, or of the email when there is
 *  no name; "?" when there is neither. */
export function monogramOf(name: string, email: string | null = null): string {
  const source = name.trim() || email || "";
  const words = source.split(/\s+/).filter((word) => word !== "");
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0].slice(0, 1).toUpperCase();
  return (words[0].slice(0, 1) + words[words.length - 1].slice(0, 1)).toUpperCase();
}

export interface AvatarAttrs extends m.Attributes {
  name: string;
  /** What the monogram is made from when the name is empty. */
  email?: string | null;
  /** The profile picture; null, absent or empty for the monogram. */
  pictureUrl?: string | null;
  /** The person's own colour, the monogram's fill; null or absent for the neutral fill. */
  color?: string | null;
  /** The frame's side, in CSS px. */
  size: number;
  /** A person is a circle; an agent or an app is a squircle. Default circle. */
  shape?: "circle" | "squircle";
  /** `invited` is someone asked but not here yet: a dashed circle holding an envelope, whatever else is given. */
  variant?: "person" | "invited";
  /** A glyph in place of the monogram, on the neutral fill: the silhouette of someone with no name to show. */
  glyph?: IconName;
  /** Show the name in a tooltip under the pointer. */
  tooltip?: boolean;
  extra?: string;
}

const OWN_KEYS = [
  "name",
  "email",
  "pictureUrl",
  "color",
  "size",
  "shape",
  "variant",
  "glyph",
  "tooltip",
  "extra",
] as const;

const BASE_CLASS = "avatar flex shrink-0 select-none items-center justify-center overflow-hidden font-medium";
const INVITED_CLASS = "rounded-full border border-dashed border-border-strong bg-surface-raised text-content-subtlest";
const COLORED_CLASS = "bg-fill text-content-on-fill";
const NEUTRAL_CLASS = "bg-surface-neutral text-content-subtle";
/** Below this side the monogram is micro text; from it up, caption. */
const CAPTION_FROM_PX = 24;
/** A glyph fills this share of the frame, held to the icon scale's 12 to 20. */
function glyphSize(size: number): IconSize {
  return size >= 32 ? 20 : size >= 24 ? 16 : 12;
}

export const Avatar: m.ClosureComponent<AvatarAttrs> = () => {
  // The picture URL whose load failed: the monogram stands in for it, until a different URL is tried afresh.
  let failedUrl: string | null = null;
  return {
    view(vnode) {
      const { name, email = null, color = null, size, shape = "circle", variant = "person", glyph } = vnode.attrs;
      const pictureUrl = vnode.attrs.pictureUrl || null;
      const isInvited = variant === "invited";
      const hasPicture = !isInvited && glyph === undefined && pictureUrl !== null && pictureUrl !== failedUrl;
      const isColored = !isInvited && glyph === undefined && !hasPicture && color !== null && color !== "";
      const style: Record<string, string> = { width: `${size}px`, height: `${size}px` };
      if (isColored) style["--fill-color"] = color;
      const parts = [
        BASE_CLASS,
        size >= CAPTION_FROM_PX ? "type-caption" : "type-micro",
        isInvited
          ? INVITED_CLASS
          : `${shape === "squircle" ? "rounded-squircle" : "rounded-full"} ${isColored ? COLORED_CLASS : NEUTRAL_CLASS}`,
      ];
      if (vnode.attrs.extra !== undefined && vnode.attrs.extra !== "") parts.push(vnode.attrs.extra);
      const monogram = monogramOf(name, email);
      return m(
        "span",
        {
          class: parts.join(" "),
          style,
          ...partAttrs("person-avatar"),
          "data-avatar": isInvited ? "invited" : hasPicture ? "picture" : glyph !== undefined ? "glyph" : "monogram",
          ...(vnode.attrs.tooltip === true ? hoverTooltipAttrs(name || email) : null),
          ...splitAttrs(vnode.attrs, OWN_KEYS),
        },
        isInvited
          ? m.trust(icon("mail", { size: glyphSize(size) }))
          : glyph !== undefined
            ? m.trust(icon(glyph, { size: glyphSize(size) }))
            : hasPicture
              ? m("img", {
                  class: "h-full w-full object-cover",
                  src: pictureUrl,
                  alt: monogram,
                  draggable: false,
                  onerror: () => {
                    failedUrl = pictureUrl;
                  },
                })
              : monogram,
      );
    },
  };
};

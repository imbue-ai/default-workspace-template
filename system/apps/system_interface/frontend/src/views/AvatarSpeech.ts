/**
 * What the avatar says while it visits a window (``model/avatarVisit.ts``): a speech bubble at the avatar's right,
 * centred on it, its tail pointing back at it, drawn as the tour's bubble is (``bubbleView``) and holding no control.
 * It lies in the floating entries' layer, placed from the avatar's own box, so it moves with the avatar, and takes no
 * press. A polite live region is there from the avatar's arrival at the window, before its first line, until it
 * leaves, so each line is read out as it is said. Each line fades in as it is said; every line's height is measured
 * from the start, so the bubble takes each one's size as it comes.
 */

import m from "mithril";
import { AVATAR_SPEECH_GAP_PX, AVATAR_SPEECH_WIDTH_PX } from "../geometry/avatarVisitSpot";
import type { PixelRect } from "../geometry/frames";
import { bubbleView } from "./TourCard";

export interface AvatarSpeechAttrs {
  /** The avatar's box, in the layer's pixels. */
  readonly avatar: PixelRect;
  /** Every line the visit says, each measured before it is said. */
  readonly lines: readonly string[];
  /** The line said now, or null between lines. */
  readonly line: string | null;
}

/** The bubble's own classes: the tour card's text colour, a little tighter round the words. */
const BUBBLE_CLASS = "absolute left-0 px-4 py-3 text-content";

export function AvatarSpeech(): m.Component<AvatarSpeechAttrs> {
  /** Each line's bubble height, once measured. */
  const heightByLine = new Map<string, number>();

  function measure(vnode: m.VnodeDOM<AvatarSpeechAttrs>): void {
    let isChanged = false;
    for (const element of (vnode.dom as HTMLElement).querySelectorAll<HTMLElement>("[data-avatar-speech-measure]")) {
      const line = element.dataset.avatarSpeechMeasure ?? "";
      const height = element.offsetHeight;
      if (height > 0 && heightByLine.get(line) !== height) {
        heightByLine.set(line, height);
        isChanged = true;
      }
    }
    if (isChanged) m.redraw();
  }

  return {
    oncreate: measure,
    onupdate: measure,
    view(vnode) {
      const { avatar, lines, line } = vnode.attrs;
      const height = line === null ? undefined : heightByLine.get(line);
      return m(
        "div",
        {
          "data-avatar-speech": line ?? "",
          role: "status",
          "aria-live": "polite",
          class: "pointer-events-none absolute",
          style: {
            left: `${avatar.x + avatar.width + AVATAR_SPEECH_GAP_PX}px`,
            top: `${avatar.y + avatar.height / 2}px`,
            width: `${AVATAR_SPEECH_WIDTH_PX}px`,
          },
        },
        [
          // Each line laid out unseen at the bubble's width, for its height.
          m(
            "div",
            { "aria-hidden": "true", class: "invisible absolute top-0 left-0 w-full" },
            lines.map((said) =>
              m("div", { key: said, "data-avatar-speech-measure": said, class: `${BUBBLE_CLASS} w-full` }, [
                m("p", { class: "m-0 type-body" }, said),
              ]),
            ),
          ),
          line === null
            ? null
            : m(
                "div",
                {
                  "data-avatar-speech-bubble": "",
                  class: `${BUBBLE_CLASS} w-full ${height === undefined ? "invisible" : ""}`,
                  style: { top: `${-(height ?? 0) / 2}px` },
                },
                [
                  bubbleView(
                    { side: "right", offset: (height ?? 0) / 2 },
                    { width: AVATAR_SPEECH_WIDTH_PX, height: height ?? 0 },
                    false,
                    true,
                  ),
                  // Keyed alone in its own fragment, so each new line is a new element and fades in afresh.
                  [m("p", { key: line, class: "avatar-speech-line relative m-0 type-body" }, line)],
                ],
              ),
        ],
      );
    },
  };
}

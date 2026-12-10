/**
 * A Showcase picture from the media bucket, with a placeholder standing in until the file is uploaded: the picture
 * fills its frame when it loads, and when the bucket answers that it has no such file (or anything else stops the
 * load) the frame shows a quiet label on the warm tint instead of the browser's broken-image icon. Uploading the
 * file is all it takes for the real picture to appear on the next load.
 */

import m from "mithril";

/** The frame's shape: the 16:9 demo, or the 9:16 reel. */
export type MediaAspect = "landscape" | "portrait";

const ASPECT_CLASS: Record<MediaAspect, string> = {
  landscape: "aspect-video",
  portrait: "aspect-9/16",
};

export interface ShowcasePictureAttrs {
  src: string;
  /** What the picture shows, for assistive tech; "" for a decorative one. */
  alt: string;
  aspect: MediaAspect;
  /** What the placeholder says while the file is missing. */
  placeholderLabel: string;
  /** The frame's own look on top of the shared aspect, clipping and tint: its radius, any hover motion. */
  frameClass: string;
}

export function ShowcasePicture(): m.Component<ShowcasePictureAttrs> {
  // The source that failed to load, so the same instance still tries a different one.
  let brokenSrc: string | null = null;

  return {
    view(vnode) {
      const { src, alt, aspect, placeholderLabel, frameClass } = vnode.attrs;
      const isMissing = src === "" || brokenSrc === src;
      return m(
        "span",
        {
          class: `getting-started-media getting-started-card-frame block ${ASPECT_CLASS[aspect]} overflow-hidden ${frameClass}`,
          "data-media-missing": isMissing ? "" : undefined,
        },
        isMissing
          ? m(
              "span",
              { class: "getting-started-meta flex h-full w-full items-center justify-center text-content-subtle" },
              placeholderLabel,
            )
          : m("img", {
              src,
              alt,
              loading: "lazy",
              class: "h-full w-full object-cover",
              onerror: () => {
                brokenSrc = src;
              },
            }),
      );
    },
  };
}

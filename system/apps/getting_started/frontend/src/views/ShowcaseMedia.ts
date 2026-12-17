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

/** Whether the person asked their system for less motion, in which case a demo never plays by itself. */
export function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

const PLAY_GLYPH =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="22" height="22" fill="currentColor" ' +
  'aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>';

export interface ShowcaseDemoAttrs {
  posterSrc: string;
  videoSrc: string;
  alt: string;
  placeholderLabel: string;
  /** Whether the demo should be playing: the caller sets it while the pointer is over (or focus is on) its card. */
  isActive: boolean;
  frameClass: string;
}

/**
 * An app's 16:9 demo: a still with a play button over it, which swaps for the looping, muted demo while the caller
 * says it is active (the pointer is over the card), and back to the still when it is not. The still shows the
 * placeholder until it is uploaded; a demo that is not uploaded yet, or that fails to load, leaves the still in
 * place. Someone who asked for less motion keeps the still.
 */
export function ShowcaseDemo(): m.Component<ShowcaseDemoAttrs> {
  let brokenPoster: string | null = null;
  let brokenVideo: string | null = null;

  return {
    view(vnode) {
      const { posterSrc, videoSrc, alt, placeholderLabel, isActive, frameClass } = vnode.attrs;
      const isPosterMissing = brokenPoster === posterSrc;
      const hasVideo = videoSrc !== "" && brokenVideo !== videoSrc;
      const isPlaying = isActive && hasVideo && !prefersReducedMotion();
      return m(
        "span",
        {
          class: `getting-started-media getting-started-demo getting-started-card-frame relative block aspect-video overflow-hidden ${frameClass}`,
          "data-media-missing": isPosterMissing && !isPlaying ? "" : undefined,
          "data-demo-playing": isPlaying ? "" : undefined,
        },
        [
          isPosterMissing
            ? m(
                "span",
                { class: "getting-started-meta flex h-full w-full items-end justify-center pb-4 text-content-subtle" },
                placeholderLabel,
              )
            : m("img", {
                src: posterSrc,
                alt,
                loading: "lazy",
                class: "h-full w-full object-cover",
                onerror: () => {
                  brokenPoster = posterSrc;
                },
              }),
          isPlaying
            ? m("video", {
                class: "absolute inset-0 h-full w-full object-cover",
                src: videoSrc,
                autoplay: true,
                muted: true,
                loop: true,
                playsinline: true,
                preload: "auto",
                "aria-hidden": "true",
                oncreate: (created: m.VnodeDOM) => {
                  // Muted must be set on the element itself for a browser to allow it to play without a click.
                  const video = created.dom as HTMLVideoElement;
                  video.muted = true;
                  void video.play?.()?.catch(() => undefined);
                },
                onerror: () => {
                  brokenVideo = videoSrc;
                },
              })
            : !hasVideo
              ? null
              : m(
                  "span",
                  {
                    class:
                      "getting-started-play pointer-events-none absolute top-1/2 left-1/2 flex size-14 -translate-x-1/2 " +
                      "-translate-y-1/2 items-center justify-center rounded-full text-content-inverse shadow-overlay",
                    "aria-hidden": "true",
                  },
                  m.trust(PLAY_GLYPH),
                ),
        ],
      );
    },
  };
}

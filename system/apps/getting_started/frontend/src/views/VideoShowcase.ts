/**
 * "See it in use", above Featured on the Showcase page: short videos of people using what they built, one at a
 * time in a carousel. Each slide is a portrait video on the left and, on the right, which slide this is, its title,
 * the person, what they do with it, and a button to the listing it shows. Arrows on either side and dots under the
 * panel move between slides, wrapping at the ends.
 *
 * The videos are not hosted yet, so ``SHOWCASE_VIDEOS`` holds placeholders: a slide with no ``videoUrl`` shows a
 * quiet frame that says the video is coming, and a slide whose listing the catalog does not carry shows no button.
 * Filling in a slide's ``videoUrl`` (and ``posterUrl``) is all it takes to show the real video.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { CatalogListing } from "../models/TemplateCatalog";
import { listingCaption } from "./TemplateShowcase";

export interface ShowcaseVideo {
  key: string;
  title: string;
  person: string;
  description: string;
  /** Where the video is; "" until it is hosted, which shows the placeholder frame. */
  videoUrl: string;
  /** A still to show before the video plays; "" for none. */
  posterUrl: string;
  /** The catalog listing the slide's button opens, as a shelf names it (a template's slug, or ``app:<name>``). */
  listingKey: string;
}

/** The slides, in order. Placeholders until the videos are hosted (see the module comment). */
export const SHOWCASE_VIDEOS: readonly ShowcaseVideo[] = [
  {
    key: "talk-to-write",
    title: "Writing an essay by talking it through",
    person: "Kanjun",
    description:
      "Kanjun spends 20 minutes a day walking around outside, talking through her ideas. Studio turns what she " +
      "says into a draft, then lets her write and edit it by voice.",
    videoUrl: "",
    posterUrl: "",
    listingKey: "talk-to-write",
  },
  {
    key: "second-video",
    title: "Another way people use Studio",
    person: "Coming soon",
    description: "A short video of someone using an app they built in Studio will go here.",
    videoUrl: "",
    posterUrl: "",
    listingKey: "",
  },
  {
    key: "third-video",
    title: "One more way people use Studio",
    person: "Coming soon",
    description: "A short video of someone using an app they built in Studio will go here.",
    videoUrl: "",
    posterUrl: "",
    listingKey: "",
  },
];

/** The slide one step from ``index`` in ``direction``, wrapping at both ends. */
export function stepSlide(index: number, direction: -1 | 1, count: number): number {
  return count === 0 ? 0 : (index + direction + count) % count;
}

const ARROW_GLYPH_SIZE = 20;
const PLAY_GLYPH =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="28" height="28" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>';

export interface VideoShowcaseAttrs {
  videos: readonly ShowcaseVideo[];
  /** The listing a slide's button opens, or null when the catalog does not carry it (the button is left out). */
  findListing: (listingKey: string) => CatalogListing | null;
  onPick: (listing: CatalogListing) => void;
}

export function VideoShowcase(): m.Component<VideoShowcaseAttrs> {
  let index = 0;

  function arrow(direction: -1 | 1, count: number): m.Vnode {
    const isNext = direction === 1;
    return m(
      "button",
      {
        type: "button",
        class:
          `getting-started-video-arrow absolute top-1/2 ${isNext ? "right-4" : "left-4"} z-floating flex size-12 ` +
          "-translate-y-1/2 cursor-pointer items-center justify-center rounded-full border border-border " +
          "bg-surface-raised text-content shadow-raised hover:bg-neutral-hover focus-ring-gap max-phone:hidden",
        "aria-label": isNext ? "Next video" : "Previous video",
        "data-video-step": isNext ? "next" : "previous",
        onclick: () => {
          index = stepSlide(index, direction, count);
        },
      },
      m.trust(icon(isNext ? "chevron-right" : "chevron-left", { size: ARROW_GLYPH_SIZE })),
    );
  }

  function videoFrame(video: ShowcaseVideo): m.Vnode {
    return m(
      "div",
      {
        class:
          "getting-started-video-frame relative aspect-9/16 w-full max-w-[220px] shrink-0 overflow-hidden rounded-xl " +
          "bg-surface-inverse shadow-overlay",
      },
      video.videoUrl === ""
        ? m(
            "div",
            {
              class:
                "getting-started-video-placeholder flex h-full w-full flex-col items-center justify-center gap-3 " +
                "text-content-inverse-subtle",
              "data-video-placeholder": "",
            },
            [
              m(
                "span",
                {
                  class: "flex size-14 items-center justify-center rounded-full border border-content-inverse-subtle",
                },
                m.trust(PLAY_GLYPH),
              ),
              m("span", { class: "getting-started-meta" }, "Video coming soon"),
            ],
          )
        : m("video", {
            key: video.key,
            class: "h-full w-full object-cover",
            src: video.videoUrl,
            poster: video.posterUrl === "" ? undefined : video.posterUrl,
            controls: true,
            playsinline: true,
            preload: "metadata",
            "aria-label": video.title,
          }),
    );
  }

  return {
    view(vnode) {
      const { videos, findListing, onPick } = vnode.attrs;
      if (videos.length === 0) return null;
      index = Math.min(index, videos.length - 1);
      const video = videos[index];
      const listing = video.listingKey === "" ? null : findListing(video.listingKey);
      return m("div", { class: "getting-started-videos", "data-videos": "" }, [
        m(
          "div",
          {
            class:
              "getting-started-card-frame relative flex items-center gap-10 rounded-xl px-24 py-8 " +
              "max-md:flex-col max-md:items-start max-md:px-6 max-md:py-6",
            "data-video": video.key,
          },
          [
            arrow(-1, videos.length),
            videoFrame(video),
            m("div", { class: "min-w-0 flex-1" }, [
              m(
                "p",
                { class: "getting-started-overline m-0 text-content-subtle" },
                `${index + 1} of ${videos.length}`,
              ),
              m("h3", { class: "getting-started-featured-title m-0 mt-3 text-content" }, video.title),
              m("p", { class: "getting-started-meta m-0 mt-2 text-content-subtle" }, video.person),
              m("p", { class: "getting-started-body m-0 mt-4 max-w-xl text-content" }, video.description),
              listing === null
                ? null
                : m(
                    "button",
                    {
                      type: "button",
                      class:
                        "getting-started-video-cta getting-started-popover-primary mt-6 cursor-pointer rounded-md " +
                        "bg-surface-primary-bold px-8 py-4 text-content-on-primary transition-colors duration-base " +
                        "hover:bg-primary-hover focus-ring-gap",
                      onclick: () => onPick(listing),
                    },
                    `See ${listingCaption(listing).title}`,
                  ),
            ]),
            arrow(1, videos.length),
          ],
        ),
        m(
          "div",
          { class: "mt-4 flex justify-center gap-2" },
          videos.map((each, position) =>
            m("button", {
              key: each.key,
              type: "button",
              class:
                "getting-started-video-dot h-2 cursor-pointer rounded-full transition-[width,background-color] " +
                "duration-slow focus-ring-gap " +
                (position === index ? "w-6 bg-content" : "w-2 bg-border-strong hover:bg-content-subtle"),
              "aria-label": `Show video ${position + 1}`,
              "aria-current": position === index ? "true" : undefined,
              onclick: () => {
                index = position;
              },
            }),
          ),
        ),
      ]);
    },
  };
}

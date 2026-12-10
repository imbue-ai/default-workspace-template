/**
 * "Featured" on the Showcase page: one grid of the apps Showcase presents (``SHOWCASE_APPS``), each drawn as the
 * brand's Inspirations page draws its work -- the app's looping 16:9 demo alone, rounded, with no card around it,
 * then the title in the display serif, who made it, and its one-line description. A demo not uploaded yet shows a
 * placeholder in its place. Picking a card is the page's business (it pops the app's details over the page), so
 * the components here only report the pick.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ShowcaseApp } from "./showcaseApps";
import { demoUrl } from "./showcaseApps";
import { ShowcasePicture } from "./ShowcaseMedia";

/** What the demo's placeholder says until the file is uploaded. */
export const DEMO_PLACEHOLDER_LABEL = "Demo coming soon";

export interface FeaturedCardAttrs {
  app: ShowcaseApp;
  onPick: (app: ShowcaseApp) => void;
}

/** One app, Inspirations-style: the demo alone, then the serif title, who made it, and the one-line description. */
export function FeaturedCard(): m.Component<FeaturedCardAttrs> {
  return {
    view(vnode) {
      const { app, onPick } = vnode.attrs;
      return m(
        "button",
        {
          type: "button",
          "data-app": app.slug,
          class:
            "getting-started-featured-card group flex w-full cursor-pointer flex-col rounded-xl text-left focus-ring-gap",
          onclick: () => onPick(app),
        },
        [
          m(
            "span",
            {
              class:
                "getting-started-featured-art block overflow-hidden rounded-xl transition-[box-shadow] duration-gesture " +
                "ease-out group-hover:shadow-overlay",
            },
            m(ShowcasePicture, {
              src: demoUrl(app),
              alt: `${app.title} in use`,
              aspect: "landscape",
              placeholderLabel: DEMO_PLACEHOLDER_LABEL,
              frameClass: "transition-[scale] duration-gesture ease-out group-hover:scale-102",
            }),
          ),
          m("span", { class: "getting-started-featured-title mt-5 block text-content" }, app.title),
          m("span", { class: "getting-started-meta mt-1 block text-content-subtlest" }, `by ${app.author}`),
          m("span", { class: "getting-started-body mt-3 line-clamp-3 block text-content" }, app.summary),
        ],
      );
    },
  };
}

export interface ShowcaseSectionAttrs {
  sectionKey: string;
  title: string;
  caption: string;
  apps: readonly ShowcaseApp[];
  onPick: (app: ShowcaseApp) => void;
  /** A link under the grid to see more somewhere else, or null for none. */
  seeMore: { label: string; url: string } | null;
}

/** A titled grid of cards: the overline on the left, its one-line caption on the right, a link under it. */
export function ShowcaseSection(): m.Component<ShowcaseSectionAttrs> {
  return {
    view(vnode) {
      const { sectionKey, title, caption, apps, onPick, seeMore } = vnode.attrs;
      return m("section", { class: "getting-started-showcase mt-10", "data-showcase": sectionKey }, [
        m("div", { class: "mb-5 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1" }, [
          m("h2", { class: "getting-started-overline text-content-subtle" }, title),
          m("p", { class: "getting-started-body text-content-subtlest" }, caption),
        ]),
        m(
          "div",
          { class: "grid grid-cols-3 gap-x-8 gap-y-12 @max-[820px]:grid-cols-2 @max-[520px]:grid-cols-1" },
          apps.map((app) => m(FeaturedCard, { key: app.slug, app, onPick })),
        ),
        seeMore === null
          ? null
          : m(
              "div",
              { class: "mt-10 flex justify-center" },
              m(
                "a",
                {
                  class:
                    "getting-started-see-more inline-flex items-center gap-1.5 rounded-sm px-2 text-content " +
                    "underline underline-offset-4 hover:bg-neutral-hover focus-ring-gap",
                  href: seeMore.url,
                  target: "_blank",
                  rel: "noopener noreferrer",
                },
                [m("span", seeMore.label), m.trust(icon("arrow-up-right", { size: 14 }))],
              ),
            ),
      ]);
    },
  };
}

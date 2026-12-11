/**
 * The app grid on the Showcase page: a row of category filters over a grid of the apps Showcase presents
 * (``SHOWCASE_APPS``), with no heading of its own. The filters are "Everything" with the count of apps, then each
 * category in ``SHOWCASE_TAGS``; picking one narrows the grid to the apps tagged with it. Each card is a pale green
 * tile: the app's still across its top (a placeholder until it is uploaded), then the title in the display serif,
 * its category tags, and its one-line description. The demo plays in the pop-over, not on the card. Picking a card
 * is the page's business (it pops the app's details over the page), so the components here only report the pick.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ShowcaseApp, ShowcaseTag } from "./showcaseApps";
import { SHOWCASE_TAGS, appsWithTag, mediaUrl } from "./showcaseApps";
import { ShowcasePicture } from "./ShowcaseMedia";

/** What a card's still says until the file is uploaded. */
export const CARD_PLACEHOLDER_LABEL = "Image coming soon";

/** What the demo's placeholder says until the file is uploaded. */
export const DEMO_PLACEHOLDER_LABEL = "Demo coming soon";

/** The filter that shows every app. */
export const EVERYTHING_LABEL = "Everything";

/** An app's category tags, as its card and pop-over show them. */
export function tagChips(tags: readonly ShowcaseTag[]): m.Vnode {
  return m(
    "span",
    { class: "getting-started-tags flex flex-wrap gap-2" },
    tags.map((tag) => m("span", { key: tag, class: "getting-started-tag" }, tag)),
  );
}

export interface FeaturedCardAttrs {
  app: ShowcaseApp;
  onPick: (app: ShowcaseApp) => void;
}

/** One app as a pale green tile: its still across the top, then the serif title, its tags, and its description. */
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
            "getting-started-featured-card group flex h-full w-full cursor-pointer flex-col overflow-hidden rounded-xl " +
            "text-left transition-[box-shadow] duration-gesture ease-out hover:shadow-overlay focus-ring-gap",
          onclick: () => onPick(app),
        },
        [
          m(
            "span",
            { class: "getting-started-featured-art block overflow-hidden" },
            m(ShowcasePicture, {
              src: mediaUrl(app.cardImage),
              alt: `${app.title} in use`,
              aspect: "landscape",
              placeholderLabel: CARD_PLACEHOLDER_LABEL,
              frameClass: "",
            }),
          ),
          m("span", { class: "flex flex-1 flex-col px-6 pt-6 pb-8" }, [
            m("span", { class: "getting-started-card-title block text-content" }, app.title),
            m("span", { class: "mt-3 block" }, tagChips(app.tags)),
            m("span", { class: "getting-started-body mt-4 line-clamp-5 block text-content" }, app.summary),
          ]),
        ],
      );
    },
  };
}

export interface ShowcaseSectionAttrs {
  sectionKey: string;
  /** The section's name for assistive tech; it has no visible heading. */
  label: string;
  apps: readonly ShowcaseApp[];
  onPick: (app: ShowcaseApp) => void;
  /** A link under the grid to see more somewhere else, or null for none. */
  seeMore: { label: string; url: string } | null;
}

/** A titled grid of cards with the category filters over it, and a link under it. */
export function ShowcaseSection(): m.Component<ShowcaseSectionAttrs> {
  // The category the grid is narrowed to, or null for everything.
  let selected: ShowcaseTag | null = null;

  function filter(label: string, tag: ShowcaseTag | null): m.Vnode {
    const isSelected = tag === selected;
    return m(
      "button",
      {
        key: label,
        type: "button",
        class: `getting-started-filter cursor-pointer focus-ring-gap${isSelected ? " is-selected" : ""}`,
        "aria-pressed": isSelected ? "true" : "false",
        "data-filter": tag ?? "everything",
        onclick: () => {
          selected = tag;
        },
      },
      label,
    );
  }

  return {
    view(vnode) {
      const { sectionKey, label, apps, onPick, seeMore } = vnode.attrs;
      const shown = appsWithTag(apps, selected);
      // No visible heading: the filters lead the section, and its label is for assistive tech.
      return m(
        "section",
        { class: "getting-started-showcase mt-10", "data-showcase": sectionKey, "aria-label": label },
        [
          m(
            "div",
            {
              class: "getting-started-filters mb-6 flex flex-wrap gap-2",
              role: "group",
              "aria-label": "Filter by category",
            },
            [filter(`${EVERYTHING_LABEL} (${apps.length})`, null), ...SHOWCASE_TAGS.map((tag) => filter(tag, tag))],
          ),
          m(
            "div",
            {
              class:
                "grid grid-cols-4 gap-6 @max-[1000px]:grid-cols-3 @max-[740px]:grid-cols-2 @max-[480px]:grid-cols-1",
            },
            shown.map((app) => m(FeaturedCard, { key: app.slug, app, onPick })),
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
        ],
      );
    },
  };
}

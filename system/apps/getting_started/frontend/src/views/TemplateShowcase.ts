/**
 * The template showcase on the Getting Started page: the catalog as two grids, "Featured" (the
 * first few entries of the catalog's first shelf) and "More to explore" (everything else it
 * carries, published apps before templates as everywhere on this page).
 *
 * The two grids draw their cards differently. A featured card follows the brand's Inspirations
 * page: the picture alone, rounded, with no card around it, then the title in the display serif, a
 * category tag (the first other shelf that lists it), and the description. A card under More to
 * explore is the listing's picture set in a tinted frame, cropped at the frame's foot like a window
 * seen through it, over the title, the byline, and a few lines of description. Picking either is
 * the page's business (it shows the detail page), so the components here only report the pick.
 *
 * The split into sections and the category lookup are exported as pure functions so they can be
 * tested without a DOM.
 */

import m from "mithril";
import type { CatalogListing, TemplateCatalog } from "../models/TemplateCatalog";
import { appListing, listingKey, templateListing } from "../models/TemplateCatalog";
import { TemplateArt } from "./TemplateArt";
import { TILE_PART } from "@imbue/workspace-ui/src/themes/parts";
import { icon } from "@imbue/workspace-ui/src/components/icons";

/** How many cards the Featured row holds: one full row of the grid. */
export const FEATURED_COUNT = 3;

const CARD_FALLBACK_GLYPH_SIZE = 20;

const CARD_FOCUS_CLASS = "focus-ring-gap";

/** What a card says under its picture: the listing's title, who published it, and what it does. */
export function listingCaption(listing: CatalogListing): { title: string; author: string; description: string } {
  const { title, author, description } = listing.kind === "template" ? listing.template : listing.app;
  return { title, author, description };
}

/** The attribute a card and the detail page mark themselves with: ``data-template`` with the slug, or
 *  ``data-app`` with the app's name. */
export function listingMarker(listing: CatalogListing): Record<string, string> {
  return listing.kind === "template" ? { "data-template": listing.template.slug } : { "data-app": listing.app.name };
}

export interface ShowcaseSections {
  featured: CatalogListing[];
  more: CatalogListing[];
  /** The shelf Featured was drawn from, or null when no shelf named anything and it is the first listings. */
  featuredShelfKey: string | null;
}

/**
 * The catalog split for the showcase. Featured is the first ``FEATURED_COUNT`` entries of the first
 * shelf that names anything the catalog carries (the catalog's own ordering is its editorial pick),
 * or of the full list when no shelf does. More to explore is every other listing, each once.
 */
export function showcaseSections(catalog: TemplateCatalog): ShowcaseSections {
  const all = [...catalog.apps.map(appListing), ...catalog.templates.map(templateListing)];
  const byKey = new Map(all.map((listing) => [listingKey(listing), listing]));
  let featured: CatalogListing[] = [];
  let featuredShelfKey: string | null = null;
  for (const shelf of catalog.shelves) {
    const resolved = shelf.slugs.flatMap((entry) => {
      const listing = byKey.get(entry);
      return listing === undefined ? [] : [listing];
    });
    if (resolved.length > 0) {
      featured = Array.from(new Map(resolved.map((listing) => [listingKey(listing), listing])).values());
      featuredShelfKey = shelf.key;
      break;
    }
  }
  if (featured.length === 0) featured = all;
  featured = featured.slice(0, FEATURED_COUNT);
  const featuredKeys = new Set(featured.map(listingKey));
  return { featured, more: all.filter((listing) => !featuredKeys.has(listingKey(listing))), featuredShelfKey };
}

/**
 * A listing's category, for its tag: the title of the first shelf that names it, passing over
 * ``skipShelfKey`` (the shelf Featured came from, whose "Most popular" says nothing about what the
 * listing is). "" when no other shelf names it.
 */
export function listingCategory(
  catalog: TemplateCatalog,
  listing: CatalogListing,
  skipShelfKey: string | null,
): string {
  const key = listingKey(listing);
  const shelf = catalog.shelves.find((candidate) => candidate.key !== skipShelfKey && candidate.slugs.includes(key));
  return shelf === undefined ? "" : shelf.title;
}

export interface ShowcaseCardAttrs {
  listing: CatalogListing;
  onPick: (listing: CatalogListing) => void;
}

/** One template or app as a framed card, for More to explore. */
export function ShowcaseCard(): m.Component<ShowcaseCardAttrs> {
  return {
    view(vnode) {
      const { listing, onPick } = vnode.attrs;
      const caption = listingCaption(listing);
      return m(
        "button",
        {
          type: "button",
          ...listingMarker(listing),
          ...TILE_PART,
          class:
            "getting-started-card group flex h-full w-full cursor-pointer flex-col overflow-hidden rounded-xl " +
            "border border-border bg-surface-raised text-left transition-[box-shadow,border-color] duration-gesture " +
            `ease-out hover:border-border-strong hover:shadow-overlay ${CARD_FOCUS_CLASS}`,
          onclick: () => onPick(listing),
        },
        [
          // The frame shows the top of the picture; its foot crops the rest.
          m(
            "span",
            { class: "getting-started-card-frame block aspect-[16/10] shrink-0 overflow-hidden px-5 pt-5" },
            m(TemplateArt, {
              listing,
              frameClass:
                "rounded-t-lg border border-b-0 border-border shadow-raised transition-[translate] " +
                "duration-gesture ease-out group-hover:-translate-y-1",
              glyphSize: CARD_FALLBACK_GLYPH_SIZE,
            }),
          ),
          m("span", { class: "flex flex-1 flex-col border-t border-border px-5 pt-4 pb-5" }, [
            m("span", { class: "getting-started-card-title block text-content" }, caption.title),
            caption.author === ""
              ? null
              : m(
                  "span",
                  { class: "getting-started-body mt-0.5 block text-content-subtlest" },
                  `by ${caption.author}`,
                ),
            caption.description === ""
              ? null
              : m(
                  "span",
                  { class: "getting-started-body mt-2 line-clamp-4 block text-content-subtle" },
                  caption.description,
                ),
          ]),
        ],
      );
    },
  };
}

export interface FeaturedCardAttrs extends ShowcaseCardAttrs {
  /** The category tag under the title; "" draws none. */
  category: string;
}

/** One featured listing, Inspirations-style: the picture alone, then the serif title, its tag, and the description. */
export function FeaturedCard(): m.Component<FeaturedCardAttrs> {
  return {
    view(vnode) {
      const { listing, category, onPick } = vnode.attrs;
      const caption = listingCaption(listing);
      return m(
        "button",
        {
          type: "button",
          ...listingMarker(listing),
          class: `getting-started-featured-card group flex w-full cursor-pointer flex-col rounded-xl text-left ${CARD_FOCUS_CLASS}`,
          onclick: () => onPick(listing),
        },
        [
          m(
            "span",
            {
              class:
                "getting-started-featured-art block overflow-hidden rounded-xl transition-[box-shadow] duration-gesture " +
                "ease-out group-hover:shadow-overlay",
            },
            m(TemplateArt, {
              listing,
              frameClass: "transition-[scale] duration-gesture ease-out group-hover:scale-102",
              glyphSize: CARD_FALLBACK_GLYPH_SIZE,
            }),
          ),
          m("span", { class: "getting-started-featured-title mt-5 block text-content" }, caption.title),
          category === ""
            ? null
            : m("span", { class: "mt-3 flex" }, m("span", { class: "getting-started-tag" }, category)),
          caption.description === ""
            ? null
            : m("span", { class: "getting-started-body mt-3 line-clamp-4 block text-content" }, caption.description),
        ],
      );
    },
  };
}

export interface ShowcaseSectionAttrs {
  sectionKey: string;
  title: string;
  caption: string;
  /** Each listing with the category tag its card shows (a framed card shows none). */
  entries: readonly { listing: CatalogListing; category: string }[];
  isFeatured: boolean;
  onPick: (listing: CatalogListing) => void;
  /** A link under the grid to see more somewhere else, or null for none. */
  seeMore: { label: string; url: string } | null;
}

/** A titled grid of cards: the overline on the left, its one-line caption on the right. */
export function ShowcaseSection(): m.Component<ShowcaseSectionAttrs> {
  return {
    view(vnode) {
      const { sectionKey, title, caption, entries, isFeatured, onPick, seeMore } = vnode.attrs;
      return m("section", { class: "getting-started-showcase mt-10", "data-showcase": sectionKey }, [
        m("div", { class: "mb-5 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1" }, [
          m("h2", { class: "getting-started-overline text-content-subtle" }, title),
          m("p", { class: "getting-started-body text-content-subtlest" }, caption),
        ]),
        m(
          "div",
          {
            class:
              "grid grid-cols-3 @max-[820px]:grid-cols-2 @max-[520px]:grid-cols-1 " +
              (isFeatured ? "gap-x-8 gap-y-10" : "gap-6"),
          },
          entries.map(({ listing, category }) =>
            isFeatured
              ? m(FeaturedCard, { key: listingKey(listing), listing, category, onPick })
              : m(ShowcaseCard, { key: listingKey(listing), listing, onPick }),
          ),
        ),
        seeMore === null
          ? null
          : m(
              "div",
              { class: "mt-8 flex justify-center" },
              m(
                "a",
                {
                  class:
                    "getting-started-see-more inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-content " +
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

/**
 * The template showcase on the Showcase page: "Featured", one grid of every template and published app the catalog
 * carries, each drawn as the brand's Inspirations page draws it -- the picture alone, rounded, with no card around
 * it, then the title in the display serif, a category tag (the first shelf that lists it, other than the one that
 * orders the grid), and the description. The catalog's first shelf leads the grid in its own order (its editorial
 * pick); everything else follows, published apps before templates as everywhere on this page. Picking a card is the
 * page's business (it pops the listing's details over the page), so the components here only report the pick.
 *
 * The ordering and the category lookup are exported as pure functions so they can be tested without a DOM.
 */

import m from "mithril";
import type { CatalogListing, TemplateCatalog } from "../models/TemplateCatalog";
import { appListing, listingKey, templateListing } from "../models/TemplateCatalog";
import { TemplateArt } from "./TemplateArt";
import { icon } from "@imbue/workspace-ui/src/components/icons";

const CARD_FALLBACK_GLYPH_SIZE = 20;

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

export interface ShowcaseOrder {
  /** Every listing the catalog carries, each once: the first shelf's in its order, then the rest. */
  listings: CatalogListing[];
  /** The shelf that leads the grid, or null when no shelf names anything the catalog carries. */
  leadShelfKey: string | null;
}

/** The catalog in showcase order: the first shelf that names anything the catalog carries leads, in its own order,
 *  and every other listing follows, apps before templates. */
export function showcaseOrder(catalog: TemplateCatalog): ShowcaseOrder {
  const all = [...catalog.apps.map(appListing), ...catalog.templates.map(templateListing)];
  const byKey = new Map(all.map((listing) => [listingKey(listing), listing]));
  for (const shelf of catalog.shelves) {
    const lead = Array.from(
      new Map(
        shelf.slugs.flatMap((entry) => {
          const listing = byKey.get(entry);
          return listing === undefined ? [] : [[entry, listing] as const];
        }),
      ).values(),
    );
    if (lead.length > 0) {
      const leadKeys = new Set(lead.map(listingKey));
      return {
        listings: [...lead, ...all.filter((listing) => !leadKeys.has(listingKey(listing)))],
        leadShelfKey: shelf.key,
      };
    }
  }
  return { listings: all, leadShelfKey: null };
}

/**
 * A listing's category, for its tag: the title of the first shelf that names it, passing over
 * ``skipShelfKey`` (the shelf that orders the grid, whose "Most popular" says nothing about what the listing is).
 * "" when no other shelf names it.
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

export interface FeaturedCardAttrs {
  listing: CatalogListing;
  /** The category tag under the title; "" draws none. */
  category: string;
  onPick: (listing: CatalogListing) => void;
}

/** One listing, Inspirations-style: the picture alone, then the serif title, its tag, and the description. */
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
          class:
            "getting-started-featured-card group flex w-full cursor-pointer flex-col rounded-xl text-left focus-ring-gap",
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
  /** Each listing with the category tag its card shows. */
  entries: readonly { listing: CatalogListing; category: string }[];
  onPick: (listing: CatalogListing) => void;
  /** A link under the grid to see more somewhere else, or null for none. */
  seeMore: { label: string; url: string } | null;
}

/** A titled grid of cards: the overline on the left, its one-line caption on the right, a link under it. */
export function ShowcaseSection(): m.Component<ShowcaseSectionAttrs> {
  return {
    view(vnode) {
      const { sectionKey, title, caption, entries, onPick, seeMore } = vnode.attrs;
      return m("section", { class: "getting-started-showcase mt-10", "data-showcase": sectionKey }, [
        m("div", { class: "mb-5 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1" }, [
          m("h2", { class: "getting-started-overline text-content-subtle" }, title),
          m("p", { class: "getting-started-body text-content-subtlest" }, caption),
        ]),
        m(
          "div",
          { class: "grid grid-cols-3 gap-x-8 gap-y-12 @max-[820px]:grid-cols-2 @max-[520px]:grid-cols-1" },
          entries.map(({ listing, category }) =>
            m(FeaturedCard, { key: listingKey(listing), listing, category, onPick }),
          ),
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

/**
 * The template showcase on the Getting Started page: the catalog as two grids of framed cards,
 * "Featured" (the first few entries of the catalog's first shelf) and "More to explore" (everything
 * else it carries, published apps before templates as everywhere on this page). A card is the
 * listing's picture set in a tinted frame, cropped at the frame's foot like a window seen through
 * it, over the title, the byline, and a few lines of description. Picking a card is the page's
 * business (it shows the detail page), so the components here only report the pick.
 *
 * The split into sections is exported as a pure function so it can be tested without a DOM.
 */

import m from "mithril";
import type { CatalogListing, TemplateCatalog } from "../models/TemplateCatalog";
import { appListing, listingKey, templateListing } from "../models/TemplateCatalog";
import { TemplateArt } from "./TemplateArt";
import { TILE_PART } from "@imbue/workspace-ui/src/themes/parts";

/** How many cards the Featured row holds: one full row of the grid. */
export const FEATURED_COUNT = 3;

const CARD_FALLBACK_GLYPH_SIZE = 24;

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
  for (const shelf of catalog.shelves) {
    const resolved = shelf.slugs.flatMap((entry) => {
      const listing = byKey.get(entry);
      return listing === undefined ? [] : [listing];
    });
    if (resolved.length > 0) {
      featured = Array.from(new Map(resolved.map((listing) => [listingKey(listing), listing])).values());
      break;
    }
  }
  if (featured.length === 0) featured = all;
  featured = featured.slice(0, FEATURED_COUNT);
  const featuredKeys = new Set(featured.map(listingKey));
  return { featured, more: all.filter((listing) => !featuredKeys.has(listingKey(listing))) };
}

export interface ShowcaseCardAttrs {
  listing: CatalogListing;
  onPick: (listing: CatalogListing) => void;
}

/** One template or app as a framed card. */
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
            "border border-default bg-surface text-left transition-[box-shadow,border-color] duration-300 " +
            "ease-out hover:border-strong hover:shadow-overlay focus-visible:outline-2 " +
            "focus-visible:outline-offset-2 focus-visible:outline-accent",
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
                "rounded-t-lg border border-b-0 border-default shadow-raised transition-[translate] " +
                "duration-300 ease-out group-hover:-translate-y-1",
              glyphSize: CARD_FALLBACK_GLYPH_SIZE,
            }),
          ),
          m("span", { class: "flex flex-1 flex-col border-t border-default px-5 pt-4 pb-5" }, [
            m("span", { class: "getting-started-card-title type-heading block text-primary" }, caption.title),
            caption.author === ""
              ? null
              : m("span", { class: "type-body mt-0.5 block text-faint" }, `by ${caption.author}`),
            caption.description === ""
              ? null
              : m("span", { class: "type-body mt-2 line-clamp-4 block text-secondary" }, caption.description),
          ]),
        ],
      );
    },
  };
}

export interface ShowcaseSectionAttrs {
  sectionKey: string;
  title: string;
  caption: string;
  listings: readonly CatalogListing[];
  onPick: (listing: CatalogListing) => void;
}

/** A titled grid of cards: the heading on the left, its one-line caption on the right. */
export function ShowcaseSection(): m.Component<ShowcaseSectionAttrs> {
  return {
    view(vnode) {
      const { sectionKey, title, caption, listings, onPick } = vnode.attrs;
      return m("section", { class: "getting-started-showcase mt-12", "data-showcase": sectionKey }, [
        m("div", { class: "mb-4 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1" }, [
          m("h2", { class: "type-section text-secondary" }, title),
          m("p", { class: "type-body text-faint" }, caption),
        ]),
        m(
          "div",
          { class: "grid grid-cols-3 gap-6 @max-[820px]:grid-cols-2 @max-[520px]:grid-cols-1" },
          listings.map((listing) => m(ShowcaseCard, { key: listingKey(listing), listing, onPick })),
        ),
      ]);
    },
  };
}

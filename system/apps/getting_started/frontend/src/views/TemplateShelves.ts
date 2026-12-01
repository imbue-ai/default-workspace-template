/**
 * The "Start from a template" cards and rails of the page: a card is a template's drawing (or a
 * published app's icon) in a 3:2 frame with its title and byline under it; a shelf is a heading
 * over a sideways rail of cards that shows three and a half at a time, pages one visible width
 * with an arrow in the gutter at each end, and scrolls freely with the trackpad. The arrows sit
 * outside the scrolling area, so the cards run to the rail's edge with nothing over them. Picking
 * a card is the page's business (it shows the detail page), so both components only report the
 * pick.
 *
 * The rail arithmetic (which arrows to show, where a page lands) is exported as pure functions so
 * it can be tested without a DOM.
 */

import m from "mithril";
import type { CatalogListing, ResolvedShelf } from "../models/TemplateCatalog";
import { listingKey } from "../models/TemplateCatalog";
import { TemplateArt } from "./TemplateArt";
import { HOVER_LIFT_GROUP } from "./hoverLift";
import { icon } from "@imbue/workspace-ui/src/components/icons";

const CARD_FALLBACK_GLYPH_SIZE = 20;
const RAIL_ARROW_GLYPH_SIZE = 20;

// A card is sized so the rail shows exactly three and a half: with three gap-6 gaps before the
// half one, 3.5w + 3 gaps is the rail's width. The sliced card is what says the rail scrolls.
//
// Then two and a half, then one and a half as the pane narrows, each too thin to read a title in
// by the step below it. The subtrahend tracks both the gap count and the gap itself, which
// tightens to gap-4 at the same step. Container queries, like the rest of the page; the gaps are
// spelled off the spacing scale so no pixel value lives here.
const CARD_WIDTH_CLASS =
  "w-[calc((100%-var(--spacing)*18)/3.5)] @max-[620px]:w-[calc((100%-var(--spacing)*8)/2.5)] " +
  "@max-[440px]:w-[calc((100%-var(--spacing)*4)/1.5)]";

// The three layers a rail row stacks, innermost first: the cards (no z-index of their own, though
// a hovered one's scale still promotes it), the edge fade over them, and the paging arrows over
// that. Spelled out because paint order alone cannot express it -- see railFade.
const RAIL_FADE_LAYER = "z-10";
const RAIL_ARROW_LAYER = "z-20";

/** What a rail measures about itself, read off the scroll container. */
export interface RailExtent {
  scrollLeft: number;
  clientWidth: number;
  scrollWidth: number;
}

/** Whether a rail can page left (it has scrolled) or right (there is more past its edge). */
export function railPaging(extent: RailExtent): { canPageLeft: boolean; canPageRight: boolean } {
  return {
    canPageLeft: extent.scrollLeft > 1,
    canPageRight: extent.scrollLeft + extent.clientWidth < extent.scrollWidth - 1,
  };
}

/** Where one page of the rail lands: a visible width along, clamped to the rail's ends. */
export function railPageTarget(extent: RailExtent, direction: -1 | 1): number {
  const farthest = Math.max(0, extent.scrollWidth - extent.clientWidth);
  return Math.min(farthest, Math.max(0, extent.scrollLeft + direction * extent.clientWidth));
}

/**
 * How far down its sliver a paging arrow's circle sits: level with the middle of the card
 * drawings, which is measured off the laid-out rail, and level with the middle of the sliver
 * itself until that measurement exists (a rail that has not been laid out reports 0).
 */
export function railArrowTop(artCentre: number): string {
  return artCentre > 0 ? `${artCentre}px` : "50%";
}

export interface TemplateCardAttrs {
  listing: CatalogListing;
  // Whether the card fills its grid cell (a search result) rather than taking a rail's card width.
  isFill: boolean;
  onPick: (listing: CatalogListing) => void;
}

/** What a card says under its picture: the listing's title and who published it. */
export function listingCaption(listing: CatalogListing): { title: string; author: string } {
  const { title, author } = listing.kind === "template" ? listing.template : listing.app;
  return { title, author };
}

/** The attribute a card and the detail page mark themselves with: ``data-template`` with the slug, or
 *  ``data-app`` with the app's name. */
export function listingMarker(listing: CatalogListing): Record<string, string> {
  return listing.kind === "template" ? { "data-template": listing.template.slug } : { "data-app": listing.app.name };
}

/** One template or app as a card: its picture (or a glyph when there is none or it failed to load), its title, its byline. */
export function TemplateCard(): m.Component<TemplateCardAttrs> {
  return {
    view(vnode) {
      const { listing, isFill, onPick } = vnode.attrs;
      const caption = listingCaption(listing);
      return m(
        "button",
        {
          type: "button",
          ...listingMarker(listing),
          class:
            "new-tab-template-card group shrink-0 snap-start cursor-pointer text-left " +
            (isFill ? "w-full" : CARD_WIDTH_CLASS),
          onclick: () => onPick(listing),
        },
        [
          m(TemplateArt, {
            listing,
            // The whole card is the target, so the title and byline lift the drawing too; the
            // "Start something" tiles wear the same lift.
            frameClass: `${HOVER_LIFT_GROUP} rounded-md`,
            glyphSize: CARD_FALLBACK_GLYPH_SIZE,
          }),
          m("span", { class: "mt-2 block truncate type-body text-content" }, caption.title),
          caption.author === ""
            ? null
            : m("span", { class: "type-caption block truncate text-content-faint" }, `by ${caption.author}`),
        ],
      );
    },
  };
}

export interface TemplateShelvesAttrs {
  shelves: readonly ResolvedShelf[];
  onPick: (listing: CatalogListing) => void;
}

/** The catalog's rows as rails of cards, each with the paging arrows its scroll position calls for. */
export function TemplateShelves(): m.Component<TemplateShelvesAttrs> {
  // Each rail's last measured extent, by shelf key: what decides which paging arrows it shows.
  const railExtentByShelf = new Map<string, RailExtent>();
  // Where each rail's card drawings are centred, in pixels down from the row's top: what puts the
  // paging arrows level with the drawings rather than the titles. It has to be measured, because a
  // card's width -- and so its 3:2 drawing's height -- follows the rail's own.
  const artCentreByShelf = new Map<string, number>();

  function measured(rail: HTMLElement): RailExtent {
    return { scrollLeft: rail.scrollLeft, clientWidth: rail.clientWidth, scrollWidth: rail.scrollWidth };
  }

  /** The drawings' centre, down from the top of the row the arrows share with the rail; 0 until
   *  there is a laid-out drawing to measure. */
  function measuredArtCentre(rail: HTMLElement): number {
    const row = rail.parentElement;
    const art = rail.querySelector<HTMLElement>(".new-tab-template-art");
    if (row === null || art === null) return 0;
    const box = art.getBoundingClientRect();
    return box.height === 0 ? 0 : Math.round(box.top + box.height / 2 - row.getBoundingClientRect().top);
  }

  function measureRail(shelfKey: string, rail: HTMLElement): void {
    const extent = measured(rail);
    const artCentre = measuredArtCentre(rail);
    const previous = railExtentByShelf.get(shelfKey);
    if (
      previous !== undefined &&
      previous.scrollLeft === extent.scrollLeft &&
      previous.clientWidth === extent.clientWidth &&
      previous.scrollWidth === extent.scrollWidth &&
      artCentreByShelf.get(shelfKey) === artCentre
    ) {
      return;
    }
    railExtentByShelf.set(shelfKey, extent);
    artCentreByShelf.set(shelfKey, artCentre);
    // Measured outside an event handler (on mount, or after a layout change): redraw so the
    // arrows follow. A repeat measurement is equal and returns above, so this cannot loop --
    // every value compared is a number, so an unmeasurable rail settles on 0 rather than
    // alternating with "not measured yet".
    m.redraw();
  }

  function scrollRailTo(rail: HTMLElement, left: number): void {
    if (typeof rail.scrollTo === "function") {
      rail.scrollTo({ left, behavior: "smooth" });
    } else {
      rail.scrollLeft = left;
    }
  }

  /**
   * A paging arrow. The TARGET is the whole sliver, the full height of the row; what LIGHTS UP is
   * only the circle inside it. That split is why this is a plain button and not the shared recipe,
   * which fixes a button's size, fill and radius -- here those belong to the circle, not to the
   * thing being clicked. The focus ring goes on the circle for the same reason.
   *
   * The circle hangs a few pixels past the sliver's inner edge, over the scroller's padding, which
   * no card occupies while the rail is at rest.
   */
  function railArrow(shelf: ResolvedShelf, direction: -1 | 1, artCentre: number, canPage: boolean): m.Vnode {
    const isRight = direction === 1;
    const edge = isRight ? "right-0" : "left-0";
    return m(
      "button",
      {
        type: "button",
        // Always here, so an arrow that runs out of rail fades away instead of vanishing between
        // frames; ``disabled`` is what actually takes it out of reach while it is invisible, which
        // covers the pointer, the tab order and assistive tech in one go.
        class:
          `new-tab-template-rail-arrow group absolute inset-y-0 ${edge} w-full ` +
          "transition-opacity duration-(--duration-slow) ease-[ease] focus-visible:outline-none " +
          (canPage ? "cursor-pointer opacity-100" : "opacity-0"),
        disabled: !canPage,
        "aria-label": isRight ? "Show more templates" : "Show previous templates",
        "data-rail-page": isRight ? "next" : "previous",
        onclick: (event: MouseEvent) => {
          const row = (event.currentTarget as HTMLElement).closest(".new-tab-template-rail-row");
          const rail = row?.querySelector<HTMLElement>(".new-tab-template-rail");
          if (!rail) return;
          scrollRailTo(rail, railPageTarget(railExtentByShelf.get(shelf.key) ?? measured(rail), direction));
        },
      },
      m(
        "span",
        {
          class:
            `new-tab-template-rail-arrow-circle absolute ${edge} flex h-6 w-6 -translate-y-1/2 items-center ` +
            "justify-center rounded-full text-content-secondary transition-[background-color,color] " +
            "duration-(--duration-base) ease-[ease] group-hover:bg-neutral-hover group-hover:text-content " +
            "group-active:bg-neutral-pressed group-focus-visible:outline-2 group-focus-visible:outline-offset-2 " +
            "group-focus-visible:outline-selected",
          style: { top: railArrowTop(artCentre) },
        },
        m.trust(icon(isRight ? "chevron-right" : "chevron-left", { size: RAIL_ARROW_GLYPH_SIZE })),
      ),
    );
  }

  /**
   * One arrow's sliver. It is always in the layout, and so is the arrow inside it, so a rail
   * reaching its end neither resizes the cards under the pointer nor blinks the arrow out.
   */
  function railGutter(shelf: ResolvedShelf, direction: -1 | 1, canPage: boolean): m.Vnode {
    return m(
      "div",
      { class: `relative ${RAIL_ARROW_LAYER} w-5 shrink-0` },
      railArrow(shelf, direction, artCentreByShelf.get(shelf.key) ?? 0, canPage),
    );
  }

  /**
   * The soft edge on an end that has more rail past it. Its ramp is in style.css, where the
   * reasoning about it lives; it takes no pointer events, so the rail still scrolls underneath.
   *
   * It has to sit ABOVE the cards and BELOW the arrows, which paint order cannot express: a
   * hovered card takes a scale, and a transform makes an element paint with the positioned ones,
   * so DOM order alone put a lifted card over the overlay and cut it off with a hard edge -- while
   * the arrow's circle hangs back into the overlay's most opaque strip and has to stay above it.
   * Hence RAIL_FADE_LAYER between the two.
   */
  function railFade(isEnd: boolean, isShown: boolean): m.Vnode {
    return m("div", {
      class:
        `new-tab-template-rail-fade-${isEnd ? "end" : "start"} ${RAIL_FADE_LAYER} pointer-events-none ` +
        `absolute inset-y-0 w-7.5 transition-opacity duration-(--duration-slow) ease-[ease] ` +
        (isEnd ? "right-5" : "left-5"),
      // Written as a style rather than an opacity-* utility on purpose: the utilities did not take
      // on this element (the class landed but the computed opacity stayed 0), and an inline style
      // cannot be out-ordered by anything. The transition above still animates it.
      style: { opacity: isShown ? "1" : "0" },
      "aria-hidden": "true",
      "data-rail-fade": isEnd ? "end" : "start",
    });
  }

  function shelfView(shelf: ResolvedShelf, onPick: (listing: CatalogListing) => void): m.Vnode {
    const paging = railPaging(railExtentByShelf.get(shelf.key) ?? { scrollLeft: 0, clientWidth: 0, scrollWidth: 0 });
    return m("section", { key: shelf.key, class: "new-tab-template-shelf mt-4 first:mt-0", "data-shelf": shelf.key }, [
      m("h3", { class: "type-label px-2 text-content" }, shelf.title),
      // The row hangs its slivers out past the page column so the arrows sit in the page's margin:
      // -mx-6 back, w-5 slivers and the scroller's px-3 forward leave the cards at the heading's
      // own px-2. -mx-6 is the most the page can give, being exactly the page's padding; past
      // that the arrows fall outside the scroll box and raise a scrollbar.
      //
      // So sliver and scroller padding share a fixed 32px, and the scroller's share is what keeps
      // a hovered card whole -- it clips at its padding edge, and a lifted card needs ~2px for the
      // growth plus ~6px of shadow reach. ``isolate`` keeps the row's three layers to itself.
      m("div", { class: "new-tab-template-rail-row relative isolate -mx-6 mt-2 flex" }, [
        railFade(false, paging.canPageLeft),
        railFade(true, paging.canPageRight),
        railGutter(shelf, -1, paging.canPageLeft),
        // The scroller lays the cards out itself rather than wrapping a flex row, because that is
        // what makes its trailing padding real: a scroll container in block layout leaves its
        // end-side padding out of its scrollable extent, so the last card rests flush against the
        // edge and has its lift clipped there however much padding is asked for.
        m(
          "div",
          {
            class:
              "new-tab-template-rail flex min-w-0 flex-1 snap-x items-start gap-6 overflow-x-auto " +
              "@max-[620px]:gap-4 scroll-pl-3 px-3 pt-1 pb-3",
            oncreate: (vnode: m.VnodeDOM) => measureRail(shelf.key, vnode.dom as HTMLElement),
            onupdate: (vnode: m.VnodeDOM) => measureRail(shelf.key, vnode.dom as HTMLElement),
            onscroll: (event: Event) => measureRail(shelf.key, event.currentTarget as HTMLElement),
          },
          shelf.listings.map((listing) =>
            m(TemplateCard, { key: listingKey(listing), listing, isFill: false, onPick }),
          ),
        ),
        railGutter(shelf, 1, paging.canPageRight),
      ]),
    ]);
  }

  return {
    view(vnode) {
      const { shelves, onPick } = vnode.attrs;
      return m(
        "div",
        { class: "mt-3" },
        shelves.map((shelf) => shelfView(shelf, onPick)),
      );
    },
  };
}

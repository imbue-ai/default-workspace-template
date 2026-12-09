/**
 * The Getting Started page (launcher-and-getting-started plan section 3.6), top to bottom: a
 * heading, one composer to describe what to make, and the template showcase -- "Featured" and
 * "More to explore", grids of framed cards for the catalog's templates and published apps. The
 * page is its own scroller, since the shared base styles pin the body to the viewport. Picking a
 * card shows its detail as a page inside this one, with a way back. Sending the composer and both
 * detail actions start a chat with a seeded text through the one callback the page is given
 * (``shell:start-with-text``); the page names no app.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { CatalogListing, TemplateCatalogState } from "../models/TemplateCatalog";
import { TemplateDetail } from "./TemplateDetail";
import { TemplatePopover } from "./TemplatePopover";
import { ShowcaseSection, listingCategory, showcaseSections } from "./TemplateShowcase";
import { FIELD_PART } from "@imbue/workspace-ui/src/themes/parts";

const EYEBROW = "Showcase";
const TITLE = "What will you make?";
const SUBTITLE = "Start from something someone already built, or describe your own.";
const COMPOSER_PLACEHOLDER = "Describe the app you want, or just what's bugging you";
const SEND_LABEL = "Start a chat";
const FEATURED_TITLE = "Featured";
const FEATURED_CAPTION = "Hand-picked favorites from the Studio team and community.";
const MORE_TITLE = "More to explore";
const MORE_CAPTION = "Real apps people built for themselves. Use one as-is or as a starting point.";
const SEE_MORE_LABEL = "See more";
/** Where "See more" under Featured goes: the brand's full gallery of what people have built. */
export const INSPIRATIONS_URL = "https://imbue.com/inspirations";
const TEMPLATES_LOADING_MESSAGE = "Loading templates…";
const TEMPLATES_FAILED_MESSAGE = "Failed to load templates.";

const SEND_GLYPH_SIZE = 18;

// The brand's Energy band across the top of the page, as the Inspirations page hangs its header: a solid fill
// whose foot runs down in rounded drips that meet at upward points. Drawn on a 1440-wide box and stretched to the
// page, which only widens or narrows the drips.
const ENERGY_BAND_PATH =
  "M0 0H1440V150C1440 200 1340 225 1250 222C1150 219 1060 170 1030 110C1015 80 1008 70 1000 68C992 70 985 80 975 " +
  "105C930 200 850 232 760 232C670 232 590 180 552 110C538 82 528 62 520 60C512 62 503 80 492 105C450 190 400 212 " +
  "330 212C260 212 215 160 198 110C190 88 186 72 180 70C174 72 168 88 160 112C140 170 110 200 60 200C30 200 10 190 " +
  "0 180Z";

export interface GettingStartedPageAttrs {
  readonly catalog: TemplateCatalogState;
  /** Start a chat whose first message is ``text``. */
  readonly onStartWithText: (text: string) => void;
}

export function GettingStartedPage(): m.Component<GettingStartedPageAttrs> {
  let draft = "";
  let detailListing: CatalogListing | null = null;
  // A featured listing opens over the page instead of replacing it.
  let popoverListing: CatalogListing | null = null;

  function send(attrs: GettingStartedPageAttrs): void {
    const text = draft.trim();
    if (text === "") return;
    draft = "";
    attrs.onStartWithText(text);
  }

  function hero(attrs: GettingStartedPageAttrs): m.Vnode {
    const isEmpty = draft.trim() === "";
    return m("header", { class: "getting-started-hero flex flex-col items-center pt-4 text-center" }, [
      m("p", { class: "getting-started-overline text-faint" }, EYEBROW),
      m("h1", { class: "getting-started-title mt-3 text-primary" }, TITLE),
      m("p", { class: "getting-started-subtitle mt-3 text-secondary" }, SUBTITLE),
      m(
        "form",
        {
          class:
            "getting-started-composer mt-6 flex w-full max-w-2xl items-end gap-3 rounded-2xl border border-default " +
            "bg-surface py-2.5 pr-2.5 pl-4 text-left shadow-raised transition-[border-color,box-shadow] duration-200 " +
            "focus-within:border-strong focus-within:shadow-overlay",
          ...FIELD_PART,
          onsubmit: (event: SubmitEvent) => {
            event.preventDefault();
            send(attrs);
          },
        },
        [
          m("textarea", {
            "data-getting-started-composer": "",
            "aria-label": COMPOSER_PLACEHOLDER,
            placeholder: COMPOSER_PLACEHOLDER,
            rows: 2,
            value: draft,
            class:
              "getting-started-composer-input min-w-0 flex-1 resize-none self-center py-1.5 border-0 bg-transparent text-primary " +
              "outline-none placeholder:text-faint",
            oninput: (event: InputEvent) => {
              draft = (event.target as HTMLTextAreaElement).value;
            },
            onkeydown: (event: KeyboardEvent) => {
              // Enter sends, as in the chat; Shift+Enter (or an IME composition) keeps typing.
              if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
              event.preventDefault();
              send(attrs);
            },
          }),
          m("div", { class: "flex shrink-0" }, [
            m(
              "button",
              {
                type: "submit",
                "data-getting-started-send": "",
                "aria-label": SEND_LABEL,
                title: SEND_LABEL,
                disabled: isEmpty,
                class:
                  "flex h-10 w-10 items-center justify-center rounded-full bg-accent text-on-accent " +
                  "transition-[background-color,opacity] duration-200 hover:bg-accent-hover " +
                  "disabled:cursor-default disabled:hover:bg-accent " +
                  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent " +
                  (isEmpty ? "" : "cursor-pointer"),
              },
              m.trust(icon("send", { size: SEND_GLYPH_SIZE, strokeWidth: 2.25 })),
            ),
          ]),
        ],
      ),
    ]);
  }

  function energyBand(): m.Vnode {
    return m(
      "div",
      { class: "getting-started-energy pointer-events-none -mx-6 -mt-5 select-none", "aria-hidden": "true" },
      m.trust(
        `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1440 240" preserveAspectRatio="none" ` +
          `class="block h-full w-full"><path d="${ENERGY_BAND_PATH}" fill="currentColor"/></svg>`,
      ),
    );
  }

  function templatesStatus(message: string): m.Vnode {
    return m(
      "p",
      { class: "getting-started-templates-status getting-started-body mt-12 text-center text-faint" },
      message,
    );
  }

  function showcase(catalog: TemplateCatalogState): m.Children {
    switch (catalog.kind) {
      case "disabled":
        return null;
      case "loading":
        return templatesStatus(TEMPLATES_LOADING_MESSAGE);
      case "failed":
        return templatesStatus(TEMPLATES_FAILED_MESSAGE);
      case "loaded": {
        const { featured, more, featuredShelfKey } = showcaseSections(catalog.catalog);
        const onPick = (listing: CatalogListing): void => {
          detailListing = listing;
        };
        const onPickFeatured = (listing: CatalogListing): void => {
          popoverListing = listing;
        };
        return m("div", { "data-section": "templates" }, [
          featured.length === 0
            ? null
            : m(ShowcaseSection, {
                sectionKey: "featured",
                title: FEATURED_TITLE,
                caption: FEATURED_CAPTION,
                entries: featured.map((listing) => ({
                  listing,
                  category: listingCategory(catalog.catalog, listing, featuredShelfKey),
                })),
                isFeatured: true,
                onPick: onPickFeatured,
                seeMore: { label: SEE_MORE_LABEL, url: INSPIRATIONS_URL },
              }),
          more.length === 0
            ? null
            : m(ShowcaseSection, {
                sectionKey: "more",
                title: MORE_TITLE,
                caption: MORE_CAPTION,
                entries: more.map((listing) => ({ listing, category: "" })),
                isFeatured: false,
                onPick,
                seeMore: null,
              }),
        ]);
      }
    }
  }

  return {
    view(vnode) {
      const attrs = vnode.attrs;
      const body: m.Children =
        detailListing !== null
          ? m(TemplateDetail, {
              listing: detailListing,
              onBack: () => {
                detailListing = null;
              },
              onStartWithText: attrs.onStartWithText,
            })
          : [hero(attrs), showcase(attrs.catalog)];
      return m(
        "main",
        {
          class:
            "getting-started-page getting-started-body h-svh w-full overflow-y-auto bg-page px-6 pt-5 pb-16 text-primary",
        },
        [
          detailListing === null ? energyBand() : null,
          m("div", { class: "@container mx-auto w-full max-w-5xl" }, body),
          popoverListing === null
            ? null
            : m(TemplatePopover, {
                listing: popoverListing,
                onClose: () => {
                  popoverListing = null;
                },
                onStartWithText: attrs.onStartWithText,
              }),
        ],
      );
    },
  };
}

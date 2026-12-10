/**
 * The Getting Started page (launcher-and-getting-started plan section 3.6), top to bottom: a
 * search field over its own content; "Start something", the intent tiles two to a row (four at
 * first, the rest behind "See more"); "Start from a template", the catalog's shelves of templates
 * and published apps. The page is its own scroller, since the shared base styles pin the body to
 * the viewport. Picking a card shows its detail as a page inside this one, with a way back. Typing
 * swaps the sections for results: the matching intents and the matching templates and apps, laid
 * out as a grid of cards. Every
 * tile and both detail actions start a chat with a seeded text through the one callback the page
 * is given (``shell:start-with-text``); the page names no app.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { BARE_INPUT_CLASS, fieldShellClass } from "@imbue/workspace-ui/src/components/Input";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ShellConnection } from "@imbue/workspace-ui/src/app_contract";
import { FailureRemedies } from "@imbue/workspace-ui/src/components/FailureButtons";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { fallbackSentence } from "@imbue/workspace-ui/src/models/failure";
import type { CatalogListing, TemplateCatalogState } from "../models/TemplateCatalog";
import { listingKey, resolveShelves, searchListings } from "../models/TemplateCatalog";
import { TemplateDetail } from "./TemplateDetail";
import { TemplateCard, TemplateShelves } from "./TemplateShelves";
import { HOVER_GLYPH_GROUP, HOVER_SHADOW_SELF } from "./hoverLift";
import { EMPTY_NOTE_CLASS, SECTION_HEADING_CLASS } from "@imbue/workspace-ui/src/components/page";
import {
  START_OPTIONS,
  START_PAGE_SIZE,
  hasMoreStartOptions,
  nextStartCount,
  searchStartOptions,
  startGlyph,
  visibleStartOptions,
} from "./startSomething";
import type { StartOption } from "./startSomething";
import { FIELD_PART, TILE_PART } from "@imbue/workspace-ui/src/themes/parts";

const SEARCH_PLACEHOLDER = "Search things to start and templates";
const START_SOMETHING_TITLE = "Start something";
const TEMPLATES_TITLE = "Start from a template";
const TEMPLATES_AND_APPS_TITLE = "Start from a template or an app";
const SEARCH_TEMPLATES_TITLE = "Templates";
const SEARCH_TEMPLATES_AND_APPS_TITLE = "Templates and apps";
const SEE_MORE_LABEL = "See more";
const TEMPLATES_LOADING_MESSAGE = "Loading templates…";
const TEMPLATES_FAILED_MESSAGE = fallbackSentence("Templates couldn't be loaded");

const START_GLYPH_SIZE = 24;
const FIELD_GLYPH_SIZE = 16;

export interface GettingStartedPageAttrs {
  readonly catalog: TemplateCatalogState;
  /** Start a chat whose first message is ``text``. */
  readonly onStartWithText: (text: string) => void;
  /** Fetch the template catalog again, after it could not be loaded. */
  readonly onRetryTemplates: () => void;
  /** The page's connection to the shell that frames it, through which "Ask an agent to fix this" asks an agent and
   *  "Report a bug" asks for the bug report. */
  readonly connection: Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug"> | null;
}

export function GettingStartedPage(): m.Component<GettingStartedPageAttrs> {
  let query = "";
  let startShownCount = START_PAGE_SIZE;
  let detailListing: CatalogListing | null = null;
  let isScrollToTemplatesPending = false;

  function startTile(option: StartOption, attrs: GettingStartedPageAttrs): m.Vnode {
    const isCatalogOffered = attrs.catalog.kind !== "disabled";
    // The template tile has nowhere to scroll to without a catalog.
    const isDisabled = option.prompt === null && !isCatalogOffered;
    const pick = (): void => {
      if (option.prompt === null) {
        isScrollToTemplatesPending = true;
        return;
      }
      attrs.onStartWithText(option.prompt);
    };
    return m(
      "button",
      {
        key: option.key,
        type: "button",
        "data-start": option.key,
        ...TILE_PART,
        "aria-disabled": isDisabled ? "true" : undefined,
        // A card you press, whose hover is the shared lift rather than the card's own fill: it floats, and a press
        // lands it on the pressed fill.
        class: cardClass({
          extra:
            "getting-started-tile flex h-full flex-col p-4 text-left text-content " +
            (isDisabled
              ? "cursor-not-allowed opacity-disabled"
              : `group cursor-pointer focus-ring-gap ${HOVER_SHADOW_SELF}`),
        }),
        onclick: isDisabled ? undefined : pick,
      },
      [
        m(
          "span",
          { class: "flex shrink-0 items-center" + (isDisabled ? "" : ` ${HOVER_GLYPH_GROUP}`) },
          m.trust(startGlyph(option, START_GLYPH_SIZE, !isDisabled)),
        ),
        m("span", { class: "type-title mt-3 block" }, option.title),
        m(
          "span",
          {
            class:
              "type-caption mt-1 block " +
              (isDisabled
                ? "text-content-subtle"
                : "text-content-subtle transition-colors duration-gesture ease-out group-hover:text-content"),
          },
          option.description,
        ),
      ],
    );
  }

  function startSomethingSection(
    options: readonly StartOption[],
    attrs: GettingStartedPageAttrs,
    footer: m.Vnode | null,
  ): m.Vnode {
    return m("section", { "data-section": "start-something", class: "getting-started-start mt-6 first:mt-0" }, [
      m("h2", { class: `${SECTION_HEADING_CLASS} mb-2` }, START_SOMETHING_TITLE),
      m(
        "div",
        { class: "grid gap-3 @max-[420px]:grid-cols-1 grid-cols-2" },
        options.map((option) => startTile(option, attrs)),
      ),
      footer,
    ]);
  }

  function pagedStartSomethingSection(attrs: GettingStartedPageAttrs): m.Vnode {
    const seeMore = hasMoreStartOptions(startShownCount, START_OPTIONS.length)
      ? m("div", { class: "mt-2 flex justify-end" }, [
          m(
            Button,
            {
              variant: "ghost",
              sm: true,
              extra: "getting-started-more",
              onclick: () => {
                startShownCount = nextStartCount(startShownCount, START_OPTIONS.length);
              },
            },
            SEE_MORE_LABEL,
          ),
        ])
      : null;
    return startSomethingSection(visibleStartOptions(START_OPTIONS, startShownCount), attrs, seeMore);
  }

  function templatesStatus(message: string): m.Vnode {
    return m("p", { class: `getting-started-templates-status py-1 ${EMPTY_NOTE_CLASS}` }, message);
  }

  function scrollToTemplatesIfPending(section: HTMLElement): void {
    if (!isScrollToTemplatesPending) return;
    isScrollToTemplatesPending = false;
    section.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  /** The failure line, with the next steps in it: Try again (a fresh fetch), then an agent, or Report a bug where
   *  none can be asked or the ask was refused (``FailureRemedies``), and the reason under it behind "See details". */
  function templatesFailure(attrs: GettingStartedPageAttrs, details: string): m.Vnode {
    const action = (label: string, extra: string, onclick: () => void): m.Vnode =>
      m(Button, { variant: "ghost", sm: true, extra, onclick }, label);
    return m("div", { class: "getting-started-templates-failed flex flex-wrap items-center gap-x-1 py-1" }, [
      m("p", { class: "getting-started-templates-status text-(length:--font-size-row) text-faint" }, [
        TEMPLATES_FAILED_MESSAGE,
      ]),
      action("Try again", "getting-started-templates-retry", attrs.onRetryTemplates),
      m(FailureRemedies, {
        connection: attrs.connection,
        failure: { message: TEMPLATES_FAILED_MESSAGE, details, isHelpOwed: true },
        variant: "ghost",
        sm: true,
        extra: "getting-started-templates-remedy",
      }),
      m("div", { class: "basis-full" }, m(SeeDetails, { details })),
    ]);
  }

  function templatesSection(attrs: GettingStartedPageAttrs): m.Vnode | null {
    const { catalog } = attrs;
    if (catalog.kind === "disabled") return null;
    let body: m.Children;
    switch (catalog.kind) {
      case "loading":
        body = templatesStatus(TEMPLATES_LOADING_MESSAGE);
        break;
      case "failed":
        body = templatesFailure(attrs, catalog.details);
        break;
      case "loaded":
        body = m(TemplateShelves, {
          shelves: resolveShelves(catalog.catalog),
          onPick: (listing) => (detailListing = listing),
        });
        break;
    }
    const title =
      catalog.kind === "loaded" && catalog.catalog.apps.length > 0 ? TEMPLATES_AND_APPS_TITLE : TEMPLATES_TITLE;
    return templatesSectionShell("mt-10", m("h2", { class: SECTION_HEADING_CLASS }, title), body);
  }

  /** The templates section as both the resting page and the search results draw it: the marker the template tile
   *  scrolls to, with the hooks that do the scrolling once it asked for it. */
  function templatesSectionShell(spacingClass: string, heading: m.Vnode, body: m.Children): m.Vnode {
    return m(
      "section",
      {
        "data-section": "templates",
        class: `getting-started-templates ${spacingClass}`,
        oncreate: (created: m.VnodeDOM) => scrollToTemplatesIfPending(created.dom as HTMLElement),
        onupdate: (updated: m.VnodeDOM) => scrollToTemplatesIfPending(updated.dom as HTMLElement),
      },
      [heading, body],
    );
  }

  function searchResults(attrs: GettingStartedPageAttrs): m.Children {
    const trimmed = query.trim();
    const starts = searchStartOptions(START_OPTIONS, trimmed);
    const listings = attrs.catalog.kind === "loaded" ? searchListings(attrs.catalog.catalog, trimmed) : [];
    if (listings.length === 0) isScrollToTemplatesPending = false;
    if (starts.length === 0 && listings.length === 0) {
      return m("p", { class: `getting-started-no-matches mt-6 ${EMPTY_NOTE_CLASS}` }, [
        "Nothing matches “",
        m("span", { class: "text-content" }, trimmed),
        "”.",
      ]);
    }
    return [
      starts.length === 0 ? null : startSomethingSection(starts, attrs, null),
      listings.length === 0
        ? null
        : templatesSectionShell(
            "mt-6 first:mt-0",
            m(
              "h2",
              { class: `${SECTION_HEADING_CLASS} mb-2` },
              listings.some((listing) => listing.kind === "app")
                ? SEARCH_TEMPLATES_AND_APPS_TITLE
                : SEARCH_TEMPLATES_TITLE,
            ),
            m(
              "div",
              { class: "grid gap-6 @max-[620px]:grid-cols-2 grid-cols-4" },
              listings.map((listing) =>
                m(TemplateCard, {
                  key: listingKey(listing),
                  listing,
                  isFill: true,
                  onPick: (picked) => (detailListing = picked),
                }),
              ),
            ),
          ),
    ];
  }

  function searchField(): m.Vnode {
    return m("label", { class: fieldShellClass({ extra: "getting-started-search cursor-text" }), ...FIELD_PART }, [
      m("span", { class: "flex shrink-0 text-content-subtlest" }, m.trust(icon("search", { size: FIELD_GLYPH_SIZE }))),
      m("input", {
        type: "text",
        "data-getting-started-search": "",
        "aria-label": SEARCH_PLACEHOLDER,
        placeholder: SEARCH_PLACEHOLDER,
        value: query,
        class: BARE_INPUT_CLASS,
        oninput: (event: InputEvent) => {
          query = (event.target as HTMLInputElement).value;
        },
        onkeydown: (event: KeyboardEvent) => {
          if (event.key !== "Escape" || query === "") return;
          event.preventDefault();
          query = "";
        },
      }),
    ]);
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
          : [
              searchField(),
              m(
                "div",
                { class: "mt-6" },
                query.trim() !== ""
                  ? searchResults(attrs)
                  : [pagedStartSomethingSection(attrs), templatesSection(attrs)],
              ),
            ];
      return m(
        "main",
        { class: "getting-started-page h-svh w-full overflow-y-auto bg-surface px-6 py-5 text-content" },
        m("div", { class: "@container mx-auto w-full max-w-4xl" }, body),
      );
    },
  };
}

/**
 * A featured listing's details as a pop-over above the Showcase page rather than a page of its own: the picture on
 * the left on the frame tint, and on the right the title, byline, description, write-up, what it connects to, and
 * the two actions -- the primary one as a full-width button, the other as a quiet link under it -- with a link to
 * the repository. It sits on the shared modal shell, so the backdrop, Escape and the close button all dismiss it.
 *
 * What it says and does comes from the detail page's own helpers, so the two cannot disagree about a listing's
 * actions or needs.
 */

import m from "mithril";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { CatalogListing } from "../models/TemplateCatalog";
import { TemplateArt } from "./TemplateArt";
import { listingActions, listingParagraphs, templateRequirements } from "./TemplateDetail";
import { listingCaption, listingMarker } from "./TemplateShowcase";

const POPOVER_WIDTH = 1040;
const ART_FALLBACK_GLYPH_SIZE = 32;
const CLOSE_GLYPH_SIZE = 18;
const LINK_GLYPH_SIZE = 14;

export interface TemplatePopoverAttrs {
  listing: CatalogListing;
  onClose: () => void;
  /** Start a chat whose first message is ``text``. */
  onStartWithText: (text: string) => void;
}

export function TemplatePopover(): m.Component<TemplatePopoverAttrs> {
  return {
    view(vnode) {
      const { listing, onClose, onStartWithText } = vnode.attrs;
      const entry = listing.kind === "template" ? listing.template : listing.app;
      const caption = listingCaption(listing);
      const requirements = templateRequirements(entry);
      const [primaryAction, secondaryAction] = listingActions(listing);
      // The description already heads the panel, so the write-up only follows it when it says more.
      const writeUp = listingParagraphs(listing).filter((paragraph) => paragraph !== caption.description);
      return m(
        Modal,
        {
          onDismiss: onClose,
          onEscape: onClose,
          width: POPOVER_WIDTH,
          card: {
            role: "dialog",
            "aria-modal": "true",
            "aria-label": caption.title,
            ...listingMarker(listing),
          },
        },
        m(
          "div",
          {
            class:
              "getting-started-popover getting-started-body -m-6 flex h-[min(640px,88vh)] overflow-hidden rounded-lg " +
              "text-left max-md:flex-col max-md:overflow-y-auto",
          },
          [
            m(
              "div",
              {
                class: "getting-started-card-frame flex min-w-0 flex-[3] items-center justify-center p-8 max-md:p-5",
              },
              m(TemplateArt, {
                listing,
                frameClass: "w-full rounded-lg border border-default shadow-raised",
                glyphSize: ART_FALLBACK_GLYPH_SIZE,
              }),
            ),
            m("div", { class: "relative flex min-h-0 min-w-0 flex-[2] flex-col p-8 max-md:min-h-fit" }, [
              m(
                "button",
                {
                  type: "button",
                  class:
                    "getting-started-popover-close absolute top-4 right-4 flex h-8 w-8 cursor-pointer items-center " +
                    "justify-center rounded-full text-secondary hover:bg-fill-hover hover:text-primary " +
                    "focus-visible:outline-2 focus-visible:outline-accent",
                  "aria-label": "Close",
                  onclick: onClose,
                },
                m.trust(icon("close", { size: CLOSE_GLYPH_SIZE })),
              ),
              m("h2", { class: "getting-started-featured-title m-0 pr-10 text-primary" }, caption.title),
              caption.author === "" ? null : m("p", { class: "m-0 mt-1 text-faint" }, `by ${caption.author}`),
              // Only the text scrolls, so the actions stay in reach however long the write-up runs.
              m("div", { class: "getting-started-popover-text -mr-3 mt-4 min-h-0 flex-1 overflow-y-auto pr-3" }, [
                caption.description === ""
                  ? null
                  : m("p", { class: "getting-started-popover-lead m-0 text-primary" }, caption.description),
                writeUp.map((paragraph) => m("p", { class: "m-0 mt-3 text-secondary" }, paragraph)),
                requirements.length === 0
                  ? null
                  : m("section", { class: "mt-6" }, [
                      m("h3", { class: "getting-started-overline m-0 text-faint" }, "Needs"),
                      m(
                        "ul",
                        { class: "m-0 mt-2 flex list-none flex-wrap gap-2 p-0" },
                        requirements.map((requirement) =>
                          m(
                            "li",
                            {
                              class: "getting-started-need rounded-md border border-default px-2.5 py-1 text-primary",
                              title: requirement.detail,
                            },
                            requirement.label,
                          ),
                        ),
                      ),
                    ]),
              ]),
              m("div", { class: "mt-5 shrink-0 border-t border-default pt-5" }, [
                m(
                  "button",
                  {
                    type: "button",
                    class:
                      `${primaryAction.marker} getting-started-popover-primary w-full cursor-pointer rounded-lg ` +
                      "bg-accent px-4 py-3 text-on-accent transition-colors duration-200 hover:bg-accent-hover " +
                      "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
                    onclick: () => onStartWithText(primaryAction.message),
                  },
                  primaryAction.label,
                ),
                m("div", { class: "mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2" }, [
                  m(
                    "button",
                    {
                      type: "button",
                      class: `${secondaryAction.marker} cursor-pointer text-primary underline underline-offset-4 hover:text-accent`,
                      onclick: () => onStartWithText(secondaryAction.message),
                    },
                    secondaryAction.label,
                  ),
                  m(
                    "a",
                    {
                      class: "inline-flex items-center gap-1.5 text-faint hover:text-primary",
                      href: entry.repository_url,
                      target: "_blank",
                      rel: "noopener noreferrer",
                    },
                    [m("span", "View the repository"), m.trust(icon("external-link", { size: LINK_GLYPH_SIZE }))],
                  ),
                ]),
              ]),
            ]),
          ],
        ),
      );
    },
  };
}

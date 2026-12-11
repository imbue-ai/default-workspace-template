/**
 * An app's details as a pop-over above the Showcase page. On the left, on the pale green, the app's slides: its
 * silent demo first (a still with a play button, which plays while the pointer is over the panel), then its
 * screenshots, one large at a time with its caption under it and a strip of thumbnails to switch between them (a
 * screenshot that fails to load is left out). On the right, the title, its category tags, the longer description
 * as the lead, the bullet list of what it does, the services it connects to, what it needs (when the template
 * catalog lists it), and "Add to my workspace" as a split button whose chevron opens a menu with "View the
 * repository". An app not published yet says so instead. It sits on the shared modal shell, so the backdrop,
 * Escape and the close button all dismiss it; Escape with the menu open closes only the menu.
 *
 * "Create a new workspace" is deliberately not offered: making one costs the person one of their two workspaces.
 */

import m from "mithril";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import { createMenu } from "@imbue/workspace-ui/src/components/menu";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ShowcaseApp } from "./showcaseApps";
import { isPublished, mediaUrl } from "./showcaseApps";
import type { TemplateRequirement } from "./TemplateDetail";
import { adoptTemplateUrlMessage } from "./TemplateDetail";
import { ShowcaseDemo, ShowcasePicture } from "./ShowcaseMedia";
import { DEMO_PLACEHOLDER_LABEL, tagChips } from "./TemplateShowcase";

const POPOVER_WIDTH = 1040;
const CLOSE_GLYPH_SIZE = 20;
const CHEVRON_GLYPH_SIZE = 20;
export const ADD_TO_WORKSPACE_LABEL = "Add to my workspace";
const CONNECTS_TO_TITLE = "Connects to";
export const NOT_PUBLISHED_NOTE = "Not published yet.";

/** One slide of the pop-over: the demo, or a screenshot with its caption. */
export interface PopoverSlide {
  kind: "video" | "image";
  /** The still the strip shows, and the screenshot itself; it names the slide. */
  still: string;
  /** The demo, for the video slide. */
  video: string;
  caption: string;
}

/** An app's slides in order: its demo when it has one, then its screenshots. */
export function popoverSlides(app: ShowcaseApp): PopoverSlide[] {
  const slides: PopoverSlide[] = [];
  if (app.video !== null) {
    slides.push({ kind: "video", still: mediaUrl(app.video.poster), video: mediaUrl(app.video.file), caption: "" });
  }
  for (const image of app.images) {
    slides.push({ kind: "image", still: mediaUrl(image.file), video: "", caption: image.caption });
  }
  return slides;
}

export interface TemplatePopoverAttrs {
  app: ShowcaseApp;
  /** What the app needs before it runs, from the template catalog; empty when the catalog does not list it. */
  requirements: readonly TemplateRequirement[];
  onClose: () => void;
  /** Start a chat whose first message is ``text``. */
  onStartWithText: (text: string) => void;
}

export function TemplatePopover(): m.Component<TemplatePopoverAttrs> {
  let shownStill: string | null = null;
  // The demo plays while the pointer is over the picture panel.
  let isMediaHovered = false;
  // The menu under the split button's chevron.
  const moreMenu = createMenu({
    placement: "below",
    align: "end",
    minWidth: 240,
    extraClass: "getting-started-more-menu",
  });
  // The screenshots that failed to load, left out of the strip.
  const missingStills = new Set<string>();

  function thumbnails(slides: readonly PopoverSlide[], current: PopoverSlide): m.Vnode {
    return m(
      "div",
      { class: "getting-started-media-strip mt-4 flex gap-3 overflow-x-auto" },
      slides.map((slide, position) =>
        m(
          "button",
          {
            key: slide.still,
            type: "button",
            class:
              "getting-started-media-thumb w-24 shrink-0 cursor-pointer overflow-hidden rounded-md border-2 focus-ring-gap " +
              (slide === current ? "border-content" : "border-transparent hover:border-border-strong"),
            "aria-label": slide.kind === "video" ? "Show the demo" : `Show screenshot ${position + 1}`,
            "aria-current": slide === current ? "true" : undefined,
            onclick: () => {
              shownStill = slide.still;
            },
          },
          m("img", {
            src: slide.still,
            alt: "",
            loading: "lazy",
            class: "block aspect-video w-full object-cover",
            onerror: () => {
              if (slide.kind === "image") missingStills.add(slide.still);
            },
          }),
        ),
      ),
    );
  }

  function shownSlide(app: ShowcaseApp, slide: PopoverSlide | undefined): m.Children {
    const frameClass = "rounded-lg border border-border shadow-raised";
    if (slide === undefined) {
      return m(ShowcasePicture, {
        src: "",
        alt: "",
        aspect: "landscape",
        placeholderLabel: DEMO_PLACEHOLDER_LABEL,
        frameClass,
      });
    }
    return [
      slide.kind === "video"
        ? m(ShowcaseDemo, {
            posterSrc: slide.still,
            videoSrc: slide.video,
            alt: `${app.title} in use`,
            placeholderLabel: DEMO_PLACEHOLDER_LABEL,
            isActive: isMediaHovered,
            frameClass,
          })
        : m(ShowcasePicture, {
            src: slide.still,
            alt: slide.caption === "" ? `A screenshot of ${app.title}` : slide.caption,
            aspect: "landscape",
            placeholderLabel: DEMO_PLACEHOLDER_LABEL,
            frameClass,
          }),
      slide.caption === ""
        ? null
        : m(
            "p",
            { class: "getting-started-caption getting-started-body m-0 mt-3 text-content-subtle" },
            slide.caption,
          ),
    ];
  }

  function actions(app: ShowcaseApp, onStartWithText: (text: string) => void): m.Children {
    if (!isPublished(app)) {
      return m(
        "p",
        { class: "getting-started-coming-soon getting-started-meta m-0 text-content-subtle" },
        NOT_PUBLISHED_NOTE,
      );
    }
    // A split button: the main part adds the app to this workspace; the chevron opens a link to its repository.
    return [
      m("div", { class: "getting-started-split flex w-full" }, [
        m(
          "button",
          {
            type: "button",
            class:
              "new-tab-template-adopt getting-started-popover-primary min-w-0 flex-1 cursor-pointer rounded-l-md " +
              "bg-surface-primary-bold px-8 py-4 text-content-on-primary transition-colors duration-base " +
              "hover:bg-primary-hover focus-ring-gap",
            onclick: () => onStartWithText(adoptTemplateUrlMessage(app.repositoryUrl)),
          },
          ADD_TO_WORKSPACE_LABEL,
        ),
        m(
          "button",
          {
            type: "button",
            class:
              "getting-started-split-toggle flex w-14 shrink-0 cursor-pointer items-center justify-center rounded-r-md " +
              "bg-surface-primary-bold text-content-on-primary transition-colors duration-base hover:bg-primary-hover " +
              "focus-ring-gap",
            "aria-label": "More options",
            "aria-haspopup": "menu",
            "aria-expanded": moreMenu.isOpen() ? "true" : "false",
            ...moreMenu.triggerAttrs(),
          },
          m.trust(icon("chevron-down", { size: CHEVRON_GLYPH_SIZE })),
        ),
      ]),
      moreMenu.view([
        {
          kind: "action",
          key: "view-repository",
          label: "View the repository",
          icon: "external-link",
          onSelect: () => {
            window.open(app.repositoryUrl, "_blank", "noopener,noreferrer");
          },
        },
      ]),
    ];
  }

  return {
    onremove() {
      moreMenu.dispose();
    },
    view(vnode) {
      const { app, requirements, onClose, onStartWithText } = vnode.attrs;
      const slides = popoverSlides(app).filter((slide) => !missingStills.has(slide.still));
      const current = slides.find((slide) => slide.still === shownStill) ?? slides[0];
      const lead = app.description === "" ? app.summary : app.description;
      return m(
        Modal,
        {
          onDismiss: onClose,
          onEscape: onClose,
          width: POPOVER_WIDTH,
          card: { role: "dialog", "aria-modal": "true", "aria-label": app.title, "data-app": app.slug },
        },
        m(
          "div",
          {
            class:
              "getting-started-popover getting-started-body -m-6 flex max-h-[min(680px,90vh)] overflow-hidden rounded-lg " +
              "text-left max-md:flex-col max-md:overflow-y-auto",
          },
          [
            m(
              "div",
              {
                class: "getting-started-card-frame flex min-w-0 flex-[3] flex-col justify-center p-8 max-md:p-5",
                onmouseenter: () => {
                  isMediaHovered = true;
                },
                onmouseleave: () => {
                  isMediaHovered = false;
                },
              },
              [
                shownSlide(app, current),
                slides.length > 1 && current !== undefined ? thumbnails(slides, current) : null,
              ],
            ),
            m("div", { class: "relative flex min-h-0 min-w-0 flex-[2] flex-col p-8 max-md:min-h-fit" }, [
              m(
                "button",
                {
                  type: "button",
                  class:
                    "getting-started-popover-close absolute top-4 right-4 flex h-8 w-8 cursor-pointer items-center " +
                    "justify-center rounded-full text-content-subtle hover:bg-neutral-hover hover:text-content focus-ring-gap",
                  "aria-label": "Close",
                  onclick: onClose,
                },
                m.trust(icon("close", { size: CLOSE_GLYPH_SIZE })),
              ),
              m("h2", { class: "getting-started-featured-title m-0 pr-10 text-content" }, app.title),
              m("div", { class: "mt-3" }, tagChips(app.tags)),
              // Only the text scrolls, so the actions stay in reach however long it runs.
              m("div", { class: "getting-started-popover-text -mr-3 mt-4 min-h-0 flex-1 overflow-y-auto pr-3" }, [
                m("p", { class: "getting-started-popover-lead m-0 text-content" }, lead),
                app.bullets.length === 0
                  ? null
                  : m(
                      "ul",
                      { class: "getting-started-bullets m-0 mt-4 list-disc pl-5 text-content" },
                      app.bullets.map((bullet) => m("li", { key: bullet, class: "mt-1.5" }, bullet)),
                    ),
                app.connectsTo.length === 0
                  ? null
                  : m("section", { class: "getting-started-connects mt-6" }, [
                      m("h3", { class: "getting-started-overline m-0 text-content-subtlest" }, CONNECTS_TO_TITLE),
                      m(
                        "ul",
                        { class: "m-0 mt-2 flex list-none flex-wrap gap-2 p-0" },
                        app.connectsTo.map((service) =>
                          m("li", { key: service, class: "getting-started-connect" }, service),
                        ),
                      ),
                    ]),
                requirements.length === 0
                  ? null
                  : m("section", { class: "mt-6" }, [
                      m("h3", { class: "getting-started-overline m-0 text-content-subtlest" }, "Needs"),
                      m(
                        "ul",
                        { class: "m-0 mt-2 flex list-none flex-wrap gap-2 p-0" },
                        requirements.map((requirement) =>
                          m(
                            "li",
                            {
                              class: "getting-started-need border border-border text-content",
                              title: requirement.detail,
                            },
                            requirement.label,
                          ),
                        ),
                      ),
                    ]),
              ]),
              m("div", { class: "mt-5 shrink-0 border-t border-border pt-5" }, actions(app, onStartWithText)),
            ]),
          ],
        ),
      );
    },
  };
}

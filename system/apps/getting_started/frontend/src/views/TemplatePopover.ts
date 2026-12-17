/**
 * An app's details as a pop-over above the Showcase page. On the left, on the pale green, the app's slides: its
 * silent demo first, playing by itself as the pop-over opens (muted and looping; a still for someone who asked for
 * less motion), then its screenshots, one large at a time with its caption under it and a strip of thumbnails to
 * switch between them (a screenshot that fails to load is left out). On the right, the title, its category tags,
 * the longer description as the lead, the bullet list of what it does, an inline "View the repository" link, the
 * services it connects to, what it needs (when the template catalog lists it; when the catalog could not be loaded,
 * the shared inline failure state in its place, with Try again and an agent), and at the very bottom the main
 * action, "Add to my workspace". Taking it, and a click on the repository link, are told to ``onAction`` with the
 * app's slug. An app not published yet says so instead. It sits on the shared modal shell, so
 * the backdrop, Escape and the close button all dismiss it.
 *
 * "Create a new workspace" is deliberately not offered: making one costs the person one of their two workspaces.
 */

import m from "mithril";
import type { GettingStartedActionKind, ShellConnection } from "@imbue/workspace-ui/src/app_contract";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ShowcaseApp } from "./showcaseApps";
import { isPublished, mediaUrl } from "./showcaseApps";
import type { TemplateRequirement } from "./TemplateDetail";
import { addToWorkspaceMessage } from "./TemplateDetail";
import { ShowcaseDemo, ShowcasePicture } from "./ShowcaseMedia";
import { DEMO_PLACEHOLDER_LABEL, tagChips } from "./TemplateShowcase";

const POPOVER_WIDTH = 1040;
const CLOSE_GLYPH_SIZE = 20;
const LINK_GLYPH_SIZE = 16;
/** Where the repository link sits in the text column: just above "Connects to", or after it. */
export const REPOSITORY_LINK_PLACEMENT: "above-connects" | "below-connects" = "below-connects";
export const ADD_TO_WORKSPACE_LABEL = "Add to my workspace";
const CONNECTS_TO_TITLE = "Connects to";
export const NOT_PUBLISHED_NOTE = "Not published yet.";
const NEEDS_TITLE = "Needs";
export const REQUIREMENTS_FAILED_MESSAGE = "What this app needs couldn't be loaded.";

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
  /** Why the template catalog could not be loaded, behind "See details"; null when it could. */
  requirementsFailureDetails: string | null;
  /** Fetch the template catalog again, after it could not be loaded. */
  onRetryRequirements: () => void;
  /** The page's connection to the shell, through which the failure state asks an agent or reports a bug. */
  connection: Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug"> | null;
  onClose: () => void;
  /** Start a chat whose first message is ``text``. */
  onStartWithText: (text: string) => void;
  /** Told that the main action was taken or the repository link clicked, on which app (its slug). */
  onAction: (actionKind: GettingStartedActionKind, actionKey: string) => void;
}

export function TemplatePopover(): m.Component<TemplatePopoverAttrs> {
  let shownStill: string | null = null;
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
            isActive: true,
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

  function actions(app: ShowcaseApp, attrs: TemplatePopoverAttrs): m.Children {
    if (!isPublished(app)) {
      return m(
        "p",
        { class: "getting-started-coming-soon getting-started-meta m-0 text-content-subtle" },
        NOT_PUBLISHED_NOTE,
      );
    }
    return m(
      "button",
      {
        type: "button",
        class:
          "new-tab-template-adopt getting-started-popover-primary w-full cursor-pointer rounded-md " +
          "bg-surface-primary-bold px-8 py-4 text-content-on-primary transition-colors duration-base " +
          "hover:bg-primary-hover focus-ring-gap",
        onclick: () => {
          attrs.onAction("template_adopted", app.slug);
          attrs.onStartWithText(addToWorkspaceMessage(app));
        },
      },
      ADD_TO_WORKSPACE_LABEL,
    );
  }

  /** What the app needs, or, when the catalog that says it could not be loaded, the shared inline failure state:
   *  Try again (a fresh fetch) leads, then an agent where a shell frames the page. An app not published has no
   *  template to look up, so it shows neither. */
  function needs(app: ShowcaseApp, attrs: TemplatePopoverAttrs): m.Vnode | null {
    const heading = m("h3", { class: "getting-started-overline m-0 text-content-subtlest" }, NEEDS_TITLE);
    if (attrs.requirementsFailureDetails !== null) {
      if (!isPublished(app)) return null;
      return m("section", { class: "mt-6" }, [
        heading,
        m(FailureState, {
          connection: attrs.connection,
          failure: {
            message: REQUIREMENTS_FAILED_MESSAGE,
            details: attrs.requirementsFailureDetails,
            isHelpOwed: true,
          },
          action: { label: "Try again", onclick: attrs.onRetryRequirements },
          inline: true,
          extra: "getting-started-needs-failed mt-2",
        }),
      ]);
    }
    if (attrs.requirements.length === 0) return null;
    return m("section", { class: "mt-6" }, [
      heading,
      m(
        "ul",
        { class: "m-0 mt-2 flex list-none flex-wrap gap-2 p-0" },
        attrs.requirements.map((requirement) =>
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
    ]);
  }

  /** The inline link to the app's repository. */
  function repositoryLink(app: ShowcaseApp, attrs: TemplatePopoverAttrs): m.Vnode | null {
    if (!isPublished(app)) return null;
    return m(
      "a",
      {
        class:
          "getting-started-repository-link getting-started-meta mt-5 inline-flex items-center gap-1.5 text-content " +
          "underline underline-offset-4 hover:text-content-accent",
        href: app.repositoryUrl,
        target: "_blank",
        rel: "noopener noreferrer",
        "data-repository-link": "",
        onclick: () => attrs.onAction("template_repository_opened", app.slug),
      },
      [m.trust(icon("external-link", { size: LINK_GLYPH_SIZE })), m("span", "View the repository")],
    );
  }

  return {
    view(vnode) {
      const { app, onClose } = vnode.attrs;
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
                REPOSITORY_LINK_PLACEMENT === "above-connects" ? m("div", repositoryLink(app, vnode.attrs)) : null,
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
                REPOSITORY_LINK_PLACEMENT === "below-connects" ? m("div", repositoryLink(app, vnode.attrs)) : null,
                needs(app, vnode.attrs),
              ]),
              m("div", { class: "mt-6 shrink-0" }, actions(app, vnode.attrs)),
            ]),
          ],
        ),
      );
    },
  };
}

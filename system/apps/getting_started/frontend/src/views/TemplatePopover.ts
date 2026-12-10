/**
 * An app's details as a pop-over above the Showcase page. On the left, on the warm tint, the app's media: the
 * looping demo first, then its screenshots, one large at a time with a strip of thumbnails under it to switch
 * between them (a screenshot not uploaded is left out of the strip; the demo shows its placeholder until it is
 * uploaded). On the right, the title, who made it, the one-line description, the longer one when there is one,
 * what it needs (when the template catalog lists it), and the two ways to take it on -- the primary one as a
 * full-width button, the other as a quiet link under it -- with a link to its repository. An app not published
 * yet says it is coming instead. It sits on the shared modal shell, so the backdrop, Escape and the close button
 * all dismiss it.
 */

import m from "mithril";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ShowcaseApp } from "./showcaseApps";
import { demoUrl, isPublished, screenshotUrls } from "./showcaseApps";
import type { TemplateRequirement } from "./TemplateDetail";
import { adoptTemplateUrlMessage, createWorkspaceFromTemplateUrlMessage } from "./TemplateDetail";
import { ShowcasePicture } from "./ShowcaseMedia";
import { DEMO_PLACEHOLDER_LABEL } from "./TemplateShowcase";

const POPOVER_WIDTH = 1040;
const CLOSE_GLYPH_SIZE = 20;
const LINK_GLYPH_SIZE = 14;
export const COMING_SOON_NOTE = "Coming soon: this app is not published yet.";

export interface TemplatePopoverAttrs {
  app: ShowcaseApp;
  /** What the app needs before it runs, from the template catalog; empty when the catalog does not list it. */
  requirements: readonly TemplateRequirement[];
  onClose: () => void;
  /** Start a chat whose first message is ``text``. */
  onStartWithText: (text: string) => void;
}

export function TemplatePopover(): m.Component<TemplatePopoverAttrs> {
  let shownUrl: string | null = null;
  // The screenshots that failed to load (not uploaded), left out of the strip.
  const missingScreenshots = new Set<string>();

  function thumbnails(media: readonly string[], current: string): m.Vnode {
    return m(
      "div",
      { class: "getting-started-media-strip mt-4 flex gap-3" },
      media.map((url, position) =>
        m(
          "button",
          {
            key: url,
            type: "button",
            class:
              "getting-started-media-thumb w-24 shrink-0 cursor-pointer overflow-hidden rounded-md border-2 focus-ring-gap " +
              (url === current ? "border-content" : "border-transparent hover:border-border-strong"),
            "aria-label": position === 0 ? "Show the demo" : `Show screenshot ${position}`,
            "aria-current": url === current ? "true" : undefined,
            onclick: () => {
              shownUrl = url;
            },
          },
          position === 0
            ? m(ShowcasePicture, { src: url, alt: "", aspect: "landscape", placeholderLabel: "Demo", frameClass: "" })
            : m("img", {
                src: url,
                alt: "",
                loading: "lazy",
                class: "block aspect-video w-full object-cover",
                onerror: () => {
                  missingScreenshots.add(url);
                },
              }),
        ),
      ),
    );
  }

  function actions(app: ShowcaseApp, onStartWithText: (text: string) => void): m.Children {
    if (!isPublished(app)) {
      return m(
        "p",
        { class: "getting-started-coming-soon getting-started-meta m-0 text-content-subtle" },
        COMING_SOON_NOTE,
      );
    }
    return [
      m(
        "button",
        {
          type: "button",
          class:
            "new-tab-template-adopt getting-started-popover-primary w-full cursor-pointer rounded-md " +
            "bg-surface-primary-bold px-8 py-4 text-content-on-primary transition-colors duration-base " +
            "hover:bg-primary-hover focus-ring-gap",
          onclick: () => onStartWithText(adoptTemplateUrlMessage(app.repositoryUrl)),
        },
        "Make it mine",
      ),
      m("div", { class: "mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2" }, [
        m(
          "button",
          {
            type: "button",
            class:
              "new-tab-template-create-machine getting-started-meta cursor-pointer text-content " +
              "underline underline-offset-4 hover:text-content-accent",
            onclick: () => onStartWithText(createWorkspaceFromTemplateUrlMessage(app.repositoryUrl)),
          },
          "Create a new workspace from this",
        ),
        m(
          "a",
          {
            class: "getting-started-meta inline-flex items-center gap-1.5 text-content-subtlest hover:text-content",
            href: app.repositoryUrl,
            target: "_blank",
            rel: "noopener noreferrer",
          },
          [m("span", "View the repository"), m.trust(icon("external-link", { size: LINK_GLYPH_SIZE }))],
        ),
      ]),
    ];
  }

  return {
    view(vnode) {
      const { app, requirements, onClose, onStartWithText } = vnode.attrs;
      const demo = demoUrl(app);
      const media = [demo, ...screenshotUrls(app).filter((url) => !missingScreenshots.has(url))];
      const current = shownUrl !== null && media.includes(shownUrl) ? shownUrl : demo;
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
              "getting-started-popover getting-started-body -m-6 flex max-h-[min(640px,88vh)] overflow-hidden rounded-lg " +
              "text-left max-md:flex-col max-md:overflow-y-auto",
          },
          [
            m(
              "div",
              { class: "getting-started-card-frame flex min-w-0 flex-[3] flex-col justify-center p-8 max-md:p-5" },
              [
                m(ShowcasePicture, {
                  src: current,
                  alt: current === demo ? `${app.title} in use` : `A screenshot of ${app.title}`,
                  aspect: "landscape",
                  placeholderLabel: DEMO_PLACEHOLDER_LABEL,
                  frameClass: "rounded-lg border border-border shadow-raised",
                }),
                media.length > 1 ? thumbnails(media, current) : null,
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
              m("p", { class: "getting-started-meta m-0 mt-1 text-content-subtlest" }, `by ${app.author}`),
              // Only the text scrolls, so the actions stay in reach however long it runs.
              m("div", { class: "getting-started-popover-text -mr-3 mt-4 min-h-0 flex-1 overflow-y-auto pr-3" }, [
                m("p", { class: "getting-started-popover-lead m-0 text-content" }, app.summary),
                app.description === "" ? null : m("p", { class: "m-0 mt-3 text-content-subtle" }, app.description),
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

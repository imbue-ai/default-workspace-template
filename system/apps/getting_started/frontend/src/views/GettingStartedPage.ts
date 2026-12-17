/**
 * The Getting Started page, shown to people as "Showcase" (launcher-and-getting-started plan
 * section 3.6), top to bottom: a heading and its lead line, "See it in use" (a carousel of vertical
 * reels), then "Featured", one grid of the apps Showcase presents (``SHOWCASE_APPS``), with
 * "See more" under it linking to the Inspirations page. Every picture and video comes from the
 * onboarding media bucket and shows a placeholder until it is uploaded. The page is its own
 * scroller, since the shared base styles pin the body to the viewport. A card pops the app's details
 * over the page. Every action starts a chat with a seeded text through the one callback the page is
 * given (``shell:start-with-text``); the page names no app. A pop-over opened, an "Add to my workspace" taken (in
 * the pop-over or under a reel) and a click on the pop-over's repository link are each told to ``onAction`` with
 * the app's slug, never the text the action starts. The template catalog is read only for what a template needs,
 * which the pop-over lists; when the catalog could not be loaded, the pop-over says so in that place, with Try again
 * and an agent.
 */

import m from "mithril";
import type { GettingStartedActionKind, ShellConnection } from "@imbue/workspace-ui/src/app_contract";
import type { TemplateCatalogState } from "../models/TemplateCatalog";
import type { ShowcaseApp, ShowcaseReel } from "./showcaseApps";
import { SHOWCASE_APPS, SHOWCASE_REELS } from "./showcaseApps";
import { addToWorkspaceMessage, requirementsForRepository } from "./TemplateDetail";
import { TemplatePopover } from "./TemplatePopover";
import { ShowcaseSection } from "./TemplateShowcase";
import { VideoShowcase } from "./VideoShowcase";

const TITLE = "What will you make?";
const SUBTITLE = "See how people use Studio, then start from something someone already built.";
// The sections have no visible headings; these name them for assistive tech.
const APPS_LABEL = "Apps to start from";
const VIDEOS_LABEL = "See it in use";
const SEE_MORE_LABEL = "See more";
/** Where "See more" under Featured goes: the brand's full gallery of what people have built. */
export const INSPIRATIONS_URL = "https://imbue.com/inspirations";

export interface GettingStartedPageAttrs {
  /** The template catalog, read only for what each app's template needs. */
  readonly catalog: TemplateCatalogState;
  /** Start a chat whose first message is ``text``. */
  readonly onStartWithText: (text: string) => void;
  /** Fetch the template catalog again, after it could not be loaded. */
  readonly onRetryTemplates: () => void;
  /** The page's connection to the shell that frames it, through which "Ask an agent to fix this" asks an agent and
   *  "Report a bug" asks for the bug report. */
  readonly connection: Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug"> | null;
  /** Told which part of the page was used, and on which app (its slug). */
  readonly onAction: (actionKind: GettingStartedActionKind, actionKey: string) => void;
  /** The apps to present; Showcase's own list unless a test passes another. */
  readonly apps?: readonly ShowcaseApp[];
  /** The reels to show; Showcase's own list unless a test passes another. */
  readonly reels?: readonly ShowcaseReel[];
}

export function GettingStartedPage(): m.Component<GettingStartedPageAttrs> {
  // The app whose details are popped over the page, or null.
  let popoverApp: ShowcaseApp | null = null;

  function hero(): m.Vnode {
    return m("header", { class: "getting-started-hero flex flex-col items-center pt-6 text-center" }, [
      m("h1", { class: "getting-started-title text-content" }, TITLE),
      m("p", { class: "getting-started-subtitle mt-3 text-content-subtle" }, SUBTITLE),
    ]);
  }

  function pick(app: ShowcaseApp, attrs: GettingStartedPageAttrs): void {
    attrs.onAction("template_opened", app.slug);
    popoverApp = app;
  }

  /** "See it in use": the reels, above Featured; left out while no app has one. */
  function videos(
    reels: readonly ShowcaseReel[],
    apps: readonly ShowcaseApp[],
    attrs: GettingStartedPageAttrs,
  ): m.Vnode | null {
    if (reels.length === 0) return null;
    return m(
      "section",
      { class: "getting-started-showcase mt-8", "data-showcase": "videos", "aria-label": VIDEOS_LABEL },
      [
        m(VideoShowcase, {
          reels,
          apps,
          onAdd: (app) => {
            attrs.onAction("template_adopted", app.slug);
            attrs.onStartWithText(addToWorkspaceMessage(app));
          },
        }),
      ],
    );
  }

  return {
    view(vnode) {
      const attrs = vnode.attrs;
      const apps = attrs.apps ?? SHOWCASE_APPS;
      const reels = attrs.reels ?? SHOWCASE_REELS;
      const templates = attrs.catalog.kind === "loaded" ? attrs.catalog.catalog.templates : [];
      return m(
        "main",
        {
          class:
            "getting-started-page getting-started-body h-svh w-full overflow-y-auto bg-surface px-6 pt-5 pb-16 text-content",
        },
        [
          m("div", { class: "@container mx-auto w-full max-w-6xl" }, [
            hero(),
            videos(reels, apps, attrs),
            m(ShowcaseSection, {
              sectionKey: "featured",
              label: APPS_LABEL,
              apps,
              onPick: (app: ShowcaseApp) => pick(app, attrs),
              seeMore: { label: SEE_MORE_LABEL, url: INSPIRATIONS_URL },
            }),
          ]),
          popoverApp === null
            ? null
            : m(TemplatePopover, {
                app: popoverApp,
                requirements: requirementsForRepository(templates, popoverApp.repositoryUrl),
                requirementsFailureDetails: attrs.catalog.kind === "failed" ? attrs.catalog.details : null,
                onRetryRequirements: attrs.onRetryTemplates,
                connection: attrs.connection,
                onClose: () => {
                  popoverApp = null;
                },
                onStartWithText: attrs.onStartWithText,
                onAction: attrs.onAction,
              }),
        ],
      );
    },
  };
}

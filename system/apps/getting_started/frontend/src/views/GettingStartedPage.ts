/**
 * The Getting Started page, shown to people as "Showcase" (launcher-and-getting-started plan
 * section 3.6), top to bottom: a heading and its lead line, "See it in use" (a carousel of vertical
 * reels), then "Featured", one grid of the apps Showcase presents (``SHOWCASE_APPS``), with
 * "See more" under it linking to the Inspirations page. Every picture and video comes from the
 * onboarding media bucket and shows a placeholder until it is uploaded. The page is its own
 * scroller, since the shared base styles pin the body to the viewport. A card pops the app's details
 * over the page. Every action starts a chat with a seeded text through the one callback the page is
 * given (``shell:start-with-text``); the page names no app. The template catalog is read only for
 * what a template needs, which the pop-over lists.
 */

import m from "mithril";
import type { TemplateCatalogState } from "../models/TemplateCatalog";
import type { ShowcaseApp, ShowcaseReel } from "./showcaseApps";
import { SHOWCASE_APPS, SHOWCASE_REELS } from "./showcaseApps";
import { requirementsForRepository } from "./TemplateDetail";
import { TemplatePopover } from "./TemplatePopover";
import { ShowcaseSection } from "./TemplateShowcase";
import { VideoShowcase } from "./VideoShowcase";

const TITLE = "What will you make?";
const SUBTITLE = "See how people use Studio, then start from something someone already built.";
const FEATURED_TITLE = "Featured";
const FEATURED_CAPTION = "Hand-picked favorites from the Studio team and community.";
const VIDEOS_TITLE = "See it in use";
const VIDEOS_CAPTION = "Short videos of people using what they built.";
const SEE_MORE_LABEL = "See more";
/** Where "See more" under Featured goes: the brand's full gallery of what people have built. */
export const INSPIRATIONS_URL = "https://imbue.com/inspirations";

// The brand's Energy band across the top of the page, as the Inspirations page hangs its header: a solid fill
// whose foot runs down in rounded drips that meet at upward points. Drawn on a 1440-wide box and stretched to the
// page, which only widens or narrows the drips.
const ENERGY_BAND_PATH =
  "M0 0H1440V150C1440 200 1340 225 1250 222C1150 219 1060 170 1030 110C1015 80 1008 70 1000 68C992 70 985 80 975 " +
  "105C930 200 850 232 760 232C670 232 590 180 552 110C538 82 528 62 520 60C512 62 503 80 492 105C450 190 400 212 " +
  "330 212C260 212 215 160 198 110C190 88 186 72 180 70C174 72 168 88 160 112C140 170 110 200 60 200C30 200 10 190 " +
  "0 180Z";

export interface GettingStartedPageAttrs {
  /** The template catalog, read only for what each app's template needs. */
  readonly catalog: TemplateCatalogState;
  /** Start a chat whose first message is ``text``. */
  readonly onStartWithText: (text: string) => void;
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

  function pick(app: ShowcaseApp): void {
    popoverApp = app;
  }

  /** "See it in use": the reels, above Featured; left out while no app has one. */
  function videos(reels: readonly ShowcaseReel[], apps: readonly ShowcaseApp[]): m.Vnode | null {
    if (reels.length === 0) return null;
    return m("section", { class: "getting-started-showcase mt-10", "data-showcase": "videos" }, [
      m("div", { class: "mb-5 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1" }, [
        m("h2", { class: "getting-started-overline text-content-subtle" }, VIDEOS_TITLE),
        m("p", { class: "getting-started-body text-content-subtlest" }, VIDEOS_CAPTION),
      ]),
      m(VideoShowcase, { reels, apps, onPick: pick }),
    ]);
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
          energyBand(),
          m("div", { class: "@container mx-auto w-full max-w-5xl" }, [
            hero(),
            videos(reels, apps),
            m(ShowcaseSection, {
              sectionKey: "featured",
              title: FEATURED_TITLE,
              caption: FEATURED_CAPTION,
              apps,
              onPick: pick,
              seeMore: { label: SEE_MORE_LABEL, url: INSPIRATIONS_URL },
            }),
          ]),
          popoverApp === null
            ? null
            : m(TemplatePopover, {
                app: popoverApp,
                requirements: requirementsForRepository(templates, popoverApp.repositoryUrl),
                onClose: () => {
                  popoverApp = null;
                },
                onStartWithText: attrs.onStartWithText,
              }),
        ],
      );
    },
  };
}

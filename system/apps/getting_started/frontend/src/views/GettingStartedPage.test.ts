// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import type { TemplateCatalogState } from "../models/TemplateCatalog";
import { catalogTemplateRecord, showcaseAppRecord } from "../testing/records";
import type { ShowcaseApp, ShowcaseReel } from "./showcaseApps";
import { SHOWCASE_APPS } from "./showcaseApps";
import { GettingStartedPage } from "./GettingStartedPage";

afterEach(() => {
  unmountViews();
});

const APPS: readonly ShowcaseApp[] = [
  showcaseAppRecord("relay", { title: "Relay" }),
  showcaseAppRecord("zenbox", { repositoryUrl: "https://github.com/someone/zenbox" }),
  showcaseAppRecord("invoice-app", { repositoryUrl: "" }),
];

const REELS: readonly ShowcaseReel[] = [
  {
    slug: "relay",
    title: "Answering every message",
    person: "Rose",
    description: "Rose clears her inbox.",
    appSlug: "relay",
  },
];

// The catalog lists Zenbox's template, so its pop-over can say what it needs.
const CATALOG: TemplateCatalogState = {
  kind: "loaded",
  isStale: false,
  catalog: {
    generated_at: "",
    templates: [
      catalogTemplateRecord("zenbox", { repository_url: "https://github.com/someone/zenbox", needs_ai: true }),
    ],
    apps: [],
    shelves: [],
  },
};

function render(
  apps: readonly ShowcaseApp[] = APPS,
  catalog: TemplateCatalogState = CATALOG,
  reels: readonly ShowcaseReel[] = REELS,
): { root: HTMLElement; started: string[] } {
  const started: string[] = [];
  const root = mountView(() =>
    m(GettingStartedPage, { catalog, apps, reels, onStartWithText: (text) => started.push(text) }),
  );
  return { root, started };
}

function sections(root: HTMLElement): (string | null)[] {
  return Array.from(root.querySelectorAll("[data-showcase]")).map((section) => section.getAttribute("data-showcase"));
}

describe("the Showcase page", () => {
  it("leads with the heading and its line, then the reels, then every app under Featured", () => {
    const { root } = render();
    expect(root.querySelector("h1")!.textContent).toBe("What will you make?");
    expect(root.querySelector(".getting-started-subtitle")!.textContent).toBe(
      "See how people use Studio, then start from something someone already built.",
    );
    expect(sections(root)).toEqual(["videos", "featured"]);
    expect(root.querySelector('[data-showcase="videos"] h2')!.textContent).toBe("See it in use");
    expect(
      Array.from(root.querySelectorAll('[data-showcase="featured"] .getting-started-featured-card')).map((card) =>
        card.getAttribute("data-app"),
      ),
    ).toEqual(["relay", "zenbox", "invoice-app"]);
    expect(root.querySelector(".getting-started-energy")).not.toBeNull();
  });

  it("presents Showcase's own fourteen apps and three reels by default", () => {
    const root = mountView(() => m(GettingStartedPage, { catalog: CATALOG, onStartWithText: () => undefined }));
    expect(root.querySelectorAll(".getting-started-featured-card")).toHaveLength(SHOWCASE_APPS.length);
    expect(root.querySelectorAll(".getting-started-video-dot")).toHaveLength(3);
    expect(root.querySelectorAll("[data-video-step]")).toHaveLength(2);
  });

  it("leaves out See it in use while there is no reel", () => {
    const { root } = render([showcaseAppRecord("zenbox")], CATALOG, []);
    expect(sections(root)).toEqual(["featured"]);
  });

  it("a card pops the app's details over the page, with what the catalog says it needs, and closes three ways", () => {
    const { root, started } = render();
    const open = (): void => {
      root.querySelector<HTMLElement>('[data-showcase="featured"] [data-app="zenbox"]')!.click();
      m.redraw.sync();
    };
    open();
    const popover = root.querySelector<HTMLElement>('.modal-card[data-app="zenbox"]')!;
    expect(popover.getAttribute("role")).toBe("dialog");
    expect(Array.from(popover.querySelectorAll(".getting-started-need")).map((need) => need.textContent)).toEqual([
      "An AI model",
    ]);
    // The page stays underneath.
    expect(root.querySelector("h1")).not.toBeNull();
    popover.querySelector<HTMLElement>(".new-tab-template-adopt")!.click();
    expect(started).toEqual(["/use-template https://github.com/someone/zenbox"]);

    root.querySelector<HTMLElement>(".getting-started-popover-close")!.click();
    m.redraw.sync();
    expect(root.querySelector(".modal-card")).toBeNull();

    open();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    m.redraw.sync();
    expect(root.querySelector(".modal-card")).toBeNull();

    open();
    root
      .querySelector<HTMLElement>(".modal-overlay")!
      .dispatchEvent(new MouseEvent("mousedown", { button: 0, bubbles: true }));
    m.redraw.sync();
    expect(root.querySelector(".modal-card")).toBeNull();
  });

  it("a reel's button opens its app's details, and an unpublished app's say it is coming", () => {
    const { root } = render();
    root.querySelector<HTMLElement>(".getting-started-video-cta")!.click();
    m.redraw.sync();
    expect(root.querySelector('.modal-card[data-app="relay"]')).not.toBeNull();
    root.querySelector<HTMLElement>(".getting-started-popover-close")!.click();
    m.redraw.sync();

    root.querySelector<HTMLElement>('[data-showcase="featured"] [data-app="invoice-app"]')!.click();
    m.redraw.sync();
    expect(root.querySelector(".getting-started-coming-soon")).not.toBeNull();
  });

  it("shows the apps whether or not the catalog loaded, listing needs only when it did", () => {
    for (const catalog of [{ kind: "loading" }, { kind: "failed" }, { kind: "disabled" }] as TemplateCatalogState[]) {
      const { root } = render(APPS, catalog);
      expect(root.querySelectorAll(".getting-started-featured-card")).toHaveLength(3);
      root.querySelector<HTMLElement>('[data-app="zenbox"]')!.click();
      m.redraw.sync();
      expect(root.querySelector(".getting-started-need")).toBeNull();
      unmountViews();
    }
  });
});

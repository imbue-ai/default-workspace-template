// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import type { TemplateCatalogState } from "../models/TemplateCatalog";
import { catalogTemplateRecord, showcaseAppRecord, showcaseReelRecord } from "../testing/records";
import type { ShowcaseApp, ShowcaseReel } from "./showcaseApps";
import { SHOWCASE_APPS, SHOWCASE_REELS } from "./showcaseApps";
import { GettingStartedPage } from "./GettingStartedPage";

afterEach(() => {
  unmountViews();
});

const APPS: readonly ShowcaseApp[] = [
  showcaseAppRecord("relay", { title: "Relay" }),
  showcaseAppRecord("zenbox", { repositoryUrl: "https://github.com/someone/zenbox" }),
  showcaseAppRecord("invoice-app", { repositoryUrl: "" }),
];

const REELS: readonly ShowcaseReel[] = [showcaseReelRecord("relay", { buttonLabel: "See Relay" })];

// The catalog lists Zenbox's template, so its pop-over can say what it needs.
const CATALOG: TemplateCatalogState = {
  kind: "loaded",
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
): { root: HTMLElement; started: string[]; actions: [string, string][]; retries: number[]; asks: string[] } {
  const started: string[] = [];
  const actions: [string, string][] = [];
  const retries: number[] = [];
  const asks: string[] = [];
  const root = mountView(() =>
    m(GettingStartedPage, {
      catalog,
      apps,
      reels,
      onStartWithText: (text) => started.push(text),
      onRetryTemplates: () => retries.push(retries.length + 1),
      connection: {
        hasShell: () => true,
        askAgent: (text) => {
          asks.push(text);
          return Promise.resolve({ isOpened: true });
        },
        canReportBug: () => true,
        reportBug: () => undefined,
      },
      onAction: (actionKind, actionKey) => actions.push([actionKind, actionKey]),
    }),
  );
  return { root, started, actions, retries, asks };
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
    // Neither section has a visible heading.
    expect(root.querySelector("h2")).toBeNull();
    expect(root.textContent).not.toContain("Short videos of people");
    expect(root.textContent).not.toContain("Hand-picked");
    expect(
      Array.from(root.querySelectorAll('[data-showcase="featured"] .getting-started-featured-card')).map((card) =>
        card.getAttribute("data-app"),
      ),
    ).toEqual(["relay", "zenbox", "invoice-app"]);
    expect(root.querySelector(".getting-started-energy")).toBeNull();
  });

  it("presents Showcase's own fourteen apps and four reels by default", () => {
    const root = mountView(() =>
      m(GettingStartedPage, {
        catalog: CATALOG,
        onStartWithText: () => undefined,
        onRetryTemplates: () => undefined,
        connection: null,
        onAction: () => undefined,
      }),
    );
    expect(root.querySelectorAll(".getting-started-featured-card")).toHaveLength(SHOWCASE_APPS.length);
    expect(root.querySelectorAll(".getting-started-video-dot")).toHaveLength(SHOWCASE_REELS.length);
    expect(root.querySelectorAll("[data-video-step]")).toHaveLength(2);
  });

  it("leaves out See it in use while there is no reel", () => {
    const { root } = render([showcaseAppRecord("zenbox")], CATALOG, []);
    expect(sections(root)).toEqual(["featured"]);
  });

  it("a card pops the app's details over the page, with what the catalog says it needs, and closes three ways", () => {
    const { root, started, actions } = render();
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
    expect(actions).toEqual([
      ["template_opened", "zenbox"],
      ["template_adopted", "zenbox"],
    ]);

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

  it("a reel's Add to my workspace adopts its app's template, and an unpublished app's details say so", () => {
    const { root, started, actions } = render();
    const cta = root.querySelector<HTMLElement>(".getting-started-video-cta")!;
    expect(cta.textContent).toBe("Add to my workspace");
    cta.click();
    expect(started).toEqual(["/use-template https://github.com/someone/relay"]);
    expect(actions).toEqual([["template_adopted", "relay"]]);
    expect(root.querySelector(".modal-card")).toBeNull();

    root.querySelector<HTMLElement>('[data-showcase="featured"] [data-app="invoice-app"]')!.click();
    m.redraw.sync();
    expect(root.querySelector(".getting-started-coming-soon")).not.toBeNull();
  });

  it("Add to my workspace installs a published app, from its card's pop-over and from its reel", () => {
    const tracker = showcaseAppRecord("tracker", { kind: "app" });
    const { root, started, actions } = render([tracker], CATALOG, [showcaseReelRecord("tracker")]);
    root.querySelector<HTMLElement>(".getting-started-video-cta")!.click();
    root.querySelector<HTMLElement>('[data-showcase="featured"] [data-app="tracker"]')!.click();
    m.redraw.sync();
    root.querySelector<HTMLElement>('.modal-card[data-app="tracker"] .new-tab-template-adopt')!.click();
    expect(started).toEqual([
      "/install-app https://github.com/someone/tracker",
      "/install-app https://github.com/someone/tracker",
    ]);
    expect(actions).toEqual([
      ["template_adopted", "tracker"],
      ["template_opened", "tracker"],
      ["template_adopted", "tracker"],
    ]);
  });

  it("shows the apps whether or not the catalog loaded, listing needs only when it did", () => {
    const catalogs: TemplateCatalogState[] = [
      { kind: "loading" },
      { kind: "failed", details: "HTTP 502" },
      { kind: "disabled" },
    ];
    for (const catalog of catalogs) {
      const { root } = render(APPS, catalog);
      expect(root.querySelectorAll(".getting-started-featured-card")).toHaveLength(3);
      root.querySelector<HTMLElement>('[data-app="zenbox"]')!.click();
      m.redraw.sync();
      expect(root.querySelector(".getting-started-need")).toBeNull();
      unmountViews();
    }
  });

  it("says in the pop-over what the app needs couldn't be loaded when the catalog failed, with Try again and an agent", () => {
    const { root, retries, asks } = render(APPS, { kind: "failed", details: "HTTP 502" });
    root.querySelector<HTMLElement>('[data-showcase="featured"] [data-app="zenbox"]')!.click();
    m.redraw.sync();
    // The shared in-page failure state, inline where the pop-over lists what the app needs.
    const state = root.querySelector<HTMLElement>('.modal-card[data-app="zenbox"] .getting-started-needs-failed')!;
    expect(state.classList.contains("failure-state")).toBe(true);
    expect(state.querySelector(".failure-state-message")!.textContent).toBe("What this app needs couldn't be loaded.");
    // The reason waits behind a collapsed "See details".
    const seeDetails = state.querySelector<HTMLDetailsElement>("details")!;
    expect(seeDetails.open).toBe(false);
    expect(seeDetails.querySelector("summary")!.textContent).toBe("See details");
    expect(seeDetails.querySelector("pre")!.textContent).toBe("HTTP 502");
    // Try again leads and fetches again, in place; then an agent, asked in the chat about this page's app.
    const buttons = [...state.querySelectorAll<HTMLButtonElement>("button")];
    expect(buttons.map((button) => button.textContent)).toEqual(["Try again", "Ask an agent to fix this"]);
    buttons[0].click();
    expect(retries).toEqual([1]);
    buttons[1].click();
    expect(asks).toHaveLength(1);
    expect(asks[0]).toContain("Imbue Studio showed the user this failure: What this app needs couldn't be loaded.");
    expect(asks[0]).toContain("HTTP 502");

    // An app not published yet has no template to look up, so its pop-over owes no failure.
    root.querySelector<HTMLElement>(".getting-started-popover-close")!.click();
    m.redraw.sync();
    root.querySelector<HTMLElement>('[data-showcase="featured"] [data-app="invoice-app"]')!.click();
    m.redraw.sync();
    expect(root.querySelector(".getting-started-needs-failed")).toBeNull();
  });
});

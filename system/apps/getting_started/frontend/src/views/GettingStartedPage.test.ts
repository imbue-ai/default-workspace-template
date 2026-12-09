// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import type { TemplateCatalogState } from "../models/TemplateCatalog";
import { catalogAppRecord, catalogTemplateRecord } from "../testing/records";
import { GettingStartedPage } from "./GettingStartedPage";

afterEach(() => {
  unmountViews();
});

const LOADED: TemplateCatalogState = {
  kind: "loaded",
  isStale: false,
  catalog: {
    generated_at: "",
    templates: ["inbox", "orchard", "zenbox", "calm-waves", "topic-graph"].map((slug) =>
      catalogTemplateRecord(slug, slug === "inbox" ? { description: "Triage your mail.", author: "kanjun" } : {}),
    ),
    apps: [],
    shelves: [
      { key: "popular", title: "Most popular", slugs: ["zenbox", "inbox", "calm-waves", "orchard"] },
      { key: "inbox", title: "Rethink your inbox", slugs: ["inbox", "orchard"] },
    ],
  },
};

// The same catalog once it lists a published app, named on the shelf beside the templates.
const LOADED_WITH_APPS: TemplateCatalogState = {
  kind: "loaded",
  isStale: false,
  catalog: {
    ...LOADED.catalog,
    apps: [catalogAppRecord("weather-desk", { title: "Weather Desk", description: "Forecasts.", author: "sky" })],
    shelves: [{ key: "popular", title: "Most popular", slugs: ["app:weather-desk", "inbox"] }],
  },
};

function render(catalog: TemplateCatalogState = LOADED): { root: HTMLElement; started: string[] } {
  const started: string[] = [];
  const root = mountView(() => m(GettingStartedPage, { catalog, onStartWithText: (text) => started.push(text) }));
  return { root, started };
}

function type(root: HTMLElement, text: string): HTMLTextAreaElement {
  const input = root.querySelector<HTMLTextAreaElement>("[data-getting-started-composer]")!;
  input.value = text;
  input.dispatchEvent(new InputEvent("input", { bubbles: true }));
  m.redraw.sync();
  return input;
}

function cardsIn(root: HTMLElement, section: string): string[] {
  return Array.from(
    root.querySelectorAll(`[data-showcase="${section}"] :is(.getting-started-card, .getting-started-featured-card)`),
  ).map((card) => card.getAttribute("data-template") ?? card.getAttribute("data-app") ?? "");
}

describe("the Getting Started page", () => {
  it("asks what you will make, and the composer starts a chat with what was typed", () => {
    const { root, started } = render();
    expect(root.querySelector("h1")!.textContent).toBe("What will you make?");
    const send = root.querySelector<HTMLButtonElement>("[data-getting-started-send]")!;
    expect(send.disabled).toBe(true);

    type(root, "   ");
    expect(send.disabled).toBe(true);

    type(root, "  A tracker for my plants  ");
    expect(send.disabled).toBe(false);
    send.click();
    m.redraw.sync();
    expect(started).toEqual(["A tracker for my plants"]);
    expect(root.querySelector<HTMLTextAreaElement>("[data-getting-started-composer]")!.value).toBe("");
  });

  it("sends on Enter and keeps typing on Shift+Enter", () => {
    const { root, started } = render();
    const input = type(root, "First line");
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", shiftKey: true, bubbles: true }));
    expect(started).toEqual([]);
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(started).toEqual(["First line"]);
  });

  it("features the first shelf's first three and lists everything else under More to explore", () => {
    const { root } = render();
    expect(cardsIn(root, "featured")).toEqual(["zenbox", "inbox", "calm-waves"]);
    expect(cardsIn(root, "more")).toEqual(["orchard", "topic-graph"]);
    const inbox = root.querySelector<HTMLElement>('[data-showcase="featured"] [data-template="inbox"]')!;
    expect(inbox.textContent).toContain("Inbox");
    // Featured cards carry no byline, as on the Inspirations page; a framed card under More to explore does.
    expect(inbox.textContent).not.toContain("by kanjun");
    expect(root.querySelector('[data-showcase="more"] [data-template="orchard"]')!.textContent).toContain(
      "by someone",
    );
    expect(inbox.textContent).toContain("Triage your mail.");
    // A featured card wears its category as a tag (never the shelf Featured came from); a framed one wears none.
    expect(inbox.querySelector(".getting-started-tag")!.textContent).toBe("Rethink your inbox");
    expect(root.querySelector('[data-showcase="featured"] [data-template="zenbox"] .getting-started-tag')).toBeNull();
    expect(root.querySelector('[data-showcase="more"] .getting-started-tag')).toBeNull();
  });

  it("a card opens the detail page, whose adopt action starts a chat and whose back control returns", () => {
    const { root, started } = render();
    // The Energy band hangs over the resting page only; the detail page has its own header.
    expect(root.querySelector(".getting-started-energy")).not.toBeNull();
    root.querySelector<HTMLElement>('[data-showcase="featured"] [data-template="inbox"]')!.click();
    m.redraw.sync();
    expect(root.querySelector(".getting-started-energy")).toBeNull();
    expect(root.querySelector('.new-tab-template-detail[data-template="inbox"]')).not.toBeNull();
    expect(root.querySelector("[data-getting-started-composer]")).toBeNull();
    root.querySelector<HTMLElement>(".new-tab-template-adopt")!.click();
    expect(started).toEqual(["/use-template https://github.com/someone/inbox"]);
    root.querySelector<HTMLElement>(".new-tab-template-back")!.click();
    m.redraw.sync();
    expect(root.querySelector(".new-tab-template-detail")).toBeNull();
    expect(root.querySelector("[data-getting-started-composer]")).not.toBeNull();
  });

  it("says when the templates are loading or failed, and omits the showcase with no catalog", () => {
    const loading = render({ kind: "loading" });
    expect(loading.root.querySelector(".getting-started-templates-status")!.textContent).toContain("Loading");
    unmountViews();
    const failed = render({ kind: "failed" });
    expect(failed.root.querySelector(".getting-started-templates-status")!.textContent).toContain("Failed");
    unmountViews();
    const disabled = render({ kind: "disabled" });
    expect(disabled.root.querySelector('[data-section="templates"]')).toBeNull();
    expect(disabled.root.querySelector(".getting-started-templates-status")).toBeNull();
    expect(disabled.root.querySelector("[data-getting-started-composer]")).not.toBeNull();
  });

  it("shows a published app as a card, and its detail page starts the install chat", () => {
    const { root, started } = render(LOADED_WITH_APPS);
    expect(cardsIn(root, "featured")).toEqual(["weather-desk", "inbox"]);
    expect(cardsIn(root, "more")).not.toContain("weather-desk");

    root.querySelector<HTMLElement>('[data-app="weather-desk"]')!.click();
    m.redraw.sync();
    expect(root.querySelector('.new-tab-template-detail[data-app="weather-desk"]')).not.toBeNull();
    root.querySelector<HTMLElement>(".new-tab-app-install")!.click();
    expect(started).toEqual(["/install-app https://github.com/someone/weather-desk"]);
  });
});

// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { showcaseAppRecord } from "../testing/records";
import type { ShowcaseApp } from "./showcaseApps";
import { ShowcaseSection } from "./TemplateShowcase";

afterEach(() => {
  unmountViews();
});

function render(apps: readonly ShowcaseApp[]): { root: HTMLElement; picked: string[] } {
  const picked: string[] = [];
  const root = mountView(() =>
    m(ShowcaseSection, {
      sectionKey: "featured",
      title: "Featured",
      caption: "Hand-picked favorites.",
      apps,
      onPick: (app) => picked.push(app.slug),
      seeMore: { label: "See more", url: "https://imbue.com/inspirations" },
    }),
  );
  return { root, picked };
}

describe("the Featured grid", () => {
  it("draws each app with its demo, title, tags and one-line description, and no maker, in order", () => {
    const { root } = render([
      showcaseAppRecord("relay", {
        title: "Relay",
        author: "Rose",
        summary: "A unified inbox.",
        tags: ["Productivity", "Collaboration"],
      }),
      showcaseAppRecord("zenbox"),
    ]);
    const cards = root.querySelectorAll<HTMLElement>(".getting-started-featured-card");
    expect(Array.from(cards).map((card) => card.getAttribute("data-app"))).toEqual(["relay", "zenbox"]);
    expect(cards[0].querySelector("img")!.getAttribute("src")).toBe(
      "https://onboarding-media.imbueminds.com/showcase/apps/relay/card.png",
    );
    expect(cards[0].querySelector(".getting-started-card-title")!.textContent).toBe("Relay");
    expect(cards[0].textContent).not.toContain("Rose");
    expect(Array.from(cards[0].querySelectorAll(".getting-started-tag")).map((tag) => tag.textContent)).toEqual([
      "Productivity",
      "Collaboration",
    ]);
    expect(cards[0].textContent).toContain("A unified inbox.");
  });

  it("shows the demo's placeholder until it is uploaded", () => {
    const { root } = render([showcaseAppRecord("relay")]);
    root.querySelector("img")!.dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(root.querySelector("[data-media-missing]")!.textContent).toBe("Demo coming soon");
  });

  it("shows the still with a play button, plays the muted looping demo on hover, and stops when the pointer leaves", () => {
    const { root } = render([showcaseAppRecord("relay")]);
    const card = root.querySelector<HTMLElement>('[data-app="relay"]')!;
    expect(card.querySelector(".getting-started-play")).not.toBeNull();
    expect(card.querySelector("video")).toBeNull();

    card.dispatchEvent(new MouseEvent("mouseenter"));
    m.redraw.sync();
    const video = card.querySelector<HTMLVideoElement>("video")!;
    expect(video.getAttribute("src")).toBe("https://onboarding-media.imbueminds.com/showcase/apps/relay/video.mp4");
    expect(video.muted).toBe(true);
    expect(video.loop).toBe(true);
    expect(card.querySelector(".getting-started-play")).toBeNull();

    card.dispatchEvent(new MouseEvent("mouseleave"));
    m.redraw.sync();
    expect(card.querySelector("video")).toBeNull();
    expect(card.querySelector(".getting-started-play")).not.toBeNull();
  });

  it("shows no play button for an app with no demo", () => {
    const { root } = render([showcaseAppRecord("relay", { video: null })]);
    const card = root.querySelector<HTMLElement>('[data-app="relay"]')!;
    expect(card.querySelector(".getting-started-play")).toBeNull();
    card.dispatchEvent(new MouseEvent("mouseenter"));
    m.redraw.sync();
    expect(card.querySelector("video")).toBeNull();
  });

  it("keeps the still when the demo is not uploaded", () => {
    const { root } = render([showcaseAppRecord("relay")]);
    const card = root.querySelector<HTMLElement>('[data-app="relay"]')!;
    card.dispatchEvent(new MouseEvent("mouseenter"));
    m.redraw.sync();
    card.querySelector("video")!.dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(card.querySelector("video")).toBeNull();
    expect(card.querySelector("img")).not.toBeNull();
  });

  it("reports the picked app, and links See more in a new tab", () => {
    const { root, picked } = render([showcaseAppRecord("relay")]);
    root.querySelector<HTMLElement>('[data-app="relay"]')!.click();
    expect(picked).toEqual(["relay"]);
    const link = root.querySelector<HTMLAnchorElement>(".getting-started-see-more")!;
    expect(link.getAttribute("href")).toBe("https://imbue.com/inspirations");
    expect(link.getAttribute("target")).toBe("_blank");
  });
});

describe("the category filters", () => {
  const apps = [
    showcaseAppRecord("a", { tags: ["Fun", "Work"] }),
    showcaseAppRecord("b", { tags: ["Finance"] }),
    showcaseAppRecord("c", { tags: ["Work"] }),
  ];

  function shown(root: HTMLElement): string[] {
    return Array.from(root.querySelectorAll(".getting-started-featured-card")).map(
      (card) => card.getAttribute("data-app") ?? "",
    );
  }

  it("offer Everything with the count, then the eight categories, Everything selected", () => {
    const { root } = render(apps);
    const filters = Array.from(root.querySelectorAll<HTMLElement>(".getting-started-filter"));
    expect(filters.map((filter) => filter.textContent)).toEqual([
      "Everything (3)",
      "Productivity",
      "Fun",
      "Organization",
      "Wellness",
      "Creativity",
      "Finance",
      "Collaboration",
      "Work",
    ]);
    expect(filters[0].getAttribute("aria-pressed")).toBe("true");
    expect(shown(root)).toEqual(["a", "b", "c"]);
  });

  it("narrow the grid to a category, and Everything brings every app back", () => {
    const { root } = render(apps);
    root.querySelector<HTMLElement>('[data-filter="Work"]')!.click();
    m.redraw.sync();
    expect(shown(root)).toEqual(["a", "c"]);
    expect(root.querySelector('[data-filter="Work"]')!.getAttribute("aria-pressed")).toBe("true");
    expect(root.querySelector('[data-filter="everything"]')!.getAttribute("aria-pressed")).toBe("false");
    root.querySelector<HTMLElement>('[data-filter="Wellness"]')!.click();
    m.redraw.sync();
    expect(shown(root)).toEqual([]);
    root.querySelector<HTMLElement>('[data-filter="everything"]')!.click();
    m.redraw.sync();
    expect(shown(root)).toEqual(["a", "b", "c"]);
  });
});

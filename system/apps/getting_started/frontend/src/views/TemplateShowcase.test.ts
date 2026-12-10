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
  it("draws each app with its demo, title, maker and one-line description, in order", () => {
    const { root } = render([
      showcaseAppRecord("relay", { title: "Relay", author: "Rose", summary: "A unified inbox." }),
      showcaseAppRecord("zenbox"),
    ]);
    const cards = root.querySelectorAll<HTMLElement>(".getting-started-featured-card");
    expect(Array.from(cards).map((card) => card.getAttribute("data-app"))).toEqual(["relay", "zenbox"]);
    expect(cards[0].querySelector("img")!.getAttribute("src")).toBe(
      "https://onboarding-media.imbueminds.com/showcase/relay/demo.gif",
    );
    expect(cards[0].querySelector(".getting-started-featured-title")!.textContent).toBe("Relay");
    expect(cards[0].textContent).toContain("by Rose");
    expect(cards[0].textContent).toContain("A unified inbox.");
  });

  it("shows the demo's placeholder until it is uploaded", () => {
    const { root } = render([showcaseAppRecord("relay")]);
    root.querySelector("img")!.dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(root.querySelector("[data-media-missing]")!.textContent).toBe("Demo coming soon");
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

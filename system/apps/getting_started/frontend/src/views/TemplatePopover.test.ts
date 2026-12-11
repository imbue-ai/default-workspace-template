// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { showcaseAppRecord } from "../testing/records";
import type { ShowcaseApp } from "./showcaseApps";
import type { TemplateRequirement } from "./TemplateDetail";
import { ADD_TO_WORKSPACE_LABEL, NOT_PUBLISHED_NOTE, TemplatePopover, popoverSlides } from "./TemplatePopover";

afterEach(() => {
  unmountViews();
});

const MEDIA = "https://onboarding-media.imbueminds.com/showcase/apps/relay";

function render(
  app: ShowcaseApp,
  requirements: readonly TemplateRequirement[] = [],
): { root: HTMLElement; started: string[]; closed: number[] } {
  const started: string[] = [];
  const closed: number[] = [];
  const root = mountView(() =>
    m(TemplatePopover, {
      app,
      requirements,
      onClose: () => closed.push(1),
      onStartWithText: (text) => started.push(text),
    }),
  );
  return { root, started, closed };
}

function mainStill(root: HTMLElement): string | null {
  return root.querySelector(".getting-started-card-frame > .getting-started-media img")?.getAttribute("src") ?? null;
}

describe("the pop-over's slides", () => {
  it("are the demo first, then the screenshots with their captions", () => {
    expect(popoverSlides(showcaseAppRecord("relay")).map((slide) => [slide.kind, slide.still, slide.caption])).toEqual(
      [
        ["video", `${MEDIA}/video-poster.png`, ""],
        ["image", `${MEDIA}/images/1-first.png`, "The first screen."],
        ["image", `${MEDIA}/images/2-second.png`, "The second screen."],
      ],
    );
    expect(popoverSlides(showcaseAppRecord("relay", { video: null }))[0].kind).toBe("image");
  });
});

describe("the app pop-over", () => {
  it("shows the title, its tags, the longer description as the lead, the bullets, and what it needs", () => {
    const { root } = render(
      showcaseAppRecord("relay", {
        title: "Relay",
        author: "Rose",
        summary: "One inbox.",
        description: "One inbox for Gmail and Slack.",
        bullets: ["Rules in plain English", "Drafts in your voice"],
        tags: ["Productivity", "Collaboration"],
      }),
      [{ label: "An AI model", detail: "it reasons over what it reads" }],
    );
    const card = root.querySelector<HTMLElement>(".modal-card")!;
    expect(card.getAttribute("data-app")).toBe("relay");
    expect(card.querySelector("h2")!.textContent).toBe("Relay");
    expect(card.textContent).not.toContain("Rose");
    expect(Array.from(card.querySelectorAll(".getting-started-tag")).map((tag) => tag.textContent)).toEqual([
      "Productivity",
      "Collaboration",
    ]);
    expect(root.querySelector(".getting-started-popover-lead")!.textContent).toBe("One inbox for Gmail and Slack.");
    expect(Array.from(root.querySelectorAll(".getting-started-bullets li")).map((item) => item.textContent)).toEqual([
      "Rules in plain English",
      "Drafts in your voice",
    ]);
    expect(Array.from(root.querySelectorAll(".getting-started-need")).map((need) => need.textContent)).toEqual([
      "An AI model",
    ]);
  });

  it("leads with the demo's still, and the strip switches to a screenshot with its caption", () => {
    const { root } = render(showcaseAppRecord("relay"));
    expect(mainStill(root)).toBe(`${MEDIA}/video-poster.png`);
    expect(root.querySelector(".getting-started-caption")).toBeNull();
    const thumbs = () => Array.from(root.querySelectorAll<HTMLElement>(".getting-started-media-thumb"));
    expect(thumbs()).toHaveLength(3);

    thumbs()[2].click();
    m.redraw.sync();
    expect(mainStill(root)).toBe(`${MEDIA}/images/2-second.png`);
    expect(root.querySelector(".getting-started-caption")!.textContent).toBe("The second screen.");
    expect(thumbs()[2].getAttribute("aria-current")).toBe("true");
  });

  it("leaves a screenshot that fails to load out of the strip", () => {
    const { root } = render(showcaseAppRecord("relay"));
    root
      .querySelector<HTMLImageElement>(`.getting-started-media-thumb img[src="${MEDIA}/images/2-second.png"]`)!
      .dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(root.querySelectorAll(".getting-started-media-thumb")).toHaveLength(2);
  });

  it("plays the demo while the pointer is over the picture panel", () => {
    const { root } = render(showcaseAppRecord("relay"));
    const panel = root.querySelector<HTMLElement>(".getting-started-popover > .getting-started-card-frame")!;
    panel.dispatchEvent(new MouseEvent("mouseenter"));
    m.redraw.sync();
    expect(panel.querySelector("video")!.getAttribute("src")).toBe(`${MEDIA}/video.mp4`);
    panel.dispatchEvent(new MouseEvent("mouseleave"));
    m.redraw.sync();
    expect(panel.querySelector("video")).toBeNull();
  });

  it("Add to my workspace adopts the template, and its chevron's menu only opens the repository", () => {
    const opened: string[] = [];
    const originalOpen = window.open;
    window.open = ((url?: string | URL) => {
      opened.push(String(url));
      return null;
    }) as typeof window.open;
    try {
      const { root, started } = render(showcaseAppRecord("relay"));
      const adopt = root.querySelector<HTMLElement>(".new-tab-template-adopt")!;
      expect(adopt.textContent).toBe(ADD_TO_WORKSPACE_LABEL);
      adopt.click();
      expect(started).toEqual(["/use-template https://github.com/someone/relay"]);

      const toggle = root.querySelector<HTMLElement>(".getting-started-split-toggle")!;
      toggle.click();
      m.redraw.sync();
      expect(toggle.getAttribute("aria-expanded")).toBe("true");
      // Making a new workspace costs one of the person's two, so it is not offered.
      expect(
        Array.from(document.querySelectorAll("[data-menu-row]")).map((row) => row.getAttribute("data-menu-row")),
      ).toEqual(["view-repository"]);
      document.querySelector<HTMLElement>('[data-menu-row="view-repository"]')!.click();
      m.redraw.sync();
      expect(opened).toEqual(["https://github.com/someone/relay"]);
      expect(started).toHaveLength(1);
    } finally {
      window.open = originalOpen;
    }
  });

  it("an app not published yet says so and offers nothing to take on", () => {
    const { root, started } = render(showcaseAppRecord("invoice-app", { repositoryUrl: "" }));
    expect(root.querySelector(".getting-started-coming-soon")!.textContent).toBe(NOT_PUBLISHED_NOTE);
    expect(root.querySelector(".new-tab-template-adopt")).toBeNull();
    expect(root.querySelector(".getting-started-split-toggle")).toBeNull();
    expect(started).toEqual([]);
  });

  it("lists the services an app connects to, and leaves the section out when there are none", () => {
    const { root } = render(showcaseAppRecord("relay", { connectsTo: ["Gmail", "Slack"] }));
    expect(root.querySelector(".getting-started-connects h3")!.textContent).toBe("Connects to");
    expect(Array.from(root.querySelectorAll(".getting-started-connect")).map((chip) => chip.textContent)).toEqual([
      "Gmail",
      "Slack",
    ]);
    unmountViews();
    const none = render(showcaseAppRecord("plain"));
    expect(none.root.querySelector(".getting-started-connects")).toBeNull();
  });

  it("closes from its close button", () => {
    const { root, closed } = render(showcaseAppRecord("relay"));
    root.querySelector<HTMLElement>(".getting-started-popover-close")!.click();
    expect(closed).toHaveLength(1);
  });
});

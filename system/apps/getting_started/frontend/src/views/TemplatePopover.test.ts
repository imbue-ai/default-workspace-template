// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { showcaseAppRecord } from "../testing/records";
import type { ShowcaseApp } from "./showcaseApps";
import type { TemplateRequirement } from "./TemplateDetail";
import { createWorkspaceFromTemplateUrlMessage } from "./TemplateDetail";
import { COMING_SOON_NOTE, TemplatePopover } from "./TemplatePopover";

afterEach(() => {
  unmountViews();
});

const MEDIA = "https://onboarding-media.imbueminds.com/showcase/relay";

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

function mainPicture(root: HTMLElement): string | null {
  return root.querySelector(".getting-started-card-frame > .getting-started-media img")?.getAttribute("src") ?? null;
}

describe("the app pop-over", () => {
  it("shows the title, its tags, the one-line description, the longer one, and what it needs", () => {
    const { root } = render(
      showcaseAppRecord("relay", {
        title: "Relay",
        author: "Rose",
        summary: "One inbox.",
        description: "More about it.",
        tags: ["Productivity", "Collaboration"],
      }),
      [{ label: "An AI model", detail: "it reasons over what it reads" }],
    );
    const card = root.querySelector<HTMLElement>(".modal-card")!;
    expect(card.getAttribute("data-app")).toBe("relay");
    expect(card.querySelector("h2")!.textContent).toBe("Relay");
    expect(card.textContent).not.toContain("by Rose");
    expect(Array.from(card.querySelectorAll(".getting-started-tag")).map((tag) => tag.textContent)).toEqual([
      "Productivity",
      "Collaboration",
    ]);
    expect(root.querySelector(".getting-started-popover-lead")!.textContent).toBe("One inbox.");
    expect(card.textContent).toContain("More about it.");
    expect(Array.from(root.querySelectorAll(".getting-started-need")).map((need) => need.textContent)).toEqual([
      "An AI model",
    ]);
  });

  it("leads with the demo, and the strip switches to a screenshot and leaves out the ones not uploaded", () => {
    const { root } = render(showcaseAppRecord("relay"));
    expect(mainPicture(root)).toBe(`${MEDIA}/demo-poster.jpg`);
    const thumbs = () => Array.from(root.querySelectorAll<HTMLElement>(".getting-started-media-thumb"));
    expect(thumbs()).toHaveLength(4);

    root.querySelector<HTMLImageElement>(`img[src="${MEDIA}/screenshot-3.png"]`)!.dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(thumbs()).toHaveLength(3);

    thumbs()[2].click();
    m.redraw.sync();
    expect(mainPicture(root)).toBe(`${MEDIA}/screenshot-2.png`);
    expect(thumbs()[2].getAttribute("aria-current")).toBe("true");
  });

  it("drops the strip when no screenshot is uploaded", () => {
    const { root } = render(showcaseAppRecord("relay"));
    for (const index of [1, 2, 3]) {
      root
        .querySelector<HTMLImageElement>(`img[src="${MEDIA}/screenshot-${index}.png"]`)!
        .dispatchEvent(new Event("error"));
      m.redraw.sync();
    }
    expect(root.querySelector(".getting-started-media-strip")).toBeNull();
  });

  it("Make it mine adopts the template, and its chevron's menu makes a new workspace or opens the repository", () => {
    const opened: string[] = [];
    const originalOpen = window.open;
    window.open = ((url?: string | URL) => {
      opened.push(String(url));
      return null;
    }) as typeof window.open;
    try {
      const { root, started } = render(showcaseAppRecord("relay"));
      const adopt = root.querySelector<HTMLElement>(".new-tab-template-adopt")!;
      expect(adopt.textContent).toBe("Make it mine");
      adopt.click();
      expect(started).toEqual(["/use-template https://github.com/someone/relay"]);

      const toggle = root.querySelector<HTMLElement>(".getting-started-split-toggle")!;
      expect(toggle.getAttribute("aria-expanded")).toBe("false");
      toggle.click();
      m.redraw.sync();
      expect(toggle.getAttribute("aria-expanded")).toBe("true");
      document.querySelector<HTMLElement>('[data-menu-row="create-workspace"]')!.click();
      m.redraw.sync();
      expect(started[1]).toBe(createWorkspaceFromTemplateUrlMessage("https://github.com/someone/relay"));

      toggle.click();
      m.redraw.sync();
      document.querySelector<HTMLElement>('[data-menu-row="view-repository"]')!.click();
      m.redraw.sync();
      expect(opened).toEqual(["https://github.com/someone/relay"]);
    } finally {
      window.open = originalOpen;
    }
  });

  it("an app not published yet says it is coming and offers nothing to take on", () => {
    const { root, started } = render(showcaseAppRecord("invoice-app", { repositoryUrl: "" }));
    expect(root.querySelector(".getting-started-coming-soon")!.textContent).toBe(COMING_SOON_NOTE);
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

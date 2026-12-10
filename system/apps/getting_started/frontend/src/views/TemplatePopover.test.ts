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
  it("shows the title, maker, one-line description, the longer one, and what it needs", () => {
    const { root } = render(
      showcaseAppRecord("relay", {
        title: "Relay",
        author: "Rose",
        summary: "One inbox.",
        description: "More about it.",
      }),
      [{ label: "An AI model", detail: "it reasons over what it reads" }],
    );
    const card = root.querySelector<HTMLElement>(".modal-card")!;
    expect(card.getAttribute("data-app")).toBe("relay");
    expect(card.querySelector("h2")!.textContent).toBe("Relay");
    expect(card.textContent).toContain("by Rose");
    expect(root.querySelector(".getting-started-popover-lead")!.textContent).toBe("One inbox.");
    expect(card.textContent).toContain("More about it.");
    expect(Array.from(root.querySelectorAll(".getting-started-need")).map((need) => need.textContent)).toEqual([
      "An AI model",
    ]);
  });

  it("leads with the demo, and the strip switches to a screenshot and leaves out the ones not uploaded", () => {
    const { root } = render(showcaseAppRecord("relay"));
    expect(mainPicture(root)).toBe(`${MEDIA}/demo.gif`);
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

  it("a published app's actions adopt its template or make a workspace from it, and link its repository", () => {
    const { root, started } = render(showcaseAppRecord("relay"));
    expect(root.querySelector(".new-tab-template-adopt")!.textContent).toBe("Make it mine");
    root.querySelector<HTMLElement>(".new-tab-template-adopt")!.click();
    root.querySelector<HTMLElement>(".new-tab-template-create-machine")!.click();
    expect(started).toEqual([
      "/use-template https://github.com/someone/relay",
      createWorkspaceFromTemplateUrlMessage("https://github.com/someone/relay"),
    ]);
    expect(root.querySelector('a[href="https://github.com/someone/relay"]')).not.toBeNull();
  });

  it("an app not published yet says it is coming and offers nothing to take on", () => {
    const { root, started } = render(showcaseAppRecord("invoice-app", { repositoryUrl: "" }));
    expect(root.querySelector(".getting-started-coming-soon")!.textContent).toBe(COMING_SOON_NOTE);
    expect(root.querySelector(".new-tab-template-adopt")).toBeNull();
    expect(root.querySelector('a[href^="https://github.com"]')).toBeNull();
    expect(started).toEqual([]);
  });

  it("closes from its close button", () => {
    const { root, closed } = render(showcaseAppRecord("relay"));
    root.querySelector<HTMLElement>(".getting-started-popover-close")!.click();
    expect(closed).toHaveLength(1);
  });
});

// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import type { CatalogListing } from "../models/TemplateCatalog";
import { appListing, templateListing } from "../models/TemplateCatalog";
import { catalogAppRecord, catalogTemplateRecord } from "../testing/records";
import { createMachineFromTemplateMessage, createWorkspaceWithAppMessage } from "./TemplateDetail";
import { TemplatePopover } from "./TemplatePopover";

afterEach(() => {
  unmountViews();
});

function render(listing: CatalogListing): { root: HTMLElement; started: string[]; closed: number[] } {
  const started: string[] = [];
  const closed: number[] = [];
  const root = mountView(() =>
    m(TemplatePopover, { listing, onClose: () => closed.push(1), onStartWithText: (text) => started.push(text) }),
  );
  return { root, started, closed };
}

function text(root: HTMLElement, selector: string): string[] {
  return Array.from(root.querySelectorAll(selector)).map((each) => each.textContent ?? "");
}

describe("the listing pop-over", () => {
  it("shows a template's description, then its write-up as paragraphs, its needs, and its repository", () => {
    const { root } = render(
      templateListing(
        catalogTemplateRecord("digest", {
          description: "A morning digest.",
          what_it_is: "Reads your inbox\nevery morning.\n\nWrites a digest.",
          required_accounts: [{ scope: "slack-api", permission: "slack-read-all" }],
          needs_ai: true,
        }),
      ),
    );
    const card = root.querySelector<HTMLElement>(".modal-card")!;
    expect(card.getAttribute("data-template")).toBe("digest");
    expect(card.querySelector("h2")!.textContent).toBe("Digest");
    expect(text(root, ".getting-started-popover-lead")).toEqual(["A morning digest."]);
    expect(text(root, ".getting-started-popover-text p:not(.getting-started-popover-lead)")).toEqual([
      "Reads your inbox every morning.",
      "Writes a digest.",
    ]);
    expect(text(root, ".getting-started-need")).toEqual(["Connect slack-api", "An AI model"]);
    expect(root.querySelector(".getting-started-need")!.getAttribute("title")).toBe("slack-read-all");
    expect(root.querySelector('a[href="https://github.com/someone/digest"]')).not.toBeNull();
  });

  it("does not repeat the description when it is all the write-up there is, and omits Needs with none", () => {
    const { root } = render(templateListing(catalogTemplateRecord("plain", { description: "Just a thing." })));
    expect(text(root, ".getting-started-popover-text p")).toEqual(["Just a thing."]);
    expect(root.querySelector(".getting-started-need")).toBeNull();
  });

  it("a template's actions adopt it or make a workspace from it", () => {
    const template = catalogTemplateRecord("plain");
    const { root, started } = render(templateListing(template));
    expect(root.querySelector(".new-tab-template-adopt")!.textContent).toBe("Make it mine");
    root.querySelector<HTMLElement>(".new-tab-template-adopt")!.click();
    root.querySelector<HTMLElement>(".new-tab-template-create-machine")!.click();
    expect(started).toEqual([
      "/use-template https://github.com/someone/plain",
      createMachineFromTemplateMessage(template),
    ]);
  });

  it("an app shows its icon and needs, and its actions install it or make a workspace with it", () => {
    const app = catalogAppRecord("weather-desk", {
      title: "Weather Desk",
      required_secrets: ["OPENWEATHER_API_KEY"],
    });
    const { root, started } = render(appListing(app));
    const card = root.querySelector<HTMLElement>(".modal-card")!;
    expect(card.getAttribute("data-app")).toBe("weather-desk");
    expect(card.querySelector("img")!.getAttribute("src")).toBe("https://example.test/app-icons/weather-desk.svg");
    expect(text(root, ".getting-started-need")).toEqual(["OPENWEATHER_API_KEY"]);
    expect(root.querySelector(".new-tab-template-adopt")).toBeNull();
    root.querySelector<HTMLElement>(".new-tab-app-install")!.click();
    root.querySelector<HTMLElement>(".new-tab-app-create-workspace")!.click();
    expect(started).toEqual([
      "/install-app https://github.com/someone/weather-desk",
      createWorkspaceWithAppMessage(app),
    ]);
  });

  it("closes from its close button", () => {
    const { root, closed } = render(templateListing(catalogTemplateRecord("plain")));
    root.querySelector<HTMLElement>(".getting-started-popover-close")!.click();
    expect(closed).toHaveLength(1);
  });
});

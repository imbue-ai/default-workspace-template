// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import type { CatalogListing } from "../models/TemplateCatalog";
import { catalogTemplateRecord } from "../testing/records";
import type { ShowcaseVideo } from "./VideoShowcase";
import { SHOWCASE_VIDEOS, VideoShowcase, stepSlide } from "./VideoShowcase";

afterEach(() => {
  unmountViews();
});

function video(key: string, overrides: Partial<ShowcaseVideo> = {}): ShowcaseVideo {
  return {
    key,
    title: `Title ${key}`,
    person: `Person ${key}`,
    description: `What ${key} does.`,
    videoUrl: "",
    posterUrl: "",
    listingKey: "",
    ...overrides,
  };
}

const INBOX: CatalogListing = { kind: "template", template: catalogTemplateRecord("inbox", { title: "Inbox" }) };

function render(videos: readonly ShowcaseVideo[]): { root: HTMLElement; picked: CatalogListing[] } {
  const picked: CatalogListing[] = [];
  const root = mountView(() =>
    m(VideoShowcase, {
      videos,
      findListing: (key) => (key === "inbox" ? INBOX : null),
      onPick: (listing) => picked.push(listing),
    }),
  );
  return { root, picked };
}

function shown(root: HTMLElement): string | null {
  return root.querySelector("[data-video]")!.getAttribute("data-video");
}

describe("stepSlide", () => {
  it("steps and wraps at both ends", () => {
    expect(stepSlide(0, 1, 3)).toBe(1);
    expect(stepSlide(2, 1, 3)).toBe(0);
    expect(stepSlide(0, -1, 3)).toBe(2);
    expect(stepSlide(0, 1, 0)).toBe(0);
  });
});

describe("the video carousel", () => {
  it("shows one slide with its count, title, person and description, and the arrows and dots move between them", () => {
    const { root } = render([video("a"), video("b"), video("c")]);
    expect(shown(root)).toBe("a");
    expect(root.textContent).toContain("1 of 3");
    expect(root.textContent).toContain("Title a");
    expect(root.textContent).toContain("Person a");
    expect(root.textContent).toContain("What a does.");

    root.querySelector<HTMLElement>('[data-video-step="previous"]')!.click();
    m.redraw.sync();
    expect(shown(root)).toBe("c");
    root.querySelector<HTMLElement>('[data-video-step="next"]')!.click();
    m.redraw.sync();
    expect(shown(root)).toBe("a");

    const dots = root.querySelectorAll<HTMLElement>(".getting-started-video-dot");
    expect(dots).toHaveLength(3);
    dots[1].click();
    m.redraw.sync();
    expect(shown(root)).toBe("b");
    expect(root.querySelectorAll(".getting-started-video-dot")[1].getAttribute("aria-current")).toBe("true");
  });

  it("shows the placeholder until a slide has a video, then the video with its poster", () => {
    const { root } = render([
      video("a"),
      video("b", { videoUrl: "https://example.test/b.mp4", posterUrl: "https://example.test/b.jpg" }),
    ]);
    expect(root.querySelector("[data-video-placeholder]")!.textContent).toContain("Video coming soon");
    expect(root.querySelector("video")).toBeNull();
    root.querySelector<HTMLElement>('[data-video-step="next"]')!.click();
    m.redraw.sync();
    const player = root.querySelector<HTMLVideoElement>("video")!;
    expect(player.getAttribute("src")).toBe("https://example.test/b.mp4");
    expect(player.getAttribute("poster")).toBe("https://example.test/b.jpg");
    expect(root.querySelector("[data-video-placeholder]")).toBeNull();
  });

  it("offers a button only for a listing the catalog carries, and it opens that listing", () => {
    const { root, picked } = render([video("a", { listingKey: "inbox" }), video("b", { listingKey: "not-listed" })]);
    const cta = root.querySelector<HTMLElement>(".getting-started-video-cta")!;
    expect(cta.textContent).toBe("See Inbox");
    cta.click();
    expect(picked).toEqual([INBOX]);
    root.querySelector<HTMLElement>('[data-video-step="next"]')!.click();
    m.redraw.sync();
    expect(root.querySelector(".getting-started-video-cta")).toBeNull();
  });

  it("ships three slides, all placeholders until the videos are hosted", () => {
    expect(SHOWCASE_VIDEOS).toHaveLength(3);
    expect(SHOWCASE_VIDEOS.every((each) => each.videoUrl === "")).toBe(true);
  });
});

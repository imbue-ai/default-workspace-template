// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { showcaseAppRecord, showcaseReelRecord } from "../testing/records";
import type { ShowcaseApp, ShowcaseReel } from "./showcaseApps";
import { AUTO_ADVANCE_MS, VideoShowcase, reelApp, stepSlide } from "./VideoShowcase";

afterEach(() => {
  unmountViews();
  vi.useRealTimers();
});

function reel(slug: string, appSlug = slug): ShowcaseReel {
  return showcaseReelRecord(slug, { appSlug });
}

const APPS: readonly ShowcaseApp[] = [showcaseAppRecord("a"), showcaseAppRecord("b"), showcaseAppRecord("c")];

function render(
  reels: readonly ShowcaseReel[],
  apps: readonly ShowcaseApp[] = APPS,
): { root: HTMLElement; added: string[] } {
  const added: string[] = [];
  const root = mountView(() => m(VideoShowcase, { reels, apps, onAdd: (app) => added.push(app.slug) }));
  return { root, added };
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

describe("the reel carousel", () => {
  it("finds the Featured app a reel opens, and none for a reel that names none or an app not shown", () => {
    expect(reelApp(reel("a"), APPS)?.slug).toBe("a");
    expect(reelApp(reel("x", ""), APPS)).toBeNull();
    expect(reelApp(reel("x", "missing"), APPS)).toBeNull();
  });

  it("shows one reel with its title, maker and description and no slide count, and moves by arrows and dots", () => {
    const { root } = render([reel("a"), reel("b"), reel("c")]);
    expect(shown(root)).toBe("a");
    expect(root.textContent).toContain("Reel a");
    expect(root.textContent).not.toContain("someone");
    expect(Array.from(root.querySelectorAll(".getting-started-tag")).map((tag) => tag.textContent)).toEqual([
      "Productivity",
    ]);
    expect(root.textContent).toContain("What a's maker does.");
    expect(root.textContent).not.toMatch(/\d of \d/i);

    root.querySelector<HTMLElement>('[data-video-step="previous"]')!.click();
    m.redraw.sync();
    expect(shown(root)).toBe("c");
    const dots = root.querySelectorAll<HTMLElement>(".getting-started-video-dot");
    expect(dots).toHaveLength(3);
    dots[1].click();
    m.redraw.sync();
    expect(shown(root)).toBe("b");
  });

  it("plays the reel from the bucket with its still, and shows the placeholder until it is uploaded", () => {
    const { root } = render([reel("a")]);
    const player = root.querySelector<HTMLVideoElement>("video")!;
    expect(player.getAttribute("src")).toBe("https://onboarding-media.imbueminds.com/showcase/reels/a/reel.mp4");
    expect(player.getAttribute("poster")).toBe("https://onboarding-media.imbueminds.com/showcase/reels/a/poster.jpg");
    player.dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(root.querySelector("video")).toBeNull();
    expect(root.querySelector("[data-video-placeholder]")!.textContent).toContain("Video coming soon");
  });

  it("leaves out the arrows and dots with one reel, and draws nothing with none", () => {
    const { root } = render([reel("a")]);
    expect(root.querySelector("[data-video-step]")).toBeNull();
    expect(root.querySelector(".getting-started-video-dot")).toBeNull();
    unmountViews();
    const empty = render([]);
    expect(empty.root.querySelector("[data-videos]")).toBeNull();
  });

  it("a sideways swipe moves between slides, and a short one does not", () => {
    const { root } = render([reel("a"), reel("b")]);
    const panel = root.querySelector<HTMLElement>("[data-video]")!;
    const swipe = (fromX: number, toX: number): void => {
      panel.dispatchEvent(new TouchEvent("touchstart", { touches: [{ clientX: fromX } as Touch] }));
      panel.dispatchEvent(new TouchEvent("touchend", { changedTouches: [{ clientX: toX } as Touch] }));
      m.redraw.sync();
    };
    swipe(300, 100);
    expect(shown(root)).toBe("b");
    swipe(100, 300);
    expect(shown(root)).toBe("a");
    swipe(200, 180);
    expect(shown(root)).toBe("a");
  });

  it("stacks and centres the reel in a narrow window, where the arrows give way to the dots", () => {
    const { root } = render([reel("a"), reel("b")]);
    const panel = root.querySelector<HTMLElement>("[data-video]")!;
    expect(panel.className).toContain("max-md:flex-col");
    expect(panel.className).toContain("items-center");
    expect(panel.className).not.toContain("max-md:items-start");
    for (const arrow of root.querySelectorAll("[data-video-step]")) expect(arrow.className).toContain("max-md:hidden");
  });

  it("leaves the button out for a reel with no Featured app, and shows the reel's own tags", () => {
    const { root } = render([{ ...reel("x", ""), tags: ["Fun", "Creativity"] }]);
    expect(root.querySelector(".getting-started-video-cta")).toBeNull();
    expect(Array.from(root.querySelectorAll(".getting-started-tag")).map((tag) => tag.textContent)).toEqual([
      "Fun",
      "Creativity",
    ]);
  });

  it("its button says Add to my workspace, as the Featured pop-over's does, and adds the slide's app", () => {
    const { root, added } = render([reel("a")]);
    const cta = root.querySelector<HTMLElement>(".getting-started-video-cta")!;
    expect(cta.textContent).toBe("Add to my workspace");
    cta.click();
    expect(added).toEqual(["a"]);
  });

  it("leaves the button out for an app not published yet", () => {
    const { root } = render([reel("a")], [showcaseAppRecord("a", { repositoryUrl: "" })]);
    expect(root.querySelector(".getting-started-video-cta")).toBeNull();
  });
});

describe("autoplay and moving on", () => {
  it("plays each reel by itself, muted, and moves to the next when it ends, wrapping round", () => {
    const { root } = render([reel("a"), reel("b")]);
    const video = root.querySelector<HTMLVideoElement>("video")!;
    expect(video.autoplay).toBe(true);
    expect(video.muted).toBe(true);
    expect(video.loop).toBe(false);
    video.dispatchEvent(new Event("ended"));
    m.redraw.sync();
    expect(shown(root)).toBe("b");
    root.querySelector("video")!.dispatchEvent(new Event("ended"));
    m.redraw.sync();
    expect(shown(root)).toBe("a");
  });

  it("does not move on by time while a reel is there to play", () => {
    vi.useFakeTimers();
    const { root } = render([reel("a"), reel("b")]);
    vi.advanceTimersByTime(AUTO_ADVANCE_MS * 3);
    m.redraw.sync();
    expect(shown(root)).toBe("a");
  });

  it("keeps the sound on for the next reel once the person turns it on", () => {
    const { root } = render([reel("a"), reel("b")]);
    const video = root.querySelector<HTMLVideoElement>("video")!;
    video.muted = false;
    video.dispatchEvent(new Event("volumechange"));
    video.dispatchEvent(new Event("ended"));
    m.redraw.sync();
    expect(shown(root)).toBe("b");
    expect(root.querySelector<HTMLVideoElement>("video")!.muted).toBe(false);
  });

  it("moves past a reel that is not uploaded after a few seconds, unless the pointer is over the carousel", () => {
    vi.useFakeTimers();
    const { root } = render([reel("a"), reel("b")]);
    root.querySelector("video")!.dispatchEvent(new Event("error"));
    m.redraw.sync();
    const carousel = root.querySelector<HTMLElement>("[data-videos]")!;
    carousel.dispatchEvent(new MouseEvent("mouseenter"));
    vi.advanceTimersByTime(AUTO_ADVANCE_MS * 2);
    m.redraw.sync();
    expect(shown(root)).toBe("a");
    carousel.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(AUTO_ADVANCE_MS);
    m.redraw.sync();
    expect(shown(root)).toBe("b");
  });

  it("never moves on with one reel", () => {
    const { root } = render([reel("a")]);
    root.querySelector("video")!.dispatchEvent(new Event("ended"));
    m.redraw.sync();
    expect(shown(root)).toBe("a");
  });
});

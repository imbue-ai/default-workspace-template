// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { showcaseAppRecord } from "../testing/records";
import type { ShowcaseApp } from "./showcaseApps";
import { SHOWCASE_APPS } from "./showcaseApps";
import { VideoShowcase, appsWithReels, stepSlide } from "./VideoShowcase";

afterEach(() => {
  unmountViews();
});

function withReel(slug: string): ShowcaseApp {
  return showcaseAppRecord(slug, { reel: { title: `Reel ${slug}`, description: `What ${slug}'s maker does.` } });
}

function render(apps: readonly ShowcaseApp[]): { root: HTMLElement; picked: string[] } {
  const picked: string[] = [];
  const root = mountView(() => m(VideoShowcase, { apps, onPick: (app) => picked.push(app.slug) }));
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

describe("the reel carousel", () => {
  it("lists only the apps with a reel; Talk to Write's is the one known so far", () => {
    expect(appsWithReels([withReel("a"), showcaseAppRecord("b"), withReel("c")]).map((app) => app.slug)).toEqual([
      "a",
      "c",
    ]);
    expect(appsWithReels(SHOWCASE_APPS).map((app) => app.slug)).toEqual(["talk-to-write"]);
  });

  it("shows one reel with its title, maker and description and no slide count, and moves by arrows and dots", () => {
    const { root } = render([withReel("a"), showcaseAppRecord("plain"), withReel("b"), withReel("c")]);
    expect(shown(root)).toBe("a");
    expect(root.textContent).toContain("Reel a");
    expect(root.textContent).toContain("someone");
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
    const { root } = render([withReel("a")]);
    const player = root.querySelector<HTMLVideoElement>("video")!;
    expect(player.getAttribute("src")).toBe("https://onboarding-media.imbueminds.com/showcase/a/reel.mp4");
    expect(player.getAttribute("poster")).toBe("https://onboarding-media.imbueminds.com/showcase/a/reel-poster.jpg");
    player.dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(root.querySelector("video")).toBeNull();
    expect(root.querySelector("[data-video-placeholder]")!.textContent).toContain("Video coming soon");
  });

  it("leaves out the arrows and dots with one reel, and draws nothing with none", () => {
    const { root } = render([withReel("a")]);
    expect(root.querySelector("[data-video-step]")).toBeNull();
    expect(root.querySelector(".getting-started-video-dot")).toBeNull();
    unmountViews();
    const empty = render([showcaseAppRecord("plain")]);
    expect(empty.root.querySelector("[data-videos]")).toBeNull();
  });

  it("a sideways swipe moves between slides, and a short one does not", () => {
    const { root } = render([withReel("a"), withReel("b")]);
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
    const { root } = render([withReel("a"), withReel("b")]);
    const panel = root.querySelector<HTMLElement>("[data-video]")!;
    expect(panel.className).toContain("max-md:flex-col");
    expect(panel.className).toContain("items-center");
    expect(panel.className).not.toContain("max-md:items-start");
    for (const arrow of root.querySelectorAll("[data-video-step]")) expect(arrow.className).toContain("max-md:hidden");
  });

  it("its button opens the app's details", () => {
    const { root, picked } = render([withReel("a")]);
    const cta = root.querySelector<HTMLElement>(".getting-started-video-cta")!;
    expect(cta.textContent).toBe("See A");
    cta.click();
    expect(picked).toEqual(["a"]);
  });
});

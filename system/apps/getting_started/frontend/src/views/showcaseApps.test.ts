import { describe, expect, it } from "vitest";
import { showcaseAppRecord } from "../testing/records";
import {
  SCREENSHOT_SLOTS,
  SHOWCASE_APPS,
  demoUrl,
  isPublished,
  reelPosterUrl,
  reelUrl,
  screenshotUrls,
} from "./showcaseApps";

describe("the Showcase apps", () => {
  it("are the fourteen apps the showcase presents, each slug once, each credited and described", () => {
    expect(SHOWCASE_APPS).toHaveLength(14);
    expect(new Set(SHOWCASE_APPS.map((app) => app.slug)).size).toBe(14);
    for (const app of SHOWCASE_APPS) {
      expect(app.slug).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
      expect(app.author).not.toBe("");
      expect(app.summary).not.toBe("");
    }
  });

  it("publish from a GitHub repository, or are marked as not published yet", () => {
    const unpublished = SHOWCASE_APPS.filter((app) => !isPublished(app)).map((app) => app.slug);
    expect(unpublished).toEqual(["todo", "crm", "invoice-app"]);
    for (const app of SHOWCASE_APPS.filter(isPublished)) {
      expect(app.repositoryUrl).toMatch(/^https:\/\/github\.com\/[^/]+\/[^/]+$/);
    }
  });
});

describe("where an app's media lives", () => {
  it("is a folder per app in the onboarding media bucket, with fixed file names", () => {
    const app = showcaseAppRecord("relay");
    const folder = "https://onboarding-media.imbueminds.com/showcase/relay";
    expect(demoUrl(app)).toBe(`${folder}/demo.gif`);
    expect(screenshotUrls(app)).toEqual([
      `${folder}/screenshot-1.png`,
      `${folder}/screenshot-2.png`,
      `${folder}/screenshot-3.png`,
    ]);
    expect(screenshotUrls(app)).toHaveLength(SCREENSHOT_SLOTS);
    expect(reelUrl(app)).toBe(`${folder}/reel.mp4`);
    expect(reelPosterUrl(app)).toBe(`${folder}/reel-poster.jpg`);
  });
});

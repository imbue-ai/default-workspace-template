import { describe, expect, it } from "vitest";
import { showcaseAppRecord } from "../testing/records";
import {
  SHOWCASE_APPS,
  SHOWCASE_MEDIA_BASE,
  SHOWCASE_REELS,
  SHOWCASE_TAGS,
  SUMMARY_MAX_LENGTH,
  appsWithTag,
  isPublished,
  mediaUrl,
  reelTags,
} from "./showcaseApps";

describe("the Showcase apps", () => {
  it("are the fourteen apps of Nick's package then Margin, Reel Maker and Dither, each slug once, credited, described and tagged", () => {
    expect(SHOWCASE_APPS.map((app) => app.slug)).toEqual([
      "laurens-todos",
      "studio-town",
      "apartment-hunt",
      "todoom",
      "talk-to-write",
      "zenbox",
      "people-crm",
      "alive-maps",
      "personal-crm",
      "contract-tracker",
      "whats-next",
      "relay",
      "magic-deckbuilder",
      "orchard",
      "margin",
      "reel-maker",
      "dither",
    ]);
    for (const app of SHOWCASE_APPS) {
      expect(app.author).not.toBe("");
      expect(app.summary).not.toBe("");
      expect(app.summary.length).toBeLessThanOrEqual(SUMMARY_MAX_LENGTH);
      expect(app.description).not.toBe("");
      expect(app.bullets.length).toBeGreaterThanOrEqual(2);
      expect(app.tags.length).toBeGreaterThan(0);
      expect(new Set(app.tags).size).toBe(app.tags.length);
      expect(new Set(app.connectsTo).size).toBe(app.connectsTo.length);
    }
  });

  it("are all published from a GitHub repository", () => {
    for (const app of SHOWCASE_APPS) {
      expect(isPublished(app)).toBe(true);
      expect(app.repositoryUrl).toMatch(/^https:\/\/github\.com\/[^/]+\/[^/]+$/);
    }
  });

  it("name their media by the package's paths: a card still, a demo with its still, and captioned screenshots", () => {
    for (const app of SHOWCASE_APPS) {
      expect(app.cardImage).toMatch(/^apps\/\d\d-[a-z0-9-]+\/card\.png$/);
      expect(app.video?.file).toMatch(/^apps\/\d\d-[a-z0-9-]+\/video\.mp4$/);
      expect(app.video?.poster).toMatch(/^apps\/\d\d-[a-z0-9-]+\/video-poster\.png$/);
      expect(app.images.length).toBeGreaterThan(0);
      for (const image of app.images) {
        expect(image.file).toMatch(/^apps\/\d\d-[a-z0-9-]+\/images\/[^/]+\.png$/);
        expect(image.caption).not.toBe("");
      }
    }
  });
});

describe("the Showcase reels", () => {
  it("are Kanjun's, Lauren's, Ming's and Bowei's, each opening a Featured app", () => {
    expect(SHOWCASE_REELS.map((reel) => [reel.person, reel.appSlug])).toEqual([
      ["Kanjun", "talk-to-write"],
      ["Lauren", "todoom"],
      ["Ming", "studio-town"],
      ["Bowei", "magic-deckbuilder"],
    ]);
    const slugs = new Set(SHOWCASE_APPS.map((app) => app.slug));
    for (const reel of SHOWCASE_REELS) {
      expect(slugs.has(reel.appSlug)).toBe(true);
      expect(reel.video).toMatch(/^reels\/\d\d-[a-z0-9-]+\/reel\.mp4$/);
      expect(reel.poster).toMatch(/^reels\/\d\d-[a-z0-9-]+\/poster\.jpg$/);
      expect(reel.buttonLabel).toMatch(/^See /);
      expect(reelTags(reel, SHOWCASE_APPS).length).toBeGreaterThan(0);
    }
  });
});

describe("where the media live", () => {
  it("is under the bucket's showcase folder unless a build points elsewhere", () => {
    expect(SHOWCASE_MEDIA_BASE).toBe("https://onboarding-media.imbueminds.com/showcase");
    expect(mediaUrl("apps/12-relay/card.png")).toBe(
      "https://onboarding-media.imbueminds.com/showcase/apps/12-relay/card.png",
    );
  });
});

describe("the Showcase categories", () => {
  it("are the eight the filter row offers after Everything, each holding at least one app", () => {
    expect(SHOWCASE_TAGS).toEqual([
      "Productivity",
      "Fun",
      "Organization",
      "Wellness",
      "Creativity",
      "Finance",
      "Collaboration",
      "Work",
    ]);
    for (const tag of SHOWCASE_TAGS) expect(appsWithTag(SHOWCASE_APPS, tag).length).toBeGreaterThan(0);
  });

  it("narrow to the apps with a tag, keeping their order, and Everything keeps them all", () => {
    const apps = [
      showcaseAppRecord("a", { tags: ["Fun", "Work"] }),
      showcaseAppRecord("b", { tags: ["Finance"] }),
      showcaseAppRecord("c", { tags: ["Work"] }),
    ];
    expect(appsWithTag(apps, "Work").map((app) => app.slug)).toEqual(["a", "c"]);
    expect(appsWithTag(apps, "Wellness")).toEqual([]);
    expect(appsWithTag(apps, null).map((app) => app.slug)).toEqual(["a", "b", "c"]);
  });
});

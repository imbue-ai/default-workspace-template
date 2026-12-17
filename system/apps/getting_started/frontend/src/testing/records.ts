/**
 * Record factories for the Getting Started tests: a published template and a published app as the
 * catalog lists them. Each takes overrides so a test spells only what it is about.
 */

import type { CatalogApp, CatalogTemplate } from "../models/TemplateCatalog";
import type { ShowcaseApp, ShowcaseReel } from "../views/showcaseApps";

function capitalized(name: string): string {
  return name.charAt(0).toUpperCase() + name.slice(1);
}

/** A template titled after its slug, published by "someone" from a repository named after it, with a drawing and no requirements. */
export function catalogTemplateRecord(slug: string, overrides: Partial<CatalogTemplate> = {}): CatalogTemplate {
  return {
    slug,
    title: capitalized(slug),
    description: `What ${slug} does.`,
    what_it_is: "",
    author: "someone",
    repository_url: `https://github.com/someone/${slug}`,
    thumbnail_url: `https://example.test/${slug}.svg`,
    version: "v1",
    updated_at: "",
    required_accounts: [],
    required_secrets: [],
    needs_ai: false,
    apt_packages: [],
    choices: [],
    ...overrides,
  };
}

/** An app titled after its name, published by "someone" from a repository named after it, with an icon and no requirements. */
export function catalogAppRecord(name: string, overrides: Partial<CatalogApp> = {}): CatalogApp {
  return {
    name,
    title: capitalized(name),
    description: `What ${name} does.`,
    author: "someone",
    repository_url: `https://github.com/someone/${name}`,
    icon_url: `https://example.test/app-icons/${name}.svg`,
    version: "1.0.0",
    required_accounts: [],
    required_secrets: [],
    needs_ai: false,
    apt_packages: [],
    ...overrides,
  };
}

/** A Showcase entry published as a template, titled after its slug, by "someone", with a one-line summary. */
export function showcaseAppRecord(slug: string, overrides: Partial<ShowcaseApp> = {}): ShowcaseApp {
  return {
    slug,
    title: capitalized(slug),
    author: "someone",
    repositoryUrl: `https://github.com/someone/${slug}`,
    kind: "template",
    summary: `What ${slug} does.`,
    description: "",
    bullets: [],
    tags: ["Productivity"],
    connectsTo: [],
    cardImage: `apps/${slug}/card.png`,
    video: { file: `apps/${slug}/video.mp4`, poster: `apps/${slug}/video-poster.png` },
    images: [
      { file: `apps/${slug}/images/1-first.png`, caption: "The first screen." },
      { file: `apps/${slug}/images/2-second.png`, caption: "The second screen." },
    ],
    ...overrides,
  };
}

/** A reel about ``slug``'s app, opening it, with its media in the package's reel folder. */
export function showcaseReelRecord(slug: string, overrides: Partial<ShowcaseReel> = {}): ShowcaseReel {
  return {
    slug,
    title: `Reel ${slug}`,
    person: "someone",
    description: `What ${slug}'s maker does.`,
    appSlug: slug,
    buttonLabel: `See ${capitalized(slug)}`,
    video: `reels/${slug}/reel.mp4`,
    poster: `reels/${slug}/poster.jpg`,
    ...overrides,
  };
}

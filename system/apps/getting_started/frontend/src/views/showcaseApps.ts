/**
 * The apps Showcase presents, and where each one's media lives.
 *
 * Every app gets a folder of its own in the onboarding media bucket (R2), named by its slug, holding files with
 * fixed names, so a file appears on the page the moment it is uploaded and a placeholder stands in until then:
 *
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/demo.gif          the primary visual: a looping 16:9
 *                                                                             product demo, no sound
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/screenshot-1.png  two or three product screenshots
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/screenshot-2.png  (a missing one is simply left out)
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/screenshot-3.png
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/reel.mp4          a vertical reel of the creator
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/reel-poster.jpg   talking about the app, and its still
 *
 * The reels are listed on their own in ``SHOWCASE_REELS`` (the "See it in use" carousel shows exactly those), each
 * in its own folder, which is its app's when the app is in Featured. An app with no ``repositoryUrl`` is not published yet: its card shows, and its pop-over says it is
 * coming instead of offering to take it on. The page's server admits images and video from the media origin
 * (``SHOWCASE_MEDIA_ORIGIN`` in ``pages.py``).
 */

export const SHOWCASE_MEDIA_BASE = "https://onboarding-media.imbueminds.com/showcase";

/** The one-line description of an app not published yet, until it has its own. */
export const COMING_SOON_SUMMARY = "Coming soon.";

/** How many screenshots an app may have; the page tries each name in turn and leaves out the ones not uploaded. */
export const SCREENSHOT_SLOTS = 3;

export interface ShowcaseReel {
  /** The reel's folder in the media bucket (its app's slug when it has one in Featured), and its identity. */
  slug: string;
  /** The slide's title, about what the person does with the app. */
  title: string;
  /** Who is in it. */
  person: string;
  /** Two or three lines about what they do with it. */
  description: string;
  /** The Featured app whose details the slide's button opens; "" for none, which leaves the button out. */
  appSlug: string;
}

export interface ShowcaseApp {
  /** The app's folder in the media bucket, and its identity on the page. */
  slug: string;
  title: string;
  /** Who made it, as the page credits them. */
  author: string;
  /** The template repository it is published from; "" while it is not published yet. */
  repositoryUrl: string;
  /** The one-line description: the card's text and the pop-over's lead. */
  summary: string;
  /** Optional two or three lines more, for the pop-over; "" for none. */
  description: string;
}

/** The apps Showcase presents, in the order it shows them. */
export const SHOWCASE_APPS: readonly ShowcaseApp[] = [
  {
    slug: "todo",
    title: "To do",
    author: "Lauren",
    repositoryUrl: "",
    summary: COMING_SOON_SUMMARY,
    description: "",
  },
  {
    slug: "crm",
    title: "CRM",
    author: "Lauren",
    repositoryUrl: "",
    summary: COMING_SOON_SUMMARY,
    description: "",
  },
  {
    slug: "todoom",
    title: "TODOOM",
    author: "Lauren",
    repositoryUrl: "https://github.com/lauren-dash/todoom",
    summary: "All your doom in one place.",
    description: "",
  },
  {
    slug: "studio-town",
    title: "Studio Town",
    author: "mangonomnom",
    repositoryUrl: "https://github.com/mangonomnom/studio-town",
    summary:
      "Your apps as a hand-drawn floating island town, with a little avatar of you that answers in speech bubbles " +
      "and keeps a memory book.",
    description: "",
  },
  {
    slug: "apartment-hunt",
    title: "Apartment Hunt",
    author: "Gabriel",
    repositoryUrl: "https://github.com/gnguralnick/apartment-hunt",
    summary: "Aggregate, filter, score, and map SF rental listings from many landlord sites.",
    description: "",
  },
  {
    slug: "talk-to-write",
    title: "Talk to Write",
    author: "Kanjun",
    repositoryUrl: "https://github.com/kanjun/talk-to-write",
    summary: "Think through your writing, speak your ideas, and review edits in your own voice.",
    description: "",
  },
  {
    slug: "zenbox",
    title: "Zenbox",
    author: "pseay",
    repositoryUrl: "https://github.com/imbue-ai/zenbox-mind-template",
    summary:
      "A 3D zen-garden web view of your unread Slack messages, where each unread message is a potted plant that " +
      "wilts with age.",
    description: "",
  },
  {
    slug: "people-crm",
    title: "People CRM",
    author: "Matt",
    repositoryUrl: "https://github.com/matthewboulos/people-crm",
    summary:
      "A personal relationship view across your meetings and email, kept fresh by a daily sync of Google " +
      "Calendar, Gmail and Contacts.",
    description: "",
  },
  {
    slug: "alive-maps",
    title: "Alive Maps",
    author: "Maja",
    repositoryUrl: "https://github.com/majawilbrink/alive-maps",
    summary: "Walking routes that favor greenery, views, and street life within your extra-time budget.",
    description: "",
  },
  {
    slug: "personal-crm",
    title: "Personal CRM",
    author: "Kanjun",
    repositoryUrl: "https://github.com/kanjun/personal-crm",
    summary:
      "Everyone you've interacted with, pulled from your email, calendar, contacts and messages into one " +
      "searchable people list with full history.",
    description: "",
  },
  {
    slug: "contract-tracker",
    title: "Contract Tracker",
    author: "Nick",
    repositoryUrl: "https://github.com/nicholasgjokaj-star/contract-tracker",
    summary:
      "Upload contracts, let Claude extract the key terms, then organize, search and tag them, with optional " +
      "Dropbox and Notion sync.",
    description: "",
  },
  {
    slug: "whats-next",
    title: "What's Next",
    author: "Jean",
    repositoryUrl: "https://github.com/jean-imbue/whats-next",
    summary:
      "Reads your Slack, meeting notes, Notion, Google Docs and calendar and tells you the one thing to do next, " +
      "with a short todo list you check off.",
    description: "",
  },
  {
    slug: "relay",
    title: "Relay",
    author: "Rose",
    repositoryUrl: "https://github.com/roseshannon/relay",
    summary:
      "Keyboard-first unified inbox for Gmail and Slack, with plain-English sorting rules and AI-drafted replies " +
      "in your own voice.",
    description: "",
  },
  {
    slug: "invoice-app",
    title: "Invoice app",
    author: "Rose",
    repositoryUrl: "",
    summary: COMING_SOON_SUMMARY,
    description: "",
  },
];

/** The reels "See it in use" shows, in order. Text not written yet is a placeholder. */
export const SHOWCASE_REELS: readonly ShowcaseReel[] = [
  {
    slug: "talk-to-write",
    title: "Writing an essay by talking it through",
    person: "Kanjun",
    description:
      "Kanjun spends 20 minutes a day walking around outside, talking through her ideas. Studio turns what she " +
      "says into a draft, then lets her write and edit it by voice.",
    appSlug: "talk-to-write",
  },
  {
    slug: "todoom",
    title: "All her doom in one place",
    person: "Lauren",
    description: "Lauren shows how TODOOM keeps everything she has to do in one place.",
    appSlug: "todoom",
  },
  {
    slug: "bowei-cards",
    title: "Bowei's cards",
    person: "Bowei",
    description: "Bowei shows the card app he built in Studio.",
    appSlug: "",
  },
];

/** Where one of an app's media files lives in the bucket. */
export function showcaseMediaUrl(slug: string, file: string): string {
  return `${SHOWCASE_MEDIA_BASE}/${slug}/${file}`;
}

export function demoUrl(app: ShowcaseApp): string {
  return showcaseMediaUrl(app.slug, "demo.gif");
}

/** Every screenshot name the app may have, in order; the page leaves out the ones not uploaded. */
export function screenshotUrls(app: ShowcaseApp): string[] {
  return Array.from({ length: SCREENSHOT_SLOTS }, (_, index) =>
    showcaseMediaUrl(app.slug, `screenshot-${index + 1}.png`),
  );
}

export function reelUrl(reel: ShowcaseReel): string {
  return showcaseMediaUrl(reel.slug, "reel.mp4");
}

export function reelPosterUrl(reel: ShowcaseReel): string {
  return showcaseMediaUrl(reel.slug, "reel-poster.jpg");
}

export function isPublished(app: ShowcaseApp): boolean {
  return app.repositoryUrl !== "";
}

/**
 * The apps Showcase presents, and where each one's media lives.
 *
 * Every app gets a folder of its own in the onboarding media bucket (R2), named by its slug, holding files with
 * fixed names, so a file appears on the page the moment it is uploaded and a placeholder stands in until then:
 *
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/demo-poster.jpg   the primary visual: a still of the
 *   https://onboarding-media.imbueminds.com/showcase/<slug>/demo.mp4          16:9 product demo, shown with a play
 *                                                                             button, and the demo itself (H.264,
 *                                                                             no sound), which plays on hover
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

/** The longest a one-line description may be. */
export const SUMMARY_MAX_LENGTH = 80;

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
  /** The slide's category tags when it names no Featured app; a slide with one shows that app's tags instead. */
  tags?: readonly ShowcaseTag[];
}

/** The categories Showcase sorts its apps by, in the order the filter row shows them after "Everything". */
export const SHOWCASE_TAGS = [
  "Productivity",
  "Fun",
  "Organization",
  "Wellness",
  "Creativity",
  "Finance",
  "Collaboration",
  "Work",
] as const;

export type ShowcaseTag = (typeof SHOWCASE_TAGS)[number];

export interface ShowcaseApp {
  /** The app's folder in the media bucket, and its identity on the page. */
  slug: string;
  title: string;
  /** Who made it, as the page credits them. */
  author: string;
  /** The template repository it is published from; "" while it is not published yet. */
  repositoryUrl: string;
  /** The one-line description, 80 characters at most: the card's text and the pop-over's lead. */
  summary: string;
  /** Optional two or three lines more, for the pop-over; "" for none. */
  description: string;
  /** The categories it belongs to, one or more, in the order its card shows them. */
  tags: readonly ShowcaseTag[];
  /** The services it reads from or works with, as its pop-over's "Connects to" names them; empty for none. */
  connectsTo: readonly string[];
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
    tags: ["Productivity", "Organization"],
    connectsTo: [],
  },
  {
    slug: "crm",
    title: "CRM",
    author: "Lauren",
    repositoryUrl: "",
    summary: COMING_SOON_SUMMARY,
    description: "",
    tags: ["Work", "Organization"],
    connectsTo: [],
  },
  {
    slug: "todoom",
    title: "TODOOM",
    author: "Lauren",
    repositoryUrl: "https://github.com/lauren-dash/todoom",
    summary: "All your doom in one place.",
    description: "",
    tags: ["Productivity", "Fun"],
    connectsTo: ["Gmail", "Slack", "Google Docs", "Notion", "Messages and WhatsApp on a Mac"],
  },
  {
    slug: "studio-town",
    title: "Studio Town",
    author: "mangonomnom",
    repositoryUrl: "https://github.com/mangonomnom/studio-town",
    summary: "Your apps as a hand-drawn island town, with a little you who talks back.",
    description:
      "Your apps as a hand-drawn floating island town, with a little avatar of you that answers in speech bubbles and keeps a memory book.",
    tags: ["Fun", "Creativity"],
    connectsTo: [],
  },
  {
    slug: "apartment-hunt",
    title: "Apartment Hunt",
    author: "Gabriel",
    repositoryUrl: "https://github.com/gnguralnick/apartment-hunt",
    summary: "Gather, score and map SF rental listings from many landlord sites.",
    description: "Aggregate, filter, score, and map SF rental listings from many landlord sites.",
    tags: ["Organization"],
    connectsTo: [],
  },
  {
    slug: "talk-to-write",
    title: "Talk to Write",
    author: "Kanjun",
    repositoryUrl: "https://github.com/kanjun/talk-to-write",
    summary: "Speak your ideas, think through your writing, and review edits by voice.",
    description: "Think through your writing, speak your ideas, and review edits in your own voice.",
    tags: ["Creativity", "Productivity"],
    connectsTo: [],
  },
  {
    slug: "zenbox",
    title: "Zenbox",
    author: "pseay",
    repositoryUrl: "https://github.com/imbue-ai/zenbox-mind-template",
    summary: "A 3D zen garden of your unread Slack, where each message is a wilting plant.",
    description:
      "A 3D zen-garden web view of your unread Slack messages, where each unread message is a potted plant that wilts with age.",
    tags: ["Wellness", "Work"],
    connectsTo: ["Slack"],
  },
  {
    slug: "people-crm",
    title: "People CRM",
    author: "Matt",
    repositoryUrl: "https://github.com/matthewboulos/people-crm",
    summary: "Everyone you meet and email, kept fresh from your calendar and inbox.",
    description:
      "A personal relationship view across your meetings and email, kept fresh by a daily sync of Google Calendar, Gmail and Contacts.",
    tags: ["Work", "Organization"],
    connectsTo: ["Gmail", "Google Calendar", "Google Contacts"],
  },
  {
    slug: "alive-maps",
    title: "Alive Maps",
    author: "Maja",
    repositoryUrl: "https://github.com/majawilbrink/alive-maps",
    summary: "Walking routes past greenery, views and street life, in the time you have.",
    description: "Walking routes that favor greenery, views, and street life within your extra-time budget.",
    tags: ["Wellness", "Fun"],
    connectsTo: [],
  },
  {
    slug: "personal-crm",
    title: "Personal CRM",
    author: "Kanjun",
    repositoryUrl: "https://github.com/kanjun/personal-crm",
    summary: "Everyone you've talked to, from email, calendar and messages, in one list.",
    description:
      "Everyone you've interacted with, pulled from your email, calendar, contacts and messages into one searchable people list with full history.",
    tags: ["Organization"],
    connectsTo: ["Gmail", "Google Calendar", "Google Contacts", "Messages"],
  },
  {
    slug: "contract-tracker",
    title: "Contract Tracker",
    author: "Nick",
    repositoryUrl: "https://github.com/nicholasgjokaj-star/contract-tracker",
    summary: "Upload contracts, let Claude pull out the key terms, then search and tag.",
    description:
      "Upload contracts, let Claude extract the key terms, then organize, search and tag them, with optional Dropbox and Notion sync.",
    tags: ["Work", "Finance"],
    connectsTo: ["Dropbox", "Notion"],
  },
  {
    slug: "whats-next",
    title: "What's Next",
    author: "Jean",
    repositoryUrl: "https://github.com/jean-imbue/whats-next",
    summary: "Reads your Slack, docs and calendar, and tells you the one thing to do next.",
    description:
      "Reads your Slack, meeting notes, Notion, Google Docs and calendar and tells you the one thing to do next, with a short todo list you check off.",
    tags: ["Productivity", "Work"],
    connectsTo: ["Slack", "Notion", "Google Docs", "Google Calendar"],
  },
  {
    slug: "relay",
    title: "Relay",
    author: "Rose",
    repositoryUrl: "https://github.com/roseshannon/relay",
    summary: "A keyboard-first inbox for Gmail and Slack, with replies drafted in your voice.",
    description:
      "Keyboard-first unified inbox for Gmail and Slack, with plain-English sorting rules and AI-drafted replies in your own voice.",
    tags: ["Productivity", "Collaboration"],
    connectsTo: ["Gmail", "Slack"],
  },
  {
    slug: "invoice-app",
    title: "Invoice app",
    author: "Rose",
    repositoryUrl: "",
    summary: COMING_SOON_SUMMARY,
    description: "",
    tags: ["Finance", "Work"],
    connectsTo: [],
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
    tags: ["Fun"],
  },
];

/** The apps with ``tag``, or every app when ``tag`` is null ("Everything"), in their order. */
export function appsWithTag(apps: readonly ShowcaseApp[], tag: ShowcaseTag | null): ShowcaseApp[] {
  return tag === null ? [...apps] : apps.filter((app) => app.tags.includes(tag));
}

/** A reel's category tags: its Featured app's when it names one Showcase presents, else its own. */
export function reelTags(reel: ShowcaseReel, apps: readonly ShowcaseApp[]): readonly ShowcaseTag[] {
  const app = apps.find((each) => each.slug === reel.appSlug);
  return app?.tags ?? reel.tags ?? [];
}

/** Where one of an app's media files lives in the bucket. */
export function showcaseMediaUrl(slug: string, file: string): string {
  return `${SHOWCASE_MEDIA_BASE}/${slug}/${file}`;
}

export function demoUrl(app: ShowcaseApp): string {
  return showcaseMediaUrl(app.slug, "demo.mp4");
}

export function demoPosterUrl(app: ShowcaseApp): string {
  return showcaseMediaUrl(app.slug, "demo-poster.jpg");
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

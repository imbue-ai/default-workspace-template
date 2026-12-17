/**
 * The apps Showcase presents, the reels it shows, and where their media live.
 *
 * Text and media come from Nick's showcase package (showcase-assets, manifest.json), used as approved. The media
 * are not in this repository: the package's folder is uploaded as-is to the onboarding media bucket (R2), so every
 * path below is relative to ``SHOWCASE_MEDIA_BASE``:
 *
 *   apps/<NN>-<slug>/card.png             the card's still (shown with a play button)
 *   apps/<NN>-<slug>/video.mp4            the silent 16:9 demo, played on hover and first in the pop-over
 *   apps/<NN>-<slug>/video-poster.png     the demo's still in the pop-over
 *   apps/<NN>-<slug>/images/<name>.png    the pop-over's screenshots, each with its caption
 *   reels/<NN>-<slug>/reel.mp4            a vertical reel with sound, and its still (poster.jpg)
 *
 * A file not uploaded yet shows a placeholder. A build may point ``SHOWCASE_MEDIA_BASE`` elsewhere with
 * ``VITE_SHOWCASE_MEDIA_BASE`` (a staging preview serving the package from the app's own origin); the page's server
 * admits images and video from the bucket's origin (``SHOWCASE_MEDIA_ORIGIN`` in ``pages.py``).
 */

/** Where the package's folder is uploaded; a build can override it with ``VITE_SHOWCASE_MEDIA_BASE``. */
export const SHOWCASE_MEDIA_BASE: string =
  (import.meta.env?.VITE_SHOWCASE_MEDIA_BASE as string | undefined) ??
  "https://onboarding-media.imbueminds.com/showcase";

/** The longest a one-line description may be. */
export const SUMMARY_MAX_LENGTH = 80;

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

/** What a Showcase entry's repository publishes: one app (an ``app.toml`` at its root) or a whole workspace. */
export type ShowcaseAppKind = "app" | "template";

export interface ShowcaseImage {
  /** The screenshot, relative to ``SHOWCASE_MEDIA_BASE``. */
  file: string;
  caption: string;
}

export interface ShowcaseApp {
  /** The app's identity on the page. */
  slug: string;
  title: string;
  /** Who made it. */
  author: string;
  /** The repository it is published from; "" while it is not published yet. */
  repositoryUrl: string;
  /** Whether that repository is a published app or a template, which decides the skill "Add to my workspace" runs. */
  kind: ShowcaseAppKind;
  /** The one-line description, 80 characters at most: the card's text. */
  summary: string;
  /** The slightly longer description: the pop-over's lead. */
  description: string;
  /** Two to five short lines about what it does, the pop-over's bullet list. */
  bullets: readonly string[];
  /** The categories it belongs to, one or more, in the order its card shows them. */
  tags: readonly ShowcaseTag[];
  /** The services it reads from or works with, as its pop-over's "Connects to" names them; empty for none. */
  connectsTo: readonly string[];
  /** The card's still, relative to ``SHOWCASE_MEDIA_BASE``. */
  cardImage: string;
  /** The silent demo and its still, relative to ``SHOWCASE_MEDIA_BASE``; null for none. */
  video: { file: string; poster: string } | null;
  /** The pop-over's screenshots, in order. */
  images: readonly ShowcaseImage[];
}

export interface ShowcaseReel {
  /** The reel's identity. */
  slug: string;
  /** The slide's title. */
  title: string;
  /** Who is in it. */
  person: string;
  /** Two or three lines about what they do with it. */
  description: string;
  /** The Featured app whose details the slide's button opens; "" for none, which leaves the button out. */
  appSlug: string;
  /** The slide's button. */
  buttonLabel: string;
  /** The reel and its still, relative to ``SHOWCASE_MEDIA_BASE``. */
  video: string;
  poster: string;
  /** The slide's category tags when it names no Featured app; a slide with one shows that app's tags instead. */
  tags?: readonly ShowcaseTag[];
}

/** The apps Showcase presents, in the order it shows them. */
export const SHOWCASE_APPS: readonly ShowcaseApp[] = [
  {
    slug: "laurens-todos",
    title: "To-do",
    author: "Lauren",
    repositoryUrl: "https://github.com/lauren-dash/todo-template",
    kind: "template",
    summary: "A simple to-do app that gathers your tasks and does some of them for you.",
    description:
      "A simple, intuitive to-do app that pulls in tasks from other apps, completes tasks for you via an agent, and is endlessly customizable.",
    bullets: [
      "Pulls tasks from email, Slack, texts, WhatsApp, Docs and Notion",
      "Your top five Personal and Work tasks, every day",
      '"Do it for me" hands errands off to an agent',
      "Learns what isn't a task, with a weekly recap",
    ],
    tags: ["Productivity", "Organization"],
    connectsTo: ["Gmail", "Slack", "Google Docs", "Notion", "Messages", "WhatsApp"],
    cardImage: "apps/01-laurens-todos/card.png",
    video: { file: "apps/01-laurens-todos/video.mp4", poster: "apps/01-laurens-todos/video-poster.png" },
    images: [
      {
        file: "apps/01-laurens-todos/images/1-import-your-tasks.png",
        caption: "Import your tasks from the apps you already use.",
      },
      {
        file: "apps/01-laurens-todos/images/2-agent-does-it.png",
        caption: 'Hand a task to the agent with "Do it for me".',
      },
      {
        file: "apps/01-laurens-todos/images/3-done-by-agent.png",
        caption: "Done by the agent, ready for you to check.",
      },
    ],
  },
  {
    slug: "studio-town",
    title: "Studio Town",
    author: "Ming",
    repositoryUrl: "https://github.com/mangonomnom/studio-town",
    kind: "template",
    summary: "A hand-drawn town where each of your apps becomes a little building.",
    description:
      "A charming hand-drawn town that turns each of your apps into a building, nudges you about the ones you've forgotten, and has a tiny you to talk to.",
    bullets: [
      "Every app gets its own little building on the island",
      "Open any app beside the chat that made it",
      "Apps you've forgotten slowly grow vines",
      "A tiny you to talk to, with a memory book you can edit",
    ],
    tags: ["Fun", "Creativity"],
    connectsTo: [],
    cardImage: "apps/02-studio-town/card.png",
    video: { file: "apps/02-studio-town/video.mp4", poster: "apps/02-studio-town/video-poster.png" },
    images: [
      {
        file: "apps/02-studio-town/images/1-your-apps-as-a-town.png",
        caption: "Every app you've made becomes a building on a hand-painted island; quiet ones grow vines",
      },
      {
        file: "apps/02-studio-town/images/2-open-beside-its-chat.png",
        caption: "Tap a building to open it beside the chat it was made in, or leave it wild",
      },
      {
        file: "apps/02-studio-town/images/3-little-you-answers.png",
        caption: "After dark the windows glow, and little you answers questions about your town",
      },
      {
        file: "apps/02-studio-town/images/4-memory-book.png",
        caption: "A memory book of what little you knows about you, each line easy to fix",
      },
    ],
  },
  {
    slug: "apartment-hunt",
    title: "Apartment Hunt",
    author: "Gabriel",
    repositoryUrl: "https://github.com/gnguralnick/apartment-hunt",
    kind: "app",
    summary: "A smart apartment finder that ranks every listing in town on one map.",
    description:
      "A smart apartment finder that pulls in listings from every site in town, scores them against what you care about, and pins them all on one map.",
    bullets: [
      "Pulls listings from every site and flags what's new",
      "Ranks each place against your budget and must-haves",
      "Walking and transit times to the places you go",
      "Tours, ratings and notes kept on each listing",
    ],
    tags: ["Organization"],
    connectsTo: [],
    cardImage: "apps/03-apartment-hunt/card.png",
    video: { file: "apps/03-apartment-hunt/video.mp4", poster: "apps/03-apartment-hunt/video-poster.png" },
    images: [
      {
        file: "apps/03-apartment-hunt/images/1-ranked-and-pinned.png",
        caption: "Every listing scored, ranked and pinned on one map",
      },
      {
        file: "apps/03-apartment-hunt/images/2-details-and-score.png",
        caption: "Open a listing for its full details and how its score adds up",
      },
      {
        file: "apps/03-apartment-hunt/images/3-what-you-care-about.png",
        caption: "Set your budget, must-haves and the places you go often",
      },
      {
        file: "apps/03-apartment-hunt/images/4-track-the-hunt.png",
        caption: "Track who you've contacted and toured, with ratings and notes",
      },
    ],
  },
  {
    slug: "todoom",
    title: "Todoom",
    author: "Lauren",
    repositoryUrl: "https://github.com/lauren-dash/todoom",
    kind: "template",
    summary: "All your doom in one place: every ask from every app, in one to-do list.",
    description:
      "All your doom in one place: a to-do list that digs up everything anyone has asked of you in texts, email, Slack, Notion, Docs and WhatsApp, and stacks it into one list.",
    bullets: [
      "Digs up every ask from texts, email, Slack, Notion and Docs",
      "Today's doom, split into Personal and Work",
      "One click back to the message each task came from",
      '"Do it for me" hands a task off to an agent',
    ],
    tags: ["Productivity", "Fun"],
    connectsTo: ["Gmail", "Slack", "Google Docs", "Notion", "Messages", "WhatsApp"],
    cardImage: "apps/04-todoom/card.png",
    video: { file: "apps/04-todoom/video.mp4", poster: "apps/04-todoom/video-poster.png" },
    images: [
      {
        file: "apps/04-todoom/images/1-whats-due-this-week.png",
        caption: "What's due this week, split into Personal and Work.",
      },
      {
        file: "apps/04-todoom/images/2-see-where-it-came-from.png",
        caption: "Open the message a task came from, with a link back to it.",
      },
      { file: "apps/04-todoom/images/3-on-your-phone.png", caption: "The same list on your phone." },
    ],
  },
  {
    slug: "talk-to-write",
    title: "Talk to Write",
    author: "Kanjun",
    repositoryUrl: "https://github.com/kanjun/talk-to-write",
    kind: "app",
    summary: "A thoughtful writing space where you talk through ideas and get edits back.",
    description:
      "A thoughtful writing space where you talk through your ideas, get questions and close readings back, and accept suggested edits one by one.",
    bullets: [
      "Talk through a passage, get a close reading back",
      "Suggested edits right in your text, to accept or skip",
      "Tap to talk on your phone or computer",
      "Every version kept, so nothing is lost",
    ],
    tags: ["Creativity", "Productivity"],
    connectsTo: [],
    cardImage: "apps/05-talk-to-write/card.png",
    video: { file: "apps/05-talk-to-write/video.mp4", poster: "apps/05-talk-to-write/video-poster.png" },
    images: [
      {
        file: "apps/05-talk-to-write/images/1-suggested-edits-in-your-text.png",
        caption: "Suggested edits sit right in your text, to accept or skip one by one",
      },
      {
        file: "apps/05-talk-to-write/images/2-think-it-through.png",
        caption: "A thinking partner that reads your draft closely and proposes changes",
      },
      {
        file: "apps/05-talk-to-write/images/3-talk-on-your-phone.png",
        caption: "On your phone: review edits and tap the mic to talk it through",
      },
    ],
  },
  {
    slug: "zenbox",
    title: "Zenbox",
    author: "Preston",
    repositoryUrl: "https://github.com/imbue-ai/zenbox-mind-template",
    kind: "template",
    summary: "A calm 3D garden that turns your unread Slack messages into plants.",
    description:
      "A calm 3D garden that turns your unread Slack messages into plants, shows at a glance what's been waiting, and never marks anything as read.",
    bullets: [
      "Every unread Slack message grows as a plant",
      "Plants wilt the longer a message waits",
      "Hover to read it, click to open it in Slack",
      "Never marks anything as read",
    ],
    tags: ["Wellness", "Work"],
    connectsTo: ["Slack"],
    cardImage: "apps/06-zenbox/card.png",
    video: { file: "apps/06-zenbox/video.mp4", poster: "apps/06-zenbox/video-poster.png" },
    images: [
      {
        file: "apps/06-zenbox/images/1-unread-garden.png",
        caption: "Every unread Slack message is a plant: fresh, yellowing or wilting by how long it has waited",
      },
      {
        file: "apps/06-zenbox/images/2-hover-to-read.png",
        caption: "Hover a plant to read its message, without marking anything as read",
      },
      {
        file: "apps/06-zenbox/images/3-waiting-over-a-day.png",
        caption: "A message waiting more than a day wilts, so what's been ignored stands out",
      },
    ],
  },
  {
    slug: "people-crm",
    title: "People CRM",
    author: "Matt",
    repositoryUrl: "https://github.com/matthewboulos/people-crm",
    kind: "template",
    summary: "A simple people tracker that ranks everyone by how close you really are.",
    description:
      "A simple people tracker that reads your calendar and email, ranks everyone by how close you really are, and keeps your full history one click away.",
    bullets: [
      "Ranks everyone by real meetings and emails",
      "Your whole history with each person, one click away",
      "People grouped by company",
      "Spam and newsletters hidden, nothing deleted",
    ],
    tags: ["Work", "Organization"],
    connectsTo: ["Google Calendar", "Gmail"],
    cardImage: "apps/07-people-crm/card.png",
    video: { file: "apps/07-people-crm/video.mp4", poster: "apps/07-people-crm/video-poster.png" },
    images: [
      {
        file: "apps/07-people-crm/images/1-ranked-by-closeness.png",
        caption: "Everyone you know, ranked by how close you really are, with meetings, 1:1s and emails",
      },
      {
        file: "apps/07-people-crm/images/2-full-history.png",
        caption: "One click shows every meeting and email with that person, newest first, each linked to the original",
      },
      {
        file: "apps/07-people-crm/images/3-by-company.png",
        caption: "Group by company to see who you know at each organization",
      },
    ],
  },
  {
    slug: "alive-maps",
    title: "Alive Maps",
    author: "Maja",
    repositoryUrl: "https://github.com/majawilbrink/alive-maps",
    kind: "template",
    summary: "A walking planner that finds routes past parks, views and street life.",
    description:
      "A walking planner that finds routes past parks, views and street life, fits them to the time you have, and sends them to your walking app.",
    bullets: [
      "Compare scenic, lively and direct walks",
      "Pick how many extra minutes you have to spare",
      "See the parks and cafes you'll pass on the way",
      "Sends the route straight to your walking app",
    ],
    tags: ["Wellness", "Fun"],
    connectsTo: [],
    cardImage: "apps/08-alive-maps/card.png",
    video: { file: "apps/08-alive-maps/video.mp4", poster: "apps/08-alive-maps/video-poster.png" },
    images: [
      {
        file: "apps/08-alive-maps/images/1-green-and-scenic.png",
        caption: "A green, scenic walk through the parks, with the places along it",
      },
      {
        file: "apps/08-alive-maps/images/2-street-life.png",
        caption: "Choose what feels alive: Street life puts cafes and shops on the way",
      },
      {
        file: "apps/08-alive-maps/images/3-directions.png",
        caption: "Street-by-street directions, each with its map source",
      },
    ],
  },
  {
    slug: "personal-crm",
    title: "Personal CRM",
    author: "Kanjun",
    repositoryUrl: "https://github.com/kanjun/personal-crm",
    kind: "template",
    summary: "A living address book that writes a profile of everyone you know.",
    description:
      "A living address book that reads your email, calendar and texts, writes a profile of everyone you know, and links every detail to its source.",
    bullets: [
      "A profile of everyone you know, from email, calendar and texts",
      "Every detail linked back to where it came from",
      "Sorted into close, known and peripheral",
      "Duplicates found for you to confirm",
    ],
    tags: ["Organization"],
    connectsTo: ["Gmail", "Google Calendar", "Google Contacts"],
    cardImage: "apps/09-personal-crm/card.png",
    video: { file: "apps/09-personal-crm/video.mp4", poster: "apps/09-personal-crm/video-poster.png" },
    images: [
      {
        file: "apps/09-personal-crm/images/1-network-by-closeness.png",
        caption: "Everyone you know as cards, sorted by closeness, with years of contact at a glance",
      },
      {
        file: "apps/09-personal-crm/images/2-profile-with-sources.png",
        caption: "A profile written from your mail, calendar and texts, every fact linked to its source",
      },
      {
        file: "apps/09-personal-crm/images/3-outreach-list.png",
        caption: "An outreach list grouped by why each person is on it; tick who to include",
      },
      {
        file: "apps/09-personal-crm/images/4-duplicates.png",
        caption: "Possible duplicates, each with a judgement and the reason for it",
      },
    ],
  },
  {
    slug: "contract-tracker",
    title: "Contract Tracker",
    author: "Nick",
    repositoryUrl: "https://github.com/nicholasgjokaj-star/contract-tracker",
    kind: "app",
    summary: "A tidy contract register that reads each agreement and pulls out the terms.",
    description:
      "A tidy contract register that reads each agreement for you, pulls out the key dates, values and terms, and keeps everything searchable.",
    bullets: [
      "Reads each contract for parties, dates, value and terms",
      "Amendments matched to the original agreement",
      "Filter by department, status, owner or tag",
      "The original document, one click away",
    ],
    tags: ["Work", "Finance"],
    connectsTo: ["Dropbox", "Notion"],
    cardImage: "apps/10-contract-tracker/card.png",
    video: { file: "apps/10-contract-tracker/video.mp4", poster: "apps/10-contract-tracker/video-poster.png" },
    images: [
      {
        file: "apps/10-contract-tracker/images/1-register.png",
        caption: "Every contract in one register, with dates and value, and where each value came from",
      },
      {
        file: "apps/10-contract-tracker/images/2-amendment-matched.png",
        caption: "Upload an amendment and it finds the agreement it changes and pulls out what changed",
      },
      {
        file: "apps/10-contract-tracker/images/3-contract-page.png",
        caption: "A contract's page: its details, and a statement of work's payment schedule beside it",
      },
    ],
  },
  {
    slug: "whats-next",
    title: "What's Next",
    author: "Jean",
    repositoryUrl: "https://github.com/jean-imbue/whats-next",
    kind: "template",
    summary: "A focused to-do app that shows you one thing at a time.",
    description:
      "A focused to-do app that gathers tasks from Slack, meetings, docs and your calendar, shows you one thing at a time, and breaks big ones into steps.",
    bullets: [
      "Gathers to-dos from Slack, meetings, docs and your calendar",
      "One big card with the next thing to do",
      "Big to-dos broken into small steps",
      "Reminders in plain words",
    ],
    tags: ["Productivity", "Work"],
    connectsTo: ["Slack", "Fellow", "Notion", "Google Docs", "Google Calendar"],
    cardImage: "apps/11-whats-next/card.png",
    video: { file: "apps/11-whats-next/video.mp4", poster: "apps/11-whats-next/video-poster.png" },
    images: [
      {
        file: "apps/11-whats-next/images/1-one-thing.png",
        caption: "One thing at a time: the to-do that matters most right now",
      },
      {
        file: "apps/11-whats-next/images/2-broken-into-steps.png",
        caption: "Break it into steps, with the messages and docs it came from",
      },
      {
        file: "apps/11-whats-next/images/3-reminder-in-plain-words.png",
        caption: "A reminder typed in plain words waits until its time",
      },
    ],
  },
  {
    slug: "relay",
    title: "Relay",
    author: "Rose",
    repositoryUrl: "https://github.com/roseshannon/relay",
    kind: "template",
    summary: "A keyboard-first inbox for Gmail and Slack that drafts replies in your voice.",
    description:
      "A keyboard-first inbox that brings Gmail and Slack into one list, sorts it with rules you write in plain English, and drafts replies in your own voice.",
    bullets: [
      "Gmail and Slack in one list, cleared from the keyboard",
      "Sorting rules you write in plain English",
      "Replies drafted in your voice, with gaps only you can fill",
      "Every message links back to its source",
    ],
    tags: ["Productivity", "Collaboration"],
    connectsTo: ["Gmail", "Slack"],
    cardImage: "apps/12-relay/card.png",
    video: { file: "apps/12-relay/video.mp4", poster: "apps/12-relay/video-poster.png" },
    images: [
      {
        file: "apps/12-relay/images/1-one-inbox.png",
        caption: "Gmail and Slack in one list, already sorted into Urgent and Needs reply",
      },
      {
        file: "apps/12-relay/images/2-rules-in-plain-english.png",
        caption: "Sorting rules written in plain English, and the rules Relay read from them",
      },
      {
        file: "apps/12-relay/images/3-drafts-in-your-voice.png",
        caption: "A reply drafted in your voice, with a [gap] left for what only you know",
      },
    ],
  },
  {
    slug: "magic-deckbuilder",
    title: "Magic Deckbuilder",
    author: "Bowei",
    repositoryUrl: "https://github.com/boweiliu/magic-deckbuilder",
    kind: "template",
    summary: "A quick deck list for Magic that finds any card as you type.",
    description:
      "A quick, hands-on deck list for Magic: The Gathering that brings up every card ever printed as you type, tags cards when you drag them onto a category, and keeps each deck as plain text.",
    bullets: [
      "Every Magic card ever printed, as you type",
      "Drag a card onto a category to tag it",
      "Auto-tag suggests tags for you to review",
      "Made for phones, decks saved as plain text",
    ],
    tags: ["Fun", "Organization"],
    connectsTo: ["Scryfall"],
    cardImage: "apps/13-magic-deckbuilder/card.png",
    video: { file: "apps/13-magic-deckbuilder/video.mp4", poster: "apps/13-magic-deckbuilder/video-poster.png" },
    images: [
      {
        file: "apps/13-magic-deckbuilder/images/1-every-card-as-you-type.png",
        caption: "Autocomplete over every Magic card, with the card's picture beside the list",
      },
      {
        file: "apps/13-magic-deckbuilder/images/2-drag-to-tag.png",
        caption: "Drag-to-tag: hold a card and drag it toward a category's zone (phone layout)",
      },
      {
        file: "apps/13-magic-deckbuilder/images/3-categories-as-chips.png",
        caption: "Categories as chips on every card, with a count per category toward the 99",
      },
      {
        file: "apps/13-magic-deckbuilder/images/4-auto-tag.png",
        caption: "Auto-tag: suggested tags from Scryfall's community Tagger, reviewed before they are added",
      },
    ],
  },
  {
    slug: "orchard",
    title: "Orchard",
    author: "Ming",
    repositoryUrl: "https://github.com/imbue-ai/orchard-mind-template",
    kind: "template",
    summary: "A simple outreach board that sends your emails and knows when they're opened.",
    description:
      "A simple cold-outreach board that tracks every candidate, sends templated emails from your own Gmail, and tells you the moment someone opens one.",
    bullets: [
      "Every candidate's stage on one board",
      "Templates fill in each person's name, role and company",
      "Sends from your own Gmail, or a teammate's",
      "Know the moment someone opens your email",
    ],
    tags: ["Work", "Collaboration"],
    connectsTo: ["Gmail", "ContactOut"],
    cardImage: "apps/14-orchard/card.png",
    video: { file: "apps/14-orchard/video.mp4", poster: "apps/14-orchard/video-poster.png" },
    images: [
      {
        file: "apps/14-orchard/images/1-candidate-board.png",
        caption: "Every candidate's stage at a glance, coloured by who reached out",
      },
      {
        file: "apps/14-orchard/images/2-live-preview.png",
        caption: "Templates with tokens, and a live preview filled in for this candidate",
      },
      {
        file: "apps/14-orchard/images/3-knows-when-they-open.png",
        caption: "Send from the app and see the moment they open it",
      },
    ],
  },
  {
    slug: "margin",
    title: "Margin",
    author: "Rose",
    repositoryUrl: "https://github.com/roseshannon/margin",
    kind: "template",
    summary: "A simple back office for freelancers that turns tracked hours into invoices.",
    description:
      "Time tracking, clients, contracts and monthly invoices for freelancers in one window: start a timer as you work, keep each client's rate and weekly cap straight, and on the first of the month get a correct invoice and its email ready to send.",
    bullets: [
      "Start a timer and watch your week fill in",
      "Each contract's rate and weekly hour cap, kept straight",
      "Invoices made from your hours on the first of the month",
      "Describe a contract in plain words and it fills the form",
    ],
    tags: ["Work", "Finance"],
    connectsTo: [],
    cardImage: "apps/15-margin/card.png",
    video: { file: "apps/15-margin/video.mp4", poster: "apps/15-margin/video-poster.png" },
    images: [
      {
        file: "apps/15-margin/images/1-timer-and-week.png",
        caption: "A timer running on a contract, and the week's hours filling in beside it",
      },
      {
        file: "apps/15-margin/images/2-rates-and-caps.png",
        caption: "Every client's contracts with their rate, weekly hour cap, end date and what's unpaid",
      },
      {
        file: "apps/15-margin/images/3-fill-in-for-me.png",
        caption: "Describe a contract in plain words and Fill in for me fills the form",
      },
      {
        file: "apps/15-margin/images/4-invoice-from-your-hours.png",
        caption: "November's invoice, made from the tracked hours and ready to send",
      },
    ],
  },
  {
    slug: "reel-maker",
    title: "Reel Maker",
    author: "Bowei",
    repositoryUrl: "https://github.com/boweiliu/reel-maker-template",
    kind: "app",
    summary: "Turn an app you built into a short vertical reel, script to final cut.",
    description:
      "A guided way to make a Reels, TikTok or Shorts video about an app you built: answer a few questions, watch the script play as a storyboard, film your take on your phone, and get the finished reel back ready to share.",
    bullets: [
      "Answer a few questions and pick a tone",
      "Watch your script play as a storyboard",
      "Film on your phone or webcam, script beside you",
      "Get a finished reel back, ready to share",
    ],
    tags: ["Creativity", "Fun"],
    connectsTo: ["Camera", "Microphone"],
    cardImage: "apps/16-reel-maker/card.png",
    video: { file: "apps/16-reel-maker/video.mp4", poster: "apps/16-reel-maker/video-poster.png" },
    images: [
      {
        file: "apps/16-reel-maker/images/1-studio-guesses-your-answers.png",
        caption:
          "The interview: Studio finds your own first prompt and guesses each answer; one click takes the guess",
      },
      {
        file: "apps/16-reel-maker/images/2-script-as-storyboard.png",
        caption:
          "The script plays as a phone-shaped storyboard, beat by beat, with captions and the line being said (here its last beat, the end card)",
      },
      {
        file: "apps/16-reel-maker/images/3-check-the-footage.png",
        caption: "Screen footage Studio filmed of your app on made-up data, to check before filming",
      },
      {
        file: "apps/16-reel-maker/images/4-your-reel-on-your-phone.png",
        caption: "The finished reel on your phone, ready to save and share",
      },
    ],
  },
  {
    slug: "dither",
    title: "Dither",
    author: "Rose",
    repositoryUrl: "https://github.com/roseshannon/dither",
    kind: "template",
    summary: "A simple drawing canvas where everything you draw comes out in crisp dots.",
    description:
      "An endless black-and-white drawing canvas made for iPad and Apple Pencil: every mark comes out in crisp dots like an old paint program, pressing harder lays down denser ink, and any drawing can switch to glyphs, a grid or new colours.",
    bullets: [
      "Press harder with Apple Pencil and the ink gets denser",
      "Smudge with the blender to soften edges into dot gradients",
      "Switch a whole drawing to glyphs, a grid or new colours",
      "Export any drawing as a picture at up to 4x size",
    ],
    tags: ["Creativity", "Fun"],
    connectsTo: ["iPad", "Apple Pencil"],
    cardImage: "apps/17-dither/card.png",
    video: { file: "apps/17-dither/video.mp4", poster: "apps/17-dither/video-poster.png" },
    images: [
      {
        file: "apps/17-dither/images/1-draw-in-dots.png",
        caption: "Every mark comes out as crisp black-and-white dots, shaded by density",
      },
      {
        file: "apps/17-dither/images/2-gallery.png",
        caption: "A gallery of drawings, each with its own texture and colours",
      },
      {
        file: "apps/17-dither/images/3-change-the-texture.png",
        caption: "Switch a drawing to glyphs or a grid, or new colours, and it all re-renders",
      },
    ],
  },
];

/** The reels "See it in use" shows, in order. */
export const SHOWCASE_REELS: readonly ShowcaseReel[] = [
  {
    slug: "talk-to-write",
    title: "Writing an essay by talking it through",
    person: "Kanjun",
    description:
      "Kanjun spends 20 minutes a day walking around outside, talking ideas through. Studio turns the talk into a draft, then the writing and editing happen by voice too.",
    appSlug: "talk-to-write",
    buttonLabel: "See Talk to Write",
    video: "reels/01-talk-to-write/reel.mp4",
    poster: "reels/01-talk-to-write/poster.jpg",
  },
  {
    slug: "todoom",
    title: "Every avoided task, in one place",
    person: "Lauren",
    description:
      "Lauren asked Studio for a simple app that pulls every outstanding task out of email, Slack, texts, WhatsApp, Google Docs and Notion, split into Personal and Work. It found everything that had been put off.",
    appSlug: "todoom",
    buttonLabel: "See Todoom",
    video: "reels/02-todoom/reel.mp4",
    poster: "reels/02-todoom/poster.jpg",
  },
  {
    slug: "studio-town",
    title: "A little town made of your apps",
    person: "Ming",
    description:
      "Ming's town started as a sketch. Now every app Ming makes becomes a building in it, and a little Ming, dressed however Ming likes, keeps a memory book of what it knows.",
    appSlug: "studio-town",
    buttonLabel: "See Studio Town",
    video: "reels/03-studio-town/reel.mp4",
    poster: "reels/03-studio-town/poster.jpg",
  },
  {
    slug: "magic-deckbuilder",
    title: "Every Magic card on hand, tagged by dragging",
    person: "Bowei",
    description:
      "Bowei started with two prompts: copy all of Scryfall, then give me a place to write down card names that autocomplete. Now every card comes up as Bowei types, and dragging a card toward a category tags it.",
    appSlug: "magic-deckbuilder",
    buttonLabel: "See Magic Deckbuilder",
    video: "reels/04-magic-deckbuilder/reel.mp4",
    poster: "reels/04-magic-deckbuilder/poster.jpg",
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

/** Where a media file of the package lives. */
export function mediaUrl(path: string): string {
  return `${SHOWCASE_MEDIA_BASE}/${path}`;
}

export function isPublished(app: ShowcaseApp): boolean {
  return app.repositoryUrl !== "";
}

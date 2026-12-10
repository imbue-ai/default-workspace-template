// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TourController } from "../model/tour";
import type { ChromeAnchor, PageTourTarget, TourCard as TourCardRecord } from "../model/tourCards";
import { TOUR_PAUSED_TEXT } from "../model/tourCards";
import type { Box } from "../model/tourPlacement";
import { FAKE_TOUR_CARDS as CARDS, FakeTourApi } from "../testing/fakeTour";
import type { ChromeTargets, PageTargets } from "./TourCard";
import { TourCard, TourRing, placeCard } from "./TourCard";

afterEach(() => {
  unmountViews();
  vi.useRealTimers();
});

function controller(cards: readonly TourCardRecord[] = CARDS): {
  tour: TourController;
  highlights: (string | null)[];
} {
  const highlights: (string | null)[] = [];
  const tour = new TourController({
    api: new FakeTourApi({ isSeen: true }),
    highlightChrome: (anchor) => highlights.push(anchor),
    isAutoStartAllowed: () => true,
    isViewerOwner: () => true,
    redraw: () => m.redraw.sync(),
    cards,
  });
  return { tour, highlights };
}

/** The fake tour's cards after two about controls of the agent's chat. */
const CARDS_ABOUT_THE_CHAT: readonly TourCardRecord[] = [
  { ...CARDS[0], id: "models", text: "Switch models here.", target: "model-picker" },
  { ...CARDS[0], id: "connect", text: "Connect your data here.", target: "composer-plus" },
  ...CARDS,
];

/** The chat's page as the card sees it: where it last said each control is, and every ask, in order. */
function fakePageTargets(): PageTargets & {
  readonly boxes: Map<PageTourTarget, Box>;
  readonly asked: PageTourTarget[];
} {
  const boxes = new Map<PageTourTarget, Box>();
  const asked: PageTourTarget[] = [];
  return { boxes, asked, boxOf: (target) => boxes.get(target) ?? null, locate: (target) => asked.push(target) };
}

/** The Imbue Studio chrome as the card sees it: where it last said each of its controls is, every ask, in order, and
 *  whether it runs on a Mac. */
function fakeChrome(isMac = true): ChromeTargets & {
  readonly boxes: Map<ChromeAnchor, Box | null>;
  readonly asked: ChromeAnchor[];
} {
  const boxes = new Map<ChromeAnchor, Box | null>();
  const asked: ChromeAnchor[] = [];
  return { boxes, asked, boxOf: (anchor) => boxes.get(anchor), locate: (anchor) => asked.push(anchor), isMac };
}

/** Where the chat's page says its model picker is, under the composer of the chat's window below. */
const MODEL_PICKER_BOX = { left: 300, top: 440, width: 120, height: 24 };
const CHAT_WINDOW_BOX = { left: 100, top: 100, width: 500, height: 400 };

const VIEWPORT = { width: 1200, height: 800 };

/** An element the shell draws at ``box``, found by its marker ``attribute`` holding ``value``. */
function shellElement(attribute: string, value: string, box: Box): HTMLElement {
  const element = document.createElement("div");
  element.setAttribute(attribute, value);
  element.getBoundingClientRect = () => box as DOMRect;
  return element;
}

interface MountOptions {
  /** Records where a link went. */
  readonly openLink?: (url: string) => void;
  /** Where the shell's markers are looked up; the document by default. */
  readonly root?: ParentNode;
  readonly avatarWindowId?: string | null;
  readonly pageTargets?: PageTargets;
  readonly chrome?: ChromeTargets;
}

/** Mount the ring and the card over the tour, which draw nothing once the tour is idle. */
function mountCard(tour: TourController, options: MountOptions = {}): void {
  const {
    openLink = () => undefined,
    root = document,
    avatarWindowId = null,
    pageTargets = fakePageTargets(),
    chrome = fakeChrome(),
  } = options;
  mountView(() =>
    tour.getState().phase === "idle"
      ? null
      : [
          m(TourRing, { tour, avatarWindowId, pageTargets, root }),
          m(TourCard, { tour, avatarWindowId, pageTargets, chrome, openLink, root, viewport: VIEWPORT }),
        ],
  );
}

function card(): HTMLElement | null {
  return document.querySelector("[data-tour-card], [data-tour-badge], [data-tour-paused], [data-tour-coach]");
}

function press(marker: string): void {
  const button = document.querySelector<HTMLElement>(`[${marker}]`);
  expect(button, marker).not.toBeNull();
  button?.click();
  m.redraw.sync();
}

describe("TourCard", () => {
  it("shows each card's words, its link and picture when it has them, and the footer's verbs and count", () => {
    const { tour } = controller();
    tour.start();
    const opened: string[] = [];
    mountCard(tour, { openLink: (url) => opened.push(url) });
    expect(card()?.getAttribute("data-tour-card")).toBe("a");
    expect(card()?.textContent).toContain("Hello there.");
    expect(card()?.querySelector("img")).toBeNull();
    expect(document.querySelector("[data-tour-exit]")?.textContent).toBe("Exit");
    expect(document.querySelector("[data-tour-back]")).toBeNull();
    expect(document.querySelector("[data-tour-count]")?.textContent).toBe("1 of 3");
    expect(document.querySelector("[data-tour-next]")?.textContent).toBe("Next");

    press("data-tour-next");
    expect(card()?.getAttribute("data-tour-card")).toBe("b");
    expect(document.querySelector("[data-tour-count]")?.textContent).toBe("2 of 3");
    const link = document.querySelector<HTMLElement>("[data-tour-link]");
    expect(link?.getAttribute("href")).toBe("https://example.com/discord");
    // The link sits in a row of its own, in the middle of the card.
    expect(link?.parentElement?.classList.contains("justify-center")).toBe(true);
    // A plain click goes through the shell's link routing; a modified click is left to the browser.
    link?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }));
    link?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0, metaKey: true }));
    expect(opened).toEqual(["https://example.com/discord"]);
    expect(document.querySelector("[data-tour-back]")?.textContent).toBe("Back");

    press("data-tour-next");
    expect(card()?.getAttribute("data-tour-card")).toBe("c");
    // The picture keeps its shape before it loads, so the card does not jump when it does.
    const picture = document.querySelector<HTMLElement>("[data-tour-card] img[alt='devices']");
    expect(picture?.style.aspectRatio).toBe("2 / 1");
    expect(document.querySelector("[data-tour-count]")?.textContent).toBe("3 of 3");
    expect([...document.querySelectorAll("[data-tour-card] li")].map((item) => item.textContent)).toEqual([
      "Laptops",
      "Phones",
    ]);
    expect(document.querySelector("[data-tour-next]")?.textContent).toBe("Done");
    press("data-tour-back");
    expect(card()?.getAttribute("data-tour-card")).toBe("b");
  });

  it("is hidden until measured, placed where it belongs without a slide, and slides from one place to the next", () => {
    const { tour } = controller();
    tour.start();
    mountCard(tour);
    expect(card()?.classList.contains("invisible")).toBe(true);

    m.redraw.sync();
    expect(card()?.classList.contains("invisible")).toBe(false);
    expect(card()?.className).not.toContain("transition-");

    press("data-tour-next");
    expect(card()?.className).toContain("motion-safe:transition-[left,top]");
  });

  it("is placed by the height of what it shows now, in the same draw that shows it", () => {
    const { tour } = controller();
    tour.start();
    tour.next();
    mountCard(tour);
    const box = card();
    // jsdom lays nothing out: here the box is 50px tall for each paragraph and bullet it shows, so the last card (a
    // paragraph and two bullets) is taller than the one before it (a paragraph).
    Object.defineProperty(box, "offsetHeight", { get: () => 50 * (box?.querySelectorAll("p, li").length ?? 0) });
    m.redraw.sync();

    // Not through ``press``: the controller's own draw is the only one, with no second draw to correct a place
    // worked out from the height of the card before.
    document.querySelector<HTMLElement>("[data-tour-next]")?.click();

    // The last card points at the launcher, which is not drawn here, and there is no avatar to speak from either, so
    // it stands in the bottom-left corner: its bottom at the viewport's bottom edge, less the margin.
    expect(card()?.getAttribute("data-tour-card")).toBe("c");
    expect(box?.style.top).toBe(`${800 - 12 - 3 * 50}px`);
  });

  it("speaks from the avatar as a speech bubble, its arrow's tail at the avatar", () => {
    const { tour } = controller();
    const root = document.createElement("div");
    root.append(shellElement("data-pinned-entry", "chat", { left: 1100, top: 700, width: 72, height: 72 }));
    tour.start();
    mountCard(tour, { root });
    // jsdom lays nothing out: the card is given a height, which leaves it no room below the avatar. The first draw
    // measures it, the next draws the arrow for that height.
    Object.defineProperty(card(), "offsetHeight", { get: () => 160 });
    m.redraw.sync();
    m.redraw.sync();
    expect(card()?.getAttribute("data-tour-card")).toBe("a");
    // The avatar sits at the bottom of the desktop, so the card stands above it with its arrow on its bottom edge.
    expect(card()?.querySelector("[data-tour-arrow]")?.getAttribute("data-tour-arrow")).toBe("above");
    expect(document.querySelector("[data-tour-ring]")).toBeNull();
  });

  it("rings the chat's window until its page says where the control is, then rings the control", () => {
    const { tour } = controller(CARDS_ABOUT_THE_CHAT);
    const root = document.createElement("div");
    root.append(shellElement("data-window-id", "chat-window", CHAT_WINDOW_BOX));
    const pageTargets = fakePageTargets();
    tour.start();
    mountCard(tour, { root, avatarWindowId: "chat-window", pageTargets });
    expect(pageTargets.asked).toEqual(["model-picker"]);
    let ring = document.querySelector<HTMLElement>("[data-tour-ring]");
    expect(ring?.getAttribute("data-tour-ring")).toBe("window");
    // The window's own box: the stylesheet draws the band just outside it.
    expect([ring?.style.left, ring?.style.top, ring?.style.width, ring?.style.height]).toEqual([
      "100px",
      "100px",
      "500px",
      "400px",
    ]);
    // The card sits to the window's right, arrow at it.
    expect(card()?.style.left).toBe(`${100 + 500 + 12}px`);
    expect(card()?.querySelector("[data-tour-arrow]")?.getAttribute("data-tour-arrow")).toBe("right");

    pageTargets.boxes.set("model-picker", MODEL_PICKER_BOX);
    m.redraw.sync();
    ring = document.querySelector<HTMLElement>("[data-tour-ring]");
    expect(ring?.getAttribute("data-tour-ring")).toBe("model-picker");
    // The control's box, a pixel clear of it all round.
    expect([ring?.style.left, ring?.style.top, ring?.style.width, ring?.style.height]).toEqual([
      "299px",
      "439px",
      "122px",
      "26px",
    ]);
    // The card stands below the control, centred on it, arrow up at it.
    expect(card()?.style.top).toBe(`${440 + 24 + 12}px`);
    expect(card()?.style.left).toBe(`${360 - 180}px`);
    expect(card()?.querySelector("[data-tour-arrow]")?.getAttribute("data-tour-arrow")).toBe("below");

    // The next card is about another control, which the card asks the page for at once.
    press("data-tour-next");
    expect(card()?.getAttribute("data-tour-card")).toBe("connect");
    expect(pageTargets.asked).toEqual(["model-picker", "composer-plus"]);
    expect(document.querySelector("[data-tour-ring]")?.getAttribute("data-tour-ring")).toBe("window");

    press("data-tour-next");
    expect(card()?.getAttribute("data-tour-card")).toBe("a");
    expect(document.querySelector("[data-tour-ring]")).toBeNull();
  });

  it("asks the chat's page again on every follow tick while a card about one of its controls is up", () => {
    vi.useFakeTimers();
    const { tour } = controller(CARDS_ABOUT_THE_CHAT);
    const pageTargets = fakePageTargets();
    tour.start();
    mountCard(tour, { pageTargets });
    expect(pageTargets.asked).toEqual(["model-picker"]);
    vi.advanceTimersByTime(400);
    expect(pageTargets.asked).toEqual(["model-picker", "model-picker"]);

    // A card about no control of the chat's asks nothing.
    tour.next();
    tour.next();
    const asked = pageTargets.asked.length;
    vi.advanceTimersByTime(800);
    expect(card()?.getAttribute("data-tour-card")).toBe("a");
    expect(pageTargets.asked).toHaveLength(asked);
  });

  it("asks the chrome where each of its controls is as the card comes up and on every follow tick", () => {
    vi.useFakeTimers();
    const { tour } = controller();
    const chrome = fakeChrome();
    tour.start();
    mountCard(tour, { chrome });
    // Every control, though the first card is about none, so that a card about one knows where it is when it comes.
    const everyControl = ["workspace-switcher", "permissions", "settings", "share", "help"];
    expect(chrome.asked).toEqual(everyControl);
    vi.advanceTimersByTime(400);
    expect(chrome.asked).toEqual([...everyControl, ...everyControl]);
    // The chrome's window resized moves the controls at its bar's right end.
    window.dispatchEvent(new Event("resize"));
    expect(chrome.asked).toHaveLength(3 * everyControl.length);
  });

  it("stands a card about a control of the chrome under it, where the chrome says it is once it has said", () => {
    const { tour } = controller();
    const chrome = fakeChrome();
    tour.start();
    tour.next();
    mountCard(tour, { chrome });
    // The fake tour's chrome card is about Share: until the chrome says, where a Mac's title bar puts it.
    expect(card()?.getAttribute("data-tour-card")).toBe("b");
    expect(card()?.style.left).toBe(`${1200 - 360 - 12}px`);

    chrome.boxes.set("share", { left: 900, top: -36, width: 72, height: 28 });
    m.redraw.sync();
    expect(card()?.style.left).toBe(`${936 - 180}px`);
    expect(card()?.style.top).toBe("12px");
    expect(card()?.querySelector("[data-tour-arrow]")?.getAttribute("data-tour-arrow")).toBe("below");
  });

  it("draws no ring while neither the chat's control nor its window is on screen", () => {
    const { tour } = controller(CARDS_ABOUT_THE_CHAT);
    tour.start();
    mountCard(tour, { root: document.createElement("div"), avatarWindowId: "chat-window" });
    expect(card()?.getAttribute("data-tour-card")).toBe("models");
    expect(document.querySelector("[data-tour-ring]")).toBeNull();
  });

  it("leaves the exit badge on Exit, which Got it dismisses", () => {
    const { tour, highlights } = controller();
    tour.start();
    tour.next();
    mountCard(tour);
    press("data-tour-exit");
    expect(card()?.hasAttribute("data-tour-badge")).toBe(true);
    // It names the launcher by the words its field shows, and the row that runs the tour by its label.
    expect(card()?.textContent).toContain(
      "You can take the tour again any time: click “Open an app or send a message” at the bottom of the screen and " +
        "choose Show me around.",
    );
    expect(highlights).toEqual(["share", null]);
    press("data-tour-next");
    expect(card()).toBeNull();
  });

  it("shows the pause notice after the agent's reply interrupted a card, which OK dismisses", () => {
    const { tour } = controller();
    tour.start();
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    mountCard(tour);
    expect(card()?.getAttribute("data-tour-card")).toBe("a");
    press("data-tour-next");
    expect(card()?.hasAttribute("data-tour-paused")).toBe(true);
    for (const paragraph of TOUR_PAUSED_TEXT.split("\n\n")) expect(card()?.textContent).toContain(paragraph);
    expect(card()?.querySelectorAll("p").length).toBe(2);
    expect(document.querySelector("[data-tour-exit]")).toBeNull();
    press("data-tour-next");
    expect(card()).toBeNull();
  });

  it("draws the words a card's text puts between asterisk pairs in bold, and the rest plain", () => {
    const { tour } = controller();
    tour.showCoachCard("**Just ask!** Any time.\n\nSee your **settings** as well.", { chromeAnchor: "permissions" });
    mountCard(tour);
    const paragraphs = [...(card()?.querySelectorAll("p") ?? [])];
    expect(paragraphs.map((paragraph) => paragraph.textContent)).toEqual([
      "Just ask! Any time.",
      "See your settings as well.",
    ]);
    expect(
      paragraphs.map((paragraph) => [...paragraph.querySelectorAll("strong")].map((run) => run.textContent)),
    ).toEqual([["Just ask!"], ["settings"]]);
  });

  it("shows a page's coach card as its words and one button, which Got it dismisses and clears the ring", () => {
    const { tour, highlights } = controller();
    tour.showCoachCard("Your connections live here.\n\nAsk me to connect any of them.", {
      chromeAnchor: "permissions",
    });
    mountCard(tour);
    expect(card()?.getAttribute("data-tour-coach")).toBe("permissions");
    expect(card()?.hasAttribute("data-tour-card")).toBe(false);
    expect([...(card()?.querySelectorAll("p") ?? [])].map((paragraph) => paragraph.textContent)).toEqual([
      "Your connections live here.",
      "Ask me to connect any of them.",
    ]);
    // One button, and none of a tour card's verbs.
    expect(card()?.querySelectorAll("button")).toHaveLength(1);
    expect(document.querySelector("[data-tour-next]")?.textContent).toBe("Got it");
    expect(document.querySelector("[data-tour-exit]")).toBeNull();
    expect(document.querySelector("[data-tour-back]")).toBeNull();
    // Under the title bar's Settings, which holds a workspace's permissions, held inside the viewport, arrow up.
    expect(card()?.style.top).toBe("12px");
    expect(card()?.style.left).toBe("828px");
    expect(card()?.querySelector("[data-tour-arrow]")?.getAttribute("data-tour-arrow")).toBe("below");
    expect(highlights).toEqual(["permissions"]);

    press("data-tour-next");
    expect(card()).toBeNull();
    expect(highlights).toEqual(["permissions", null]);
  });

  it("shows a coach card at the avatar with its one button, and no control of the chrome ringed", () => {
    const { tour, highlights } = controller();
    tour.showCoachCard("Tell me what to build.", { target: "avatar" });
    mountCard(tour);
    expect(card()?.getAttribute("data-tour-coach")).toBe("avatar");
    expect(card()?.textContent).toContain("Tell me what to build.");
    expect(card()?.querySelectorAll("button")).toHaveLength(1);
    expect(document.querySelector("[data-tour-next]")?.textContent).toBe("Got it");
    // No avatar is drawn here, so it stands in the bottom-left corner with no arrow.
    expect(card()?.querySelector("[data-tour-arrow]")).toBeNull();
    expect(highlights).toEqual([]);

    press("data-tour-next");
    expect(card()).toBeNull();
  });

  it("shows a coach card asked for over the tour's last card in that card's place", () => {
    const { tour } = controller();
    tour.start();
    tour.next();
    tour.next();
    mountCard(tour);
    expect(card()?.getAttribute("data-tour-card")).toBe("c");

    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });

    expect(card()?.getAttribute("data-tour-coach")).toBe("permissions");
    expect(card()?.hasAttribute("data-tour-card")).toBe(false);
    expect(document.querySelector("[data-tour-exit]")).toBeNull();
  });
});

const CARD_SIZE = { width: 360, height: 120 };
/** The avatar's box, and where a card of ``CARD_SIZE`` it says goes: above it, as the viewport's bottom leaves no
 *  room below it, held inside the viewport's left edge, its arrow at the avatar's middle. */
const AVATAR_BOX = { left: 24, top: 680, width: 72, height: 72 };
const BY_THE_AVATAR = { left: 12, top: 680 - 12 - 120, arrow: { side: "above", offset: 24 + 36 - 12 } };

/** A root holding the avatar and ``others``, as the shell draws them. */
function rootWithTheAvatar(...others: HTMLElement[]): HTMLElement {
  const root = document.createElement("div");
  root.append(shellElement("data-pinned-entry", "chat", AVATAR_BOX), ...others);
  return root;
}

describe("placeCard", () => {
  it("sits beside the shell's marker a card names, under the chrome for a chrome card, and by the avatar otherwise", () => {
    const root = rootWithTheAvatar(
      shellElement("data-launcher-field", "", { left: 100, top: 760, width: 300, height: 32 }),
    );
    const lookup = { root, avatarWindowId: null, pageTargets: fakePageTargets(), chrome: fakeChrome() };

    // A card at the launcher stands above the field, centred on it, its arrow down at it.
    expect(placeCard(CARDS[2], CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 250 - 180,
      top: 760 - 12 - 120,
      arrow: { side: "above", offset: 180 },
    });
    // The fake tour's chrome card is about Share, at the bar's right end: the card is held inside the viewport, its
    // arrow still under Share.
    expect(placeCard(CARDS[1], CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 1200 - 360 - 12,
      top: 12,
      arrow: { side: "below", offset: 1200 - 47 - (1200 - 360 - 12) },
    });
    // Off a Mac, the chrome's own window buttons stand at the right of Share.
    expect(placeCard(CARDS[1], CARD_SIZE, { ...lookup, chrome: fakeChrome(false) }, VIEWPORT)).toEqual({
      left: 1200 - 360 - 12,
      top: 12,
      arrow: { side: "below", offset: 1200 - 47 - 112 - (1200 - 360 - 12) },
    });
    expect(placeCard(CARDS[0], CARD_SIZE, lookup, VIEWPORT)).toEqual(BY_THE_AVATAR);
    // The badge stands where a card at the launcher does; the pause notice is said by the avatar.
    expect(placeCard("badge", CARD_SIZE, lookup, VIEWPORT)).toEqual(placeCard(CARDS[2], CARD_SIZE, lookup, VIEWPORT));
    expect(placeCard("paused", CARD_SIZE, lookup, VIEWPORT)).toEqual(BY_THE_AVATAR);
    // A coach card sits under the control of the title bar it names, wherever the shell's own markers are: in the
    // top-left corner, with no arrow, for the workspace switcher of a chrome that has not said where it is, since its
    // place follows the account's name.
    expect(placeCard({ coachPlace: { chromeAnchor: "workspace-switcher" } }, CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 12,
      top: 12,
      arrow: null,
    });
    expect(placeCard({ coachPlace: { chromeAnchor: "permissions" } }, CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 1200 - 360 - 12,
      top: 12,
      arrow: { side: "below", offset: 1200 - 108 - (1200 - 360 - 12) },
    });
    // A coach card at the avatar is said by it as the tour's own avatar cards are.
    expect(placeCard({ coachPlace: { target: "avatar" } }, CARD_SIZE, lookup, VIEWPORT)).toEqual(BY_THE_AVATAR);
  });

  it("stands under a control of the chrome where the chrome says it is, and in the corner when it shows none", () => {
    const chrome = fakeChrome();
    const lookup = { root: rootWithTheAvatar(), avatarWindowId: null, pageTargets: fakePageTargets(), chrome };

    chrome.boxes.set("workspace-switcher", { left: 150, top: -36, width: 150, height: 28 });
    expect(placeCard({ coachPlace: { chromeAnchor: "workspace-switcher" } }, CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 225 - 180,
      top: 12,
      arrow: { side: "below", offset: 180 },
    });
    // What the chrome says wins over where its layout would put the control.
    chrome.boxes.set("share", { left: 900, top: -36, width: 72, height: 28 });
    expect(placeCard(CARDS[1], CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 936 - 180,
      top: 12,
      arrow: { side: "below", offset: 180 },
    });
    chrome.boxes.set("share", null);
    expect(placeCard(CARDS[1], CARD_SIZE, lookup, VIEWPORT)).toEqual({ left: 12, top: 12, arrow: null });
  });

  it("sits beside a control of the chat where its page says it is, beside the chat's window until it says", () => {
    const root = rootWithTheAvatar(shellElement("data-window-id", "chat-window", CHAT_WINDOW_BOX));
    const pageTargets = fakePageTargets();
    const lookup = { root, avatarWindowId: "chat-window", pageTargets, chrome: fakeChrome() };
    const modelsCard = CARDS_ABOUT_THE_CHAT[0];

    expect(placeCard(modelsCard, CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 100 + 500 + 12,
      top: 100 + 200 - 60,
      arrow: { side: "right", offset: 60 },
    });
    expect(placeCard(modelsCard, CARD_SIZE, { ...lookup, avatarWindowId: null }, VIEWPORT)).toEqual(BY_THE_AVATAR);
    expect(placeCard(modelsCard, CARD_SIZE, { ...lookup, avatarWindowId: "another-window" }, VIEWPORT)).toEqual(
      BY_THE_AVATAR,
    );

    pageTargets.boxes.set("model-picker", MODEL_PICKER_BOX);
    expect(placeCard(modelsCard, CARD_SIZE, lookup, VIEWPORT)).toEqual({
      left: 360 - 180,
      top: 440 + 24 + 12,
      arrow: { side: "below", offset: 180 },
    });
  });
});

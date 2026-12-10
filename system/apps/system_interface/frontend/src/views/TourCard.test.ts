// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { TourController } from "../model/tour";
import type { TourCard as TourCardRecord } from "../model/tourCards";
import { TOUR_CARDS, TOUR_EXIT_BADGE_TEXT, TOUR_LAUNCHER_LABEL, TOUR_PAUSED_TEXT } from "../model/tourCards";
import { FAKE_TOUR_CARDS as CARDS, FakeTourApi } from "../testing/fakeTour";
import { LAUNCHER_PLACEHOLDER } from "./LauncherField";
import { TourCard, TourRing, chromeSideOf, placeCard } from "./TourCard";

afterEach(unmountViews);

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

/** The fake tour's cards with a card about the avatar's window first. */
const CARDS_FROM_THE_AVATARS_WINDOW: readonly TourCardRecord[] = [
  { ...CARDS[0], id: "window", text: "Switch models here.", target: "avatar-window" },
  ...CARDS,
];

/** A window of the desktop at ``box``, as the shell draws one. */
function windowElement(id: string, box: { left: number; top: number; width: number; height: number }): HTMLElement {
  const element = document.createElement("div");
  element.setAttribute("data-window-id", id);
  element.getBoundingClientRect = () => box as DOMRect;
  return element;
}

interface MountOptions {
  /** Records where a link went. */
  readonly openLink?: (url: string) => void;
  /** Where the shell's markers are looked up; the document by default. */
  readonly root?: ParentNode;
  readonly avatarWindowId?: string | null;
}

/** Mount the ring and the card over the tour, which draw nothing once the tour is idle. */
function mountCard(tour: TourController, options: MountOptions = {}): void {
  const { openLink = () => undefined, root = document, avatarWindowId = null } = options;
  mountView(() =>
    tour.getState().phase === "idle"
      ? null
      : [
          m(TourRing, { tour, avatarWindowId, root }),
          m(TourCard, { tour, avatarWindowId, openLink, root, viewport: { width: 1200, height: 800 } }),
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
    // The words alone: no picture of the avatar beside them.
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
    // jsdom lays nothing out: here the box is as tall as its words are long.
    Object.defineProperty(box, "offsetHeight", { get: () => box?.textContent?.length ?? 0 });
    m.redraw.sync();

    press("data-tour-next");

    // The last card points at the launcher, which is not drawn here, so it pops out of the avatar's place: its
    // bottom at the viewport's bottom edge, less the margin.
    expect(card()?.getAttribute("data-tour-card")).toBe("c");
    expect(box?.style.top).toBe(`${800 - 12 - (box?.textContent?.length ?? 0)}px`);
  });

  it("rings the avatar's window beside a card about it, and nothing beside any other card", () => {
    const { tour } = controller(CARDS_FROM_THE_AVATARS_WINDOW);
    const root = document.createElement("div");
    root.append(windowElement("chat-window", { left: 100, top: 100, width: 500, height: 400 }));
    tour.start();
    mountCard(tour, { root, avatarWindowId: "chat-window" });
    const ring = document.querySelector<HTMLElement>("[data-tour-ring]");
    expect(ring?.getAttribute("data-tour-ring")).toBe("avatar-window");
    // The window's box, out by a gap all round.
    expect([ring?.style.left, ring?.style.top, ring?.style.width, ring?.style.height]).toEqual([
      "96px",
      "96px",
      "508px",
      "408px",
    ]);
    // The card sits to the window's right, arrow at it.
    expect(card()?.style.left).toBe(`${100 + 500 + 12}px`);
    expect(card()?.querySelector(".tour-arrow")).not.toBeNull();

    press("data-tour-next");
    expect(card()?.getAttribute("data-tour-card")).toBe("a");
    expect(document.querySelector("[data-tour-ring]")).toBeNull();
  });

  it("draws no ring while the avatar's window is not on screen", () => {
    const { tour } = controller(CARDS_FROM_THE_AVATARS_WINDOW);
    tour.start();
    mountCard(tour, { root: document.createElement("div"), avatarWindowId: "chat-window" });
    expect(card()?.getAttribute("data-tour-card")).toBe("window");
    expect(document.querySelector("[data-tour-ring]")).toBeNull();
  });

  it("leaves the exit badge on Exit, which Got it dismisses", () => {
    const { tour, highlights } = controller();
    tour.start();
    tour.next();
    mountCard(tour);
    press("data-tour-exit");
    expect(card()?.hasAttribute("data-tour-badge")).toBe(true);
    expect(card()?.textContent).toContain(TOUR_EXIT_BADGE_TEXT);
    expect(highlights).toEqual(["share", null]);
    press("data-tour-next");
    expect(card()).toBeNull();
  });

  it("says how to take the tour again by the words the launcher's field shows and its row's label", () => {
    const takeItAgain = `click “${LAUNCHER_PLACEHOLDER}” at the bottom of the screen and choose ${TOUR_LAUNCHER_LABEL}`;
    expect(TOUR_EXIT_BADGE_TEXT).toContain(takeItAgain);
    expect(TOUR_CARDS[TOUR_CARDS.length - 1].text).toContain(takeItAgain);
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
    // Under the title bar, at the end its control is at (the right, where Settings holds a workspace's
    // permissions), arrow up.
    expect(card()?.style.top).toBe("12px");
    expect(card()?.style.left).toBe("828px");
    expect(card()?.querySelector(".tour-arrow")).not.toBeNull();
    expect(highlights).toEqual(["permissions"]);

    press("data-tour-next");
    expect(card()).toBeNull();
    expect(highlights).toEqual(["permissions", null]);
  });

  it("shows a coach card at the avatar with its one button, no arrow, and no control of the chrome ringed", () => {
    const { tour, highlights } = controller();
    tour.showCoachCard("Tell me what to build.", { target: "avatar" });
    mountCard(tour);
    expect(card()?.getAttribute("data-tour-coach")).toBe("avatar");
    expect(card()?.textContent).toContain("Tell me what to build.");
    expect(card()?.querySelectorAll("button")).toHaveLength(1);
    expect(document.querySelector("[data-tour-next]")?.textContent).toBe("Got it");
    expect(card()?.querySelector(".tour-arrow")).toBeNull();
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

describe("placeCard", () => {
  it("sits beside the shell's marker a card names, under the chrome for a chrome card, and by the avatar otherwise", () => {
    const root = document.createElement("div");
    const launcher = document.createElement("div");
    launcher.setAttribute("data-launcher-field", "");
    launcher.getBoundingClientRect = () => ({ left: 100, top: 760, width: 300, height: 32 }) as DOMRect;
    const avatar = document.createElement("button");
    avatar.setAttribute("data-pinned-entry", "chat");
    avatar.getBoundingClientRect = () => ({ left: 24, top: 680, width: 72, height: 72 }) as DOMRect;
    root.append(launcher, avatar);
    const lookup = { root, avatarWindowId: null };
    const viewport = { width: 1200, height: 800 };
    const size = { width: 360, height: 120 };

    // A card at the launcher sits up and to the right of the field, clear of the taskbar's entries beside the field
    // and of the onboarding checklist above it.
    expect(placeCard(CARDS[2], size, lookup, viewport)).toEqual({
      left: 100 + 300 + 12,
      top: 760 - 12 - 120,
      arrow: null,
    });
    // The fake tour's chrome card is about Share, at the bar's right end.
    expect(placeCard(CARDS[1], size, lookup, viewport)).toEqual({
      left: 1200 - 360 - 12,
      top: 12,
      arrow: { side: "below", offset: 320 },
    });
    expect(placeCard(CARDS[0], size, lookup, viewport)).toEqual({ left: 24 + 72 + 12, top: 680 - 120, arrow: null });
    // The badge stands where a card at the launcher does; the pause notice pops out of the avatar.
    expect(placeCard("badge", size, lookup, viewport)).toEqual(placeCard(CARDS[2], size, lookup, viewport));
    expect(placeCard("paused", size, lookup, viewport)).toEqual({ left: 24 + 72 + 12, top: 680 - 120, arrow: null });
    // A coach card sits under the end of the title bar its control is at, wherever the shell's own markers are.
    expect(placeCard({ coachPlace: { chromeAnchor: "workspace-switcher" } }, size, lookup, viewport)).toEqual({
      left: 160,
      top: 12,
      arrow: { side: "below", offset: 40 },
    });
    expect(placeCard({ coachPlace: { chromeAnchor: "permissions" } }, size, lookup, viewport)).toEqual({
      left: 1200 - 360 - 12,
      top: 12,
      arrow: { side: "below", offset: 320 },
    });
    // A coach card at the avatar pops out of it as the tour's own avatar cards do, with no arrow.
    expect(placeCard({ coachPlace: { target: "avatar" } }, size, lookup, viewport)).toEqual(
      placeCard(CARDS[0], size, lookup, viewport),
    );
    // Only the workspace's name is at the bar's left end; every other control a card names is at its right end.
    expect(chromeSideOf("workspace-switcher")).toBe("left");
    for (const anchor of ["permissions", "settings", "share", "help"] as const) {
      expect(chromeSideOf(anchor), anchor).toBe("right");
    }
  });

  it("sits beside the avatar's window for a card about it, and pops out of the avatar while the window is not drawn", () => {
    const root = document.createElement("div");
    const avatar = document.createElement("button");
    avatar.setAttribute("data-pinned-entry", "chat");
    avatar.getBoundingClientRect = () => ({ left: 24, top: 680, width: 72, height: 72 }) as DOMRect;
    root.append(avatar, windowElement("chat-window", { left: 100, top: 100, width: 500, height: 400 }));
    const viewport = { width: 1200, height: 800 };
    const size = { width: 360, height: 120 };
    const windowCard = CARDS_FROM_THE_AVATARS_WINDOW[0];

    expect(placeCard(windowCard, size, { root, avatarWindowId: "chat-window" }, viewport)).toEqual({
      left: 100 + 500 + 12,
      top: 100 + 200 - 60,
      arrow: { side: "right", offset: 60 },
    });
    const byTheAvatar = { left: 24 + 72 + 12, top: 680 - 120, arrow: null };
    expect(placeCard(windowCard, size, { root, avatarWindowId: null }, viewport)).toEqual(byTheAvatar);
    expect(placeCard(windowCard, size, { root, avatarWindowId: "another-window" }, viewport)).toEqual(byTheAvatar);
  });
});

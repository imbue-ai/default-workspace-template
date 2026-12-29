// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { hasSeenLoungeHint, markLoungeHintSeen, resetLoungeHintsForTests } from "../models/loungeHints";
import { LOUNGE_ROW_HINT_TEXT, makeLoungeRowHint } from "./loungeHints";
import type { LoungeRowHint } from "./loungeHints";
import { NEW_CHAT_COACH_TEXT, showNewChatCoachMark } from "./newChatCoachMark";

const LOUNGE_ID = "room-lounge";

/** What the root would tell the hint, for a test to change between draws. */
interface RootState {
  loungeChatId: string | null;
  shownChatId: string | null;
  isRootInView: boolean;
}

let state: RootState;

function makeHint(): LoungeRowHint {
  return makeLoungeRowHint({
    loungeChatId: () => state.loungeChatId,
    shownChatId: () => state.shownChatId,
    isRootInView: () => state.isRootInView,
  });
}

/** A draw of the root, and the turns the hint takes to find its row at rest. */
async function draw(hint: LoungeRowHint): Promise<void> {
  hint.afterDraw();
  for (let turn = 0; turn < 6; turn++) await Promise.resolve();
}

function mountRow(chatId: string, parent: HTMLElement = document.body): HTMLButtonElement {
  const row = document.createElement("button");
  row.className = "chat-rail-row";
  row.dataset.chatId = chatId;
  parent.appendChild(row);
  return row;
}

function mountNewChatButton(parent: HTMLElement = document.body): HTMLButtonElement {
  const button = document.createElement("button");
  button.className = "chat-rail-new";
  parent.appendChild(button);
  return button;
}

function hintTexts(): (string | null)[] {
  return [...document.querySelectorAll(".coach-mark-text")].map((text) => text.textContent);
}

function pressGotIt(): void {
  document.querySelector<HTMLElement>(".coach-mark-dismiss")?.click();
}

let scrolledIntoView: ReturnType<typeof vi.fn>;

beforeEach(() => {
  window.localStorage.clear();
  resetLoungeHintsForTests();
  state = { loungeChatId: LOUNGE_ID, shownChatId: "agent-main", isRootInView: true };
  // jsdom has no scrollIntoView; the hint must never call it.
  scrolledIntoView = vi.fn();
  Element.prototype.scrollIntoView = scrolledIntoView as unknown as Element["scrollIntoView"];
});

afterEach(() => {
  pressGotIt();
  document.body.replaceChildren();
});

describe("the hint at the Lounge's row", () => {
  it("points at the row and records that this browser has seen it", async () => {
    mountRow("agent-main");
    mountRow(LOUNGE_ID);

    await draw(makeHint());

    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);
    expect(LOUNGE_ROW_HINT_TEXT).toBe(
      "The Lounge is a room for chatting with the other people in this workspace. " +
        "Messages here don't go to an agent unless you @mention one.",
    );
    expect(hasSeenLoungeHint("row")).toBe(true);
    // The hint at the composer is the Lounge's own page's to show.
    expect(hasSeenLoungeHint("composer")).toBe(false);
  });

  it("leaves a row below what the list shows alone, never scrolling to it, until it is in view", async () => {
    const list = document.createElement("div");
    list.className = "chat-rail-list";
    document.body.appendChild(list);
    const loungeRow = mountRow(LOUNGE_ID, list);
    list.getBoundingClientRect = () => new DOMRect(0, 50, 300, 500);
    // Half of the row is below the list's edge.
    loungeRow.getBoundingClientRect = () => new DOMRect(0, 530, 300, 40);
    const hint = makeHint();

    await draw(hint);
    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("row")).toBe(false);

    // The user scrolled to the end of the list.
    loungeRow.getBoundingClientRect = () => new DOMRect(0, 510, 300, 40);
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(true);
    expect(scrolledIntoView).not.toHaveBeenCalled();
  });

  it("shows once, on this root or the next one this browser loads", async () => {
    mountRow(LOUNGE_ID);
    const hint = makeHint();
    await draw(hint);
    await draw(hint);
    expect(hintTexts()).toHaveLength(1);

    pressGotIt();
    await draw(hint);
    expect(hintTexts()).toEqual([]);

    resetLoungeHintsForTests();
    await draw(makeHint());
    expect(hintTexts()).toEqual([]);
  });

  it("goes when the row is clicked", async () => {
    const loungeRow = mountRow(LOUNGE_ID);
    await draw(makeHint());

    loungeRow.click();

    expect(hintTexts()).toEqual([]);
  });

  it("shows nothing in a workspace with no Lounge", async () => {
    state.loungeChatId = null;
    mountRow("agent-main");

    await draw(makeHint());

    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("row")).toBe(false);
  });

  it("waits for the root to be in view, recording nothing until it is shown", async () => {
    state.isRootInView = false;
    mountRow(LOUNGE_ID);
    const hint = makeHint();

    await draw(hint);
    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("row")).toBe(false);

    state.isRootInView = true;
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(true);
  });

  it("waits for the phone layout's drawer to be opened, which it does not open itself", async () => {
    // The phone layout draws no rail: the row exists only while the drawer is open.
    const hint = makeHint();
    await draw(hint);
    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("row")).toBe(false);

    const drawer = document.createElement("div");
    document.body.appendChild(drawer);
    mountRow(LOUNGE_ID, drawer);
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);
  });

  it("waits for the drawer's slide to end, and shows nothing when the drawer closed meanwhile", async () => {
    const drawer = document.createElement("div");
    document.body.appendChild(drawer);
    const loungeRow = mountRow(LOUNGE_ID, drawer);
    let endSlide: () => void = () => undefined;
    drawer.getAnimations = () => [
      { finished: new Promise<void>((resolve) => (endSlide = resolve)) } as unknown as Animation,
    ];
    loungeRow.getAnimations = () => [];
    const hint = makeHint();

    await draw(hint);
    // A draw while the drawer slides starts no second wait.
    await draw(hint);
    expect(hintTexts()).toEqual([]);

    drawer.remove();
    endSlide();
    await draw(hint);
    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("row")).toBe(false);

    // Opened again, at rest: shown now.
    drawer.getAnimations = () => [];
    document.body.appendChild(drawer);
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(true);
  });

  it("leaves a Lounge that is on screen to its own page's hint", async () => {
    state.shownChatId = LOUNGE_ID;
    mountRow(LOUNGE_ID);
    const hint = makeHint();

    await draw(hint);
    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("row")).toBe(false);

    // The Lounge's page showed its hint, which records this one too: nothing is owed once another chat is picked.
    markLoungeHintSeen("composer");
    markLoungeHintSeen("row");
    state.shownChatId = "agent-main";
    await draw(hint);
    expect(hintTexts()).toEqual([]);
  });

  it("comes down when the Lounge comes on screen some other way than by its row", async () => {
    mountRow(LOUNGE_ID);
    const hint = makeHint();
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);

    state.shownChatId = LOUNGE_ID;
    await draw(hint);

    expect(hintTexts()).toEqual([]);
  });

  it("does not take the New chat coach mark's place, and shows once that one is gone", async () => {
    mountNewChatButton();
    mountRow(LOUNGE_ID);
    await showNewChatCoachMark(() => undefined);
    const hint = makeHint();

    await draw(hint);
    expect(hintTexts()).toEqual([NEW_CHAT_COACH_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(false);

    pressGotIt();
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(true);
  });

  it("waits for a New chat coach mark that is on its way to the drawer it opened", async () => {
    // The phone layout: the ask opens the drawer and draws the root before the mark is placed at its button.
    const hint = makeHint();
    const revealList = (): void => {
      const drawer = document.createElement("div");
      document.body.appendChild(drawer);
      mountNewChatButton(drawer);
      mountRow(LOUNGE_ID, drawer);
      hint.afterDraw();
    };

    await showNewChatCoachMark(revealList);
    await draw(hint);
    expect(hintTexts()).toEqual([NEW_CHAT_COACH_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(false);

    pressGotIt();
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(true);
  });

  it("waits for a New chat coach mark asked for while its own row's drawer still slides", async () => {
    const drawer = document.createElement("div");
    document.body.appendChild(drawer);
    mountNewChatButton(drawer);
    mountRow(LOUNGE_ID, drawer);
    // One slide, which both marks wait for.
    let endSlide: () => void = () => undefined;
    const slide = { finished: new Promise<void>((resolve) => (endSlide = resolve)) } as unknown as Animation;
    drawer.getAnimations = () => [slide];
    const hint = makeHint();
    await draw(hint);

    const asked = showNewChatCoachMark(() => undefined);
    endSlide();
    await asked;
    await draw(hint);

    expect(hintTexts()).toEqual([NEW_CHAT_COACH_TEXT]);
    expect(hasSeenLoungeHint("row")).toBe(false);
  });

  it("gives way to a New chat coach mark asked for while it is up, having been seen", async () => {
    mountNewChatButton();
    mountRow(LOUNGE_ID);
    const hint = makeHint();
    await draw(hint);
    expect(hintTexts()).toEqual([LOUNGE_ROW_HINT_TEXT]);

    await showNewChatCoachMark(() => undefined);
    await draw(hint);
    expect(hintTexts()).toEqual([NEW_CHAT_COACH_TEXT]);

    pressGotIt();
    await draw(hint);
    expect(hintTexts()).toEqual([]);
  });
});

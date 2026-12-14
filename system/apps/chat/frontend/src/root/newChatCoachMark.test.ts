// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  NEW_CHAT_COACH_TEXT,
  NEW_CHAT_PULSE_CLASS,
  isNewChatCoachMarkOnItsWay,
  makeNewChatPointerAsk,
  showNewChatCoachMark,
} from "./newChatCoachMark";

function newChatButton(): HTMLButtonElement {
  const button = document.createElement("button");
  button.className = "chat-rail-new";
  return button;
}

function bubble(): HTMLElement | null {
  return document.querySelector<HTMLElement>(".coach-mark");
}

afterEach(() => {
  document.querySelector<HTMLElement>(".coach-mark-dismiss")?.click();
  document.body.replaceChildren();
});

describe("the coach mark at the New chat button", () => {
  it("points at the rail's button, which pulses until Got it is pressed", async () => {
    const button = newChatButton();
    document.body.appendChild(button);
    const revealList = vi.fn();

    await showNewChatCoachMark(revealList);

    expect(revealList).toHaveBeenCalledTimes(1);
    expect(bubble()?.querySelector(".coach-mark-text")?.textContent).toBe(NEW_CHAT_COACH_TEXT);
    expect(NEW_CHAT_COACH_TEXT).toBe(
      "Start a new chat here any time. Each chat has its own agent, so several can work for you at once.",
    );
    expect(button.classList.contains(NEW_CHAT_PULSE_CLASS)).toBe(true);

    document.querySelector<HTMLElement>(".coach-mark-dismiss")?.click();

    expect(bubble()).toBeNull();
    expect(button.classList.contains(NEW_CHAT_PULSE_CLASS)).toBe(false);
  });

  it("goes when the button itself is clicked", async () => {
    const button = newChatButton();
    document.body.appendChild(button);
    await showNewChatCoachMark(() => undefined);

    button.click();

    expect(bubble()).toBeNull();
    expect(button.classList.contains(NEW_CHAT_PULSE_CLASS)).toBe(false);
  });

  it("opens the phone layout's drawer first, and points at the button the drawer holds", async () => {
    // The phone layout draws no rail: the button exists only once the drawer is open.
    const drawerButton = newChatButton();
    const revealList = vi.fn(() => {
      const drawer = document.createElement("div");
      drawer.className = "chat-drawer-panel";
      drawer.appendChild(drawerButton);
      document.body.appendChild(drawer);
    });

    await showNewChatCoachMark(revealList);

    expect(bubble()).not.toBeNull();
    expect(drawerButton.classList.contains(NEW_CHAT_PULSE_CLASS)).toBe(true);
  });

  it("waits for the drawer's slide to end before it is placed", async () => {
    const drawer = document.createElement("div");
    const button = newChatButton();
    drawer.appendChild(button);
    document.body.appendChild(drawer);
    let endSlide: () => void = () => undefined;
    const slide = { finished: new Promise<void>((resolve) => (endSlide = resolve)) };
    drawer.getAnimations = () => [slide as unknown as Animation];
    button.getAnimations = () => [];

    const shown = showNewChatCoachMark(() => undefined);
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(bubble()).toBeNull();

    endSlide();
    await shown;
    expect(bubble()).not.toBeNull();
  });

  it("is on its way from the ask until it is placed, or until there is no button to place it at", async () => {
    expect(isNewChatCoachMarkOnItsWay()).toBe(false);
    const whileRevealing: boolean[] = [];
    await showNewChatCoachMark(() => whileRevealing.push(isNewChatCoachMarkOnItsWay()));
    expect(whileRevealing).toEqual([true]);
    expect(isNewChatCoachMarkOnItsWay()).toBe(false);

    const button = newChatButton();
    document.body.appendChild(button);
    let endSlide: () => void = () => undefined;
    button.getAnimations = () => [
      { finished: new Promise<void>((resolve) => (endSlide = resolve)) } as unknown as Animation,
    ];
    const shown = showNewChatCoachMark(() => undefined);
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(isNewChatCoachMarkOnItsWay()).toBe(true);

    endSlide();
    await shown;
    expect(bubble()).not.toBeNull();
    expect(isNewChatCoachMarkOnItsWay()).toBe(false);
  });

  it("is not held back by the pulse of a mark already up, which never ends", async () => {
    const button = newChatButton();
    document.body.appendChild(button);
    await showNewChatCoachMark(() => undefined);
    const first = bubble();
    // As a browser reports the pulse: an animation that repeats forever, and so never finishes.
    const pulse = {
      finished: new Promise<void>(() => undefined),
      effect: { getComputedTiming: () => ({ endTime: Infinity }) },
    };
    button.getAnimations = () => [pulse as unknown as Animation];

    void showNewChatCoachMark(() => undefined);
    for (let i = 0; i < 10; i++) await Promise.resolve();

    // Asked for again, the mark takes the first one's place at once, rather than whenever the pulse stops.
    expect(first).not.toBeNull();
    expect(first?.isConnected).toBe(false);
    expect(document.querySelectorAll(".coach-mark")).toHaveLength(1);
    expect(button.classList.contains(NEW_CHAT_PULSE_CLASS)).toBe(true);
  });

  it("shows nothing when the list has no New chat button, or the button went while the drawer slid", async () => {
    await showNewChatCoachMark(() => undefined);
    expect(bubble()).toBeNull();

    const button = newChatButton();
    document.body.appendChild(button);
    let endSlide: () => void = () => undefined;
    button.getAnimations = () => [
      { finished: new Promise<void>((resolve) => (endSlide = resolve)) } as unknown as Animation,
    ];
    const shown = showNewChatCoachMark(() => undefined);
    button.remove();
    endSlide();
    await shown;
    expect(bubble()).toBeNull();
  });
});

describe("the pointer the root's path asks for", () => {
  it("is drawn at once while the root is shown, every time it is asked for", () => {
    const show = vi.fn();
    const pointer = makeNewChatPointerAsk(show);

    pointer.ask(true);
    pointer.ask(true);

    expect(show).toHaveBeenCalledTimes(2);
    // Nothing is owed once it has been drawn.
    pointer.noteShown();
    expect(show).toHaveBeenCalledTimes(2);
  });

  it("waits for the shell to show the root when it is asked for while the root is hidden, and is drawn once", () => {
    const show = vi.fn();
    const pointer = makeNewChatPointerAsk(show);

    pointer.ask(false);
    pointer.ask(false);
    expect(show).not.toHaveBeenCalled();

    pointer.noteShown();
    pointer.noteShown();
    expect(show).toHaveBeenCalledTimes(1);
  });
});

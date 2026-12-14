// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import type { ChecklistItem } from "../models/ChecklistItems";
import { ChecklistPage } from "./ChecklistPage";

afterEach(() => {
  unmountViews();
  window.sessionStorage.clear();
});

const ITEMS: readonly ChecklistItem[] = [
  { id: "tour", label: "Take a quick tour", isDone: true },
  { id: "build_app", label: "Build an app", isDone: false },
  { id: "connect_data", label: "Connect your data", isDone: true },
  { id: "phone_access", label: "Access Studio on mobile", isDone: false },
  { id: "new_chat", label: "Work in parallel", isDone: false },
];

function render(
  items: readonly ChecklistItem[] | null,
  showsCoachMarks = true,
): { root: HTMLElement; picked: string[]; shownDone: string[] } {
  const picked: string[] = [];
  const shownDone: string[] = [];
  const root = mountView(() =>
    m(ChecklistPage, {
      items,
      showsCoachMarks,
      onPick: (item) => picked.push(item.id),
      onItemShownDone: (itemId) => shownDone.push(itemId),
    }),
  );
  return { root, picked, shownDone };
}

function rows(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-checklist-item]"));
}

function labelOf(row: HTMLElement): HTMLElement {
  return row.querySelector("[data-checklist-label]") as HTMLElement;
}

function popping(root: HTMLElement): boolean[] {
  return rows(root).map((row) => row.querySelector(".checklist-check-pop") !== null);
}

function withDone(items: readonly ChecklistItem[], itemId: string): ChecklistItem[] {
  return items.map((item) => (item.id === itemId ? { ...item, isDone: true } : item));
}

describe("the Onboarding checklist page", () => {
  it("lists the items in order with their words, under no heading", () => {
    const { root } = render(ITEMS);

    expect(root.querySelector("h1, h2, h3")).toBeNull();
    expect(rows(root).map((row) => [row.dataset.checklistItem, row.textContent])).toEqual([
      ["tour", "Take a quick tour"],
      ["build_app", "Build an app"],
      ["connect_data", "Connect your data"],
      ["phone_access", "Access Studio on mobile"],
      ["new_chat", "Work in parallel"],
    ]);
  });

  it("says nothing but the items' words", () => {
    const { root } = render(ITEMS);

    expect(root.textContent).toBe(ITEMS.map((item) => item.label).join(""));
  });

  it("checks the done items and crosses off their words, and leaves the others' mark empty and words whole", () => {
    const { root } = render(ITEMS);

    expect(rows(root).map((row) => row.dataset.done)).toEqual(["true", "false", "true", "false", "false"]);
    expect(rows(root).map((row) => row.querySelector("[data-checklist-check] svg") !== null)).toEqual([
      true,
      false,
      true,
      false,
      false,
    ]);
    expect(rows(root).map((row) => labelOf(row).classList.contains("line-through"))).toEqual([
      true,
      false,
      true,
      false,
      false,
    ]);
  });

  it("pops in the check of an item that turns done while the page is open, not of one done when it loaded", () => {
    let items: readonly ChecklistItem[] = ITEMS;
    const root = mountView(() =>
      m(ChecklistPage, { items, showsCoachMarks: true, onPick: () => undefined, onItemShownDone: () => undefined }),
    );
    expect(popping(root)).toEqual([false, false, false, false, false]);

    items = withDone(ITEMS, "build_app");
    m.redraw.sync();

    expect(popping(root)).toEqual([false, true, false, false, false]);
  });

  it("pops in the check of an item that turned done as the page was loaded again", () => {
    render(ITEMS);
    unmountViews();

    const { root } = render(withDone(ITEMS, "build_app"));

    expect(popping(root)).toEqual([false, true, false, false, false]);
  });

  it("does not pop a check again in a page loaded after the pop played to its end", () => {
    let items: readonly ChecklistItem[] = ITEMS;
    const root = mountView(() =>
      m(ChecklistPage, { items, showsCoachMarks: true, onPick: () => undefined, onItemShownDone: () => undefined }),
    );
    items = withDone(ITEMS, "build_app");
    m.redraw.sync();
    root.querySelector(".checklist-check-pop")?.dispatchEvent(new Event("animationend"));
    const poppingWhereThePopPlayed = popping(root);
    unmountViews();

    const { root: loadedAgain } = render(items);

    expect(poppingWhereThePopPlayed).toEqual([false, true, false, false, false]);
    expect(popping(loadedAgain)).toEqual([false, false, false, false, false]);
  });

  it("says once which items it shows done: those done as it loaded, and one that turns done while it is open", () => {
    let items: readonly ChecklistItem[] | null = null;
    const shownDone: string[] = [];
    mountView(() =>
      m(ChecklistPage, {
        items,
        showsCoachMarks: true,
        onPick: () => undefined,
        onItemShownDone: (itemId) => shownDone.push(itemId),
      }),
    );
    expect(shownDone).toEqual([]);

    items = ITEMS;
    m.redraw.sync();
    m.redraw.sync();
    expect(shownDone).toEqual(["tour", "connect_data"]);

    items = withDone(ITEMS, "build_app");
    m.redraw.sync();
    m.redraw.sync();
    expect(shownDone).toEqual(["tour", "connect_data", "build_app"]);
  });

  it("says its done items again in a page loaded again", () => {
    render(ITEMS);
    unmountViews();

    const { shownDone } = render(ITEMS);

    expect(shownDone).toEqual(["tour", "connect_data"]);
  });

  it("shows an item's pointer on a click of its row, done or not, and starts the tour from its row", () => {
    const { root, picked } = render(ITEMS);

    for (const row of rows(root)) row.click();

    expect(rows(root).map((row) => row.tagName)).toEqual(["BUTTON", "BUTTON", "BUTTON", "BUTTON", "BUTTON"]);
    expect(picked).toEqual(["tour", "build_app", "connect_data", "phone_access", "new_chat"]);
  });

  it("lists phone access as a plain row where no chrome draws coach marks", () => {
    const { root, picked } = render(ITEMS, false);

    for (const row of rows(root)) row.click();

    expect(rows(root).map((row) => row.tagName)).toEqual(["BUTTON", "BUTTON", "BUTTON", "DIV", "BUTTON"]);
    expect(picked).toEqual(["tour", "build_app", "connect_data", "new_chat"]);
  });

  it("shows an empty box until the items have been read", () => {
    const { root } = render(null);

    expect(root.querySelector("[data-checklist-content]")).not.toBeNull();
    expect(rows(root)).toEqual([]);
    expect(root.textContent).toBe("");
  });
});

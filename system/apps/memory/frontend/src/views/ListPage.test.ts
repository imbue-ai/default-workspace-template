// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";

import type { MemoryListing } from "../models/api";
import { listingOf, rowOf } from "../testing/records";
import { ListPage, type ListPageAttrs } from "./ListPage";

afterEach(() => unmountViews());

const tea = rowOf({ note_id: "tea", title: "Tea", summary: "Likes green tea", kind: "user" });
const terse = rowOf({ note_id: "terse", title: "Be terse", summary: "No long answers", kind: "feedback" });
const leaf = rowOf({ note_id: "leaf", title: "Leaf", summary: "Prefers loose leaf", kind: "preference" });

/** The list page over ``listing``, its search and filter held as the app holds them, and what its buttons asked. */
function mountList(listing: MemoryListing, query = "", kind: string | null = null) {
  const asked = { adds: 0 };
  const state = { query, kind };
  const attrs = (): ListPageAttrs => ({
    listing,
    query: state.query,
    kind: state.kind,
    onQuery: (value) => (state.query = value),
    onKind: (value) => (state.kind = value),
    onClearSearch: () => {
      state.query = "";
      state.kind = null;
    },
    onAdd: () => (asked.adds += 1),
  });
  const root = mountView(() => m(ListPage, attrs()));
  return { root, asked, state };
}

function rowIds(root: HTMLElement): string[] {
  return [...root.querySelectorAll<HTMLAnchorElement>("a.memory-row")].map((row) => row.getAttribute("href") ?? "");
}

describe("ListPage", () => {
  it("draws one linked row per memory with its summary and type", () => {
    const { root } = mountList(listingOf([tea, terse]));
    expect(rowIds(root)).toEqual(["/notes/tea", "/notes/terse"]);
    const first = root.querySelector("a.memory-row")!;
    expect(first.textContent).toContain("Tea");
    expect(first.textContent).toContain("Likes green tea");
    expect(first.querySelector(".badge")?.textContent).toBe("You");
  });

  it("shows only what the search matches, whatever its case", () => {
    const { root } = mountList(listingOf([tea, terse, leaf]), "TEA");
    expect(rowIds(root)).toEqual(["/notes/tea"]);
  });

  it("types into the search and picks a type with the filter", () => {
    const { root, state } = mountList(listingOf([tea, terse, leaf]));
    const search = root.querySelector<HTMLInputElement>("input[data-search]")!;
    search.value = "tea";
    search.dispatchEvent(new Event("input"));
    expect(state.query).toBe("tea");
    root.querySelector<HTMLButtonElement>('[data-segment="feedback"]')!.click();
    expect(state.kind).toBe("feedback");
    m.redraw.sync();
    root.querySelector<HTMLButtonElement>('[data-segment="all"]')!.click();
    expect(state.kind).toBe(null);
  });

  it("shows a type it does not know by its own name, and finds it under Other", () => {
    const { root } = mountList(listingOf([tea, leaf]), "", "other");
    expect(rowIds(root)).toEqual(["/notes/leaf"]);
    expect(root.querySelector("a.memory-row .badge")?.textContent).toBe("preference");
  });

  it("explains what will appear when there are no memories, and offers to add one", () => {
    const { root, asked } = mountList(listingOf([]));
    const empty = root.querySelector("[data-empty]")!;
    expect(empty.textContent).toContain("No memories yet");
    const add = [...empty.querySelectorAll("button")].find((button) => button.textContent === "Add memory")!;
    add.click();
    expect(asked.adds).toBe(1);
  });

  it("says when nothing matches, and Clear search brings the list back", async () => {
    const { root, state } = mountList(listingOf([tea, terse]), "piano", "user");
    expect(rowIds(root)).toEqual([]);
    const noMatch = root.querySelector("[data-no-match]")!;
    expect(noMatch.textContent).toContain("No memories match");
    [...noMatch.querySelectorAll("button")].find((button) => button.textContent === "Clear search")!.click();
    expect(state).toEqual({ query: "", kind: null });
    m.redraw.sync();
    expect(rowIds(root)).toEqual(["/notes/tea", "/notes/terse"]);
  });

  it("offers no way to add a memory in a preview", () => {
    const { root } = mountList(listingOf([], { is_read_only: true }));
    expect([...root.querySelectorAll("button")].map((button) => button.textContent)).not.toContain("Add memory");
  });
});

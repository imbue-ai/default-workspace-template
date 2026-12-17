// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";

import type { MemoryChangeRow } from "../models/api";
import { changeOf } from "../testing/records";
import { ChangesPage, type ChangesPageAttrs } from "./ChangesPage";

afterEach(() => unmountViews());

function mountChanges(changes: MemoryChangeRow[], patch: Partial<ChangesPageAttrs> = {}) {
  const undos: [string, boolean][] = [];
  const calls = { keeps: 0 };
  const root = mountView(() =>
    m(ChangesPage, {
      listing: { changes },
      isReadOnly: false,
      isBusy: false,
      conflict: null,
      onUndo: (change, isForced) => undos.push([change.change_id, isForced]),
      onKeep: () => (calls.keeps += 1),
      ...patch,
    }),
  );
  return { root, undos, calls };
}

function rows(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>("[data-change]")];
}

function buttonLabels(row: HTMLElement): string[] {
  return [...row.querySelectorAll(":scope > div button")].map((button) => button.textContent ?? "");
}

describe("ChangesPage", () => {
  it("lists the changes newest first, as the server gives them, each saying what it did", () => {
    const { root } = mountChanges([
      changeOf({ change_id: "c3", kind: "deleted", title: "Jazz", changed_at: "2026-03-03T09:00:00+00:00" }),
      changeOf({ change_id: "c2", kind: "changed", title: "Tea", changed_at: "2026-03-02T09:00:00+00:00" }),
      changeOf({ change_id: "c1", kind: "added", title: "Tea", changed_at: "2026-03-01T09:00:00+00:00" }),
    ]);
    expect(rows(root).map((row) => row.getAttribute("data-change"))).toEqual(["c3", "c2", "c1"]);
    expect(rows(root).map((row) => row.querySelector("[data-line]")?.textContent)).toEqual([
      "Deleted memory: Jazz",
      "Updated memory: Tea",
      "Saved to memory: Tea",
    ]);
  });

  it("lists a change no chat could be tied to as not tied to a chat", () => {
    const { root } = mountChanges([changeOf({ chat_id: null })]);
    expect(rows(root)).toHaveLength(1);
    expect(rows(root)[0].textContent).toContain("Not tied to a chat");
    expect(rows(root)[0].querySelector("a[data-chat]")).toBeNull();
  });

  it("links the chat whose agent made the change", () => {
    const { root } = mountChanges([changeOf({ chat_id: "agent-1" })]);
    expect(rows(root)[0].querySelector<HTMLAnchorElement>("a[data-chat]")?.href).toMatch(/\?chat=agent-1$/);
  });

  it("offers Undo for a changed note and the index, Restore for a deleted one, and nothing for an added one", () => {
    const { root, undos } = mountChanges([
      changeOf({ change_id: "changed", kind: "changed", can_undo: true }),
      changeOf({ change_id: "index", kind: "index", title: "", note_id: null, can_undo: true }),
      changeOf({ change_id: "deleted", kind: "deleted", note_id: null, can_undo: true }),
      changeOf({ change_id: "added", kind: "added", can_undo: false }),
    ]);
    expect(rows(root).map(buttonLabels)).toEqual([["Undo"], ["Undo"], ["Restore"], []]);
    expect(rows(root)[1].querySelector("[data-line]")?.textContent).toBe("Updated the memory index");
    rows(root)[2].querySelector<HTMLButtonElement>(":scope > div button")!.click();
    expect(undos).toEqual([["deleted", false]]);
  });

  it("shows a change whose note the user removed with no title, no text and no actions", () => {
    const { root } = mountChanges([
      changeOf({
        kind: "changed",
        title: "",
        note_id: null,
        can_undo: false,
        is_text_removed: true,
        files: [{ name: "", before: null, after: null, is_index_lines: false }],
      }),
    ]);
    const [row] = rows(root);
    expect(row.querySelector("[data-line]")?.textContent).toBe("Removed from memory");
    expect(row.querySelector("details")).toBeNull();
    expect(row.querySelectorAll("button")).toHaveLength(0);
  });

  it("says when a change was undone, and offers nothing more for it", () => {
    const { root } = mountChanges([changeOf({ can_undo: false, undone_at: "2026-03-02T09:00:00+00:00" })]);
    expect(rows(root)[0].textContent).toContain("Undone");
    expect(buttonLabels(rows(root)[0])).toEqual([]);
  });

  it("shows the change's files as they were before and after", () => {
    const { root } = mountChanges([changeOf()]);
    const pres = [...rows(root)[0].querySelectorAll("details pre")].map((pre) => pre.textContent);
    expect(pres).toEqual(["The user likes tea.", "The user likes green tea."]);
  });

  it("gives the reason an undo was refused, with Undo anyway and Keep it", () => {
    const { root, undos, calls } = mountChanges([changeOf({ change_id: "c2" })], {
      conflict: { changeId: "c2", reason: "Changed again since: tea.md." },
    });
    const conflict = rows(root)[0].querySelector("[data-undo-conflict]")!;
    expect(conflict.textContent).toContain("Changed again since: tea.md.");
    const buttons = [...conflict.querySelectorAll("button")];
    buttons.find((button) => button.textContent === "Undo anyway")!.click();
    buttons.find((button) => button.textContent === "Keep it")!.click();
    expect(undos).toEqual([["c2", true]]);
    expect(calls.keeps).toBe(1);
  });

  it("offers no undo in a preview", () => {
    const { root } = mountChanges([changeOf({ can_undo: true })], { isReadOnly: true });
    expect(buttonLabels(rows(root)[0])).toEqual([]);
  });

  it("says what will appear when nothing has changed yet", () => {
    const { root } = mountChanges([]);
    expect(root.querySelector("[data-empty]")?.textContent).toContain("No changes yet");
  });
});

import { describe, expect, it } from "vitest";
import type { ChecklistItem } from "./ChecklistItems";
import { DoneReports } from "./doneReports";

function item(id: string, isDone: boolean): ChecklistItem {
  return { id, label: id, isDone };
}

describe("which done items are reported", () => {
  it("reports the items done when first shown, and one that turns done later, each once", () => {
    const reported: string[] = [];
    const doneReports = new DoneReports();
    const report = (itemId: string): number => reported.push(itemId);

    doneReports.noteShown([item("tour", true), item("build_app", false), item("new_chat", false)], report);
    doneReports.noteShown([item("tour", true), item("build_app", false), item("new_chat", false)], report);
    expect(reported).toEqual(["tour"]);

    doneReports.noteShown([item("tour", true), item("build_app", false), item("new_chat", true)], report);
    doneReports.noteShown([item("tour", true), item("build_app", false), item("new_chat", true)], report);
    expect(reported).toEqual(["tour", "new_chat"]);
  });

  it("reports the done items again on a page loaded again", () => {
    const reported: string[] = [];
    new DoneReports().noteShown([item("tour", true)], (itemId) => reported.push(itemId));

    new DoneReports().noteShown([item("tour", true), item("build_app", false)], (itemId) => reported.push(itemId));

    expect(reported).toEqual(["tour", "tour"]);
  });

  it("reports nothing while no item is done", () => {
    const reported: string[] = [];

    new DoneReports().noteShown([item("tour", false)], (itemId) => reported.push(itemId));

    expect(reported).toEqual([]);
  });
});

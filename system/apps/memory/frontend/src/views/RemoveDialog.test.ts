// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";

import { RemoveDialog } from "./RemoveDialog";

afterEach(() => unmountViews());

describe("RemoveDialog", () => {
  it("names the memory, says it is for good and where copies may stay, and answers each button", () => {
    const answers: boolean[] = [];
    const root = mountView(() =>
      m(RemoveDialog, { title: "Tea", onAnswer: (isConfirmed) => answers.push(isConfirmed) }),
    );
    expect(root.querySelector("strong")?.textContent).toBe("Tea");
    expect(root.textContent).toContain("This cannot be undone.");
    expect(root.textContent).toContain("Backups and earlier conversations may still contain it.");
    const buttons = [...root.querySelectorAll("button")];
    buttons.find((button) => button.textContent === "Cancel")!.click();
    buttons.find((button) => button.textContent === "Remove")!.click();
    expect(answers).toEqual([false, true]);
  });
});

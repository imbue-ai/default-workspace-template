// @vitest-environment jsdom
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { STANDARD_WINDOW_SETTINGS } from "../model/records";
import { appRecord } from "../testing/records";
import { shownText } from "../testing/shownText";
import { previewTitleParts, windowName } from "./windowName";

afterEach(unmountViews);

const SKETCH = appRecord("inbox-sketch", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "preview" } });

function drawn(children: m.Children): HTMLElement {
  return mountView(() => m("span", children)) as HTMLElement;
}

describe("previewTitleParts", () => {
  it("splits the kind from the name at the first colon, and reads a title without one as all name", () => {
    expect(previewTitleParts("Preview: Notes: draft")).toEqual({ kind: "Preview:", name: "Notes: draft" });
    expect(previewTitleParts("Book Tracker")).toEqual({ kind: null, name: "Book Tracker" });
  });
});

describe("windowName", () => {
  it("shows a preview frame's name alone, its kind kept for a screen reader", () => {
    const name = drawn(windowName(SKETCH, "Sketch: Inbox"));
    expect(shownText(name)).toBe("Inbox");
    expect(name.textContent).toBe("Sketch: Inbox");
  });

  it("leaves any other window's title whole, and a preview frame's title without a kind", () => {
    for (const [app, title] of [
      [appRecord("notes"), "Notes: draft"],
      [undefined, "Notes: draft"],
      [SKETCH, "Inbox"],
    ] as const) {
      const name = drawn(windowName(app, title));
      expect(shownText(name)).toBe(title);
    }
  });
});

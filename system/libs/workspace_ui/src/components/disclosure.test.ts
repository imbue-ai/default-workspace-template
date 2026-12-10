// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import m from "mithril";
import { DISCLOSURE_TRIGGER_CLASS, disclosureChevron } from "./disclosure";

function render(expanded: boolean, size?: 12 | 14 | 16): HTMLElement {
  const root = document.createElement("div");
  m.render(root, disclosureChevron(expanded, { size }));
  return root.firstElementChild as HTMLElement;
}

describe("disclosureChevron", () => {
  it("points right while closed and turns down when open", () => {
    expect(render(false).classList.contains("rotate-90")).toBe(false);
    expect(render(false).getAttribute("data-disclosure-chevron")).toBe("closed");
    expect(render(true).classList.contains("rotate-90")).toBe(true);
    expect(render(true).getAttribute("aria-hidden")).toBe("true");
  });

  it("draws at 14 by default, or the size given", () => {
    expect(render(false).querySelector("svg")?.getAttribute("width")).toBe("14");
    expect(render(false, 16).querySelector("svg")?.getAttribute("width")).toBe("16");
  });
});

describe("DISCLOSURE_TRIGGER_CLASS", () => {
  it("is a full-width row with a focus ring", () => {
    expect(DISCLOSURE_TRIGGER_CLASS.split(" ")).toEqual(
      expect.arrayContaining(["flex", "w-full", "text-left", "focus-ring-inside"]),
    );
  });
});

describe("disclosureChevron('auto')", () => {
  it("turns from an open ancestor instead of from a redraw", () => {
    const root = document.createElement("div");
    m.render(root, disclosureChevron("auto"));
    const chevron = root.firstElementChild as HTMLElement;
    expect(chevron.getAttribute("data-disclosure-chevron")).toBe("auto");
    expect(chevron.classList.contains("in-open:rotate-90")).toBe(true);
    expect(chevron.classList.contains("in-aria-expanded:rotate-90")).toBe(true);
    expect(chevron.classList.contains("rotate-90")).toBe(false);
  });
});

// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import m from "mithril";
import { Modal } from "./Modal";

function renderModal(attrs: Record<string, unknown>): HTMLDivElement {
  const root = document.createElement("div");
  m.render(root, m(Modal, { onDismiss: () => {}, ...attrs }, "body"));
  return root;
}

describe("Modal recipe protection", () => {
  it("drops a caller class from card and overlay instead of letting it replace the recipe", () => {
    const root = renderModal({ card: { class: "sneaky-card" }, overlay: { class: "sneaky-overlay" } });
    const card = root.querySelector(".modal-card");
    const overlay = root.querySelector(".modal-overlay");
    // The recipe classes survive -- a caller class would have replaced them outright.
    expect(card).not.toBeNull();
    expect(overlay).not.toBeNull();
    expect(card!.className).not.toContain("sneaky-card");
    expect(overlay!.className).not.toContain("sneaky-overlay");
    m.render(root, []);
  });

  it("dims the page behind it unless asked to leave it clear", () => {
    const dimmed = renderModal({});
    expect(dimmed.querySelector(".modal-overlay")?.classList.contains("bg-scrim")).toBe(true);
    m.render(dimmed, []);
    const clear = renderModal({ scrim: "clear" });
    expect(clear.querySelector(".modal-overlay")).not.toBeNull();
    expect(clear.querySelector(".modal-overlay")?.classList.contains("bg-scrim")).toBe(false);
    // Both carry the fade, so a dialog that switches while it is up has the dimming ease away.
    expect(clear.querySelector(".modal-overlay")?.className).toContain("transition-[background-color]");
    m.render(clear, []);
  });

  it("still passes card lifecycle hooks and aria attrs through", () => {
    const oncreate = vi.fn();
    const root = renderModal({ card: { oncreate, "aria-label": "Probe" } });
    expect(oncreate).toHaveBeenCalledTimes(1);
    expect(root.querySelector(".modal-card")?.getAttribute("aria-label")).toBe("Probe");
    m.render(root, []);
  });
});

describe("Modal Escape ownership", () => {
  it("fires the latest onEscape, not the one captured at mount", () => {
    const first = vi.fn();
    const second = vi.fn();
    const root = document.createElement("div");
    m.render(root, m(Modal, { onDismiss: () => {}, onEscape: first }, "body"));
    m.render(root, m(Modal, { onDismiss: () => {}, onEscape: second }, "body"));
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    m.render(root, []);
  });

  it("does nothing on Escape when no onEscape is given", () => {
    const root = renderModal({});
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    m.render(root, []);
  });
});

describe("Modal theme parts", () => {
  it("marks its card, header, title, and actions as the contract's dialog parts", () => {
    const root = renderModal({ title: "Rename", actions: m("button", "Save") });

    const parts = Array.from(root.querySelectorAll<HTMLElement>("[data-part]"), (element) => element.dataset.part);
    expect(parts).toEqual(["dialog", "dialog-header", "dialog-title", "dialog-actions"]);
    m.render(root, []);
  });
});

// @vitest-environment jsdom
import "../testing/dom";
import { setResolvedShellKeybindingsForTest } from "../model/keybindings";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LAUNCHER_SENDING_LABEL, LauncherField, isLineBreakChord, isSecondaryChord } from "./LauncherField";
import type { LauncherFieldAttrs } from "./LauncherField";

afterEach(unmountViews);

function render(overrides: Partial<LauncherFieldAttrs> = {}): { root: HTMLElement; attrs: LauncherFieldAttrs } {
  const attrs: LauncherFieldAttrs = {
    query: "",
    isOpen: true,
    isSending: false,
    onOpen: vi.fn(),
    onClose: vi.fn(),
    onQuery: vi.fn(),
    onMoveHighlight: vi.fn(),
    onRunHighlight: vi.fn(),
    onRunSecondary: vi.fn(),
    onRise: vi.fn(),
    ...overrides,
  };
  return { root: mountView(() => m(LauncherField, attrs)), attrs };
}

function inputOf(root: HTMLElement): HTMLTextAreaElement {
  return root.querySelector("[data-launcher-field] textarea") as HTMLTextAreaElement;
}

function press(input: HTMLTextAreaElement, init: KeyboardEventInit): KeyboardEvent {
  const event = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init });
  input.dispatchEvent(event);
  return event;
}

describe("isSecondaryChord", () => {
  it("is Enter with Ctrl or with Cmd by default, and nothing else", () => {
    const plain = { altKey: false, shiftKey: false };
    expect(isSecondaryChord({ key: "Enter", ctrlKey: true, metaKey: false, ...plain })).toBe(true);
    expect(isSecondaryChord({ key: "Enter", ctrlKey: false, metaKey: true, ...plain })).toBe(true);
    expect(isSecondaryChord({ key: "Enter", ctrlKey: false, metaKey: false, ...plain })).toBe(false);
    expect(isSecondaryChord({ key: "a", ctrlKey: true, metaKey: false, ...plain })).toBe(false);
  });

  it("follows a re-bound launcher-secondary-send chord", () => {
    setResolvedShellKeybindingsForTest({
      app: "system_interface",
      chords_by_action: { "launcher-secondary-send": ["alt+enter"] },
    });
    try {
      const plain = { ctrlKey: false, metaKey: false, shiftKey: false };
      expect(isSecondaryChord({ key: "Enter", altKey: true, ...plain })).toBe(true);
      expect(isSecondaryChord({ key: "Enter", altKey: false, ...plain })).toBe(false);
    } finally {
      setResolvedShellKeybindingsForTest(null);
    }
  });
});

describe("isLineBreakChord", () => {
  it("is Shift+Enter alone", () => {
    const plain = { ctrlKey: false, metaKey: false, altKey: false };
    expect(isLineBreakChord({ key: "Enter", shiftKey: true, ...plain })).toBe(true);
    expect(isLineBreakChord({ key: "Enter", shiftKey: false, ...plain })).toBe(false);
    expect(isLineBreakChord({ key: "Enter", shiftKey: true, ...plain, ctrlKey: true })).toBe(false);
  });
});

describe("the launcher field", () => {
  it("the arrows move the highlight and open the menu; Enter runs the highlight", () => {
    const { root, attrs } = render({ isOpen: false });
    const input = inputOf(root);
    expect(press(input, { key: "ArrowDown" }).defaultPrevented).toBe(true);
    expect(attrs.onMoveHighlight).toHaveBeenCalledWith(1);
    expect(press(input, { key: "ArrowUp" }).defaultPrevented).toBe(true);
    expect(attrs.onMoveHighlight).toHaveBeenCalledWith(-1);
    expect(attrs.onOpen).toHaveBeenCalledTimes(2);
    expect(press(input, { key: "Enter" }).defaultPrevented).toBe(true);
    expect(attrs.onRunHighlight).toHaveBeenCalledTimes(1);
    expect(attrs.onRunSecondary).not.toHaveBeenCalled();
  });

  it("Ctrl+Enter and Cmd+Enter run the secondary action, never the highlight", () => {
    const { root, attrs } = render();
    const input = inputOf(root);
    expect(press(input, { key: "Enter", ctrlKey: true }).defaultPrevented).toBe(true);
    press(input, { key: "Enter", metaKey: true });
    expect(attrs.onRunSecondary).toHaveBeenCalledTimes(2);
    expect(attrs.onRunHighlight).not.toHaveBeenCalled();
  });

  it("Shift+Enter is the text area's line break, and with lines in the text the arrows are the caret's", () => {
    const { root, attrs } = render({ query: "plan the launch" });
    const input = inputOf(root);
    expect(input.tagName).toBe("TEXTAREA");
    expect(press(input, { key: "Enter", shiftKey: true }).defaultPrevented).toBe(false);
    expect(attrs.onRunHighlight).not.toHaveBeenCalled();
    expect(attrs.onRunSecondary).not.toHaveBeenCalled();
    unmountViews();
    const lined = render({ query: "plan\nthe launch" });
    const area = inputOf(lined.root);
    expect(press(area, { key: "ArrowDown" }).defaultPrevented).toBe(false);
    expect(press(area, { key: "ArrowUp" }).defaultPrevented).toBe(false);
    expect(lined.attrs.onMoveHighlight).not.toHaveBeenCalled();
    expect(press(area, { key: "Enter" }).defaultPrevented).toBe(true);
    expect(lined.attrs.onRunHighlight).toHaveBeenCalledTimes(1);
    // Escape clears the whole text, lines and all, in one press.
    press(area, { key: "Escape" });
    expect(lined.attrs.onQuery).toHaveBeenCalledWith("");
    expect(lined.attrs.onClose).not.toHaveBeenCalled();
  });

  it("grows out of a one-row slot in the taskbar's flow", () => {
    const { root, attrs } = render({ query: "plan\nthe launch" });
    const slot = root.querySelector(".launcher-field-slot") as HTMLElement;
    expect(slot).not.toBeNull();
    expect(slot.querySelector("[data-launcher-field] textarea")).not.toBeNull();
    // Without layout nothing stands above one row, so no rise is told.
    expect(attrs.onRise).not.toHaveBeenCalled();
  });

  it("typing reports the query and opens the menu", () => {
    const { root, attrs } = render({ isOpen: false });
    const input = inputOf(root);
    input.value = "term";
    input.dispatchEvent(new InputEvent("input", { bubbles: true }));
    expect(attrs.onQuery).toHaveBeenCalledWith("term");
    expect(attrs.onOpen).toHaveBeenCalledTimes(1);
  });

  it("holds a text on its way: a spinner for the clear button, and no key or press sends, clears, or opens", () => {
    const { root, attrs } = render({ query: "plan the launch", isOpen: false, isSending: true });
    const field = root.querySelector("[data-launcher-field]") as HTMLElement;
    const input = inputOf(root);
    expect(field.getAttribute("aria-busy")).toBe("true");
    expect(field.hasAttribute("data-sending")).toBe(true);
    expect(field.querySelector(`.spinner[role="status"]`)?.getAttribute("aria-label")).toBe(LAUNCHER_SENDING_LABEL);
    expect(field.querySelector(".launcher-clear")).toBeNull();
    expect(input.readOnly).toBe(true);
    expect(input.value).toBe("plan the launch");
    press(input, { key: "Enter" });
    press(input, { key: "Enter", ctrlKey: true });
    press(input, { key: "Escape" });
    press(input, { key: "ArrowDown" });
    input.focus();
    input.click();
    expect(attrs.onRunHighlight).not.toHaveBeenCalled();
    expect(attrs.onRunSecondary).not.toHaveBeenCalled();
    expect(attrs.onQuery).not.toHaveBeenCalled();
    expect(attrs.onMoveHighlight).not.toHaveBeenCalled();
    expect(attrs.onOpen).not.toHaveBeenCalled();
    expect(attrs.onClose).not.toHaveBeenCalled();
  });

  it("is an ordinary field again once nothing is on its way", () => {
    const { root } = render({ query: "plan the launch" });
    const field = root.querySelector("[data-launcher-field]") as HTMLElement;
    expect(field.hasAttribute("aria-busy")).toBe(false);
    expect(field.hasAttribute("data-sending")).toBe(false);
    expect(field.querySelector(".spinner")).toBeNull();
    expect(field.querySelector(".launcher-clear")).not.toBeNull();
    expect(inputOf(root).readOnly).toBe(false);
  });

  it("Escape on an empty field closes the menu and blurs, and keeps the key from the document", () => {
    const onDocumentKeyDown = vi.fn();
    document.addEventListener("keydown", onDocumentKeyDown);
    try {
      const { root, attrs } = render();
      const input = inputOf(root);
      input.focus();
      expect(document.activeElement).toBe(input);
      press(input, { key: "Escape" });
      expect(attrs.onClose).toHaveBeenCalledTimes(1);
      expect(attrs.onQuery).not.toHaveBeenCalled();
      expect(document.activeElement).not.toBe(input);
      expect(onDocumentKeyDown).not.toHaveBeenCalled();
    } finally {
      document.removeEventListener("keydown", onDocumentKeyDown);
    }
  });
});

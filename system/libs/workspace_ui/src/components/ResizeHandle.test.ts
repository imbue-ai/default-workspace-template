// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import m from "mithril";
import { ResizeHandle, type ResizeHandleAttrs } from "./ResizeHandle";

function render(overrides: Partial<ResizeHandleAttrs> = {}): { handle: HTMLElement; attrs: ResizeHandleAttrs } {
  const attrs: ResizeHandleAttrs = {
    edge: "right",
    width: 240,
    min: 180,
    max: 400,
    onResize: vi.fn(),
    onCommit: vi.fn(),
    onReset: vi.fn(),
    label: "Resize sidebar",
    ...overrides,
  };
  const root = document.createElement("div");
  m.render(root, m(ResizeHandle, attrs));
  return { handle: root.firstElementChild as HTMLElement, attrs };
}

function pointer(type: string, clientX: number, pointerId = 1): MouseEvent {
  const event = new MouseEvent(type, { clientX, button: 0, bubbles: true, cancelable: true });
  Object.defineProperty(event, "pointerId", { value: pointerId });
  return event;
}

describe("ResizeHandle", () => {
  it("is a focusable separator that states its width and range", () => {
    const { handle } = render({ "data-rail": "" });
    expect(handle.getAttribute("role")).toBe("separator");
    expect(handle.getAttribute("aria-orientation")).toBe("vertical");
    expect(handle.getAttribute("aria-label")).toBe("Resize sidebar");
    expect(handle.getAttribute("aria-valuenow")).toBe("240");
    expect(handle.getAttribute("aria-valuemin")).toBe("180");
    expect(handle.getAttribute("aria-valuemax")).toBe("400");
    expect(handle.tabIndex).toBe(0);
    expect(handle.classList.contains("-right-1")).toBe(true);
    expect(handle.hasAttribute("data-rail")).toBe(true);
  });

  it("reports each move of a drag, held to the range, and commits once at the end", () => {
    const { handle, attrs } = render();
    handle.dispatchEvent(pointer("pointerdown", 100));
    handle.dispatchEvent(pointer("pointermove", 130));
    expect(attrs.onResize).toHaveBeenLastCalledWith(270);
    handle.dispatchEvent(pointer("pointermove", 900));
    expect(attrs.onResize).toHaveBeenLastCalledWith(400);
    expect(attrs.onCommit).not.toHaveBeenCalled();
    handle.dispatchEvent(pointer("pointerup", 900));
    expect(attrs.onCommit).toHaveBeenCalledExactlyOnceWith(400);
    handle.dispatchEvent(pointer("pointermove", 50));
    expect(attrs.onResize).toHaveBeenCalledTimes(2);
  });

  it("ignores another pointer during a drag", () => {
    const { handle, attrs } = render();
    handle.dispatchEvent(pointer("pointerdown", 100, 1));
    handle.dispatchEvent(pointer("pointermove", 160, 2));
    handle.dispatchEvent(pointer("pointerup", 160, 2));
    expect(attrs.onResize).not.toHaveBeenCalled();
    expect(attrs.onCommit).not.toHaveBeenCalled();
  });

  it("grows leftwards on the left edge", () => {
    const { handle, attrs } = render({ edge: "left" });
    expect(handle.classList.contains("-left-1")).toBe(true);
    handle.dispatchEvent(pointer("pointerdown", 100));
    handle.dispatchEvent(pointer("pointermove", 80));
    expect(attrs.onResize).toHaveBeenLastCalledWith(260);
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    expect(attrs.onResize).toHaveBeenLastCalledWith(256);
  });

  it("steps with the arrow keys and commits each step", () => {
    const { handle, attrs } = render({ step: 10 });
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    expect(attrs.onResize).toHaveBeenLastCalledWith(250);
    expect(attrs.onCommit).toHaveBeenLastCalledWith(250);
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    expect(attrs.onResize).toHaveBeenLastCalledWith(230);
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(attrs.onResize).toHaveBeenCalledTimes(2);
  });

  it("starts from the drawn width when the caller measures one, and resets on a double-click", () => {
    const { handle, attrs } = render({ drawnWidth: () => 200 });
    handle.dispatchEvent(pointer("pointerdown", 100));
    handle.dispatchEvent(pointer("pointermove", 110));
    expect(attrs.onResize).toHaveBeenLastCalledWith(210);
    handle.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    expect(attrs.onReset).toHaveBeenCalledTimes(1);
  });
});

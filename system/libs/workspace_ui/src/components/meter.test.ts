// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import m from "mithril";
import { meter, type MeterOptions } from "./meter";

function render(options: MeterOptions): HTMLElement {
  const root = document.createElement("div");
  m.render(root, meter(options));
  return root.firstElementChild as HTMLElement;
}

describe("meter", () => {
  it("fills to its value and says so to assistive tech", () => {
    const element = render({ value: 0.42, label: "Disk" });
    expect(element.getAttribute("role")).toBe("meter");
    expect(element.getAttribute("aria-label")).toBe("Disk");
    expect(element.getAttribute("aria-valuenow")).toBe("42");
    const fill = element.querySelector<HTMLElement>("[data-meter-fill]");
    expect(fill?.style.width).toBe("42%");
    expect(fill?.classList.contains("bg-surface-primary-bold")).toBe(true);
    expect(element.classList.contains("bg-surface-neutral")).toBe(true);
    expect(element.classList.contains("h-1")).toBe(true);
  });

  it("holds the value between empty and full, and takes a tone and a size", () => {
    expect(render({ value: 3, label: "x" }).getAttribute("aria-valuenow")).toBe("100");
    expect(render({ value: -1, label: "x" }).getAttribute("aria-valuenow")).toBe("0");
    const element = render({ value: 0.9, tone: "danger", size: "md", label: "x", extra: "w-20" });
    expect(element.classList.contains("h-2")).toBe(true);
    expect(element.classList.contains("w-20")).toBe(true);
    expect(element.querySelector("[data-meter-fill]")?.classList.contains("bg-surface-danger-bold")).toBe(true);
  });

  it("is a dashed, empty outline when the level is not known", () => {
    const element = render({ value: null, label: "Memory" });
    expect(element.classList.contains("border-dashed")).toBe(true);
    expect(element.classList.contains("bg-surface-neutral")).toBe(false);
    expect(element.querySelector("[data-meter-fill]")).toBeNull();
    expect(element.hasAttribute("aria-valuenow")).toBe(false);
    expect(element.getAttribute("aria-valuetext")).toBe("Unknown");
  });
});

describe("meter options", () => {
  it("takes a fill of the caller's in place of the tone's", () => {
    const fill = render({ value: 0.5, label: "Memory", tone: "warning", fill: "bg-chart-2" }).querySelector(
      "[data-meter-fill]",
    );
    expect(fill?.classList.contains("bg-chart-2")).toBe(true);
    expect(fill?.classList.contains("bg-surface-warning-bold")).toBe(false);
  });

  it("clips what sits over the bar unless told not to", () => {
    expect(render({ value: 0.5, label: "Disk" }).classList.contains("overflow-hidden")).toBe(true);
    const open = render({ value: 0.5, label: "Disk", overflowVisible: true });
    expect(open.classList.contains("overflow-visible")).toBe(true);
    expect(open.classList.contains("overflow-hidden")).toBe(false);
  });
});

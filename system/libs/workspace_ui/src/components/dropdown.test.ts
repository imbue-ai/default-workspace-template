// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import m from "mithril";

import { Dropdown, DROPDOWN_OPTION_ATTR, DROPDOWN_PART_ATTR } from "./dropdown";

const OPTIONS = [
  { value: "a", label: "Alpha", detail: "A_KEY" },
  { value: "b", label: "Beta" },
] as const;

function part(name: string): HTMLElement | null {
  return document.body.querySelector<HTMLElement>(`[${DROPDOWN_PART_ATTR}="${name}"]`);
}

let root: HTMLDivElement;
const picked: string[] = [];
let value: "a" | "b" | null = null;

function render(): void {
  m.render(
    root,
    m(Dropdown<"a" | "b">, {
      options: OPTIONS,
      value,
      placeholder: "Choose one...",
      onSelect: (next) => {
        picked.push(next);
        value = next;
      },
    }),
  );
}

function click(element: Element | null): void {
  if (element === null) throw new Error("nothing to click");
  element.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  render();
}

beforeEach(() => {
  root = document.createElement("div");
  document.body.appendChild(root);
  picked.length = 0;
  value = null;
  render();
});

afterEach(() => {
  m.render(root, null);
  root.remove();
  document.body.innerHTML = "";
});

describe("Dropdown", () => {
  it("reads its placeholder until something is picked, then the pick and its detail", () => {
    expect(part("trigger")!.textContent).toContain("Choose one...");
    click(part("trigger"));
    click(document.body.querySelector(`[${DROPDOWN_OPTION_ATTR}="a"]`));
    expect(picked).toEqual(["a"]);
    expect(part("trigger")!.textContent).toContain("Alpha");
    expect(part("trigger")!.textContent).toContain("A_KEY");
  });

  it("opens a list of every option under a sheet, and closes on a pick", () => {
    expect(part("list")).toBeNull();
    click(part("trigger"));
    expect(part("list")!.getAttribute("role")).toBe("listbox");
    expect(part("sheet")).not.toBeNull();
    expect(document.body.querySelectorAll(`[${DROPDOWN_OPTION_ATTR}]`)).toHaveLength(2);
    click(document.body.querySelector(`[${DROPDOWN_OPTION_ATTR}="b"]`));
    expect(part("list")).toBeNull();
    expect(part("trigger")!.getAttribute("aria-expanded")).toBe("false");
  });

  it("marks its trigger, list, and options as the contract's parts, so a theme draws them", () => {
    expect(part("trigger")!.dataset.part).toBe("select");
    click(part("trigger"));
    expect(part("list")!.dataset.part).toBe("menu");
    const options = Array.from(document.body.querySelectorAll<HTMLElement>(`[${DROPDOWN_OPTION_ATTR}]`));
    expect(options.map((option) => option.dataset.part)).toEqual(["menu-item", "menu-item"]);
  });

  it("marks the picked option and no other", () => {
    value = "a";
    render();
    click(part("trigger"));
    const options = document.body.querySelectorAll(`[${DROPDOWN_OPTION_ATTR}]`);
    expect(options[0].getAttribute("aria-selected")).toBe("true");
    expect(options[1].getAttribute("aria-selected")).toBe("false");
  });

  it("closes on a press on the sheet, and on Escape, picking nothing", () => {
    click(part("trigger"));
    part("sheet")!.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    render();
    expect(part("list")).toBeNull();
    click(part("trigger"));
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    render();
    expect(part("list")).toBeNull();
    expect(picked).toEqual([]);
  });

  it("keeps Escape to itself, so a modal around it does not close too", () => {
    const outer = vi.fn();
    document.addEventListener("keydown", outer);
    click(part("trigger"));
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(outer).not.toHaveBeenCalled();
    document.removeEventListener("keydown", outer);
  });
});

describe("Dropdown options", () => {
  function renderWith(attrs: Record<string, unknown>): HTMLElement {
    m.render(
      root,
      m(Dropdown<"a" | "b">, {
        options: OPTIONS,
        value: null,
        placeholder: "Choose one...",
        onSelect: () => {},
        ...attrs,
      }),
    );
    return part("trigger")!;
  }

  it("is field-sized by default, and 28px with the md corner when small", () => {
    const field = renderWith({});
    expect(field.classList.contains("h-control-md")).toBe(true);
    expect(field.classList.contains("rounded-lg")).toBe(true);
    const small = renderWith({ sm: true });
    expect(small.classList.contains("h-control-sm")).toBe(true);
    expect(small.classList.contains("rounded-md")).toBe(true);
    expect(small.classList.contains("h-control-md")).toBe(false);
  });

  it("is named by a label on the page, and can be pointed at by id", () => {
    const trigger = renderWith({ labelledBy: "harness-label", id: "harness" });
    expect(trigger.getAttribute("aria-labelledby")).toBe("harness-label");
    expect(trigger.id).toBe("harness");
  });

  it("does not open while disabled", () => {
    const trigger = renderWith({ disabled: true });
    expect((trigger as HTMLButtonElement).disabled).toBe(true);
    trigger.click();
    expect(part("list")).toBeNull();
  });
});

describe("Dropdown trigger classes", () => {
  it("fills its container unless given a width, and carries the caller's marker", () => {
    const holder = document.createElement("div");
    const base = { options: OPTIONS, value: null, placeholder: "Choose", onSelect: () => {} };
    m.render(holder, m(Dropdown<"a" | "b">, base));
    expect(holder.querySelector("button")?.classList.contains("w-full")).toBe(true);
    m.render(holder, m(Dropdown<"a" | "b">, { ...base, width: "w-32", extra: "unit-picker" }));
    const trigger = holder.querySelector("button");
    expect(trigger?.classList.contains("w-32")).toBe(true);
    expect(trigger?.classList.contains("w-full")).toBe(false);
    expect(trigger?.classList.contains("unit-picker")).toBe(true);
  });
});

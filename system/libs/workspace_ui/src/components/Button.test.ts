// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import m from "mithril";
import { Button, buttonClass } from "./Button";

/** Render a Button synchronously and return the real <button> element. */
function renderButton(attrs: Record<string, unknown>, label = "Press"): HTMLButtonElement {
  const root = document.createElement("div");
  m.render(root, m(Button, attrs, label));
  const element = root.querySelector("button");
  if (element === null) throw new Error("Button did not render a <button>");
  return element;
}

describe("Button readonly option", () => {
  it("marks the element aria-disabled for assistive tech", () => {
    const element = renderButton({ readonly: true });
    expect(element.getAttribute("aria-disabled")).toBe("true");
  });

  it("lets an explicit caller aria-disabled win over the readonly default", () => {
    const element = renderButton({ readonly: true, "aria-disabled": "false" });
    expect(element.getAttribute("aria-disabled")).toBe("false");
  });

  it("keeps the resting look: default cursor, no aria-disabled dim", () => {
    const element = renderButton({ readonly: true });
    expect(element.classList.contains("cursor-default")).toBe(true);
    expect(element.classList.contains("cursor-pointer")).toBe(false);
    expect(element.classList.contains("aria-disabled:opacity-40")).toBe(false);
  });

  it("an interactive button keeps the pointer cursor and the aria-disabled dim", () => {
    const element = renderButton({});
    expect(element.getAttribute("aria-disabled")).toBeNull();
    expect(element.classList.contains("cursor-pointer")).toBe(true);
    expect(element.classList.contains("aria-disabled:opacity-disabled")).toBe(true);
  });

  it("stays a real enabled <button> (not disabled), so hover/focus events still fire", () => {
    const element = renderButton({ readonly: true });
    expect(element.disabled).toBe(false);
  });
});

describe("Button lifecycle passthrough", () => {
  it("runs a caller's lifecycle hooks once, not once per vnode layer", () => {
    // Mithril itself invokes hooks found in a component vnode's attrs;
    // forwarding them to the inner <button> too would fire each twice with
    // the same vnode.dom.
    const oncreate = vi.fn();
    const onremove = vi.fn();
    const root = document.createElement("div");
    m.render(root, m(Button, { oncreate, onremove }, "Press"));
    expect(oncreate).toHaveBeenCalledTimes(1);
    m.render(root, []);
    expect(onremove).toHaveBeenCalledTimes(1);
  });

  it("still passes ordinary event handlers and HTML attrs through", () => {
    const onclick = vi.fn();
    const element = renderButton({ onclick, "data-kind": "probe" });
    element.dispatchEvent(new MouseEvent("click"));
    expect(onclick).toHaveBeenCalledTimes(1);
    expect(element.getAttribute("data-kind")).toBe("probe");
  });
});

describe("Button iconStart option", () => {
  it("tightens the left side by size, and leaves an icon-only button alone", () => {
    expect(buttonClass("secondary", { iconStart: true }).split(" ")).toContain("pl-2.5");
    expect(buttonClass("secondary", { iconStart: true, sm: true }).split(" ")).toContain("pl-2");
    expect(buttonClass("secondary", { iconStart: true, icon: true })).not.toMatch(/\bpl-/);
    expect(buttonClass("secondary")).not.toMatch(/\bpl-/);
  });
});

describe("Button iconStart as an icon name", () => {
  it("draws the icon before the label and tightens the left side", () => {
    const root = document.createElement("div");
    m.render(root, m(Button, { iconStart: "plus" }, "New chat"));
    const button = root.querySelector("button");
    expect(button?.firstElementChild?.tagName.toLowerCase()).toBe("svg");
    expect(button?.textContent).toBe("New chat");
    expect(button?.classList.contains("pl-2.5")).toBe(true);
    expect(button?.hasAttribute("iconstart")).toBe(false);
  });
});

describe("Button iconEnd", () => {
  it("draws the icon after the label and tightens the right side", () => {
    const root = document.createElement("div");
    m.render(root, m(Button, { iconEnd: "chevron-down" }, "Open"));
    const button = root.querySelector("button");
    expect(button?.lastElementChild?.tagName.toLowerCase()).toBe("svg");
    expect(button?.firstChild?.nodeType).toBe(Node.TEXT_NODE);
    expect(button?.classList.contains("pr-2.5")).toBe(true);
    expect(button?.classList.contains("pl-2.5")).toBe(false);
    expect(buttonClass("secondary", { iconEnd: true, sm: true }).split(" ")).toContain("pr-2");
  });
});

describe("Button text", () => {
  it("is the control type role, with no weight of its own to fight it", () => {
    const element = renderButton({});
    expect(element.classList.contains("type-control")).toBe(true);
    expect(Array.from(element.classList).filter((name) => name.startsWith("font-"))).toEqual([]);
  });
});

describe("Button selected option", () => {
  it("swaps the ghost palette for the selected fill, dropping the hover utilities", () => {
    const element = renderButton({ variant: "ghost", selected: true });
    expect(element.classList.contains("bg-surface-selected")).toBe(true);
    expect(element.classList.contains("text-content")).toBe(true);
    const hoverUtilities = Array.from(element.classList).filter((name) => name.includes("hover:"));
    expect(hoverUtilities).toEqual([]);
  });

  it("still passes clicks through", () => {
    const onclick = vi.fn();
    const element = renderButton({ variant: "ghost", selected: true, onclick });
    element.dispatchEvent(new MouseEvent("click"));
    expect(onclick).toHaveBeenCalledTimes(1);
  });
});

describe("Button pressed option", () => {
  it("holds the ghost's own pressed tint in the text colour, with no accent and no hover utilities", () => {
    const element = renderButton({ variant: "ghost", pressed: true });
    expect(element.classList.contains("bg-neutral-pressed")).toBe(true);
    expect(element.classList.contains("text-content")).toBe(true);
    expect(element.classList.contains("bg-surface-selected")).toBe(false);
    expect(Array.from(element.classList).filter((name) => name.includes("hover:"))).toEqual([]);
  });

  it("wins over selected", () => {
    const element = renderButton({ variant: "ghost", pressed: true, selected: true });
    expect(element.classList.contains("bg-neutral-pressed")).toBe(true);
    expect(element.classList.contains("bg-surface-selected")).toBe(false);
  });
});

describe("Button theme part", () => {
  it("marks the button as the contract's button part, with its variant and shape", () => {
    const text = renderButton({ variant: "primary" });
    const iconOnly = renderButton({ variant: "ghost", icon: true });

    expect([text.dataset.part, text.dataset.variant, text.dataset.shape]).toEqual(["button", "primary", "text"]);
    expect([iconOnly.dataset.part, iconOnly.dataset.variant, iconOnly.dataset.shape]).toEqual([
      "button",
      "ghost",
      "icon",
    ]);
  });
});

describe("Button touch size", () => {
  it("is 44px tall with the lg corner, over sm", () => {
    const element = renderButton({ touch: true, sm: true });
    expect(element.classList.contains("h-control-touch")).toBe(true);
    expect(element.classList.contains("rounded-lg")).toBe(true);
    expect(element.classList.contains("h-control-sm")).toBe(false);
    expect(element.classList.contains("rounded-md")).toBe(false);
    expect(element.hasAttribute("touch")).toBe(false);
  });

  it("is a 44px square for an icon, over xs", () => {
    const element = renderButton({ touch: true, icon: true, xs: true });
    expect(element.classList.contains("size-control-touch")).toBe(true);
    expect(element.classList.contains("size-control-xs")).toBe(false);
    expect(element.classList.contains("rounded-lg")).toBe(true);
  });
});

describe("Button quiet variant", () => {
  it("is caption text with no box, fill or height", () => {
    const element = renderButton({ variant: "quiet", sm: true });
    const names = Array.from(element.classList);
    expect(names).toEqual(
      expect.arrayContaining([
        "btn--quiet",
        "type-caption",
        "p-0",
        "bg-transparent",
        "text-content-subtlest",
        "focus-ring-gap",
        "cursor-pointer",
      ]),
    );
    expect(names).not.toContain("border");
    expect(names).not.toContain("type-control");
    expect(names.some((name) => name.startsWith("h-control") || name.includes("hover:bg-"))).toBe(false);
  });

  it("carries no theme part, since a theme dresses a button as a box", () => {
    expect(renderButton({ variant: "quiet" }).hasAttribute("data-part")).toBe(false);
    expect(renderButton({ variant: "ghost" }).getAttribute("data-part")).toBe("button");
  });
});

// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import m from "mithril";
import { breadcrumb, type Crumb } from "./breadcrumb";

function render(crumbs: readonly Crumb[], extra?: string): HTMLElement {
  const root = document.createElement("div");
  m.render(root, breadcrumb(crumbs, { extra }));
  return root;
}

describe("breadcrumb", () => {
  it("is a named trail whose last crumb is the page: bold, current, not a link", () => {
    const root = render([{ label: "Routines", href: "/" }, { label: "Backup", href: "/backup" }, { label: "Run 4" }]);
    expect(root.querySelector("nav")?.getAttribute("aria-label")).toBe("Breadcrumb");
    const items = Array.from(root.querySelectorAll("li"));
    expect(items).toHaveLength(3);
    expect(root.querySelectorAll("a")).toHaveLength(2);
    const current = root.querySelector('[aria-current="page"]');
    expect(current?.textContent).toBe("Run 4");
    expect(current?.tagName).toBe("SPAN");
    expect(current?.classList.contains("font-bold")).toBe(true);
  });

  it("lets a link crumb give way, so a long name is cut short where the trail runs out of room", () => {
    const root = render([{ label: "A very long folder name", href: "/a" }, { label: "Here" }]);
    const link = root.querySelector("a")!;
    expect(link.classList.contains("min-w-0")).toBe(true);
    expect(link.classList.contains("shrink!")).toBe(true);
    expect(link.querySelector("span")?.classList.contains("truncate")).toBe(true);
  });

  it("puts a chevron before every crumb but the first", () => {
    const root = render([{ label: "A", href: "/" }, { label: "B", href: "/b" }, { label: "C" }]);
    const items = Array.from(root.querySelectorAll("li"));
    expect(items.map((item) => item.querySelectorAll("svg").length)).toEqual([0, 1, 1]);
  });

  it("draws a crumb as a link, a button, or plain text by what it is given", () => {
    const onclick = vi.fn();
    const root = render([
      { label: "Home", href: "/" },
      { label: "Folder", onclick },
      { label: "Plain" },
      { label: "Here" },
    ]);
    const crumbs = Array.from(root.querySelectorAll("[data-crumb]"));
    expect(crumbs.map((crumb) => crumb.tagName)).toEqual(["A", "BUTTON", "SPAN", "SPAN"]);
    expect(crumbs[0].classList.contains("btn--ghost")).toBe(true);
    (crumbs[1] as HTMLElement).click();
    expect(onclick).toHaveBeenCalledTimes(1);
  });

  it("honours a marked current crumb, each crumb's own attributes, and the list's classes", () => {
    const root = render(
      [
        { label: "A", onclick: () => {}, current: true, attrs: { "data-drop": "a" } },
        { label: "B", onclick: () => {}, attrs: { "data-drop": "b" } },
      ],
      "px-2",
    );
    expect(root.querySelector('[aria-current="page"]')?.getAttribute("data-drop")).toBe("a");
    expect(root.querySelector('button[data-drop="b"]')).not.toBeNull();
    expect(root.querySelector("ol")?.classList.contains("px-2")).toBe(true);
  });
});

describe("breadcrumb options", () => {
  it("is only the way back when it is a trail", () => {
    const root = document.createElement("div");
    m.render(
      root,
      breadcrumb(
        [
          { label: "Routines", href: "/" },
          { label: "Backup", href: "/backup" },
        ],
        { trail: true },
      ),
    );
    expect(root.querySelector('[aria-current="page"]')).toBeNull();
    expect(root.querySelectorAll("a")).toHaveLength(2);
  });

  it("puts navExtra on the nav and adds a crumb's own classes to the recipe", () => {
    const root = document.createElement("div");
    m.render(
      root,
      breadcrumb(
        [{ label: "Home", href: "/", attrs: { class: "drop-target", "data-path": "/" } }, { label: "Here" }],
        {
          navExtra: "-ml-3",
        },
      ),
    );
    expect(root.querySelector("nav")?.classList.contains("-ml-3")).toBe(true);
    const link = root.querySelector("a");
    expect(link?.classList.contains("drop-target")).toBe(true);
    expect(link?.classList.contains("btn")).toBe(true);
    expect(link?.getAttribute("data-path")).toBe("/");
  });
});

// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DesktopShortcut } from "../model/records";
import { appRecord, launchPathRecord, screenAppRecord } from "../testing/records";
import {
  CONNECTING_TOOLTIP,
  ICON_MARKUP_SIZE,
  ShortcutIcon,
  applyDropStyle,
  shortcutLabel,
  shortcutTooltip,
} from "./ShortcutIcon";
import type { ShortcutIconAttrs } from "./ShortcutIcon";

const docs = appRecord("docs", { launch_paths: [launchPathRecord({ id: "new", label: "New docs" })] });
const shortcut: DesktopShortcut = {
  target: { kind: "launch", app: "docs", launch: "new" },
  mode: "focus",
  cell: { column: 1, row: 2 },
};

describe("shortcutLabel", () => {
  it("reads the app's name in either mode, and the app name when the app is unknown", () => {
    expect(shortcutLabel(shortcut, docs)).toBe("Docs");
    expect(shortcutLabel({ ...shortcut, mode: "new" }, docs)).toBe("Docs");
    expect(shortcutLabel(shortcut, undefined)).toBe("docs");
  });

  it("reads an app's later default shortcuts by their launch path's label, and any other shortcut by the app's name", () => {
    const screen = screenAppRecord({
      launch_paths: [
        ...screenAppRecord().launch_paths,
        launchPathRecord({ id: "spare", label: "Spare", path: "/spare" }),
      ],
    });
    const of = (launch: string): DesktopShortcut => ({
      ...shortcut,
      target: { kind: "launch", app: "screen", launch },
    });
    expect(shortcutLabel(of("screen"), screen)).toBe("Screen");
    expect(shortcutLabel(of("browser"), screen)).toBe("Browser");
    expect(shortcutLabel(of("spare"), screen)).toBe("Screen");
  });
});

describe("shortcutTooltip", () => {
  it("says the page is connecting before the apps are known, else why the app is faint, else nothing", () => {
    expect(shortcutTooltip("Docs", false, true)).toBe(CONNECTING_TOOLTIP);
    expect(shortcutTooltip("Docs", true, false)).toBe("Docs: not running");
    expect(shortcutTooltip("Docs", false, false)).toBeNull();
  });
});

afterEach(unmountViews);

function render(overrides: Partial<ShortcutIconAttrs> = {}): HTMLElement {
  const attrs: ShortcutIconAttrs = {
    shortcut,
    cell: { column: 1, row: 2 },
    rect: { x: 112, y: 240, width: 96, height: 112 },
    app: docs,
    isAppsLoaded: true,
    isStopped: false,
    isSelected: false,
    lift: null,
    isSliding: false,
    isRunOnClick: false,
    onSelect: vi.fn(),
    onRun: vi.fn(),
    ...overrides,
  };
  const root = mountView(() => m(ShortcutIcon, attrs));
  return root.querySelector("[data-shortcut]") as HTMLElement;
}

describe("ShortcutIcon", () => {
  it("carries its key and cell, draws in its cell's box, and shows its label", () => {
    const icon = render();
    expect(icon.getAttribute("data-shortcut")).toBe("docs:new");
    expect(icon.getAttribute("data-cell")).toBe("1,2");
    expect(icon.style.left).toBe("112px");
    expect(icon.style.top).toBe("240px");
    expect(icon.querySelector(".shortcut-label")?.textContent).toBe("Docs");
    // The control role's face at bold, where title bars and taskbar entries keep the role's medium.
    const name = icon.querySelector(".shortcut-label > span")?.className;
    expect(name).toContain("type-control");
    expect(name).toContain("[--text-control--font-weight:var(--font-weight-bold)]");
  });

  it("selects on a click or a right click, and runs on a double click, Enter, or Space", () => {
    const onSelect = vi.fn();
    const onRun = vi.fn();
    const icon = render({ onSelect, onRun });
    icon.click();
    expect(onSelect).toHaveBeenCalledTimes(1);
    icon.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    icon.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    icon.dispatchEvent(new KeyboardEvent("keydown", { key: " ", bubbles: true }));
    icon.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    expect(onRun).toHaveBeenCalledTimes(3);
    // The right click selects the icon its menu is about, and leaves the menu to the shell's element menu.
    const rightClick = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    icon.dispatchEvent(rightClick);
    expect(onSelect).toHaveBeenCalledTimes(2);
    expect(rightClick.defaultPrevented).toBe(false);
  });

  it("runs on a click when a click is a run (touch), and the double click a double tap adds runs nothing more", () => {
    const onSelect = vi.fn();
    const onRun = vi.fn();
    const icon = render({ isRunOnClick: true, onSelect, onRun });
    icon.click();
    icon.click();
    icon.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    expect(onRun).toHaveBeenCalledTimes(2);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("marks selection, and slides between cells only while a drag is making room and it is not in the hand", () => {
    const selected = render({ isSelected: true });
    expect(selected.getAttribute("aria-pressed")).toBe("true");
    // Selected is a veil around the tile in place of its shadow, and the same veil
    // behind the name, which casts nothing.
    expect(selected.querySelector(".shortcut-icon")?.className).toContain("ring-(--desk-shortcut-selected-veil)");
    expect(selected.querySelector(".shortcut-icon")?.className).not.toContain("shadow-(--desk-icon-shadow)");
    expect(selected.querySelector(".shortcut-label")?.className).not.toContain("--desk-shortcut-label-shadow");
    expect(selected.querySelector(".shortcut-label > span")?.className).toContain(
      "bg-(--desk-shortcut-selected-veil)",
    );
    unmountViews();
    // No drag: a cell change is the grid being re-fitted, which the icons take without sliding.
    expect(render().className).not.toContain("motion-safe:transition-[left,top]");
    unmountViews();
    expect(render({ isSliding: true }).className).toContain("motion-safe:transition-[left,top]");
    unmountViews();
    expect(render({ isSliding: true, lift: { x: 1, y: 2 } }).className).not.toContain(
      "motion-safe:transition-[left,top]",
    );
  });

  it("draws the one in the hand in its own box, translated and grown above everything, with nothing eased", () => {
    const lifted = render({ lift: { x: 40, y: -12 }, isSliding: true });
    expect(lifted.getAttribute("data-lifted")).toBe("true");
    // Still the box of the cell it was lifted from: the lift is what carries it out of there.
    expect(lifted.style.left).toBe("112px");
    expect(lifted.style.top).toBe("240px");
    expect(lifted.style.transform).toBe("translate(40px, -12px) scale(var(--desk-shortcut-lift-scale))");
    expect(lifted.style.transition).toBe("none");
    expect(lifted.className).not.toContain("motion-safe:transition-[left,top]");
    unmountViews();
    expect(render().hasAttribute("data-lifted")).toBe(false);
  });

  it("hands the icon the whole box: the drawing brings its own tile, so nothing paints or pads behind it", () => {
    // An app icon is a 48x48 tile with its own flat background and its own 32 per cent corner
    // (docs/system/app-icons.md), so a surface and a padding here would frame the tile in a
    // second one. What the box still owes the tile is its shadow and the hover.
    const tile =
      '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48" fill="none">' +
      '<rect width="48" height="48" rx="15.36" fill="#4B4C08"/>' +
      '<path d="M12 12h24v24H12z" fill="#F5D6A0"/></svg>';
    const box = render({ app: appRecord("docs", { icon: tile }) }).querySelector(".shortcut-icon") as HTMLElement;
    expect(box.className).not.toMatch(/\bbg-/);
    expect(box.className).not.toMatch(/\bp-\d/);
    expect(box.className).toContain("rounded-(--desk-icon-radius)");
    expect(box.className).toContain("shadow-(--desk-icon-shadow)");
    // The app's own tile, at the box's own size, with its background intact.
    const drawing = box.querySelector("svg") as SVGElement;
    expect(drawing.getAttribute("width")).toBe(String(ICON_MARKUP_SIZE));
    expect(drawing.querySelector("rect")?.getAttribute("fill")).toBe("#4B4C08");
  });

  it("draws an unknown app as connecting only while no app list has landed", () => {
    const connecting = render({ app: undefined, isAppsLoaded: false });
    expect(connecting.getAttribute("data-connecting")).toBe("true");
    expect(connecting.className).toContain("text-content-subtlest");
    expect(connecting.querySelector(".shortcut-label")?.textContent).toBe("docs");
    unmountViews();
    const unregistered = render({ app: undefined, isAppsLoaded: true });
    expect(unregistered.hasAttribute("data-connecting")).toBe(false);
    expect(unregistered.className).toContain("text-content");
    unmountViews();
    expect(render().hasAttribute("data-connecting")).toBe(false);
  });
});

describe("applyDropStyle", () => {
  it("settles an icon into the cell it landed in with the lift cleared and the slide off for the frame", () => {
    const icon = render({ lift: { x: 40, y: -12 }, isSliding: true });
    applyDropStyle(icon, { x: 208, y: 128, width: 96, height: 112 });
    expect(icon.style.left).toBe("208px");
    expect(icon.style.top).toBe("128px");
    expect(icon.style.transform).toBe("");
    expect(icon.style.transition).toBe("none");
    expect(icon.style.zIndex).toBe("");
  });
});

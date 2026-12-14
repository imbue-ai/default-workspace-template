// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { recordingFailureConnection, refusedWith } from "../testing/failures";
import { desktopRecord } from "../testing/records";
import { WallpaperChooserDialog, isSameWallpaper } from "./WallpaperChooserDialog";
import type { WallpaperChooserDialogAttrs } from "./WallpaperChooserDialog";

afterEach(unmountViews);

const HARBOUR = { kind: "bundled" as const, name: "harbour", url: "/wallpapers/bundled/harbour" };
const DAWN = { kind: "bundled" as const, name: "dawn", url: "/wallpapers/bundled/dawn" };

function render(overrides: Partial<WallpaperChooserDialogAttrs> = {}): WallpaperChooserDialogAttrs {
  const attrs: WallpaperChooserDialogAttrs = {
    desktop: desktopRecord("home", { name: "Home" }),
    wallpapers: [HARBOUR, DAWN],
    loadError: null,
    failureConnection: recordingFailureConnection(),
    onRetry: vi.fn(),
    onFailure: vi.fn(),
    onPick: vi.fn(async () => undefined),
    onAddWallpaper: vi.fn(),
    onGenerateWallpaper: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  mountView(() => m(WallpaperChooserDialog, attrs));
  return attrs;
}

function card(): HTMLElement {
  return document.querySelector("[data-wallpaper-chooser]") as HTMLElement;
}

function press(wallpaper: string): void {
  (card().querySelector(`[data-wallpaper="${wallpaper}"]`) as HTMLButtonElement).click();
  m.redraw.sync();
}

function pressed(): string[] {
  return [...card().querySelectorAll<HTMLButtonElement>("[data-wallpaper]")]
    .filter((swatch) => swatch.getAttribute("aria-pressed") === "true")
    .map((swatch) => swatch.getAttribute("data-wallpaper") as string);
}

/** Let the pick's promise settle and the view take its outcome. */
async function settled(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
  m.redraw.sync();
}

describe("WallpaperChooserDialog", () => {
  it("offers the default and every wallpaper as bare tiles, and makes the one pressed the desktop's at once", async () => {
    const attrs = render();
    expect(card().querySelector('[role="group"]')?.getAttribute("aria-label")).toBe("Wallpaper of Home");
    expect(
      [...card().querySelectorAll("[data-wallpaper]")].map((swatch) => swatch.getAttribute("data-wallpaper")),
    ).toEqual(["default", "bundled:harbour", "bundled:dawn"]);
    expect(card().querySelector('[data-wallpaper="bundled:dawn"]')?.getAttribute("aria-label")).toBe("dawn");
    expect(pressed()).toEqual(["default"]);
    press("bundled:dawn");
    expect(attrs.onPick).toHaveBeenLastCalledWith({ kind: "bundled", name: "dawn" });
    // Lit while the shell takes it, before the desktop's record says so.
    expect(pressed()).toEqual(["bundled:dawn"]);
    press("default");
    expect(attrs.onPick).toHaveBeenLastCalledWith(null);
    await settled();
  });

  it("has nothing to save: one button, which closes, as Escape and a press outside the card do", () => {
    const attrs = render();
    const actions = card().querySelectorAll('button:not([role="group"] > button)');
    expect([...actions].map((button) => button.textContent)).toEqual(["Done"]);
    (card().querySelector(".wallpaper-chooser-done") as HTMLButtonElement).click();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    (card().parentElement as HTMLElement).dispatchEvent(new MouseEvent("mousedown", { button: 0, bubbles: true }));
    expect(attrs.onClose).toHaveBeenCalledTimes(3);
    expect(attrs.onPick).not.toHaveBeenCalled();
  });

  it("hands a refused pick to the shell to toast, draws nothing of it, and goes back to the desktop's own wallpaper", async () => {
    const refusal = refusedWith(500, null, "boom");
    const attrs = render({ onPick: vi.fn(async () => Promise.reject(refusal)) });
    press("bundled:dawn");
    await settled();
    expect(attrs.onFailure).toHaveBeenCalledWith("The wallpaper couldn't be saved", refusal);
    expect(card().querySelector("[role=alert], .see-details")).toBeNull();
    expect(card().textContent).not.toContain("couldn't");
    expect(pressed()).toEqual(["default"]);
  });

  it("reads a wallpaper the workspace no longer offers as Default", () => {
    render({
      desktop: desktopRecord("home", { name: "Home", wallpaper: { kind: "bundled", name: "retired" } }),
      wallpapers: [HARBOUR],
    });
    expect(pressed()).toEqual(["default"]);
  });

  it("lights the desktop's own wallpaper when it is still on offer", () => {
    render({
      desktop: desktopRecord("home", { name: "Home", wallpaper: { kind: "bundled", name: "harbour" } }),
      wallpapers: [HARBOUR],
    });
    expect(pressed()).toEqual(["bundled:harbour"]);
  });
});

describe("the Add wallpaper tile", () => {
  it("comes after the wallpapers, is no choice of its own, and asks for a wallpaper to be added", () => {
    const attrs = render();
    const tiles = [...card().querySelectorAll('[role="group"] > button')];
    const add = tiles[tiles.length - 2] as HTMLElement;
    expect(tiles[tiles.length - 3]?.getAttribute("data-wallpaper")).toBe("bundled:dawn");
    expect(add.hasAttribute("data-add-wallpaper")).toBe(true);
    expect(add.textContent).toBe("Add");
    expect(add.getAttribute("aria-label")).toBe("Add wallpaper");
    expect(add.querySelector("svg")).not.toBeNull();
    expect(add.hasAttribute("aria-pressed")).toBe(false);
    add.click();
    expect(attrs.onAddWallpaper).toHaveBeenCalledTimes(1);
    expect(attrs.onPick).not.toHaveBeenCalled();
  });

  it("is left out when no window on the desktop takes a draft", () => {
    render({ onAddWallpaper: null });
    expect(card().querySelector("[data-add-wallpaper]")).toBeNull();
  });
});

describe("the Generate wallpaper tile", () => {
  it("comes last, is no choice of its own, and asks for a wallpaper to be generated", () => {
    const attrs = render();
    const tiles = [...card().querySelectorAll('[role="group"] > button')];
    const generate = tiles[tiles.length - 1] as HTMLElement;
    expect(generate.hasAttribute("data-generate-wallpaper")).toBe(true);
    expect(generate.textContent).toBe("Generate");
    expect(generate.getAttribute("aria-label")).toBe("Generate wallpaper");
    expect(generate.querySelector("svg")).not.toBeNull();
    expect(generate.hasAttribute("aria-pressed")).toBe(false);
    generate.click();
    expect(attrs.onGenerateWallpaper).toHaveBeenCalledTimes(1);
    expect(attrs.onAddWallpaper).not.toHaveBeenCalled();
    expect(attrs.onPick).not.toHaveBeenCalled();
  });

  it("is left out when no window on the desktop takes a draft", () => {
    render({ onGenerateWallpaper: null });
    expect(card().querySelector("[data-generate-wallpaper]")).toBeNull();
  });
});

describe("isSameWallpaper", () => {
  it("compares kind and name, and reads two defaults as the same", () => {
    expect(isSameWallpaper(null, null)).toBe(true);
    expect(isSameWallpaper({ kind: "bundled", name: "dawn" }, null)).toBe(false);
    expect(isSameWallpaper({ kind: "bundled", name: "dawn" }, { kind: "file", name: "dawn" })).toBe(false);
    expect(isSameWallpaper({ kind: "bundled", name: "dawn" }, { kind: "bundled", name: "dawn" })).toBe(true);
  });
});

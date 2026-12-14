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
    onSave: vi.fn(async () => undefined),
    onCancel: vi.fn(),
    ...overrides,
  };
  mountView(() => m(WallpaperChooserDialog, attrs));
  return attrs;
}

function card(): HTMLElement {
  return document.querySelector("[data-wallpaper-chooser]") as HTMLElement;
}

function save(): void {
  (card().querySelector(".wallpaper-chooser-save") as HTMLButtonElement).click();
}

function pressed(): string[] {
  return [...card().querySelectorAll<HTMLButtonElement>("[data-wallpaper]")]
    .filter((swatch) => swatch.getAttribute("aria-pressed") === "true")
    .map((swatch) => swatch.getAttribute("data-wallpaper") as string);
}

/** Let the save promise settle and the view take its outcome. */
async function settled(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
  m.redraw.sync();
}

describe("WallpaperChooserDialog", () => {
  it("names the desktop, offers the default and every wallpaper, and saves the picked one", async () => {
    const attrs = render();
    expect(card().textContent).toContain("Wallpaper of Home");
    expect(
      [...card().querySelectorAll("[data-wallpaper]")].map((swatch) => swatch.getAttribute("data-wallpaper")),
    ).toEqual(["default", "bundled:harbour", "bundled:dawn"]);
    expect(pressed()).toEqual(["default"]);
    (card().querySelector('[data-wallpaper="bundled:dawn"]') as HTMLButtonElement).click();
    m.redraw.sync();
    expect(pressed()).toEqual(["bundled:dawn"]);
    save();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith({ kind: "bundled", name: "dawn" });
  });

  it("hands a failed save to the shell to toast, draws nothing of it, and stays open to save again", async () => {
    const refusal = refusedWith(500, null, "boom");
    const attrs = render({ onSave: vi.fn(async () => Promise.reject(refusal)) });
    save();
    await settled();
    expect(attrs.onFailure).toHaveBeenCalledWith("The wallpaper couldn't be changed", refusal);
    expect(card().querySelector("[role=alert], .see-details")).toBeNull();
    expect(card().textContent).not.toContain("couldn't");
    const saveButton = card().querySelector(".wallpaper-chooser-save") as HTMLButtonElement;
    expect(saveButton.disabled).toBe(false);
    save();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledTimes(2);
  });

  it("Escape cancels", () => {
    const attrs = render();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    m.redraw.sync();
    expect(attrs.onCancel).toHaveBeenCalledTimes(1);
  });

  it("reads a wallpaper the workspace no longer offers as Default and saves it as such, clearing the dead reference", async () => {
    const attrs = render({
      desktop: desktopRecord("home", { name: "Home", wallpaper: { kind: "bundled", name: "retired" } }),
      wallpapers: [HARBOUR],
    });
    expect(pressed()).toEqual(["default"]);
    save();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith(null);
  });

  it("leaves a wallpaper that is still on offer selected and saved as itself", async () => {
    const attrs = render({
      desktop: desktopRecord("home", { name: "Home", wallpaper: { kind: "bundled", name: "harbour" } }),
      wallpapers: [HARBOUR],
    });
    expect(pressed()).toEqual(["bundled:harbour"]);
    save();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith({ kind: "bundled", name: "harbour" });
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

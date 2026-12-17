// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { recordingFailureConnection, refusedWith } from "../testing/failures";
import { desktopRecord, themeCatalog, themeRecord } from "../testing/records";
import { MAKE_THEME_IN_CHAT_HINT, THEME_PREVIEW_ELSEWHERE_HINT, ThemeChooserDialog } from "./ThemeChooserDialog";
import type { ThemeChooserDialogAttrs } from "./ThemeChooserDialog";

afterEach(unmountViews);

function render(overrides: Partial<ThemeChooserDialogAttrs> = {}): ThemeChooserDialogAttrs {
  const attrs: ThemeChooserDialogAttrs = {
    desktop: desktopRecord("home", { name: "Home" }),
    onFailure: vi.fn(),
    onSave: vi.fn(async () => undefined),
    onCancel: vi.fn(),
    onPreviewTheme: vi.fn(),
    isDesktopShown: true,
    onClearPreview: vi.fn(),
    onMakeTheme: null,
    themesLoadError: null,
    failureConnection: recordingFailureConnection(),
    onRetryThemes: vi.fn(),
    themes: themeCatalog(
      themeRecord("mac-classic", { name: "Classic Mac" }),
      themeRecord("windows-2000", { name: "Windows 2000" }),
      themeRecord("broken", { available: false, problems: ["parts.css:1: .x is a class"] }),
    ),
    ...overrides,
  };
  mountView(() => m(ThemeChooserDialog, attrs));
  return attrs;
}

function card(): HTMLElement {
  return document.querySelector("[data-theme-chooser]") as HTMLElement;
}

/** Let the save promise settle and the view take its outcome. */
async function settled(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
  m.redraw.sync();
}

describe("ThemeChooserDialog", () => {
  it("saves the picked theme", async () => {
    const attrs = render();
    (card().querySelector('[data-theme="windows-2000"]') as HTMLButtonElement).click();
    (card().querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith({ theme: "windows-2000", isWorkspaceDefault: false });
  });

  it("previews a picked theme at once and drops the preview when the dialog closes", () => {
    const attrs = render();
    (card().querySelector('[data-theme="mac-classic"]') as HTMLButtonElement).click();
    expect(attrs.onPreviewTheme).toHaveBeenLastCalledWith("mac-classic");
    expect(attrs.onSave).not.toHaveBeenCalled();
    unmountViews();
    expect(attrs.onClearPreview).toHaveBeenCalledOnce();
  });

  it("says a picked theme shows only once the user is on the desktop, for a desktop not on screen", () => {
    render();
    expect(card().querySelector("[data-theme-preview-hint]")).toBeNull();
    unmountViews();

    render({ isDesktopShown: false });
    expect(card().querySelector("[data-theme-preview-hint]")?.textContent).toBe(THEME_PREVIEW_ELSEWHERE_HINT);
  });

  it("lists the workspace default once, marked and picked for a desktop on it, and a broken theme as unavailable", async () => {
    const attrs = render({
      themes: { ...themeCatalog(themeRecord("mac-classic", { name: "Classic Mac" })), default: "mac-classic" },
    });
    const defaultTiles = card().querySelectorAll('[data-theme="mac-classic"]');
    expect(defaultTiles).toHaveLength(1);
    const defaultTile = defaultTiles[0] as HTMLButtonElement;
    expect(defaultTile.hasAttribute("data-workspace-default-theme")).toBe(true);
    expect(defaultTile.textContent).toBe("Classic MacDefault");
    expect(defaultTile.getAttribute("aria-pressed")).toBe("true");
    expect(card().querySelectorAll('[aria-pressed="true"]')).toHaveLength(1);
    defaultTile.click();
    (card().querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith({ theme: null, isWorkspaceDefault: false });
    unmountViews();
    const brokenAttrs = render({
      themes: themeCatalog(themeRecord("broken", { available: false, problems: ["no icons"] })),
    });
    const broken = document.querySelectorAll('[data-theme="broken"]');
    const brokenTile = broken[broken.length - 1] as HTMLButtonElement;
    expect(brokenTile.getAttribute("aria-disabled")).toBe("true");
    expect(brokenTile.getAttribute("data-hover-tooltip")).toBe("Unavailable: no icons");
    expect(brokenTile.getAttribute("data-hover-tooltip-tone")).toBe("danger");
    brokenTile.click();
    expect(brokenAttrs.onPreviewTheme).not.toHaveBeenCalled();
  });

  it("says the themes are loading, rather than judging the desktop's theme, until they have been read", async () => {
    const attrs = render({ desktop: desktopRecord("home", { name: "Home", theme: "mac-classic" }), themes: null });

    expect(card().querySelector("[data-themes-loading]")?.textContent).toBe("Loading themes…");
    expect(card().querySelector("[data-theme-unavailable]")).toBeNull();
    expect(card().querySelector("[data-theme]")).toBeNull();
    (card().querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith({ theme: "mac-classic", isWorkspaceDefault: false });
  });

  it("pictures an unavailable theme without loading its icons, which are not served", () => {
    render({ themes: themeCatalog(themeRecord("broken", { available: false, problems: ["no icons"] })) });
    const brokenTile = card().querySelector('[data-theme="broken"]') as HTMLButtonElement;
    expect(brokenTile.querySelector("img")).toBeNull();
    expect(brokenTile.querySelector("svg")).not.toBeNull();
  });

  it("makes a picked theme the workspace default when that box is checked", async () => {
    const attrs = render();
    (card().querySelector('[data-theme="mac-classic"]') as HTMLButtonElement).click();
    m.redraw.sync();
    const asDefault = card().querySelector("[data-theme-as-workspace-default]") as HTMLInputElement;
    asDefault.checked = true;
    asDefault.dispatchEvent(new Event("change", { bubbles: true }));
    (card().querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith({ theme: "mac-classic", isWorkspaceDefault: true });
  });

  it("says a saved theme is not available, and offers no workspace default for it", async () => {
    const attrs = render({ desktop: desktopRecord("home", { name: "Home", theme: "gone" }) });

    expect(card().querySelector("[data-theme-unavailable]")?.textContent).toBe(
      "This desktop's theme, gone, is not available, so it wears the standard look.",
    );
    expect(card().querySelector("[data-theme-as-workspace-default]")).toBeNull();
    (card().querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledWith({ theme: "gone", isWorkspaceDefault: false });

    (card().querySelector('[data-theme="mac-classic"]') as HTMLButtonElement).click();
    m.redraw.sync();
    expect(card().querySelector("[data-theme-unavailable]")).toBeNull();
    expect(card().querySelector("[data-theme-as-workspace-default]")).not.toBeNull();
  });

  it("hands a failed save to the shell to toast, draws nothing of it, and stays open to save again", async () => {
    const refusal = refusedWith(500, null, "boom");
    const attrs = render({ onSave: vi.fn(async () => Promise.reject(refusal)) });
    (card().querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settled();
    expect(attrs.onFailure).toHaveBeenCalledWith("The theme couldn't be saved", refusal);
    expect(card().querySelector("[role=alert], .see-details")).toBeNull();
    expect(card().textContent).not.toContain("couldn't");
    (card().querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settled();
    expect(attrs.onSave).toHaveBeenCalledTimes(2);
  });

  it("Escape cancels", () => {
    const attrs = render();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    m.redraw.sync();
    expect(attrs.onCancel).toHaveBeenCalledTimes(1);
  });
});

describe("the dimming behind the dialog", () => {
  it("is there until a theme is pressed, and stays away from then on", () => {
    render();
    const overlay = (): Element => document.querySelector(".modal-overlay") as Element;
    expect(overlay().classList.contains("bg-scrim")).toBe(true);

    (card().querySelector('[data-theme="mac-classic"]') as HTMLButtonElement).click();
    m.redraw.sync();

    expect(overlay().classList.contains("bg-scrim")).toBe(false);
  });
});

describe("the tiles' pictures", () => {
  it("draws the workspace's mark for a built-in theme with no icons, a palette for an added one, and a theme's own icon otherwise", () => {
    render({
      themes: themeCatalog(
        themeRecord("mac-classic", { name: "Classic Mac" }),
        themeRecord("mine", { source: "workspace", icons: null }),
      ),
    });

    expect(card().querySelector('[data-theme="standard"] [data-theme-picture="mark"] svg')).not.toBeNull();
    expect(card().querySelector('[data-theme="mine"] [data-theme-picture="palette"] svg')).not.toBeNull();
    expect(card().querySelector('[data-theme="mac-classic"] img')?.getAttribute("src")).toBe(
      "/api/themes/mac-classic/icons/files.png?v=rev-mac-classic",
    );
  });
});

describe("Make your own...", () => {
  it("offers a tile that drafts the theme into a chat, when a chat can take the draft", () => {
    const onMakeTheme = vi.fn();
    render({ onMakeTheme });

    (card().querySelector("[data-make-theme]") as HTMLElement).click();

    expect(onMakeTheme).toHaveBeenCalledTimes(1);
    expect(card().querySelector("[data-make-theme-hint]")).toBeNull();
  });

  it("says where to ask instead, with no tile, when no chat can take the draft", () => {
    render({ onMakeTheme: null });

    expect(card().querySelector("[data-make-theme]")).toBeNull();
    expect(card().querySelector("[data-make-theme-hint]")?.textContent).toBe(MAKE_THEME_IN_CHAT_HINT);
  });
});

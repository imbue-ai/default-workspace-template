// @vitest-environment jsdom
import "../testing/dom";
import { STILL_BODY_SPAN } from "@imbue/workspace-ui/src/character/appearance";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { recordingFailureConnection } from "../testing/failures";
import { AvatarChooserDialog } from "./AvatarChooserDialog";
import type { AvatarChooserDialogAttrs } from "./AvatarChooserDialog";

afterEach(() => {
  unmountViews();
  vi.unstubAllGlobals();
  document.querySelectorAll("iframe").forEach((frame) => frame.remove());
});

function render(overrides: Partial<AvatarChooserDialogAttrs> = {}): HTMLElement {
  // jsdom has no matchMedia, which the workspace character asks about reduced motion.
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
  const attrs: AvatarChooserDialogAttrs = {
    designs: [
      { id: "imbue-character", label: "Imbue", source_path: null },
      { id: "gummy-seal", label: "Gummy seal", source_path: null },
      { id: "mine", label: "Mine", source_path: "/tmp/mine.svg" },
    ],
    loadError: null,
    failureConnection: recordingFailureConnection(),
    onRetry: vi.fn(),
    selected: "mine",
    onSelect: vi.fn(),
    onDesignOwn: vi.fn(),
    designOwnDisabledReason: "This needs Chat on this desktop.",
    onClose: vi.fn(),
    onDownloadFailed: vi.fn(),
    ...overrides,
  };
  const root = mountView(() => m(AvatarChooserDialog, attrs));
  return root.querySelector("[data-avatar-chooser]") as HTMLElement;
}

describe("AvatarChooserDialog", () => {
  it("lists every design as a still preview with the selection marked, and selects on click", () => {
    const onSelect = vi.fn();
    const dialog = render({ onSelect });
    const cells = dialog.querySelectorAll<HTMLElement>("[data-avatar-design]");
    expect([...cells].map((cell) => cell.getAttribute("data-avatar-design"))).toEqual([
      "imbue-character",
      "gummy-seal",
      "mine",
    ]);
    expect([...cells].map((cell) => cell.getAttribute("aria-pressed"))).toEqual(["false", "false", "true"]);
    expect(cells[1].querySelector("img")?.getAttribute("src")).toBe(
      "/api/avatars/gummy-seal/image.svg?mood=idle&preview=1",
    );
    // Each choice is a tile and its picture the avatar part, which a theme dresses as it does the taskbar's: the
    // workspace's own character drawn live, in the theme's avatar colour, and every other design as its image.
    expect([...cells].map((cell) => cell.getAttribute("data-part"))).toEqual(["tile", "tile", "tile"]);
    const pictures = [...cells].map((cell) => cell.querySelector('[data-part="avatar"]')!);
    expect(pictures.map((picture) => picture.tagName.toLowerCase())).toEqual(["span", "img", "img"]);
    expect(pictures[0].querySelector("canvas[data-character-body]")).not.toBeNull();
    expect(pictures.map((picture) => picture.getAttribute("data-avatar-kind"))).toEqual([
      "character",
      "image",
      "image",
    ]);
    expect(cells[0].querySelector("img")).toBeNull();
    // Drawn live, the character spans as much of its 56 px box as a still's body does of the stills beside it.
    expect(parseFloat((pictures[0] as HTMLElement).style.width)).toBeCloseTo(56 * STILL_BODY_SPAN);
    cells[1].click();
    expect(onSelect).toHaveBeenCalledWith("gummy-seal");
    const source = dialog.querySelector("[data-avatar-source]") as HTMLAnchorElement;
    expect(source.getAttribute("href")).toBe("/api/avatars/mine/source.svg");
    expect(source.getAttribute("data-hover-tooltip")).toBe("/tmp/mine.svg");
    source.click();
    expect(document.querySelector("iframe[hidden]")?.getAttribute("src")).toBe("/api/avatars/mine/source.svg");
  });

  it("starts the design chat, or says why it cannot", () => {
    const onDesignOwn = vi.fn();
    const button = render({ onDesignOwn }).querySelector(".avatar-design-own") as HTMLButtonElement;
    expect(button.getAttribute("aria-disabled")).toBeNull();
    expect(button.parentElement?.lastElementChild).toBe(button);
    button.click();
    expect(onDesignOwn).toHaveBeenCalledTimes(1);
    const disabled = render({ onDesignOwn: null }).querySelector(".avatar-design-own") as HTMLButtonElement;
    expect(disabled.getAttribute("aria-disabled")).toBe("true");
    expect(disabled.getAttribute("data-hover-tooltip")).toBe("This needs Chat on this desktop.");
  });

  it("shows the loading and error states, and closes on Done, which holds the focus when it opens", () => {
    const loading = render({ designs: null });
    expect(loading.querySelector("[role='status']")?.textContent).toBe("Loading designs…");
    expect(loading.querySelector("[data-avatar-source]")).toBeNull();
    // A list that could not be read shows the shared failure state in place of the grid: its reason behind See
    // details, Try again, and the agent its failure owes.
    const onRetry = vi.fn();
    const failureConnection = recordingFailureConnection();
    const failed = render({
      designs: null,
      loadError: { message: "Avatar designs couldn't be loaded.", details: "HTTP 500", isHelpOwed: true },
      failureConnection,
      onRetry,
    });
    const state = failed.querySelector(".avatar-designs-failure.failure-state") as HTMLElement;
    expect(state.querySelector(".failure-state-message")?.textContent).toBe("Avatar designs couldn't be loaded.");
    expect(state.querySelector(".see-details pre")?.textContent).toBe("HTTP 500");
    expect([...state.querySelectorAll("button")].map((button) => button.textContent)).toEqual([
      "Try again",
      "Ask an agent to fix this",
    ]);
    (state.querySelector(".failure-state-action") as HTMLButtonElement).click();
    expect(onRetry).toHaveBeenCalledTimes(1);
    unmountViews();
    const onClose = vi.fn();
    const done = render({ onClose }).querySelector(".avatar-chooser-done") as HTMLElement;
    expect(document.activeElement).toBe(done);
    done.click();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

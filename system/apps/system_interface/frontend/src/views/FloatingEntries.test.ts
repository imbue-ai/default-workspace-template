// @vitest-environment jsdom
import "../testing/dom";
import { paintCount } from "@imbue/workspace-ui/src/testing/canvas";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { appRecord, avatarStateRecord, windowRecord } from "../testing/records";
import { FloatingEntries } from "./FloatingEntries";
import type { FloatingEntriesAttrs } from "./FloatingEntries";
import type { TaskbarEntry } from "../reducers/desktopState";

afterEach(unmountViews);

const buddy = appRecord("buddy", { pin: { path: "/", style: "avatar", scope: "linked", default_mode: "floating" } });

/** The fixture's entry: the pinned window of an app whose pin declares the avatar, shown plain and minimized. */
function pinnedEntry(overrides: Partial<TaskbarEntry> = {}): TaskbarEntry {
  return {
    window: windowRecord("win-9", "buddy", "/", { is_pinned: true }),
    app: buddy,
    // The window's own title, which names the page it is on rather than the app.
    title: "Planning the garden",
    isMinimized: true,
    isDetached: false,
    isFocused: false,
    isPinned: true,
    look: {
      mode: "floating",
      style: "plain",
      declaredStyle: "avatar",
      position: { x: 0.5, y: 0.5 },
      isWindowShown: true,
    },
    ...overrides,
  };
}

function render(overrides: Partial<FloatingEntriesAttrs> = {}): HTMLElement {
  const attrs: FloatingEntriesAttrs = {
    avatar: avatarStateRecord(),
    entries: [pinnedEntry()],
    isAvatarHeld: false,
    avatarLandingCount: 0,
    rectOf: () => ({ x: 500, y: 400, width: 56, height: 56 }),
    openMenuWindowId: null,
    onClick: vi.fn(),
    ...overrides,
  };
  const root = mountView(() => m(FloatingEntries, attrs));
  return root.querySelector("[data-floating-entries]") as HTMLElement;
}

describe("FloatingEntries", () => {
  it("draws each entry at its box with the contract's selectors, and is otherwise inert", () => {
    const onClick = vi.fn();
    const layer = render({ onClick });
    expect(layer.classList.contains("pointer-events-none")).toBe(true);
    const entry = layer.querySelector('[data-pinned-entry="buddy"]') as HTMLElement;
    expect(entry.getAttribute("data-entry-mode")).toBe("floating");
    expect(entry.getAttribute("data-entry-style")).toBe("plain");
    expect(entry.getAttribute("data-minimized")).toBe("true");
    expect(entry.getAttribute("data-detached")).toBe("false");
    expect(entry.getAttribute("aria-pressed")).toBe("false");
    expect(entry.getAttribute("aria-label")).toBe("Buddy");
    // A plain entry keeps the shared below placement; only the avatar's bubble goes above.
    expect(entry.getAttribute("data-hover-tooltip-placement")).toBeNull();
    expect(entry.style.left).toBe("500px");
    expect(entry.style.top).toBe("400px");
    expect(entry.style.width).toBe("56px");
    expect(entry.querySelector("svg")).not.toBeNull();
    entry.click();
    expect(onClick).toHaveBeenCalledWith("win-9");
    // The entry's menu is the shell's element menu, which a right-click left alone reaches.
    const rightClick = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    entry.dispatchEvent(rightClick);
    expect(rightClick.defaultPrevented).toBe(false);
  });

  it("names the app, not the page its window is on", () => {
    const entry = render().querySelector('[data-pinned-entry="buddy"]') as HTMLElement;
    expect(entry.getAttribute("aria-label")).toBe("Buddy");
    expect(entry.getAttribute("data-hover-tooltip")).toBe("Buddy");
  });

  it("marks and dims an entry whose window is shown in its own desktop window, like a minimized one", () => {
    const layer = render({ entries: [pinnedEntry({ isMinimized: false, isDetached: true })] });
    const entry = layer.querySelector('[data-pinned-entry="buddy"]') as HTMLElement;
    expect(entry.getAttribute("data-minimized")).toBe("false");
    expect(entry.getAttribute("data-detached")).toBe("true");
    expect(entry.classList.contains("opacity-dimmed")).toBe(true);
  });

  it("does not dim the avatar when its window is away, the way it dims a plain entry", () => {
    const away = { isMinimized: false, isDetached: true } as const;
    const plain = render({ entries: [pinnedEntry(away)] });
    expect(
      (plain.querySelector('[data-pinned-entry="buddy"]') as HTMLElement).classList.contains("opacity-dimmed"),
    ).toBe(true);
    unmountViews();

    const avatar = render({
      entries: [
        pinnedEntry({
          ...away,
          look: {
            mode: "floating",
            style: "avatar",
            declaredStyle: "avatar",
            position: { x: 0.5, y: 0.5 },
            isWindowShown: true,
          },
        }),
      ],
    });
    const entry = avatar.querySelector('[data-pinned-entry="buddy"]') as HTMLElement;
    expect(entry.getAttribute("data-detached")).toBe("true");
    expect(entry.classList.contains("opacity-dimmed")).toBe(false);
  });

  it("draws the avatar wearing the mood in the avatar style, marked stale when the status may be old", () => {
    const layer = render({
      entries: [
        pinnedEntry({
          isMinimized: false,
          isFocused: true,
          look: { mode: "floating", style: "avatar", declaredStyle: "avatar", position: null, isWindowShown: true },
        }),
      ],
      avatar: avatarStateRecord({ design: "jelly-cat", status: { mood: "working", is_stale: true } }),
    });
    const entry = layer.querySelector('[data-pinned-entry="buddy"]') as HTMLElement;
    expect(entry.getAttribute("data-entry-style")).toBe("avatar");
    expect(entry.getAttribute("data-mood")).toBe("working");
    expect(entry.getAttribute("data-stale")).toBe("true");
    expect(entry.getAttribute("aria-label")).toBe("Buddy (status may be out of date)");
    // Above, so the bubble lands on the backdrop rather than on the taskbar the entry floats over.
    expect(entry.getAttribute("data-hover-tooltip")).toBe("Buddy (status may be out of date)");
    expect(entry.getAttribute("data-hover-tooltip-placement")).toBe("above");
    expect(entry.querySelector("svg")).toBeNull();
    const image = entry.querySelector("img") as HTMLImageElement;
    expect(image.getAttribute("src")).toBe("/api/avatars/jelly-cat/image.svg?mood=working");
    // A load that fails falls back to the default design at the same mood.
    image.dispatchEvent(new Event("error"));
    expect(image.getAttribute("src")).toBe("/api/avatars/gummy-seal/image.svg?mood=working");
  });

  it("paints nothing behind the icon in the plain style: no surface, no border, no padding", () => {
    // The icon carries its own tile, so a surface and 8px of padding here framed it in a second
    // one -- the pale edge around the drawing. What the box still owns is the shadow and the
    // corner it is cast around.
    const layer = render({ entries: [pinnedEntry({ isMinimized: false })] });
    const entry = layer.querySelector('[data-pinned-entry="buddy"]') as HTMLElement;
    for (const painted of ["border", "p-2", "bg-surface-raised", "bg-surface-raised/90", "rounded-2xl"]) {
      expect(entry.classList.contains(painted)).toBe(false);
    }
    for (const kept of ["border-0", "bg-transparent", "p-0", "rounded-squircle", "shadow-raised"]) {
      expect(entry.classList.contains(kept)).toBe(true);
    }
  });

  it("draws nothing with no floating entries", () => {
    expect(render({ entries: [] }).querySelectorAll("[data-pinned-entry]")).toHaveLength(0);
  });
});

describe("the avatar held out of sight", () => {
  const avatarLook = {
    mode: "floating",
    style: "avatar",
    declaredStyle: "avatar",
    position: { x: 0.5, y: 0.5 },
    isWindowShown: true,
  } as const;

  it("is laid out where it is but unseen and out of reach, while the plain entries stay", () => {
    const plain = appRecord("notes", {
      pin: { path: "/", style: "plain", scope: "linked", default_mode: "floating" },
    });
    const layer = render({
      isAvatarHeld: true,
      entries: [
        pinnedEntry({ look: avatarLook }),
        pinnedEntry({ window: windowRecord("win-8", "notes", "/", { is_pinned: true }), app: plain }),
      ],
    });
    const avatar = layer.querySelector('[data-pinned-entry="buddy"]') as HTMLElement;
    expect(avatar.classList.contains("invisible")).toBe(true);
    expect(avatar.getAttribute("data-held")).toBe("true");
    expect(avatar.style.left).toBe("500px");
    const other = layer.querySelector('[data-pinned-entry="notes"]') as HTMLElement;
    expect(other.classList.contains("invisible")).toBe(false);
    expect(other.getAttribute("data-held")).toBeNull();
  });

  it("holds the imbue character still while it is held, and lets it move once let go", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
    );
    vi.useFakeTimers();
    try {
      let isAvatarHeld = true;
      const root = mountView(() =>
        m(FloatingEntries, {
          avatar: avatarStateRecord({ design: "imbue-character" }),
          entries: [pinnedEntry({ look: avatarLook })],
          isAvatarHeld,
          avatarLandingCount: 0,
          rectOf: () => ({ x: 500, y: 400, width: 56, height: 56 }),
          openMenuWindowId: null,
          onClick: vi.fn(),
          onContextMenu: vi.fn(),
        }),
      );
      const held = paintCount(root);
      await vi.advanceTimersByTimeAsync(16 * 30);
      expect(paintCount(root)).toBe(held);

      isAvatarHeld = false;
      m.redraw.sync();
      await vi.advanceTimersByTimeAsync(16 * 30);
      expect(paintCount(root)).toBeGreaterThan(held + 10);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });

  it("is seen once let go", () => {
    const avatar = render({ entries: [pinnedEntry({ look: avatarLook })] }).querySelector(
      '[data-pinned-entry="buddy"]',
    ) as HTMLElement;
    expect(avatar.classList.contains("invisible")).toBe(false);
    expect(avatar.getAttribute("data-held")).toBeNull();
  });
});

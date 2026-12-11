import { describe, expect, it } from "vitest";
import { EMPTY_LAYOUT, STANDARD_WINDOW_SETTINGS } from "../model/records";
import type { Layout, WindowSettings } from "../model/records";
import { desktopRecord, layoutRecord, placementRecord, windowRecord } from "../testing/records";
import { cascadeFrame, openFrame } from "./frames";
import {
  dropStalePlacements,
  effectivePlacements,
  focusedWindowId,
  mostRecentlyFocusedWindowOfApp,
  placementOf,
  withDeclaredWindowsPlaced,
  withWindowDetached,
  withWindowFrame,
  withWindowMinimized,
  withWindowPlacedOnOpen,
  withWindowRaised,
  withWindowReattached,
  withWindowRestored,
  withWindowState,
  withoutPlacement,
} from "./stack";

const desktop = desktopRecord("home", {
  windows: [
    windowRecord("win-1", "docs", "/a"),
    windowRecord("win-2", "notes", "/b"),
    windowRecord("win-3", "docs", "/c"),
  ],
});

function layoutOf(...ids: string[]): Layout {
  return layoutRecord(
    ids.map((id) => placementRecord(id)),
    "2026-09-19T00:00:00Z",
  );
}

describe("effectivePlacements", () => {
  it("reads a missing placement as minimized at the bottom of the stack with the next cascade frame", () => {
    const placements = effectivePlacements(layoutOf("win-2"), desktop);
    expect(placements.map((placement) => placement.window_id)).toEqual(["win-1", "win-3", "win-2"]);
    expect(placements[0]).toEqual({
      window_id: "win-1",
      frame: cascadeFrame(1),
      state: "NORMAL",
      is_minimized: true,
      is_detached: false,
    });
    expect(placements[2].is_minimized).toBe(false);
  });

  it("drops a placement of a window the desktop no longer holds", () => {
    const placements = effectivePlacements(layoutOf("win-gone", "win-1"), desktop);
    expect(placements.map((placement) => placement.window_id)).toEqual(["win-2", "win-3", "win-1"]);
  });
});

describe("withDeclaredWindowsPlaced", () => {
  const backdrop = { width: 1280, height: 672 };
  const corner: WindowSettings = { ...STANDARD_WINDOW_SETTINGS, opens_at: "bottom_left" };
  const settingsOf = (app: string): WindowSettings | null =>
    app === "notes" ? corner : app === "docs" ? STANDARD_WINDOW_SETTINGS : null;

  it("places each never-placed window whose app declares where it first shows there, minimized below the stack", () => {
    const placed = withDeclaredWindowsPlaced(layoutOf("win-1"), desktop, backdrop, settingsOf);
    expect(placed.placements).toEqual([
      {
        window_id: "win-2",
        frame: openFrame(corner, backdrop, 1),
        state: "NORMAL",
        is_minimized: true,
        is_detached: false,
      },
      placementRecord("win-1"),
    ]);
    // An undeclared app's window (win-3) is left to the default, and an app the inventory lacks to nothing.
    expect(withDeclaredWindowsPlaced(placed, desktop, backdrop, settingsOf)).toBe(placed);
    expect(withDeclaredWindowsPlaced(layoutOf("win-1"), desktop, backdrop, () => null).placements).toHaveLength(1);
  });

  it("counts the placements of the desktop's windows alone, as the shell's read of the layout holds no other", () => {
    const narrow: WindowSettings = { ...STANDARD_WINDOW_SETTINGS, open_width: 260 };
    const placed = withDeclaredWindowsPlaced(layoutOf("win-gone", "win-1"), desktop, backdrop, (app) =>
      app === "notes" ? narrow : null,
    );
    expect(placed.placements[0]).toMatchObject({ window_id: "win-2", frame: openFrame(narrow, backdrop, 1) });
  });

  it("leaves a pinned window to the shell, which reads it at the pinned frame", () => {
    const withPinned = desktopRecord("home", {
      windows: [windowRecord("win-p", "notes", "/", { is_pinned: true }), ...desktop.windows],
    });
    const placed = withDeclaredWindowsPlaced(layoutOf("win-1"), withPinned, backdrop, settingsOf);
    expect(placed.placements.map((placement) => placement.window_id)).toEqual(["win-2", "win-1"]);
  });
});

describe("focus", () => {
  it("is the last placement that is not minimized, or nothing", () => {
    expect(focusedWindowId([placementRecord("win-1"), placementRecord("win-2", { is_minimized: true })])).toBe(
      "win-1",
    );
    expect(focusedWindowId([placementRecord("win-1", { is_minimized: true })])).toBeNull();
  });

  it("finds the app's window nearest the top of the stack, minimized or not", () => {
    const layout: Layout = layoutRecord([
      placementRecord("win-3"),
      placementRecord("win-1", { is_minimized: true }),
      placementRecord("win-2"),
    ]);
    expect(mostRecentlyFocusedWindowOfApp(layout, desktop, "docs")?.id).toBe("win-1");
    expect(mostRecentlyFocusedWindowOfApp(layout, desktop, "notes")?.id).toBe("win-2");
    expect(mostRecentlyFocusedWindowOfApp(layout, desktop, "files")).toBeNull();
  });
});

describe("the verbs", () => {
  const layout = layoutOf("win-1", "win-2");

  it("raise moves the placement to the top and un-minimizes it", () => {
    const minimized: Layout = {
      ...layout,
      placements: [placementRecord("win-1", { is_minimized: true }), placementRecord("win-2")],
    };
    const raised = withWindowRaised(minimized, "win-1");
    expect(raised.placements.map((placement) => placement.window_id)).toEqual(["win-2", "win-1"]);
    expect(raised.placements[1].is_minimized).toBe(false);
  });

  it("minimize leaves the placement where it stands", () => {
    const minimized = withWindowMinimized(layout, "win-1");
    expect(minimized.placements.map((placement) => placement.window_id)).toEqual(["win-1", "win-2"]);
    expect(minimized.placements[0].is_minimized).toBe(true);
  });

  it("restore puts the window on top, shown and normal", () => {
    const snapped: Layout = {
      ...layout,
      placements: [placementRecord("win-1", { state: "MAXIMIZED", is_minimized: true })],
    };
    const restored = withWindowRestored(snapped, "win-1");
    expect(restored.placements[0]).toMatchObject({ window_id: "win-1", state: "NORMAL", is_minimized: false });
  });

  it("a state or a frame keeps the other and raises", () => {
    const snapped = withWindowState(layout, "win-1", "SNAPPED_LEFT");
    expect(snapped.placements[1]).toMatchObject({ window_id: "win-1", state: "SNAPPED_LEFT", frame: cascadeFrame(0) });
    const frame = { x: 0.2, y: 0.2, width: 0.4, height: 0.4 };
    const placed = withWindowFrame(snapped, "win-1", frame);
    expect(placed.placements[1]).toMatchObject({ window_id: "win-1", state: "NORMAL", frame });
  });

  it("a verb that changes nothing answers the same layout", () => {
    expect(withWindowRaised(layout, "win-2")).toBe(layout);
    expect(withWindowState(layout, "win-2", "NORMAL")).toBe(layout);
    expect(withWindowFrame(layout, "win-2", layout.placements[1].frame)).toBe(layout);
    const minimized = withWindowMinimized(layout, "win-1");
    expect(withWindowMinimized(minimized, "win-1")).toBe(minimized);
    expect(withWindowRaised(layout, "win-1")).not.toBe(layout);
  });

  it("a verb on a window with no placement starts from the default", () => {
    const raised = withWindowRaised(EMPTY_LAYOUT, "win-9");
    expect(raised.placements).toEqual([{ ...placementRecord("win-9"), frame: cascadeFrame(0) }]);
    expect(placementOf(layoutOf("win-1"), "win-9").is_minimized).toBe(true);
  });

  it("without and stale drops answer the same layout when nothing changes", () => {
    expect(withoutPlacement(layout, "win-9")).toBe(layout);
    expect(withoutPlacement(layout, "win-1").placements.map((placement) => placement.window_id)).toEqual(["win-2"]);
    expect(dropStalePlacements(layout, new Set(["win-1", "win-2"]))).toBe(layout);
    expect(dropStalePlacements(layout, new Set(["win-2"])).placements).toHaveLength(1);
  });

  it("an open lands on top at the next cascade frame", () => {
    const opened = withWindowPlacedOnOpen(layout, desktop, "win-3", STANDARD_WINDOW_SETTINGS, null);
    expect(opened.placements[2]).toEqual({
      window_id: "win-3",
      frame: cascadeFrame(2),
      state: "NORMAL",
      is_minimized: false,
      is_detached: false,
    });
  });

  it("an open counts the placements of the desktop's other windows alone, as the shell's read holds no other", () => {
    const opened = withWindowPlacedOnOpen(
      layoutOf("win-gone", "win-1"),
      desktop,
      "win-3",
      STANDARD_WINDOW_SETTINGS,
      null,
    );
    expect(opened.placements[2]).toMatchObject({ window_id: "win-3", frame: cascadeFrame(1) });
  });

  it("an open of an app that declares where its windows first show lands there, counting no placement of its own", () => {
    const backdrop = { width: 1280, height: 672 };
    const narrow: WindowSettings = { ...STANDARD_WINDOW_SETTINGS, open_width: 260 };
    expect(withWindowPlacedOnOpen(layout, desktop, "win-3", narrow, backdrop).placements[2].frame).toEqual(
      openFrame(narrow, backdrop, 2),
    );
    // The placement the layout was read with for the new window does not count as one placed before it.
    const readWithIt = layoutOf("win-3", "win-1");
    const opened = withWindowPlacedOnOpen(readWithIt, desktop, "win-3", narrow, backdrop);
    expect(opened.placements.map((placement) => placement.window_id)).toEqual(["win-1", "win-3"]);
    expect(opened.placements[1].frame).toEqual(openFrame(narrow, backdrop, 1));
  });

  it("pulls a window out where it stands, with its frame kept, and every showing verb brings it back", () => {
    const layout = layoutOf("win-1", "win-2", "win-3");
    const detached = withWindowDetached(layout, "win-2");
    expect(detached.placements.map((placement) => placement.window_id)).toEqual(["win-1", "win-2", "win-3"]);
    expect(detached.placements[1]).toMatchObject({ is_detached: true, is_minimized: false, frame: cascadeFrame(0) });
    // Focus skips a pulled-out window as it skips a minimized one.
    expect(focusedWindowId(withWindowDetached(detached, "win-3").placements)).toBe("win-1");
    // Back at its kept frame, on top, normal.
    const returned = withWindowReattached(detached, "win-2", null);
    expect(returned.placements[2]).toMatchObject({
      window_id: "win-2",
      is_detached: false,
      state: "NORMAL",
      frame: cascadeFrame(0),
    });
    // Back where a drop back onto the desktop named, clamped into the square.
    const dropped = withWindowReattached(detached, "win-2", { x: 0.8, y: 0.9, width: 0.5, height: 0.5 });
    expect(dropped.placements[2].frame).toEqual({ x: 0.5, y: 0.5, width: 0.5, height: 0.5 });
    // Every verb that shows the window on the desktop brings it back.
    expect(withWindowRaised(detached, "win-2").placements[2].is_detached).toBe(false);
    expect(withWindowRestored(detached, "win-2").placements[2].is_detached).toBe(false);
    expect(withWindowState(detached, "win-2", "MAXIMIZED").placements[2].is_detached).toBe(false);
    expect(withWindowFrame(detached, "win-2", cascadeFrame(3)).placements[2].is_detached).toBe(false);
    // Minimize keeps the window out.
    const hidden = withWindowMinimized(detached, "win-2");
    expect(hidden.placements[1]).toMatchObject({ is_detached: true, is_minimized: true });
    expect(focusedWindowId(hidden.placements)).toBe("win-3");
    expect(withWindowDetached(hidden, "win-2").placements[1]).toMatchObject({
      is_detached: true,
      is_minimized: false,
    });
    expect(withWindowReattached(hidden, "win-2", null).placements[2]).toMatchObject({
      is_detached: false,
      is_minimized: false,
    });
    // Pulling out a window already out changes nothing (no gesture to save).
    expect(withWindowDetached(detached, "win-2")).toBe(detached);
  });
});

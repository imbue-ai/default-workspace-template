/**
 * The stack (desktop-interface plan section 3.4): one client's placements of one desktop, back to
 * front, and the verbs over them, mirroring ``shell/desktop_document.py``. A window the layout
 * has no placement for reads as minimized at the bottom of the stack with a cascaded frame; the
 * focused window is the last placement that is shown (neither minimized nor pulled out into a
 * desktop window of the chrome's own). A verb that changes nothing answers the same layout object,
 * which is how the store tells a gesture from a no-op. Nothing here reads the DOM.
 */

import type { Desktop, Frame, Layout, Placement, WindowRecord, WindowSettings, WindowState } from "../model/records";
import { isSamePlacement } from "../model/records";
import type { PixelSize } from "./frames";
import { cascadeFrame, clampFrameIntoUnitSquare, isOpenFrameDeclared, openFrame } from "./frames";

/** What a window with no placement reads as: the cascade frame at the bottom of the stack, minimized. */
export function defaultPlacement(windowId: string, storedCount: number): Placement {
  return {
    window_id: windowId,
    frame: cascadeFrame(storedCount),
    state: "NORMAL",
    is_minimized: true,
    is_detached: false,
  };
}

/** The placement an open writes for the requesting client: at ``frame``, normal, shown. */
export function openedPlacement(windowId: string, frame: Frame): Placement {
  return { window_id: windowId, frame, state: "NORMAL", is_minimized: false, is_detached: false };
}

/** The layout with a placement for each window the client has never placed whose app declares where or at what
 *  size its windows first show, but a pinned one, whose first frame is the shell's: at its ``openFrame`` for
 *  ``backdrop``, normal, minimized, at the bottom of the stack in opening order. What the shell's read of a client's
 *  layout gives, so the first restore of such a window lands where its app says rather than at the cascade; the
 *  same object when there is none. */
export function withDeclaredWindowsPlaced(
  layout: Layout,
  desktop: Desktop,
  backdrop: PixelSize,
  settingsOf: (app: string) => WindowSettings | null,
): Layout {
  const placed = new Set(layout.placements.map((placement) => placement.window_id));
  const placedCount = placedCountOf(layout, desktop.windows);
  const missing: Placement[] = [];
  for (const window of desktop.windows) {
    const settings = settingsOf(window.app);
    if (window.is_pinned || placed.has(window.id) || settings === null || !isOpenFrameDeclared(settings)) continue;
    missing.push({
      window_id: window.id,
      frame: openFrame(settings, backdrop, placedCount),
      state: "NORMAL",
      is_minimized: true,
      is_detached: false,
    });
  }
  return missing.length === 0 ? layout : { ...layout, placements: [...missing, ...layout.placements] };
}

/** How many of the layout's placements name one of ``windows``: what an open frame is worked out for, as the shell
 *  counts its read of the layout, which holds no placement of a window the desktop no longer has. */
function placedCountOf(layout: Layout, windows: readonly WindowRecord[]): number {
  const ids = new Set(windows.map((window) => window.id));
  return layout.placements.filter((placement) => ids.has(placement.window_id)).length;
}

/** The layout without every placement naming a window the desktop no longer holds. */
export function dropStalePlacements(layout: Layout, liveWindowIds: ReadonlySet<string>): Layout {
  const kept = layout.placements.filter((placement) => liveWindowIds.has(placement.window_id));
  return kept.length === layout.placements.length ? layout : { ...layout, placements: kept };
}

/** Every window of the desktop placed: the stored placements in their order (stale ones dropped), with the
 *  windows the layout lacks read as the default placement at the start of the list, in opening order. */
export function effectivePlacements(layout: Layout, desktop: Desktop): Placement[] {
  const liveIds = new Set(desktop.windows.map((window) => window.id));
  const stored = dropStalePlacements(layout, liveIds).placements;
  const storedIds = new Set(stored.map((placement) => placement.window_id));
  const missing = desktop.windows
    .filter((window) => !storedIds.has(window.id))
    .map((window) => defaultPlacement(window.id, stored.length));
  return [...missing, ...stored];
}

/** Whether a placement is on the desktop's screen: neither minimized nor pulled out. */
export function isPlacementShown(placement: Placement): boolean {
  return !placement.is_minimized && !placement.is_detached;
}

/** The last placement that is shown (neither minimized nor pulled out); null when the backdrop has focus. */
export function focusedWindowId(placements: readonly Placement[]): string | null {
  for (let index = placements.length - 1; index >= 0; index -= 1) {
    if (isPlacementShown(placements[index])) return placements[index].window_id;
  }
  return null;
}

/** The window of ``app`` nearest the top of this client's stack, minimized or not, or null. */
export function mostRecentlyFocusedWindowOfApp(layout: Layout, desktop: Desktop, app: string): WindowRecord | null {
  const windowsById = new Map(desktop.windows.map((window) => [window.id, window]));
  const placements = effectivePlacements(layout, desktop);
  for (let index = placements.length - 1; index >= 0; index -= 1) {
    const window = windowsById.get(placements[index].window_id);
    if (window !== undefined && window.app === app) return window;
  }
  return null;
}

/** The window's stored placement, else its default. */
export function placementOf(layout: Layout, windowId: string): Placement {
  return (
    layout.placements.find((placement) => placement.window_id === windowId) ??
    defaultPlacement(windowId, layout.placements.length)
  );
}

function withPlacementOnTop(layout: Layout, placement: Placement): Layout {
  const top = layout.placements[layout.placements.length - 1];
  if (top !== undefined && isSamePlacement(top, placement)) return layout;
  const others = layout.placements.filter((candidate) => candidate.window_id !== placement.window_id);
  return { ...layout, placements: [...others, placement] };
}

/** The layout with the placement replacing its window's entry where it stands, or appended when there is none. */
function withPlacementInPlace(layout: Layout, placement: Placement): Layout {
  const current = layout.placements.find((candidate) => candidate.window_id === placement.window_id);
  if (current === undefined) return { ...layout, placements: [...layout.placements, placement] };
  if (isSamePlacement(current, placement)) return layout;
  return {
    ...layout,
    placements: layout.placements.map((candidate) =>
      candidate.window_id === placement.window_id ? placement : candidate,
    ),
  };
}

/** The layout with a just-opened window on top of the stack, at its ``openFrame`` for the other windows of
 *  ``desktop`` placed before it (a placement the layout read with for it does not count), shown. */
export function withWindowPlacedOnOpen(
  layout: Layout,
  desktop: Desktop,
  windowId: string,
  settings: WindowSettings,
  backdrop: PixelSize | null,
): Layout {
  const placedBefore = placedCountOf(
    layout,
    desktop.windows.filter((window) => window.id !== windowId),
  );
  return withPlacementOnTop(layout, openedPlacement(windowId, openFrame(settings, backdrop, placedBefore)));
}

// Every verb that shows a window on the desktop brings a pulled-out one back: the desktop is where
// it is being shown. Minimize shows nothing, so it leaves a pulled-out window out.

/** Focus: the window restored (un-minimized) and moved to the top of the stack. */
export function withWindowRaised(layout: Layout, windowId: string): Layout {
  return withPlacementOnTop(layout, { ...placementOf(layout, windowId), is_minimized: false, is_detached: false });
}

/** Minimize: the window out of sight where it stands in the stack. A pulled-out window stays out. */
export function withWindowMinimized(layout: Layout, windowId: string): Layout {
  return withPlacementInPlace(layout, { ...placementOf(layout, windowId), is_minimized: true });
}

/** Restore: the window shown at its own frame, normal, on top of the stack. */
export function withWindowRestored(layout: Layout, windowId: string): Layout {
  return withPlacementOnTop(layout, {
    ...placementOf(layout, windowId),
    is_minimized: false,
    is_detached: false,
    state: "NORMAL",
  });
}

/** Maximize or snap: the state set with the frame untouched, the window shown and raised. */
export function withWindowState(layout: Layout, windowId: string, state: WindowState): Layout {
  return withPlacementOnTop(layout, {
    ...placementOf(layout, windowId),
    is_minimized: false,
    is_detached: false,
    state,
  });
}

/** Place at a frame: the frame set with the state normal, the window shown and raised. */
export function withWindowFrame(layout: Layout, windowId: string, frame: Frame): Layout {
  return withPlacementOnTop(layout, {
    ...placementOf(layout, windowId),
    is_minimized: false,
    is_detached: false,
    state: "NORMAL",
    frame,
  });
}

/** The frame set where the window stands in the stack, nothing else about it changed. */
export function withWindowFrameInPlace(layout: Layout, windowId: string, frame: Frame): Layout {
  return withPlacementInPlace(layout, { ...placementOf(layout, windowId), frame });
}

/** Pull out: the window shown in a desktop window of the chrome's own, where it stands in the stack, its frame
 *  kept so a later return lands where the drag began. */
export function withWindowDetached(layout: Layout, windowId: string): Layout {
  return withPlacementInPlace(layout, { ...placementOf(layout, windowId), is_minimized: false, is_detached: true });
}

/** Bring back: the window shown on the desktop again, normal, on top of the stack, at ``frame`` (clamped) when a
 *  drop back onto the desktop named one, else at its kept frame. */
export function withWindowReattached(layout: Layout, windowId: string, frame: Frame | null): Layout {
  const current = placementOf(layout, windowId);
  const landing =
    frame === null ? current.frame : clampFrameIntoUnitSquare(frame.x, frame.y, frame.width, frame.height);
  return withPlacementOnTop(layout, {
    ...current,
    is_minimized: false,
    is_detached: false,
    state: "NORMAL",
    frame: landing,
  });
}

/** The layout without the window's placement. */
export function withoutPlacement(layout: Layout, windowId: string): Layout {
  if (!layout.placements.some((candidate) => candidate.window_id === windowId)) return layout;
  return { ...layout, placements: layout.placements.filter((candidate) => candidate.window_id !== windowId) };
}

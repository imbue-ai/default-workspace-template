import { describe, expect, it } from "vitest";
import { cascadeFrame, openFrame } from "../geometry/frames";
import {
  appRecord,
  desktopRecord,
  launchPathRecord,
  layoutRecord,
  placementRecord,
  windowRecord,
} from "../testing/records";
import {
  activeFocusedWindowId,
  activePlacements,
  avatarPinnedWindow,
  barEntries,
  draftTargetOf,
  effectiveWindow,
  effectiveWindowTitle,
  entryLook,
  floatingEntries,
  initialDesktopState,
  isAppShownStopped,
  isAppStoppable,
  isChatOnScreen,
  isLayoutDirty,
  pinnedWindowOf,
  reduceDesktopState,
  shownWindowIdsOfApps,
  taskbarEntries,
  windowSettingsOf,
  windowTitle,
  withDeclaredWindowsPlacedIn,
} from "./desktopState";
import type { DesktopEvent, DesktopState } from "./desktopState";
import type { Placement, WindowSettings } from "../model/records";
import { STANDARD_WINDOW_SETTINGS } from "../model/records";

const MODES = { isPhone: false, isTouch: false };
const home = desktopRecord("home", {
  windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-2", "notes", "/b", { is_pinned: true })],
});
const work = desktopRecord("work");

function reduceAll(state: DesktopState, ...events: DesktopEvent[]): DesktopState {
  return events.reduce(reduceDesktopState, state);
}

function loaded(): DesktopState {
  return reduceAll(
    initialDesktopState("client-1", MODES),
    { type: "apps_updated", apps: [appRecord("docs"), appRecord("notes")] },
    { type: "desktops_updated", desktops: [home, work] },
    { type: "desktop_activated", desktopId: "home" },
    { type: "layout_loaded", desktopId: "home", layout: layoutRecord([placementRecord("win-1")], "t1") },
  );
}

describe("loading", () => {
  it("knows when the apps, the desktops, and the layout have arrived", () => {
    const state = loaded();
    expect(state.isAppsLoaded && state.isDesktopsLoaded && state.isLayoutLoaded).toBe(true);
    expect(isLayoutDirty(state)).toBe(false);
    expect(activePlacements(state).map((placement) => placement.window_id)).toEqual(["win-2", "win-1"]);
    expect(activeFocusedWindowId(state)).toBe("win-1");
  });

  it("ignores a layout for a desktop that is not active", () => {
    const state = reduceDesktopState(loaded(), {
      type: "layout_loaded",
      desktopId: "work",
      layout: layoutRecord([], "t9"),
    });
    expect(state.layout.updated_at).toBe("t1");
  });

  it("forgets the layout on a switch until the new one is fetched", () => {
    const state = reduceDesktopState(loaded(), { type: "desktop_activated", desktopId: "work" });
    expect(state.isLayoutLoaded).toBe(false);
    expect(state.layout.placements).toEqual([]);
    expect(isLayoutDirty(state)).toBe(false);
  });

  it("lands on the first desktop when the active one is deleted", () => {
    const state = reduceDesktopState(loaded(), { type: "desktops_updated", desktops: [work] });
    expect(state.activeDesktopId).toBe("work");
    expect(state.isLayoutLoaded).toBe(false);
  });
});

describe("the window verbs", () => {
  it("mark the layout dirty until a save of that version lands", () => {
    const raised = reduceDesktopState(loaded(), { type: "window_raised", windowId: "win-2" });
    expect(isLayoutDirty(raised)).toBe(true);
    expect(activeFocusedWindowId(raised)).toBe("win-2");
    const saved = reduceDesktopState(raised, {
      type: "layout_saved",
      desktopId: "home",
      version: raised.layoutVersion,
      updatedAt: "t2",
    });
    expect(isLayoutDirty(saved)).toBe(false);
    expect(saved.layout.updated_at).toBe("t2");
  });

  it("a save of an older version leaves a later gesture dirty", () => {
    const first = reduceDesktopState(loaded(), { type: "window_minimized", windowId: "win-1" });
    const second = reduceDesktopState(first, { type: "window_state_set", windowId: "win-2", state: "SNAPPED_LEFT" });
    const saved = reduceDesktopState(second, {
      type: "layout_saved",
      desktopId: "home",
      version: first.layoutVersion,
      updatedAt: "t2",
    });
    expect(isLayoutDirty(saved)).toBe(true);
  });

  it("a save answered after a newer layout was loaded changes nothing", () => {
    const gestured = reduceDesktopState(loaded(), { type: "window_minimized", windowId: "win-1" });
    const reloaded = reduceDesktopState(gestured, {
      type: "layout_loaded",
      desktopId: "home",
      layout: layoutRecord([placementRecord("win-2")], "t3"),
    });
    const late = reduceDesktopState(reloaded, {
      type: "layout_saved",
      desktopId: "home",
      version: gestured.layoutVersion,
      updatedAt: "t2",
    });
    expect(late).toBe(reloaded);
    expect(late.layout.updated_at).toBe("t3");
    expect(isLayoutDirty(late)).toBe(false);
  });

  it("a save that changed nothing keeps the stamp", () => {
    const state = reduceDesktopState(loaded(), {
      type: "layout_saved",
      desktopId: "home",
      version: 0,
      updatedAt: null,
    });
    expect(state.layout.updated_at).toBe("t1");
  });

  it("restore, state, and frame edit the placement", () => {
    const frame = { x: 0.1, y: 0.1, width: 0.5, height: 0.5 };
    const state = reduceAll(
      loaded(),
      { type: "window_state_set", windowId: "win-1", state: "MAXIMIZED" },
      { type: "window_frame_set", windowId: "win-2", frame },
      { type: "window_restored", windowId: "win-1" },
    );
    const placements = activePlacements(state);
    expect(placements.map((placement) => placement.window_id)).toEqual(["win-2", "win-1"]);
    expect(placements[0].frame).toEqual(frame);
    expect(placements[1].state).toBe("NORMAL");
  });

  it("never maximize, snap, or fill the viewport with a window that cannot maximize, which still moves", () => {
    const noMaximize = { ...STANDARD_WINDOW_SETTINGS, can_maximize: false };
    const compact = { ...STANDARD_WINDOW_SETTINGS, title_bar: "compact" as const };
    const settled = reduceDesktopState(loaded(), {
      type: "apps_updated",
      apps: [appRecord("docs", { window: noMaximize }), appRecord("notes", { window: compact })],
    });
    expect(windowSettingsOf(settled, "win-1")).toEqual(noMaximize);
    expect(windowSettingsOf(settled, "win-2")).toEqual(compact);
    expect(windowSettingsOf(settled, "win-gone")).toEqual(STANDARD_WINDOW_SETTINGS);
    for (const state of ["MAXIMIZED", "SNAPPED_LEFT", "SNAPPED_RIGHT", "FULLSCREEN"] as const) {
      expect(reduceDesktopState(settled, { type: "window_state_set", windowId: "win-1", state })).toBe(settled);
    }
    const frame = { x: 0.02, y: 0.6, width: 0.22, height: 0.38 };
    const moved = reduceAll(
      settled,
      { type: "window_frame_set", windowId: "win-1", frame },
      { type: "window_state_set", windowId: "win-2", state: "SNAPPED_RIGHT" },
    );
    const placements = activePlacements(moved);
    expect(placements.find((placement) => placement.window_id === "win-1")?.frame).toEqual(frame);
    expect(placements.find((placement) => placement.window_id === "win-2")?.state).toBe("SNAPPED_RIGHT");
  });
});

const CORNER_PANEL: WindowSettings = {
  ...STANDARD_WINDOW_SETTINGS,
  opens_at: "bottom_left",
  open_width: 260,
  open_height: 220,
};

describe("windows of an app that declares where they first show", () => {
  const backdrop = { width: 1280, height: 672 };
  const withChecklist = desktopRecord("home", {
    windows: [...home.windows, windowRecord("win-3", "checklist", "/")],
  });

  function withChecklistShown(): DesktopState {
    return reduceAll(
      loaded(),
      {
        type: "apps_updated",
        apps: [appRecord("docs"), appRecord("notes"), appRecord("checklist", { window: CORNER_PANEL })],
      },
      { type: "desktops_updated", desktops: [withChecklist, work] },
    );
  }

  it("are placed there, minimized below the stack, without dirtying the layout", () => {
    const state = withDeclaredWindowsPlacedIn(withChecklistShown(), backdrop);
    expect(state.layout.placements[0]).toEqual({
      window_id: "win-3",
      frame: openFrame(CORNER_PANEL, backdrop, 1),
      state: "NORMAL",
      is_minimized: true,
      is_detached: false,
    });
    expect(isLayoutDirty(state)).toBe(false);
    // A restore then shows the window where its app says rather than at the cascade.
    const restored = reduceDesktopState(state, { type: "window_restored", windowId: "win-3" });
    expect(activePlacements(restored).find((placement) => placement.window_id === "win-3")?.frame).toEqual(
      openFrame(CORNER_PANEL, backdrop, 1),
    );
  });

  it("are left alone once placed, and while the layout has not loaded", () => {
    const placed = withDeclaredWindowsPlacedIn(withChecklistShown(), backdrop);
    expect(withDeclaredWindowsPlacedIn(placed, backdrop)).toBe(placed);
    const workWithChecklist = desktopRecord("work", { windows: [windowRecord("win-4", "checklist", "/")] });
    const switched = reduceAll(
      withChecklistShown(),
      { type: "desktops_updated", desktops: [withChecklist, workWithChecklist] },
      { type: "desktop_activated", desktopId: "work" },
    );
    expect(withDeclaredWindowsPlacedIn(switched, backdrop)).toBe(switched);
    const workLoaded = reduceDesktopState(switched, {
      type: "layout_loaded",
      desktopId: "work",
      layout: layoutRecord([], "t2"),
    });
    const placedOnWork = withDeclaredWindowsPlacedIn(workLoaded, backdrop);
    expect(placedOnWork.layout.placements.map((placement) => placement.window_id)).toEqual(["win-4"]);
  });
});

describe("opens and closes this client made", () => {
  it("adds the window to the desktop and places it on top without dirtying the layout", () => {
    const opened = windowRecord("win-3", "docs", "/new");
    const state = reduceDesktopState(loaded(), {
      type: "window_opened_here",
      desktopId: "home",
      window: opened,
      isNew: true,
      isMinimized: false,
      backdrop: null,
    });
    expect(state.desktops[0].windows.map((window) => window.id)).toEqual(["win-1", "win-2", "win-3"]);
    const placements = activePlacements(state);
    expect(placements[placements.length - 1]).toEqual({
      window_id: "win-3",
      frame: cascadeFrame(1),
      state: "NORMAL",
      is_minimized: false,
      is_detached: false,
    });
    expect(isLayoutDirty(state)).toBe(false);
  });

  it("keeps the stored placement when the shell's layout landed before the open's answer", () => {
    const opened = windowRecord("win-3", "docs", "/new");
    const stored = placementRecord("win-3", { frame: cascadeFrame(1) });
    const before = reduceDesktopState(loaded(), {
      type: "layout_loaded",
      desktopId: "home",
      layout: layoutRecord([placementRecord("win-1"), stored], "t2"),
    });
    const state = reduceDesktopState(before, {
      type: "window_opened_here",
      desktopId: "home",
      window: opened,
      isNew: true,
      isMinimized: false,
      backdrop: null,
    });
    expect(state.layout).toBe(before.layout);
    expect(isLayoutDirty(state)).toBe(false);
  });

  it("raises an existing window when the open was answered with one", () => {
    const state = reduceDesktopState(loaded(), {
      type: "window_opened_here",
      desktopId: "home",
      window: home.windows[1],
      isNew: false,
      isMinimized: false,
      backdrop: null,
    });
    expect(state.desktops[0].windows).toHaveLength(2);
    expect(activeFocusedWindowId(state)).toBe("win-2");
  });

  it("places a window opened minimized out of sight, and raises nothing for one that was already there", () => {
    const opened = windowRecord("win-3", "docs", "/new");
    const state = reduceDesktopState(loaded(), {
      type: "window_opened_here",
      desktopId: "home",
      window: opened,
      isNew: true,
      isMinimized: true,
      backdrop: null,
    });
    expect(activePlacements(state).find((placement) => placement.window_id === "win-3")).toEqual(
      expect.objectContaining({ is_minimized: true }),
    );
    expect(activeFocusedWindowId(state)).toBe("win-1");
    expect(isLayoutDirty(state)).toBe(false);

    const before = loaded();
    const existing = reduceDesktopState(before, {
      type: "window_opened_here",
      desktopId: "home",
      window: home.windows[1],
      isNew: false,
      isMinimized: true,
      backdrop: null,
    });
    expect(existing.layout).toBe(before.layout);
  });

  it("opens a new window of an app that declares where its windows first show there, for the backdrop", () => {
    const backdrop = { width: 1280, height: 672 };
    const opened = windowRecord("win-3", "checklist", "/");
    const state = reduceAll(
      loaded(),
      {
        type: "apps_updated",
        apps: [appRecord("docs"), appRecord("notes"), appRecord("checklist", { window: CORNER_PANEL })],
      },
      { type: "window_opened_here", desktopId: "home", window: opened, isNew: true, isMinimized: false, backdrop },
    );
    const placements = activePlacements(state);
    expect(placements[placements.length - 1]).toEqual(
      expect.objectContaining({
        window_id: "win-3",
        frame: openFrame(CORNER_PANEL, backdrop, 1),
        is_minimized: false,
      }),
    );
    expect(isLayoutDirty(state)).toBe(false);
  });

  it("takes a location route's answer in place, and nothing for a window since gone", () => {
    const reported = { ...home.windows[0], path: "/?doc=2", title: "Second" };
    const before = loaded();
    const state = reduceDesktopState(before, {
      type: "window_location_reported",
      desktopId: "home",
      window: reported,
    });
    expect(state.desktops[0].windows[0]).toEqual(reported);
    expect(state.layout).toBe(before.layout);
    const gone = reduceDesktopState(state, {
      type: "window_location_reported",
      desktopId: "home",
      window: windowRecord("win-9", "docs", "/x"),
    });
    expect(gone).toBe(state);
  });

  it("takes the client's window paths alone without touching the placements or their version", () => {
    const gestured = reduceDesktopState(loaded(), { type: "window_minimized", windowId: "win-1" });
    const state = reduceDesktopState(gestured, {
      type: "window_paths_loaded",
      desktopId: "home",
      windowPaths: { "win-2": { path: "/?doc=4", title: "Four" } },
    });
    expect(state.layout.placements).toBe(gestured.layout.placements);
    expect(state.layoutVersion).toBe(gestured.layoutVersion);
    expect(isLayoutDirty(state)).toBe(true);
    expect(state.layout.window_paths).toEqual({ "win-2": { path: "/?doc=4", title: "Four" } });
    expect(reduceDesktopState(state, { type: "window_paths_loaded", desktopId: "work", windowPaths: {} })).toBe(state);
  });

  it("keeps an independent window's answered location beside the layout, not on the shared record", () => {
    const independent = windowRecord("win-3", "docs", "/", { is_pinned: true, scope: "independent" });
    const before = reduceDesktopState(loaded(), {
      type: "desktops_updated",
      desktops: [{ ...home, windows: [...home.windows, independent] }, work],
    });
    const state = reduceDesktopState(before, {
      type: "window_location_reported",
      desktopId: "home",
      window: { ...independent, path: "/?doc=5", title: "Five" },
    });
    expect(state.desktops[0].windows[2].path).toBe("/");
    expect(state.layout.window_paths).toEqual({ "win-3": { path: "/?doc=5", title: "Five" } });
    expect(isLayoutDirty(state)).toBe(false);
    expect(effectiveWindow(state, independent).path).toBe("/?doc=5");
    expect(effectiveWindowTitle(state, independent, appRecord("docs"))).toBe("Five");
    expect(effectiveWindowTitle(before, independent, appRecord("docs"))).toBe("Docs");
    expect(taskbarEntries(state).map((entry) => entry.title)).toEqual(["Docs", "Notes", "Five"]);
    // The same answer again changes nothing; one for another desktop is not this layout's.
    expect(
      reduceDesktopState(state, {
        type: "window_location_reported",
        desktopId: "home",
        window: { ...independent, path: "/?doc=5", title: "Five" },
      }),
    ).toBe(state);
  });

  it("keeps this client's own path of an independent window on a desktop it is not on", () => {
    const independent = windowRecord("win-4", "docs", "/", { scope: "independent" });
    const elsewhere = windowRecord("win-5", "docs", "/", { scope: "independent" });
    let state = reduceDesktopState(loaded(), {
      type: "desktops_updated",
      desktops: [
        { ...home, windows: [...home.windows, independent] },
        { ...work, windows: [elsewhere] },
      ],
    });
    state = reduceAll(
      state,
      {
        type: "window_location_reported",
        desktopId: "home",
        window: { ...independent, path: "/?doc=4", title: "Four" },
      },
      {
        type: "window_location_reported",
        desktopId: "work",
        window: { ...elsewhere, path: "/?doc=5", title: "Five" },
      },
    );
    expect(effectiveWindow(state, elsewhere).path).toBe("/?doc=5");
    expect(effectiveWindowTitle(state, elsewhere, appRecord("docs"))).toBe("Five");
    expect(state.desktops[1].windows[0].path).toBe("/");

    // Leaving a desktop keeps what this client knew of its own pages there.
    state = reduceDesktopState(state, { type: "desktop_activated", desktopId: "work" });
    expect(effectiveWindow(state, independent).path).toBe("/?doc=4");
    // The window's own desktop's layout, once loaded, is the shell's word on it.
    state = reduceDesktopState(state, {
      type: "layout_loaded",
      desktopId: "work",
      layout: { ...layoutRecord([], "t2"), window_paths: { "win-5": { path: "/?doc=6", title: "Six" } } },
    });
    expect(effectiveWindow(state, elsewhere).path).toBe("/?doc=6");
  });

  it("drops a closed window and its placement", () => {
    const state = reduceDesktopState(loaded(), { type: "window_closed_here", desktopId: "home", windowId: "win-1" });
    expect(state.desktops[0].windows.map((window) => window.id)).toEqual(["win-2"]);
    expect(state.layout.placements).toEqual([]);
  });
});

describe("pinned entries", () => {
  const pinnedApp = appRecord("buddy", {
    pin: { path: "/", style: "avatar", scope: "independent", default_mode: "floating" },
  });
  const pinned = windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "independent" });

  function withPinned(): DesktopState {
    return reduceAll(
      loaded(),
      { type: "apps_updated", apps: [appRecord("docs"), appRecord("notes"), pinnedApp] },
      { type: "desktops_updated", desktops: [{ ...home, windows: [...home.windows, pinned] }, work] },
    );
  }

  it("give a pinned entry the pin's defaults until the client chooses, and keep its bar entry whatever the mode", () => {
    const state = withPinned();
    expect(entryLook(state, pinned, pinnedApp)).toEqual({
      mode: "floating",
      style: "avatar",
      declaredStyle: "avatar",
      position: null,
      isWindowShown: true,
    });
    expect(entryLook(state, home.windows[0], appRecord("docs"))).toBeNull();
    expect(pinnedWindowOf(state, "buddy")).toBe(pinned);
    expect(pinnedWindowOf(state, "docs")).toBeNull();
    expect(avatarPinnedWindow(state)).toBe(pinned);
    // The floating creature does not take the window's entry out of the bar.
    expect(barEntries(state).map((entry) => entry.window.id)).toEqual(["win-1", "win-2", "win-9"]);
    expect(floatingEntries(state).map((entry) => entry.window.id)).toEqual(["win-9"]);
    const chosen = reduceDesktopState(state, {
      type: "entries_updated",
      entries: { buddy: { mode: "bar", style: "plain", position: { x: 0.1, y: 0.2 }, is_window_shown: true } },
    });
    expect(entryLook(chosen, pinned, pinnedApp)).toEqual({
      mode: "bar",
      style: "plain",
      declaredStyle: "avatar",
      position: { x: 0.1, y: 0.2 },
      isWindowShown: true,
    });
    expect(barEntries(chosen).map((entry) => entry.window.id)).toEqual(["win-1", "win-2", "win-9"]);
    expect(floatingEntries(chosen)).toEqual([]);
    // A pinned window this client closed stays out of the bar while it is minimized (win-9 has no placement,
    // which reads as minimized); a shown one is listed back whatever the stored flag says.
    const closedHere = reduceDesktopState(state, {
      type: "entries_updated",
      entries: { buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: false } },
    });
    expect(barEntries(closedHere).map((entry) => entry.window.id)).toEqual(["win-1", "win-2"]);
    const revealed = reduceDesktopState(closedHere, { type: "window_raised", windowId: "win-9" });
    expect(barEntries(revealed).map((entry) => entry.window.id)).toEqual(["win-1", "win-2", "win-9"]);
    // A style stored while the pin declared it is not drawn once the pin declares plain.
    const kept = reduceDesktopState(state, {
      type: "entries_updated",
      entries: { buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: true } },
    });
    const plainPin = appRecord("buddy", { pin: { path: "/", style: "plain", scope: "linked", default_mode: "bar" } });
    expect(entryLook(kept, pinned, plainPin)?.style).toBe("plain");
    expect(entryLook(kept, pinned, pinnedApp)?.style).toBe("avatar");
    // An app the shell no longer lists, or one with no pin, reads as a plain bar entry.
    expect(entryLook(state, pinned, undefined)).toEqual({
      mode: "bar",
      style: "plain",
      declaredStyle: "plain",
      position: null,
      isWindowShown: true,
    });
  });

  it("find the draft target in a pinned app's launch path declaring a draft param, and none otherwise", () => {
    const draftPath = launchPathRecord({
      id: "draft",
      path: "/api/intake",
      method: "POST",
      params: ["message"],
      presets: { target: "current_chat", is_draft: "true" },
      draft_param: "message",
    });
    const drafting = appRecord("buddy", {
      pin: pinnedApp.pin,
      launch_paths: [launchPathRecord({ id: "root", path: "/" }), draftPath],
    });
    const state = reduceDesktopState(withPinned(), {
      type: "apps_updated",
      apps: [appRecord("docs"), appRecord("notes"), drafting],
    });
    expect(draftTargetOf(state)).toEqual({ window: pinned, launchPath: draftPath });
    // The pinned apps here (notes at win-2, buddy at win-9) declare no draft param: no target.
    expect(draftTargetOf(withPinned())).toBeNull();
    // A draft launch path on an app with no pinned window on the active desktop: no target either.
    const unpinned = reduceDesktopState(state, { type: "desktops_updated", desktops: [home, work] });
    expect(draftTargetOf(unpinned)).toBeNull();
  });
});

describe("selectors", () => {
  it("title windows after their page or their app", () => {
    expect(windowTitle(windowRecord("win-1", "docs", "/", { title: "Plan" }), appRecord("docs"))).toBe("Plan");
    expect(windowTitle(windowRecord("win-1", "docs", "/"), appRecord("docs"))).toBe("Docs");
    expect(windowTitle(windowRecord("win-1", "docs", "/"), undefined)).toBe("docs");
  });

  it("list the taskbar's entries in opening order with their focus and minimized marks", () => {
    const state = reduceDesktopState(loaded(), {
      type: "render_modes_changed",
      modes: { isPhone: false, isTouch: true },
    });
    expect(state.modes.isTouch).toBe(true);
    expect(
      taskbarEntries(state).map((entry) => [
        entry.window.id,
        entry.title,
        entry.isMinimized,
        entry.isFocused,
        entry.isPinned,
      ]),
    ).toEqual([
      ["win-1", "Docs", false, true, false],
      ["win-2", "Notes", true, false, true],
    ]);
  });

  it("counts as stoppable, Quit offered and woken by the parker, only a supervised, non-critical app outside a critical program", () => {
    const state = reduceDesktopState(initialDesktopState("c", MODES), {
      type: "apps_updated",
      apps: [
        appRecord("shell", { critical: true, program: "shell" }),
        appRecord("helper", { program: "shell" }),
        appRecord("loose", { program: "" }),
        appRecord("docs"),
      ],
    });
    expect(isAppStoppable(state, state.apps[0])).toBe(false);
    expect(isAppStoppable(state, state.apps[1])).toBe(false);
    expect(isAppStoppable(state, state.apps[2])).toBe(false);
    expect(isAppStoppable(state, state.apps[3])).toBe(true);
  });

  it("shows a stopped app as stopped only when nothing brings it back on a request", () => {
    const state = reduceDesktopState(initialDesktopState("c", MODES), {
      type: "apps_updated",
      apps: [
        appRecord("shell", { critical: true, program: "shell", is_running: false }),
        appRecord("helper", { program: "shell", is_running: false }),
        appRecord("loose", { program: "", is_running: false }),
        appRecord("docs", { is_running: false }),
        appRecord("notes", { is_running: true }),
      ],
    });
    // A critical app, a row inside its program, and an unsupervised row are honestly down.
    expect(state.apps.slice(0, 3).map((app) => isAppShownStopped(state, app))).toEqual([true, true, true]);
    // A stoppable app's stopped state is the parker answering for it; a running app and no app are not stopped.
    expect(isAppShownStopped(state, state.apps[3])).toBe(false);
    expect(isAppShownStopped(state, state.apps[4])).toBe(false);
    expect(isAppShownStopped(state, undefined)).toBe(false);
  });
});

describe("shownWindowIdsOfApps", () => {
  it("lists the windows of the apps asked about on this client's screen of the active desktop, not minimized ones", () => {
    const withWindows = reduceAll(
      loaded(),
      {
        type: "desktops_updated",
        desktops: [
          desktopRecord("home", {
            windows: [
              windowRecord("win-1", "docs", "/a"),
              windowRecord("win-2", "notes", "/b"),
              windowRecord("win-3", "docs", "/c"),
            ],
          }),
          work,
        ],
      },
      {
        type: "layout_loaded",
        desktopId: "home",
        layout: layoutRecord([
          placementRecord("win-1"),
          placementRecord("win-2"),
          placementRecord("win-3", { is_minimized: true }),
        ]),
      },
    );
    expect(shownWindowIdsOfApps(withWindows, new Set(["docs"]))).toEqual(["win-1"]);
    expect(shownWindowIdsOfApps(withWindows, new Set(["docs", "notes"]))).toEqual(["win-1", "win-2"]);
    expect(shownWindowIdsOfApps(withWindows, new Set())).toEqual([]);
  });

  it("lists none before a desktop is active", () => {
    expect(shownWindowIdsOfApps(initialDesktopState("client-1", MODES), new Set(["docs"]))).toEqual([]);
  });
});

describe("isChatOnScreen", () => {
  const chat = windowRecord("win-chat", "chat", "/?chat=agent-7");
  function stateWithPlacements(placements: readonly Placement[]): DesktopState {
    return reduceAll(
      initialDesktopState("client-1", MODES),
      { type: "apps_updated", apps: [appRecord("chat"), appRecord("docs")] },
      { type: "desktops_updated", desktops: [desktopRecord("home", { windows: [chat, home.windows[0]] }), work] },
      { type: "desktop_activated", desktopId: "home" },
      { type: "layout_loaded", desktopId: "home", layout: layoutRecord(placements, "t1") },
    );
  }

  it("is true for the focused window whose path carries the chat id in a query value, whatever the key", () => {
    const state = stateWithPlacements([placementRecord("win-1"), placementRecord("win-chat")]);
    expect(isChatOnScreen(state, "agent-7")).toBe(true);
    expect(isChatOnScreen(state, "agent-9")).toBe(false);
    expect(isChatOnScreen(state, "")).toBe(false);
  });

  it("is false while the chat's window is minimized or behind another", () => {
    const minimized = stateWithPlacements([
      placementRecord("win-1"),
      placementRecord("win-chat", { is_minimized: true }),
    ]);
    expect(isChatOnScreen(minimized, "agent-7")).toBe(false);
    const behind = stateWithPlacements([placementRecord("win-chat"), placementRecord("win-1")]);
    expect(isChatOnScreen(behind, "agent-7")).toBe(false);
  });

  it("is true for a pulled-out window whatever the stack says, and false on another desktop", () => {
    const detached = stateWithPlacements([
      placementRecord("win-chat", { is_detached: true }),
      placementRecord("win-1"),
    ]);
    expect(isChatOnScreen(detached, "agent-7")).toBe(true);
    const elsewhere = reduceDesktopState(detached, { type: "desktop_activated", desktopId: "work" });
    expect(isChatOnScreen(elsewhere, "agent-7")).toBe(false);
  });

  it("reads an independent window's path as this client stored it", () => {
    const independent = windowRecord("win-ind", "chat", "/", { is_pinned: true, scope: "independent" });
    const before = reduceAll(
      initialDesktopState("client-1", MODES),
      { type: "apps_updated", apps: [appRecord("chat")] },
      { type: "desktops_updated", desktops: [desktopRecord("home", { windows: [independent] }), work] },
      { type: "desktop_activated", desktopId: "home" },
      { type: "layout_loaded", desktopId: "home", layout: layoutRecord([placementRecord("win-ind")], "t1") },
    );
    expect(isChatOnScreen(before, "agent-7")).toBe(false);
    const state = reduceDesktopState(before, {
      type: "window_location_reported",
      desktopId: "home",
      window: { ...independent, path: "/?chat=agent-7" },
    });
    expect(isChatOnScreen(state, "agent-7")).toBe(true);
  });
});

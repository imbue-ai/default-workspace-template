import { describe, expect, it } from "vitest";
import type { DesktopShortcut } from "../model/records";
import { OWNER_KEY } from "../model/Roster";
import {
  appRecord,
  desktopRecord,
  launchPathRecord,
  layoutRecord,
  placementRecord,
  screenAppRecord,
  shortcutRecord,
  windowRecord,
} from "../testing/records";
import { initialDesktopState, reduceDesktopState } from "./desktopState";
import type { DesktopEvent, DesktopState } from "./desktopState";
import {
  cellForAddedShortcut,
  drawnShortcutsOf,
  findShortcut,
  nextDesktopName,
  resolveLaunchRun,
  shortcutHolderOf,
  shortcutsOfDesktop,
  shortcutsOfPerson,
  withPersonShortcuts,
} from "./shortcuts";

const MODES = { isPhone: false, isTouch: false };
const home = desktopRecord("home", {
  windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-2", "docs", "/b")],
});
const ownerShortcuts: DesktopShortcut[] = [
  { target: { kind: "launch", app: "docs", launch: "new" }, mode: "focus", cell: { column: 0, row: 0 } },
  { target: { kind: "launch", app: "notes", launch: "new" }, mode: "new", cell: { column: 0, row: 1 } },
];

function stateWith(...events: DesktopEvent[]): DesktopState {
  return [
    { type: "apps_updated", apps: [appRecord("docs"), appRecord("notes")] } as DesktopEvent,
    { type: "shortcuts_updated", shortcutsByPerson: { [OWNER_KEY]: ownerShortcuts } } as DesktopEvent,
    { type: "desktops_updated", desktops: [home] } as DesktopEvent,
    { type: "desktop_activated", desktopId: "home" } as DesktopEvent,
    ...events,
  ].reduce(reduceDesktopState, initialDesktopState("client-1", MODES));
}

describe("resolveLaunchRun", () => {
  it("a focus shortcut raises the app's most recently focused window when there is one", () => {
    const state = stateWith({
      type: "layout_loaded",
      desktopId: "home",
      layout: layoutRecord([placementRecord("win-2"), placementRecord("win-1", { is_minimized: true })]),
    });
    expect(resolveLaunchRun(state, "docs", "new", "focus")).toEqual({ kind: "raise", windowId: "win-1" });
  });

  it("a focus shortcut of a one-window app's POST launch path runs it even with a window to focus", () => {
    const screen = screenAppRecord();
    // A many-window app (its default shortcut opens new windows): a focus shortcut of its POST path still raises.
    const terminal = appRecord("terminal", {
      launch_paths: [launchPathRecord({ id: "new", path: "/new", method: "POST" })],
      default_shortcuts: [{ launch: "new", mode: "new" }],
    });
    const viewing = desktopRecord("home", {
      windows: [windowRecord("win-9", "screen", "/"), windowRecord("win-8", "terminal", "/t/1")],
    });
    const state = [
      { type: "apps_updated", apps: [screen, terminal] } as DesktopEvent,
      { type: "desktops_updated", desktops: [viewing] } as DesktopEvent,
      { type: "desktop_activated", desktopId: "home" } as DesktopEvent,
      {
        type: "layout_loaded",
        desktopId: "home",
        layout: layoutRecord([placementRecord("win-9"), placementRecord("win-8")]),
      } as DesktopEvent,
    ].reduce(reduceDesktopState, initialDesktopState("client-1", MODES));

    expect(resolveLaunchRun(state, "screen", "screen", "focus")).toEqual({ kind: "raise", windowId: "win-9" });
    expect(resolveLaunchRun(state, "screen", "browser", "focus")).toEqual({
      kind: "open",
      app: "screen",
      launch: "browser",
    });
    expect(resolveLaunchRun(state, "terminal", "new", "focus")).toEqual({ kind: "raise", windowId: "win-8" });
  });

  it("a focus shortcut with nothing to focus, and a new shortcut always, open at the launch path", () => {
    const state = stateWith();
    expect(resolveLaunchRun(state, "notes", "new", "focus")).toEqual({ kind: "open", app: "notes", launch: "new" });
    expect(resolveLaunchRun(state, "docs", "new", "new")).toEqual({ kind: "open", app: "docs", launch: "new" });
  });

  it("says why a shortcut cannot run", () => {
    const state = stateWith();
    expect(resolveLaunchRun(state, "gone", "new", "focus")).toEqual({
      kind: "unavailable",
      reason: { kind: "app_gone" },
    });
    expect(resolveLaunchRun(state, "docs", "odd", "focus")).toEqual({
      kind: "unavailable",
      reason: { kind: "launch_gone", displayName: "Docs" },
    });
  });

  it("an unknown app is connecting, not unregistered, until the first app list lands", () => {
    const connecting = [
      { type: "desktops_updated", desktops: [home] } as DesktopEvent,
      { type: "desktop_activated", desktopId: "home" } as DesktopEvent,
    ].reduce(reduceDesktopState, initialDesktopState("client-1", MODES));
    expect(resolveLaunchRun(connecting, "docs", "new", "focus")).toEqual({ kind: "connecting" });
    const loaded = reduceDesktopState(connecting, { type: "apps_updated", apps: [] });
    expect(resolveLaunchRun(loaded, "docs", "new", "focus")).toEqual({
      kind: "unavailable",
      reason: { kind: "app_gone" },
    });
  });
});

describe("new desktops and added shortcuts", () => {
  it("mints the first free Desktop N", () => {
    expect(nextDesktopName([{ id: "home", name: "Home" }])).toBe("Desktop 1");
    expect(
      nextDesktopName([
        { id: "desktop-1", name: "Renamed" },
        { id: "x", name: "desktop 2" },
      ]),
    ).toBe("Desktop 3");
  });

  it("puts an added shortcut at the first free cell in reading order over the current grid", () => {
    const state = stateWith();
    expect(cellForAddedShortcut(state, home, { columns: 3, rows: 3 })).toEqual({ column: 1, row: 0 });
    expect(cellForAddedShortcut(state, home, { columns: 1, rows: 3 })).toEqual({ column: 0, row: 2 });
  });
});

describe("whose shortcuts a desktop shows", () => {
  const ALICE = "user:user-alice-0001";
  const work = desktopRecord("work");
  const alices = desktopRecord("alice", { owner: ALICE });
  const agents = desktopRecord("agent", { owner: "agent:visitor-1" });
  const aliceShortcuts = [shortcutRecord("notes", { column: 2, row: 2 })];

  function sharedState(): DesktopState {
    return stateWith({
      type: "shortcuts_updated",
      shortcutsByPerson: { [OWNER_KEY]: ownerShortcuts, [ALICE]: aliceShortcuts },
    });
  }

  it("holds a desktop's shortcuts under its owner's key, the workspace owner's for a desktop with no owner", () => {
    expect(shortcutHolderOf(home)).toBe(OWNER_KEY);
    expect(shortcutHolderOf(alices)).toBe(ALICE);
  });

  it("shows the owner's list on every desktop of theirs, and another person's on that person's desktop", () => {
    const state = sharedState();
    expect(shortcutsOfDesktop(state, home)).toBe(ownerShortcuts);
    expect(shortcutsOfDesktop(state, work)).toBe(ownerShortcuts);
    expect(shortcutsOfDesktop(state, alices)).toBe(aliceShortcuts);
    expect(findShortcut(state, alices, "notes", "new")).toBe(aliceShortcuts[0]);
    expect(findShortcut(state, alices, "docs", "new")).toBeUndefined();
    expect(findShortcut(state, home, "docs", "new")).toBe(ownerShortcuts[0]);
  });

  it("falls back to the workspace owner's list for a desktop whose owner has none on file", () => {
    const state = sharedState();
    expect(shortcutsOfDesktop(state, agents)).toBe(ownerShortcuts);
    expect(cellForAddedShortcut(state, agents, { columns: 3, rows: 3 })).toEqual({ column: 1, row: 0 });
  });

  it("shows nothing for a person whose own list is empty, and nothing before any list has arrived", () => {
    expect(shortcutsOfPerson({ [OWNER_KEY]: ownerShortcuts, [ALICE]: [] }, ALICE)).toEqual([]);
    expect(shortcutsOfPerson({}, ALICE)).toEqual([]);
    expect(shortcutsOfDesktop(initialDesktopState("client-1", MODES), home)).toEqual([]);
  });

  it("draws all of the shown list but an internal app's shortcuts", () => {
    const state = reduceDesktopState(sharedState(), {
      type: "apps_updated",
      apps: [appRecord("docs"), appRecord("notes", { internal: true })],
    });
    expect(drawnShortcutsOf(state, home).map((shortcut) => shortcut.target.app)).toEqual(["docs"]);
    expect(drawnShortcutsOf(state, alices)).toEqual([]);
  });

  it("takes a pushed map whole, and replaces one person's list leaving the others'", () => {
    const state = reduceDesktopState(sharedState(), {
      type: "shortcuts_updated",
      shortcutsByPerson: { [ALICE]: aliceShortcuts },
    });
    expect(state.shortcutsByPerson).toEqual({ [ALICE]: aliceShortcuts });
    expect(shortcutsOfDesktop(state, home)).toEqual([]);
    const edited = withPersonShortcuts(state.shortcutsByPerson, OWNER_KEY, ownerShortcuts);
    expect(edited).toEqual({ [OWNER_KEY]: ownerShortcuts, [ALICE]: aliceShortcuts });
    expect(state.shortcutsByPerson).toEqual({ [ALICE]: aliceShortcuts });
  });
});

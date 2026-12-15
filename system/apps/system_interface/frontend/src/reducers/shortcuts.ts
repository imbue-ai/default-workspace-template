/**
 * What a shortcut, a launcher tile, or a desktop's menu comes to (desktop-interface plan sections
 * 3.6, 4.8, 4.9): a focus-mode shortcut raises the app's most recently focused window in this
 * client's layout and opens at the launch path only when there is none, except that one of a
 * one-window app's POST launch path always runs it into that app's window, as its launcher row does;
 * a new desktop is minted ``Desktop <n>``; a shortcut added from a tile lands at the first free cell
 * in reading order over the current grid. And whose shortcuts a desktop shows (the per-person desktop icons
 * plan): a shortcut belongs to a person rather than to a desktop, and a backdrop draws the list of its
 * desktop's owner.
 */

import { drawnCells, firstFreeCellInReadingOrder, placeShortcuts } from "../geometry/grid";
import type { GridDimensions } from "../geometry/grid";
import { mostRecentlyFocusedWindowOfApp } from "../geometry/stack";
import { launchPathOf, launchRowKindOf } from "../model/launch";
import type { Desktop, DesktopShortcut, GridCell, ShortcutMode, ShortcutsByPerson } from "../model/records";
import { OWNER_KEY } from "../model/Roster";
import { activeDesktop, appByName } from "./desktopState";
import type { DesktopState } from "./desktopState";

/** Why a launch cannot run: its app is not in the app list, its app no longer offers the launch path,
 *  or no desktop is active to open it on. */
export type UnavailableReason =
  | { readonly kind: "app_gone" }
  | { readonly kind: "launch_gone"; readonly displayName: string }
  | { readonly kind: "no_desktop" };

export type ShortcutRun =
  | { readonly kind: "raise"; readonly windowId: string }
  | { readonly kind: "open"; readonly app: string; readonly launch: string }
  /** The app is not known yet because no app list has landed; nothing is wrong with the shortcut. */
  | { readonly kind: "connecting" }
  | { readonly kind: "unavailable"; readonly reason: UnavailableReason };

/** What the user is told when a shortcut is run before the apps are known. */
export const STILL_CONNECTING_NOTICE = "Still connecting to the workspace; try again in a moment.";

/** What running the launch path of ``app`` in ``mode`` on the active desktop comes to. A focus run raises the app's
 *  most recently focused window rather than running the launch path; a POST launch path of a one-window app (the
 *  launcher's ``one`` rows) does something the window alone does not, so it always runs, and the focus target lands
 *  it in that window, as the launcher row does. An app the page does not know is ``connecting`` until the first app
 *  list lands, and unregistered after. */
export function resolveLaunchRun(
  state: DesktopState,
  appName: string,
  launch: string,
  mode: ShortcutMode,
): ShortcutRun {
  const app = appByName(state, appName);
  if (app === undefined) {
    if (!state.isAppsLoaded) return { kind: "connecting" };
    return { kind: "unavailable", reason: { kind: "app_gone" } };
  }
  const launchPath = launchPathOf(app, launch);
  if (launchPath === null) {
    return { kind: "unavailable", reason: { kind: "launch_gone", displayName: app.display_name } };
  }
  const desktop = activeDesktop(state);
  if (desktop === null) return { kind: "unavailable", reason: { kind: "no_desktop" } };
  const isOneWindowAction = launchPath.method === "POST" && launchRowKindOf(app, launchPath) === "one";
  if (mode === "focus" && !isOneWindowAction) {
    const recent = mostRecentlyFocusedWindowOfApp(state.layout, desktop, app.name);
    if (recent !== null) return { kind: "raise", windowId: recent.id };
  }
  return { kind: "open", app: app.name, launch: launchPath.id };
}

/** The name a fresh desktop gets: the first "Desktop N" nobody is using, by name or by id. */
export function nextDesktopName(desktops: readonly Pick<Desktop, "name" | "id">[]): string {
  const takenNames = new Set(desktops.map((desktop) => desktop.name.trim().toLowerCase()));
  const takenIds = new Set(desktops.map((desktop) => desktop.id));
  let index = 1;
  while (takenNames.has(`desktop ${index}`) || takenIds.has(`desktop-${index}`)) index += 1;
  return `Desktop ${index}`;
}

/** The person key a desktop's shortcuts are held under: its owner's, which for a desktop with no owner is the
 *  workspace owner's one key. */
export function shortcutHolderOf(desktop: Desktop): string {
  return desktop.owner ?? OWNER_KEY;
}

/** The shortcuts a person's desktops show: their own list, or the workspace owner's while they have none on file
 *  (a person who has changed none yet: their first edit starts their own list from the owner's), or none. */
export function shortcutsOfPerson(shortcutsByPerson: ShortcutsByPerson, person: string): readonly DesktopShortcut[] {
  return shortcutsByPerson[person] ?? shortcutsByPerson[OWNER_KEY] ?? [];
}

/** The shortcuts the desktop shows: its owner's (``shortcutsOfPerson``), the same on every desktop they own. On one
 *  of the viewer's own desktops that is the viewer's own list, the one every edit acts on. */
export function shortcutsOfDesktop(state: DesktopState, desktop: Desktop): readonly DesktopShortcut[] {
  return shortcutsOfPerson(state.shortcutsByPerson, shortcutHolderOf(desktop));
}

/** The map with ``person``'s list replaced, as an edit's answer or an optimistic write leaves it. */
export function withPersonShortcuts(
  shortcutsByPerson: ShortcutsByPerson,
  person: string,
  shortcuts: readonly DesktopShortcut[],
): ShortcutsByPerson {
  return { ...shortcutsByPerson, [person]: shortcuts };
}

/** Where a shortcut added with no cell goes: the first cell in reading order over the current grid
 *  that no shortcut the desktop shows is placed in, counting an internal app's undrawn shortcut, which keeps
 *  its cell for when it is drawn again. */
export function cellForAddedShortcut(state: DesktopState, desktop: Desktop, dimensions: GridDimensions): GridCell {
  return firstFreeCellInReadingOrder(
    drawnCells(placeShortcuts(shortcutsOfDesktop(state, desktop), dimensions)),
    dimensions.columns,
  );
}

export function isShortcutOf(shortcut: DesktopShortcut, app: string, launch: string): boolean {
  return shortcut.target.app === app && shortcut.target.launch === launch;
}

/** The shortcuts the desktop shows that are drawn: all but those of an internal app, which no surface offers to
 *  open. An app the page does not know yet keeps its shortcut, drawn as connecting. */
export function drawnShortcutsOf(state: DesktopState, desktop: Desktop): DesktopShortcut[] {
  return shortcutsOfDesktop(state, desktop).filter(
    (shortcut) => appByName(state, shortcut.target.app)?.internal !== true,
  );
}

/** The shortcut of ``(app, launch)`` the desktop shows; a person's list holds at most one. */
export function findShortcut(
  state: DesktopState,
  desktop: Desktop,
  app: string,
  launch: string,
): DesktopShortcut | undefined {
  return shortcutsOfDesktop(state, desktop).find((shortcut) => isShortcutOf(shortcut, app, launch));
}

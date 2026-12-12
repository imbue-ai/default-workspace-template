/**
 * The verbs a window's menu, and a taskbar entry's context menu, offer: only what the shell
 * itself can do (concepts.md section 2.2). Move and resize opens the grid of backdrop zones the
 * maximize control opens on hover, as a submenu; Fullscreen fills the viewport with the window
 * (Exit fullscreen brings it back) and Immersive asks the Imbue Studio chrome to take the whole
 * app window with the keyboard locked, where the chrome can (the Screen spec, section 12); Share asks the Imbue Studio chrome
 * to open its share settings for the app (for every app but an internal one: ``isAppShareable``); beside it, for the
 * workspace's owner and an app that may be opened by link (``isAppLinkShareable``), "Share <App> by link..." starts a
 * chat that reviews the app before opening it to anyone with its link, and "Stop sharing <App> by link" closes an open
 * link at once; Quit closes every window of
 * the app and stops its program where the workspace can honestly do so (the stop-when-no-windows
 * spec, section 7); Close removes the window for
 * everyone, and closes a pinned window, which is never closed for everyone, for this client alone --
 * minimized, and its entry out of this client's bar (pinned-taskbar-entries plan
 * section 4.4). Defined once so both menus render the identical list off the identical rule.
 */

import m from "mithril";
import { icon, shareIcon } from "@imbue/workspace-ui/src/components/icons";
import type { MenuRow, SubmenuChildRow } from "@imbue/workspace-ui/src/components/menu";
import { OPEN_SHARE_SETTINGS, sendToEmbedder } from "@imbue/workspace-ui/src/embed";
import { glyph } from "./glyphs";
import { windowSizeSubmenuRow } from "./WindowSizeRow";
import type { WindowSizeActions } from "./WindowSizeRow";
import type { AppRecord, EntryMode } from "../model/records";
import type { EntryLook } from "../reducers/desktopState";

/** The width the shell's menus, the desktop's and the phone's, never go under, so a menu of two-word verbs is still
 *  a card. */
export const MENU_MIN_WIDTH = 176;

/** The menu row's glyph size: the icon box is cut for the shared icon set's 24-frame glyphs at this size. */
const MENU_GLYPH_SIZE = 16;

/** The fullscreen and immersive verbs of a window's menu. */
export interface WindowFullscreenActions {
  /** Whether the window fills the viewport now, so the row offers the way back. */
  readonly isFullscreen: boolean;
  /** Fill the viewport with the window, or bring a fullscreen one back to its kept frame. */
  readonly toggleFullscreen: () => void;
  /** Whether the chrome has the app window immersive now, so the row offers the way out. */
  readonly isImmersive: boolean;
  /** Enter (or leave) immersive mode; null where the chrome cannot do it (a plain browser, an older chrome). The
   *  row runs it straight from the click, since the chrome needs the gesture's activation to go fullscreen. */
  readonly immersive: (() => void) | null;
}

/** What the window menu's Theming submenu offers (docs/system/themeable-apps.md): On and Off once the app is
 *  themeable, and Enable theming until it is. */
export interface WindowThemeActions {
  /** Whether the app is written to wear the theme over its own look; until it is, On and Off are greyed. */
  readonly isThemeable: boolean;
  /** Whether the app's pages wear the workspace's theme now. */
  readonly isOn: boolean;
  readonly setOn: (isOn: boolean) => void;
  /** Draft the request that makes the app themeable into the main chat; null with no chat to draft into. */
  readonly enable: (() => void) | null;
}

/** The chat request "Enable theming" drafts: the app made themeable, following the workspace's guide. */
export function enableThemingPrompt(appName: string): string {
  return (
    `Make the ${appName} app themeable, following docs/system/themeable-apps.md, and keep how it works. ` +
    "Show me before keeping the change."
  );
}

function themeSubmenuRow(actions: WindowThemeActions): MenuRow {
  const check = (isChosen: boolean): m.Children =>
    actions.isThemeable && isChosen ? m.trust(icon("check", { size: 16, strokeWidth: 2.5 })) : undefined;
  const rows: SubmenuChildRow[] = [
    {
      kind: "action",
      key: "theme-on",
      label: "On",
      isDisabled: !actions.isThemeable,
      trailing: check(actions.isOn),
      onSelect: () => actions.setOn(true),
    },
    {
      kind: "action",
      key: "theme-off",
      label: "Off",
      isDisabled: !actions.isThemeable,
      trailing: check(!actions.isOn),
      onSelect: () => actions.setOn(false),
    },
  ];
  if (!actions.isThemeable && actions.enable !== null) {
    rows.push(
      { kind: "divider" },
      { kind: "action", key: "theme-enable", label: "Enable theming", onSelect: actions.enable },
    );
  }
  return {
    kind: "submenu",
    key: "theme",
    label: "Theming",
    value: actions.isThemeable && actions.isOn ? "On" : "Off",
    rows: () => rows,
  };
}

export interface WindowMenuActions {
  /** The zone grid's actions, or null where there is nothing to place (a window since closed) or the window's app
   *  declares it cannot maximize. */
  readonly size: WindowSizeActions | null;
  /** Run after a size is picked, to take the menu down. */
  readonly onSized: () => void;
  /** The fullscreen and immersive rows, or null where there is no window to fill the viewport with, or the window's
   *  app declares it cannot maximize. */
  readonly fullscreen: WindowFullscreenActions | null;
  /** Null when there is no share surface for the app (an internal app). */
  readonly share: (() => void) | null;
  /** Null unless the viewer owns the workspace and the app may be opened by link. */
  readonly linkSharing: LinkSharingActions | null;
  /** Null when the workspace cannot stop the app (a critical one). */
  readonly quit: (() => void) | null;
  /** Pull the window out into a desktop window of the embedding chrome's own (the pull-out-window spec); null
   *  where the chrome cannot (a plain browser, an older chrome). */
  readonly popOut: (() => void) | null;
  /** Close the window for everyone; for a pinned window, which is never closed for everyone, this closes it for
   *  this client alone (minimized, and its entry out of this client's bar). */
  readonly close: () => void;
  /** Null for an app that wears the theme itself, or declares that it is not themed. */
  readonly theme: WindowThemeActions | null;
}

/** Whether the app can be shared on its own: every app the shell lists but an internal one, which the Imbue Studio
 *  chrome's share settings never list. The one rule behind the window menu's row and the phone's, and the first
 *  half of the title bar's (``isAppSharedFromTitleBar``). */
export function isAppShareable(app: AppRecord | undefined): app is AppRecord {
  return app !== undefined && !app.internal;
}

/** Whether the title bar offers Share for the app: one that can be shared on its own and that was built on the
 *  workspace. An app that is part of the workspace itself keeps Share in its window menu alone. */
export function isAppSharedFromTitleBar(app: AppRecord | undefined): app is AppRecord {
  return isAppShareable(app) && !app.system;
}

/** Whether the app may be opened to anyone with its link: the share gateway's rule (``share_grants``'
 *  ``is_link_shareable_app``), which the shell's records carry as the three flags it reads. Never an internal app,
 *  a part of the workspace itself (the terminal, the chat, files), or a critical one: a link to any of those would
 *  hand a stranger the workspace. */
export function isAppLinkShareable(app: AppRecord | undefined): app is AppRecord {
  return app !== undefined && !app.internal && !app.system && !app.critical;
}

/** Whether a window of the app wears the "Open by link" marker: an app that may be opened by link and is. */
export function isAppLinkOpen(app: AppRecord | undefined): app is AppRecord {
  return isAppLinkShareable(app) && app.link_open;
}

/** The link-sharing row's verbs: start the reviewed opening of the app's link, or close it at once. */
export interface LinkSharingActions {
  /** Whether anyone with the app's link may use it now, so the row offers to stop that. */
  readonly isOpen: boolean;
  /** Start a chat that reviews the app and, on the owner's yes, opens its link. */
  readonly share: () => void;
  /** Close the app's link at once. */
  readonly stop: () => void;
}

/** The label of the row that opens an app's link, which goes on in a chat (hence the ellipsis). */
export function shareByLinkLabel(app: AppRecord): string {
  return `Share ${app.display_name} by link...`;
}

/** The label of the row that closes an app's open link. */
export function stopSharingByLinkLabel(app: AppRecord): string {
  return `Stop sharing ${app.display_name} by link`;
}

function linkSharingRow(app: AppRecord, actions: LinkSharingActions): MenuRow {
  return actions.isOpen
    ? {
        kind: "action",
        key: "stop-link-sharing",
        label: stopSharingByLinkLabel(app),
        icon: "globe",
        onSelect: actions.stop,
      }
    : { kind: "action", key: "share-by-link", label: shareByLinkLabel(app), icon: "globe", onSelect: actions.share };
}

/** Ask the Imbue Studio chrome to open its share settings for ``app``; the embed contract names the app by the
 *  key it gives it. */
export function openShareSettings(app: AppRecord): void {
  sendToEmbedder(OPEN_SHARE_SETTINGS, { serviceName: app.name });
}

/** Share, sharing by link right beside it, and Quit, each where it applies. */
function shareAndQuitRows(
  app: AppRecord | undefined,
  share: (() => void) | null,
  linkSharing: LinkSharingActions | null,
  quit: (() => void) | null,
): MenuRow[] {
  if (app === undefined) return [];
  const rows: MenuRow[] = [];
  if (share !== null) {
    rows.push({
      kind: "action",
      key: "share",
      label: `Share ${app.display_name}`,
      // The named icons a menu draws are 14 across.
      icon: { markup: shareIcon(16) },
      onSelect: share,
    });
  }
  if (linkSharing !== null) rows.push(linkSharingRow(app, linkSharing));
  if (quit !== null) {
    rows.push({ kind: "action", key: "quit", label: `Quit ${app.display_name}`, icon: "power", onSelect: quit });
  }
  return rows;
}

/** Fullscreen (or Exit fullscreen), and Immersive (or Leave immersive) where the chrome can. */
function fullscreenRows(actions: WindowFullscreenActions): MenuRow[] {
  const rows: MenuRow[] = [
    {
      kind: "action",
      key: "fullscreen",
      label: actions.isFullscreen ? "Exit fullscreen" : "Fullscreen",
      icon: { markup: glyph(actions.isFullscreen ? "exit-fullscreen" : "fullscreen", MENU_GLYPH_SIZE) },
      onSelect: actions.toggleFullscreen,
    },
  ];
  if (actions.immersive !== null) {
    rows.push({
      kind: "action",
      key: "immersive",
      label: actions.isImmersive ? "Leave immersive" : "Immersive",
      icon: { markup: glyph("fullscreen", MENU_GLYPH_SIZE) },
      onSelect: actions.immersive,
    });
  }
  return rows;
}

/** The window menu's rows, in display order. */
export function windowMenuRows(app: AppRecord | undefined, actions: WindowMenuActions): MenuRow[] {
  const rows: MenuRow[] = [];
  if (actions.size !== null) rows.push(windowSizeSubmenuRow(actions.size, actions.onSized));
  if (actions.fullscreen !== null) rows.push(...fullscreenRows(actions.fullscreen));
  if (rows.length > 0) rows.push({ kind: "divider" });
  if (actions.theme !== null) rows.push(themeSubmenuRow(actions.theme), { kind: "divider" });
  if (actions.popOut !== null) {
    rows.push({
      kind: "action",
      key: "pop-out",
      label: "Open in its own window",
      icon: "external-link",
      onSelect: actions.popOut,
    });
  }
  rows.push(...shareAndQuitRows(app, actions.share, actions.linkSharing, actions.quit));
  // A rule, not a second one, and none at all above the first row: with neither Share nor Quit
  // between them, the divider under Move and resize is already the one Close needs.
  if (rows.length > 0 && rows[rows.length - 1]?.kind !== "divider") rows.push({ kind: "divider" });
  rows.push({ kind: "action", key: "close", label: "Close", icon: "close", onSelect: actions.close });
  return rows;
}

/** What a phone's window menu offers (plan-phone-interface.md): no placement verbs, no pull-out, and no Close,
 *  since a window's row has its own X. */
export interface PhoneWindowMenuActions {
  readonly refresh: () => void;
  /** Null when there is no share surface: an internal app, or a page no chrome embeds. */
  readonly share: (() => void) | null;
  /** Null unless the viewer owns the workspace and the app may be opened by link. */
  readonly linkSharing: LinkSharingActions | null;
  /** Null when the workspace cannot stop the app. */
  readonly quit: (() => void) | null;
}

/** The phone's window menu: Refresh, then Share and Quit where they apply. */
export function phoneWindowMenuRows(app: AppRecord | undefined, actions: PhoneWindowMenuActions): MenuRow[] {
  return [
    { kind: "action", key: "refresh", label: "Refresh", icon: "refresh", onSelect: actions.refresh },
    ...shareAndQuitRows(app, actions.share, actions.linkSharing, actions.quit),
  ];
}

/** The presentation verbs of a pinned entry's menu (pinned-taskbar-entries plan section 4.4). */
export interface EntryPresentationActions {
  readonly look: EntryLook;
  /** Where the avatar creature lives: in the tray (``bar``), or floating above the windows. */
  readonly setMode: (mode: EntryMode) => void;
  /** Open the avatar chooser; offered while the pin declares the avatar. */
  readonly changeAvatar: () => void;
}

export interface TaskbarEntryMenuActions {
  readonly isMinimized: boolean;
  readonly isMaximized: boolean;
  /** Pulled out into a desktop window of the chrome's own: the entry offers to show it and to bring it back. */
  readonly isDetached: boolean;
  /** Raise or reopen the window's own desktop window. */
  readonly show: () => void;
  /** Bring a pulled-out window back to the desktop. */
  readonly bringBack: () => void;
  readonly restore: () => void;
  readonly minimize: () => void;
  /** Null for a window that is never maximized (its app declares it cannot be), which offers Restore size alone,
   *  and only while it is maximized. */
  readonly maximize: (() => void) | null;
  readonly unmaximize: () => void;
  /** Close the window for everyone; for a pinned window, minimize it and take this client's entry out of the bar. */
  readonly close: () => void;
  /** Null for an ordinary window's entry, which has no presentation to choose. */
  readonly presentation: EntryPresentationActions | null;
  /** Add the window's app to the desktop, or take it off; null when the app has no shortcut to add. */
  readonly desktopShortcut: MenuRow | null;
}

/** A taskbar entry's context menu: Restore or Minimize, Maximize (where the window can be) or Restore size (for a
 *  pulled-out window, Show and Bring back to desktop instead of those), then for a pinned entry Float or Move to
 *  taskbar (where the avatar creature lives) and the avatar chooser when the pin declares one, then Add to desktop
 *  or Remove from desktop, then Close. */
export function taskbarEntryMenuRows(actions: TaskbarEntryMenuActions): MenuRow[] {
  // A pulled-out window's arrangement is the chrome's: the entry shows its window or brings it back.
  const rows: MenuRow[] = actions.isDetached
    ? [
        { kind: "action", key: "show", label: "Show", onSelect: actions.show },
        { kind: "action", key: "bring-back", label: "Bring back to desktop", onSelect: actions.bringBack },
      ]
    : [
        actions.isMinimized
          ? { kind: "action", key: "restore", label: "Restore", onSelect: actions.restore }
          : { kind: "action", key: "minimize", label: "Minimize", onSelect: actions.minimize },
      ];
  if (!actions.isDetached) {
    if (actions.isMaximized) {
      rows.push({ kind: "action", key: "unmaximize", label: "Restore size", onSelect: actions.unmaximize });
    } else if (actions.maximize !== null) {
      rows.push({ kind: "action", key: "maximize", label: "Maximize", onSelect: actions.maximize });
    }
  }
  const presentation = actions.presentation;
  if (presentation !== null) {
    const { look, setMode, changeAvatar } = presentation;
    const presentationRows: MenuRow[] = [
      look.mode === "floating"
        ? { kind: "action", key: "move-to-taskbar", label: "Move to taskbar", onSelect: () => setMode("bar") }
        : { kind: "action", key: "float", label: "Float", onSelect: () => setMode("floating") },
    ];
    if (look.declaredStyle === "avatar") {
      presentationRows.push({
        kind: "action",
        key: "change-avatar",
        label: "Change avatar...",
        onSelect: changeAvatar,
      });
    }
    rows.push({ kind: "divider" }, ...presentationRows);
  }
  if (actions.desktopShortcut !== null) rows.push({ kind: "divider" }, actions.desktopShortcut);
  rows.push(
    { kind: "divider" },
    { kind: "action", key: "close", label: "Close", icon: "close", onSelect: actions.close },
  );
  return rows;
}

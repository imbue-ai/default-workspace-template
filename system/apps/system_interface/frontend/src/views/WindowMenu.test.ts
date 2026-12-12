import { describe, expect, it, vi } from "vitest";
import { shareIcon } from "@imbue/workspace-ui/src/components/icons";
import type { EntryLook } from "../reducers/desktopState";
import { appRecord } from "../testing/records";
import type { ActionRow, MenuRow } from "@imbue/workspace-ui/src/components/menu";
import {
  enableThemingPrompt,
  isAppLinkOpen,
  isAppLinkShareable,
  isAppShareable,
  phoneWindowMenuRows,
  taskbarEntryMenuRows,
  windowMenuRows,
} from "./WindowMenu";

function keysOf(rows: MenuRow[]): string[] {
  return rows.map((row) =>
    row.kind === "divider" ? "|" : row.kind === "section" ? `§${row.label}` : (row.key ?? ""),
  );
}

/** The action row `key` names, for a test that means to run it or read its label. */
function rowOf(rows: MenuRow[], key: string): ActionRow {
  const row = rows.find((candidate) => candidate.kind === "action" && candidate.key === key);
  if (row === undefined || row.kind !== "action") throw new Error(`no ${key} row`);
  return row;
}

const size = { setState: vi.fn(), setFrame: vi.fn() };
const fullscreen = { isFullscreen: false, toggleFullscreen: vi.fn(), isImmersive: false, immersive: null };

describe("isAppShareable", () => {
  it("takes every app the shell lists but an internal one, the critical ones included", () => {
    expect(isAppShareable(appRecord("docs"))).toBe(true);
    expect(isAppShareable(appRecord("chat", { critical: true }))).toBe(true);
    expect(isAppShareable(appRecord("gateway", { internal: true }))).toBe(false);
    expect(isAppShareable(appRecord("gateway", { internal: true, critical: true }))).toBe(false);
    expect(isAppShareable(undefined)).toBe(false);
  });
});

describe("windowMenuRows", () => {
  it("offers Move and resize, Share, Quit, and Close for an ordinary running app", () => {
    const app = appRecord("docs");
    const quit = vi.fn();
    const rows = windowMenuRows(app, {
      size,
      onSized: vi.fn(),
      fullscreen,
      share: vi.fn(),
      linkSharing: null,
      quit,
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
    expect(keysOf(rows)).toEqual(["size", "fullscreen", "|", "share", "quit", "|", "close"]);
    const quitRow = rowOf(rows, "quit");
    expect(quitRow.label).toBe("Quit Docs");
    quitRow.onSelect();
    expect(quit).toHaveBeenCalledTimes(1);
  });

  it("offers Quit for a stopped app too: it still closes the app's windows", () => {
    const stopped = appRecord("docs", { is_running: false });
    expect(
      keysOf(
        windowMenuRows(stopped, {
          size,
          onSized: vi.fn(),
          fullscreen,
          share: null,
          linkSharing: null,
          quit: vi.fn(),
          popOut: null,
          close: vi.fn(),
          theme: null,
        }),
      ),
    ).toEqual(["size", "fullscreen", "|", "quit", "|", "close"]);
  });

  it("names the app on the Share row, draws it with the share glyph, and runs the caller's share", () => {
    const share = vi.fn();
    const rows = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen,
      share,
      linkSharing: null,
      quit: null,
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
    const shareRow = rowOf(rows, "share");
    expect(shareRow.label).toBe("Share Docs");
    expect(shareRow.icon).toEqual({ markup: shareIcon(16) });
    shareRow.onSelect();
    expect(share).toHaveBeenCalledTimes(1);
  });

  it("offers Share without Quit for an app that can be shared and not stopped (a critical one)", () => {
    const chat = appRecord("chat", { critical: true });
    expect(
      keysOf(
        windowMenuRows(chat, {
          size,
          onSized: vi.fn(),
          fullscreen,
          share: vi.fn(),
          linkSharing: null,
          quit: null,
          popOut: null,
          close: vi.fn(),
          theme: null,
        }),
      ),
    ).toEqual(["size", "fullscreen", "|", "share", "|", "close"]);
  });

  it("offers neither Share nor Quit where the caller gives none (an internal app, one the workspace cannot stop)", () => {
    expect(
      keysOf(
        windowMenuRows(appRecord("docs"), {
          size,
          onSized: vi.fn(),
          fullscreen,
          share: null,
          linkSharing: null,
          quit: null,
          popOut: null,
          close: vi.fn(),
          theme: null,
        }),
      ),
    ).toEqual(["size", "fullscreen", "|", "close"]);
  });

  it("drops Move and resize where the caller gives none (a window since closed)", () => {
    expect(
      keysOf(
        windowMenuRows(appRecord("docs"), {
          size: null,
          onSized: vi.fn(),
          fullscreen: null,
          share: null,
          linkSharing: null,
          quit: null,
          popOut: null,
          close: vi.fn(),
          theme: null,
        }),
      ),
    ).toEqual(["close"]);
  });

  it("offers Close whatever the caller does with it (a pinned window's minimizes)", () => {
    const close = vi.fn();
    const rows = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen,
      share: null,
      linkSharing: null,
      quit: null,
      popOut: null,
      close,
      theme: null,
    });
    expect(keysOf(rows)).toEqual(["size", "fullscreen", "|", "close"]);
    rowOf(rows, "close").onSelect();
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("offers only Move and resize and Close for a window of an app the shell no longer lists", () => {
    expect(
      keysOf(
        windowMenuRows(undefined, {
          size,
          onSized: vi.fn(),
          fullscreen,
          share: vi.fn(),
          linkSharing: null,
          quit: vi.fn(),
          popOut: null,
          close: vi.fn(),
          theme: null,
        }),
      ),
    ).toEqual(["size", "fullscreen", "|", "close"]);
  });
});

describe("taskbarEntryMenuRows", () => {
  const actions = {
    isDetached: false,
    show: vi.fn(),
    bringBack: vi.fn(),
    restore: vi.fn(),
    minimize: vi.fn(),
    maximize: vi.fn(),
    unmaximize: vi.fn(),
    close: vi.fn(),
    presentation: null,
    desktopShortcut: null,
  };

  it("offers a pinned entry the float verb and, when the pin declares the avatar, its chooser", () => {
    const setMode = vi.fn();
    const changeAvatar = vi.fn();
    const pinnedEntries = (look: EntryLook, options: { isMinimized?: boolean } = {}) =>
      taskbarEntryMenuRows({
        ...actions,
        close: vi.fn(),
        isMinimized: options.isMinimized ?? false,
        isMaximized: false,
        presentation: { look, setMode, changeAvatar },
      });
    const inBar = pinnedEntries(
      { mode: "bar", style: "avatar", declaredStyle: "avatar", position: null, isWindowShown: true },
      { isMinimized: true },
    );
    expect(keysOf(inBar)).toEqual(["restore", "maximize", "|", "float", "change-avatar", "|", "close"]);
    expect(rowOf(inBar, "change-avatar").label).toBe("Change avatar...");
    rowOf(inBar, "change-avatar").onSelect();
    expect(changeAvatar).toHaveBeenCalledTimes(1);
    rowOf(inBar, "float").onSelect();
    expect(setMode).toHaveBeenCalledWith("floating");
    const floating = pinnedEntries({
      mode: "floating",
      style: "plain",
      declaredStyle: "avatar",
      position: null,
      isWindowShown: true,
    });
    expect(keysOf(floating)).toEqual(["minimize", "maximize", "|", "move-to-taskbar", "change-avatar", "|", "close"]);
    rowOf(floating, "move-to-taskbar").onSelect();
    expect(setMode).toHaveBeenCalledWith("bar");
    // A pin declaring no avatar offers no chooser row.
    const plainPin = pinnedEntries({
      mode: "bar",
      style: "plain",
      declaredStyle: "plain",
      position: null,
      isWindowShown: true,
    });
    expect(keysOf(plainPin)).toEqual(["minimize", "maximize", "|", "float", "|", "close"]);
  });

  it("offers Restore or Minimize, Maximize or Restore size, and Close", () => {
    expect(keysOf(taskbarEntryMenuRows({ ...actions, isMinimized: true, isMaximized: false }))).toEqual([
      "restore",
      "maximize",
      "|",
      "close",
    ]);
    expect(keysOf(taskbarEntryMenuRows({ ...actions, isMinimized: false, isMaximized: true }))).toEqual([
      "minimize",
      "unmaximize",
      "|",
      "close",
    ]);
  });

  it("offers no Maximize for a window that is never maximized, and Restore size only if it is maximized anyway", () => {
    const neverMaximized = { ...actions, maximize: null };
    expect(keysOf(taskbarEntryMenuRows({ ...neverMaximized, isMinimized: false, isMaximized: false }))).toEqual([
      "minimize",
      "|",
      "close",
    ]);
    expect(keysOf(taskbarEntryMenuRows({ ...neverMaximized, isMinimized: false, isMaximized: true }))).toEqual([
      "minimize",
      "unmaximize",
      "|",
      "close",
    ]);
  });

  it("offers the app's desktop row, when there is one, between the other verbs and Close", () => {
    const onSelect = vi.fn();
    const rows = taskbarEntryMenuRows({
      ...actions,
      isMinimized: false,
      isMaximized: false,
      desktopShortcut: { kind: "action", key: "add-to-desktop", label: "Add to desktop", onSelect },
    });
    expect(keysOf(rows)).toEqual(["minimize", "maximize", "|", "add-to-desktop", "|", "close"]);
    rowOf(rows, "add-to-desktop").onSelect();
    expect(onSelect).toHaveBeenCalledTimes(1);
  });

  it("offers Close for a pinned window's entry too (the caller minimizes it)", () => {
    expect(
      keysOf(taskbarEntryMenuRows({ ...actions, close: vi.fn(), isMinimized: true, isMaximized: false })),
    ).toEqual(["restore", "maximize", "|", "close"]);
  });

  it("offers a pulled-out window's entry Show and Bring back in place of the arrangement verbs, minimized or not", () => {
    for (const isMinimized of [false, true]) {
      const show = vi.fn();
      const bringBack = vi.fn();
      const rows = taskbarEntryMenuRows({
        ...actions,
        isDetached: true,
        show,
        bringBack,
        isMinimized,
        isMaximized: false,
      });
      expect(keysOf(rows)).toEqual(["show", "bring-back", "|", "close"]);
      rowOf(rows, "show").onSelect();
      rowOf(rows, "bring-back").onSelect();
      expect(show).toHaveBeenCalledTimes(1);
      expect(bringBack).toHaveBeenCalledTimes(1);
      expect(rowOf(rows, "bring-back").label).toBe("Bring back to desktop");
    }
  });
});

describe("the pull-out row", () => {
  it("offers Open in its own window ahead of Share where the chrome can pull a window out, and nothing otherwise", () => {
    const popOut = vi.fn();
    const rows = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen,
      share: vi.fn(),
      linkSharing: null,
      quit: vi.fn(),
      popOut,
      close: vi.fn(),
      theme: null,
    });
    expect(keysOf(rows)).toEqual(["size", "fullscreen", "|", "pop-out", "share", "quit", "|", "close"]);
    expect(rowOf(rows, "pop-out").label).toBe("Open in its own window");
    rowOf(rows, "pop-out").onSelect();
    expect(popOut).toHaveBeenCalledTimes(1);
    const without = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen,
      share: null,
      linkSharing: null,
      quit: null,
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
    expect(keysOf(without)).toEqual(["size", "fullscreen", "|", "close"]);
  });
});

describe("the fullscreen rows", () => {
  it("offers Fullscreen after Move and resize, reading Exit fullscreen while the window fills the viewport", () => {
    const toggleFullscreen = vi.fn();
    const rows = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen: { isFullscreen: false, toggleFullscreen, isImmersive: false, immersive: null },
      share: null,
      linkSharing: null,
      quit: null,
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
    expect(keysOf(rows)).toEqual(["size", "fullscreen", "|", "close"]);
    expect(rowOf(rows, "fullscreen").label).toBe("Fullscreen");
    rowOf(rows, "fullscreen").onSelect();
    expect(toggleFullscreen).toHaveBeenCalledTimes(1);
    const filled = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen: { isFullscreen: true, toggleFullscreen, isImmersive: false, immersive: null },
      share: null,
      linkSharing: null,
      quit: null,
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
    expect(rowOf(filled, "fullscreen").label).toBe("Exit fullscreen");
  });

  it("offers Immersive only where the chrome can do it, reading Leave immersive while it is on", () => {
    const immersive = vi.fn();
    const rows = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen: { isFullscreen: false, toggleFullscreen: vi.fn(), isImmersive: false, immersive },
      share: null,
      linkSharing: null,
      quit: null,
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
    expect(keysOf(rows)).toEqual(["size", "fullscreen", "immersive", "|", "close"]);
    expect(rowOf(rows, "immersive").label).toBe("Immersive");
    rowOf(rows, "immersive").onSelect();
    expect(immersive).toHaveBeenCalledTimes(1);
    const on = windowMenuRows(appRecord("docs"), {
      size,
      onSized: vi.fn(),
      fullscreen: { isFullscreen: false, toggleFullscreen: vi.fn(), isImmersive: true, immersive },
      share: null,
      linkSharing: null,
      quit: null,
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
    expect(rowOf(on, "immersive").label).toBe("Leave immersive");
  });
});

describe("the window menu's Theming submenu", () => {
  function themingRows(theme: Parameters<typeof windowMenuRows>[1]["theme"]) {
    const rows = windowMenuRows(appRecord("notes"), {
      size,
      onSized: vi.fn(),
      fullscreen: null,
      share: null,
      linkSharing: null,
      quit: null,
      popOut: null,
      close: vi.fn(),
      theme,
    });
    const submenu = rows.find((row) => row.kind === "submenu" && row.key === "theme");
    if (submenu?.kind !== "submenu" || submenu.rows === undefined) throw new Error("no Theming submenu");
    return { submenu, children: submenu.rows() };
  }

  it("turns a themeable app's theming on and off, with the current one checked", () => {
    const setOn = vi.fn();
    const { submenu, children } = themingRows({ isThemeable: true, isOn: true, setOn, enable: vi.fn() });
    expect(submenu.label).toBe("Theming");
    expect(submenu.value).toBe("On");
    expect(children.map((row) => (row.kind === "divider" ? "|" : "key" in row ? row.key : ""))).toEqual([
      "theme-on",
      "theme-off",
    ]);
    const [on, off] = children;
    if (on.kind !== "action" || off.kind !== "action") throw new Error("no On and Off rows");
    expect(on.trailing).not.toBeUndefined();
    expect(off.trailing).toBeUndefined();
    off.onSelect();
    expect(setOn).toHaveBeenCalledWith(false);
  });

  it("greys On and Off for an app that is not themeable yet, and offers Enable theming", () => {
    const enable = vi.fn();
    const { submenu, children } = themingRows({ isThemeable: false, isOn: false, setOn: vi.fn(), enable });
    expect(submenu.value).toBe("Off");
    expect(children.map((row) => (row.kind === "divider" ? "|" : "key" in row ? row.key : ""))).toEqual([
      "theme-on",
      "theme-off",
      "|",
      "theme-enable",
    ]);
    expect(children.slice(0, 2).every((row) => row.kind === "action" && row.isDisabled === true)).toBe(true);
    const enableRow = children[3];
    if (enableRow.kind !== "action") throw new Error("no Enable theming row");
    enableRow.onSelect();
    expect(enable).toHaveBeenCalled();
  });

  it("drafts a request to make the app themeable by the workspace's guide", () => {
    expect(enableThemingPrompt("Notes")).toContain(
      "Make the Notes app themeable, following docs/system/themeable-apps.md",
    );
  });
});

describe("phoneWindowMenuRows", () => {
  it("offers Refresh, then Share and Quit where the caller gives them", () => {
    const share = vi.fn();
    const rows = phoneWindowMenuRows(appRecord("docs"), { refresh: vi.fn(), share, linkSharing: null, quit: vi.fn() });
    expect(keysOf(rows)).toEqual(["refresh", "share", "quit"]);
    rowOf(rows, "share").onSelect();
    expect(share).toHaveBeenCalledTimes(1);
    expect(
      keysOf(phoneWindowMenuRows(appRecord("docs"), { refresh: vi.fn(), share: null, linkSharing: null, quit: null })),
    ).toEqual(["refresh"]);
  });
});

describe("sharing by link", () => {
  const linkSharing = (isOpen: boolean) => ({ isOpen, share: vi.fn(), stop: vi.fn() });

  function menuRows(app: ReturnType<typeof appRecord>, actions: ReturnType<typeof linkSharing> | null): MenuRow[] {
    return windowMenuRows(app, {
      size,
      onSized: vi.fn(),
      fullscreen,
      share: vi.fn(),
      linkSharing: actions,
      quit: vi.fn(),
      popOut: null,
      close: vi.fn(),
      theme: null,
    });
  }

  it("may open by link only an app that is neither internal, part of the workspace itself, nor critical", () => {
    expect(isAppLinkShareable(appRecord("oracle"))).toBe(true);
    expect(isAppLinkShareable(appRecord("gateway", { internal: true }))).toBe(false);
    expect(isAppLinkShareable(appRecord("files", { system: true }))).toBe(false);
    expect(isAppLinkShareable(appRecord("terminal", { critical: true }))).toBe(false);
    expect(isAppLinkShareable(appRecord("chat", { system: true, critical: true }))).toBe(false);
    expect(isAppLinkShareable(undefined)).toBe(false);
  });

  it("marks a window open by link only for an app that may be and is", () => {
    expect(isAppLinkOpen(appRecord("oracle", { link_open: true }))).toBe(true);
    expect(isAppLinkOpen(appRecord("oracle"))).toBe(false);
    // An older or a hand-edited grant on an app that may never be link-shared is not worn: the gateway ignores it.
    expect(isAppLinkOpen(appRecord("terminal", { critical: true, link_open: true }))).toBe(false);
    expect(isAppLinkOpen(undefined)).toBe(false);
  });

  it("offers Share <App> by link... right after Share while the link is closed, and starts the review", () => {
    const actions = linkSharing(false);
    const rows = menuRows(appRecord("oracle"), actions);

    expect(keysOf(rows)).toEqual(["size", "fullscreen", "|", "share", "share-by-link", "quit", "|", "close"]);
    const row = rowOf(rows, "share-by-link");
    expect(row.label).toBe("Share Oracle by link...");
    expect(row.icon).toBe("globe");
    row.onSelect();
    expect(actions.share).toHaveBeenCalledTimes(1);
    expect(actions.stop).not.toHaveBeenCalled();
  });

  it("reads Stop sharing <App> by link while the link is open, and closes it", () => {
    const actions = linkSharing(true);
    const rows = menuRows(appRecord("oracle", { link_open: true }), actions);

    expect(keysOf(rows)).toEqual(["size", "fullscreen", "|", "share", "stop-link-sharing", "quit", "|", "close"]);
    const row = rowOf(rows, "stop-link-sharing");
    expect(row.label).toBe("Stop sharing Oracle by link");
    row.onSelect();
    expect(actions.stop).toHaveBeenCalledTimes(1);
    expect(actions.share).not.toHaveBeenCalled();
  });

  it("offers no link row where the caller gives none (a visitor, or an app that may not be link-shared)", () => {
    expect(keysOf(menuRows(appRecord("oracle"), null))).toEqual([
      "size",
      "fullscreen",
      "|",
      "share",
      "quit",
      "|",
      "close",
    ]);
  });

  it("offers the same row in the phone's window menu, between Share and Quit", () => {
    const closed = linkSharing(false);
    const rows = phoneWindowMenuRows(appRecord("oracle"), {
      refresh: vi.fn(),
      share: vi.fn(),
      linkSharing: closed,
      quit: vi.fn(),
    });
    expect(keysOf(rows)).toEqual(["refresh", "share", "share-by-link", "quit"]);
    const open = linkSharing(true);
    const openRows = phoneWindowMenuRows(appRecord("oracle", { link_open: true }), {
      refresh: vi.fn(),
      share: null,
      linkSharing: open,
      quit: null,
    });
    expect(keysOf(openRows)).toEqual(["refresh", "stop-link-sharing"]);
    rowOf(openRows, "stop-link-sharing").onSelect();
    expect(open.stop).toHaveBeenCalledTimes(1);
  });
});

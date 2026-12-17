/**
 * The phone layout (plan-phone-interface.md): the update banners, then the page host (the one shown window's
 * page, or the home grid over it), the toasts, and the bar; the windows and start sheets rise over all of it,
 * and a window's menu or an app's launch rows open as the desktop's menus do. What it shows is the store's
 * (``state.phone``); the sheets' text and highlight and which menu is open are this view's own.
 *
 * The layout is sized to the visual viewport rather than the layout one, so a soft keyboard leaves the page above
 * it in view; the bar steps aside while the keyboard is up, so the page reaches down to the keyboard.
 *
 * A chrome that embeds the page is told whether its title bar is wanted: on the home grid, and not while a window
 * fills the screen, where the bar's room is the page's.
 */

import m from "mithril";
import { createMenu } from "@imbue/workspace-ui/src/components/menu";
import { reportTitlebarWanted } from "@imbue/workspace-ui/src/embed";
import type { MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { appLaunchesOf, launchRowKindOf } from "../../model/launch";
import { appByName, findWindow, isAppShownStopped } from "../../reducers/desktopState";
import { defaultHighlightIndex, isRowEnabled } from "../../reducers/launcherRows";
import type { LauncherRow } from "../../reducers/launcherRows";
import {
  homeGridApps,
  isChatShown,
  openWindowCount,
  phoneChatAppOf,
  phonePillOf,
  phoneReturnFromChat,
  pinnedChatWindowOf,
  shownWindowOf,
  startSheetRows,
  windowsSheetRows,
} from "../../reducers/phone";
import type { ShownMountPolicy } from "../../pages/livePages";
import type { DesktopStore } from "../../store/DesktopStore";
import { Toasts } from "@imbue/workspace-ui/src/components/toasts";
import { makeNoticeDialog } from "@imbue/workspace-ui/src/components/NoticeDialog";
import type { NoticeDialogAttrs } from "@imbue/workspace-ui/src/components/NoticeDialog";
import { UpdateNoticeBanner } from "../UpdateNoticeBanner";
import { UpdateStalenessBanner } from "../UpdateStalenessBanner";
import { bootNotice, bootSpinner } from "../BootNotice";
import { windowPlaceholder } from "../Window";
import { isAppShareable, MENU_MIN_WIDTH, openShareSettings, phoneWindowMenuRows } from "../WindowMenu";
import { HomeGrid } from "./HomeGrid";
import { PhoneBar } from "./PhoneBar";
import { isSoftKeyboardUp, readViewport } from "./softKeyboard";
import { StartSheet } from "./StartSheet";
import { WindowsSheet } from "./WindowsSheet";

type PhoneMenu =
  { readonly kind: "window"; readonly windowId: string } | { readonly kind: "app"; readonly app: string };

export interface PhoneLayoutAttrs {
  readonly store: DesktopStore;
  /** The element the live pages are appended to, created once and never re-rendered. */
  readonly onPagesHostCreated: (host: HTMLElement) => void;
}

/** Whether a chrome embeds this page (the Imbue Studio app), which is where a share surface exists. */
function isEmbedded(): boolean {
  return window.parent !== window;
}

/** The count a Close all confirms. */
export function closeAllPrompt(count: number): string {
  return count === 1 ? "Close 1 window?" : `Close ${count} windows?`;
}

/** The question before Close all, in the workspace's own dialog; its count follows windows that close meanwhile. */
function closeAllConfirm(
  dialog: m.Component<NoticeDialogAttrs>,
  count: number,
  onConfirm: () => void,
  onDismiss: () => void,
): m.Children {
  return m(dialog, {
    title: "Close all windows",
    body: [closeAllPrompt(count)],
    dismissLabel: "Cancel",
    onDismiss,
    actions: [{ label: "Close all", run: onConfirm }],
  });
}

export function PhoneLayout(): m.Component<PhoneLayoutAttrs> {
  let openMenu: PhoneMenu | null = null;
  let isConfirmingCloseAll = false;
  const closeAllDialog = makeNoticeDialog();
  let windowQuery = "";
  let startQuery = "";
  let startHighlight: number | null = null;
  let root: HTMLElement | null = null;
  let isKeyboardUp = false;
  // What the chrome was last told, so it hears only a change; null before the first word.
  let isTitlebarWantedReported: boolean | null = null;
  const menu = createMenu({
    placement: "below",
    role: "menu",
    minWidth: MENU_MIN_WIDTH,
    get extraClass(): string | undefined {
      return openMenu === null ? undefined : `phone-${openMenu.kind}-menu`;
    },
    onClose: () => {
      openMenu = null;
    },
  });

  function fitToVisualViewport(): void {
    const viewport = window.visualViewport;
    if (root === null || !viewport) return;
    root.style.top = `${viewport.offsetTop}px`;
    root.style.height = `${viewport.height}px`;
    syncKeyboard();
  }

  function syncKeyboard(): void {
    const reading = readViewport();
    const isUp = reading !== null && isSoftKeyboardUp(reading, isKeyboardUp);
    if (isUp === isKeyboardUp) return;
    isKeyboardUp = isUp;
    m.redraw();
  }

  function reportTitlebar(isWanted: boolean): void {
    if (isTitlebarWantedReported === isWanted) return;
    isTitlebarWantedReported = isWanted;
    reportTitlebarWanted(isWanted);
  }

  /** The chrome's bar is wanted wherever no window fills the screen: the home grid, and the page before it lands. */
  function reportTitlebarFor(store: DesktopStore): void {
    reportTitlebar(store.getState().phone.shown?.kind !== "window");
  }

  function openStartSheet(store: DesktopStore): void {
    // The text of a send that did not go through waits in the field, to be sent again.
    startHighlight = null;
    store.openPhoneSheet("start");
  }

  function openMenuAt(next: PhoneMenu, target: HTMLElement): void {
    openMenu = next;
    menu.open(target);
    m.redraw();
  }

  function rowsOfWindowMenu(store: DesktopStore, windowId: string): MenuRow[] | null {
    const state = store.getState();
    const found = findWindow(state, windowId);
    if (found === null) return null;
    const app = appByName(state, found.window.app);
    const rows = phoneWindowMenuRows(app, {
      // A window whose app is gone shows a placeholder, not a page.
      refresh: app === undefined && state.isAppsLoaded ? null : () => store.refreshWindow(windowId),
      share: isAppShareable(app) && isEmbedded() ? () => openShareSettings(app) : null,
      quit: app !== undefined && store.canStopApp(app) ? () => void store.quitApp(app.name) : null,
    });
    return rows.length === 0 ? null : rows;
  }

  /** An app's launch rows, each opening a new window (the focus row of a pinned app shows its window). */
  function rowsOfAppMenu(store: DesktopStore, appName: string): MenuRow[] | null {
    const app = appByName(store.getState(), appName);
    if (app === undefined) return null;
    return appLaunchesOf([app])
      .filter(({ launchPath }) => launchRowKindOf(app, launchPath) !== "text")
      .map(({ launchPath }) => ({
        kind: "action",
        key: `launch-${launchPath.id}`,
        label: launchPath.label,
        onSelect: () => void store.runLaunchRow(app.name, launchPath.id),
      }));
  }

  function startRows(store: DesktopStore): readonly LauncherRow[] {
    return startSheetRows(store.getState(), startQuery).rows;
  }

  function startHighlightIndex(rows: readonly LauncherRow[]): number {
    const moved = startHighlight;
    if (moved !== null && moved >= 0 && moved < rows.length && isRowEnabled(rows[moved])) return moved;
    return defaultHighlightIndex(rows);
  }

  /** Run a start-sheet row: the sheet closes first, whatever the row does, and a row that failed is toasted. A
   *  free-text row's text stays for the sheet's next opening until the shell has taken it; any other row clears
   *  it first. */
  function runStartRow(store: DesktopStore, row: LauncherRow): void {
    store.openPhoneSheet(null);
    startHighlight = null;
    if (row.kind === "text") {
      const text = startQuery;
      void store.sendStartSheetText(row.app.name, row.launchPath.id, row.text).then((isSent) => {
        if (!isSent || startQuery !== text) return;
        startQuery = "";
        m.redraw();
      });
      return;
    }
    startQuery = "";
    switch (row.kind) {
      case "launch":
        void store.runLaunchRow(row.app.name, row.launchPath.id);
        return;
      case "window":
        store.showOnPhone({ kind: "window", windowId: row.window.id });
        return;
    }
  }

  function sheetView(store: DesktopStore): m.Children {
    const state = store.getState();
    switch (state.phone.sheet) {
      case null:
        return null;
      case "windows":
        return m(WindowsSheet, {
          rows: windowsSheetRows(state),
          shownWindowId: shownWindowOf(state)?.id ?? null,
          avatar: state.avatar,
          query: windowQuery,
          onQuery: (query) => {
            windowQuery = query;
          },
          onShow: (windowId) => store.showOnPhone({ kind: "window", windowId }),
          onClose: (windowId) => void store.closeWindow(windowId),
          onMenu: (windowId, target) => openMenuAt({ kind: "window", windowId }, target),
          onCloseAll: () => {
            isConfirmingCloseAll = openWindowCount(state) > 0;
          },
          onOpenSomething: () => openStartSheet(store),
          onDismiss: () => store.openPhoneSheet(null),
        });
      case "start": {
        const menuRows = startSheetRows(state, startQuery);
        return m(StartSheet, {
          menu: menuRows,
          highlightIndex: startHighlightIndex(menuRows.rows),
          query: startQuery,
          onQuery: (query) => {
            startQuery = query;
            startHighlight = null;
          },
          onRun: (row) => runStartRow(store, row),
          onHighlight: (index) => {
            startHighlight = index;
          },
          onRunHighlight: () => {
            const rows = startRows(store);
            const index = startHighlightIndex(rows);
            if (index >= 0) runStartRow(store, rows[index]);
          },
          onDismiss: () => store.openPhoneSheet(null),
        });
      }
    }
  }

  return {
    oncreate(vnode) {
      root = vnode.dom as HTMLElement;
      window.visualViewport?.addEventListener("resize", fitToVisualViewport);
      window.visualViewport?.addEventListener("scroll", fitToVisualViewport);
      fitToVisualViewport();
      reportTitlebarFor(vnode.attrs.store);
    },
    onupdate(vnode) {
      reportTitlebarFor(vnode.attrs.store);
    },
    onremove() {
      // The desktop layout, which this one gives way to, keeps the chrome's bar.
      reportTitlebar(true);
      window.visualViewport?.removeEventListener("resize", fitToVisualViewport);
      window.visualViewport?.removeEventListener("scroll", fitToVisualViewport);
      menu.dispose();
      root = null;
    },
    view(vnode) {
      const { store, onPagesHostCreated } = vnode.attrs;
      const state = store.getState();
      const shownWindow = shownWindowOf(state);
      const shownApp = shownWindow === null ? undefined : appByName(state, shownWindow.app);
      // Nothing shown yet is the page before it lands, not home: drawing the home grid then would flash it before
      // the window the phone lands on.
      const isHome = state.phone.shown?.kind === "home";
      const pinnedChat = pinnedChatWindowOf(state);
      const chatApp = phoneChatAppOf(state);
      const bootFailure = store.getBootFailure();
      const thresholdPx = store.getMetrics().dragThreshold;
      const menuRows =
        openMenu === null
          ? null
          : openMenu.kind === "window"
            ? rowsOfWindowMenu(store, openMenu.windowId)
            : rowsOfAppMenu(store, openMenu.app);
      return m(
        "div",
        {
          "data-phone-layout": "",
          class:
            "app-layout phone-layout fixed inset-x-0 top-0 flex h-svh flex-col overflow-clip bg-surface " +
            "pt-[env(safe-area-inset-top)]",
        },
        [
          m(UpdateStalenessBanner),
          m(UpdateNoticeBanner, { store }),
          m(
            "div",
            {
              "data-phone-page-host": shownWindow?.id ?? "",
              // Clipped, not hidden: a hidden box is a scroll container, which the shown page's scrollIntoView would
              // scroll.
              class: "phone-page-host relative min-h-0 flex-1 overflow-clip",
            },
            [
              m("div", {
                class: "live-pages pointer-events-none absolute inset-0 outline-none [&>*]:pointer-events-auto",
                oncreate: (created: m.VnodeDOM) => onPagesHostCreated(created.dom as HTMLElement),
                onbeforeupdate: () => false,
              }),
              shownWindow !== null && shownApp !== undefined && isAppShownStopped(state, shownApp)
                ? m(
                    "div",
                    { class: "absolute inset-0" },
                    windowPlaceholder(
                      "stopped-app",
                      store.stoppedFailureState(shownApp),
                      store.windowFailureConnection(shownWindow.id),
                    ),
                  )
                : null,
              shownWindow !== null && shownApp === undefined && state.isAppsLoaded
                ? m(
                    "div",
                    { class: "absolute inset-0" },
                    windowPlaceholder(
                      "gone-app",
                      {
                        failure: store.goneAppFailure(shownWindow.app),
                        action: {
                          label: "Close window",
                          onclick: () => void store.closeOrMinimizeWindow(shownWindow.id),
                        },
                      },
                      store.windowFailureConnection(shownWindow.id),
                    ),
                  )
                : null,
              bootFailure !== null
                ? m(
                    "div",
                    { class: "absolute inset-0 flex items-center justify-center bg-surface" },
                    bootNotice(bootFailure, store.failureConnection),
                  )
                : !store.hasBootAnswered()
                  ? m("div", { class: "absolute inset-0 flex items-center justify-center bg-surface" }, bootSpinner())
                  : null,
              isHome
                ? m(HomeGrid, {
                    apps: homeGridApps(state),
                    desktop: state.desktops[0] ?? null,
                    isStopped: (app) => isAppShownStopped(state, app),
                    onTap: (app) => void store.runHomeTile(app.name),
                    onLongPress: (app, target) => openMenuAt({ kind: "app", app: app.name }, target),
                    thresholdPx,
                  })
                : null,
            ],
          ),
          isKeyboardUp
            ? null
            : m(PhoneBar, {
                pill: phonePillOf(state),
                chatName: chatApp?.display_name ?? null,
                isChatShown: isChatShown(state),
                count: openWindowCount(state),
                avatar: state.avatar,
                onHome: () => {
                  // Asked for ahead of the grid, so the grid is not drawn and then pushed down by the bar's arrival.
                  reportTitlebar(true);
                  store.goHome();
                },
                onPill: () => {
                  windowQuery = "";
                  store.openPhoneSheet("windows");
                },
                onPillLongPress: (target) => {
                  if (shownWindow !== null) openMenuAt({ kind: "window", windowId: shownWindow.id }, target);
                },
                onChat: () => {
                  // With no chat window to show, the chat app is launched as its home tile would launch it; a
                  // workspace with no chat app has only the start sheet to offer.
                  if (pinnedChat === null) {
                    if (chatApp === null) openStartSheet(store);
                    else void store.runHomeTile(chatApp.name);
                    return;
                  }
                  const next = isChatShown(state)
                    ? phoneReturnFromChat(state)
                    : ({ kind: "window", windowId: pinnedChat.id } as const);
                  if (next.kind === "home") reportTitlebar(true);
                  store.showOnPhone(next);
                },
                thresholdPx,
              }),
          m(Toasts, {
            toasts: store.toasts.current(),
            placementClass: isKeyboardUp
              ? "absolute bottom-(--desk-toast-gap)"
              : "absolute bottom-[calc(var(--desk-phone-bar-height)+var(--desk-phone-safe-bottom)+var(--desk-toast-gap))]",
            onDismiss: (id) => store.toasts.dismiss(id),
            onHold: (id) => store.toasts.hold(id),
            onReportBug: store.reportBugAction(),
          }),
          sheetView(store),
          menuRows === null ? null : menu.view(menuRows),
          isConfirmingCloseAll && openWindowCount(state) > 0
            ? closeAllConfirm(
                closeAllDialog,
                openWindowCount(state),
                () => {
                  isConfirmingCloseAll = false;
                  void store.closeAllWindows();
                },
                () => {
                  isConfirmingCloseAll = false;
                },
              )
            : null,
        ],
      );
    },
  };
}

/** The pages the phone keeps mounted: the shown window's, and the pinned chat window's (where a phone lands). */
export function phoneMountPolicy(store: DesktopStore): ShownMountPolicy {
  const state = store.getState();
  const pinned = pinnedChatWindowOf(state);
  return { kind: "shown", windowId: shownWindowOf(state)?.id ?? null, alsoKeep: pinned === null ? [] : [pinned.id] };
}

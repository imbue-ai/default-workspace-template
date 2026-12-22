/**
 * The desktop's root: the backdrop with its windows and live pages (or the overview over them), the taskbar,
 * the launcher menu, the floating menus, the wallpaper chooser, the avatar chooser, and the viewing chrome,
 * wired to one ``DesktopStore``. The App owns the transient interface state no record holds (which menu is
 * open, the launcher's query and highlight, the selected shortcut, the chooser and the designs it lists, the
 * desktop whose wallpaper chooser is up, the overview's tiling as the last redraw computed it, and a page's character
 * on its way into the avatar), measures the backdrop for the store, binds the gesture source to the document, and
 * hosts the live-page layer, reconciling it after every redraw. A phone-sized viewport gets the phone layout instead
 * (plan-phone-interface.md), over the same store and the same live-page layer.
 */

import m from "mithril";
import { AVATAR_FLIGHT_MS } from "@imbue/workspace-ui/src/app_contract";
import { partAttrs } from "@imbue/workspace-ui/src/themes/parts";
import { createMenu } from "@imbue/workspace-ui/src/components/menu";
import type { MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { Toasts } from "@imbue/workspace-ui/src/components/toasts";
import { anchorForEvent, anchorForPoint } from "@imbue/workspace-ui/src/menu-position";
import type { MenuAlign, MenuAnchor, MenuPlacement } from "@imbue/workspace-ui/src/menu-position";
import { menuRowsOfContextMenu } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import { elementReferenceRows } from "@imbue/workspace-ui/src/context_menu_rows";
import type { ContextMenuRow } from "@imbue/workspace-ui/src/context_menu_rows";
import { describeElement } from "@imbue/workspace-ui/src/element_reference";
import type { ReferenceScope } from "@imbue/workspace-ui/src/element_reference";
import { fetchWallpapers, wallpaperBackgroundImage } from "../model/api";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { watchWallpaper, type WallpaperWatch } from "../theme/wallpaperWatch";
import { ONLY_DESKTOP_REASON } from "../model/failures";
import { appShortcutsOf, draftRowsOf, launchPathOf } from "../model/launch";
import { SHELL_APP_NAME } from "../model/UpdateNotice";
import {
  SYSTEM_MONITOR_APP_NAME,
  SYSTEM_MONITOR_PAGES,
  currentResourceGauge,
  isResourceGaugeStale,
  saveSettings as saveResourceGaugeSettings,
  startCardRefresh,
  stopCardRefresh,
  systemMonitorPathOf,
  type GaugeResource,
} from "../model/resourceGauge";
import type {
  AppRecord,
  AppTheming,
  AvatarDesign,
  Desktop,
  DesktopShortcut,
  Placement,
  ShortcutMode,
  Wallpaper,
  WallpaperListing,
} from "../model/records";
import { shortcutKey } from "../model/records";
import { WORKSPACE_AGENT_KEY } from "../model/Bubbles";
import { needsYou, workingOn } from "../model/ChatsActivity";
import { leftBehindDesktops, ownerEntryOf } from "../model/Ownership";
import { firstRunProvidersUrl } from "../model/firstRunCover";
import { getOwnIdentity, getOwnParticipant } from "../model/Presence";
import { isPreviewShell } from "../model/PreviewShell";
import { getRoster, rosterEntry } from "../model/Roster";
import type { PixelPoint, PixelRect } from "../geometry/frames";
import { isPlacementShown, mostRecentlyFocusedWindowOfApp, placementOf } from "../geometry/stack";
import {
  activeDesktop,
  activeFocusedWindowId,
  activePlacements,
  appByName,
  avatarPinnedEntryOf,
  avatarPinnedWindow,
  barEntries,
  desktopById,
  draftTargetOf,
  effectiveWindowTitle,
  entryLook,
  floatingEntries,
  openableApps,
  isEntryFloating,
  pinnedWindowOf,
  windowSettingsOf,
} from "../reducers/desktopState";
import type { TaskbarEntry } from "../reducers/desktopState";
import {
  defaultHighlightIndex,
  isRowEnabled,
  launchRowKey,
  launcherRowsOf,
  moveHighlight,
  secondaryTextRow,
} from "../reducers/launcherRows";
import type { LauncherMenuRows, LauncherRow } from "../reducers/launcherRows";
import { findShortcut } from "../reducers/shortcuts";
import { PINNED_ENTRY_ATTRIBUTE, SHORTCUT_ATTRIBUTE, bindingForTarget } from "../gestures/pointerGestures";
import type { GestureBinding, GestureListener, GestureSource } from "../gestures/pointerGestures";
import { LivePagesLayer, WINDOW_ID_ATTRIBUTE } from "../pages/livePages";
import type { PageBox } from "@imbue/workspace-ui/src/app_contract";
import type { PageTourTarget } from "../model/tourCards";
import { firstRunCoverView } from "./FirstRunCover";
import type { MountPolicy } from "../pages/livePages";
import type { DesktopStore, DraftPurpose } from "../store/DesktopStore";
import { locateChromeAnchor } from "../store/embedderBridge";
import { isSameBox } from "../model/tourPlacement";
import type { TourController } from "../model/tour";
import { CHECKLIST_VISIT_LINES, visitBlocker } from "../model/avatarVisit";
import { avatarVisitRect, doesAvatarVisitFit } from "../geometry/avatarVisitSpot";
import type { AvatarVisit, VisitConditions, VisitFrame, WindowArrival } from "../model/avatarVisit";
import { AVATAR_DESIGN_PROMPT, AvatarChooserDialog, designOwnDisabledReason } from "./AvatarChooserDialog";
import { Backdrop, SHORTCUT_GRID_ATTRIBUTE } from "./Backdrop";
import { bootNotice, bootSpinner } from "./BootNotice";
import type { BackdropLetterbox } from "./Backdrop";
import { THEME_DESIGN_PROMPT, ThemeChooserDialog } from "./ThemeChooserDialog";
import { KeyboardShortcutsDialog } from "./KeyboardShortcutsDialog";
import { ResourceGaugeDialog } from "./ResourceGaugeDialog";
import { resourceCardRows } from "./tray/ResourceCard";
import { LauncherMenu } from "./LauncherMenu";
import { GRID_SHARE, gridFor, overviewPresentationOf } from "./Overview";
import type { OverviewAttrs, OverviewGrid, OverviewTile } from "./Overview";
import { ReplacedDesktopNotice } from "./ReplacedDesktopNotice";
import { applyDropStyle, applyLiftStyle } from "./ShortcutIcon";
import { applyRectStyle } from "./pixelStyle";
import { SNAP_PREVIEW_ATTRIBUTE, applySnapPreviewStyle } from "./SnapPreview";
import { PhoneLayout, phoneMountPolicy } from "./phone/PhoneLayout";
import { SoloView } from "./SoloView";
import { Taskbar } from "./Taskbar";
import { TourCard, TourRing, isMotionWelcome } from "./TourCard";
import type { ChromeTargets, PageTargets } from "./TourCard";
import type { WindowControl } from "./TitleBar";
import { UpdateNoticeBanner } from "./UpdateNoticeBanner";
import { UpdateStalenessBanner } from "./UpdateStalenessBanner";
import {
  ADD_WALLPAPER_PROMPT,
  GENERATE_WALLPAPER_PROMPT,
  WALLPAPER_NOT_ATTACHED_NOTICE,
  WallpaperChooserDialog,
  isSameWallpaper,
} from "./WallpaperChooserDialog";
import {
  isAppShareable,
  MENU_MIN_WIDTH,
  openShareSettings,
  enableThemingPrompt,
  taskbarEntryMenuRows,
  windowMenuRows,
  type WindowThemeActions,
} from "./WindowMenu";
import { windowSizeRow } from "./WindowSizeRow";
import type { WindowSizeActions } from "./WindowSizeRow";
import { agentCardRows } from "./tray/AgentCard";
import { BubbleLayer } from "./tray/BubbleLayer";
import { AvatarFlight } from "./AvatarFlight";
import { FLOATING_CHARACTER_SELECTOR } from "./FloatingEntries";
import type { FloatingAvatarVisit } from "./FloatingEntries";
import { IMBUE_CHARACTER_DESIGN_ID } from "@imbue/workspace-ui/src/character/ImbueCharacter";
import { personCardRows } from "./tray/PersonCard";
import { CARD_WIDTH_PX } from "./tray/TrayCard";
import type { OpenCard } from "./tray/TrayCard";
import type { ViewingChipAttrs } from "./tray/ViewingChip";

/** A thing of the shell's own chrome that has rows of its own, which lead the menu a right-click or a long press
 *  on it opens. */
type MenuSubject =
  | { readonly kind: "entry"; readonly windowId: string }
  | { readonly kind: "shortcut"; readonly shortcut: DesktopShortcut }
  | { readonly kind: "app-shortcut"; readonly app: string; readonly launch: string }
  /** The bare backdrop's menu (the multiplayer spec, section 8.2). */
  | { readonly kind: "backdrop" }
  /** A desktop thumbnail's menu in the overview. */
  | { readonly kind: "overview-desktop"; readonly desktopId: string }
  | { readonly kind: "tray-agent" }
  /** The tray's resource gauge, whose settings are the owner's alone. */
  | { readonly kind: "resource-gauge" };

/** Which menu is open and what it was opened for. Where it sits, and everything about taking it
 *  down, belongs to the menu component itself. A subject's menu reads the subject's own rows afresh on every
 *  render, and follows them with ``trailingRows``. */
type OpenMenu =
  | { readonly kind: "window"; readonly windowId: string }
  | { readonly kind: "size"; readonly windowId: string }
  | (MenuSubject & { readonly trailingRows: readonly ContextMenuRow[] })
  | { readonly kind: "element"; readonly rows: readonly ContextMenuRow[] }
  /** A tray entry's card, opened by resting the pointer on the entry (the multiplayer spec, sections 6.3 and 6.4). */
  | { readonly kind: "tray-card"; readonly card: OpenCard };

/** The scope of a reference to the shell's own chrome: this client and desktop, and the window whose chrome
 *  holds the target, when one does. */
function shellReferenceScope(store: DesktopStore, target: Element): ReferenceScope {
  const state = store.getState();
  return {
    app: SHELL_APP_NAME,
    windowId: target.closest(`[${WINDOW_ID_ATTRIBUTE}]`)?.getAttribute(WINDOW_ID_ATTRIBUTE) ?? null,
    desktopId: state.activeDesktopId,
    clientId: state.clientId,
  };
}

/** The reference rows a right-click menu of the shell's own ends with (element-reference-menu plan section
 *  4.4): none for a menu opened without a right-click (a long press with nothing under it). */
function referenceRowsFor(store: DesktopStore, target: Element | null, x: number, y: number): ContextMenuRow[] {
  if (target === null) return [];
  const click = { clientX: x, clientY: y, pageX: x + window.scrollX, pageY: y + window.scrollY };
  const reference = describeElement(target, click, shellReferenceScope(store, target));
  return elementReferenceRows(reference, (text) => void store.draftText(text), true);
}

/** ``rows`` followed by ``trailingRows`` after a divider, or ``rows`` alone when there are none. */
function withTrailingRows(
  rows: ContextMenuRow[] | null,
  trailingRows: readonly ContextMenuRow[],
): ContextMenuRow[] | null {
  if (rows === null || trailingRows.length === 0) return rows;
  return [...rows, { kind: "divider" }, ...trailingRows];
}

/** What a shortcut does in each mode, as its menu's "Default" submenu lists them. */
const SHORTCUT_MODE_LABELS: Record<ShortcutMode, string> = {
  focus: "Open last used",
  new: "Open new",
};
const SHORTCUT_MODES: readonly ShortcutMode[] = ["focus", "new"];

/** Set on the desktop's root while a window is being dragged by its title bar, for as long as the
 *  pointer should hold the closed hand (style.css). Written straight onto the element: the drag
 *  paints without redrawing, and mithril leaves an attribute no vnode carries alone. */
const WINDOW_DRAGGING_ATTRIBUTE = "data-window-dragging";
/** Set on the layout root while a shortcut is in the hand, so the closed hand holds for the whole gesture. */
const SHORTCUT_DRAGGING_ATTRIBUTE = "data-shortcut-dragging";

/** Set on the desktop's root for the length of a press, which is longer than the drag it may
 *  become, so a window the pointer carries is held by it rather than trailing it (style.css). The
 *  snap a release commits is written after the press has ended, and travels the last step. */
const WINDOW_MOTION_ATTRIBUTE = "data-window-motion";

/** Marks the backdrop, the area above the taskbar whose pixels the desktop's frames are fractions of. */
export const BACKDROP_AREA_ATTRIBUTE = "data-backdrop-area";
/** On the desktop layout's root while a fullscreen window is on the active desktop's screen. */
export const FULLSCREEN_WINDOW_ATTRIBUTE = "data-fullscreen-window";

/** The overview's tiles as computed for one redraw: the pages are laid over them at the grid's scale. */
interface OverviewTiling {
  readonly tiles: readonly OverviewTile[];
  readonly grid: OverviewGrid;
}

interface AvatarChooserState {
  /** The designs the chooser lists; null until the catalog answers. */
  readonly designs: readonly AvatarDesign[] | null;
  readonly loadError: ShownFailure | null;
}

/** What failed when the avatar chooser could not read its designs, which it says in place of them. */
const DESIGNS_NOT_LOADED = "Avatar designs couldn't be loaded";
/** What failed when the wallpaper chooser could not read the wallpapers, which it says in place of them. */
const WALLPAPERS_NOT_LOADED = "The wallpapers couldn't be loaded";

export interface AppAttrs {
  readonly store: DesktopStore;
  readonly gestures: GestureSource;
  /** The show-around tour: what it shows, and the row that runs it. */
  readonly tour: TourController;
  /** The avatar's visit to a window that comes on screen by itself. */
  readonly visit: AvatarVisit;
  /** Told whether any page the shell frames says an agent is working in it (``shell:agent-working``). */
  readonly notePagesAgentWorking: (isWorking: boolean) => void;
  /** The shell document's host and protocol, which every page URL derives from. */
  readonly host: string;
  readonly protocol: string;
}

/** What a drawing shows of the avatar's visit: the avatar and its bubble, and the window coming on screen. */
interface VisitDrawing {
  readonly avatar: FloatingAvatarVisit | null;
  readonly window: { readonly windowId: string; readonly arrival: WindowArrival } | null;
}

const NO_VISIT_DRAWING: VisitDrawing = { avatar: null, window: null };

/** Whether the browser runs on an Apple platform. */
function isApplePlatform(): boolean {
  return /Mac|iPhone|iPad|iPod/.test(navigator.platform) || /Mac OS/.test(navigator.userAgent);
}

export function App(): m.Component<AppAttrs> {
  let openMenu: OpenMenu | null = null;
  /** The desktop whose wallpaper chooser is up. */
  let wallpaperDialogDesktopId: string | null = null;
  /** The wallpaper just picked in the chooser, shown on that desktop for this viewer until the shell has it. */
  let wallpaperPreview: { readonly desktopId: string; readonly wallpaper: Wallpaper | null } | null = null;
  /** The desktop whose theme chooser is up. */
  let themeDialogDesktopId: string | null = null;
  /** Whether the keyboard shortcuts dialog is up. */
  let isKeyboardShortcutsDialogOpen = false;
  /** Whether the resource gauge's settings dialog is up. */
  let isResourceGaugeDialogOpen = false;
  /** The overview's tiling as the last redraw computed it, which the pages follow; null while it is closed. */
  let overviewTiling: OverviewTiling | null = null;
  let avatarChooser: AvatarChooserState | null = null;
  /** Whether any page holds the avatar out of sight (``shell:avatar-hold``). */
  let isAvatarHeldByPages = false;
  /** A page's character on its way into the floating avatar (``shell:avatar-flight``): where it set off from and
   *  where the avatar is, in viewport pixels; null while none is. */
  let avatarFlight: { readonly from: PixelRect; readonly to: PixelRect } | null = null;
  let avatarFlightTimer: ReturnType<typeof setTimeout> | null = null;
  /** How many flights have landed as the avatar, which it answers with a landing. */
  let avatarLandingCount = 0;
  /** The wallpapers on offer as last read; null until a read answers. */
  let wallpapers: WallpaperListing[] | null = null;
  /** Why the last read of the wallpapers failed, which the chooser says in place of them; null otherwise. */
  let wallpapersLoadError: ShownFailure | null = null;
  /** The reads of the wallpapers asked so far: only the latest one's answer is taken. */
  let wallpaperReads = 0;
  let launcherQuery = "";
  // The row the arrows or a hover moved the highlight to; null follows the default rule for the rows shown.
  let launcherHighlight: number | null = null;
  // How far the launcher field stands above its one row, in px; the menu sits above it.
  let launcherFieldRise = 0;
  let selectedShortcutKey: string | null = null;
  let pages: LivePagesLayer | null = null;
  /** The last ``shell:tour-target`` a page sent: its window, the control of its a tour card points at, and where the
   *  page said that control is, in its own viewport (a null box when it shows none). Null before any page has said. */
  let pageTourTarget: {
    readonly windowId: string;
    readonly target: PageTourTarget;
    readonly box: PageBox | null;
  } | null = null;
  // The window the last redraw painted as dragged, for one more paint once the gesture is gone.
  let draggedWindowId: string | null = null;
  let backdropArea: HTMLElement | null = null;
  /** The reading of the wallpaper the backdrop area paints, and the area's own wallpaper as last checked. */
  let wallpaperWatch: WallpaperWatch | null = null;
  let checkedWallpaper = "";
  let resizeObserver: ResizeObserver | null = null;
  /** How many of a travelling window's properties are still in transition, by window id. A count
   *  rather than a flag: a move runs one transition per property it changes, each ending on its own. */
  const travellingWindows = new Map<string, number>();
  let travelFrame: number | null = null;
  let detachGestures: (() => void) | null = null;
  /** The root the gesture source is bound to: the layout's root changes when the phone layout comes or goes. */
  let gestureRoot: HTMLElement | null = null;
  let uninstallContextMenu: (() => void) | null = null;
  let store: DesktopStore | null = null;
  let tour: TourController | null = null;
  let visit: AvatarVisit | null = null;
  /** The visit as the last drawing showed it, which the pages follow. */
  let drawnVisit: VisitFrame | null = null;

  // The one menu the desktop ever has open. Which menu it is and what it was opened for is
  // ``openMenu``; opening, placing, dismissing and closing are the component's, and its
  // ``onClose`` is what keeps the two from drifting apart.
  const menu = createMenu({
    // A tray card hangs above the tray it opens from; every other menu hangs below its press.
    get placement(): MenuPlacement {
      return openMenu?.kind === "tray-card" ? "above" : "below";
    },
    role: "menu",
    // A tray card is a card's width whatever it holds.
    get width(): number | undefined {
      return openMenu?.kind === "tray-card" ? CARD_WIDTH_PX : undefined;
    },
    // A menu of verbs never goes under a card's worth of width. The size menu is not one: its
    // content is a grid of tiles, and a floor wider than the grid would only pad it on one side.
    get minWidth(): number | undefined {
      return openMenu?.kind === "size" ? undefined : MENU_MIN_WIDTH;
    },
    // The size menu hangs off an icon a fraction of its own width, so lining their left edges up
    // would point it at the button's corner; centred, it reads as belonging to the whole button.
    // A tray card lines its right edge up with its entry's, the tray being at the screen's right.
    // Every other menu is opened from a row or a press, which has a left edge worth aligning to.
    get align(): MenuAlign | undefined {
      if (openMenu?.kind === "size") return "center";
      return openMenu?.kind === "tray-card" ? "end" : undefined;
    },
    // The marker class each menu is known by. Read off the open menu on every render, so one
    // component can wear every kind's name.
    get extraClass(): string | undefined {
      return openMenu === null ? undefined : `${openMenu.kind}-menu`;
    },
    onClose: () => {
      openMenu = null;
      stopCardRefresh();
    },
  });

  /** Spread onto a tray entry: resting on it opens its card. A person's card reads what they are looking at as it
   *  opens (the multiplayer spec, section 6.3); the resource card shows exact figures, which the tray's pushes are
   *  too coarse for, so it fetches while open. */
  function trayCardTrigger(card: OpenCard): m.Attributes {
    return menu.hoverTriggerAttrs(() => {
      openMenu = { kind: "tray-card", card };
      if (card.kind === "person" && store !== null) void store.refreshClients();
      if (card.kind === "resources") startCardRefresh(() => m.redraw());
      else stopCardRefresh();
    });
  }

  /** Put the tray's card away, when one is up: a press on its entry acts on the entry instead. */
  function closeTrayCard(): void {
    if (openMenu?.kind === "tray-card") menu.close();
  }

  /** Whether what is open shields the windows' pages. A menu that lays a sheet does: the press
   *  that dismisses it must not also land on the page under it. The size menu lays none, by
   *  design, so a shield over the pages would swallow the press that its own dismissal needs. */
  function isShieldingOverlayOpen(): boolean {
    // The size menu and a tray card are opened by the pointer resting on their trigger and lay no sheet.
    return (
      (openMenu !== null && openMenu.kind !== "size" && openMenu.kind !== "tray-card") ||
      store?.isLauncherOpen() === true
    );
  }

  /** Show ``next``'s menu against ``anchor``. A shortcut's menu selects the shortcut on the way:
   *  the selection box is the only thing that says which icon the verbs are about, and a right
   *  click (or a long press) reaches the menu without ever passing through a click that selects. */
  function openMenuAt(next: OpenMenu, anchor: MenuAnchor): void {
    if (next.kind === "shortcut") {
      selectedShortcutKey = shortcutKey(next.shortcut.target.app, next.shortcut.target.launch);
    }
    openMenu = next;
    menu.open(anchor);
  }

  /** Bind the gesture source to the layout's root, again whenever the root is a new element. */
  function bindGestures(current: DesktopStore, root: HTMLElement, gestures: GestureSource): void {
    if (root === gestureRoot) return;
    detachGestures?.();
    gestureRoot = root;
    detachGestures = gestures.attach(root, gestureListener(current, root));
  }

  function closeLauncher(): void {
    store?.closeLauncher();
  }

  const onDocumentKeyDown = (event: KeyboardEvent): void => {
    if (event.key !== "Escape") return;
    // A window drag in progress is cancelled first of all: the window returns to where the drag began, and a
    // tear-out drops the desktop window the chrome was dragging.
    const movingWindowId = store?.movingWindowId() ?? null;
    if (store !== null && movingWindowId !== null) {
      store.cancelGesture();
      paintWindow(store, movingWindowId);
      m.redraw();
      return;
    }
    // One layer per Escape: a dialog (the wallpaper chooser, the avatar chooser) takes it through the
    // Modal's own listener, an open menu through the menu's own, and the layer under it stays.
    if (document.querySelector('.modal-overlay, [data-menu-part="menu"]') !== null) return;
    if (store?.isOverviewOpen() === true) {
      // A rename in progress takes its own Escape (the input stops the key); the overview takes the next.
      closeOverview();
      m.redraw();
    } else if (store?.isLauncherOpen() === true) {
      closeLauncher();
      m.redraw();
    } else if (selectedShortcutKey !== null) {
      selectedShortcutKey = null;
      m.redraw();
    }
  };

  const onDocumentPointerDown = (event: Event): void => {
    if (store?.isLauncherOpen() !== true) return;
    const target = event.target;
    if (
      target instanceof Element &&
      target.closest("[data-launcher-overlay], [data-launcher-field], .modal-overlay") !== null
    )
      return;
    closeLauncher();
    m.redraw();
  };

  /** The chrome of one window as the backdrop holds it now, else null (its window is closed, or its desktop
   *  is no longer the one on screen). */
  function windowElement(windowId: string): HTMLElement | null {
    return backdropArea?.querySelector<HTMLElement>(`[${WINDOW_ID_ATTRIBUTE}="${CSS.escape(windowId)}"]`) ?? null;
  }

  /** Paint a window as the store now has it, straight onto the DOM: its rectangle onto its element, its
   *  page over the content box that just moved, and the snap preview shown or hidden. Per pointer move
   *  of a drag or resize, with no redraw (one per move would re-render the whole desktop and reposition
   *  every page), and once more when the gesture ends or is cancelled: a redraw diffs against the last
   *  render rather than the DOM and writes nothing it finds equal, so the DOM must already be at what
   *  the render answers, which the store's ``windowRect`` and ``snapPreviewRect`` are at every point. */
  function paintWindow(current: DesktopStore, windowId: string): void {
    const area = backdropArea;
    if (area === null) return;
    const element = windowElement(windowId);
    if (element !== null) applyRectStyle(element, current.windowRect(windowId));
    // A window pulled past the viewport is drawn by the chrome under the cursor: hidden here, chrome and page,
    // until the drag comes back inside or ends.
    const isTornOut = current.isTearingOut(windowId);
    if (element !== null) element.style.visibility = isTornOut ? "hidden" : "";
    pages?.setTornOutWindow(isTornOut ? windowId : null);
    pages?.placePage(windowId);
    const preview = area.querySelector<HTMLElement>(`[${SNAP_PREVIEW_ATTRIBUTE}]`);
    if (preview !== null) applySnapPreviewStyle(preview, current.snapPreviewRect());
  }

  /** Feed ``element``'s size to the store as the backdrop's, now and whenever it changes: the backdrop area of a
   *  desktop, or the pages host of a solo shell or a phone, whose one page is laid over it on every redraw. */
  function observeBackdropSize(current: DesktopStore, element: HTMLElement): void {
    const measure = (): void => {
      const box = element.getBoundingClientRect();
      current.setBackdropSize({ width: box.width, height: box.height });
    };
    resizeObserver?.disconnect();
    resizeObserver = new ResizeObserver(measure);
    resizeObserver.observe(element);
    measure();
  }

  /** Build the live-pages layer over ``host`` once the render that made the host is over (the window chrome is
   *  in the DOM), and place the pages now: when every load had already landed no further redraw follows. */
  function startPagesLayer(current: DesktopStore, host: HTMLElement, attrs: AppAttrs): void {
    pages = new LivePagesLayer(host, current, {
      host: attrs.host,
      protocol: attrs.protocol,
      showCoachCard: (text, place) => {
        // Only the desktop layout draws the tour's box. A card taken anywhere else would ring the chrome's control
        // with no words beside it and no button to take the ring down.
        if (current.isPhoneLayout() || current.getSoloWindowId() !== null) return;
        attrs.tour.showCoachCard(text, place);
      },
      notePagesAgentWorking: attrs.notePagesAgentWorking,
      notePagesAvatarHeld: (isHeld) => {
        isAvatarHeldByPages = isHeld;
        m.redraw();
      },
      flyAvatar: flyAvatarFrom,
      notePagesFirstConversationPending: (isPending, isSaidByPage, isTourAsked) =>
        attrs.tour.noteFirstConversationPending(isPending, isSaidByPage, isTourAsked),
      startTour: () => {
        // As for a coach card: only the desktop layout draws the tour.
        if (current.isPhoneLayout() || current.getSoloWindowId() !== null) return;
        attrs.tour.start("checklist");
      },
      windowArrivalOf: (windowId) => (drawnVisit?.windowId === windowId ? drawnVisit.window : null),
      noteTourTarget: (windowId, target, box) => {
        const known = pageTourTarget;
        if (known !== null && known.windowId === windowId && known.target === target && isSameBox(known.box, box)) {
          return;
        }
        pageTourTarget = { windowId, target, box };
        m.redraw();
      },
    });
    // Before the first reconcile: under the desktop's policy a phone's first pass would create a page for every
    // window its layout shows, only for the next pass to destroy them.
    pages.setMountPolicy(mountPolicyOf(current));
    pages.start();
    pages.reconcile();
  }

  /**
   * Fly the character a page draws in ``from`` (viewport pixels) into the floating avatar, when it is drawn as the
   * agent's character and ``from`` is on screen: drawn at once where the page drew it, so the page can stop drawing
   * its own, and landed as the avatar ``AVATAR_FLIGHT_MS`` later. Whether it took the flight: one at a time.
   */
  function flyAvatarFrom(from: PageBox): boolean {
    if (avatarFlight !== null) return false;
    // The flight lands where the avatar floats at home, which a visit draws elsewhere or mid-spin.
    if (visit?.isActive() === true) {
      visit.interrupt();
      m.redraw.sync();
    }
    const target = document.querySelector(FLOATING_CHARACTER_SELECTOR)?.getBoundingClientRect();
    if (target === undefined || target.width <= 0 || target.height <= 0) return false;
    const isOnScreen =
      from.left + from.width > 0 &&
      from.top + from.height > 0 &&
      from.left < window.innerWidth &&
      from.top < window.innerHeight;
    if (!isOnScreen) return false;
    avatarFlight = {
      from: { x: from.left, y: from.top, width: from.width, height: from.height },
      to: { x: target.left, y: target.top, width: target.width, height: target.height },
    };
    m.redraw.sync();
    avatarFlightTimer = setTimeout(() => {
      avatarFlightTimer = null;
      avatarFlight = null;
      avatarLandingCount += 1;
      m.redraw();
    }, AVATAR_FLIGHT_MS);
    return true;
  }

  /** What could be in the way of the visit to ``windowId`` as the desktop is drawn now. */
  function visitConditionsOf(
    current: DesktopStore,
    currentTour: TourController,
    windowId: string,
    entries: readonly TaskbarEntry[],
    placements: readonly Placement[],
  ): VisitConditions {
    const isWindowShown =
      !current.isOverviewOpen() &&
      current.viewedDesktop() === null &&
      placements.some((placement) => placement.window_id === windowId && isPlacementShown(placement));
    const avatarRect = avatarVisitRect(current.windowRect(windowId), current.getMetrics().floatingEntrySize);
    return {
      isWindowShown,
      isMotionWelcome: isMotionWelcome(),
      isDocumentVisible: document.visibilityState === "visible",
      isAvatarFloatingCharacter:
        entries.some((entry) => entry.look?.style === "avatar") &&
        current.getState().avatar.design === IMBUE_CHARACTER_DESIGN_ID,
      isAvatarHeld: isAvatarHeldByPages,
      isAvatarFlying: avatarFlight !== null,
      isTourShowing: currentTour.getState().phase !== "idle",
      isGestureUnderWay: current.getGesture() !== null,
      doesVisitFit: doesAvatarVisitFit(avatarRect, current.getBackdropSize()),
    };
  }

  /** Move the avatar's visit on as the desktop is drawn (``AvatarVisit.check``), and say what this drawing shows of
   *  it, which the pages follow once it is drawn. */
  function drawVisit(
    current: DesktopStore,
    currentVisit: AvatarVisit,
    currentTour: TourController,
    entries: readonly TaskbarEntry[],
    placements: readonly Placement[],
  ): VisitDrawing {
    const before = currentVisit.frame();
    if (before !== null) {
      currentVisit.check(visitBlocker(visitConditionsOf(current, currentTour, before.windowId, entries, placements)));
    }
    const frame = currentVisit.frame();
    drawnVisit = frame;
    if (frame === null) return NO_VISIT_DRAWING;
    const avatarRect = frame.isAvatarAway
      ? avatarVisitRect(current.windowRect(frame.windowId), current.getMetrics().floatingEntrySize)
      : null;
    return {
      avatar:
        avatarRect === null && frame.spin === null
          ? null
          : { rect: avatarRect, spin: frame.spin, lines: CHECKLIST_VISIT_LINES, line: frame.line },
      window: frame.window === null ? null : { windowId: frame.windowId, arrival: frame.window },
    };
  }

  /** Which pages the layout mounts: the phone's shown page and the pages it keeps, else every page. */
  function mountPolicyOf(current: DesktopStore): MountPolicy {
    return current.isPhoneLayout() ? phoneMountPolicy(current) : { kind: "all" };
  }

  /** The window a transition belongs to, else null: the chrome's root is the only element whose
   *  travel moves the window, so a transition on something laid out inside it (a control taking
   *  its hover colour) must not drive the page. */
  function travellingWindowId(event: Event): string | null {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return null;
    return target.getAttribute(WINDOW_ID_ATTRIBUTE);
  }

  /** Lay each travelling window's page over the content box as it stands this frame.
   *
   *  A page is positioned by measuring the chrome it sits in rather than by being handed a
   *  rectangle, so it cannot carry the same transition: it would have nothing to transition
   *  towards, and would sit at the old rectangle until something measured the chrome again.
   *  Re-measuring per frame is the placement a drag already does, driven by the transition
   *  instead of by the pointer. */
  function followTravellingWindows(): void {
    let hasTravelEnded = false;
    for (const windowId of [...travellingWindows.keys()]) {
      // A window that leaves the desktop mid-travel (closed, or its desktop swapped for another) has its
      // transitions cancelled on a chrome already out of the document, where the event never reaches the
      // backdrop that listens for it: the frame that cannot find the chrome is what ends its travel.
      if (windowElement(windowId) === null) {
        travellingWindows.delete(windowId);
        hasTravelEnded = true;
      } else {
        pages?.placePage(windowId);
      }
    }
    if (hasTravelEnded && travellingWindows.size === 0) pages?.reconcile();
    travelFrame = travellingWindows.size > 0 ? requestAnimationFrame(followTravellingWindows) : null;
  }

  function onWindowTravelStart(event: Event): void {
    const windowId = travellingWindowId(event);
    if (windowId === null) return;
    travellingWindows.set(windowId, (travellingWindows.get(windowId) ?? 0) + 1);
    if (travelFrame === null) travelFrame = requestAnimationFrame(followTravellingWindows);
  }

  function onWindowTravelEnd(event: Event): void {
    const windowId = travellingWindowId(event);
    if (windowId === null) return;
    const stillRunning = (travellingWindows.get(windowId) ?? 1) - 1;
    if (stillRunning > 0) {
      travellingWindows.set(windowId, stillRunning);
      return;
    }
    travellingWindows.delete(windowId);
    // Where the chrome landed, not the last value a frame happened to catch on the way.
    pages?.placePage(windowId);
    // A window that travelled over another's page covers it only once it has landed.
    if (travellingWindows.size === 0) pages?.reconcile();
  }

  /** Paint a floating entry as the store now has it, straight onto its box: the per-move step of its drag, and
   *  once more when the drag ends or is cancelled, for the same reason ``paintWindow`` exists. */
  function paintFloatingEntry(current: DesktopStore, app: string): void {
    const element = backdropArea?.querySelector<HTMLElement>(
      `[${PINNED_ENTRY_ATTRIBUTE}="${CSS.escape(app)}"][data-entry-mode="floating"]`,
    );
    if (element !== undefined && element !== null) applyRectStyle(element, current.floatingEntryRectOf(app));
  }

  /** Paint a lifted shortcut's travel straight onto its icon: the per-move step of its drag, and once more
   *  when the drag ends or is cancelled, for the same reason ``paintWindow`` exists. With the drag over it
   *  settles the icon into the cell it landed in instead. */
  function paintShortcut(current: DesktopStore, app: string, launch: string): void {
    const key = shortcutKey(app, launch);
    const element = backdropArea?.querySelector<HTMLElement>(`[${SHORTCUT_ATTRIBUTE}="${CSS.escape(key)}"]`);
    if (element === undefined || element === null) return;
    const gesture = current.getGesture();
    if (gesture !== null && gesture.kind === "shortcut") {
      applyLiftStyle(element, gesture.lift);
      return;
    }
    const rect = current.shortcutRect(app, launch);
    if (rect !== null) applyDropStyle(element, rect);
  }

  /** The gesture source measures points against ``root`` (the whole layout, so the taskbar's long presses
   *  count too); the store wants the backdrop's pixels, which differ by whatever sits above the backdrop. */
  function gestureListener(current: DesktopStore, root: HTMLElement): GestureListener {
    const backdropOrigin = (): DOMRect => (backdropArea ?? root).getBoundingClientRect();
    const toBackdrop = (point: PixelPoint): PixelPoint => {
      const rootBox = root.getBoundingClientRect();
      const origin = backdropOrigin();
      return { x: point.x - (origin.left - rootBox.left), y: point.y - (origin.top - rootBox.top) };
    };
    const grabOffsetInside = (element: HTMLElement, press: PixelPoint): PixelPoint => {
      const box = element.getBoundingClientRect();
      const origin = backdropOrigin();
      return { x: press.x - (box.left - origin.left), y: press.y - (box.top - origin.top) };
    };
    return {
      thresholdPx: () => current.getMetrics().dragThreshold,
      isDraggable: (binding) => binding.kind !== "taskbar-entry",
      // Inert for the whole press: the pixels before the threshold are spent beside the handle, often
      // over a neighbouring page, and a move the root cannot see is a move the threshold never counts.
      onPressStart: (binding) => {
        visit?.interrupt();
        const pressedWindowId =
          binding.kind === "window-move" || binding.kind === "window-resize" ? binding.windowId : null;
        // What the browser would have done with a press whose default the gesture source did not prevent.
        pages?.takeFocusFromOtherPages(pressedWindowId);
        pages?.setGestureActive(true);
        root.setAttribute(WINDOW_MOTION_ATTRIBUTE, "off");
      },
      onPressEnd: () => {
        pages?.setGestureActive(false);
        root.removeAttribute(WINDOW_MOTION_ATTRIBUTE);
      },
      onBegin: (binding, rootPoint, rootPress) => {
        const point = toBackdrop(rootPoint);
        switch (binding.kind) {
          case "window-move":
            root.setAttribute(WINDOW_DRAGGING_ATTRIBUTE, "");
            current.beginWindowMove(binding.windowId, point);
            return;
          case "window-resize":
            current.beginWindowResize(binding.windowId, binding.edge);
            return;
          case "shortcut":
            root.setAttribute(SHORTCUT_DRAGGING_ATTRIBUTE, "");
            current.beginShortcutDrag(binding.app, binding.launch, point);
            return;
          case "floating-entry":
            current.beginFloatingEntryDrag(
              binding.app,
              point,
              grabOffsetInside(binding.element, toBackdrop(rootPress)),
            );
            return;
          case "taskbar-entry":
            return;
        }
      },
      onMove: (binding, rootPoint, delta) => {
        const point = toBackdrop(rootPoint);
        switch (binding.kind) {
          case "window-move":
            current.updateWindowMove(point);
            paintWindow(current, binding.windowId);
            return;
          case "window-resize":
            current.updateWindowResize(delta);
            paintWindow(current, binding.windowId);
            return;
          case "shortcut":
            current.updateShortcutDrag(point, delta);
            paintShortcut(current, binding.app, binding.launch);
            return;
          case "floating-entry":
            current.updateFloatingEntryDrag(point);
            paintFloatingEntry(current, binding.app);
            return;
          case "taskbar-entry":
            return;
        }
      },
      onEnd: (binding, rootPoint, delta) => {
        const point = toBackdrop(rootPoint);
        switch (binding.kind) {
          case "window-move":
            root.removeAttribute(WINDOW_DRAGGING_ATTRIBUTE);
            current.endWindowMove(point);
            paintWindow(current, binding.windowId);
            break;
          case "window-resize":
            current.endWindowResize(delta);
            paintWindow(current, binding.windowId);
            break;
          case "shortcut":
            root.removeAttribute(SHORTCUT_DRAGGING_ATTRIBUTE);
            current.endShortcutDrag(point, delta);
            paintShortcut(current, binding.app, binding.launch);
            break;
          case "floating-entry":
            current.endFloatingEntryDrag(point);
            paintFloatingEntry(current, binding.app);
            break;
          case "taskbar-entry":
            break;
        }
      },
      onCancel: (binding) => {
        root.removeAttribute(WINDOW_DRAGGING_ATTRIBUTE);
        root.removeAttribute(SHORTCUT_DRAGGING_ATTRIBUTE);
        current.cancelGesture();
        if (binding.kind === "window-move" || binding.kind === "window-resize") paintWindow(current, binding.windowId);
        if (binding.kind === "floating-entry") paintFloatingEntry(current, binding.app);
        if (binding.kind === "shortcut") paintShortcut(current, binding.app, binding.launch);
      },
      onLongPress: (binding, client) => {
        const anchor = anchorForPoint(client.x, client.y);
        if (binding.kind === "window-move" || binding.kind === "window-resize") {
          openMenuAt({ kind: "window", windowId: binding.windowId }, anchor);
        } else {
          const subject = menuSubjectOfBinding(current, binding);
          if (subject !== null) {
            const target = document.elementFromPoint(client.x, client.y);
            openMenuAt({ ...subject, trailingRows: referenceRowsFor(current, target, client.x, client.y) }, anchor);
          }
        }
        m.redraw();
      },
    };
  }

  /** The zone grid's actions for a window, or null where there is nothing to choose: a window that has since
   *  been closed -- a hover menu outlives its trigger, and placing a window that is gone writes a placement
   *  nothing owns. */
  function sizeActionsOf(current: DesktopStore, windowId: string): WindowSizeActions | null {
    const state = current.getState();
    if (!activeDesktop(state)?.windows.some((candidate) => candidate.id === windowId)) return null;
    return {
      setState: (state) => current.setWindowState(windowId, state),
      setFrame: (frame) => current.setWindowFrame(windowId, frame),
    };
  }

  /** The maximize control's own menu: the zone grid under its own heading. */
  function rowsOfSizeMenu(current: DesktopStore, windowId: string): MenuRow[] | null {
    const actions = sizeActionsOf(current, windowId);
    if (actions === null) return null;
    return [windowSizeRow(actions, () => menu.close())];
  }

  /** Spread onto a window's maximize control: resting on it opens that window's size menu. A tap only presses the
   *  control: the window menu holds the same grid for a touchscreen. */
  function sizeMenuTrigger(windowId: string): m.Attributes {
    return menu.hoverTriggerAttrs(
      () => {
        openMenu = { kind: "size", windowId };
      },
      { opensOnTap: false },
    );
  }

  function rowsOfWindowMenu(current: DesktopStore, windowId: string): MenuRow[] | null {
    const state = current.getState();
    const window = activeDesktop(state)?.windows.find((candidate) => candidate.id === windowId);
    if (window === undefined) return null;
    const app = appByName(state, window.app);
    const isImmersive = current.getImmersive() !== null;
    // A window whose app declares it cannot maximize is never snapped, maximized, or made fullscreen.
    const canMaximize = windowSettingsOf(state, windowId).can_maximize;
    return windowMenuRows(app, {
      size: canMaximize ? sizeActionsOf(current, windowId) : null,
      onSized: () => menu.close(),
      fullscreen: canMaximize
        ? {
            isFullscreen: placementOf(state.layout, windowId).state === "FULLSCREEN",
            toggleFullscreen: () => current.toggleFullscreen(windowId),
            isImmersive,
            immersive: current.getCanImmerse()
              ? () => (isImmersive ? current.leaveImmersive(windowId) : current.requestImmersive(windowId))
              : null,
          }
        : null,
      share: isAppShareable(app) ? () => openShareSettings(app) : null,
      quit: app !== undefined && current.canStopApp(app) ? () => void current.quitApp(app.name) : null,
      popOut: current.getCanPopOut() ? () => void current.detachWindow(windowId) : null,
      close: () => void current.closeOrMinimizeWindow(windowId),
      theme: app === undefined || app.theming === null ? null : windowThemeActionsOf(current, app, app.theming),
    });
  }

  function windowThemeActionsOf(current: DesktopStore, app: AppRecord, theming: AppTheming): WindowThemeActions {
    const canDraft = draftTargetOf(current.getState()) !== null;
    return {
      isThemeable: theming !== "unthemed",
      isOn: theming === "on",
      setOn: (isOn) => void current.setAppTheming(app.name, isOn),
      enable: canDraft ? () => void current.draftIntoPinnedWindow(enableThemingPrompt(app.display_name), false) : null,
    };
  }

  function rowsOfEntryMenu(current: DesktopStore, windowId: string): ContextMenuRow[] | null {
    const state = current.getState();
    const window = activeDesktop(state)?.windows.find((candidate) => candidate.id === windowId);
    if (window === undefined) return null;
    const placement = placementOf(state.layout, windowId);
    const look = entryLook(state, window, appByName(state, window.app));
    return taskbarEntryMenuRows({
      isMinimized: placement.is_minimized,
      isMaximized: placement.state === "MAXIMIZED" || placement.state === "FULLSCREEN",
      isDetached: placement.is_detached,
      show: () => current.showDetachedWindow(windowId),
      bringBack: () => void current.reattachWindow(windowId, null),
      restore: () => current.restoreWindow(windowId),
      minimize: () => current.minimizeWindow(windowId),
      maximize: windowSettingsOf(state, windowId).can_maximize
        ? () => current.setWindowState(windowId, "MAXIMIZED")
        : null,
      unmaximize: () => current.toggleMaximized(windowId),
      close: () => void current.closeOrMinimizeWindow(windowId),
      presentation:
        look === null
          ? null
          : {
              look,
              setMode: (mode) => void current.setEntryMode(window.app, mode),
              changeAvatar: () => openAvatarChooser(current),
            },
      desktopShortcut: desktopShortcutRow(current, window.app, null),
    });
  }

  function rowsOfShortcutMenu(current: DesktopStore, opened: DesktopShortcut): ContextMenuRow[] | null {
    const state = current.getState();
    const desktop = activeDesktop(state);
    if (desktop === null) return null;
    // The record as it is now (its mode may have flipped elsewhere), and nothing once it is removed.
    const shortcut = findShortcut(state, desktop, opened.target.app, opened.target.launch);
    if (shortcut === undefined) return null;
    const app = appByName(state, shortcut.target.app);
    const launchPath = app === undefined ? null : launchPathOf(app, shortcut.target.launch);
    const recent = app === undefined ? null : mostRecentlyFocusedWindowOfApp(state.layout, desktop, app.name);
    const rows: ContextMenuRow[] = [
      { kind: "action", key: "open", label: "Open", onSelect: () => void current.runShortcut(shortcut) },
    ];
    if (app !== undefined && shortcut.mode === "focus" && launchPath !== null) {
      rows.push({
        kind: "action",
        key: "open-new",
        label: "New window",
        onSelect: () => void current.runLaunch(shortcut.target.app, shortcut.target.launch, "new"),
      });
    } else if (app !== undefined && shortcut.mode === "new") {
      rows.push({
        kind: "action",
        key: "focus-last",
        label: SHORTCUT_MODE_LABELS.focus,
        isDisabled: recent === null,
        onSelect: () => {
          if (recent !== null) current.raiseWindow(recent.id);
        },
      });
    }
    rows.push(
      { kind: "divider" },
      {
        kind: "submenu",
        key: "default-mode",
        label: "Default",
        value: SHORTCUT_MODE_LABELS[shortcut.mode],
        rows: () =>
          SHORTCUT_MODES.map((mode) => ({
            kind: "check" as const,
            key: `default-mode-${mode}`,
            label: SHORTCUT_MODE_LABELS[mode],
            isChecked: shortcut.mode === mode,
            onToggle: () => {
              if (shortcut.mode !== mode) void current.setShortcut({ ...shortcut, mode });
            },
          })),
      },
      { kind: "divider" },
      removeFromDesktopRow(current, shortcut.target.app, shortcut.target.launch),
    );
    return rows;
  }

  function removeFromDesktopRow(current: DesktopStore, app: string, launch: string): ContextMenuRow {
    return {
      kind: "action",
      key: "remove-from-desktop",
      label: "Remove from desktop",
      onSelect: () => void current.removeShortcut(app, launch),
    };
  }

  /** Add one of the app's own shortcuts (``appShortcutsOf``) to the shortcuts the desktop on screen shows, or take
   *  it off when it is there: the one of ``launch``, or the app's first with none named; null with no desktop, no such
   *  app, or no such shortcut the app may have. On one of the viewer's own desktops those are the viewer's own
   *  shortcuts, the same on every desktop of theirs; while viewing somebody else's, either row is refused. */
  function desktopShortcutRow(current: DesktopStore, appName: string, launch: string | null): ContextMenuRow | null {
    const state = current.getState();
    const desktop = activeDesktop(state);
    const app = appByName(state, appName);
    const shortcuts = app === undefined ? [] : appShortcutsOf(app);
    const own = launch === null ? shortcuts[0] : shortcuts.find((shortcut) => shortcut.launch === launch);
    if (desktop === null || own === undefined) return null;
    if (findShortcut(state, desktop, appName, own.launch) !== undefined) {
      return removeFromDesktopRow(current, appName, own.launch);
    }
    return {
      kind: "action",
      key: "add-to-desktop",
      label: "Add to desktop",
      onSelect: () => void current.addShortcut(appName, own.launch, own.mode),
    };
  }

  function rowsOfAppShortcutMenu(current: DesktopStore, appName: string, launch: string): ContextMenuRow[] | null {
    const row = desktopShortcutRow(current, appName, launch);
    return row === null ? null : [row];
  }

  function closeOverview(): void {
    store?.closeOverview();
  }

  /** The bare backdrop's menu (the multiplayer spec, section 8.2): a new desktop, the overview, the wallpaper, the
   *  theme, and the keyboard shortcuts. While viewing somebody else's desktop (section 8.3) only the new desktop and
   *  the shortcuts stay: the overview button is hidden too, and the wallpaper and the theme are the viewed desktop's,
   *  not the viewer's to change, while the shortcuts are the viewer's own wherever they are. */
  function rowsOfBackdropMenu(current: DesktopStore): ContextMenuRow[] {
    const active = current.getState().activeDesktopId;
    const isViewing = current.viewedDesktop() !== null;
    return [
      {
        kind: "action",
        key: "new-desktop",
        label: "New desktop",
        onSelect: () => void current.createNextDesktop(),
      },
      {
        kind: "action",
        key: "show-all-desktops",
        label: "Show all desktops",
        isDisabled: isViewing,
        onSelect: () => current.openOverview(),
      },
      { kind: "divider" },
      {
        kind: "action",
        key: "change-wallpaper",
        label: "Change wallpaper...",
        isDisabled: active === null || isViewing,
        onSelect: () => openWallpaperChooser(active),
      },
      {
        kind: "action",
        key: "change-theme",
        label: "Change theme...",
        isDisabled: active === null || isViewing,
        onSelect: () => {
          if (active !== null) themeDialogDesktopId = active;
        },
      },
      { kind: "divider" },
      {
        kind: "action",
        key: "keyboard-shortcuts",
        label: "Keyboard shortcuts...",
        onSelect: () => {
          isKeyboardShortcutsDialogOpen = true;
        },
      },
      ...resourceGaugeSettingsRows("resource-gauge", "Resource gauge..."),
    ];
  }

  /** A thumbnail's menu in the overview: a rename for the viewer's own desktops, and the deletion, confirmed in
   *  place over the thumbnail. */
  function rowsOfOverviewDesktopMenu(current: DesktopStore, desktopId: string): ContextMenuRow[] {
    const isOwn = current.ownDesktops().some((desktop) => desktop.id === desktopId);
    const rows: ContextMenuRow[] = isOwn
      ? [
          {
            kind: "action",
            key: "rename",
            label: "Rename",
            onSelect: () => current.setOverviewRenamingId(desktopId),
          },
        ]
      : [];
    const isOnlyDesktop = current.getState().desktops.length <= 1;
    rows.push({
      kind: "action",
      key: "delete",
      label: "Delete desktop...",
      tone: "danger",
      isDisabled: isOnlyDesktop,
      tooltip: isOnlyDesktop ? ONLY_DESKTOP_REASON : undefined,
      onSelect: () => current.setOverviewDeletingId(desktopId),
    });
    return rows;
  }

  /** A subject's own rows, or null when it has none for the viewer. */
  function rowsOfSubject(current: DesktopStore, subject: MenuSubject): ContextMenuRow[] | null {
    switch (subject.kind) {
      case "entry":
        return rowsOfEntryMenu(current, subject.windowId);
      case "shortcut":
        return rowsOfShortcutMenu(current, subject.shortcut);
      case "app-shortcut":
        return rowsOfAppShortcutMenu(current, subject.app, subject.launch);
      case "backdrop":
        return rowsOfBackdropMenu(current);
      case "overview-desktop":
        return rowsOfOverviewDesktopMenu(current, subject.desktopId);
      case "tray-agent":
        return trayAgentMenuRows(current);
      case "resource-gauge": {
        const rows = resourceGaugeSettingsRows("resource-gauge-settings", "Resource gauge settings...");
        return rows.length === 0 ? null : rows;
      }
    }
  }

  /** The rows of whichever menu is open, or null once what it was opened for has gone. */
  function rowsOfOpenMenu(current: DesktopStore, open: OpenMenu): MenuRow[] | null {
    switch (open.kind) {
      case "window":
        return rowsOfWindowMenu(current, open.windowId);
      case "size":
        return rowsOfSizeMenu(current, open.windowId);
      case "element":
        return menuRowsOfContextMenu(open.rows, () => menu.close());
      case "tray-card":
        return trayCardRows(current, open.card, new Date());
      default: {
        const rows = withTrailingRows(rowsOfSubject(current, open), open.trailingRows);
        return rows === null ? null : menuRowsOfContextMenu(rows, () => menu.close());
      }
    }
  }

  /** The subject a right-click on ``element`` is about, or null for one on chrome with no rows of its own. A
   *  subject with no rows for the viewer (a shortcut taken off the desktop, another's resource gauge) is none. */
  function menuSubjectOf(current: DesktopStore, element: Element): MenuSubject | null {
    const subject = menuSubjectAt(current, element);
    return subject !== null && rowsOfSubject(current, subject) !== null ? subject : null;
  }

  function menuSubjectAt(current: DesktopStore, element: Element): MenuSubject | null {
    // The bare backdrop alone: the grid covers it whole, and a right-click on a shortcut in it is the shortcut's.
    if (element.hasAttribute(SHORTCUT_GRID_ATTRIBUTE)) return { kind: "backdrop" };
    if (element.closest("[data-tray-agent]") !== null) return { kind: "tray-agent" };
    if (element.closest("[data-resource-gauge]") !== null) return { kind: "resource-gauge" };
    const desktopId = element.closest("[data-overview-desktop]")?.getAttribute("data-overview-desktop");
    if (desktopId) return { kind: "overview-desktop", desktopId };
    // A launcher row that opens an app, not one that hands the typed text to it (which carries `data-launch` too).
    const launchRow = element.closest("[data-launcher-overlay] [data-launch]");
    const launchKey = launchRow?.getAttribute("data-launch") ?? "";
    const separator = launchKey.indexOf(":");
    if (separator > 0) {
      const app = launchKey.substring(0, separator);
      const launch = launchKey.substring(separator + 1);
      if (launchRow?.getAttribute("data-launcher-row") === launchRowKey("launch", app, launch)) {
        return { kind: "app-shortcut", app, launch };
      }
    }
    return menuSubjectOfBinding(current, bindingForTarget(element));
  }

  /** The subject of an entry's or a shortcut's menu, from the press that names it; null for any other press, and
   *  for a floating entry with no pinned window or a shortcut no longer on the desktop. */
  function menuSubjectOfBinding(current: DesktopStore, binding: GestureBinding | null): MenuSubject | null {
    switch (binding?.kind) {
      case "taskbar-entry":
        return { kind: "entry", windowId: binding.windowId };
      case "floating-entry": {
        const window = pinnedWindowOf(current.getState(), binding.app);
        return window === null ? null : { kind: "entry", windowId: window.id };
      }
      case "shortcut": {
        const state = current.getState();
        const desktop = activeDesktop(state);
        const shortcut = desktop === null ? undefined : findShortcut(state, desktop, binding.app, binding.launch);
        return shortcut === undefined ? null : { kind: "shortcut", shortcut };
      }
      default:
        return null;
    }
  }

  function openWallpaperChooser(desktopId: string | null): void {
    if (desktopId === null) return;
    wallpaperDialogDesktopId = desktopId;
    wallpaperPreview = null;
    readWallpapers();
  }

  /** Read the wallpapers, on every open and on the chooser's Try again: a file dropped into the wallpapers directory
   *  shows up, and a read that failed is tried again; the last list stays on screen meanwhile. */
  function readWallpapers(): void {
    const read = ++wallpaperReads;
    wallpapersLoadError = null;
    void fetchWallpapers()
      .then((listed) => {
        if (read === wallpaperReads) wallpapers = listed;
      })
      .catch((error: unknown) => {
        console.warn("[si] could not list the wallpapers", error);
        if (read === wallpaperReads) {
          wallpapersLoadError = failureSentence(describeRequestFailure(error, "read"), WALLPAPERS_NOT_LOADED, {
            retry: "button",
          });
        }
      })
      .finally(() => m.redraw());
  }

  /** Move the one avatar creature out of the tray: the pinned chat entry goes floating for this client. */
  function floatAvatar(current: DesktopStore): void {
    const entry = avatarPinnedEntryOf(current.getState());
    if (entry === null) return;
    void current.setEntryMode(entry.window.app, "floating");
  }

  /** The tray agent entry's right-click menu: the card's actions, the way the floating creature offers its own. */
  function trayAgentMenuRows(current: DesktopStore): ContextMenuRow[] {
    return [
      { kind: "action", key: "change-avatar", label: "Change avatar...", onSelect: () => openAvatarChooser(current) },
      { kind: "action", key: "float", label: "Float", onSelect: () => floatAvatar(current) },
    ];
  }

  /** The box of a speaker's tray entry, where its bubble's arrow points. */
  function trayEntryRect(speaker: string): DOMRect | null {
    const selector =
      speaker === WORKSPACE_AGENT_KEY ? "[data-tray-agent]" : `[data-tray-person="${CSS.escape(speaker)}"]`;
    return document.querySelector(selector)?.getBoundingClientRect() ?? null;
  }

  /** The rows of a tray entry's card; null once what it was opened for has gone. An action row closes the menu
   *  on its own after it runs. */
  function trayCardRows(current: DesktopStore, open: OpenCard, now: Date): MenuRow[] | null {
    const state = current.getState();
    if (open.kind === "agent") {
      return agentCardRows({
        avatar: state.avatar,
        workspaceName: state.workspaceName,
        workingOn: workingOn(),
        needsYou: needsYou(),
        onChangeAvatar: () => openAvatarChooser(current),
        onFloat: () => floatAvatar(current),
        onOpenChat: (chatId) => void current.showChat(chatId),
      });
    }
    if (open.kind === "resources") {
      const view = currentResourceGauge();
      if (view === null) return null;
      return resourceCardRows({
        view,
        isStale: isResourceGaugeStale(now.getTime()),
        now,
        canChangeSettings: isViewerOwner(),
        onOpen: (resource) => openSystemMonitorOn(current, resource),
        onOpenSettings: () => {
          isResourceGaugeDialogOpen = true;
        },
      });
    }
    const entry = rosterEntry(open.key);
    if (entry === null) return null;
    return personCardRows({
      entry,
      isOwn: entry.key === getOwnParticipant(),
      now,
      clients: current.getClients(),
      desktops: state.desktops,
      apps: state.apps,
      activeDesktopId: state.activeDesktopId,
      onOpenDesktop: (desktopId) => void current.switchDesktop(desktopId),
      onNewDesktop: () => void current.createNextDesktop(),
    });
  }

  /** The overview's tiles: the active desktop's windows front-most first, at the rectangles they render at. */
  function overviewTilingOf(current: DesktopStore): OverviewTiling {
    const state = current.getState();
    const desktop = activeDesktop(state);
    const tiles: OverviewTile[] = [];
    for (const placement of [...activePlacements(state)].reverse()) {
      const window = desktop?.windows.find((candidate) => candidate.id === placement.window_id);
      if (window === undefined || placement.is_detached) continue;
      const app = appByName(state, window.app);
      tiles.push({
        window,
        app,
        title: effectiveWindowTitle(state, window, app),
        rect: current.renderedRect(placement),
        isMinimized: placement.is_minimized,
      });
    }
    const backdrop = current.getBackdropSize();
    const metrics = current.getMetrics();
    const gridHeight = backdrop.height * GRID_SHARE;
    return {
      tiles,
      grid: gridFor(
        tiles.map((tile) => tile.rect),
        backdrop.width,
        gridHeight,
        metrics,
      ),
    };
  }

  function overviewAttrs(current: DesktopStore, desktop: Desktop, tiling: OverviewTiling): OverviewAttrs {
    const state = current.getState();
    const ownDesktops = current.ownDesktops();
    const leftBehind = leftBehindDesktops(state.desktops, getRoster(), getOwnIdentity());
    current.ensureOverviewLayouts([...ownDesktops, ...leftBehind]);
    return {
      desktop,
      tiles: tiling.tiles,
      grid: tiling.grid,
      backdrop: current.getBackdropSize(),
      metrics: current.getMetrics(),
      ownDesktops,
      leftBehind,
      apps: state.apps,
      layoutOf: (desktopId) => current.overviewLayoutOf(desktopId),
      confirmingDeleteId: current.getOverviewDeletingId(),
      renamingId: current.getOverviewRenamingId(),
      onRaiseWindow: (windowId) => current.restoreWindow(windowId),
      onSwitchDesktop: (desktopId) => void current.switchDesktop(desktopId),
      onBeginRename: (desktopId) => current.setOverviewRenamingId(desktopId),
      onEndRename: () => current.setOverviewRenamingId(null),
      onRename: (desktopId, name) => void current.renameDesktop(desktopId, name),
      onReorder: (desktopIds) => void current.reorderDesktops(desktopIds),
      onConfirmDelete: (desktopId) => {
        current.setOverviewDeletingId(null);
        void current.deleteDesktop(desktopId);
      },
      onKeepDesktop: () => current.setOverviewDeletingId(null),
      onNewDesktop: () => void current.createNextDesktop(),
      onClose: closeOverview,
    };
  }

  /** The viewing chrome's chip (the multiplayer spec, section 8.3), or null on one of the viewer's own desktops. */
  function viewingChipAttrs(current: DesktopStore, viewed: Desktop | null): ViewingChipAttrs | null {
    if (viewed === null) return null;
    const owner = ownerEntryOf(viewed, getRoster());
    return {
      desktop: viewed,
      owner,
      color: owner?.color ?? "var(--color-content-subtlest)",
      onStopViewing: () => void current.stopViewing(),
    };
  }

  /** The letterbox a viewed desktop is drawn in (section 8.3), in the owner's colour, or null when the desktop is
   *  the viewer's own or its owner's backdrop size is unknown. */
  function letterboxAttrs(current: DesktopStore, viewing: ViewingChipAttrs | null): BackdropLetterbox | null {
    const box = current.viewingLetterbox();
    return viewing === null || box === null ? null : { box, color: viewing.color };
  }

  function openAvatarChooser(current: DesktopStore): void {
    const opened: AvatarChooserState = { designs: null, loadError: null };
    avatarChooser = opened;
    // The dialog can be closed (or opened again) while the catalog loads; the answer is only this opening's.
    void current
      .fetchAvatarDesigns()
      .then((designs) => {
        if (avatarChooser === opened) avatarChooser = { designs, loadError: null };
      })
      .catch((error: unknown) => {
        console.warn("[si] could not list the avatar designs", error);
        if (avatarChooser === opened) {
          const loadError = failureSentence(describeRequestFailure(error, "read"), DESIGNS_NOT_LOADED, {
            retry: "button",
          });
          avatarChooser = { designs: null, loadError };
        }
      })
      .finally(() => m.redraw());
  }

  function avatarChooserView(current: DesktopStore, chooser: AvatarChooserState): m.Children {
    const state = current.getState();
    const target = draftTargetOf(state);
    return m(AvatarChooserDialog, {
      designs: chooser.designs,
      loadError: chooser.loadError,
      failureConnection: current.failureConnection,
      onRetry: () => openAvatarChooser(current),
      selected: state.avatar.design,
      onSelect: (design) => void current.selectAvatar(design),
      designOwnDisabledReason: designOwnDisabledReason(draftRowsOf(openableApps(state))[0]?.app.display_name ?? null),
      onDesignOwn:
        target === null
          ? null
          : () => {
              avatarChooser = null;
              void draftForTyping(current, AVATAR_DESIGN_PROMPT, false, "avatar-request");
            },
      onClose: () => {
        avatarChooser = null;
      },
      onDownloadFailed: (note) => current.toasts.show(note),
    });
  }

  /** Draft a request a chooser started into the pinned window's chat, and put the keyboard in that page once it
   *  has landed: the request is unfinished, and the person goes on typing it. */
  function draftForTyping(
    current: DesktopStore,
    text: string,
    isAboutPage: boolean,
    purpose: DraftPurpose = "page-draft",
  ): Promise<boolean> {
    const target = draftTargetOf(current.getState());
    const drafted = current.draftIntoPinnedWindow(text, isAboutPage, purpose);
    void drafted.then((isDrafted) => {
      if (isDrafted && target !== null) pages?.focusPage(target.window.id);
    });
    return drafted;
  }

  /**
   * "Add wallpaper": the request is drafted into the pinned window's chat and a file picker opens beside it; the
   * picture picked is handed to that window's page, which attaches it to the draft. The picker is the shell's own,
   * opened in the press itself: a browser opens one only from a press in the same page, and the chat is another.
   */
  function addWallpaperFromFile(current: DesktopStore): void {
    const target = draftTargetOf(current.getState());
    if (target === null) return;
    const drafted = draftForTyping(current, ADD_WALLPAPER_PROMPT, false);
    const picker = document.createElement("input");
    picker.type = "file";
    picker.accept = "image/*";
    picker.hidden = true;
    picker.setAttribute("data-add-wallpaper-picker", "");
    // The picker held the keyboard while it was up, whichever way it closed.
    picker.addEventListener("cancel", () => {
      picker.remove();
      pages?.focusPage(target.window.id);
    });
    picker.addEventListener("change", () => {
      const files = [...(picker.files ?? [])];
      picker.remove();
      if (files.length === 0) return;
      void drafted
        // With no draft landed there is no request for the picture to join.
        .then((isDrafted) => (isDrafted ? (pages?.attachFiles(target.window.id, files) ?? false) : false))
        .then((isAttached) => {
          if (!isAttached) current.toasts.show(WALLPAPER_NOT_ATTACHED_NOTICE);
          pages?.focusPage(target.window.id);
        });
    });
    document.body.append(picker);
    picker.click();
  }

  function wallpaperDialogView(current: DesktopStore, desktopId: string): m.Children {
    const desktop = desktopById(current.getState(), desktopId);
    if (desktop === null) return null;
    return m(WallpaperChooserDialog, {
      desktop,
      wallpapers,
      loadError: wallpapersLoadError,
      failureConnection: current.failureConnection,
      onRetry: readWallpapers,
      // A refused pick is toasted while the dialog is open, whose tiles are how it is picked again.
      onFailure: (whatFailed, error) => current.toastChangeFailure(whatFailed, error, { isDialogOpen: true }),
      // The desktop shows the pick at once, for this viewer, while the shell takes it; a refusal puts its own back.
      onPick: async (wallpaper) => {
        // A pick made while an earlier one is still on its way is weighed against that one, which the desktop
        // will have by the time this one is taken.
        const standing =
          wallpaperPreview !== null && wallpaperPreview.desktopId === desktop.id
            ? wallpaperPreview.wallpaper
            : desktop.wallpaper;
        const preview = { desktopId: desktop.id, wallpaper };
        wallpaperPreview = preview;
        try {
          if (!isSameWallpaper(wallpaper, standing)) await current.setDesktopWallpaper(desktop.id, wallpaper);
        } finally {
          if (wallpaperPreview === preview) wallpaperPreview = null;
        }
      },
      onAddWallpaper:
        draftTargetOf(current.getState()) === null
          ? null
          : () => {
              wallpaperDialogDesktopId = null;
              wallpaperPreview = null;
              addWallpaperFromFile(current);
            },
      onGenerateWallpaper:
        draftTargetOf(current.getState()) === null
          ? null
          : () => {
              wallpaperDialogDesktopId = null;
              wallpaperPreview = null;
              void draftForTyping(current, GENERATE_WALLPAPER_PROMPT, false);
            },
      onClose: () => {
        wallpaperDialogDesktopId = null;
        wallpaperPreview = null;
      },
    });
  }

  /** Whether the viewer is the workspace's owner, whose alone the gauge's settings are (the warnings notify them). */
  /** The cover over a first-run workspace's desktop, for its owner, while the chat app says the page is owed. */
  function firstRunCover(current: DesktopStore): m.Children {
    const url = firstRunProvidersUrl(current.getState().clientId);
    return url === null || !isViewerOwner() || isPreviewShell() ? null : firstRunCoverView(url);
  }

  function isViewerOwner(): boolean {
    const identity = getOwnIdentity();
    return identity === null || identity.owner;
  }

  /** The row that opens the gauge's settings, for the owner once the gauge has arrived; no row otherwise. */
  function resourceGaugeSettingsRows(key: string, label: string): ContextMenuRow[] {
    if (!isViewerOwner() || currentResourceGauge() === null) return [];
    return [
      {
        kind: "action",
        key,
        label,
        onSelect: () => {
          isResourceGaugeDialogOpen = true;
        },
      },
    ];
  }

  function openSystemMonitorOn(current: DesktopStore, resource: GaugeResource): void {
    closeTrayCard();
    void current.showAppPage(SYSTEM_MONITOR_APP_NAME, systemMonitorPathOf(resource), SYSTEM_MONITOR_PAGES);
  }

  function resourceGaugeDialogView(current: DesktopStore): m.Children {
    const view = currentResourceGauge();
    if (view === null) return null;
    return m(ResourceGaugeDialog, {
      settings: view.settings,
      onFailure: (whatFailed, error) => current.toastChangeFailure(whatFailed, error, { isDialogOpen: true }),
      onSave: (settings) => saveResourceGaugeSettings(settings, () => m.redraw()),
      onClose: () => {
        isResourceGaugeDialogOpen = false;
      },
    });
  }

  function keyboardShortcutsDialogView(current: DesktopStore): m.Children {
    return m(KeyboardShortcutsDialog, {
      failureConnection: current.failureConnection,
      onFailure: (whatFailed, error) => current.toastChangeFailure(whatFailed, error, { isDialogOpen: true }),
      onClose: () => {
        isKeyboardShortcutsDialogOpen = false;
      },
    });
  }

  function themeDialogView(current: DesktopStore, desktopId: string): m.Children {
    const desktop = desktopById(current.getState(), desktopId);
    if (desktop === null) return null;
    return m(ThemeChooserDialog, {
      desktop,
      onFailure: (whatFailed, error) => current.toastChangeFailure(whatFailed, error, { isDialogOpen: true }),
      onSave: async (themeChoice) => {
        // A theme made the workspace's default is worn by this desktop as the default, not as its own.
        if (themeChoice.isWorkspaceDefault) await current.setDefaultTheme(themeChoice.theme);
        const ownTheme = themeChoice.isWorkspaceDefault ? null : themeChoice.theme;
        if (ownTheme !== desktop.theme) await current.setDesktopTheme(desktop.id, ownTheme);
        themeDialogDesktopId = null;
      },
      onCancel: () => {
        themeDialogDesktopId = null;
      },
      themes: current.isThemeCatalogKnown() ? current.getThemeCatalog() : null,
      themesLoadError: current.getThemeReadFailure(),
      failureConnection: current.failureConnection,
      onRetryThemes: () => current.readThemesAgain(),
      onMakeTheme:
        draftTargetOf(current.getState()) === null
          ? null
          : () => {
              themeDialogDesktopId = null;
              void draftForTyping(current, THEME_DESIGN_PROMPT, true, "theme-request");
            },
      onPreviewTheme: (choice) => current.previewDesktopTheme(desktop.id, choice),
      isDesktopShown: activeDesktop(current.getState())?.id === desktop.id,
      onClearPreview: () => current.clearThemePreview(),
    });
  }

  /** The backdrop with no desktop to draw: why nothing has answered the startup read (until a read does), else a
   *  spinner while the desktops are loading, or that there is none. */
  function emptyBackdrop(current: DesktopStore): m.Vnode {
    const bootFailure = current.getBootFailure();
    return m(
      "div",
      { class: "flex h-full items-center justify-center type-body text-content-subtlest" },
      bootFailure !== null
        ? bootNotice(bootFailure, current.failureConnection)
        : current.hasBootAnswered()
          ? "No desktop yet."
          : bootSpinner(),
    );
  }

  function replacedDesktopNotice(current: DesktopStore): m.Children {
    const replaced = current.getReplacedDesktop();
    if (replaced === null) return null;
    return m(ReplacedDesktopNotice, {
      replacedDesktopName: replaced.replacedName,
      seededDesktopName: replaced.seededName,
      onDismiss: () => current.dismissReplacedDesktopNotice(),
    });
  }

  function launcherMenu(current: DesktopStore): LauncherMenuRows {
    return launcherRowsOf(current.getState(), launcherQuery, {
      ownership: { roster: getRoster(), identity: getOwnIdentity() },
      isViewing: current.viewedDesktop() !== null,
    });
  }

  /** The row Enter runs: where the arrows or a hover left the highlight while that row is still shown and
   *  enabled, else the default of plan section 3.5. */
  function launcherHighlightIndex(rows: readonly LauncherRow[]): number {
    const moved = launcherHighlight;
    if (moved !== null && moved >= 0 && moved < rows.length && isRowEnabled(rows[moved])) return moved;
    return defaultHighlightIndex(rows);
  }

  /** Run a row (plan section 4.3): the menu closes and the field is cleared first, whatever the row does, but for
   *  a free-text row, whose text stays in the field until the shell has taken it. No row runs while one is on its
   *  way: the field holds its text. */
  function runLauncherRow(current: DesktopStore, row: LauncherRow): void {
    if (current.isLauncherSending()) return;
    closeLauncher();
    launcherHighlight = null;
    if (row.kind === "text") {
      void current.sendLauncherText(row.app.name, row.launchPath.id, row.text).then((isSent) => {
        if (!isSent) return;
        launcherQuery = "";
        m.redraw();
      });
      return;
    }
    launcherQuery = "";
    switch (row.kind) {
      case "launch":
        void current.runLaunchRow(row.app.name, row.launchPath.id);
        return;
      case "window":
        if (row.desktopId !== current.getState().activeDesktopId) {
          void current.switchDesktop(row.desktopId).then(() => current.restoreWindow(row.window.id));
        } else {
          current.restoreWindow(row.window.id);
        }
        return;
      case "tour":
        tour?.start();
        return;
    }
  }

  /** The tour's card, or a page's coach card, over the desktop, while one is shown,
   *  and the ring around the control of the agent's chat a card points at. */
  function tourCardView(current: DesktopStore, shownTour: TourController): m.Children {
    if (shownTour.getState().phase === "idle") return null;
    const avatarWindowId = avatarPinnedWindow(current.getState())?.id ?? null;
    const pageTargets: PageTargets = {
      boxOf: (target) => {
        const known = pageTourTarget;
        if (pages === null || known === null || known.box === null) return null;
        if (known.windowId !== avatarWindowId || known.target !== target) return null;
        return pages.pageBoxOnScreen(known.windowId, known.box);
      },
      locate: (target) => {
        if (avatarWindowId !== null) pages?.locateTourTarget(avatarWindowId, target);
      },
    };
    const chrome: ChromeTargets = {
      boxOf: (anchor) => current.getChromeAnchorBox(anchor),
      locate: (anchor) => locateChromeAnchor(current, anchor),
      isMac: isApplePlatform(),
    };
    return [
      m(TourRing, { tour: shownTour, avatarWindowId, pageTargets }),
      m(TourCard, {
        tour: shownTour,
        avatarWindowId,
        pageTargets,
        chrome,
        openLink: (url) => void current.openLink(url, window.location.host, SHELL_APP_NAME),
        // The desktop's own address on the domain the workspace is shared under, which a phone opens.
        phoneLink: appByName(current.getState(), SHELL_APP_NAME)?.share_url ?? null,
      }),
    ];
  }

  function runHighlightedRow(current: DesktopStore): void {
    const { rows } = launcherMenu(current);
    const index = launcherHighlightIndex(rows);
    if (index >= 0) runLauncherRow(current, rows[index]);
  }

  function runSecondaryRow(current: DesktopStore): void {
    const row = secondaryTextRow(launcherMenu(current).rows);
    if (row !== null) runLauncherRow(current, row);
  }

  /** A press on a control the size menu hangs off acts on the window at once, which moves the window out from under
   *  the menu: the menu goes with the press rather than staying where the control was, over whatever lands there. */
  function closeSizeMenuOf(windowId: string): void {
    if (openMenu?.kind === "size" && openMenu.windowId === windowId) menu.close();
  }

  function onWindowControl(current: DesktopStore, windowId: string, control: WindowControl, event: MouseEvent): void {
    switch (control) {
      case "minimize":
        current.minimizeWindow(windowId);
        return;
      case "maximize":
        closeSizeMenuOf(windowId);
        current.setWindowState(windowId, "MAXIMIZED");
        return;
      case "fullscreen":
        closeSizeMenuOf(windowId);
        current.toggleFullscreen(windowId);
        return;
      case "restore":
        closeSizeMenuOf(windowId);
        current.toggleMaximized(windowId);
        return;
      case "close":
        void current.closeOrMinimizeWindow(windowId);
        return;
      case "refresh":
        current.refreshWindow(windowId);
        return;
      case "app-chat":
        void current.openAppChat(windowId);
        return;
      case "share": {
        const state = current.getState();
        const window = activeDesktop(state)?.windows.find((candidate) => candidate.id === windowId);
        const app = window === undefined ? undefined : appByName(state, window.app);
        if (isAppShareable(app)) openShareSettings(app);
        return;
      }
      case "menu":
        // A press while this menu is up lands on the menu's own sheet and closes it there, so the
        // click that reaches the kebab is almost always the opening one; the toggle stands for the
        // keyboard, which has no press to swallow.
        if (openMenu?.kind === "window" && openMenu.windowId === windowId) menu.close();
        else openMenuAt({ kind: "window", windowId }, anchorForEvent(event));
        return;
    }
  }

  /** The element menu over the shell's own chrome (element-reference-menu plan section 6), on the desktop layout
   *  alone: what a right-click the views do not handle themselves opens, drawn as the desktop's one menu. The phone
   *  has none, and an install there would still take every right-click and long-press from the browser. The shell
   *  is no frame's page: its draft route is the store's, and a draft can always go. */
  function syncElementContextMenu(current: DesktopStore): void {
    if (current.isPhoneLayout()) {
      uninstallContextMenu?.();
      uninstallContextMenu = null;
      return;
    }
    if (uninstallContextMenu !== null) return;
    uninstallContextMenu = installElementContextMenu({
      draft: (text) => void current.draftText(text),
      isDraftAvailable: () => true,
      // A link of the shell's own chrome opens where a forwarded popup would.
      openLink: (anchor) => void current.openLink(anchor.href, window.location.host, SHELL_APP_NAME),
      scope: (target) => shellReferenceScope(current, target.element),
      hasNativeMenu: () => current.getDrawsContextMenus(),
      extraRows: (target) => {
        const subject = menuSubjectAt(current, target.element);
        return subject === null ? [] : (rowsOfSubject(current, subject) ?? []);
      },
      // A subject's menu reads the subject's rows afresh as it renders, so it takes the rows after them alone.
      open: (rows, point, target, followingRows) => {
        const subject = menuSubjectOf(current, target.element);
        const anchor = anchorForPoint(point.x, point.y);
        openMenuAt(subject === null ? { kind: "element", rows } : { ...subject, trailingRows: followingRows }, anchor);
        m.redraw();
      },
    });
  }

  return {
    oncreate(vnode) {
      const current = vnode.attrs.store;
      store = current;
      document.addEventListener("keydown", onDocumentKeyDown);
      document.addEventListener("pointerdown", onDocumentPointerDown, true);
      bindGestures(current, vnode.dom as HTMLElement, vnode.attrs.gestures);
      syncElementContextMenu(current);
    },
    onupdate(vnode) {
      if (store !== null) bindGestures(store, vnode.dom as HTMLElement, vnode.attrs.gestures);
      // The wallpaper is read again only when the desktop's own changes: a redraw for anything else costs one
      // string compare.
      const ownWallpaper = backdropArea?.style.backgroundImage ?? "";
      if (ownWallpaper !== checkedWallpaper) {
        checkedWallpaper = ownWallpaper;
        wallpaperWatch?.check();
      }
      if (store !== null) syncElementContextMenu(store);
      // The chrome's word on a tear-out arrives between pointer moves (its window has the cursor by then), so
      // the dragged window is painted here too, hidden or shown as the store now has it. Its word can also end
      // the gesture, with no release for the pointer source to end it by, so the window it was dragging is
      // painted once more when the gesture is gone: shown again, its page's torn-out mark lifted.
      const movingWindowId = store?.movingWindowId() ?? null;
      const windowToPaint = movingWindowId ?? draggedWindowId;
      if (store !== null && windowToPaint !== null) paintWindow(store, windowToPaint);
      draggedWindowId = movingWindowId;
      if (store !== null) pages?.setMountPolicy(mountPolicyOf(store));
      // The pages lie over the overview's tiles while it is up, at the scale this redraw tiled them at, and step
      // aside while a deletion is being confirmed over the thumbnails.
      const tiling = overviewTiling;
      if (tiling === null) {
        pages?.setOverview(null);
      } else {
        const confirmingDeleteId = store === null ? null : store.getOverviewDeletingId();
        pages?.setOverview(overviewPresentationOf(tiling.tiles, tiling.grid, confirmingDeleteId));
      }
      pages?.reconcile();
    },
    onremove() {
      document.removeEventListener("keydown", onDocumentKeyDown);
      document.removeEventListener("pointerdown", onDocumentPointerDown, true);
      // A menu still open here would keep its own window listeners for good.
      menu.dispose();
      uninstallContextMenu?.();
      detachGestures?.();
      wallpaperWatch?.stop();
      resizeObserver?.disconnect();
      pages?.stop();
      if (travelFrame !== null) cancelAnimationFrame(travelFrame);
      if (avatarFlightTimer !== null) clearTimeout(avatarFlightTimer);
      stopCardRefresh();
    },
    view(vnode) {
      const current = vnode.attrs.store;
      store = current;
      tour = vnode.attrs.tour;
      visit = vnode.attrs.visit;
      const state = current.getState();
      const soloWindowId = current.getSoloWindowId();
      if (soloWindowId !== null) {
        vnode.attrs.visit.check("window-not-shown");
        drawnVisit = null;
        // A pulled-out window's own desktop window: that one window edge to edge, and the banners above it.
        return m("div", { class: "app-layout flex h-svh flex-col overflow-clip bg-surface" }, [
          m(UpdateStalenessBanner),
          m(UpdateNoticeBanner, { store: current }),
          m(SoloView, {
            store: current,
            windowId: soloWindowId,
            onPagesHostCreated: (host) => {
              startPagesLayer(current, host, vnode.attrs);
              // The host is the whole viewport here: the page is laid over it edge to edge, and follows its size.
              observeBackdropSize(current, host);
            },
          }),
          m(Toasts, {
            toasts: current.toasts.current(),
            placementClass: "fixed bottom-(--desk-toast-gap)",
            onDismiss: (id) => current.toasts.dismiss(id),
            onHold: (id) => current.toasts.hold(id),
            onReportBug: current.reportBugAction(),
          }),
        ]);
      }
      if (current.isPhoneLayout()) {
        vnode.attrs.visit.check("window-not-shown");
        drawnVisit = null;
        return m(PhoneLayout, {
          store: current,
          onPagesHostCreated: (host) => {
            startPagesLayer(current, host, vnode.attrs);
            // The host shrinks under a soft keyboard and turns with the phone; the shown page follows it.
            observeBackdropSize(current, host);
          },
        });
      }
      const desktop: Desktop | null = activeDesktop(state);
      const placements = activePlacements(state);
      const shownFloatingEntries = floatingEntries(state);
      const visitDrawing = drawVisit(current, vnode.attrs.visit, vnode.attrs.tour, shownFloatingEntries, placements);
      const focused = activeFocusedWindowId(state);
      const isLauncherOpen = current.isLauncherOpen();
      const launcher = launcherMenu(current);
      // A pinned entry answers the same way in the bar and afloat. A press from the keyboard has no press start,
      // so the click itself ends the avatar's visit.
      const onEntryClick = (windowId: string): void => {
        vnode.attrs.visit.interrupt();
        current.toggleTaskbarEntry(windowId);
      };
      const menuRows = openMenu === null ? null : rowsOfOpenMenu(current, openMenu);
      const roster = getRoster();
      const now = new Date();
      const pinnedChat = avatarPinnedEntryOf(state);

      const viewed = current.viewedDesktop();
      const viewing = viewingChipAttrs(current, viewed);
      overviewTiling = desktop !== null && current.isOverviewOpen() ? overviewTilingOf(current) : null;
      // The wallpaper is the backdrop area's, the desktop above the taskbar, so the default's wordmark sits on the
      // desktop's bottom edge rather than under the bar; the layout behind the bar wears the backdrop colour.
      const shownWallpaper =
        desktop !== null && wallpaperPreview?.desktopId === desktop.id
          ? wallpaperPreview.wallpaper
          : (desktop?.wallpaper ?? null);
      const wallpaperStyle =
        shownWallpaper === null ? {} : { backgroundImage: wallpaperBackgroundImage(shownWallpaper) };
      return m(
        "div",
        {
          ...partAttrs("desktop"),
          class: "app-layout relative flex h-svh flex-col overflow-clip bg-(--desk-backdrop)",
          // A fullscreen window paints over the taskbar's band, which the backdrop otherwise clips (style.css).
          [FULLSCREEN_WINDOW_ATTRIBUTE]: current.isFullscreenShown() ? "" : undefined,
          "data-viewing": viewed === null ? undefined : viewed.id,
        },
        [
          m(UpdateStalenessBanner),
          m(UpdateNoticeBanner, { store: current }),
          m(
            "div",
            {
              [BACKDROP_AREA_ATTRIBUTE]: "",
              // Clipped, not hidden: a hidden box is a scroll container, which a page's scrollIntoView would scroll.
              class:
                "backdrop-area relative min-h-0 flex-1 overflow-clip bg-cover bg-center " +
                "bg-(image:--desk-default-wallpaper)",
              style: wallpaperStyle,
              oncreate: (created: m.VnodeDOM) => {
                backdropArea = created.dom as HTMLElement;
                observeBackdropSize(current, backdropArea);
                checkedWallpaper = backdropArea.style.backgroundImage;
                wallpaperWatch?.stop();
                wallpaperWatch = watchWallpaper(backdropArea);
                // The window roots are rendered and re-rendered under here, so the travel is bound
                // once to the backdrop the events bubble to rather than per window.
                backdropArea.addEventListener("transitionrun", onWindowTravelStart);
                backdropArea.addEventListener("transitionend", onWindowTravelEnd);
                backdropArea.addEventListener("transitioncancel", onWindowTravelEnd);
                // A window sliding into place as it comes on screen travels the same way.
                backdropArea.addEventListener("animationstart", onWindowTravelStart);
                backdropArea.addEventListener("animationend", onWindowTravelEnd);
                backdropArea.addEventListener("animationcancel", onWindowTravelEnd);
              },
              // The phone layout takes this area away: a watch left on it would read an element off the page.
              onremove: (removed: m.VnodeDOM) => {
                if (backdropArea !== removed.dom) return;
                wallpaperWatch?.stop();
                wallpaperWatch = null;
                backdropArea = null;
              },
            },
            [
              desktop === null
                ? emptyBackdrop(current)
                : m(Backdrop, {
                    store: current,
                    desktop,
                    placements,
                    focusedWindowId: focused,
                    selectedShortcutKey,
                    openMenuWindowId: openMenu?.kind === "window" ? openMenu.windowId : null,
                    floatingEntries: shownFloatingEntries,
                    isAvatarHeld: isAvatarHeldByPages || avatarFlight !== null,
                    avatarLandingCount,
                    avatarVisit: visitDrawing.avatar,
                    windowArrival: visitDrawing.window,
                    openEntryMenuWindowId: openMenu?.kind === "entry" ? openMenu.windowId : null,
                    sizeMenuTrigger,
                    onEntryClick,
                    isOverlayOpen: isShieldingOverlayOpen(),
                    isAppShareOffered: current.getIsEmbedderPresent() && isViewerOwner(),
                    onSelectShortcut: (key) => {
                      selectedShortcutKey = key;
                    },
                    onRunShortcut: (shortcut) => {
                      // A run from the keyboard has no press start, so the run itself ends the avatar's visit.
                      vnode.attrs.visit.interrupt();
                      void current.runShortcut(shortcut);
                    },
                    overview: overviewTiling === null ? null : overviewAttrs(current, desktop, overviewTiling),
                    letterbox: letterboxAttrs(current, viewing),
                    onWindowControl: (windowId, control, event) => onWindowControl(current, windowId, control, event),
                    onPagesHostCreated: (host) => startPagesLayer(current, host, vnode.attrs),
                  }),
              isLauncherOpen
                ? m(LauncherMenu, {
                    menu: launcher,
                    highlightIndex: launcherHighlightIndex(launcher.rows),
                    isApplePlatform: isApplePlatform(),
                    bottomOffsetPx: launcherFieldRise,
                    onRun: (row) => runLauncherRow(current, row),
                    onHighlight: (index) => {
                      launcherHighlight = index;
                    },
                  })
                : null,
            ],
          ),
          m(Taskbar, {
            entries: barEntries(state),
            openEntryMenuWindowId: openMenu?.kind === "entry" ? openMenu.windowId : null,
            launcher: {
              query: launcherQuery,
              isOpen: isLauncherOpen,
              isSending: current.isLauncherSending(),
              onOpen: () => current.openLauncher(),
              onClose: closeLauncher,
              onQuery: (query) => {
                launcherQuery = query;
                launcherHighlight = null;
              },
              onMoveHighlight: (delta) => {
                const { rows } = launcherMenu(current);
                launcherHighlight = moveHighlight(rows, launcherHighlightIndex(rows), delta);
              },
              onRunHighlight: () => runHighlightedRow(current),
              onRunSecondary: () => runSecondaryRow(current),
              onRise: (rise) => {
                launcherFieldRise = rise;
                // Told from the field's render hooks, where no redraw can run; m.redraw() would wait for the next
                // frame and paint one with the menu where the field was. A microtask runs once the render is over,
                // still before the browser paints, so the menu moves in the frame the field did.
                queueMicrotask(() => m.redraw.sync());
              },
            },
            overview: {
              isOpen: current.isOverviewOpen(),
              onToggle: () => {
                if (current.isOverviewOpen()) closeOverview();
                else current.openOverview();
              },
            },
            viewing,
            tray: {
              roster,
              viewer: getOwnParticipant(),
              now,
              hopping: current.getHopping(),
              ringed: current.viewedOwnerKeys(),
              isShareOffered: current.getIsEmbedderPresent(),
              avatar: state.avatar,
              workspaceName: state.workspaceName,
              isAgentAttending: pinnedChat !== null && pinnedChat.isFocused && !pinnedChat.isMinimized,
              isAvatarFloating: pinnedChat !== null && isEntryFloating(pinnedChat),
              onPersonClick: (entry) => {
                closeTrayCard();
                void current.mentionPerson(entry.handle);
              },
              onAgentClick: () => {
                closeTrayCard();
                void current.openAgentChat();
              },
              onAgentContextMenu: closeTrayCard,
              personCardTrigger: (entry) => trayCardTrigger({ kind: "person", key: entry.key }),
              agentCardTrigger: trayCardTrigger({ kind: "agent" }),
              resourceGauge: {
                view: currentResourceGauge(),
                isStale: isResourceGaugeStale(now.getTime()),
                onOpen: (resource) => openSystemMonitorOn(current, resource),
                onContextMenu: closeTrayCard,
                cardTrigger: trayCardTrigger({ kind: "resources" }),
              },
            },
            onEntryClick,
          }),
          m(BubbleLayer, {
            bubbles: current.getBubbles(),
            anchorOf: trayEntryRect,
            rosterEntry,
            onOpen: (speaker) => current.openBubble(speaker),
            onDismiss: (speaker) => current.dismissBubble(speaker),
          }),
          avatarFlight === null ? null : m(AvatarFlight, { ...avatarFlight, mood: state.avatar.status.mood }),

          m(Toasts, {
            toasts: current.toasts.current(),
            placementClass: "fixed bottom-[calc(var(--desk-taskbar-height)+var(--desk-toast-gap))]",
            onDismiss: (id) => current.toasts.dismiss(id),
            onHold: (id) => current.toasts.hold(id),
            onReportBug: current.reportBugAction(),
          }),
          menuRows === null ? null : menu.view(menuRows),
          wallpaperDialogDesktopId === null ? null : wallpaperDialogView(current, wallpaperDialogDesktopId),
          themeDialogDesktopId === null ? null : themeDialogView(current, themeDialogDesktopId),
          isKeyboardShortcutsDialogOpen ? keyboardShortcutsDialogView(current) : null,
          isResourceGaugeDialogOpen ? resourceGaugeDialogView(current) : null,
          replacedDesktopNotice(current),
          avatarChooser === null ? null : avatarChooserView(current, avatarChooser),
          tourCardView(current, vnode.attrs.tour),
          firstRunCover(current),
          // Viewing somebody else's desktop: their colour all the way round, the taskbar included (the
          // multiplayer spec, section 8.3); it runs into the chip at the bar's corner.
          viewing === null || viewed === null
            ? null
            : m("div", {
                "data-viewing-outline": viewed.id,
                class: "pointer-events-none absolute inset-0 z-floating border-(length:--desk-viewing-outline)",
                style: { borderColor: viewing.color },
              }),
        ],
      );
    },
  };
}

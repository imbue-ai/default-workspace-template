// @vitest-environment jsdom
/**
 * The desktop's root over the fake shell: what the App owns beyond the views it composes, the
 * document-level keyboard and pointer handling around the launcher and the menus.
 */
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import { tap } from "@imbue/workspace-ui/src/testing/tap";
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GestureListener, GestureSource } from "../gestures/pointerGestures";
import { ONLY_DESKTOP_REASON } from "../model/failures";
import type { AppRecord, DesktopShortcut } from "../model/records";
import { STANDARD_WINDOW_SETTINGS } from "../model/records";
import {
  AVATAR_FLIGHT_MS,
  SHELL_AGENT_WORKING,
  SHELL_AVATAR_FLIGHT,
  SHELL_AVATAR_FLIGHT_TAKEN,
  SHELL_AVATAR_HOLD,
  SHELL_FIRST_CONVERSATION_STEP,
  SHELL_START_TOUR,
  SHELL_SHOW_COACH_CARD,
} from "@imbue/workspace-ui/src/app_contract";
import { IMBUE_CHARACTER_DESIGN_ID } from "@imbue/workspace-ui/src/character/ImbueCharacter";
import { FOCUS_WATCH_INTERVAL_MS } from "../pages/livePages";
import { initEmbedderRelay, resetEmbedderRelayForTesting } from "../relay";
import { DesktopStore, LAUNCHER_SEND_BUDGET_MS } from "../store/DesktopStore";
import { TourController } from "../model/tour";
import type { AvatarVisit } from "../model/avatarVisit";
import { avatarVisitOf } from "../store/avatarVisitOf";
import { runTourAction } from "../store/tourActions";
import { VISIT_MS } from "../model/avatarVisit";
import { ONBOARDING_CHECKLIST_MESSAGE_TYPE } from "../model/tourCards";
import { resetPresenceForTesting, setOwnIdentityForTesting } from "../model/Presence";
import { applyResourceGauge, resetResourceGaugeForTesting, viewFromWire } from "../model/resourceGauge";
import { OWNER_KEY } from "../model/Roster";
import { FakeDesktopApi, FakeDesktopSocket, launchNotTaken, offerApps, settle } from "../testing/fakeShell";
import { FakeTourApi } from "../testing/fakeTour";
import {
  appRecord,
  chatLikeAppRecord,
  desktopRecord,
  launchPathRecord,
  placementRecord,
  screenAppRecord,
  themeCatalog,
  themeMetricsRecord,
  themeRecord,
  windowRecord,
} from "../testing/records";
import { readFailure } from "@imbue/workspace-ui/src/models/failure";
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import { AVATAR_DESIGN_PROMPT } from "./AvatarChooserDialog";
import { THEME_DESIGN_PROMPT } from "./ThemeChooserDialog";
import { App } from "./App";
import { FLOATING_CHARACTER_SELECTOR } from "./FloatingEntries";
import { enableThemingPrompt } from "./WindowMenu";

const CLIENT = "client-1";
const NO_LINK = { desktopId: null, open: null, launch: null };
let gestureListener: GestureListener | null = null;
const gestures: GestureSource = {
  attach: (_root, listener) => {
    gestureListener = listener;
    return () => undefined;
  },
};

let api: FakeDesktopApi;
let socket: FakeDesktopSocket;
let store: DesktopStore;
let tour: TourController;
let visit: AvatarVisit;
/** Every link the store opened outside the workspace, by where it went. */
let openedOutside: string[];
/** What the App passed on, each time, of whether any page says an agent is working in it. */
let pagesAgentWorking: boolean[] = [];
const notePagesAgentWorking = (isWorking: boolean): void => void pagesAgentWorking.push(isWorking);

function pressEscape(): void {
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  m.redraw.sync();
}

function rightClick(element: Element, init: MouseEventInit = {}): MouseEvent {
  const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 10, clientY: 10, ...init });
  element.dispatchEvent(event);
  m.redraw.sync();
  return event;
}

/** Right-click the bare backdrop and answer the menu row with the given key. */
function backdropMenuRow(key: string): HTMLElement | null {
  (document.querySelector(".shortcut-grid") as HTMLElement).dispatchEvent(
    new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 300, clientY: 200 }),
  );
  m.redraw.sync();
  return document.querySelector(`.backdrop-menu [data-menu-row="${key}"]`);
}

/** Long enough for a rest on a hover trigger to have opened its menu. */
async function waitOutTheRest(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 60));
  m.redraw.sync();
}

function menuRowKeys(): string[] {
  return Array.from(document.body.querySelectorAll('[data-menu-part="menu"] [data-menu-row]')).map(
    (row) => row.getAttribute("data-menu-row") ?? "",
  );
}

/** A fresh fake shell whose home desktop holds win-1 (pulled out when ``isDetached``) and any ``laterWindowIds``
 *  stacked in front of it, a store started over it (opened to show ``soloWindowId`` alone when given), and the
 *  App mounted over the store. */
async function mountApp(
  options: {
    isDetached?: boolean;
    soloWindowId?: string;
    laterWindowIds?: readonly string[];
    /** How many of the store's first theme catalog reads fail. */
    themeReadFailures?: number;
  } = {},
): Promise<void> {
  api = new FakeDesktopApi();
  api.themeReadFailures = options.themeReadFailures ?? 0;
  socket = new FakeDesktopSocket();
  openedOutside = [];
  pagesAgentWorking = [];
  const laterWindowIds = options.laterWindowIds ?? [];
  api.desktops = [
    desktopRecord("home", {
      windows: [
        windowRecord("win-1", "docs", "/a"),
        ...laterWindowIds.map((windowId) => windowRecord(windowId, "docs", `/${windowId}`)),
      ],
    }),
  ];
  api.writeLayout("home", CLIENT, {
    updated_at: null,
    placements: [
      placementRecord("win-1", { is_detached: options.isDetached === true }),
      ...laterWindowIds.map((windowId) => placementRecord(windowId)),
    ],
  });
  store = new DesktopStore({
    clientId: CLIENT,
    api,
    socket,
    metrics: themeMetricsRecord(),
    modes: { isPhone: false, isTouch: false },
    redraw: () => m.redraw(),
    reloadInterface: () => undefined,
    soloWindowId: options.soloWindowId ?? null,
    outsideLinks: {
      openInEmbedder: (url) => openedOutside.push(`embedder:${url}`),
      openInBrowser: (url) => openedOutside.push(`browser:${url}`),
      launchInSystemApp: (url) => openedOutside.push(`app:${url}`),
    },
  });
  await store.start(NO_LINK);
  socket.deliver().onAppsUpdated([appRecord("docs")]);
  visit = avatarVisitOf(
    store,
    () => true,
    () => m.redraw(),
  );
  tour = new TourController({
    api: new FakeTourApi({ isSeen: true }),
    highlightChrome: () => undefined,
    isAutoStartAllowed: () => false,
    isViewerOwner: () => true,
    redraw: () => m.redraw(),
  });
  mountView(() =>
    m(App, { store, gestures, tour, visit, notePagesAgentWorking, host: "127.0.0.1:8000", protocol: "http:" }),
  );
}

beforeEach(async () => {
  await mountApp();
});

afterEach(() => {
  unmountViews();
  vi.unstubAllGlobals();
  resetPresenceForTesting();
  gestureListener = null;
});

describe("the startup read", () => {
  /** A store over a fake shell whose startup read is held open (or refused with ``refusal``), with the App mounted
   *  over it before it answers. */
  async function mountBeforeTheRead(refusal: Error | null): Promise<() => void> {
    unmountViews();
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
    );
    api = new FakeDesktopApi();
    socket = new FakeDesktopSocket();
    api.desktops = [desktopRecord("home")];
    store = new DesktopStore({
      clientId: CLIENT,
      api,
      socket,
      metrics: themeMetricsRecord(),
      modes: { isPhone: false, isTouch: false },
      redraw: () => m.redraw(),
      reloadInterface: () => undefined,
    });
    const answer = refusal === null ? api.holdReads() : () => undefined;
    api.refusal = refusal;
    void store.start(NO_LINK);
    mountView(() =>
      m(App, { store, gestures, tour, visit, notePagesAgentWorking, host: "127.0.0.1:8000", protocol: "http:" }),
    );
    await settle();
    m.redraw.sync();
    return answer;
  }

  it("shows a spinner in the backdrop until it answers", async () => {
    const answer = await mountBeforeTheRead(null);
    expect(document.querySelector("[data-boot-spinner]")).not.toBeNull();
    expect(document.querySelector("[data-boot-notice]")).toBeNull();
    // The socket's desktops arriving first land nothing, so the spinner stays.
    socket.deliver().onDesktopsUpdated(api.desktops);
    m.redraw.sync();
    expect(document.querySelector("[data-boot-spinner]")).not.toBeNull();
    answer();
    await settle();
    m.redraw.sync();
    expect(document.querySelector("[data-boot-spinner]")).toBeNull();
    expect(store.getState().activeDesktopId).toBe("home");
  });

  it("shows the spinner over the shared failure state, with no button, while nothing answers it, and lands once a try does", async () => {
    await mountBeforeTheRead(
      new HttpError(readFailure({ status: 504, body: null, rawText: "Gateway Timeout", requestKind: "read" })),
    );
    const notice = document.querySelector("[data-boot-notice]") as HTMLElement;
    expect(notice.querySelector("[data-boot-spinner]")).not.toBeNull();
    expect(notice.querySelector(".failure-state-message")?.textContent).toBe(
      "The workspace is not responding right now. Trying again\u2026",
    );
    expect(notice.querySelector(".see-details pre")?.textContent).toBe("HTTP 504\nGateway Timeout");
    expect(notice.querySelectorAll("button")).toHaveLength(0);

    // The socket connecting is the workspace answering again: the read is tried at once.
    api.refusal = null;
    socket.deliver().onConnected();
    await settle();
    m.redraw.sync();
    expect(document.querySelector("[data-boot-notice]")).toBeNull();
    expect(store.getState().activeDesktopId).toBe("home");
  });
});

describe("an overview thumbnail's Delete", () => {
  function deleteRow(): HTMLElement {
    store.openOverview();
    m.redraw.sync();
    const thumbnail = document.querySelector('[data-overview-desktop="home"]') as HTMLElement;
    thumbnail.dispatchEvent(
      new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 30, clientY: 40 }),
    );
    m.redraw.sync();
    return document.body.querySelector('[data-menu-part="menu"] [data-menu-row="delete"]') as HTMLElement;
  }

  it("is disabled on the only desktop, saying why on hover, and asks nothing when pressed", () => {
    const row = deleteRow();
    expect(row.textContent).toBe("Delete desktop...");
    expect(row.getAttribute("aria-disabled")).toBe("true");
    expect(row.getAttribute("data-hover-tooltip")).toBe(ONLY_DESKTOP_REASON);
    row.click();
    expect(store.getOverviewDeletingId()).toBeNull();
  });

  it("asks to delete a desktop once there is another", () => {
    socket.deliver().onDesktopsUpdated([...api.desktops, desktopRecord("work")]);
    const row = deleteRow();
    expect(row.getAttribute("aria-disabled")).toBeNull();
    expect(row.getAttribute("data-hover-tooltip")).toBeNull();
    row.click();
    expect(store.getOverviewDeletingId()).toBe("home");
  });
});

describe("a floating entry drag", () => {
  const buddy = appRecord("buddy", { pin: { path: "/", style: "plain", scope: "linked", default_mode: "floating" } });

  /** A floating buddy entry on a 1000x800 backdrop, lifted at (10, 10): under jsdom every box measures as empty,
   *  so the grab offset is the press point itself and a move to (x, y) puts the box's corner at (x - 10, y - 10). */
  function beginDrag(): { listener: GestureListener; element: HTMLElement } {
    socket.deliver().onAppsUpdated([appRecord("docs"), buddy]);
    socket.deliver().onDesktopsUpdated([
      desktopRecord("home", {
        windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-9", "buddy", "/", { is_pinned: true })],
      }),
    ]);
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    const element = document.querySelector('[data-pinned-entry="buddy"][data-entry-mode="floating"]') as HTMLElement;
    const listener = gestureListener as GestureListener;
    listener.onBegin({ kind: "floating-entry", app: "buddy", element }, { x: 10, y: 10 }, { x: 10, y: 10 });
    return { listener, element };
  }

  it("paints the entry per move with no redraw, and a redraw then draws the same box", () => {
    const { listener, element } = beginDrag();
    expect(element.style.left).toBe("928px");
    listener.onMove({ kind: "floating-entry", app: "buddy", element }, { x: 110, y: 210 }, { x: 100, y: 200 });
    expect(element.style.left).toBe("100px");
    expect(element.style.top).toBe("200px");
    m.redraw.sync();
    expect(document.querySelector('[data-pinned-entry="buddy"]')).toBe(element);
    expect(element.style.left).toBe("100px");
    listener.onEnd({ kind: "floating-entry", app: "buddy", element }, { x: 110, y: 210 }, { x: 100, y: 200 });
    expect(element.style.left).toBe("100px");
    m.redraw.sync();
    expect(element.style.left).toBe("100px");
  });

  it("puts the entry back where it was when cancelled, before any redraw", () => {
    const { listener, element } = beginDrag();
    listener.onMove({ kind: "floating-entry", app: "buddy", element }, { x: 110, y: 210 }, { x: 100, y: 200 });
    expect(element.style.left).toBe("100px");
    listener.onCancel({ kind: "floating-entry", app: "buddy", element });
    expect(element.style.left).toBe("928px");
    m.redraw.sync();
    expect(element.style.left).toBe("928px");
  });
});

describe("a window drag", () => {
  const binding = { kind: "window-move", windowId: "win-1" } as const;

  /** Render win-1 on a 1000x800 backdrop and begin dragging it at (100, 60), with no redraw after the begin. */
  function beginDrag(): { listener: GestureListener; element: HTMLElement; preview: HTMLElement } {
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    const listener = gestureListener as GestureListener;
    const element = document.querySelector('[data-window-id="win-1"]') as HTMLElement;
    const preview = document.querySelector("[data-snap-preview]") as HTMLElement;
    listener.onBegin(binding, { x: 100, y: 60 }, { x: 100, y: 60 });
    return { listener, element, preview };
  }

  it("paints the window, and the snap preview, per move with no redraw, and saves on release", async () => {
    const { listener, element, preview } = beginDrag();
    expect(element.style.left).toBe("50px");
    expect(preview.style.display).toBe("none");
    // Straight onto the element, before any redraw could run (mithril's are asynchronous).
    listener.onMove(binding, { x: 150, y: 90 }, { x: 50, y: 30 });
    expect(element.style.left).toBe("100px");
    expect(element.style.top).toBe("78px");
    expect(preview.style.display).toBe("none");
    listener.onMove(binding, { x: 5, y: 400 }, { x: -95, y: 340 });
    expect(preview.style.display).toBe("");
    expect(preview.style.width).toBe("500px");
    // A redraw from any other cause renders the same thing the drag painted.
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')).toBe(element);
    expect(preview.style.display).toBe("");
    expect(preview.style.width).toBe("500px");
    listener.onEnd(binding, { x: 5, y: 400 }, { x: -95, y: 340 });
    m.redraw.sync();
    expect(element.getAttribute("data-window-state")).toBe("SNAPPED_LEFT");
    expect(preview.style.display).toBe("none");
  });

  // A render diffs against the last render, not the DOM, so the paint at the end or the cancel must put the
  // window and the preview right itself.
  it("puts the window back and hides the preview when cancelled, with no redraw in between", () => {
    const { listener, element, preview } = beginDrag();
    m.redraw.sync();
    listener.onMove(binding, { x: 5, y: 400 }, { x: -95, y: 340 });
    expect(element.style.left).not.toBe("50px");
    expect(preview.style.display).toBe("");
    listener.onCancel(binding);
    expect(element.style.left).toBe("50px");
    expect(preview.style.display).toBe("none");
    m.redraw.sync();
    expect(element.style.left).toBe("50px");
    expect(preview.style.display).toBe("none");
  });

  it("is cancelled by Escape, the window back where the drag began, and the pointer's release then ends nothing", async () => {
    const { listener, element, preview } = beginDrag();
    m.redraw.sync();
    listener.onMove(binding, { x: 5, y: 400 }, { x: -95, y: 340 });
    expect(element.style.left).not.toBe("50px");
    expect(preview.style.display).toBe("");
    pressEscape();
    expect(store.getGesture()).toBeNull();
    expect(element.style.left).toBe("50px");
    expect(preview.style.display).toBe("none");
    listener.onEnd(binding, { x: 5, y: 400 }, { x: -95, y: 340 });
    m.redraw.sync();
    expect(element.getAttribute("data-window-state")).toBe("NORMAL");
    expect(element.style.left).toBe("50px");
    await settle();
    expect(api.calls.filter((call) => call.startsWith("savePlacements"))).toEqual([]);
  });

  it("hides the preview on a snap release, with no redraw in between", () => {
    const { listener, preview } = beginDrag();
    m.redraw.sync();
    listener.onMove(binding, { x: 5, y: 400 }, { x: -95, y: 340 });
    expect(preview.style.display).toBe("");
    listener.onEnd(binding, { x: 5, y: 400 }, { x: -95, y: 340 });
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')?.getAttribute("data-window-state")).toBe("SNAPPED_LEFT");
    expect(preview.style.display).toBe("none");
  });

  // The press, not the begin: the pixels a press spends reaching the drag threshold are spent beside the
  // handle, and a page still live there takes the moves that would have crossed it.
  it("makes the pages inert from the press, and gives them back when the press ends", () => {
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    // Every box measures as empty under jsdom, and a page over a content box with no area is hidden rather
    // than laid out, which is the only step that writes the page's pointer events.
    const content = document.querySelector('[data-window-id="win-1"] [data-window-content]') as HTMLElement;
    content.getBoundingClientRect = () => ({ left: 100, top: 60, width: 500, height: 400 }) as DOMRect;
    m.redraw.sync();
    const page = document.querySelector('iframe[data-live-page="win-1"]')?.parentElement as HTMLElement;
    expect(page.style.pointerEvents).toBe("auto");
    const listener = gestureListener as GestureListener;
    listener.onPressStart(binding);
    expect(page.style.pointerEvents).toBe("none");
    listener.onPressEnd(binding);
    expect(page.style.pointerEvents).toBe("auto");
  });

  it("takes the document's focus back from a page on a press elsewhere, and leaves it on a press of its own window", () => {
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    const content = document.querySelector('[data-window-id="win-1"] [data-window-content]') as HTMLElement;
    content.getBoundingClientRect = () => ({ left: 100, top: 60, width: 500, height: 400 }) as DOMRect;
    m.redraw.sync();
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    frame.focus();
    expect(document.activeElement).toBe(frame);
    const listener = gestureListener as GestureListener;
    listener.onPressStart(binding);
    expect(document.activeElement).toBe(frame);
    listener.onPressEnd(binding);
    listener.onPressStart({ kind: "shortcut", app: "docs", launch: "open" });
    expect(document.activeElement).toBe(document.querySelector(".live-pages"));
    listener.onPressEnd({ kind: "shortcut", app: "docs", launch: "open" });
  });

  // The chrome's release ends the gesture with no release the pointer source sees (its events stop at the chrome
  // window's edge), so the redraw must settle the hidden window itself: a return before the cursor is back over
  // the shell would otherwise show a window whose page stays marked as out.
  it("shows the page of a window the chrome released out and then returned, with no pointer release seen", async () => {
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    const measureContent = (): void => {
      const content = document.querySelector('[data-window-id="win-1"] [data-window-content]') as HTMLElement | null;
      if (content !== null) {
        content.getBoundingClientRect = () => ({ left: 100, top: 60, width: 500, height: 400 }) as DOMRect;
      }
    };
    const pageOf = (): HTMLElement =>
      document.querySelector('iframe[data-live-page="win-1"]')?.parentElement as HTMLElement;
    measureContent();
    m.redraw.sync();
    expect(pageOf().style.visibility).toBe("");
    store.setCanPopOut(true);
    const listener = gestureListener as GestureListener;
    listener.onBegin(binding, { x: 100, y: 60 }, { x: 100, y: 60 });
    store.setTearOut("win-1", "out");
    m.redraw.sync();
    expect(pageOf().style.visibility).toBe("hidden");
    store.setTearOut("win-1", "released");
    m.redraw.sync();
    expect(store.getGesture()).toBeNull();
    await store.reattachWindow("win-1", null);
    m.redraw.sync();
    measureContent();
    m.redraw.sync();
    expect(pageOf().style.visibility).toBe("");
  });

  it("turns window motion off for the press and back on when it ends", () => {
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    const listener = gestureListener as GestureListener;
    expect(document.querySelector("[data-window-motion]")).toBeNull();
    listener.onPressStart(binding);
    expect(document.querySelector('[data-window-motion="off"]')).not.toBeNull();
    listener.onPressEnd(binding);
    expect(document.querySelector("[data-window-motion]")).toBeNull();
  });
});

// jsdom raises no transition events of its own, so each travel is driven by hand here.
describe("a window's travel", () => {
  let root: HTMLElement;
  let page: HTMLElement;
  let travelled = { left: 100, top: 60, width: 500, height: 400 };

  /** Where the travelling chrome's content box measures from here on. */
  function travelTo(left: number): void {
    travelled = { ...travelled, left };
  }

  /** Two frames: one for the follow to run in, one for what it wrote to be readable. */
  function twoFrames(frame: typeof requestAnimationFrame = requestAnimationFrame): Promise<unknown> {
    return new Promise((resolve) => frame(() => frame(resolve)));
  }

  beforeEach(() => {
    travelled = { left: 100, top: 60, width: 500, height: 400 };
    store.setBackdropSize({ width: 1000, height: 800 });
    root = document.querySelector('[data-window-id="win-1"]') as HTMLElement;
    const content = root.querySelector("[data-window-content]") as HTMLElement;
    content.getBoundingClientRect = () => travelled as DOMRect;
    m.redraw.sync();
    page = document.querySelector('iframe[data-live-page="win-1"]')?.parentElement as HTMLElement;
  });

  it("re-places a travelling window's page every frame, and once more where the window landed", async () => {
    expect(page.style.left).toBe("100px");

    // One transition per property the move changes; the travel is over when the last of them ends.
    root.dispatchEvent(new Event("transitionrun", { bubbles: true }));
    root.dispatchEvent(new Event("transitionrun", { bubbles: true }));
    travelTo(300);
    await twoFrames();
    expect(page.style.left).toBe("300px");

    root.dispatchEvent(new Event("transitionend", { bubbles: true }));
    travelTo(500);
    await twoFrames();
    expect(page.style.left).toBe("500px");

    travelTo(640);
    root.dispatchEvent(new Event("transitionend", { bubbles: true }));
    expect(page.style.left).toBe("640px");

    // The stop is asserted on the loop rather than on where the page sits: a redraw lays every page over
    // its window too, so a page that has not moved proves nothing. One frame is still scheduled when the
    // last property ends; the frame after it finds nothing left.
    const frame = requestAnimationFrame.bind(globalThis);
    await twoFrames(frame);
    const scheduled = vi.spyOn(globalThis, "requestAnimationFrame");
    await twoFrames(frame);
    expect(scheduled).not.toHaveBeenCalled();
    scheduled.mockRestore();
  });

  it("gives up on a window whose chrome leaves the desktop before it lands", async () => {
    const frame = requestAnimationFrame.bind(globalThis);
    root.dispatchEvent(new Event("transitionrun", { bubbles: true }));
    travelTo(300);
    await twoFrames(frame);
    expect(page.style.left).toBe("300px");

    const scheduled = vi.spyOn(globalThis, "requestAnimationFrame");
    // Out of the document, where the cancelled transition raises its event where the backdrop cannot
    // hear it: the follow's own frame is what has to notice.
    root.remove();
    await twoFrames(frame);

    expect(scheduled).not.toHaveBeenCalled();
    scheduled.mockRestore();
  });

  it("covers a page once the window travelling over it lands, when another window's travel ends by leaving", async () => {
    unmountViews();
    await mountApp({ laterWindowIds: ["win-2", "win-3"] });
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    const chromeOf = (windowId: string): HTMLElement =>
      document.querySelector(`[data-window-id="${windowId}"]`) as HTMLElement;
    const measure = (element: Element, box: { left: number; top: number; width: number; height: number }): void => {
      element.getBoundingClientRect = () => box as DOMRect;
    };
    // Both win-1 and win-2 sit at the first cascade frame of the 1000x800 backdrop, but win-2 is still drawn on
    // its way there from the bottom right.
    measure(chromeOf("win-1"), { left: 50, top: 48, width: 600, height: 560 });
    for (const windowId of ["win-1", "win-2"]) {
      measure(chromeOf(windowId).querySelector("[data-window-content]") as Element, {
        left: 50,
        top: 84,
        width: 600,
        height: 524,
      });
    }
    measure(chromeOf("win-2"), { left: 600, top: 450, width: 400, height: 350 });
    m.redraw.sync();
    const frame = requestAnimationFrame.bind(globalThis);
    await twoFrames(frame);
    const coveredPage = document.querySelector('iframe[data-live-page="win-1"]')?.parentElement as HTMLElement;
    expect(coveredPage.style.visibility).toBe("");

    const leaving = chromeOf("win-3");
    leaving.dispatchEvent(new Event("transitionrun", { bubbles: true }));
    chromeOf("win-2").dispatchEvent(new Event("transitionrun", { bubbles: true }));
    measure(chromeOf("win-2"), { left: 50, top: 48, width: 600, height: 560 });
    chromeOf("win-2").dispatchEvent(new Event("transitionend", { bubbles: true }));
    // Out of the document mid-travel, the way a window closed while travelling leaves: its travel ends in the
    // follow's frame rather than with an event, and that is when nothing is travelling any more.
    leaving.remove();
    await twoFrames(frame);
    expect(coveredPage.style.visibility).toBe("hidden");
  });
});

describe("Escape", () => {
  it("closes the launcher, unless a dialog is up over it, which takes the Escape itself", () => {
    store.openLauncher();
    m.redraw.sync();
    expect(document.querySelector("[data-launcher-overlay]")).not.toBeNull();

    const modal = document.createElement("div");
    modal.className = "modal-overlay";
    document.body.appendChild(modal);
    pressEscape();
    expect(store.isLauncherOpen()).toBe(true);

    modal.remove();
    pressEscape();
    expect(store.isLauncherOpen()).toBe(false);
    expect(document.querySelector("[data-launcher-overlay]")).toBeNull();
  });

  it("closes a menu opened over the launcher (the backdrop's, by a right-click that leaves the launcher) before the launcher", () => {
    store.openLauncher();
    m.redraw.sync();
    // Cancelable, as a browser's is: the backdrop's handler takes it, so the element menu's document listener
    // (which yields to a handled event) does not open the element menu over it.
    (document.querySelector(".shortcut-grid") as HTMLElement).dispatchEvent(
      new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 300, clientY: 200 }),
    );
    m.redraw.sync();
    expect(document.querySelector(".backdrop-menu")).not.toBeNull();
    pressEscape();
    expect(document.querySelector(".backdrop-menu")).toBeNull();
    expect(store.isLauncherOpen()).toBe(true);
    pressEscape();
    expect(store.isLauncherOpen()).toBe(false);
  });

  it("offers the overview on the backdrop's menu except while viewing somebody else's desktop", async () => {
    setOwnIdentityForTesting({ owner: true, user_id: null, email: null, participant: "owner" });
    socket.deliver().onDesktopsUpdated([...api.desktops, desktopRecord("alice", { owner: "user:user-alice-0001" })]);
    expect(backdropMenuRow("show-all-desktops")?.getAttribute("aria-disabled")).toBeNull();
    pressEscape();
    await store.switchDesktop("alice");
    m.redraw.sync();
    expect(backdropMenuRow("show-all-desktops")?.getAttribute("aria-disabled")).toBe("true");
    pressEscape();
  });

  it("draws a viewed desktop on a stage at its owner's size, scaled and centred, in a band of their colour", async () => {
    setOwnIdentityForTesting({ owner: true, user_id: null, email: null, participant: "owner" });
    socket.deliver().onDesktopsUpdated([...api.desktops, desktopRecord("alice", { owner: "user:user-alice-0001" })]);
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    const stage = (): HTMLElement => document.querySelector(".desktop-stage") as HTMLElement;
    const host = document.querySelector(".live-pages") as HTMLElement;
    expect(stage().hasAttribute("data-viewing-letterbox")).toBe(false);
    expect([stage().style.width, stage().style.transform]).toEqual(["100%", ""]);
    expect(stage().classList.contains("overflow-clip")).toBe(false);

    // Alice's client arranged her desktop on 2000x1000: here it is drawn at half size, centred top to bottom.
    api.ownerViewport = { width: 2000, height: 1000 };
    await store.switchDesktop("alice");
    m.redraw.sync();
    expect(stage().getAttribute("data-viewing-letterbox")).toBe("0.5");
    expect([stage().style.width, stage().style.height]).toEqual(["2000px", "1000px"]);
    expect(stage().style.transform).toBe("translate(0px, 150px) scale(0.5)");
    expect(stage().style.transformOrigin).toBe("top left");
    // The stage clips as her backdrop does, so a window of hers that hangs off it stays out of the band.
    expect(stage().classList.contains("overflow-clip")).toBe(true);
    // The pages' host is the same element, on the stage: no page was reloaded by the letterbox.
    expect(document.querySelector(".live-pages")).toBe(host);
    expect(stage().contains(host)).toBe(true);
    // The band around the stage is the backdrop's own ground; the floating entries stay outside the stage.
    const backdrop = document.querySelector(".backdrop") as HTMLElement;
    expect(backdrop.getAttribute("style") ?? "").toMatch(/color-mix\(in srgb, \S+ 12%, var\(--color-surface\)\)/);
    expect(stage().querySelector(".floating-entries, [data-pinned-entry]")).toBeNull();

    // Stop viewing: the stage is the whole backdrop again.
    await store.stopViewing();
    m.redraw.sync();
    expect(stage().hasAttribute("data-viewing-letterbox")).toBe(false);
    expect([stage().style.width, stage().style.transform]).toEqual(["100%", ""]);
    expect(stage().classList.contains("overflow-clip")).toBe(false);
    expect(document.querySelector(".live-pages")).toBe(host);
  });

  it("closes the overview before the launcher", () => {
    store.openLauncher();
    store.openOverview();
    m.redraw.sync();
    expect(document.querySelector("[data-overview]")).not.toBeNull();
    pressEscape();
    expect(store.isOverviewOpen()).toBe(false);
    expect(store.isLauncherOpen()).toBe(true);
  });
});

/** The shield over the focused window's content, which is there only while a menu or the launcher is open. */
function focusedShield(): HTMLElement | null {
  return document.querySelector('[data-window-id="win-1"][data-focused="true"] [data-window-shield]');
}

function pressOn(element: HTMLElement): void {
  element.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  m.redraw.sync();
}

// The pinned app declares a launch path taking a draft, so a draft (the avatar chooser's prompt, an element
// reference) is launched into this client's view of its window.
const buddy = appRecord("buddy", {
  pin: { path: "/", style: "avatar", scope: "linked", default_mode: "bar" },
  launch_paths: [
    launchPathRecord({
      id: "draft",
      path: "/api/intake",
      method: "POST",
      params: ["message"],
      presets: { is_draft: "true" },
      draft_param: "message",
    }),
  ],
});

/** The desktop with buddy's pinned window, its entry in the bar in the avatar style; answers the entry. */
function pinnedEntry(...apps: readonly ReturnType<typeof appRecord>[]): HTMLElement {
  offerApps(api, socket, [appRecord("docs"), buddy, ...apps]);
  api.postLaunchAnswer = "/?chat=agent-1";
  api.desktops = [
    desktopRecord("home", {
      windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-9", "buddy", "/", { is_pinned: true })],
    }),
  ];
  socket.deliver().onDesktopsUpdated(api.desktops);
  m.redraw.sync();
  return document.querySelector('[data-taskbar-entry="win-9"]') as HTMLElement;
}

describe("the avatar chooser", () => {
  function openEntryMenuRow(entry: HTMLElement, key: string): void {
    entry.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 10, clientY: 10 }));
    m.redraw.sync();
    (document.querySelector(`[data-menu-row="${key}"]`) as HTMLElement).click();
    m.redraw.sync();
  }

  it("routes the entry menu's float row and the chooser's Design your own... to the store", async () => {
    const entry = pinnedEntry();
    openEntryMenuRow(entry, "change-avatar");
    await settle();
    m.redraw.sync();
    (document.querySelector(".avatar-design-own") as HTMLElement).click();
    m.redraw.sync();
    expect(document.querySelector("[data-avatar-chooser]")).toBeNull();
    await settle();
    expect(api.calls).toContain(
      `launch:home:buddy:draft:${JSON.stringify({ message: AVATAR_DESIGN_PROMPT })}:window:win-9:without-page`,
    );
    expect(api.calls).toContain(`reportWindowLocation:home:win-9:${CLIENT}:/?chat=agent-1:`);
    expect(api.calls.some((call) => call.startsWith("openWindow:"))).toBe(false);

    openEntryMenuRow(entry, "float");
    await settle();
    expect(api.calls).toContain("setEntryPresentation:client-1:buddy:floating:avatar:-");
  });

  it("opens from the pinned entry's menu, and stays closed when dismissed before the catalog answered", async () => {
    const entry = pinnedEntry();
    const answerCatalog = api.holdReads();
    openEntryMenuRow(entry, "change-avatar");
    expect(document.querySelector("[data-avatar-chooser]")).not.toBeNull();
    expect(document.querySelector("[data-avatar-chooser] [role='status']")).not.toBeNull();

    (document.querySelector(".avatar-chooser-done") as HTMLElement).click();
    m.redraw.sync();
    expect(document.querySelector("[data-avatar-chooser]")).toBeNull();
    answerCatalog();
    await settle();
    m.redraw.sync();
    expect(document.querySelector("[data-avatar-chooser]")).toBeNull();
  });
});

describe("the window menu's Theming submenu", () => {
  it("drafts Enable theming into the main chat, not the chat on screen", async () => {
    offerApps(api, socket, [appRecord("docs", { theming: "unthemed" }), buddy]);
    api.postLaunchAnswer = "/?chat=agent-1";
    api.desktops = [
      desktopRecord("home", {
        windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-9", "buddy", "/", { is_pinned: true })],
      }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    m.redraw.sync();

    (document.querySelector('[data-window-control="menu"]') as HTMLElement).click();
    m.redraw.sync();
    (document.querySelector('[data-menu-row="theme"]') as HTMLElement).click();
    m.redraw.sync();
    const enable = document.querySelector('[data-menu-row="theme-enable"]') as HTMLElement;
    enable.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    enable.click();
    await settle();

    expect(api.calls).toContain(
      `launch:home:buddy:draft:${JSON.stringify({ message: enableThemingPrompt("Docs") })}:window:win-9:without-page`,
    );
  });
});

describe("a window whose app cannot maximize", () => {
  function entryMenuRowKeys(): string[] {
    const entry = document.querySelector('[data-taskbar-entry="win-1"]') as HTMLElement;
    entry.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 10, clientY: 10 }));
    m.redraw.sync();
    const keys = menuRowKeys();
    pressEscape();
    return keys;
  }

  it("offers no Maximize from its taskbar entry, and no Move and resize or Fullscreen from its window menu", () => {
    socket
      .deliver()
      .onAppsUpdated([appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, can_maximize: false } })]);
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')?.getAttribute("data-title-bar")).toBe("standard");

    expect(entryMenuRowKeys()).toContain("minimize");
    expect(entryMenuRowKeys()).not.toContain("maximize");

    (document.querySelector('[data-window-id="win-1"] [data-window-control="menu"]') as HTMLElement).click();
    m.redraw.sync();
    expect(menuRowKeys()).toContain("close");
    expect(menuRowKeys()).not.toContain("size");
    expect(menuRowKeys()).not.toContain("fullscreen");
  });

  it("offers them all under the compact title bar when the app can maximize, from a long press", () => {
    socket
      .deliver()
      .onAppsUpdated([appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "compact" } })]);
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')?.getAttribute("data-title-bar")).toBe("compact");

    expect(entryMenuRowKeys()).toContain("maximize");

    (gestureListener as GestureListener).onLongPress({ kind: "window-move", windowId: "win-1" }, { x: 100, y: 60 });
    m.redraw.sync();
    expect(menuRowKeys()).toContain("size");
    expect(menuRowKeys()).toContain("fullscreen");
  });
});

describe("sharing a window's app", () => {
  const GUEST = {
    owner: false,
    user_id: "user-alice-0001",
    email: "alice@example.com",
    participant: "user:user-alice-0001",
  };

  function titleBarShare(): HTMLElement | null {
    return document.querySelector('[data-window-id="win-1"] [data-window-control="share"]');
  }

  /** Open win-1's window menu and answer its Share row. */
  function windowMenuShare(): HTMLElement | null {
    (document.querySelector('[data-window-id="win-1"] [data-window-control="menu"]') as HTMLElement).click();
    m.redraw.sync();
    return document.querySelector('[data-menu-row="share"]');
  }

  /** Stand a spy in as the chrome framing the page, which is where a message to the embedder goes. */
  function framedUnderChrome(): { postMessage: ReturnType<typeof vi.fn> } {
    const chrome = { postMessage: vi.fn() };
    Object.defineProperty(window, "parent", { value: chrome, configurable: true });
    return chrome;
  }

  // A backdrop of a real size, so the window is one whose title leaves Share room.
  beforeEach(() => {
    store.setBackdropSize({ width: 1000, height: 800 });
  });

  afterEach(() => {
    Object.defineProperty(window, "parent", { value: window, configurable: true });
  });

  it("offers Share in the title bar once a chrome has said what it can do, and asks it for the app's share settings", () => {
    m.redraw.sync();
    expect(titleBarShare()).toBeNull();

    store.setEmbedderPresent(true);
    m.redraw.sync();
    const chrome = framedUnderChrome();
    (titleBarShare() as HTMLElement).click();

    expect(chrome.postMessage.mock.calls).toEqual([[{ type: "minds:open-share-settings", serviceName: "docs" }, "*"]]);
  });

  it("offers the title bar's Share to the workspace's owner alone", () => {
    store.setEmbedderPresent(true);
    // The guest's own desktop, so the window is theirs to focus and its bar draws its actions.
    api.desktops = [
      desktopRecord("home", { owner: GUEST.participant, windows: [windowRecord("win-1", "docs", "/a")] }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    setOwnIdentityForTesting(GUEST);
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"] [data-window-control="refresh"]')).not.toBeNull();
    expect(titleBarShare()).toBeNull();

    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] })];
    socket.deliver().onDesktopsUpdated(api.desktops);
    setOwnIdentityForTesting({ ...GUEST, owner: true });
    m.redraw.sync();
    expect(titleBarShare()).not.toBeNull();
  });

  it("offers Share in the title bar and the window menu for a critical app, and sends the app's name from the menu", () => {
    offerApps(api, socket, [appRecord("docs", { critical: true })]);
    store.setEmbedderPresent(true);
    m.redraw.sync();
    expect(titleBarShare()).not.toBeNull();

    const chrome = framedUnderChrome();
    const row = windowMenuShare() as HTMLElement;
    row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    row.click();

    expect(chrome.postMessage.mock.calls).toEqual([[{ type: "minds:open-share-settings", serviceName: "docs" }, "*"]]);
  });

  it("offers Share in the window menu alone for an app that is part of the workspace itself", () => {
    offerApps(api, socket, [appRecord("docs", { system: true })]);
    store.setEmbedderPresent(true);
    m.redraw.sync();
    expect(titleBarShare()).toBeNull();

    const chrome = framedUnderChrome();
    const row = windowMenuShare() as HTMLElement;
    row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    row.click();

    expect(chrome.postMessage.mock.calls).toEqual([[{ type: "minds:open-share-settings", serviceName: "docs" }, "*"]]);
  });

  it("offers Share in neither the title bar nor the window menu for an internal app", () => {
    offerApps(api, socket, [appRecord("docs", { internal: true })]);
    store.setEmbedderPresent(true);
    m.redraw.sync();

    expect(titleBarShare()).toBeNull();
    expect(windowMenuShare()).toBeNull();
    expect(document.querySelector('[data-menu-row="close"]')).not.toBeNull();
  });

  it("offers Share on the phone's window menu by the same rule, under a chrome", () => {
    const openPhoneWindowMenu = (): void => {
      store.openPhoneSheet("windows");
      m.redraw.sync();
      (document.querySelector('[data-phone-window-menu="win-1"]') as HTMLElement).click();
      m.redraw.sync();
    };
    offerApps(api, socket, [appRecord("docs", { critical: true })]);
    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    openPhoneWindowMenu();
    // No chrome frames the page, so there is nowhere to share from.
    expect(document.querySelector('.phone-window-menu [data-menu-row="refresh"]')).not.toBeNull();
    expect(document.querySelector('.phone-window-menu [data-menu-row="share"]')).toBeNull();
    pressEscape();

    const chrome = framedUnderChrome();
    openPhoneWindowMenu();
    const row = document.querySelector('.phone-window-menu [data-menu-row="share"]') as HTMLElement;
    row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    row.click();
    expect(chrome.postMessage.mock.calls).toEqual([[{ type: "minds:open-share-settings", serviceName: "docs" }, "*"]]);
    pressEscape();

    offerApps(api, socket, [appRecord("docs", { internal: true })]);
    m.redraw.sync();
    openPhoneWindowMenu();
    expect(document.querySelector('.phone-window-menu [data-menu-row="refresh"]')).not.toBeNull();
    expect(document.querySelector('.phone-window-menu [data-menu-row="share"]')).toBeNull();
  });
});

describe("the element menu", () => {
  function menuRowKeys(): string[] {
    return Array.from(document.body.querySelectorAll('[data-menu-part="menu"] [data-menu-row]')).map(
      (row) => row.getAttribute("data-menu-row") ?? "",
    );
  }

  /** The tray's resource gauge, its bars always shown, as the shell draws it once the gauge has arrived. */
  function showResourceGauge(): HTMLElement {
    applyResourceGauge(viewFromWire({ settings: { visibility: "always" } }), () => m.redraw());
    m.redraw.sync();
    return document.querySelector("[data-resource-gauge]") as HTMLElement;
  }

  afterEach(() => {
    resetResourceGaugeForTesting();
  });

  it("where the desktop app draws a native menu, still opens an entry's own menu, and leaves a Shift right-click to the app", () => {
    store.setDrawsContextMenus(true);
    m.redraw.sync();
    const entry = document.querySelector('[data-taskbar-entry="win-1"]') as Element;
    expect(rightClick(entry).defaultPrevented).toBe(true);
    expect(menuRowKeys().slice(0, 2)).toEqual(["minimize", "maximize"]);
    expect(menuRowKeys().slice(-3)).toEqual(["copy-reference", "explain-element", "modify-element"]);
    pressEscape();
    expect(rightClick(entry, { shiftKey: true }).defaultPrevented).toBe(false);
    expect(document.body.querySelector('[data-menu-part="menu"]')).toBeNull();
  });

  it("opens over the shell's own chrome on a right-click the views leave alone, with the reference rows", () => {
    const area = document.querySelector("[data-backdrop-area]") as HTMLElement;
    const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 30, clientY: 40 });
    area.dispatchEvent(event);
    m.redraw.sync();
    expect(event.defaultPrevented).toBe(true);
    expect(document.body.querySelector(".element-menu")).not.toBeNull();
    expect(menuRowKeys()).toEqual(["copy-reference", "explain-element", "modify-element"]);
    pressEscape();
    expect(document.body.querySelector('[data-menu-part="menu"]')).toBeNull();
  });

  it("opens a chrome link to a local address inside the workspace, and an external one in the browser", async () => {
    const area = document.querySelector("[data-backdrop-area]") as HTMLElement;
    for (const href of ["http://localhost:3000/preview", "https://example.com/help"]) {
      const anchor = document.createElement("a");
      anchor.href = href;
      anchor.textContent = href;
      area.append(anchor);
      anchor.dispatchEvent(
        new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 30, clientY: 40 }),
      );
      m.redraw.sync();
      (document.querySelector('[data-menu-row="open-link"]') as HTMLElement).click();
      await settle();
      anchor.remove();
    }
    expect(api.relayedMessages).toEqual([
      {
        type: "open:url",
        clientId: CLIENT,
        payload: { url: "http://localhost:3000/preview" },
        sender: "system_interface",
      },
    ]);
    expect(openedOutside).toEqual(["browser:https://example.com/help"]);
  });

  it("stays closed for a right-click on a window's shield, which is the press that closes the launcher", () => {
    store.openLauncher();
    m.redraw.sync();
    const shield = focusedShield() as HTMLElement;
    expect(shield).not.toBeNull();
    shield.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 30, clientY: 40 });
    shield.dispatchEvent(event);
    m.redraw.sync();
    expect(store.isLauncherOpen()).toBe(false);
    expect(event.defaultPrevented).toBe(true);
    expect(document.body.querySelector(".element-menu")).toBeNull();
  });

  it("ends an overview thumbnail's menu with the reference rows, after its own rename and delete rows", () => {
    store.openOverview();
    m.redraw.sync();
    const thumbnail = document.querySelector('[data-overview-desktop="home"]') as HTMLElement;
    thumbnail.dispatchEvent(
      new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 30, clientY: 40 }),
    );
    m.redraw.sync();
    const keys = menuRowKeys();
    expect(keys.slice(0, 2)).toEqual(["rename", "delete"]);
    expect(keys.slice(-3)).toEqual(["copy-reference", "explain-element", "modify-element"]);
    pressEscape();
    expect(document.body.querySelector('[data-menu-part="menu"]')).toBeNull();
  });

  it("leads the tray agent's menu with its own rows, then the reference rows, and floats the avatar from it", async () => {
    pinnedEntry();
    const agent = document.querySelector("[data-tray-agent]") as HTMLElement;
    rightClick(agent);
    const keys = menuRowKeys();
    expect(keys.slice(0, 2)).toEqual(["change-avatar", "float"]);
    expect(keys.slice(-3)).toEqual(["copy-reference", "explain-element", "modify-element"]);
    (document.querySelector('[data-menu-row="float"]') as HTMLElement).click();
    await settle();
    expect(api.calls).toContain("setEntryPresentation:client-1:buddy:floating:avatar:-");
  });

  it("leads the resource gauge's menu with its settings row, then the reference rows, and opens the settings", () => {
    expect(rightClick(showResourceGauge()).defaultPrevented).toBe(true);
    const keys = menuRowKeys();
    expect(keys[0]).toBe("resource-gauge-settings");
    expect(keys.slice(-3)).toEqual(["copy-reference", "explain-element", "modify-element"]);
    (document.querySelector('[data-menu-row="resource-gauge-settings"]') as HTMLElement).click();
    m.redraw.sync();
    expect(document.querySelector("[data-resource-gauge-dialog]")).not.toBeNull();
  });

  it("gives a guest's right-click on the resource gauge the element menu alone, with no settings row", async () => {
    setOwnIdentityForTesting({
      owner: false,
      user_id: "user-alice-0001",
      email: "alice@example.com",
      participant: "user:user-alice-0001",
    });
    // On a desktop of her own, where the tray (and the gauge in it) shows in place of the viewing chip.
    socket.deliver().onDesktopsUpdated([...api.desktops, desktopRecord("alice", { owner: "user:user-alice-0001" })]);
    await store.switchDesktop("alice");
    expect(rightClick(showResourceGauge()).defaultPrevented).toBe(true);
    const keys = menuRowKeys();
    expect(keys).not.toContain("resource-gauge-settings");
    expect(keys.slice(-3)).toEqual(["copy-reference", "explain-element", "modify-element"]);
  });

  it("ends a taskbar entry's menu with the reference rows, and drafts the reference through the store", async () => {
    pinnedEntry();
    const entry = document.querySelector('[data-taskbar-entry="win-1"]') as HTMLElement;
    entry.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 10, clientY: 10 }));
    m.redraw.sync();
    const keys = menuRowKeys();
    expect(keys.slice(-3)).toEqual(["copy-reference", "explain-element", "modify-element"]);
    expect(keys).toContain("close");
    (document.querySelector('[data-menu-row="explain-element"]') as HTMLElement).click();
    await settle();
    const launch = api.calls.find((call) => call.startsWith("launch:home:buddy:draft:")) ?? "";
    expect(launch).toContain("Explain what I attached in REF-");
    expect(launch).toContain('\\"window_id\\":null');
    expect(launch).toContain('\\"data-taskbar-entry\\":\\"win-1\\"');
    expect(launch).toContain('\\"app\\":\\"system_interface\\"');
    expect(launch.endsWith(":window:win-9")).toBe(true);
  });
});

/** Open the theme chooser from the backdrop's context menu. */
function openThemeChooser(): void {
  const row = backdropMenuRow("change-theme") as HTMLElement;
  row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  row.click();
  m.redraw.sync();
}

describe("the theme chooser's Make your own...", () => {
  it("closes the dialog and drafts the theme prompt into the pinned window's chat", async () => {
    pinnedEntry();
    openThemeChooser();
    (document.querySelector("[data-make-theme]") as HTMLElement).click();
    m.redraw.sync();
    expect(document.querySelector("[data-theme-chooser]")).toBeNull();
    await settle();
    expect(api.calls).toContain(
      `launch:home:buddy:draft:${JSON.stringify({ message: THEME_DESIGN_PROMPT })}:window:win-9`,
    );
  });
});

describe("the theme chooser", () => {
  beforeEach(() => {
    api.themeCatalog = themeCatalog(themeRecord("paper"), themeRecord("ink"));
    socket.deliver().onThemesChanged(api.themeCatalog);
  });

  async function saveTheme(theme: string | null, isWorkspaceDefault: boolean): Promise<void> {
    openThemeChooser();
    if (theme !== null) {
      (document.querySelector(`[data-theme="${theme}"]`) as HTMLButtonElement).click();
      m.redraw.sync();
    }
    if (isWorkspaceDefault) {
      const asDefault = document.querySelector("[data-theme-as-workspace-default]") as HTMLInputElement;
      asDefault.checked = true;
      asDefault.dispatchEvent(new Event("change", { bubbles: true }));
    }
    (document.querySelector(".theme-chooser-save") as HTMLButtonElement).click();
    await settle();
  }

  const themeCalls = (): string[] => api.calls.filter((call) => /^set(Desktop|Default)Theme/.test(call));

  it("saves a desktop's own theme, a workspace default in its place, and nothing when unchanged", async () => {
    await saveTheme("paper", false);
    expect(themeCalls()).toEqual(["setDesktopTheme:home:paper"]);

    await saveTheme("ink", true);
    expect(themeCalls()).toEqual(["setDesktopTheme:home:paper", "setDefaultTheme:ink", "setDesktopTheme:home:null"]);

    await saveTheme(null, false);
    expect(themeCalls()).toHaveLength(3);
  });
});

describe("the keyboard shortcuts dialog", () => {
  const CATALOG = {
    apps: [
      {
        app: "system_interface",
        display_name: "Workspace",
        actions: [
          {
            id: "launcher-secondary-send",
            label: "Launcher: send the typed text to a chosen chat",
            default_chords: ["ctrl+enter", "meta+enter"],
            chords: ["ctrl+enter", "meta+enter"],
            source: "default",
          },
        ],
      },
    ],
    is_owner: true,
    can_save_everywhere: false,
    has_pending_permission: false,
    unsent: [],
  };

  beforeEach(() => {
    // The section reads the catalog as it opens; the stub answers the way the shell's route does.
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, json: async () => CATALOG })),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("opens from the backdrop's menu with the catalog, and closes from its button", async () => {
    const row = backdropMenuRow("keyboard-shortcuts") as HTMLElement;
    row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    row.click();
    m.redraw.sync();
    expect(document.querySelector("[data-keyboard-shortcuts-dialog]")).not.toBeNull();

    await settle();
    m.redraw.sync();
    expect(
      document.querySelector('[data-keybinding-action="system_interface.launcher-secondary-send"]'),
    ).not.toBeNull();

    (document.querySelector(".keyboard-shortcuts-close") as HTMLButtonElement).click();
    m.redraw.sync();
    expect(document.querySelector("[data-keyboard-shortcuts-dialog]")).toBeNull();
  });

  it("stays offered while viewing somebody else's desktop, where the theme row stands down", async () => {
    // The shortcuts are the viewer's own wherever they are; the theme is the viewed desktop's.
    setOwnIdentityForTesting({ owner: true, user_id: null, email: null, participant: "owner" });
    socket.deliver().onDesktopsUpdated([...api.desktops, desktopRecord("alice", { owner: "user:user-alice-0001" })]);
    await store.switchDesktop("alice");
    m.redraw.sync();

    expect(backdropMenuRow("keyboard-shortcuts")?.getAttribute("aria-disabled")).toBeNull();
    expect(
      document.querySelector('.backdrop-menu [data-menu-row="change-theme"]')?.getAttribute("aria-disabled"),
    ).toBe("true");
    pressEscape();
  });
});

describe("the desktop shortcut rows", () => {
  const DOCS_NEW: DesktopShortcut = {
    target: { kind: "launch", app: "docs", launch: "new" },
    mode: "focus",
    cell: { column: 0, row: 0 },
  };

  /** The owner's shortcuts as the page holds them now. */
  function ownerShortcuts(): readonly DesktopShortcut[] {
    return store.getState().shortcutsByPerson[OWNER_KEY] ?? [];
  }

  beforeEach(() => {
    store.setBackdropSize({ width: 1000, height: 800 });
  });

  function openLaunchMenu(key: string): void {
    store.openLauncher();
    m.redraw.sync();
    const row = document.querySelector(`[data-launcher-overlay] [data-launch="${key}"]`) as HTMLElement;
    expect(rightClick(row).defaultPrevented).toBe(true);
  }

  function chooseRow(key: string): void {
    const row = document.querySelector(`[data-menu-part="menu"] [data-menu-row="${key}"]`) as HTMLElement;
    row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    row.click();
    m.redraw.sync();
  }

  it("adds the launch path to the desktop on screen in its default mode, then offers to take it off", async () => {
    const chat = appRecord("chat", {
      launch_paths: [launchPathRecord({ id: "new", path: "/new" })],
      default_shortcuts: [{ launch: "new", mode: "new" }],
    });
    socket.deliver().onAppsUpdated([appRecord("docs"), chat]);

    openLaunchMenu("chat:new");
    expect(document.querySelector(".app-shortcut-menu")).not.toBeNull();
    chooseRow("add-to-desktop");
    await settle();

    expect(api.calls).toContain("setOwnShortcut:chat:new:0,0");
    expect(api.shortcuts[OWNER_KEY].map((shortcut) => shortcut.mode)).toEqual(["new"]);
    expect(store.isLauncherOpen()).toBe(false);

    openLaunchMenu("chat:new");
    chooseRow("remove-from-desktop");
    await settle();
    expect(api.calls).toContain("removeOwnShortcut:chat:new");
  });

  it("offers each of an app's default shortcuts from its own launcher row", async () => {
    socket.deliver().onAppsUpdated([appRecord("docs"), screenAppRecord()]);

    openLaunchMenu("screen:browser");
    chooseRow("add-to-desktop");
    await settle();

    expect(api.calls).toContain("setOwnShortcut:screen:browser:0,0");
    expect(api.calls.some((call) => call.startsWith("setOwnShortcut:screen:screen"))).toBe(false);
  });

  it("draws an added or removed shortcut at once, and puts the list back when the shell refuses", async () => {
    const shownApps = (): string[] => ownerShortcuts().map((shortcut) => shortcut.target.app);

    openLaunchMenu("docs:new");
    chooseRow("add-to-desktop");
    expect(shownApps()).toEqual(["docs"]);
    await settle();
    expect(shownApps()).toEqual(["docs"]);

    api.refusal = "the shell said no";
    openLaunchMenu("docs:new");
    chooseRow("remove-from-desktop");
    expect(shownApps()).toEqual([]);
    await settle();
    expect(shownApps()).toEqual(["docs"]);
    const toastMessages = (): string[] => store.toasts.current().map((toast) => toast.message);
    expect(toastMessages()).toEqual(["Couldn't remove this shortcut, so it's back."]);

    void store.addShortcut("docs", "other", "focus");
    expect(shownApps()).toEqual(["docs", "docs"]);
    await settle();
    expect(shownApps()).toEqual(["docs"]);
    expect(toastMessages()).toEqual([
      "Couldn't remove this shortcut, so it's back.",
      "Couldn't add this shortcut, so it's been taken off again.",
    ]);
  });

  it("keeps a shortcut a broadcast put in the list while a refused add was in flight", async () => {
    api.refusal = "the answer was lost";
    void store.addShortcut("docs", "new", "focus");
    const broadcast = { [OWNER_KEY]: [DOCS_NEW] };
    socket.deliver().onShortcutsUpdated(broadcast);
    await settle();
    expect(ownerShortcuts()).toBe(broadcast[OWNER_KEY]);
  });

  it("leaves a shortcut off when a broadcast says it is gone while a refused removal was in flight", async () => {
    socket.deliver().onShortcutsUpdated({ [OWNER_KEY]: [DOCS_NEW] });
    api.refusal = "the answer was lost";
    void store.removeShortcut("docs", "new");
    socket.deliver().onShortcutsUpdated({ [OWNER_KEY]: [] });
    await settle();
    expect(ownerShortcuts()).toEqual([]);
  });

  it("offers to take off, on another of the viewer's desktops, a shortcut added on the first", async () => {
    api.desktops = [...api.desktops, desktopRecord("work")];
    socket.deliver().onDesktopsUpdated(api.desktops);
    openLaunchMenu("docs:new");
    chooseRow("add-to-desktop");
    await settle();

    // The shortcuts are the person's, so the other desktop draws the same icon and its menus read the same list.
    await store.switchDesktop("work");
    m.redraw.sync();
    expect(document.querySelector('[data-shortcut="docs:new"]')).not.toBeNull();
    openLaunchMenu("docs:new");
    expect(document.querySelector('[data-menu-part="menu"] [data-menu-row="add-to-desktop"]')).toBeNull();
    chooseRow("remove-from-desktop");
    await settle();
    expect(api.shortcuts[OWNER_KEY]).toEqual([]);
    expect(document.querySelector('[data-shortcut="docs:new"]')).toBeNull();
  });

  it("offers the same row on a taskbar entry's menu, for the app's own shortcut", async () => {
    const entry = document.querySelector('[data-taskbar-entry="win-1"]') as HTMLElement;

    rightClick(entry);
    chooseRow("add-to-desktop");
    await settle();
    expect(api.calls).toContain("setOwnShortcut:docs:new:0,0");

    rightClick(entry);
    chooseRow("remove-from-desktop");
    await settle();
    expect(api.calls).toContain("removeOwnShortcut:docs:new");
  });

  it("gives the icon's own menu the same plain Remove from desktop row as the other menus, taking it off at once", () => {
    api.shortcuts = { [OWNER_KEY]: [DOCS_NEW] };
    socket.deliver().onShortcutsUpdated(api.shortcuts);
    m.redraw.sync();
    rightClick(document.querySelector('[data-shortcut="docs:new"]') as HTMLElement);
    const row = document.querySelector('[data-menu-part="menu"] [data-menu-row="remove-from-desktop"]') as HTMLElement;
    expect(row.textContent?.trim()).toBe("Remove from desktop");
    // Taking an icon off the desktop deletes nothing, so it reads as an ordinary verb: no danger tone, no trash.
    expect(row.outerHTML).not.toContain("text-content-danger");
    expect(row.querySelector("svg")).toBeNull();
    chooseRow("remove-from-desktop");
    expect(ownerShortcuts()).toEqual([]);
  });

  it("offers only an app's own desktop shortcut: its first launch path taking no text, focusing", async () => {
    const notes = appRecord("notes", {
      launch_paths: [
        launchPathRecord({ id: "ask", path: "/ask", params: ["question"], text_param: "question" }),
        launchPathRecord({ id: "browse", path: "/" }),
        launchPathRecord({ id: "add", path: "/add" }),
      ],
      default_shortcuts: [],
    });
    socket.deliver().onAppsUpdated([appRecord("docs"), notes]);

    store.openLauncher();
    m.redraw.sync();
    rightClick(document.querySelector('[data-launcher-overlay] [data-launch="notes:add"]') as HTMLElement);
    expect(document.querySelector(".app-shortcut-menu")).toBeNull();
    expect(document.querySelector(".element-menu")).not.toBeNull();
    pressEscape();

    openLaunchMenu("notes:browse");
    chooseRow("add-to-desktop");
    await settle();
    expect(api.shortcuts[OWNER_KEY].map((shortcut) => [shortcut.target.launch, shortcut.mode])).toEqual([
      ["browse", "focus"],
    ]);
  });

  it("opens no shortcut menu over a free-text row, the third and later included, whose launch path is a shortcut", () => {
    const asker = (name: string): AppRecord =>
      appRecord(name, {
        launch_paths: [launchPathRecord({ id: "ask", path: "/ask", params: ["q"], text_param: "q" })],
        default_shortcuts: [{ launch: "ask", mode: "new" }],
      });
    socket.deliver().onAppsUpdated([appRecord("docs"), asker("first"), asker("second"), asker("third")]);
    store.openLauncher();
    m.redraw.sync();
    const field = document.querySelector("[data-launcher-field] textarea") as HTMLTextAreaElement;
    field.value = "hello";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
    m.redraw.sync();

    const third = document.querySelector('[data-launcher-overlay] [data-launch="third:ask"]') as HTMLElement;
    expect(third.hasAttribute("data-text-action")).toBe(false);
    rightClick(third);
    expect(document.querySelector(".app-shortcut-menu")).toBeNull();
    expect(document.querySelector(".element-menu")).not.toBeNull();
  });
});

describe("the launcher field", () => {
  it("lets go of a search once the tour row it found has run", () => {
    store.openLauncher();
    m.redraw.sync();
    const field = (): HTMLTextAreaElement =>
      document.querySelector("[data-launcher-field] textarea") as HTMLTextAreaElement;
    field().value = "tour";
    field().dispatchEvent(new Event("input", { bubbles: true }));
    m.redraw.sync();

    (document.querySelector("[data-launcher-overlay] [data-tour-row]") as HTMLElement).click();
    m.redraw.sync();

    expect(field().value).toBe("");
  });
});

describe("a press outside what is open", () => {
  it("closes an open menu through its own sheet, with the focused page shielded under it", () => {
    expect(focusedShield()).toBeNull();
    (document.querySelector('[data-window-control="menu"]') as HTMLElement).click();
    m.redraw.sync();
    expect(document.querySelector(".window-menu")).not.toBeNull();
    expect(focusedShield()).not.toBeNull();
    // The sheet covers the page, so the press that dismisses the menu cannot also reach it.
    const sheet = document.querySelector('[data-menu-part="sheet"]') as HTMLElement;
    sheet.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    m.redraw.sync();
    expect(document.querySelector(".window-menu")).toBeNull();
    expect(focusedShield()).toBeNull();
  });

  it("closes the launcher from a press into the focused page, which is shielded for it", () => {
    store.openLauncher();
    m.redraw.sync();
    const shield = focusedShield();
    expect(shield).not.toBeNull();
    pressOn(shield as HTMLElement);
    expect(store.isLauncherOpen()).toBe(false);
    expect(focusedShield()).toBeNull();
  });
});

describe("a window behind the focused one", () => {
  const MOVE_WIN_2 = { kind: "window-move", windowId: "win-2" } as const;
  const shieldOf = (windowId: string): Element | null =>
    document.querySelector(`[data-window-id="${windowId}"] [data-window-shield]`);
  const pageOf = (windowId: string): HTMLElement =>
    document.querySelector(`iframe[data-live-page="${windowId}"]`)?.parentElement as HTMLElement;

  beforeEach(async () => {
    unmountViews();
    await mountApp({ laterWindowIds: ["win-2"] });
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    // Every box measures as empty under jsdom, and a page over a content box with no area is hidden rather than laid out.
    for (const [windowId, left] of [
      ["win-1", 100],
      ["win-2", 500],
    ] as const) {
      const content = document.querySelector(`[data-window-id="${windowId}"] [data-window-content]`) as HTMLElement;
      content.getBoundingClientRect = () => ({ left, top: 60, width: 300, height: 400 }) as DOMRect;
    }
    m.redraw.sync();
  });

  it("has no shield and an interactive page, so a wheel or a press over it reaches the page", () => {
    expect(document.querySelector('[data-window-id="win-1"][data-focused="false"]')).not.toBeNull();
    expect(shieldOf("win-1")).toBeNull();
    expect(shieldOf("win-2")).toBeNull();
    expect(pageOf("win-1").style.pointerEvents).toBe("auto");
    expect(pageOf("win-2").style.pointerEvents).toBe("auto");
  });

  it("is shielded with the focused window while the launcher is open, and not once it closes", () => {
    store.openLauncher();
    m.redraw.sync();
    expect(shieldOf("win-1")).not.toBeNull();
    expect(shieldOf("win-2")).not.toBeNull();
    store.closeLauncher();
    m.redraw.sync();
    expect(shieldOf("win-1")).toBeNull();
    expect(shieldOf("win-2")).toBeNull();
  });

  it("has its page made inert from a press on a handle, and given back when the press ends", () => {
    const listener = gestureListener as GestureListener;
    listener.onPressStart(MOVE_WIN_2);
    expect(pageOf("win-1").style.pointerEvents).toBe("none");
    expect(pageOf("win-2").style.pointerEvents).toBe("none");
    listener.onPressEnd(MOVE_WIN_2);
    expect(pageOf("win-1").style.pointerEvents).toBe("auto");
    expect(pageOf("win-2").style.pointerEvents).toBe("auto");
  });
});

describe("a pulled-out window", () => {
  it("draws nothing in place of the window, and coming back returns the window to the desktop", async () => {
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1", { is_detached: true })],
    });
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-elsewhere" });
    await settle();
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')).toBeNull();
    expect(document.querySelector(".windows")?.children).toHaveLength(0);
    expect(document.querySelector('[data-taskbar-entry="win-1"]')?.getAttribute("data-detached")).toBe("true");
    await store.reattachWindow("win-1", null);
    await settle();
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')).not.toBeNull();
    expect(document.querySelector('[data-taskbar-entry="win-1"]')?.getAttribute("data-detached")).toBe("false");
    expect(api.layoutOf("home", CLIENT).placements.find((p) => p.window_id === "win-1")?.is_detached).toBe(false);
  });
});

/** What the App observes for its size, recorded so a test can resize it: under jsdom every box measures as
 *  empty and the real observer never fires. */
const observed: { element: Element; callback: ResizeObserverCallback }[] = [];

/** Record the App's size observations for the tests of the enclosing describe. */
function recordResizeObservers(): void {
  beforeEach(() => {
    observed.length = 0;
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(private readonly callback: ResizeObserverCallback) {}
        observe(element: Element): void {
          observed.push({ element, callback: this.callback });
        }
        unobserve(): void {}
        disconnect(): void {}
      },
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });
}

/** Give a pages host a size and fire the App's observation of it, as a resize of the viewport does. */
function resizeHost(host: HTMLElement, width: number, height: number): void {
  host.getBoundingClientRect = () => ({ left: 0, top: 0, width, height }) as DOMRect;
  const watch = observed.find((candidate) => candidate.element === host);
  if (watch === undefined) throw new Error("the pages host is not observed");
  watch.callback([], {} as ResizeObserver);
  m.redraw.sync();
}

describe("a solo shell", () => {
  recordResizeObservers();

  /** Mount the App over a fresh store opened to show win-1 alone, the window pulled out in the stored layout. */
  async function mountSolo(): Promise<void> {
    unmountViews();
    await mountApp({ isDetached: true, soloWindowId: "win-1" });
  }

  it("lays its one page over the whole host, live, and re-lays it as the host's size changes", async () => {
    await mountSolo();
    expect(document.querySelector("[data-backdrop-area]")).toBeNull();
    expect(document.querySelector("[data-taskbar]")).toBeNull();
    const host = document.querySelector('[data-solo-window="win-1"] .live-pages') as HTMLElement;
    resizeHost(host, 1000, 800);
    const page = document.querySelector('iframe[data-live-page="win-1"]')?.parentElement as HTMLElement;
    expect(page.style.visibility).toBe("");
    expect(page.style.pointerEvents).toBe("auto");
    expect([page.style.left, page.style.top, page.style.width, page.style.height]).toEqual([
      "0px",
      "0px",
      "1000px",
      "800px",
    ]);
    resizeHost(host, 1200, 900);
    expect([page.style.width, page.style.height]).toEqual(["1200px", "900px"]);
  });

  it("shows a note in place of the page once its window is gone from the desktop", async () => {
    await mountSolo();
    expect(document.querySelector("[data-solo-window-gone]")).toBeNull();
    socket.deliver().onDesktopsUpdated([desktopRecord("home")]);
    m.redraw.sync();
    expect(document.querySelector("[data-solo-window-gone]")).not.toBeNull();
    expect(document.querySelector('iframe[data-live-page="win-1"]')).toBeNull();
  });
});

describe("the desktop's wallpaper", () => {
  function backdropAreaStyle(): string {
    return (document.querySelector(".backdrop-area") as HTMLElement).getAttribute("style") ?? "";
  }

  function chooseWallpaper(name: string): void {
    socket.deliver().onDesktopsUpdated([
      desktopRecord("home", {
        windows: [windowRecord("win-1", "docs", "/a")],
        wallpaper: { kind: "bundled", name },
      }),
    ]);
    m.redraw.sync();
  }

  it("paints nothing of its own when the desktop has chosen none, leaving the default the class carries", () => {
    expect(backdropAreaStyle()).not.toContain("background-image");
  });

  it("paints a chosen wallpaper over the default, so a reference whose file is gone shows the default", () => {
    chooseWallpaper("harbour");
    expect(backdropAreaStyle()).toContain('url("/wallpapers/bundled/harbour")');
    expect(backdropAreaStyle()).toContain("var(--desk-default-wallpaper)");
  });
});

describe("a chooser whose list could not be read", () => {
  /** Answer the backdrop menu row ``key`` and let the dialog it opens (``dialog``) settle. */
  async function openFromBackdrop(key: string, dialog: string): Promise<HTMLElement> {
    const row = backdropMenuRow(key) as HTMLElement;
    row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    row.click();
    await settle();
    m.redraw.sync();
    return document.querySelector(dialog) as HTMLElement;
  }

  function failureState(dialog: HTMLElement, marker: string): HTMLElement | null {
    return dialog.querySelector(`.${marker}.failure-state`);
  }

  async function pressTryAgain(state: HTMLElement): Promise<void> {
    (state.querySelector(".failure-state-action") as HTMLButtonElement).click();
    await settle();
    m.redraw.sync();
  }

  it("shows the wallpapers' failure in the wallpaper chooser, with Try again, which reads them again", async () => {
    offerApps(api, socket, [appRecord("docs"), chatLikeAppRecord("chat")]);
    const listings = { wallpapers: [{ kind: "bundled", name: "harbour", url: "/wallpapers/bundled/harbour" }] };
    const answers = [
      { ok: false, status: 500, text: async () => "boom" },
      { ok: true, status: 200, json: async () => listings },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => answers.shift()),
    );
    const dialog = await openFromBackdrop("change-wallpaper", "[data-wallpaper-chooser]");
    const state = failureState(dialog, "wallpapers-failure") as HTMLElement;
    expect(state).not.toBeNull();
    expect(state.querySelector(".failure-state-message")?.textContent).toBe("The wallpapers couldn't be loaded.");
    expect(state.querySelector(".see-details pre")?.textContent).toBe("HTTP 500\nboom");
    expect([...state.querySelectorAll("button")].map((button) => button.textContent)).toEqual([
      "Try again",
      "Ask an agent to fix this",
    ]);
    expect(dialog.querySelector("[data-wallpaper]")).toBeNull();

    await pressTryAgain(state);
    expect(failureState(dialog, "wallpapers-failure")).toBeNull();
    expect(
      [...dialog.querySelectorAll("[data-wallpaper]")].map((tile) => tile.getAttribute("data-wallpaper")),
    ).toEqual(["default", "bundled:harbour"]);
  });

  it("shows the themes' failure in the theme chooser, with Try again, which reads them again", async () => {
    unmountViews();
    await mountApp({ themeReadFailures: 1 });
    offerApps(api, socket, [appRecord("docs"), chatLikeAppRecord("chat")]);
    const dialog = await openFromBackdrop("change-theme", "[data-theme-chooser]");
    const state = failureState(dialog, "themes-failure") as HTMLElement;
    expect(state).not.toBeNull();
    expect(state.querySelector(".failure-state-message")?.textContent).toBe("The themes couldn't be loaded.");
    expect(state.querySelector(".see-details pre")?.textContent).toBe("the themes could not be read");
    expect([...state.querySelectorAll("button")].map((button) => button.textContent)).toEqual([
      "Try again",
      "Ask an agent to fix this",
    ]);
    expect(dialog.querySelector("[data-themes-loading]")).toBeNull();

    api.themeCatalog = themeCatalog(themeRecord("paper"), themeRecord("ink"));
    await pressTryAgain(state);
    expect(failureState(dialog, "themes-failure")).toBeNull();
    expect(dialog.querySelector('[data-theme="ink"]')).not.toBeNull();
  });
});

describe("a toast's Ask an agent to fix this", () => {
  const FAILED = "The wallpaper couldn't be saved.";

  /** A lasting toast of the shell's own that owes help, with an app an agent can be asked through. */
  function toastAFailureThatOwesHelp(): void {
    offerApps(api, socket, [appRecord("docs"), chatLikeAppRecord("chat")]);
    store.toastChangeFailure(
      "The wallpaper couldn't be saved",
      new HttpError(readFailure({ status: 500, body: null, rawText: "boom", requestKind: "change" })),
    );
    m.redraw.sync();
  }

  function toastMessages(): string[] {
    return [...document.querySelectorAll("[data-toast]")].map(
      (toast) => toast.querySelector(".toast-head")?.textContent ?? "",
    );
  }

  async function pressAsk(): Promise<void> {
    const toast = [...document.querySelectorAll("[data-toast]")].find((candidate) =>
      candidate.textContent?.includes(FAILED),
    ) as HTMLElement;
    const ask = [...toast.querySelectorAll("button")].find(
      (button) => button.textContent === "Ask an agent to fix this",
    ) as HTMLButtonElement;
    ask.click();
    await settle();
    m.redraw.sync();
  }

  it("goes once its ask is delivered, the agent's chat open", async () => {
    toastAFailureThatOwesHelp();
    expect(toastMessages().some((message) => message.includes(FAILED))).toBe(true);
    await pressAsk();
    expect(api.calls.some((call) => call.startsWith("launch:home:chat:"))).toBe(true);
    expect(toastMessages().some((message) => message.includes(FAILED))).toBe(false);
  });

  it("stays when its ask was refused, beside the toast that tells the refusal", async () => {
    toastAFailureThatOwesHelp();
    api.refusal = new HttpError(
      readFailure({
        status: 502,
        body: { detail: "chat answered the launch with 500: boom" },
        rawText: null,
        requestKind: "change",
      }),
    );
    await pressAsk();
    expect(toastMessages().some((message) => message.includes(FAILED))).toBe(true);
    expect(store.toasts.current().map((toast) => toast.message)).toHaveLength(2);
  });
});

describe("a dialog's failed save", () => {
  /** Answer the backdrop menu row ``key`` and let the dialog it opens settle. */
  async function openFromBackdrop(key: string): Promise<void> {
    const row = backdropMenuRow(key) as HTMLElement;
    row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    row.click();
    await settle();
    m.redraw.sync();
  }

  async function press(selector: string): Promise<void> {
    (document.querySelector(selector) as HTMLButtonElement).click();
    await settle();
    m.redraw.sync();
  }

  /** A save nothing explained, which owes help, with an app an agent can be asked through. */
  function refuseTheNextSave(): void {
    offerApps(api, socket, [appRecord("docs"), chatLikeAppRecord("chat")]);
    api.nextRefusal = new HttpError(readFailure({ status: 500, body: null, rawText: "boom", requestKind: "change" }));
  }

  function expectToastedAndNotDrawn(message: string, dialog: string): void {
    const [toast] = store.toasts.current();
    expect(toast).toMatchObject({ message, details: "HTTP 500\nboom", isLasting: true });
    expect(toast.actions.map((action) => action.label)).toEqual(["Ask an agent to fix this"]);
    const card = document.querySelector(dialog) as HTMLElement;
    expect(card).not.toBeNull();
    expect(card.querySelector(".see-details, [role=alert]")).toBeNull();
    expect(card.textContent).not.toContain(message);
    expect(document.querySelector(".toast")?.textContent).toContain("See details");
  }

  it("toasts a refused wallpaper pick to stay, with See details and the agent and no Try again, drawing nothing in the dialog", async () => {
    refuseTheNextSave();
    const harbour = { kind: "bundled", name: "harbour", url: "/wallpapers/bundled/harbour" };
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ wallpapers: [harbour] }) })),
    );
    await openFromBackdrop("change-wallpaper");
    // A pick is the desktop's wallpaper at once; the tiles are how it is picked again.
    await press('[data-wallpaper="bundled:harbour"]');
    expect(api.calls).toContain("setDesktopWallpaper:home:harbour");
    expectToastedAndNotDrawn("The wallpaper couldn't be saved.", "[data-wallpaper-chooser]");
  });

  it("toasts a refused theme save the same way, drawing nothing in the dialog", async () => {
    api.themeCatalog = themeCatalog(themeRecord("paper"), themeRecord("ink"));
    socket.deliver().onThemesChanged(api.themeCatalog);
    refuseTheNextSave();
    await openFromBackdrop("change-theme");
    (document.querySelector('[data-theme="ink"]') as HTMLButtonElement).click();
    m.redraw.sync();
    await press(".theme-chooser-save");
    expectToastedAndNotDrawn("The theme couldn't be saved.", "[data-theme-chooser]");
  });
});

describe("the switch to the phone layout", () => {
  recordResizeObservers();

  // The bar draws the avatar from its first paint, before the workspace's design is read: until then it is the
  // workspace's own character, a rig that asks the browser about motion, which jsdom cannot answer.
  beforeEach(() => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined })),
    );
  });

  /** A phone's store over the fake shell in hand, which a test fills before it asks for this. */
  function phoneStore(): DesktopStore {
    return new DesktopStore({
      clientId: CLIENT,
      api,
      socket,
      metrics: themeMetricsRecord(),
      modes: { isPhone: true, isTouch: true },
      redraw: () => m.redraw(),
      reloadInterface: () => undefined,
      soloWindowId: null,
      outsideLinks: {
        openInEmbedder: () => undefined,
        openInBrowser: () => undefined,
        launchInSystemApp: () => undefined,
      },
    });
  }

  it("re-lays the shown page as its host shrinks under a keyboard and turns with the phone", () => {
    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    store.showOnPhone({ kind: "window", windowId: "win-1" });
    m.redraw.sync();
    const host = document.querySelector("[data-phone-page-host] .live-pages") as HTMLElement;
    resizeHost(host, 393, 760);
    const page = document.querySelector('iframe[data-live-page="win-1"]')?.parentElement as HTMLElement;
    expect([page.style.visibility, page.style.width, page.style.height]).toEqual(["", "393px", "760px"]);
    resizeHost(host, 393, 420);
    expect([page.style.width, page.style.height]).toEqual(["393px", "420px"]);
    resizeHost(host, 852, 300);
    expect([page.style.width, page.style.height]).toEqual(["852px", "300px"]);
  });

  it("leaves a right-click to the browser on the phone, and takes it for the element menu again on the desktop", () => {
    const rightClick = (): MouseEvent => {
      const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 30, clientY: 40 });
      document.body.dispatchEvent(event);
      m.redraw.sync();
      return event;
    };
    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    expect(rightClick().defaultPrevented).toBe(false);
    expect(document.body.querySelector(".element-menu")).toBeNull();

    store.setThemeMetrics(themeMetricsRecord(), { isPhone: false, isTouch: false });
    m.redraw.sync();
    expect(rightClick().defaultPrevented).toBe(true);
  });

  it("launches the chat app from the bar's avatar where no chat window is there, and opens the start sheet where there is no chat app", async () => {
    const tapAvatar = async (): Promise<void> => {
      (document.querySelector("[data-phone-chat]") as HTMLElement).click();
      await settle();
      m.redraw.sync();
    };
    // The desktop holds a docs window alone, and docs is the only app: there is no chat to show or to launch.
    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    await tapAvatar();
    expect(store.getState().phone.sheet).toBe("start");
    expect(api.calls.filter((call) => call.startsWith("launch:"))).toEqual([]);
    pressEscape();

    // A chat app with no window: the avatar launches it, as its home tile would.
    offerApps(api, socket, [appRecord("docs"), chatLikeAppRecord("chat")]);
    m.redraw.sync();
    expect(document.querySelector("[data-phone-chat]")?.getAttribute("aria-label")).toBe("Show Chat");
    await tapAvatar();
    expect(store.getState().phone.sheet).toBeNull();
    expect(api.calls.filter((call) => call.startsWith("launch:home:chat:"))).toHaveLength(1);
  });

  it("toasts a failed start-sheet run, drawing nothing in the sheet, and keeps a text that did not go for its next opening", async () => {
    offerApps(api, socket, [appRecord("docs"), chatLikeAppRecord("chat")]);
    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    const openStartSheet = (): HTMLTextAreaElement => {
      (document.querySelector("[data-phone-pill]") as HTMLElement).click();
      m.redraw.sync();
      (document.querySelector("[data-phone-open-something]") as HTMLElement).click();
      m.redraw.sync();
      return document.querySelector("[data-phone-start-field]") as HTMLTextAreaElement;
    };
    openStartSheet();
    api.refusal = "the shell is restarting";
    (document.querySelector('[data-launch="docs:new"]') as HTMLElement).click();
    await settle();
    m.redraw.sync();
    expect(store.toasts.current().map((toast) => [toast.message, toast.isLasting])).toEqual([
      ["Docs couldn't open that.", true],
    ]);

    const field = openStartSheet();
    const sheet = field.closest("[role=dialog], .phone-sheet") ?? document.body;
    expect(sheet.querySelector(".launcher-failure, [role=alert]")).toBeNull();
    field.value = "hello there";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
    m.redraw.sync();
    field.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await settle();
    m.redraw.sync();
    expect(store.toasts.current().map((toast) => toast.message)).toContain("Chat couldn't open that.");
    expect(openStartSheet().value).toBe("hello there");

    api.refusal = null;
    const again = document.querySelector("[data-phone-start-field]") as HTMLTextAreaElement;
    again.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await settle();
    m.redraw.sync();
    expect(openStartSheet().value).toBe("");
  });

  describe("with a pinned chat, under a chrome", () => {
    let chrome: { postMessage: ReturnType<typeof vi.fn> };

    /** What the chrome was told about its title bar, in order. */
    function titlebarWanted(): unknown[] {
      return chrome.postMessage.mock.calls
        .map(([message]) => message as { type?: string; isWanted?: unknown })
        .filter((message) => message.type === "minds:titlebar-wanted")
        .map((message) => message.isWanted);
    }

    function tap(selector: string): void {
      (document.querySelector(selector) as HTMLElement).click();
      m.redraw.sync();
    }

    /** A phone over a desktop holding a docs window and the pinned chat, framed by a chrome, once it has landed. */
    beforeEach(async () => {
      unmountViews();
      chrome = { postMessage: vi.fn() };
      Object.defineProperty(window, "parent", { value: chrome, configurable: true });
      api = new FakeDesktopApi();
      socket = new FakeDesktopSocket();
      api.apps = [appRecord("docs"), chatLikeAppRecord("chat")];
      api.desktops = [
        desktopRecord("home", {
          windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-chat", "chat", "/", { is_pinned: true })],
        }),
      ];
      store = phoneStore();
      mountView(() =>
        m(App, { store, gestures, tour, visit, notePagesAgentWorking, host: "127.0.0.1:8000", protocol: "http:" }),
      );
      await store.start(NO_LINK);
      m.redraw.sync();
    });

    afterEach(() => {
      Object.defineProperty(window, "parent", { value: window, configurable: true });
    });

    it("puts the chat on screen from the bar and goes back to what was there before it", () => {
      // With nothing recorded the phone lands on the chat, so its control is pressed and leads home.
      expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-chat" });
      expect(document.querySelector("[data-phone-chat]")?.getAttribute("data-phone-chat")).toBe("shown");
      tap("[data-phone-chat]");
      expect(store.getState().phone.shown).toEqual({ kind: "home" });
      expect(document.querySelector("[data-phone-chat]")?.getAttribute("data-phone-chat")).toBe("hidden");

      // From a window, the chat comes up over it and a second press returns to that window.
      store.showOnPhone({ kind: "window", windowId: "win-1" });
      m.redraw.sync();
      tap("[data-phone-chat]");
      expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-chat" });
      tap("[data-phone-chat]");
      expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-1" });

      // From the home grid, a second press returns to the home grid.
      tap("[data-phone-home]");
      tap("[data-phone-chat]");
      tap("[data-phone-chat]");
      expect(store.getState().phone.shown).toEqual({ kind: "home" });
    });

    it("tells the chrome its title bar is wanted on the home grid alone, each change once", () => {
      // Wanted before the page landed, and not once it landed on the chat.
      expect(titlebarWanted()).toEqual([true, false]);

      tap("[data-phone-home]");
      expect(titlebarWanted()).toEqual([true, false, true]);
      // A redraw that changes nothing says nothing.
      m.redraw.sync();
      expect(titlebarWanted()).toEqual([true, false, true]);

      store.showOnPhone({ kind: "window", windowId: "win-1" });
      m.redraw.sync();
      expect(titlebarWanted()).toEqual([true, false, true, false]);
      // From one window to another, the bar stays away.
      tap("[data-phone-chat]");
      expect(titlebarWanted()).toEqual([true, false, true, false]);

      // The desktop layout, which takes over on a wider window, keeps the bar.
      store.setThemeMetrics(themeMetricsRecord(), { isPhone: false, isTouch: false });
      m.redraw.sync();
      expect(titlebarWanted()).toEqual([true, false, true, false, true]);
    });

    it("opens the start sheet from the windows sheet", () => {
      tap("[data-phone-pill]");
      expect(document.querySelector("[data-phone-window-row]")).not.toBeNull();
      tap("[data-phone-open-something]");

      expect(store.getState().phone.sheet).toBe("start");
      expect(document.querySelector("[data-phone-start-field]")).not.toBeNull();
      expect(document.querySelector("[data-phone-window-row]")).toBeNull();
    });
  });

  it("draws no home grid before the phone lands, so the window it lands on is not preceded by home", async () => {
    unmountViews();
    api = new FakeDesktopApi();
    socket = new FakeDesktopSocket();
    api.apps = [appRecord("docs")];
    api.desktops = [desktopRecord("home")];
    const answerReads = api.holdReads();
    store = phoneStore();
    const starting = store.start(NO_LINK);
    mountView(() =>
      m(App, { store, gestures, tour, visit, notePagesAgentWorking, host: "127.0.0.1:8000", protocol: "http:" }),
    );
    expect(document.querySelector("[data-phone-layout]")).not.toBeNull();
    expect(document.querySelector("[data-phone-home-grid]")).toBeNull();
    // The bar says the page is opening, not that home is on screen, and offers Home.
    expect(document.querySelector("[data-phone-pill]")?.getAttribute("data-phone-pill")).toBe("opening");
    expect(document.querySelector<HTMLButtonElement>("[data-phone-home]")?.disabled).toBe(false);
    answerReads();
    await starting;
    m.redraw.sync();
    expect(store.getState().phone.shown).toEqual({ kind: "home" });
    expect(document.querySelector("[data-phone-home-grid]")).not.toBeNull();
  });

  it("tells a phone's startup read nothing answers in place of home, not a blank page", async () => {
    unmountViews();
    api = new FakeDesktopApi();
    socket = new FakeDesktopSocket();
    api.refusal = new HttpError(
      readFailure({ status: 504, body: null, rawText: "Gateway Timeout", requestKind: "read" }),
    );
    store = phoneStore();
    await store.start(NO_LINK);
    mountView(() =>
      m(App, { store, gestures, tour, visit, notePagesAgentWorking, host: "127.0.0.1:8000", protocol: "http:" }),
    );
    expect(document.querySelector("[data-boot-notice]")).not.toBeNull();
    expect(document.querySelector("[data-phone-home-grid]")).toBeNull();
  });

  it("creates no page for a window the phone does not show", () => {
    // win-1 is shown on the desktop; the phone lands on its home grid, where no window's page lives.
    const createElement = vi.spyOn(document, "createElement");
    try {
      store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
      m.redraw.sync();
      expect(document.querySelector("[data-phone-layout]")).not.toBeNull();
      expect(store.getState().phone.shown).toEqual({ kind: "home" });
      expect(createElement.mock.calls.filter(([tag]) => tag === "iframe")).toEqual([]);
    } finally {
      createElement.mockRestore();
    }
  });
});

describe("a fullscreen window", () => {
  it("marks the layout so the desktop paints over the taskbar, and shows the strip instead of a title bar", async () => {
    await mountApp();
    store.setBackdropSize({ width: 1000, height: 800 });
    expect(document.querySelector("[data-fullscreen-window]")).toBeNull();
    store.toggleFullscreen("win-1");
    m.redraw.sync();
    expect(document.querySelector("[data-fullscreen-window]")).not.toBeNull();
    const window1 = document.querySelector('[data-window-id="win-1"]') as HTMLElement;
    expect(window1.getAttribute("data-window-state")).toBe("FULLSCREEN");
    expect(window1.querySelector("[data-drag-handle]")).toBeNull();
    expect(window1.querySelector("[data-fullscreen-strip]")).not.toBeNull();
    expect(window1.style.height).toBe(`${800 + themeMetricsRecord().taskbarHeight}px`);
    (window1.querySelector('[data-fullscreen-control="exit-fullscreen"]') as HTMLElement).click();
    m.redraw.sync();
    expect(document.querySelector("[data-fullscreen-window]")).toBeNull();
    expect(document.querySelector('[data-window-id="win-1"]')?.getAttribute("data-window-state")).toBe("NORMAL");
  });
});

describe("a tray entry's card", () => {
  it("opens as the desktop's menu while the pointer rests on the entry, and its rows act and close it", async () => {
    const entry = document.querySelector("[data-tray-agent]") as HTMLElement;
    entry.dispatchEvent(new MouseEvent("mouseenter"));
    await waitOutTheRest();
    const card = document.querySelector('.tray-card-menu[data-menu-part="menu"]') as HTMLElement;
    expect(card).not.toBeNull();
    expect(card.querySelector("[data-tray-card-name]")).not.toBeNull();
    // Opened by the pointer, it lays no sheet: the tray beside it stays hoverable.
    expect(document.querySelector('[data-menu-part="sheet"]')).toBeNull();
    (card.querySelector('[data-menu-row="change-avatar"]') as HTMLElement).click();
    m.redraw.sync();
    expect(document.querySelector(".tray-card-menu")).toBeNull();
    expect(document.querySelector("[data-avatar-chooser]") ?? document.querySelector(".modal-card")).not.toBeNull();
  });
});

describe("a window's size menu", () => {
  const SIZE_MENU = '.size-menu[data-menu-part="menu"]';

  function control(name: string): HTMLElement {
    return document.querySelector(`[data-window-id="win-1"] [data-window-control="${name}"]`) as HTMLElement;
  }

  beforeEach(() => {
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
  });

  it("opens while a mouse rests on the maximize control", async () => {
    control("maximize").dispatchEvent(new PointerEvent("pointerenter", { pointerType: "mouse" }));
    control("maximize").dispatchEvent(new MouseEvent("mouseenter"));
    await waitOutTheRest();
    expect(document.querySelector(`${SIZE_MENU} [data-window-zone]`)).not.toBeNull();
  });

  it("stays away from a tap on the maximize control, which maximizes and nothing more", async () => {
    tap(control("maximize"));
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')?.getAttribute("data-window-state")).toBe("MAXIMIZED");
    await waitOutTheRest();
    expect(document.querySelector(SIZE_MENU)).toBeNull();
  });

  it("stays away from a tap on the restore control, which restores and nothing more", async () => {
    store.setWindowState("win-1", "MAXIMIZED");
    m.redraw.sync();
    tap(control("restore"));
    m.redraw.sync();
    expect(document.querySelector('[data-window-id="win-1"]')?.getAttribute("data-window-state")).toBe("NORMAL");
    await waitOutTheRest();
    expect(document.querySelector(SIZE_MENU)).toBeNull();
  });
});

describe("a page's word that an agent is working in it", () => {
  recordResizeObservers();
  afterEach(resetEmbedderRelayForTesting);

  it("is passed on from the page's shell:agent-working, for the tour to begin on", () => {
    initEmbedderRelay();
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    for (const isWorking of [true, false]) {
      window.dispatchEvent(
        new MessageEvent("message", {
          data: { type: SHELL_AGENT_WORKING, isWorking },
          source: frame.contentWindow,
          origin: window.location.origin,
        }),
      );
    }

    expect(pagesAgentWorking.slice(-2)).toEqual([true, false]);
  });
});

describe("the agent's character flown from a page into the floating avatar", () => {
  const floatingBuddy = appRecord("buddy", {
    pin: { path: "/", style: "avatar", scope: "linked", default_mode: "floating" },
  });

  beforeEach(() => {
    // The character asks whether the user wants less motion as it is drawn, which jsdom cannot answer.
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
    );
    initEmbedderRelay();
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  });

  afterEach(() => {
    vi.useRealTimers();
    resetEmbedderRelayForTesting();
    vi.unstubAllGlobals();
  });

  /** buddy's pinned window floating over the desktop as the agent's character, drawn at (900, 700), 48px across,
   *  and win-1's page shown over its window; answers the floating entry. */
  function floatTheCharacter(): HTMLElement {
    socket.deliver().onAppsUpdated([appRecord("docs"), floatingBuddy]);
    socket.deliver().onDesktopsUpdated([
      desktopRecord("home", {
        windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-9", "buddy", "/", { is_pinned: true })],
      }),
    ]);
    socket.deliver().onAvatarSelectionChanged(IMBUE_CHARACTER_DESIGN_ID);
    store.setBackdropSize({ width: 1000, height: 800 });
    m.redraw.sync();
    // Every box measures as empty under jsdom, and a page over a content box with no area is hidden.
    const content = document.querySelector('[data-window-id="win-1"] [data-window-content]') as HTMLElement;
    content.getBoundingClientRect = () => ({ left: 100, top: 60, width: 500, height: 400 }) as DOMRect;
    m.redraw.sync();
    const character = document.querySelector(FLOATING_CHARACTER_SELECTOR) as HTMLElement;
    character.getBoundingClientRect = () => ({ left: 900, top: 700, width: 48, height: 48 }) as DOMRect;
    return character.closest("[data-pinned-entry]") as HTMLElement;
  }

  function fromPage(data: Record<string, unknown>): void {
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    window.dispatchEvent(
      new MessageEvent("message", { data, source: frame.contentWindow, origin: window.location.origin }),
    );
  }

  /** Ask from win-1's page to fly the character it draws in ``box``; answers what the page was told. */
  function askToFly(box: { left: number; top: number; width: number; height: number }): unknown[] {
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    const answers: unknown[] = [];
    (frame.contentWindow as Window).postMessage = ((message: { type?: string; isTaken?: unknown }) => {
      if (message.type === SHELL_AVATAR_FLIGHT_TAKEN) answers.push(message.isTaken);
    }) as Window["postMessage"];
    fromPage({ type: SHELL_AVATAR_FLIGHT, box });
    return answers;
  }

  function flier(): HTMLElement | null {
    return document.querySelector("[data-avatar-flight]");
  }

  it("keeps the avatar out of sight, where it is, while a page holds it", () => {
    const entry = floatTheCharacter();

    fromPage({ type: SHELL_AVATAR_HOLD, isHeld: true });
    m.redraw.sync();
    expect(entry.classList).toContain("invisible");

    fromPage({ type: SHELL_AVATAR_HOLD, isHeld: false });
    m.redraw.sync();
    expect(entry.classList).not.toContain("invisible");
  });

  it("flies it from where the page drew it, the avatar out of sight until it lands, one flight at a time", () => {
    const entry = floatTheCharacter();

    expect(askToFly({ left: 300, top: 400, width: 96, height: 96 })).toEqual([true]);
    expect(flier()?.style.transform).toBe("translate(300px, 400px) scale(2)");
    expect(entry.classList).toContain("invisible");
    expect(askToFly({ left: 300, top: 400, width: 96, height: 96 })).toEqual([false]);

    vi.advanceTimersByTime(AVATAR_FLIGHT_MS);
    m.redraw.sync();
    expect(flier()).toBeNull();
    expect(entry.classList).not.toContain("invisible");
  });

  it("refuses a flight from a box off the screen, and with no floating character to land as", () => {
    floatTheCharacter();
    expect(askToFly({ left: -200, top: 400, width: 96, height: 96 })).toEqual([false]);
    expect(askToFly({ left: 300, top: window.innerHeight, width: 96, height: 96 })).toEqual([false]);

    socket.deliver().onAvatarSelectionChanged("gummy-seal");
    m.redraw.sync();
    expect(askToFly({ left: 300, top: 400, width: 96, height: 96 })).toEqual([false]);
    expect(flier()).toBeNull();
  });
});

describe("the avatar's visit to the onboarding checklist the agent's work puts up", () => {
  const floatingBuddy = appRecord("buddy", {
    pin: { path: "/", style: "avatar", scope: "linked", default_mode: "floating" },
  });
  const items = appRecord("items", {
    window: { ...STANDARD_WINDOW_SETTINGS, fits_content_height: true },
    message_handlers: [{ type: ONBOARDING_CHECKLIST_MESSAGE_TYPE, path: null, show: "/" }],
  });
  const CHECKLIST_FRAME = { x: 0.1, y: 0.4, width: 0.3, height: 0.3 };
  const LINE_1 = "Here are a few tips on how to use Studio, while you wait!";

  let animations: { element: Element; cancel: ReturnType<typeof vi.fn> }[];

  beforeEach(() => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
    );
    animations = [];
    Object.defineProperty(Element.prototype, "animate", {
      value(this: Element) {
        const animation = { element: this, cancel: vi.fn() };
        animations.push(animation);
        return animation;
      },
      configurable: true,
    });
    initEmbedderRelay();
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  });

  afterEach(() => {
    vi.useRealTimers();
    resetEmbedderRelayForTesting();
    Reflect.deleteProperty(Element.prototype, "animate");
    vi.unstubAllGlobals();
  });

  /** The agent's character floating over a desktop that holds the checklist's window (win-5) minimized, and a
   *  shortcut to docs. */
  function desktopWithTheChecklistPutAway(): void {
    socket.deliver().onAppsUpdated([appRecord("docs"), floatingBuddy, items]);
    socket.deliver().onDesktopsUpdated([
      desktopRecord("home", {
        windows: [
          windowRecord("win-1", "docs", "/a"),
          windowRecord("win-5", "items", "/"),
          windowRecord("win-9", "buddy", "/", { is_pinned: true }),
        ],
      }),
    ]);
    socket.deliver().onShortcutsUpdated({
      [OWNER_KEY]: [
        { target: { kind: "launch", app: "docs", launch: "new" }, mode: "focus", cell: { column: 0, row: 0 } },
      ],
    });
    socket.deliver().onAvatarSelectionChanged(IMBUE_CHARACTER_DESIGN_ID);
    store.setBackdropSize({ width: 1000, height: 800 });
    api.relayDeliveries = [{ app: "items", window_id: "win-5", has_no_desktop_window: false }];
    m.redraw.sync();
  }

  /** The agent's work puts the checklist up: the shell's server shows win-5, whose layout reaches this client. */
  async function introduceTheChecklist(): Promise<void> {
    runTourAction(store, visit, "introduce-onboarding-checklist");
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1"), placementRecord("win-5", { frame: CHECKLIST_FRAME })],
    });
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-shell" });
    await settle();
    m.redraw.sync();
  }

  function checklistWindow(): HTMLElement {
    return document.querySelector('[data-window-id="win-5"]') as HTMLElement;
  }

  function avatar(): HTMLElement {
    return document.querySelector(FLOATING_CHARACTER_SELECTOR)?.closest("[data-pinned-entry]") as HTMLElement;
  }

  function speech(): HTMLElement | null {
    return document.querySelector("[data-avatar-speech]");
  }

  /** The checklist's page says how tall it is, which starts the visit. */
  function sayTheChecklistsHeight(): void {
    store.noteWindowChromeHeight("win-5", 30);
    store.noteContentHeight("win-5", 220, 280);
    m.redraw.sync();
  }

  function advance(ms: number): void {
    vi.advanceTimersByTime(ms);
    m.redraw.sync();
  }

  /** The desktop drawn with no visit: the avatar at home and still, no bubble, the window drawn as usual. */
  function expectNoVisitDrawn(homeLeft: string): void {
    expect(avatar().getAttribute("data-avatar-away")).toBeNull();
    expect(avatar().style.left).toBe(homeLeft);
    expect(speech()).toBeNull();
    expect(checklistWindow().hasAttribute("data-window-arrival")).toBe(false);
    expect(animations.every((animation) => animation.cancel.mock.calls.length === 1)).toBe(true);
    expect(visit.isActive()).toBe(false);
  }

  it("holds the window unseen until its page says its height, visits it, says both lines and goes home", async () => {
    desktopWithTheChecklistPutAway();
    const homeLeft = avatar().style.left;
    await introduceTheChecklist();

    // The window's first drawing is held, the avatar still at home.
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("held");
    expect(avatar().getAttribute("data-avatar-away")).toBeNull();
    expect(animations).toHaveLength(0);

    sayTheChecklistsHeight();
    expect(animations.map((animation) => animation.element)).toContain(avatar());

    advance(290);
    const windowRect = store.windowRect("win-5");
    expect(avatar().getAttribute("data-avatar-away")).toBe("true");
    expect(avatar().style.left).toBe(`${windowRect.x - 20}px`);
    expect(avatar().style.top).toBe(`${windowRect.y - 61}px`);
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("held");

    advance(40);
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("sliding");

    advance(530);
    expect(checklistWindow().hasAttribute("data-window-arrival")).toBe(false);
    expect(speech()?.getAttribute("data-avatar-speech")).toBe(LINE_1);
    expect(speech()?.getAttribute("role")).toBe("status");

    advance(2300);
    expect(speech()?.getAttribute("data-avatar-speech")).toBe("Enjoy!");

    advance(VISIT_MS - 3160);
    expectNoVisitDrawn(homeLeft);
  });

  it("starts the visit anyway when the page does not say its height within the hold's wait", async () => {
    desktopWithTheChecklistPutAway();
    await introduceTheChecklist();
    advance(999);
    expect(animations).toHaveLength(0);
    advance(1);
    expect(animations.map((animation) => animation.element)).toContain(avatar());
  });

  it("slides the window in alone when the avatar is in the taskbar", async () => {
    desktopWithTheChecklistPutAway();
    socket
      .deliver()
      .onAppsUpdated([
        appRecord("docs"),
        appRecord("buddy", { pin: { path: "/", style: "avatar", scope: "linked", default_mode: "bar" } }),
        items,
      ]);
    await introduceTheChecklist();
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("held");
    sayTheChecklistsHeight();
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("sliding");
    expect(speech()).toBeNull();
    expect(animations).toHaveLength(0);
    advance(320);
    expect(checklistWindow().hasAttribute("data-window-arrival")).toBe(false);
    expect(visit.isActive()).toBe(false);
  });

  it("does nothing where the person asks for less motion", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => ({
        matches: query.includes("reduce"),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    unmountViews();
    visit = avatarVisitOf(
      store,
      () => !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
      () => m.redraw(),
    );
    mountView(() =>
      m(App, { store, gestures, tour, visit, notePagesAgentWorking, host: "127.0.0.1:8000", protocol: "http:" }),
    );
    desktopWithTheChecklistPutAway();
    const homeLeft = avatar().style.left;
    await introduceTheChecklist();
    expect(checklistWindow().hasAttribute("data-window-arrival")).toBe(false);
    sayTheChecklistsHeight();
    advance(VISIT_MS);
    expectNoVisitDrawn(homeLeft);
    expect(animations).toHaveLength(0);
  });

  it.each<[string, () => Promise<void> | void]>([
    ["the tour starts", () => tour.start()],
    [
      "a press starts",
      () => (gestureListener as GestureListener).onPressStart({ kind: "shortcut", app: "docs", launch: "open" }),
    ],
    [
      "a shortcut is run from the keyboard",
      () => {
        const shortcut = document.querySelector('[data-shortcut="docs:new"]') as HTMLElement;
        shortcut.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
      },
    ],
    ["the window is minimized", () => store.minimizeWindow("win-5")],
    ["the overview opens", () => store.openOverview()],
    [
      "the window is closed",
      async () => {
        await store.closeWindow("win-5");
      },
    ],
  ])("ends at once, the avatar home with nothing left to run, when %s", async (_, interrupt) => {
    desktopWithTheChecklistPutAway();
    const homeLeft = avatar().style.left;
    await introduceTheChecklist();
    sayTheChecklistsHeight();
    advance(1000);
    expect(speech()?.getAttribute("data-avatar-speech")).toBe(LINE_1);

    await interrupt();
    await settle();
    m.redraw.sync();
    expect(avatar().getAttribute("data-avatar-away")).toBeNull();
    expect(avatar().style.left).toBe(homeLeft);
    expect(speech()).toBeNull();
    expect(animations.every((animation) => animation.cancel.mock.calls.length === 1)).toBe(true);
    expect(visit.isActive()).toBe(false);

    const startedBefore = animations.length;
    advance(VISIT_MS);
    expect(animations).toHaveLength(startedBefore);
    expect(avatar().style.left).toBe(homeLeft);
  });

  it.each<[string, boolean]>([
    ["a pointer's", true],
    ["the keyboard's", false],
  ])(
    "ends at once on %s press on the visiting avatar, which then shows the agent's window as at home",
    async (_, isPointer) => {
      desktopWithTheChecklistPutAway();
      const homeLeft = avatar().style.left;
      await introduceTheChecklist();
      sayTheChecklistsHeight();
      advance(1000);
      expect(avatar().getAttribute("data-avatar-away")).toBe("true");
      expect(avatar().getAttribute("data-focused")).toBe("false");

      const pressed = avatar();
      if (isPointer) {
        (gestureListener as GestureListener).onPressStart({ kind: "floating-entry", app: "buddy", element: pressed });
      }
      pressed.click();
      await settle();
      m.redraw.sync();

      expect(visit.isActive()).toBe(false);
      expect(speech()).toBeNull();
      expect(avatar().getAttribute("data-avatar-away")).toBeNull();
      expect(avatar().style.left).toBe(homeLeft);
      expect(avatar().getAttribute("data-focused")).toBe("true");
    },
  );

  it("keeps a window still held when a press starts, and slides it in alone once its page says its height", async () => {
    desktopWithTheChecklistPutAway();
    await introduceTheChecklist();
    (gestureListener as GestureListener).onPressStart({ kind: "shortcut", app: "docs", launch: "open" });
    m.redraw.sync();
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("held");

    sayTheChecklistsHeight();
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("sliding");
    advance(VISIT_MS);
    expect(checklistWindow().hasAttribute("data-window-arrival")).toBe(false);
    expect(animations).toHaveLength(0);
    expect(speech()).toBeNull();
  });

  it("ends at once, with nothing left to run, when the phone layout takes over", async () => {
    desktopWithTheChecklistPutAway();
    await introduceTheChecklist();
    sayTheChecklistsHeight();
    advance(1000);
    expect(speech()?.getAttribute("data-avatar-speech")).toBe(LINE_1);

    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    expect(document.querySelector("[data-phone-layout]")).not.toBeNull();
    expect(visit.isActive()).toBe(false);
    expect(animations.every((animation) => animation.cancel.mock.calls.length === 1)).toBe(true);

    store.setThemeMetrics(themeMetricsRecord(), { isPhone: false, isTouch: false });
    advance(VISIT_MS);
    expect(visit.isActive()).toBe(false);
    expect(speech()).toBeNull();
    expect(avatar().getAttribute("data-avatar-away")).toBeNull();
  });

  /** Give win-1's page room to be shown: every box measures as empty under jsdom, and a page over a content box
   *  with no area is hidden. */
  function giveTheDocsPageRoom(): void {
    const content = document.querySelector('[data-window-id="win-1"] [data-window-content]') as HTMLElement;
    content.getBoundingClientRect = () => ({ left: 100, top: 60, width: 500, height: 400 }) as DOMRect;
  }

  /** win-1's page flies the character it draws into the avatar (``shell:avatar-flight``). */
  function flyTheDocsPagesCharacter(): void {
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    window.dispatchEvent(
      new MessageEvent("message", {
        data: { type: SHELL_AVATAR_FLIGHT, box: { left: 300, top: 400, width: 96, height: 96 } },
        source: frame.contentWindow,
        origin: window.location.origin,
      }),
    );
  }

  it("ends before a page's character flies into the avatar, so the flight lands at home", async () => {
    desktopWithTheChecklistPutAway();
    const homeLeft = avatar().style.left;
    giveTheDocsPageRoom();
    await introduceTheChecklist();
    sayTheChecklistsHeight();
    advance(1000);
    expect(avatar().getAttribute("data-avatar-away")).toBe("true");
    const character = document.querySelector(FLOATING_CHARACTER_SELECTOR) as HTMLElement;
    const awayWhenMeasured: (string | null)[] = [];
    character.getBoundingClientRect = () => {
      awayWhenMeasured.push(avatar().getAttribute("data-avatar-away"));
      return { left: 900, top: 700, width: 48, height: 48 } as DOMRect;
    };

    flyTheDocsPagesCharacter();

    expect(document.querySelector("[data-avatar-flight]")).not.toBeNull();
    expect(awayWhenMeasured).toEqual([null]);
    expect(avatar().style.left).toBe(homeLeft);
    expect(speech()).toBeNull();
    expect(visit.isActive()).toBe(false);
  });

  it("leaves a window still held to slide in alone when a page's character flies into the avatar", async () => {
    desktopWithTheChecklistPutAway();
    giveTheDocsPageRoom();
    const character = document.querySelector(FLOATING_CHARACTER_SELECTOR) as HTMLElement;
    character.getBoundingClientRect = () => ({ left: 900, top: 700, width: 48, height: 48 }) as DOMRect;
    await introduceTheChecklist();

    flyTheDocsPagesCharacter();
    expect(document.querySelector("[data-avatar-flight]")).not.toBeNull();
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("held");

    sayTheChecklistsHeight();
    expect(checklistWindow().getAttribute("data-window-arrival")).toBe("sliding");
    expect(avatar().getAttribute("data-avatar-away")).toBeNull();
    expect(animations.some((animation) => animation.element === avatar())).toBe(false);
  });
});

describe("a page's word that the workspace's first conversation is following its script", () => {
  recordResizeObservers();
  afterEach(resetEmbedderRelayForTesting);

  it("reaches the tour from the page's shell:first-conversation-step, as the page's own word", () => {
    initEmbedderRelay();
    const heard = vi.spyOn(tour, "noteFirstConversationPending");
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    for (const [isPending, isTourAsked] of [
      [true, false],
      [false, true],
    ]) {
      window.dispatchEvent(
        new MessageEvent("message", {
          data: { type: SHELL_FIRST_CONVERSATION_STEP, isPending, isTourAsked },
          source: frame.contentWindow,
          origin: window.location.origin,
        }),
      );
    }

    expect(heard.mock.calls).toEqual([
      [true, true, false],
      [false, true, true],
    ]);
  });

  /** Post win-1's page's ``shell:start-tour`` to the shell. */
  function askToStartTour(): void {
    initEmbedderRelay();
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    window.dispatchEvent(
      new MessageEvent("message", {
        data: { type: SHELL_START_TOUR },
        source: frame.contentWindow,
        origin: window.location.origin,
      }),
    );
  }

  it("starts the tour for a page's shell:start-tour", () => {
    const started = vi.spyOn(tour, "start");

    askToStartTour();

    expect(started).toHaveBeenCalledTimes(1);
  });

  it("ignores a page's shell:start-tour in a solo shell, which draws no tour", async () => {
    unmountViews();
    await mountApp({ isDetached: true, soloWindowId: "win-1" });
    const started = vi.spyOn(tour, "start");

    askToStartTour();

    expect(started).not.toHaveBeenCalled();
    expect(tour.getState()).toEqual({ phase: "idle" });
  });

  it("ignores a page's shell:start-tour in the phone layout, which draws no tour either", () => {
    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    store.showOnPhone({ kind: "window", windowId: "win-1" });
    m.redraw.sync();
    const started = vi.spyOn(tour, "start");

    askToStartTour();

    expect(started).not.toHaveBeenCalled();
    expect(tour.getState()).toEqual({ phase: "idle" });
  });
});

describe("a page's coach card", () => {
  recordResizeObservers();
  afterEach(resetEmbedderRelayForTesting);

  /** Post win-1's page's ``shell:show-coach-card`` to the shell, at ``place``, and draw what it made of it. */
  function askForCoachCard(place: Record<string, string> = { chromeAnchor: "permissions" }): void {
    initEmbedderRelay();
    const frame = document.querySelector('iframe[data-live-page="win-1"]') as HTMLIFrameElement;
    window.dispatchEvent(
      new MessageEvent("message", {
        data: { type: SHELL_SHOW_COACH_CARD, text: "Your connections live here.", ...place },
        source: frame.contentWindow,
        origin: window.location.origin,
      }),
    );
    m.redraw.sync();
  }

  it("is drawn over the desktop from the page's shell:show-coach-card, and goes on Got it", () => {
    askForCoachCard();
    const card = document.querySelector<HTMLElement>("[data-tour-coach]");
    expect(card?.getAttribute("data-tour-coach")).toBe("permissions");
    expect(card?.textContent).toContain("Your connections live here.");

    document.querySelector<HTMLElement>("[data-tour-coach] [data-tour-next]")?.click();
    m.redraw.sync();
    expect(document.querySelector("[data-tour-coach]")).toBeNull();
  });

  it("is drawn at the avatar when the page names that target, and goes on Got it", () => {
    askForCoachCard({ target: "avatar" });
    const card = document.querySelector<HTMLElement>("[data-tour-coach]");
    expect(card?.getAttribute("data-tour-coach")).toBe("avatar");
    expect(card?.textContent).toContain("Your connections live here.");

    document.querySelector<HTMLElement>("[data-tour-coach] [data-tour-next]")?.click();
    m.redraw.sync();
    expect(document.querySelector("[data-tour-coach]")).toBeNull();
  });

  it("is dropped by a solo shell, which draws no card: nothing is left up that no button could take down", async () => {
    unmountViews();
    await mountApp({ isDetached: true, soloWindowId: "win-1" });

    askForCoachCard();

    expect(document.querySelector("[data-tour-coach]")).toBeNull();
    expect(tour.getState()).toEqual({ phase: "idle" });
  });

  it("is dropped by the phone layout, which draws no card either", () => {
    store.setThemeMetrics(themeMetricsRecord(), { isPhone: true, isTouch: true });
    m.redraw.sync();
    store.showOnPhone({ kind: "window", windowId: "win-1" });
    m.redraw.sync();

    askForCoachCard();

    expect(document.querySelector("[data-tour-coach]")).toBeNull();
    expect(tour.getState()).toEqual({ phase: "idle" });
  });
});

describe("a text sent from the launcher's field", () => {
  const buddy = appRecord("buddy", {
    launch_paths: [
      launchPathRecord({
        id: "main",
        label: "Send to buddy",
        path: "/api/intake",
        method: "POST",
        params: ["message"],
        text_param: "message",
      }),
    ],
  });

  beforeEach(() => {
    offerApps(api, socket, [appRecord("docs"), buddy]);
    m.redraw.sync();
  });

  function field(): HTMLElement {
    return document.querySelector("[data-launcher-field]") as HTMLElement;
  }

  function input(): HTMLTextAreaElement {
    return field().querySelector("textarea") as HTMLTextAreaElement;
  }

  function type(text: string): void {
    input().focus();
    input().value = text;
    input().dispatchEvent(new InputEvent("input", { bubbles: true }));
    m.redraw.sync();
  }

  /** Type ``text`` into the field and press Enter on the row it highlights, the primary text action. */
  async function send(text: string): Promise<void> {
    type(text);
    pressEnter();
    await settle();
    m.redraw.sync();
  }

  function pressEnter(): void {
    input().dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    m.redraw.sync();
  }

  function sends(): string[] {
    return api.calls.filter((call) => call.startsWith("launch:home:buddy:main"));
  }

  function toasts(): string[] {
    return [...document.querySelectorAll("[data-toast] .toast-message")].map((toast) => toast.textContent ?? "");
  }

  it("clears the field once the shell has taken it", async () => {
    await send("hello there");
    expect(sends()).toEqual([`launch:home:buddy:main:{"message":"hello there"}:new`]);
    expect(input().value).toBe("");
    expect(field().hasAttribute("data-sending")).toBe(false);
    expect(store.isLauncherOpen()).toBe(false);
    expect(toasts()).toEqual([]);
  });

  it("stays in the field when the send fails, with the user told why", async () => {
    api.launchFailures.push(new Error("buddy answered the launch with 500 instead of a page path"));
    await send("hello there");
    expect(sends()).toHaveLength(1);
    expect(input().value).toBe("hello there");
    expect(field().hasAttribute("data-sending")).toBe(false);
    expect(store.isLauncherOpen()).toBe(false);
    expect(toasts()).toEqual(["Buddy couldn't open that. Try again."]);
    // Still there to send again, which goes through.
    pressEnter();
    await settle();
    m.redraw.sync();
    expect(sends()).toHaveLength(2);
    expect(input().value).toBe("");
  });

  it("is cleared, and the toast says the message was sent, when the app took it but its window couldn't be opened", async () => {
    const sentence = "Your message was sent to Buddy, but its window couldn't be opened.";
    api.launchFailures.push(
      new HttpError(
        readFailure({
          status: 500,
          body: {
            detail: "buddy took the launch, but its window could not be recorded",
            user_facing_message: sentence,
            kind: "launched_not_opened",
          },
          rawText: null,
          requestKind: "change",
        }),
      ),
    );
    await send("hello there");
    expect(sends()).toHaveLength(1);
    expect(input().value).toBe("");
    expect(toasts()).toEqual([sentence]);
    expect(store.toasts.current()[0].actions.map((action) => action.label)).not.toContain("Open Buddy");
    // Enter on the cleared field sends nothing a second time.
    pressEnter();
    await settle();
    expect(sends()).toHaveLength(1);
  });

  describe("while no app has taken it", () => {
    const NOT_READY = "buddy answered the launch with 503 instead of a page path";

    beforeEach(() => {
      vi.useFakeTimers();
    });

    afterEach(() => {
      vi.useRealTimers();
    });

    it("is held in the field while it is asked again, where another Enter sends nothing, and cleared once taken", async () => {
      api.launchFailures.push(launchNotTaken(NOT_READY));
      await send("hello there");
      expect(sends()).toHaveLength(1);
      expect(field().hasAttribute("data-sending")).toBe(true);
      expect(input().value).toBe("hello there");
      expect(input().readOnly).toBe(true);
      expect(store.isLauncherOpen()).toBe(false);
      pressEnter();
      input().click();
      await settle();
      expect(sends()).toHaveLength(1);
      expect(store.isLauncherOpen()).toBe(false);

      await vi.advanceTimersByTimeAsync(1000);
      m.redraw.sync();
      expect(sends()).toHaveLength(2);
      expect(input().value).toBe("");
      expect(field().hasAttribute("data-sending")).toBe(false);
      expect(toasts()).toEqual([]);
    });

    it("is sent once by keys and presses that land before the field is next drawn", async () => {
      api.launchFailures.push(launchNotTaken(NOT_READY));
      const secondary = launchPathRecord({ ...buddy.launch_paths[0], id: "other", label: "Send to another" });
      offerApps(api, socket, [appRecord("docs"), { ...buddy, launch_paths: [...buddy.launch_paths, secondary] }]);
      type("docs");
      // The secondary chord sends the text; the Enter and the press after it reach the field as it was last drawn,
      // where Enter would run the highlighted launch row and clear the field.
      const area = input();
      area.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Enter", ctrlKey: true, bubbles: true, cancelable: true }),
      );
      area.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      area.click();
      await settle();
      m.redraw.sync();
      expect(api.calls.filter((call) => call.startsWith("launch:"))).toEqual([
        `launch:home:buddy:other:{"message":"docs"}:new`,
      ]);
      expect(store.isLauncherOpen()).toBe(false);
      expect(input().value).toBe("docs");
      expect(field().hasAttribute("data-sending")).toBe(true);
    });

    it("gives up after its time with the text still in the field, and the user told", async () => {
      api.launchFailures.push(...Array.from({ length: 100 }, () => launchNotTaken(NOT_READY)));
      await send("hello there");
      await vi.advanceTimersByTimeAsync(LAUNCHER_SEND_BUDGET_MS);
      m.redraw.sync();
      expect(input().value).toBe("hello there");
      expect(input().readOnly).toBe(false);
      expect(field().hasAttribute("data-sending")).toBe(false);
      expect(toasts()).toEqual(["Buddy couldn't open that. Try again."]);
    });
  });

  it("leaves a launch row as it was: the field is cleared at once", async () => {
    type("docs");
    api.refusal = "the shell is restarting";
    pressEnter();
    await settle();
    m.redraw.sync();
    expect(input().value).toBe("");
    expect(toasts()).toEqual(["Docs couldn't open that."]);
  });
});

describe("the view's removal", () => {
  it("stops the pages layer's focus watcher, so no tick of it outlives the document", async () => {
    unmountViews();
    const started = vi.spyOn(globalThis, "setInterval");
    const cleared = vi.spyOn(globalThis, "clearInterval");
    try {
      await mountApp();
      const watchers = started.mock.calls.flatMap(([, delay], idx) =>
        delay === FOCUS_WATCH_INTERVAL_MS ? [started.mock.results[idx].value] : [],
      );
      expect(watchers).toHaveLength(1);
      expect(cleared).not.toHaveBeenCalledWith(watchers[0]);
      unmountViews();
      expect(cleared).toHaveBeenCalledWith(watchers[0]);
    } finally {
      started.mockRestore();
      cleared.mockRestore();
    }
  });
});

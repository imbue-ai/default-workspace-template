import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OPEN_CORNER_INSET_PX, cascadeFrame, openFrame } from "../geometry/frames";
import { placementOf } from "../geometry/stack";
import { getPresentUsers, resetPresenceForTesting, setOwnIdentityForTesting } from "../model/Presence";
import { BUBBLE_LIFETIME_MS } from "../model/Bubbles";
import { resetChatsActivityForTesting, workingOn } from "../model/ChatsActivity";
import { currentResourceGauge, resetResourceGaugeForTesting } from "../model/resourceGauge";
import { OWNER_KEY, getRoster, resetRosterForTesting } from "../model/Roster";
import { TOAST_DURATION_MS } from "@imbue/workspace-ui/src/models/toasts";
import { notAnsweredSentence, readFailure } from "@imbue/workspace-ui/src/models/failure";
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import { askAgentToFix } from "@imbue/workspace-ui/src/app_contract";
import type { ReportedFailure } from "@imbue/workspace-ui/src/app_contract";
import { activeFocusedWindowId, activePlacements, barEntries, isLayoutDirty } from "../reducers/desktopState";
import { STILL_CONNECTING_NOTICE, resolveLaunchRun } from "../reducers/shortcuts";
import {
  FakeDesktopApi,
  FakeDesktopSocket,
  PINNED_WINDOW_FRAME,
  launchNotTaken,
  offerApps,
  settle,
} from "../testing/fakeShell";
import {
  appChatLaunchPathRecord,
  appRecord,
  chatLikeAppRecord,
  clientRecord,
  desktopRecord,
  launchPathRecord,
  placementRecord,
  presentUserRecord,
  rosterParticipantRecord,
  shortcutRecord,
  themeCatalog,
  themeMetricsRecord,
  themeRecord,
  windowRecord,
} from "../testing/records";
import { refusedWith } from "../testing/failures";
import { LaunchNotTakenError } from "../model/api";
import type { FailureNotice } from "../model/failures";
import type { PixelRect } from "../geometry/frames";
import type { AppRecord, BubbleWire, Frame, GridCell, LaunchPath, Placement, WindowSettings } from "../model/records";
import { STANDARD_WINDOW_SETTINGS } from "../model/records";
import { STANDARD_CHROME, type ThemeChrome } from "../model/themes";
import { RECONNECT_BASE_MS } from "@imbue/workspace-ui/src/models/backoff";
import {
  BOOT_REPORT_AFTER_MS,
  BOOT_RETRY_CAP_MS,
  DesktopStore,
  IMMERSIVE_REFUSED_NOTICE,
  LAUNCHER_SEND_BUDGET_MS,
  NO_CHAT_APP_REASON,
  NO_MENTION_APP_REASON,
  OTHER_WORKSPACE_LINK_NOTICE,
  SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE,
  STOP_VIEWING_FIRST_NOTICE,
  STOP_VIEWING_NOWHERE_NOTICE,
  STOP_VIEWING_UNANSWERED_NOTICE,
  TRAY_HOP_MS,
  VIEWPORT_REPORT_DEBOUNCE_MS,
  chooseInitialDesktopId,
} from "./DesktopStore";
import type { ImmersiveBridge, PopOutBridge, StoreDependencies } from "./DesktopStore";
import type { ClientStateReport } from "./socket";

const METRICS = themeMetricsRecord();
const MODES = { isPhone: false, isTouch: false };
const CLIENT = "client-1";
/** The viewer's participant key, as the heartbeat's answer names it. */
const VIEWER = "user:user-josh-0001";
const NO_LINK = { desktopId: null, open: null, launch: null };
const PLAIN_BAR = { mode: "bar", style: "plain", position: null, is_window_shown: true } as const;

const PAGE_ID = expect.stringMatching(/^page-[0-9a-f]{16}$/);

const APP_GONE_SENTENCE = "This app couldn't be found in this workspace, so nothing was changed.";

/** A refusal as the shell answers one written for people: its sentence, the developer's reason behind See details,
 *  the kind the desktop words it by, and whether the shell calls it routine (ordinary operation, which owes no
 *  help). */
function shellRefusal(status: number, detail: string, sentence: string, kind: string, isRoutine = false): HttpError {
  const routine = isRoutine ? { routine: true } : {};
  return refusedWith(status, { detail, user_facing_message: sentence, kind, ...routine });
}

/** A chat-like app, so the workspace has one an agent is asked through. */
const AGENT_APP = chatLikeAppRecord("chat");

/** What the shell puts in front of an ask about ``app``, pressed in ``windowId`` (null for a toast's). */
function askLead(app: string, displayName: string, windowId: string | null): string {
  const window = windowId === null ? "" : `, window \`${windowId}\``;
  return `/assist This is about the ${displayName} app (\`${app}\`${window}).\n\n`;
}

/** A report that moves the client, as the store sends one: with an id minted for it, made at the newest revision
 *  the window heard (any, unless the test says). */
function moveReport(
  activeDesktop: string,
  previousDesktop: string,
  revision: number = expect.any(Number),
): ClientStateReport {
  return {
    activeDesktop,
    previousDesktop,
    reportId: expect.stringMatching(/^report-[0-9a-f]{16}$/),
    isFollowing: false,
    pageId: PAGE_ID,
    revision,
  };
}

/** The report of a window that followed the client's stored desktop, which moves nothing. */
function followingReport(activeDesktop: string): ClientStateReport {
  return { activeDesktop, previousDesktop: "", reportId: null, isFollowing: true, pageId: PAGE_ID, revision: null };
}

/** Deliver the news that a client's stored desktop moved to ``desktopId`` at ``revision``, by the window report
 *  ``reportId`` (null for an op, an arrival, or another cause). */
function deliverDesktopNews(
  desktopId: string,
  revision: number,
  reportId: string | null = null,
  clientId = CLIENT,
): void {
  socket.deliver().onActiveDesktopChanged({ clientId, desktopId, revision, reportId });
}

function last<T>(items: readonly T[]): T | undefined {
  return items[items.length - 1];
}

let api: FakeDesktopApi;
let socket: FakeDesktopSocket;
let stores: DesktopStore[];
let reloads: number;
let bugReports: number;

/** The toasts every store of the test has on screen, oldest first. */
function notices(): string[] {
  return stores.flatMap((store) => store.toasts.current().map((toast) => toast.message));
}

type ExtraStoreDependencies = Pick<
  StoreDependencies,
  "popOut" | "soloWindowId" | "isSoloReopened" | "outsideLinks" | "reportBug" | "immersive"
>;

/** A store whose backdrop has not been measured yet, as a page's is until its desktop is first laid out. */
function makeUnmeasuredStore(redraw: () => void = () => undefined, extra: ExtraStoreDependencies = {}): DesktopStore {
  const store = new DesktopStore({
    clientId: CLIENT,
    api,
    socket,
    metrics: METRICS,
    modes: MODES,
    redraw,
    reloadInterface: () => void (reloads += 1),
    reportBug: () => void (bugReports += 1),
    ...extra,
  });
  stores.push(store);
  return store;
}

function makeStore(redraw: () => void = () => undefined, extra: ExtraStoreDependencies = {}): DesktopStore {
  const store = makeUnmeasuredStore(redraw, extra);
  store.setBackdropSize({ width: 1000, height: 800 });
  return store;
}

/** A store whose pull-out conversation is recorded: every ask in ``calls``, every detached-set report in
 *  ``reports``; opened to show ``soloWindowId`` alone when given. */
function makePopOutStore(
  soloWindowId: string | null = null,
  isSoloReopened = false,
): {
  store: DesktopStore;
  calls: unknown[];
  reports: unknown[];
} {
  const calls: unknown[] = [];
  const reports: unknown[] = [];
  const popOut: PopOutBridge = {
    requestPopOut: (request) => calls.push(["request", request]),
    beginWindowDrag: (request) => calls.push(["drag", request]),
    endWindowDrag: (windowId, isDetached, isCancelled) => calls.push(["ended", windowId, isDetached, isCancelled]),
    reportDetachedWindows: (windows) => reports.push(windows),
  };
  return { store: makeStore(() => undefined, { popOut, soloWindowId, isSoloReopened }), calls, reports };
}

/** Where each shortcut is drawn right now, as ``"<column>,<row>"`` by app name. */
function cellsByApp(store: DesktopStore): Record<string, string> {
  return Object.fromEntries(
    store.placedShortcuts().map((entry) => [entry.shortcut.target.app, `${entry.cell.column},${entry.cell.row}`]),
  );
}

/** A started store; the apps come from the inventory (``api.apps``), no socket message needed. */
async function startedStore(redraw: () => void = () => undefined): Promise<DesktopStore> {
  const store = makeStore(redraw);
  await store.start(NO_LINK);
  return store;
}

beforeEach(() => {
  vi.useFakeTimers();
  api = new FakeDesktopApi();
  socket = new FakeDesktopSocket();
  stores = [];
  reloads = 0;
  bugReports = 0;
  api.apps = [appRecord("docs"), appRecord("notes")];
  api.desktops = [
    desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-2", "notes", "/b")] }),
    desktopRecord("work"),
  ];
  api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-1")] });
});

afterEach(() => {
  resetPresenceForTesting();
  resetRosterForTesting();
  resetChatsActivityForTesting();
  resetResourceGaugeForTesting();
  vi.useRealTimers();
});

describe("bootstrap", () => {
  it("arrives first, reads the inventory, lands on the desktop the shell answers, reports it, and fetches its layout", async () => {
    api.clients = [
      clientRecord(CLIENT, { active_desktop: "work" }),
      clientRecord("other", { active_desktop: "home" }),
    ];
    const store = await startedStore();
    // The arrival is posted before the inventory is read (it may seed a desktop); the avatar read is independent.
    expect(api.calls.indexOf("arrive")).toBeGreaterThanOrEqual(0);
    expect(api.calls.indexOf("arrive")).toBeLessThan(api.calls.indexOf("fetchInventory"));
    expect(api.calls.filter((call) => call === "fetchInventory")).toHaveLength(1);
    expect(api.calls).not.toContain("fetchClients");
    expect(store.getState().activeDesktopId).toBe("work");
    expect(socket.reports).toEqual([moveReport("work", "")]);
    expect(store.getState().isLayoutLoaded).toBe(true);
    expect(store.getReplacedDesktop()).toBeNull();
  });

  it("knows the apps from the inventory, so a desktop is complete with a socket that never connects", async () => {
    const store = await startedStore();
    // Nothing was delivered over the socket: the apps, the desktops, and the layout all came over REST.
    expect(socket.handlers).not.toBeNull();
    expect(store.getState().isAppsLoaded).toBe(true);
    expect(store.getState().apps.map((app) => app.name)).toEqual(["docs", "notes"]);
    expect(resolveLaunchRun(store.getState(), "notes", "new", "new")).toEqual({
      kind: "open",
      app: "notes",
      launch: "new",
    });
    await store.runLaunch("gone", "new", "focus");
    expect(notices()).toEqual(["This shortcut's app couldn't be found in this workspace, so nothing was opened."]);
  });

  it("is connecting, not missing apps, until the inventory answers; the socket's app list also ends the wait", async () => {
    const answerReads = api.holdReads();
    const store = makeStore();
    const starting = store.start(NO_LINK);
    await settle();
    expect(store.getState().isAppsLoaded).toBe(false);
    expect(resolveLaunchRun(store.getState(), "docs", "new", "focus")).toEqual({ kind: "connecting" });
    await store.runLaunch("docs", "new", "focus");
    expect(notices()).toEqual([STILL_CONNECTING_NOTICE]);
    let isAppsLoaded = false;
    void store.whenAppsLoaded().then(() => {
      isAppsLoaded = true;
    });
    socket.deliver().onAppsUpdated([appRecord("docs")]);
    await settle();
    expect(isAppsLoaded).toBe(true);
    expect(store.getState().isAppsLoaded).toBe(true);
    answerReads();
    await starting;
    expect(store.getState().apps.map((app) => app.name)).toEqual(["docs", "notes"]);
  });

  it("lands a first-time user on the desktop the shell seeded for them, and notices a replaced one until dismissed", async () => {
    const seeded = desktopRecord("alice-2", { name: "Alice 2" });
    api.arrival = { created_desktop: seeded, replaced_desktop_name: "Alice" };
    const redraws: number[] = [];
    const store = await startedStore(() => redraws.push(1));
    expect(store.getState().desktops.map((desktop) => desktop.id)).toEqual(["home", "work", "alice-2"]);
    expect(store.getState().activeDesktopId).toBe("alice-2");
    expect(store.getReplacedDesktop()).toEqual({ replacedName: "Alice", seededName: "Alice 2" });
    const before = redraws.length;
    store.dismissReplacedDesktopNotice();
    expect(store.getReplacedDesktop()).toBeNull();
    expect(redraws.length).toBe(before + 1);
  });

  it("the notice names the seeded desktop even when a deep link lands the client elsewhere", async () => {
    api.arrival = { created_desktop: desktopRecord("alice", { name: "Alice" }), replaced_desktop_name: "Alice" };
    const store = makeStore();
    await store.start({ desktopId: "work", open: null, launch: null });
    expect(store.getState().activeDesktopId).toBe("work");
    expect(store.getReplacedDesktop()).toEqual({ replacedName: "Alice", seededName: "Alice" });
  });

  it("falls back to the recorded desktop when the arrival cannot be settled", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "work" })];
    const store = makeStore();
    api.refusal = "shell down";
    const started = store.start(NO_LINK);
    api.refusal = null;
    await started;
    // The arrival was refused; the reads that followed were not, and the client's recorded desktop is the landing.
    expect(api.calls).toContain("arrive");
    expect(store.getState().activeDesktopId).toBe("work");
  });

  it("a deep link's desktop wins, and its open and launch run against the inventory's apps", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "work" })];
    const store = makeStore();
    await store.start({
      desktopId: "home",
      open: { app: "docs", path: "/a" },
      launch: { app: "notes", launch: "new" },
    });
    expect(store.getState().activeDesktopId).toBe("home");
    // The open goes straight to the windows route; the launch goes through the launch route, which opens.
    expect(api.calls.filter((call) => call.startsWith("openWindow") || call.startsWith("launch"))).toEqual([
      "openWindow:home:docs:/a:focus",
      "launch:home:notes:new:{}:new",
      "openWindow:home:notes:/new:new",
    ]);
  });

  it("re-reports the client state when the socket reconnects, and takes the layout written while it was down", async () => {
    const store = await startedStore();
    socket.deliver().onConnected();
    expect(socket.reports.map((report) => report.activeDesktop)).toEqual(["home", "home"]);
    expect(store.getState().isDesktopsLoaded).toBe(true);
    // The first connect leaves the fetch to the bootstrap; a reconnect reads the layout again.
    expect(api.calls.filter((call) => call === "fetchPlacements:home")).toHaveLength(1);
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-2")] });
    socket.deliver().onConnected();
    await settle();
    expect(api.calls.filter((call) => call === "fetchPlacements:home")).toHaveLength(2);
    expect(activeFocusedWindowId(store.getState())).toBe("win-2");
  });

  it("adopts the desktop the shell recorded for the client while the socket was down, rather than asserting its own", async () => {
    const store = await startedStore();
    socket.deliver().onConnected();
    // Another window of this client switched to work meanwhile; the push never reached this one.
    api.clients = [clientRecord(CLIENT, { active_desktop: "work", desktop_revision: 1 })];
    api.writeLayout("work", CLIENT, { updated_at: null, placements: [] });
    socket.deliver().onConnected();
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(last(socket.reports)).toEqual(followingReport("work"));
    expect(api.calls).toContain("fetchPlacements:work");
    expect(store.getState().isLayoutLoaded).toBe(true);
  });

  it("keeps trying a startup read nothing answered, on a timer that grows, until one answers, and then stops", async () => {
    const unanswered = new HttpError(
      readFailure({ status: 502, body: null, rawText: "Backend connection lost", requestKind: "read" }),
    );
    api.refusal = unanswered;
    const store = makeStore();
    await store.start(NO_LINK);
    const reads = (): number => api.calls.filter((call) => call === "fetchInventory").length;
    // "Trying again…", the reason behind See details, owing nothing yet: the retry is the timer's.
    expect(store.getBootFailure()).toEqual({
      message: "The workspace is not responding right now. Trying again\u2026",
      details: "HTTP 502\nBackend connection lost",
      isHelpOwed: false,
    });
    expect(reads()).toBe(1);

    // The waits double from two seconds and stop growing at fifteen.
    let elapsed = 0;
    for (const wait of [2_000, 4_000, 8_000, 15_000, 15_000]) {
      vi.advanceTimersByTime(wait - 1);
      await settle();
      const before = reads();
      vi.advanceTimersByTime(1);
      await settle();
      expect(reads()).toBe(before + 1);
      elapsed += wait;
    }
    expect(elapsed).toBeLessThan(BOOT_REPORT_AFTER_MS);
    expect(store.getBootFailure()?.isHelpOwed).toBe(false);
    // After about a minute of it, the notice owes a way out (Report a bug, no agent being reachable).
    vi.advanceTimersByTime(BOOT_REPORT_AFTER_MS - elapsed);
    await settle();
    expect(store.getBootFailure()?.isHelpOwed).toBe(true);

    api.refusal = null;
    vi.advanceTimersByTime(BOOT_RETRY_CAP_MS);
    await settle();
    expect(store.getBootFailure()).toBeNull();
    expect(store.getState().activeDesktopId).toBe("home");
    const readsWhenLanded = reads();
    vi.advanceTimersByTime(BOOT_RETRY_CAP_MS * 4);
    await settle();
    expect(reads()).toBe(readsWhenLanded);
  });

  it("tries a startup read nothing answered again at once when the socket connects, and leaves no timer behind", async () => {
    api.refusal = new HttpError(readFailure({ status: 0, body: null, rawText: null, requestKind: "read" }));
    const store = makeStore();
    await store.start(NO_LINK);
    const reads = (): number => api.calls.filter((call) => call === "fetchInventory").length;
    expect(store.getBootFailure()).not.toBeNull();
    expect(reads()).toBe(1);

    api.refusal = null;
    socket.deliver().onConnected();
    await settle();
    expect(reads()).toBe(2);
    expect(store.getBootFailure()).toBeNull();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(store.getState().isLayoutLoaded).toBe(true);
    // The timer that would have tried again was let go of with the read that answered.
    vi.advanceTimersByTime(BOOT_RETRY_CAP_MS * 4);
    await settle();
    expect(reads()).toBe(2);
  });

  it("chooses the first desktop when nothing names one", () => {
    const desktops = [desktopRecord("a"), desktopRecord("b")];
    expect(chooseInitialDesktopId(desktops, "zzz", "zzz")).toBe("a");
    expect(chooseInitialDesktopId(desktops, null, "b")).toBe("b");
    expect(chooseInitialDesktopId(desktops, "b", "a")).toBe("b");
    expect(chooseInitialDesktopId([], "b", "a")).toBeNull();
  });
});

describe("saving", () => {
  it("saves a gesture after the debounce with the stamp it was based on, and takes the new stamp", async () => {
    const store = await startedStore();
    const base = store.getState().layout.updated_at;
    store.minimizeWindow("win-1");
    expect(isLayoutDirty(store.getState())).toBe(true);
    expect(api.calls.filter((call) => call.startsWith("savePlacements"))).toEqual([]);
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    expect(api.calls.filter((call) => call.startsWith("savePlacements"))).toHaveLength(1);
    expect(isLayoutDirty(store.getState())).toBe(false);
    expect(store.getState().layout.updated_at).not.toBe(base);
    expect(api.layoutOf("home", CLIENT).placements[0].is_minimized).toBe(true);
  });

  it("a stream of broadcasts while a save waits does not push the save back", async () => {
    const store = await startedStore();
    store.minimizeWindow("win-1");
    for (let round = 0; round < 5; round += 1) {
      await vi.advanceTimersByTimeAsync(100);
      socket.deliver().onDesktopsUpdated([...store.getState().desktops]);
      socket.deliver().onAppsUpdated([appRecord("docs"), appRecord("notes")]);
    }
    await settle();
    expect(api.calls.filter((call) => call.startsWith("savePlacements"))).toHaveLength(1);
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("takes the shell's layout when a save is refused as stale", async () => {
    const store = await startedStore();
    // The shell wrote a newer layout meanwhile (an agent op).
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-2")] });
    store.minimizeWindow("win-1");
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    expect(
      activePlacements(store.getState()).map((placement) => [placement.window_id, placement.is_minimized]),
    ).toEqual([
      ["win-1", true],
      ["win-2", false],
    ]);
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("reads the layout again when a read taken before its own save is answered after that save", async () => {
    const store = await startedStore();
    store.minimizeWindow("win-1");
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    // The shell announces a write of its own (a page's reported path), and this window's read of it reaches the
    // shell before the save of the gesture below, and is answered after that save is.
    const answerRead = api.holdLayoutAnswers();
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-0000000000000000" });
    store.restoreWindow("win-1");
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    expect(api.layoutOf("home", CLIENT).placements[0].is_minimized).toBe(false);
    api.layoutAnswerGate = null;
    answerRead();
    await settle();
    expect(placementOf(store.getState().layout, "win-1").is_minimized).toBe(false);
    expect(store.getState().layout.updated_at).toBe(api.layoutOf("home", CLIENT).updated_at);
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("ignores the broadcast of its own save and refetches for anyone else's", async () => {
    const store = await startedStore();
    store.minimizeWindow("win-1");
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    const ownSaveId = api.calls.find((call) => call.startsWith("savePlacements"))?.split(":")[2] ?? "";
    const fetchesBefore = api.calls.filter((call) => call.startsWith("fetchPlacements")).length;
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: ownSaveId });
    socket
      .deliver()
      .onPlacementsUpdated({ desktopId: "home", clientId: "someone-else", saveId: "save-0000000000000000" });
    socket.deliver().onPlacementsUpdated({ desktopId: "work", clientId: CLIENT, saveId: "save-0000000000000000" });
    await settle();
    expect(api.calls.filter((call) => call.startsWith("fetchPlacements")).length).toBe(fetchesBefore);

    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-2", { state: "MAXIMIZED" })],
    });
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-1111111111111111" });
    await settle();
    expect(activePlacements(store.getState()).find((placement) => placement.window_id === "win-2")?.state).toBe(
      "MAXIMIZED",
    );
  });

  it("flushes a pending save before switching desktops, and reports the switch with its previous desktop", async () => {
    const store = await startedStore();
    store.minimizeWindow("win-1");
    await store.switchDesktop("work");
    expect(api.layoutOf("home", CLIENT).placements[0].is_minimized).toBe(true);
    expect(last(socket.reports)).toEqual(moveReport("work", "home"));
    expect(store.getState().activeDesktopId).toBe("work");
  });
});

describe("location reports", () => {
  it("posts a report that differs from the stored record, and none that says what is stored", async () => {
    const store = await startedStore();
    expect(await store.reportLocation("win-1", "/a", "")).toBe(true);
    expect(await store.reportLocation("win-1", "/a", "Plan")).toBe(true);
    expect(api.calls.filter((call) => call.startsWith("reportWindowLocation"))).toEqual([
      "reportWindowLocation:home:win-1:client-1:/a:Plan",
    ]);
    // The answer is taken at once, ahead of the broadcast.
    const windows = store.getState().desktops[0].windows;
    expect(windows.find((window) => window.id === "win-1")?.title).toBe("Plan");
  });

  /** A started store whose home desktop holds one independent pinned window, ``win-1``. */
  async function independentStore(): Promise<DesktopStore> {
    api.desktops = [
      desktopRecord("home", {
        windows: [windowRecord("win-1", "docs", "/", { is_pinned: true, scope: "independent" })],
      }),
      desktopRecord("work"),
    ];
    return startedStore();
  }

  it("an independent window's report is this client's own: kept beside the layout, never on the shared record", async () => {
    const store = await independentStore();
    expect(await store.reportLocation("win-1", "/?doc=2", "Second")).toBe(true);
    expect(api.calls).toContain("reportWindowLocation:home:win-1:client-1:/?doc=2:Second");
    expect(store.getState().desktops[0].windows[0].path).toBe("/");
    expect(store.getState().layout.window_paths).toEqual({ "win-1": { path: "/?doc=2", title: "Second" } });
    expect(isLayoutDirty(store.getState())).toBe(false);
    // The same report again is not posted: the client's own path already says so.
    expect(await store.reportLocation("win-1", "/?doc=2", "Second")).toBe(true);
    expect(api.calls.filter((call) => call.startsWith("reportWindowLocation"))).toHaveLength(1);
    // The shell's announcement of the write refetches the layout, whose stamp is unchanged but whose paths moved.
    api.windowPaths.set("client-1/win-1", { path: "/?doc=3", title: "Third" });
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-shell" });
    await settle();
    expect(store.getState().layout.window_paths).toEqual({ "win-1": { path: "/?doc=3", title: "Third" } });
    expect(store.getLayoutLoadsRevision()).toBe(2);
  });

  it("a stored path announced while a gesture waits to be saved does not throw the gesture away", async () => {
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [] });
    const store = await independentStore();
    // The entry click restores the window; its page then reports where it is before the debounce has saved.
    store.restoreWindow("win-1");
    expect(isLayoutDirty(store.getState())).toBe(true);
    await store.reportLocation("win-1", "/?doc=2", "Second");
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-shell" });
    await settle();
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    expect(isLayoutDirty(store.getState())).toBe(true);
    expect(store.getState().layout.window_paths).toEqual({ "win-1": { path: "/?doc=2", title: "Second" } });
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    expect(api.layoutOf("home", CLIENT).placements.map((placement) => placement.window_id)).toEqual(["win-1"]);
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("a refused report answers false and changes nothing", async () => {
    const store = await startedStore();
    api.refusal = "no such window";
    expect(await store.reportLocation("win-1", "/?doc=2", "")).toBe(false);
    expect(store.getState().desktops[0].windows[0].path).toBe("/a");
  });
});

describe("a deleted active desktop", () => {
  it("lands on the first remaining desktop, reports the move, and fetches that layout", async () => {
    const store = await startedStore();
    api.writeLayout("work", CLIENT, { updated_at: null, placements: [] });
    socket.deliver().onDesktopsUpdated([store.getState().desktops[1]]);
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(last(socket.reports)).toEqual(moveReport("work", ""));
    expect(store.getState().isLayoutLoaded).toBe(true);
  });
});

describe("opening", () => {
  it("opens through the shell, places the window on top at once, and takes the shell's stamp", async () => {
    const store = await startedStore();
    const windowId = await store.openWindowAt("docs", "/new", "new");
    await settle();
    expect(windowId).not.toBeNull();
    expect(api.calls).toContain("openWindow:home:docs:/new:new");
    const placements = activePlacements(store.getState());
    expect(last(placements)).toMatchObject({ window_id: windowId, frame: cascadeFrame(1), is_minimized: false });
    expect(store.getState().layout.updated_at).toBe(api.layoutOf("home", CLIENT).updated_at);
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("saves a gesture still waiting in the debounce before opening, so the refetch keeps it", async () => {
    const store = await startedStore();
    store.minimizeWindow("win-1");
    const windowId = await store.openWindowAt("docs", "/new", "new");
    await settle();
    const stored = api.layoutOf("home", CLIENT).placements;
    expect(stored.find((placement) => placement.window_id === "win-1")?.is_minimized).toBe(true);
    expect(last(stored)?.window_id).toBe(windowId);
    expect(activePlacements(store.getState()).find((placement) => placement.window_id === "win-1")?.is_minimized).toBe(
      true,
    );
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("a focus open of a window already at the path raises it instead", async () => {
    const store = await startedStore();
    const windowId = await store.openWindowAt("notes", "/b", "focus");
    expect(windowId).toBe("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-2");
  });

  it("a focus shortcut raises the app's most recent window, and opens only when there is none", async () => {
    const store = await startedStore();
    await store.runLaunch("docs", "new", "focus");
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    expect(api.calls.filter((call) => call.startsWith("launch"))).toEqual([]);
    await store.switchDesktop("work");
    await store.runLaunch("docs", "new", "focus");
    // The launch asks the shell to find the app's window on the desktop (one another client opened counts) and
    // opens only when there is none.
    expect(api.calls).toContain("launch:work:docs:new:{}:focus");
    expect(api.calls).toContain("openWindow:work:docs:/new:focus");
  });

  it("a launch-path row of a one-window app lands in the window the desktop holds, whichever client opened it", async () => {
    api.apps = [
      appRecord("screen", {
        default_shortcuts: [{ launch: "screen", mode: "focus" }],
        launch_paths: [launchPathRecord({ id: "screen", label: "Screen", path: "/" })],
      }),
    ];
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-7", "screen", "/")] })];
    // This client never placed win-7: another client opened it.
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [] });
    const store = await startedStore();
    await store.runLaunchRow("screen", "screen");
    expect(api.calls).toContain("launch:home:screen:screen:{}:focus");
    expect(api.calls).toContain("openWindow:home:screen:/:focus");
    expect(activeFocusedWindowId(store.getState())).toBe("win-7");
    expect(store.getState().desktops.find((desktop) => desktop.id === "home")?.windows).toHaveLength(1);
  });

  /** A store whose home desktop holds buddy's independent pinned window, win-9, minimized for this client. */
  async function storeWithPinnedBuddy(): Promise<DesktopStore> {
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("win-1", "docs", "/a"),
          windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "independent" }),
        ],
      }),
    ];
    return startedStore();
  }

  it("a launch-path row opens a new window, or raises the pinned window when its path is the pin's", async () => {
    const store = await storeWithPinnedBuddy();
    socket.deliver().onAppsUpdated([appRecord("docs", { default_shortcuts: [{ launch: "new", mode: "new" }] })]);
    await store.runLaunchRow("docs", "new");
    expect(api.calls).toContain("launch:home:docs:new:{}:new");
    socket.deliver().onAppsUpdated([
      appRecord("buddy", {
        pin: { path: "/", style: "plain", scope: "independent", default_mode: "bar" },
        launch_paths: [launchPathRecord({ id: "root", label: "Buddy", path: "/" })],
      }),
    ]);
    const launchesBefore = api.calls.filter((call) => call.startsWith("launch")).length;
    await store.runLaunchRow("buddy", "root");
    expect(api.calls.filter((call) => call.startsWith("launch"))).toHaveLength(launchesBefore);
    expect(activePlacements(store.getState()).find((placement) => placement.window_id === "win-9")?.is_minimized).toBe(
      false,
    );
    await store.runLaunchRow("buddy", "missing");
    expect(last(notices())).toBe("Buddy changed while this menu was open, so nothing was opened.");
  });

  it("a free-text row launches into this client's view of the app's pinned window", async () => {
    const store = await storeWithPinnedBuddy();
    offerApps(api, socket, [
      appRecord("buddy", {
        pin: { path: "/", style: "plain", scope: "independent", default_mode: "bar" },
        launch_paths: [launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" })],
      }),
    ]);
    expect(await store.runFreeText("buddy", "new", "hello there")).toBe(true);
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:buddy:new:{"message":"hello there"}:window:win-9`,
    );
    expect(api.calls.filter((call) => call.startsWith("openWindow"))).toEqual([]);
    // The page the shell answered is applied as this client's own navigation, so the pinned page follows it.
    expect(store.takeOwnNavigation()).toEqual({ windowId: "win-9", path: "/new?message=hello+there" });
    expect(activePlacements(store.getState()).find((placement) => placement.window_id === "win-9")?.is_minimized).toBe(
      false,
    );
    // Empty text runs the launch path with no text param at all.
    expect(await store.runFreeText("buddy", "new", "")).toBe(true);
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(`launch:home:buddy:new:{}:window:win-9`);
    // A text over a GET launch path's path bound is refused here, before the shell sees it.
    expect(await store.runFreeText("buddy", "new", "x".repeat(2100))).toBe(false);
    expect(last(notices())).toBe("Too long to send from here");
    // A POST launch path carries the text in a body: no bound, and the window lands where the app answers.
    offerApps(api, socket, [
      appRecord("buddy", {
        pin: { path: "/", style: "plain", scope: "independent", default_mode: "bar" },
        launch_paths: [
          launchPathRecord({
            id: "new",
            path: "/api/intake",
            method: "POST",
            params: ["message"],
            presets: { target: "new_chat" },
            text_param: "message",
          }),
        ],
      }),
    ]);
    api.postLaunchAnswer = "/?chat=agent-1";
    expect(await store.runFreeText("buddy", "new", "x".repeat(2100))).toBe(true);
    expect(store.takeOwnNavigation()).toEqual({ windowId: "win-9", path: "/?chat=agent-1" });
  });

  it("a free-text row opens a new window for an app with no pinned window here, and launches into a linked one", async () => {
    const store = await startedStore();
    offerApps(api, socket, [
      appRecord("docs", {
        launch_paths: [launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" })],
      }),
      appRecord("buddy", {
        pin: { path: "/", style: "plain", scope: "linked", default_mode: "bar" },
        launch_paths: [launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" })],
      }),
    ]);
    expect(await store.runFreeText("docs", "new", "hello")).toBe(true);
    expect(api.calls).toContain(`launch:home:docs:new:{"message":"hello"}:new`);
    expect(api.calls).toContain("openWindow:home:docs:/new?message=hello:new");
    // A linked pinned window is launched into too: the page a launch answers is pure, so the clients following
    // it run nothing.
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "linked" })] }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    expect(await store.runFreeText("buddy", "new", "hi")).toBe(true);
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:buddy:new:{"message":"hi"}:window:win-9`,
    );
    expect(store.getState().desktops[0].windows[0].path).toBe("/new?message=hi");
  });

  const NOT_READY = "buddy answered the launch with 503 instead of a page path";

  /** A started store whose buddy app has a pinned window and a POST free-text row, as the chat app has. */
  async function storeWithIntakeBuddy(): Promise<DesktopStore> {
    const store = await storeWithPinnedBuddy();
    offerApps(api, socket, [
      appRecord("buddy", {
        pin: { path: "/", style: "plain", scope: "independent", default_mode: "bar" },
        launch_paths: [
          launchPathRecord({
            id: "main",
            path: "/api/intake",
            method: "POST",
            params: ["message"],
            text_param: "message",
          }),
        ],
      }),
    ]);
    api.postLaunchAnswer = "/?chat=agent-1";
    return store;
  }

  function buddyLaunches(): string[] {
    return api.calls.filter((call) => call.startsWith("launch:home:buddy:main"));
  }

  it("the launcher's text is asked again while no app has taken it, and sent once", async () => {
    const store = await storeWithIntakeBuddy();
    api.launchFailures.push(launchNotTaken(NOT_READY), launchNotTaken(NOT_READY));
    const sent = store.sendLauncherText("buddy", "main", "hello there");
    await settle();
    expect(store.isLauncherSending()).toBe(true);
    expect(buddyLaunches()).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(999);
    expect(buddyLaunches()).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(buddyLaunches()).toHaveLength(2);
    // Further apart each time.
    await vi.advanceTimersByTimeAsync(1999);
    expect(buddyLaunches()).toHaveLength(2);
    expect(store.isLauncherSending()).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(await sent).toBe(true);
    expect(buddyLaunches()).toEqual(Array(3).fill(`launch:home:buddy:main:{"message":"hello there"}:window:win-9`));
    expect(store.isLauncherSending()).toBe(false);
    expect(store.takeOwnNavigation()).toEqual({ windowId: "win-9", path: "/?chat=agent-1" });
    expect(notices()).toEqual([]);
    // Taken: nothing asks again.
    await vi.advanceTimersByTimeAsync(LAUNCHER_SEND_BUDGET_MS);
    expect(buddyLaunches()).toHaveLength(3);
  });

  it("the launcher's text is given up after its time, with the user told once", async () => {
    const store = await storeWithIntakeBuddy();
    api.launchFailures.push(...Array.from({ length: 100 }, () => launchNotTaken(NOT_READY)));
    let isSent: boolean | null = null;
    void store.sendLauncherText("buddy", "main", "hello there").then((answer) => {
      isSent = answer;
    });
    await vi.advanceTimersByTimeAsync(LAUNCHER_SEND_BUDGET_MS - 1);
    expect(isSent).toBeNull();
    expect(store.isLauncherSending()).toBe(true);
    expect(notices()).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(isSent).toBe(false);
    expect(store.isLauncherSending()).toBe(false);
    expect(notices()).toEqual(["Couldn't send that to Buddy, so your text is still in the box. Try again."]);
    const asked = buddyLaunches().length;
    expect(asked).toBeGreaterThan(5);
    expect(asked).toBeLessThan(20);
    await vi.advanceTimersByTimeAsync(LAUNCHER_SEND_BUDGET_MS);
    expect(buddyLaunches()).toHaveLength(asked);
  });

  it("the launcher's text is not asked again after a refusal, or any failure that may follow an app taking it", async () => {
    const store = await storeWithIntakeBuddy();
    api.launchFailures.push(
      new HttpError(
        readFailure({
          status: 400,
          body: { detail: "buddy refused the launch: no such chat" },
          rawText: null,
          requestKind: "change",
        }),
      ),
    );
    expect(await store.sendLauncherText("buddy", "main", "hello there")).toBe(false);
    expect(store.isLauncherSending()).toBe(false);
    expect(notices()).toEqual(["Couldn't send that to Buddy, so your text is still in the box."]);
    await vi.advanceTimersByTimeAsync(LAUNCHER_SEND_BUDGET_MS);
    expect(buddyLaunches()).toHaveLength(1);
  });

  it("the launcher sends one text at a time: a second, while one is on its way or waiting, sends nothing", async () => {
    const store = await storeWithIntakeBuddy();
    let answerLaunch: () => void = () => undefined;
    api.launchGate = new Promise((resolve) => {
      answerLaunch = resolve;
    });
    api.launchFailures.push(launchNotTaken(NOT_READY));
    const sent = store.sendLauncherText("buddy", "main", "hello there");
    await settle();
    // In flight.
    expect(await store.sendLauncherText("buddy", "main", "hello there")).toBe(false);
    api.launchGate = null;
    answerLaunch();
    await settle();
    // Waiting to be asked again.
    expect(store.isLauncherSending()).toBe(true);
    expect(await store.sendLauncherText("buddy", "main", "hello there")).toBe(false);
    expect(buddyLaunches()).toHaveLength(1);
    // The menu, whose rows would run over the text on its way, stays shut until the send ends.
    store.openLauncher();
    expect(store.isLauncherOpen()).toBe(false);
    await vi.advanceTimersByTimeAsync(1000);
    expect(await sent).toBe(true);
    expect(buddyLaunches()).toHaveLength(2);
    expect(notices()).toEqual([]);
    store.openLauncher();
    expect(store.isLauncherOpen()).toBe(true);
  });

  it("a free-text row run by a page or the phone's sheet is asked once", async () => {
    const store = await storeWithIntakeBuddy();
    api.launchFailures.push(launchNotTaken(NOT_READY));
    expect(await store.runFreeText("buddy", "main", "hello there")).toBe(false);
    expect(store.isLauncherSending()).toBe(false);
    expect(notices()).toEqual(["Couldn't send that to Buddy."]);
    await vi.advanceTimersByTimeAsync(LAUNCHER_SEND_BUDGET_MS);
    expect(buddyLaunches()).toHaveLength(1);
  });

  it("adds Chat's retry advice where nothing on screen sends again, and leaves it off beside a Try again", async () => {
    const store = await storeWithIntakeBuddy();
    // The chat's intake leaves the advice out of its sentence and says when to send again; the shell passes both on.
    const notTaken = (): HttpError =>
      new HttpError(
        readFailure({
          status: 400,
          body: {
            detail: "buddy refused the launch: the agent did not take the message",
            user_facing_message: "Chat couldn't take this.",
            retry_advice: "now",
          },
          rawText: null,
          requestKind: "change",
        }),
      );
    const stillStarting = (): LaunchNotTakenError =>
      new LaunchNotTakenError(
        readFailure({
          status: 502,
          body: {
            detail: "buddy answered the launch with 503: agent list not read",
            user_facing_message: "Chat is still starting in this workspace.",
            routine: true,
            retry_advice: "soon",
          },
          rawText: null,
          requestKind: "change",
        }),
      );
    const told = (): [string, string[]] | undefined => {
      const toast = last(store.toasts.current());
      return toast === undefined ? undefined : [toast.message, toast.actions.map((action) => action.label)];
    };

    // The launcher's field keeps the text, and its Enter is how it is sent again.
    api.launchFailures.push(notTaken());
    expect(await store.sendLauncherText("buddy", "main", "hello there")).toBe(false);
    // No agent can be asked through the very app that refused, so the launcher offers Buddy itself to send it in.
    expect(told()).toEqual(["Chat couldn't take this. Try again.", ["Open Buddy"]]);
    api.launchFailures.push(...Array.from({ length: 100 }, stillStarting));
    const sending = store.sendLauncherText("buddy", "main", "hello there");
    await vi.advanceTimersByTimeAsync(LAUNCHER_SEND_BUDGET_MS);
    expect(await sending).toBe(false);
    expect(told()).toEqual(["Chat is still starting in this workspace. Try again in a few seconds.", []]);
    api.launchFailures.length = 0;

    // The phone's start sheet offers Try again on its toast.
    api.launchFailures.push(notTaken());
    expect(await store.sendStartSheetText("buddy", "main", "hello there")).toBe(false);
    expect(told()).toEqual(["Chat couldn't take this.", ["Try again"]]);
    api.launchFailures.push(stillStarting());
    expect(await store.sendStartSheetText("buddy", "main", "hello there")).toBe(false);
    expect(told()).toEqual(["Chat is still starting in this workspace.", ["Try again"]]);

    // A chat that words the advice into its sentence and sends no field is shown as it wrote it.
    api.launchFailures.push(
      new HttpError(
        readFailure({
          status: 400,
          body: {
            detail: "buddy refused the launch: the agent did not take the message",
            user_facing_message: "Chat couldn't take this. Try again.",
          },
          rawText: null,
          requestKind: "change",
        }),
      ),
    );
    expect(await store.sendStartSheetText("buddy", "main", "hello there")).toBe(false);
    expect(told()?.[0]).toBe("Chat couldn't take this. Try again.");
  });

  it("shell:start-with-text runs the primary text action, and answers its failure without a toast", async () => {
    const store = await startedStore();
    expect(await store.startWithText("hello")).toEqual({
      isOpened: false,
      failure: { message: "No app in this workspace can start a chat.", details: null, isHelpOwed: false },
    });
    expect(notices()).toEqual([]);
    socket.deliver().onAppsUpdated([
      appRecord("docs", { launcher_rank: 20 }),
      appRecord("notes", {
        launcher_rank: 10,
        launch_paths: [
          launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" }),
          launchPathRecord({ id: "send", path: "/send", params: ["message"], text_param: "message" }),
        ],
      }),
    ]);
    expect(await store.startWithText("hello")).toEqual({ isOpened: true });
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:notes:new:{"message":"hello"}:new`,
    );
  });

  /** A chat-like app that declares the launch path about an app, taking an ask's text, a Docs app, and a hidden
   *  monitor, with the chat's pinned window, a Docs window, and a monitor window on the home desktop; only the Docs
   *  window placed. */
  function offerAppsWithAnAskPath(): void {
    const chat = chatLikeAppRecord("chat", {
      launch_paths: [...chatLikeAppRecord("chat").launch_paths, appChatLaunchPathRecord()],
    });
    offerApps(api, socket, [
      chat,
      appRecord("docs", { display_name: "Docs" }),
      appRecord("monitor", { internal: true, display_name: "Monitor" }),
    ]);
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("win-chat", "chat", "/", { is_pinned: true, scope: "independent" }),
          windowRecord("win-docs", "docs", "/?doc=1"),
          windowRecord("win-monitor", "monitor", "/"),
        ],
      }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-docs")] });
    api.postLaunchAnswer = "/?chat=agent-docs";
  }

  const launchCalls = (): string[] => api.calls.filter((call) => call.startsWith("launch"));

  it("shell:ask-agent from an app's window sends the ask to the chat about that app, shown beside the window", async () => {
    const store = await startedStore();
    offerAppsWithAnAskPath();

    expect(await store.askAgent("Fix this.", "win-docs")).toEqual({ isOpened: true });

    // The shell writes the message: the assist command, then the app and the window the ask was pressed in.
    expect(launchCalls()).toEqual([
      `launch:home:chat:app-chat:${JSON.stringify({
        app: "docs",
        app_display_name: "Docs",
        message: "/assist This is about the Docs app (`docs`, window `win-docs`).\n\nFix this.",
      })}:show:beside:win-docs`,
    ]);
    await settle();
    // The chat's window, never placed here, takes the right half beside the asking window, on top, at the chat
    // the launch answered.
    expect(store.getState().layout.placements.map((placement) => [placement.window_id, placement.state])).toEqual([
      ["win-docs", "SNAPPED_LEFT"],
      ["win-chat", "SNAPPED_RIGHT"],
    ]);
    expect(store.getState().layout.window_paths["win-chat"]?.path).toBe("/?chat=agent-docs");
    expect(notices()).toEqual([]);
  });

  it("shell:ask-agent runs the primary text action through the assist command with no window, from an internal app, or with no ask launch path", async () => {
    const store = await startedStore();
    offerAppsWithAnAskPath();
    const primaryWith = (message: string): string =>
      `launch:home:chat:new:${JSON.stringify({ message })}:window:win-chat`;
    const primary = primaryWith("/assist Fix this.");
    const aboutMonitor = primaryWith(
      "/assist This is about the Monitor app (`monitor`, window `win-monitor`).\n\nFix this.",
    );
    const aboutDocs = primaryWith("/assist This is about the Docs app (`docs`, window `win-docs`).\n\nFix this.");

    // The shell's own ask, an ask whose window closed meanwhile, and an ask from an app nothing is said about.
    for (const windowId of [null, "win-gone", "win-monitor"]) {
      expect(await store.askAgent("Fix this.", windowId)).toEqual({ isOpened: true });
    }
    expect(launchCalls()).toEqual([primary, primary, aboutMonitor]);

    // An ask the page wants in the main chat goes there, still naming the app and window it came from.
    expect(await store.askAgent("Fix this.", "win-docs", "main-chat")).toEqual({ isOpened: true });
    expect(launchCalls()).toEqual([primary, primary, aboutMonitor, aboutDocs]);

    // A machine whose launch path about an app takes no text has nowhere to send an ask about an app.
    offerApps(api, socket, [
      chatLikeAppRecord("chat", {
        launch_paths: [
          ...chatLikeAppRecord("chat").launch_paths,
          appChatLaunchPathRecord({ params: ["app", "app_display_name"], text_param: null }),
        ],
      }),
      appRecord("docs", { display_name: "Docs" }),
    ]);
    expect(await store.askAgent("Fix this.", "win-docs")).toEqual({ isOpened: true });
    expect(launchCalls()).toEqual([primary, primary, aboutMonitor, aboutDocs, aboutDocs]);
  });

  it("shell:ask-agent answers a failure for its caller to tell, and leaves no toast of its own", async () => {
    const store = await startedStore();
    expect(await store.askAgent("Fix this.", null)).toEqual({
      isOpened: false,
      failure: { message: "No app in this workspace can start a chat.", details: null, isHelpOwed: false },
    });
    offerAppsWithAnAskPath();
    api.refusal = "chat refused the launch: An ask about an app names the app and its display name";
    expect(await store.askAgent("Fix this.", "win-docs")).toEqual({
      isOpened: false,
      failure: {
        message: "Chat couldn't open that.",
        details: "HTTP 400\nchat refused the launch: An ask about an app names the app and its display name",
        isHelpOwed: false,
      },
    });
    expect(notices()).toEqual([]);
  });

  it("shell:draft-text drafts through the first draft row when no pinned window takes one, and says so with none", async () => {
    const store = await startedStore();
    expect(await store.draftText("Explain this element:")).toBe(false);
    expect(last(notices())).toBe("No app in this workspace can take a draft");
    // An ask delivered as a draft answers why it could not be made, for its caller to tell: it toasts nothing.
    for (const toast of store.toasts.current()) store.toasts.dismiss(toast.id);
    expect(await store.askAgent("Fix this.", null, "draft")).toEqual({
      isOpened: false,
      failure: { message: "No app in this workspace can take a draft.", details: null, isHelpOwed: false },
    });
    expect(notices()).toEqual([]);
    offerApps(api, socket, [
      appRecord("docs", {
        launch_paths: [launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" })],
      }),
      appRecord("notes", {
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
      }),
    ]);
    api.postLaunchAnswer = "/?note=1";
    expect(await store.draftText("Explain this element:")).toBe(true);
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:notes:draft:{"message":"Explain this element:"}:new`,
    );
    // An ask delivered as a draft leaves the message an ask would have sent, unsent.
    expect(await store.askAgent("Fix this.", null, "draft")).toEqual({ isOpened: true });
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:notes:draft:{"message":"/assist Fix this."}:new`,
    );
  });

  it("tells the user when the shell refuses, by the app's display name, and about an app that has gone", async () => {
    const store = await startedStore();
    api.refusal = "the shell is restarting";
    expect(await store.openWindowAt("docs", "/x", "focus")).toBeNull();
    api.refusal = null;
    await store.runLaunch("gone", "new", "new");
    expect(store.toasts.current().map((toast) => [toast.message, toast.details])).toEqual([
      ["Docs couldn't be opened.", "HTTP 400\nthe shell is restarting"],
      ["This shortcut's app couldn't be found in this workspace, so nothing was opened.", null],
    ]);
  });

  it("names an app the shell no longer has, and a launch path it no longer offers, as this window last knew them", async () => {
    const store = await startedStore();
    api.refusal = shellRefusal(400, "No registered app named 'docs'", APP_GONE_SENTENCE, "app_unavailable");
    expect(await store.openWindowAt("docs", "/x", "focus")).toBeNull();
    api.refusal = shellRefusal(
      400,
      "App 'docs' declares no launch path 'new'",
      "Docs no longer offers that, so nothing was changed.",
      "launch_path_gone",
    );
    await store.runLaunch("docs", "new", "new");
    // Each says nothing was opened, with the reason behind See details.
    expect(store.toasts.current().map((toast) => [toast.message, toast.details])).toEqual([
      ["Docs couldn't be found in this workspace, so nothing was opened.", "HTTP 400\nNo registered app named 'docs'"],
      [
        "Docs no longer offers “New docs”, so nothing was opened.",
        "HTTP 400\nApp 'docs' declares no launch path 'new'",
      ],
    ]);
  });

  it("says what was asked for when a send into the pinned window failed, and leaves that window where it was", async () => {
    const store = await startedStore();
    offerApps(api, socket, [
      appRecord("buddy", {
        display_name: "Buddy",
        pin: { path: "/", style: "plain", scope: "linked", default_mode: "bar" },
        launch_paths: [launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" })],
      }),
    ]);
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "linked" })] }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    store.minimizeWindow("win-9");
    api.refusal = refusedWith(502, { detail: "buddy answered the launch with 500: boom" });

    // The launcher's toast says its field still holds the text.
    expect(await store.sendLauncherText("buddy", "new", "hi")).toBe(false);
    expect(store.toasts.current().map((toast) => [toast.message, toast.details])).toEqual([
      [
        "Couldn't send that to Buddy, so your text is still in the box. Try again.",
        "HTTP 502\nbuddy answered the launch with 500: boom",
      ],
    ]);
    // Any other caller's does not.
    expect(await store.runFreeText("buddy", "new", "hi")).toBe(false);
    expect(notices()).toEqual([
      "Couldn't send that to Buddy, so your text is still in the box. Try again.",
      "Couldn't send that to Buddy.",
    ]);
    const pinned = activePlacements(store.getState()).find((placement) => placement.window_id === "win-9");
    expect(pinned?.is_minimized).toBe(true);
  });

  it("leaves the launcher's retry to its field, and has a toast's Try again send into the pinned window again", async () => {
    const store = await startedStore();
    offerApps(api, socket, [
      appRecord("buddy", {
        display_name: "Buddy",
        system: true,
        pin: { path: "/", style: "plain", scope: "linked", default_mode: "bar" },
        launch_paths: [launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" })],
      }),
    ]);
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "linked" })] }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    store.minimizeWindow("win-9");
    api.refusal = refusedWith(502, { detail: "buddy answered the launch with 500: boom" });

    // The launcher keeps the text in its field, whose Enter is the retry: a Try again on the toast would send without
    // letting the text go. Buddy is the app agents are asked through, so no agent can be asked about its failure:
    // the toast offers Buddy itself, where the person can send the text, and a bug report.
    await store.sendLauncherText("buddy", "new", "hi");
    const [kept] = store.toasts.current();
    expect(kept.actions.map((action) => action.label)).toEqual(["Open Buddy"]);
    expect(kept.isBugReportOffered).toBe(true);
    store.toasts.dismiss(kept.id);
    const launchesBefore = api.calls.filter((call) => call.startsWith("launch")).length;
    api.refusal = null;
    kept.actions[0].run();
    await settle();
    // A plain open of the app, which does not send the text again.
    expect(last(api.calls.filter((call) => call.startsWith("openWindow")))).toBe("openWindow:home:buddy:/:focus");
    expect(api.calls.filter((call) => call.startsWith("launch"))).toHaveLength(launchesBefore);
    api.refusal = refusedWith(502, { detail: "buddy answered the launch with 500: boom" });

    await store.runFreeText("buddy", "new", "hi");
    const [toast] = store.toasts.current();
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again"]);
    api.refusal = null;
    toast.actions[0].run();
    await settle();
    const pinned = activePlacements(store.getState()).find((placement) => placement.window_id === "win-9");
    expect(pinned?.is_minimized).toBe(false);
  });

  it("takes a send the app took as sent though the shell could not record the window's place, and says so", async () => {
    const store = await startedStore();
    offerApps(api, socket, [
      appRecord("buddy", {
        display_name: "Buddy",
        pin: { path: "/", style: "plain", scope: "independent", default_mode: "bar" },
        launch_paths: [
          launchPathRecord({ id: "new", path: "/new", method: "POST", params: ["message"], text_param: "message" }),
        ],
      }),
    ]);
    api.desktops = [
      desktopRecord("home", {
        windows: [windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "independent" })],
      }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    api.postLaunchAnswer = "/?chat=agent-1";
    api.launchUnsavedKind = "out_of_space";

    const reported: FailureNotice[] = [];
    expect(await store.runFreeText("buddy", "new", "free up space", (notice) => reported.push(notice))).toBe(true);

    // The launcher lets go of the text, the window shows the chat the app answered, and the launch went once.
    expect(reported).toEqual([]);
    expect(api.calls.filter((call) => call.startsWith("launch"))).toHaveLength(1);
    expect(store.getState().layout.window_paths["win-9"]?.path).toBe("/?chat=agent-1");
    expect(notices()).toEqual([
      "Your message was sent to Buddy, but this workspace is out of space, so window changes can't be saved.",
    ]);
    // A full disk offers its agent here too, and no Try again, which would ask the app a second time.
    expect(last(store.toasts.current())?.actions.map((action) => action.label)).toEqual([
      "Ask an agent to free up space",
    ]);

    // An ask's message is the shell's own, so the note about one does not call it the person's.
    expect(await store.askAgent("Free up disk space.", null, "main-chat")).toEqual({ isOpened: true });
    expect(last(notices())).toBe(
      "The request was sent to Buddy, but this workspace is out of space, so window changes can't be saved.",
    );
  });

  it("reads the desktops again after a launch into a window that has gone, so a second try finds it as it is", async () => {
    const store = await startedStore();
    const readsBefore = api.calls.filter((call) => call === "fetchInventory").length;
    api.refusal = shellRefusal(
      404,
      "Window 'win-1' not found",
      "That window is no longer here, so nothing was changed.",
      "window_gone",
      true,
    );
    await store.launchAt("docs", "new", {}, { kind: "window", windowId: "win-1" });
    api.refusal = null;
    await settle();
    expect(notices()).toEqual(["That window is no longer here, so nothing was changed."]);
    expect(api.calls.filter((call) => call === "fetchInventory")).toHaveLength(readsBefore + 1);
  });

  it("asks the free-up-space agent in the main chat, pending until its send settles, and toasts a refused one", async () => {
    const store = await startedStore();
    // A full disk is no app's, so the ask runs the primary text action whatever else the chat app declares.
    offerApps(api, socket, [
      appRecord("buddy", {
        display_name: "Buddy",
        launch_paths: [
          launchPathRecord({ id: "main", path: "/main", params: ["message"], text_param: "message" }),
          launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" }),
          appChatLaunchPathRecord(),
        ],
      }),
    ]);
    api.refusal = shellRefusal(
      500,
      "cannot write shell state file desktops.json: [Errno 28] No space left on device",
      "This workspace is out of space, so your change could not be saved.",
      "out_of_space",
    );
    await store.openWindowAt("docs", "/x", "new");
    const [full] = store.toasts.current();
    const [ask] = full.actions;
    // The agent is the remedy, so the toast draws no Report a bug beside it.
    expect(full.isHelpOwed).toBe(false);
    api.refusal = null;
    ask.run();
    await settle();
    // Behind the assist command, as Imbue Studio telling the agent what the user was shown and to free up space.
    const request =
      "/assist Imbue Studio showed the user this failure: This workspace is out of space, so your change could " +
      "not be saved.\n\nDetails:\n```\nHTTP 500\ncannot write shell state file desktops.json: [Errno 28] No space " +
      "left on device\n```\n\nFree up disk space in this workspace, then tell the user what was taking up the " +
      "space and what you removed.";
    expect(api.calls.filter((call) => call.startsWith("launch"))).toEqual([
      `launch:home:buddy:main:${JSON.stringify({ message: request })}:new`,
    ]);
    api.refusal = refusedWith(400, { detail: "buddy refused the launch: no account is signed in" });

    ask.run();
    expect(ask.pending?.isPending()).toBe(true);
    await settle();
    expect(ask.pending?.isPending()).toBe(false);
    // A refusal with its reason owes no help, so its toast offers neither a draft nor a bug report.
    expect(store.toasts.current().map((toast) => [toast.message, toast.details, toast.actions])).toContainEqual([
      "Buddy couldn't open that.",
      "HTTP 400\nbuddy refused the launch: no account is signed in",
      [],
    ]);
  });

  it("offers a refused ask as a draft in a chat, beside Report a bug", async () => {
    const store = await startedStore();
    offerApps(api, socket, [
      appRecord("buddy", {
        display_name: "Buddy",
        launch_paths: [
          launchPathRecord({ id: "main", path: "/main", params: ["message"], text_param: "message" }),
          launchPathRecord({ id: "draft", path: "/draft", params: ["message"], draft_param: "message" }),
        ],
      }),
    ]);
    api.refusal = new HttpError(readFailure({ status: 500, body: null, rawText: null, requestKind: "change" }));
    await store.closeWindow("win-1");
    const [failed] = store.toasts.current();
    expect(failed.actions.map((action) => action.label)).toEqual(["Try again", "Ask an agent to fix this"]);
    api.refusal = refusedWith(502, { detail: "buddy answered the launch with 500: boom" });
    failed.actions[1].run();
    await settle();
    const sent = last(api.calls.filter((call) => call.startsWith("launch:home:buddy:main")));
    const refused = last(store.toasts.current());
    expect(refused).toMatchObject({
      message: "Buddy couldn't open that.",
      details: "HTTP 502\nbuddy answered the launch with 500: boom",
      // The ask's own failure offers no second ask, so its toast draws Report a bug.
      isHelpOwed: true,
    });
    expect(refused?.actions.map((action) => [action.label, action.keepsToast])).toEqual([
      ["Draft it in a chat", true],
    ]);

    api.refusal = null;
    refused?.actions[0].run();
    await settle();
    // The draft is the very message the ask sent, left unsent for the person to send.
    const drafted = last(api.calls.filter((call) => call.startsWith("launch:home:buddy:draft")));
    expect(drafted?.slice("launch:home:buddy:draft".length)).toBe(sent?.slice("launch:home:buddy:main".length));
  });

  it("words a full disk the shell answers with its disk-full status as out of space, with the free-up-space agent", async () => {
    api.apps = [...api.apps, AGENT_APP];
    const store = await startedStore();
    // As the shell answers a state write the full disk refused: the disk-full status and line every caller reads, and
    // the sentence and kind its own frontend words the failure by.
    api.nextRefusal = shellRefusal(
      507,
      "The workspace's disk is full. Delete files you no longer need, then try again.",
      "This workspace is out of space, so your change could not be saved.",
      "out_of_space",
    );
    await store.createDesktop("Work");
    await settle();
    const [full] = store.toasts.current();
    expect(full).toMatchObject({
      message: "This workspace is out of space, so your change could not be saved.",
      details: "HTTP 507\nThe workspace's disk is full. Delete files you no longer need, then try again.",
      isLasting: true,
    });
    expect(full.actions.map((action) => action.label)).toEqual(["Ask an agent to free up space", "Try again"]);
  });

  it("offers an agent and a second try when a change could not be saved for want of space", async () => {
    api.apps = [...api.apps, AGENT_APP];
    const store = await startedStore();
    store.setCanReportBug(true);
    api.refusal = shellRefusal(
      500,
      "cannot write shell state file desktops.json: [Errno 28] No space left on device",
      "This workspace is out of space, so your change could not be saved.",
      "out_of_space",
    );
    expect(await store.openWindowAt("docs", "/x", "new")).toBeNull();
    const [full] = store.toasts.current();
    expect(full.message).toBe("This workspace is out of space, so your change could not be saved.");
    expect(full.actions.map((action) => action.label)).toEqual(["Ask an agent to free up space", "Try again"]);
    api.refusal = null;
    full.actions[1].run();
    await settle();
    expect(api.calls.filter((call) => call.startsWith("openWindow:home:docs:/x"))).toHaveLength(2);

    api.refusal = shellRefusal(
      500,
      "cannot write shell state file desktops.json: [Errno 13] Permission denied",
      "Your change could not be saved.",
      "not_saved",
    );
    await store.closeWindow("win-1");
    // The shell's sentence says only that a change was not saved, so the toast names which one.
    expect(last(store.toasts.current())?.message).toBe("This window couldn't be closed.");
    expect(last(store.toasts.current())?.actions.map((action) => action.label)).toEqual([
      "Try again",
      "Ask an agent to fix this",
    ]);
    // Neither toast draws Report a bug beside its agent.
    expect(store.toasts.current().map((toast) => toast.isHelpOwed)).toEqual([false, false]);
  });

  it("offers Report a bug in the agent's place where the workspace has no app to ask one through", async () => {
    const store = await startedStore();
    api.refusal = shellRefusal(
      500,
      "cannot write shell state file desktops.json: [Errno 28] No space left on device",
      "This workspace is out of space, so your change could not be saved.",
      "out_of_space",
    );
    await store.openWindowAt("docs", "/x", "new");
    const [full] = store.toasts.current();
    expect(full.actions.map((action) => action.label)).toEqual(["Try again"]);
    expect(full.isHelpOwed).toBe(true);
  });

  it("toasts a dialog's failed save to stay, with its details and remedies and no Try again, the dialog's Save being there", async () => {
    api.apps = [...api.apps, AGENT_APP];
    const store = await startedStore();
    const full = shellRefusal(
      500,
      "cannot write shell state file desktops.json: [Errno 28] No space left on device",
      "This workspace is out of space, so your change could not be saved.",
      "out_of_space",
    );
    store.toastChangeFailure("The wallpaper couldn't be saved", full, { isDialogOpen: true });
    await settle();
    expect(store.toasts.current()).toMatchObject([
      {
        message: "This workspace is out of space, so your change could not be saved.",
        details: "HTTP 500\ncannot write shell state file desktops.json: [Errno 28] No space left on device",
        isLasting: true,
        isBugReportOffered: false,
      },
    ]);
    expect(store.toasts.current()[0].actions.map((action) => action.label)).toEqual(["Ask an agent to free up space"]);
    // A save nothing explained owes help: the agent, and still no Try again.
    store.toastChangeFailure("The wallpaper couldn't be saved", refusedWith(500, null, "boom"), {
      isDialogOpen: true,
    });
    await settle();
    const [, unexplained] = store.toasts.current();
    expect(unexplained).toMatchObject({
      message: "The wallpaper couldn't be saved.",
      details: "HTTP 500\nboom",
      isLasting: true,
    });
    expect(unexplained.actions.map((action) => action.label)).toEqual(["Ask an agent to fix this"]);
    // A refusal with its reason owes none, and still stays, with its reason behind See details.
    store.toastChangeFailure("The wallpaper couldn't be saved", refusedWith(400, { detail: "no such wallpaper" }), {
      isDialogOpen: true,
    });
    await settle();
    expect(store.toasts.current()[2]).toMatchObject({
      message: "The wallpaper couldn't be saved.",
      details: "HTTP 400\nno such wallpaper",
      isLasting: true,
      actions: [],
      isBugReportOffered: false,
    });
    // A write the shell could not make names what was not saved, in place of the shell's general sentence.
    store.toastChangeFailure(
      "The wallpaper couldn't be saved",
      shellRefusal(
        500,
        "cannot write shell state file desktops.json: [Errno 13] Permission denied",
        "Your change could not be saved.",
        "not_saved",
      ),
      { isDialogOpen: true },
    );
    await settle();
    const notSaved = last(store.toasts.current());
    expect(notSaved).toMatchObject({ message: "The wallpaper couldn't be saved.", isLasting: true });
    expect(notSaved?.actions.map((action) => action.label)).toEqual(["Ask an agent to fix this"]);
  });

  it("opens a page's shell:open on the posting window's app and desktop", async () => {
    const store = await startedStore();
    await store.switchDesktop("work");
    await store.openPathFromWindow("win-2", "/c", "focus");
    expect(store.getState().activeDesktopId).toBe("home");
    expect(api.calls).toContain("openWindow:home:notes:/c:focus");
  });
});

describe("the onboarding reports", () => {
  const STARTED = { kind: "tour_started", trigger: "launcher", cardId: "agent" } as const;

  it("go to the shell under this client, for the owner and for a viewer not yet known", async () => {
    const store = await startedStore();
    store.reportOnboardingActivity(STARTED);
    setOwnIdentityForTesting({ owner: true, user_id: "", email: "", participant: "owner" });
    store.reportOnboardingActivity({ kind: "tour_card_shown", cardId: "agent", cardIndex: 0, cardCount: 10 });

    expect(api.calls.filter((call) => call.startsWith("reportOnboardingActivity"))).toEqual([
      `reportOnboardingActivity:${CLIENT}:tour_started`,
      `reportOnboardingActivity:${CLIENT}:tour_card_shown`,
    ]);
  });

  it("are not made by a visitor's page, whose tour is not the owner's onboarding", async () => {
    const store = await startedStore();
    setOwnIdentityForTesting({ owner: false, user_id: "user-bob-0001", email: "bob@example.com", participant: "bob" });

    store.reportOnboardingActivity(STARTED);

    expect(api.onboardingActivities).toEqual([]);
  });

  it("that the shell refuses are a console warning and nothing the person sees", async () => {
    const store = await startedStore();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    api.refusal = "refused";

    store.reportOnboardingActivity(STARTED);
    await settle();

    expect(warn).toHaveBeenCalledWith("[si] could not report tour_started", expect.any(Error));
    expect(store.toasts.current()).toEqual([]);
    warn.mockRestore();
  });
});

describe("windows", () => {
  it("closes for everyone, as this client's doing, and drops the placement", async () => {
    const store = await startedStore();
    await store.closeWindow("win-1");
    expect(api.calls).toContain("closeWindow:home:win-1");
    expect(api.closingClientIds).toEqual([CLIENT]);
    expect(activePlacements(store.getState()).map((placement) => placement.window_id)).toEqual(["win-2"]);
  });

  it("saves a gesture still waiting in the debounce before closing, so the shell's rewrite keeps it", async () => {
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1"), placementRecord("win-2")],
    });
    const store = await startedStore();
    store.minimizeWindow("win-1");
    await store.closeWindow("win-2");
    // The shell announces the layout it rewrote on the close with a save id of its own.
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-shell" });
    await settle();
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    const stored = api.layoutOf("home", CLIENT).placements;
    expect(stored.map((placement) => [placement.window_id, placement.is_minimized])).toEqual([["win-1", true]]);
    expect(
      activePlacements(store.getState()).map((placement) => [placement.window_id, placement.is_minimized]),
    ).toEqual([["win-1", true]]);
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("the close chord minimizes a pinned window instead of closing it", async () => {
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/", { is_pinned: true })] }),
      desktopRecord("work"),
    ];
    const store = await startedStore();
    const requested: string[] = [];
    store.setPageDriver({
      reload: () => undefined,
      reloadApp: () => undefined,
      resendTheme: () => undefined,
      broadcastKeybindingsChanged: () => undefined,
      requestClose: (id) => void requested.push(id),
      ownsCloseChord: () => false,
      greetAll: () => undefined,
      leaveKeyboardWhileShowing: () => undefined,
    });
    await store.closeFocusedWindow();
    expect(requested).toEqual([]);
    expect(api.calls.filter((call) => call.startsWith("closeWindow"))).toEqual([]);
    expect(activeFocusedWindowId(store.getState())).toBeNull();
    expect(store.getState().desktops[0].windows.map((window) => window.id)).toEqual(["win-1"]);
  });

  it("the close chord tells the focused page first", async () => {
    const store = await startedStore();
    const requested: string[] = [];
    store.setPageDriver({
      reload: () => undefined,
      reloadApp: () => undefined,
      resendTheme: () => undefined,
      broadcastKeybindingsChanged: () => undefined,
      requestClose: (id) => void requested.push(id),
      ownsCloseChord: () => false,
      greetAll: () => undefined,
      leaveKeyboardWhileShowing: () => undefined,
    });
    await store.closeFocusedWindow();
    expect(requested).toEqual(["win-1"]);
    expect(api.calls).toContain("closeWindow:home:win-1");
  });

  it("the close chord leaves the window of a page that owns the chord open", async () => {
    const store = await startedStore();
    const requested: string[] = [];
    store.setPageDriver({
      reload: () => undefined,
      reloadApp: () => undefined,
      resendTheme: () => undefined,
      broadcastKeybindingsChanged: () => undefined,
      requestClose: (id) => void requested.push(id),
      ownsCloseChord: (id) => id === "win-1",
      greetAll: () => undefined,
      leaveKeyboardWhileShowing: () => undefined,
    });
    await store.closeFocusedWindow();
    expect(requested).toEqual(["win-1"]);
    expect(api.calls.filter((call) => call.startsWith("closeWindow"))).toEqual([]);
    expect(store.getState().desktops[0].windows.map((window) => window.id)).toContain("win-1");
  });

  it("a taskbar click restores, minimizes the focused, or raises", async () => {
    const store = await startedStore();
    store.toggleTaskbarEntry("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-2");
    store.toggleTaskbarEntry("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    store.toggleTaskbarEntry("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-2");
  });

  it("raising the window already on top is not a gesture: nothing dirty, nothing saved", async () => {
    const store = await startedStore();
    const layout = store.getState().layout;
    store.raiseWindow("win-1");
    expect(store.getState().layout).toBe(layout);
    expect(isLayoutDirty(store.getState())).toBe(false);
  });

  it("toggles maximize, and writes no placement on a phone", async () => {
    const store = await startedStore();
    store.toggleMaximized("win-1");
    expect(last(activePlacements(store.getState()))?.state).toBe("MAXIMIZED");
    store.toggleMaximized("win-1");
    expect(last(activePlacements(store.getState()))?.state).toBe("NORMAL");
    store.setThemeMetrics(METRICS, { isPhone: true, isTouch: false });
    store.toggleMaximized("win-1");
    expect(last(activePlacements(store.getState()))?.state).toBe("NORMAL");
  });

  it("routes the agent's refresh ops to the pages and the reload to the interface", async () => {
    const store = await startedStore();
    const reloaded: string[] = [];
    store.setPageDriver({
      reload: (id) => void reloaded.push(`window:${id}`),
      reloadApp: (app) => void reloaded.push(`app:${app}`),
      resendTheme: () => undefined,
      broadcastKeybindingsChanged: () => undefined,
      requestClose: () => undefined,
      ownsCloseChord: () => false,
      greetAll: () => undefined,
      leaveKeyboardWhileShowing: () => undefined,
    });
    socket.deliver().onLayoutOp({ op: "refresh", args: { window: "win-1" }, requester: "" });
    socket.deliver().onLayoutOp({ op: "refresh", args: { app: "docs" }, requester: "" });
    socket.deliver().onLayoutOp({ op: "reload_system_interface", args: {}, requester: "" });
    expect(reloaded).toEqual(["window:win-1", "app:docs"]);
    expect(reloads).toBe(1);
  });

  it("sends an app's pages the theme again when its theming is turned on or off, and leaves other apps alone", async () => {
    const store = await startedStore();
    const resent: string[] = [];
    store.setPageDriver({
      reload: () => undefined,
      reloadApp: () => undefined,
      resendTheme: (app) => void resent.push(app),
      broadcastKeybindingsChanged: () => undefined,
      greetAll: () => undefined,
      requestClose: () => undefined,
      ownsCloseChord: () => false,
      leaveKeyboardWhileShowing: () => undefined,
    });
    socket.deliver().onAppsUpdated([appRecord("docs", { theming: "on" }), appRecord("notes")]);
    resent.length = 0;
    socket.deliver().onAppsUpdated([appRecord("docs", { theming: "off" }), appRecord("notes")]);
    socket.deliver().onAppsUpdated([appRecord("docs", { theming: "off" }), appRecord("notes")]);
    expect(resent).toEqual(["docs"]);
  });

  it("follows a pushed desktop switch without re-reporting a previous desktop", async () => {
    const store = await startedStore();
    deliverDesktopNews("work", 1);
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(last(socket.reports)).toEqual(followingReport("work"));
    deliverDesktopNews("home", 2, null, "other");
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
  });
});

/** A chat-like app that also declares the launch path an ask about an app runs. */
function chatWithAskPathRecord(name: string): AppRecord {
  return chatLikeAppRecord(name, {
    system: true,
    launch_paths: [...chatLikeAppRecord(name).launch_paths, appChatLaunchPathRecord()],
  });
}

const START_INSTRUCTION = "Find out why it stopped and start it again, then tell the user what was wrong.";
const START_TERMINAL_REQUEST = `Imbue Studio showed the user this failure: Terminal isn't running.\n\n${START_INSTRUCTION}`;
/** What the ask launch path is run with for the stopped Terminal, asked in ``windowId`` (null for a toast). */
function startTerminalAsk(windowId: string | null): string {
  return JSON.stringify({
    app: "terminal",
    app_display_name: "Terminal",
    message: askLead("terminal", "Terminal", windowId) + START_TERMINAL_REQUEST,
  });
}

describe("a stopped app's window", () => {
  const terminal = appRecord("terminal", { display_name: "Terminal", is_running: false, program: "" });

  function launchCalls(): string[] {
    return api.calls.filter((call) => call.startsWith("launch"));
  }

  /** Press the stopped window's "Ask an agent to start it", as its failure state does. */
  async function askToStart(store: DesktopStore, app: AppRecord, windowId: string): Promise<void> {
    const { request } = store.stoppedFailureState(app);
    if (request === undefined) throw new Error("a stopped window's state names what the agent is asked");
    await askAgentToFix(store.windowFailureConnection(windowId), request);
  }

  it("offers an agent to start an app the workspace does not start itself, in the chat about that app beside its window", async () => {
    const chat = chatWithAskPathRecord("chat");
    api.apps = [chat, terminal];
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("win-chat", "chat", "/", { is_pinned: true, scope: "independent" }),
          windowRecord("win-terminal", "terminal", "/"),
        ],
      }),
    ];
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-terminal")] });
    api.postLaunchAnswer = "/?chat=agent-terminal";
    const store = await startedStore();

    const stopped = store.stoppedFailureState(terminal);
    expect(stopped).toMatchObject({
      failure: { message: "Terminal isn't running.", isHelpOwed: true },
      askLabel: "Ask an agent to start it",
    });
    // The agent is the remedy, so the window draws no Report a bug beside it.
    expect(store.windowFailureConnection("win-terminal").hasShell()).toBe(true);
    await askToStart(store, terminal, "win-terminal");
    await settle();
    expect(launchCalls()).toEqual([
      `launch:home:chat:app-chat:${startTerminalAsk("win-terminal")}:show:beside:win-terminal`,
    ]);
    // The chat about the app is laid out beside the stopped window, as "Chat about this app" lays it out.
    expect(store.getState().layout.placements.map((placement) => [placement.window_id, placement.state])).toEqual([
      ["win-terminal", "SNAPPED_LEFT"],
      ["win-chat", "SNAPPED_RIGHT"],
    ]);
    expect(store.getState().layout.window_paths["win-chat"]?.path).toBe("/?chat=agent-terminal");

    // Chat itself, stopped, has no agent to ask: it can only be reported (the window offers Report a bug as it
    // draws, where the embedder opens one).
    expect(store.stoppedFailureState({ ...chat, is_running: false }).failure.message).toBe(
      "Chat is not running right now.",
    );
    expect(store.windowFailureConnection("win-chat").hasShell()).toBe(false);
  });

  it("asks in the main chat on a machine where no app takes an ask about an app", async () => {
    const chat = chatLikeAppRecord("chat");
    api.apps = [chat, terminal];
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-terminal", "terminal", "/")] })];
    const store = await startedStore();

    await askToStart(store, terminal, "win-terminal");
    await settle();
    expect(launchCalls()).toEqual([
      `launch:home:chat:new:${JSON.stringify({
        message: askLead("terminal", "Terminal", "win-terminal") + START_TERMINAL_REQUEST,
      })}:new`,
    ]);

    // The app the main chat is in, stopped, would be asked about through itself, so it can only be reported.
    expect(store.stoppedNotice({ ...chat, is_running: false })).toMatchObject({
      actions: [],
      isBugReportOffered: true,
    });
  });

  it("judges which app agents are asked through by the launch the ask would run, not the primary text row", async () => {
    const textApp = (name: string, rank: number, extra: LaunchPath[] = []) =>
      appRecord(name, {
        display_name: name.toUpperCase(),
        launcher_rank: rank,
        launch_paths: [
          launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" }),
          ...extra,
        ],
      });
    const primary = textApp("alpha", 1);
    const asked = textApp("beta", 2, [appChatLaunchPathRecord()]);
    api.apps = [primary, asked];
    const store = await startedStore();

    // The app an ask about an app goes through, stopped, can only be reported.
    expect(store.stoppedNotice({ ...asked, is_running: false })).toMatchObject({
      actions: [],
      isBugReportOffered: true,
    });
    // The app the main chat is in, stopped, is asked about through the other.
    const stopped = store.stoppedNotice({ ...primary, is_running: false });
    expect(stopped.actions.map((action) => action.label)).toEqual(["Ask an agent to start it"]);
    stopped.actions[0].run();
    await settle();
    expect(launchCalls()).toEqual([
      `launch:home:beta:app-chat:${JSON.stringify({
        app: "alpha",
        app_display_name: "ALPHA",
        message:
          askLead("alpha", "ALPHA", null) +
          `Imbue Studio showed the user this failure: ${stopped.message}\n\n${START_INSTRUCTION}`,
      })}:show`,
    ]);
  });

  it("asks about an internal app in the main chat", async () => {
    const chat = chatWithAskPathRecord("chat");
    const monitor = appRecord("monitor", { display_name: "Monitor", internal: true, is_running: false });
    api.apps = [chat, monitor];
    const store = await startedStore();

    const stopped = store.stoppedNotice(monitor);
    stopped.actions[0].run();
    await settle();
    expect(launchCalls()).toEqual([
      `launch:home:chat:new:${JSON.stringify({
        message:
          askLead("monitor", "Monitor", null) +
          `Imbue Studio showed the user this failure: ${stopped.message}\n\n${START_INSTRUCTION}`,
      })}:new`,
    ]);
  });
});

describe("a launch into an app that is not running", () => {
  const chat = chatWithAskPathRecord("chat");
  const terminal = appRecord("terminal", {
    display_name: "Terminal",
    program: "",
    launch_paths: [launchPathRecord({ id: "new", path: "/new", method: "POST" })],
  });
  const docs = appRecord("docs", { launch_paths: [launchPathRecord({ id: "new", path: "/new", method: "POST" })] });

  function toastsShown(store: DesktopStore): [string, string | null, string[]][] {
    return store.toasts.current().map((toast) => [toast.message, toast.details, toast.actions.map((a) => a.label)]);
  }

  const TERMINAL_STOPPED_DETAIL = "terminal is not running, so it could not take the launch: refused";

  /** A store whose launch into the terminal the shell refused as one to a stopped app, leaving its note up. */
  async function storeWithTerminalStoppedNote(): Promise<DesktopStore> {
    api.apps = [chat, terminal];
    const store = await startedStore();
    api.refusal = shellRefusal(
      502,
      TERMINAL_STOPPED_DETAIL,
      "Terminal isn't running right now, so it couldn't open that.",
      "app_stopped",
    );
    await store.runLaunch("terminal", "new", "new");
    api.refusal = null;
    return store;
  }

  it("says what the app's stopped window says, with the agent asked to start it in the chat about the app", async () => {
    const store = await storeWithTerminalStoppedNote();

    expect(toastsShown(store)).toEqual([
      ["Terminal isn't running.", `HTTP 502\n${TERMINAL_STOPPED_DETAIL}`, ["Ask an agent to start it"]],
    ]);
    store.toasts.current()[0].actions[0].run();
    await settle();
    // The toast stands for no window, so the chat about the app goes wherever the show rule puts it.
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:chat:app-chat:${startTerminalAsk(null)}:show`,
    );
  });

  it("shows an agent asked for as pending until its launch settles, and a failed one in a toast of its own", async () => {
    const store = await storeWithTerminalStoppedNote();
    const [ask] = store.toasts.current()[0].actions;
    expect(ask.pending?.label).toBe("Asking an agent…");
    expect(ask.pending?.isPending()).toBe(false);

    ask.run();
    expect(ask.pending?.isPending()).toBe(true);
    // A second press while it is out asks nothing more.
    ask.run();
    await settle();
    expect(ask.pending?.isPending()).toBe(false);
    expect(api.calls.filter((call) => call.startsWith("launch:home:chat"))).toHaveLength(1);

    api.refusal = refusedWith(400, { detail: "chat refused the launch: no account is signed in" });
    ask.run();
    await settle();
    expect(ask.pending?.isPending()).toBe(false);
    expect(store.toasts.current().map((toast) => [toast.message, toast.details])).toContainEqual([
      "Chat couldn't open that.",
      "HTTP 400\nchat refused the launch: no account is signed in",
    ]);
  });

  it("takes the stopped app's note down once the app list says the app is running again", async () => {
    await storeWithTerminalStoppedNote();
    expect(notices()).toEqual(["Terminal isn't running."]);

    socket.deliver().onAppsUpdated([chat, { ...terminal, is_running: false }]);
    expect(notices()).toEqual(["Terminal isn't running."]);
    socket.deliver().onAppsUpdated([chat, { ...terminal, is_running: true }]);
    expect(notices()).toEqual([]);
  });

  it("words a wake that brought nothing up as the app's could-not-start page does", async () => {
    api.apps = [chat, docs];
    const store = await startedStore();
    api.refusal = shellRefusal(
      502,
      "docs is stopped and could not be started",
      "Docs couldn't start.",
      "app_could_not_start",
    );
    await store.runLaunch("docs", "new", "new");
    const spent =
      "Docs failed to start several times in the last few minutes, so it wasn't started again. Try again in a few minutes.";
    api.refusal = shellRefusal(502, "docs wake budget is spent", spent, "app_start_budget_spent");
    await store.runLaunch("docs", "new", "new");
    api.refusal = shellRefusal(
      502,
      "docs did not answer in time",
      "Docs is still starting. Try again in a moment.",
      "app_still_starting",
      true,
    );
    await store.runLaunch("docs", "new", "new");

    expect(toastsShown(store).map(([message, , actions]) => [message, actions])).toEqual([
      ["Docs couldn't start.", ["Try again", "Ask an agent to look at it"]],
      [spent, ["Ask an agent to look at it"]],
      ["Docs is still starting.", ["Try again"]],
    ]);
    api.refusal = null;
    store.toasts.current()[0].actions[1].run();
    await settle();
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:chat:app-chat:${JSON.stringify({
        app: "docs",
        app_display_name: "Docs",
        message:
          askLead("docs", "Docs", null) +
          "Imbue Studio showed the user this failure: Docs couldn't start.\n\nIts program's log may say why " +
          "(supervisorctl tail docs stderr). Find out why and get it running again, then tell the user what was " +
          "wrong and what you changed.",
      })}:show`,
    );
    // Each of the two that could not start has its agent, and the app still starting owes no help: no toast draws
    // Report a bug.
    expect(store.toasts.current().map((toast) => toast.isHelpOwed)).toEqual([false, false, false]);
    store.toasts.current()[2].actions[0].run();
    await settle();
    expect(api.calls.filter((call) => call.startsWith("launch:home:docs:new"))).toHaveLength(4);
  });

  it("says it couldn't open the launch, with the agent alone and no Open <App> or Try again, a full disk's agent freeing space", async () => {
    api.apps = [chat, docs];
    const store = await startedStore();
    const outOfSpace = "Couldn't open “New doc”, because this workspace is out of space.";
    api.refusal = shellRefusal(
      500,
      "docs took the launch, but its window could not be recorded",
      outOfSpace,
      "launched_not_opened_out_of_space",
    );
    await store.runLaunch("docs", "new", "new");
    const notOpened = "Couldn't open “New doc”.";
    api.refusal = shellRefusal(
      500,
      "docs took the launch, but its window could not be recorded",
      notOpened,
      "launched_not_opened",
    );
    await store.runLaunch("docs", "new", "new");

    expect(toastsShown(store).map(([message, , actions]) => [message, actions])).toEqual([
      [outOfSpace, ["Ask an agent to free up space"]],
      [notOpened, ["Ask an agent to fix this"]],
    ]);
    // The agent is asked in the main chat, behind the assist command, about what the toast said.
    api.refusal = null;
    store.toasts.current()[1].actions[0].run();
    await settle();
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:chat:new:${JSON.stringify({
        message:
          `/assist Imbue Studio showed the user this failure: ${notOpened}\n\nDetails:\n\`\`\`\n` +
          "HTTP 500\ndocs took the launch, but its window could not be recorded\n```\n\n" +
          "Find out why it failed and fix it, then tell the user what was wrong and what you changed.",
      })}:new`,
    );
  });

  it("offers only a bug report when the app that could not start is the one agents are asked through", async () => {
    api.apps = [chat];
    const store = await startedStore();
    store.setCanReportBug(true);
    api.refusal = shellRefusal(
      502,
      "chat is stopped and could not be started",
      "Chat couldn't start.",
      "app_could_not_start",
    );
    await store.launchAt("chat", "new", { message: "hi" }, { kind: "new" });
    expect(toastsShown(store).map(([message, , actions]) => [message, actions])).toEqual([
      ["Chat couldn't start.", ["Try again"]],
    ]);
    // The toast draws Report a bug: no agent can be asked through the app that could not start.
    expect(store.toasts.current()[0].isHelpOwed).toBe(true);
  });

  it("offers Report a bug in the agent's place where no agent can be asked, for a built-in app", async () => {
    api.apps = [{ ...docs, system: true }];
    const store = await startedStore();
    api.refusal = shellRefusal(
      500,
      "docs took the launch, but its window could not be recorded",
      "Couldn't open “New doc”.",
      "launched_not_opened",
    );
    await store.runLaunch("docs", "new", "new");
    const [toast] = store.toasts.current();
    expect(toast.actions).toEqual([]);
    expect(toast.isBugReportOffered).toBe(true);
  });
});

describe("an agent by default", () => {
  const chat = chatWithAskPathRecord("chat");
  const docs = appRecord("docs", {
    display_name: "Docs",
    launch_paths: [launchPathRecord({ id: "new", label: "New doc", path: "/new", method: "POST" })],
  });
  /** A 500 that says nothing about why: worded with the fallback, which owes help. */
  const bareFailure = (): HttpError =>
    new HttpError(readFailure({ status: 500, body: null, rawText: null, requestKind: "change" }));

  /** The text the last launch sent, and the launch it ran (``<app>:<launch path>:<target>``). */
  function lastAsk(): { readonly launch: string; readonly message: string } {
    const call = last(api.calls.filter((entry) => entry.startsWith("launch"))) ?? "";
    const params = JSON.parse(call.slice(call.indexOf("{"), call.lastIndexOf("}") + 1)) as { message: string };
    const [, , app, launch] = call.split(":");
    return { launch: `${app}:${launch}:${call.slice(call.lastIndexOf("}") + 2)}`, message: params.message };
  }

  beforeEach(() => {
    api.apps = [chat, docs];
  });

  it("offers one on a toast that owes help, and no Report a bug beside it, asked in the main chat for a failure of the shell's own", async () => {
    const store = await startedStore();
    api.refusal = bareFailure();
    await store.closeWindow("win-1");
    api.refusal = null;
    const [toast] = store.toasts.current();
    expect(toast.message).toBe("This window couldn't be closed.");
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again", "Ask an agent to fix this"]);
    const agent = toast.actions[1];
    agent.run();
    expect(agent.pending?.isPending()).toBe(true);
    await settle();
    expect(agent.pending?.isPending()).toBe(false);
    // The main chat's primary text row, behind the assist command, worded as Imbue Studio about the user.
    expect(lastAsk()).toEqual({
      launch: "chat:new:new",
      message:
        "/assist Imbue Studio showed the user this failure: This window couldn't be closed.\n\n" +
        "Details:\n```\nHTTP 500\n```\n\nFind out why it failed and fix it, then tell the user what was wrong and " +
        "what you changed.",
    });
    // The toast stays up once the agent was asked, and draws no Report a bug: the agent is the remedy.
    expect(store.toasts.current().map((shown) => shown.message)).toContain(toast.message);
    expect(toast.isHelpOwed).toBe(false);
  });

  it("asks in the chat about the app when the failure is the app's own: a launch it answered with an error, a quit", async () => {
    const store = await startedStore();
    api.refusal = bareFailure();
    await store.launchAt("docs", "new", {}, { kind: "new" });
    await store.quitApp("docs");
    api.refusal = null;
    const [launched, quit] = store.toasts.current();
    expect(launched.message).toBe("Docs couldn't open that.");
    expect(quit.message).toBe("Docs couldn't be quit.");
    for (const toast of [launched, quit]) {
      expect(toast.actions.map((action) => action.label)).toEqual(["Try again", "Ask an agent to fix this"]);
      toast.actions[1].run();
      await settle();
      expect(lastAsk().launch).toBe("chat:app-chat:show");
      // The shell says which app the ask is about, ahead of what the toast said.
      expect(lastAsk().message).toContain(
        `${askLead("docs", "Docs", null)}Imbue Studio showed the user this failure: ${toast.message}`,
      );
    }
  });

  it("offers none where the ask would go through the app that failed, which only a bug report can reach", async () => {
    const store = await startedStore();
    api.refusal = bareFailure();
    await store.launchAt("chat", "new", { message: "hi" }, { kind: "new" });
    const [toast] = store.toasts.current();
    // The toast draws Report a bug in the agent's place.
    expect(toast.isHelpOwed).toBe(true);
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again"]);
  });

  it("says a shortcut's app couldn't be found, offers to remove the shortcut and an agent, and reads the apps again", async () => {
    api.shortcuts = { [OWNER_KEY]: [shortcutRecord("docs", { column: 0, row: 0 })] };
    const store = await startedStore();
    const reads = (): number => api.calls.filter((call) => call === "fetchInventory").length;
    const readsBefore = reads();
    api.nextRefusal = shellRefusal(400, "No registered app named 'docs'", APP_GONE_SENTENCE, "app_unavailable");
    await store.runShortcut(store.getState().shortcutsByPerson[OWNER_KEY][0]);
    await settle();
    const [toast] = store.toasts.current();
    expect(toast.message).toBe("Docs couldn't be found in this workspace, so nothing was opened.");
    expect(toast.actions.map((action) => action.label)).toEqual(["Remove shortcut", "Ask an agent to fix this"]);
    expect(reads()).toBe(readsBefore + 1);
    toast.actions[0].run();
    await settle();
    expect(api.calls).toContain("removeOwnShortcut:docs:new");
  });

  it("offers no Remove shortcut once the workspace, read again, no longer holds the shortcut", async () => {
    api.shortcuts = { [OWNER_KEY]: [shortcutRecord("docs", { column: 0, row: 0 })] };
    const store = await startedStore();
    const [shortcut] = store.getState().shortcutsByPerson[OWNER_KEY];
    // The shell drops a gone app's shortcuts itself; this window has not heard yet.
    api.shortcuts = { [OWNER_KEY]: [] };
    api.nextRefusal = shellRefusal(400, "No registered app named 'docs'", APP_GONE_SENTENCE, "app_unavailable");
    await store.runShortcut(shortcut);
    await settle();
    expect(store.getState().shortcutsByPerson[OWNER_KEY]).toEqual([]);
    const [toast] = store.toasts.current();
    expect(toast.message).toBe("Docs couldn't be found in this workspace, so nothing was opened.");
    expect(toast.actions.map((action) => action.label)).toEqual(["Ask an agent to fix this"]);
  });

  it("names a shortcut whose app is gone by the names it was made with, and a launch path by its label", async () => {
    api.shortcuts = {
      [OWNER_KEY]: [
        { ...shortcutRecord("buildlog", { column: 0, row: 0 }), app_display_name: "Build log", launch_label: "Log" },
        {
          ...shortcutRecord("docs", { column: 1, row: 0 }, "old"),
          app_display_name: "Docs",
          launch_label: "Old doc",
        },
        shortcutRecord("gone", { column: 2, row: 0 }),
      ],
    };
    const store = await startedStore();
    for (const shortcut of store.getState().shortcutsByPerson[OWNER_KEY]) await store.runShortcut(shortcut);
    expect(
      store.toasts.current().map((toast) => [toast.message, toast.actions.map((action) => action.label)]),
    ).toEqual([
      [
        "Build log couldn't be found in this workspace, so nothing was opened.",
        ["Remove shortcut", "Ask an agent to fix this"],
      ],
      ["Docs no longer offers “Old doc”, so nothing was opened.", ["Remove shortcut", "Ask an agent to fix this"]],
      // One made before the shell kept names says what it can.
      [
        "This shortcut's app couldn't be found in this workspace, so nothing was opened.",
        ["Remove shortcut", "Ask an agent to fix this"],
      ],
    ]);
  });

  it("asks a gone app's window's agent in the main chat, and toasts a refused ask with Draft it in a chat", async () => {
    const store = await startedStore();
    const gone = store.goneAppFailure("buildlog");
    expect(gone).toMatchObject({ message: "This app couldn't be found in this workspace.", isHelpOwed: true });
    expect(store.failureConnection.hasShell()).toBe(true);
    await store.failureConnection.askAgent(`${gone.message}\n${gone.details}`);
    await settle();
    expect(lastAsk().launch).toBe("chat:new:new");
    expect(lastAsk().message).toContain('the app registered as "buildlog"');
    api.nextRefusal = refusedWith(500, null, "boom");
    const outcome = await store.failureConnection.askAgent("Fix this.");
    expect(outcome.isOpened).toBe(false);
    const [toast] = store.toasts.current();
    expect(toast.actions.map((action) => action.label)).toEqual(["Draft it in a chat"]);
    expect(toast.details).toContain("What the agent was asked:\nFix this.");
  });

  it("moves a window whose desktop another window deleted off it, says where it is now, and tries again there", async () => {
    api.desktops = [desktopRecord("home"), desktopRecord("research")];
    api.clients = [clientRecord(CLIENT, { active_desktop: "research" })];
    api.writeLayout("research", CLIENT, { updated_at: null, placements: [] });
    const store = await startedStore();
    expect(store.getState().activeDesktopId).toBe("research");
    // Another window deleted it; this one has not heard.
    api.desktops = [desktopRecord("home")];
    api.nextRefusal = shellRefusal(
      404,
      "Desktop 'research' not found",
      "That desktop was just deleted, so nothing was changed.",
      "desktop_gone",
      true,
    );
    await store.launchAt("docs", "new", {}, { kind: "new" });
    expect(store.getState().activeDesktopId).toBe("home");
    const [toast] = store.toasts.current();
    expect(toast.message).toBe(
      "The desktop you were on was deleted in another window, so nothing was opened. You're now on “Home”.",
    );
    // A stale view the window recovered from itself: no agent, only Try again, which opens where the window is now.
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again"]);
    toast.actions[0].run();
    await settle();
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe("launch:home:docs:new:{}:new");
  });

  it("notes a send whose window's place the shell could not write, with an agent and no bug report beside it", async () => {
    const store = await startedStore();
    store.setCanReportBug(true);
    api.launchUnsavedKind = "not_saved";
    expect(await store.launchAt("chat", "new", { message: "hi" }, { kind: "new" })).not.toBeNull();
    const [toast] = store.toasts.current();
    expect(toast.message).toBe(
      "Your message was sent to Chat, but its window's position couldn't be saved, so it may move back after a reload.",
    );
    expect(toast.isHelpOwed).toBe(false);
    expect(toast.actions.map((action) => action.label)).toEqual(["Ask an agent to fix this"]);
    api.launchUnsavedKind = null;
    // A launch that is not a send is named by its label.
    api.launchUnsavedKind = "out_of_space";
    await store.launchAt("docs", "new", {}, { kind: "new" });
    expect(last(store.toasts.current())?.message).toBe(
      "“New doc” went through in Docs, but this workspace is out of space, so window changes can't be saved.",
    );
  });
});

describe("failure toasts", () => {
  beforeEach(() => {
    // Docs is built in, so its failures are Imbue's to hear about; Notes is a user's own app.
    api.apps = [appRecord("docs", { system: true }), appRecord("notes")];
  });

  async function storeReportingBugs(
    reportBug: (failure: ReportedFailure | null) => void,
    isOpeningHelp: boolean,
    redraw: () => void = () => undefined,
  ): Promise<DesktopStore> {
    const store = makeStore(redraw, { reportBug });
    store.setCanReportBug(isOpeningHelp);
    await store.start(NO_LINK);
    return store;
  }

  it("words an app's refusal of a launch by its display name, with the app's reason behind See details", async () => {
    const store = await startedStore();
    api.refusal = refusedWith(400, { detail: "docs refused the launch: no account is signed in" });
    await store.runLaunch("docs", "new", "new");

    expect(store.toasts.current()).toMatchObject([
      {
        message: "Docs couldn't open that.",
        details: "HTTP 400\ndocs refused the launch: no account is signed in",
        actions: [],
        isLasting: true,
      },
    ]);
  });

  it("words a launch the app could not answer as the fallback, with Try again, and where no agent can be asked a Report a bug that files its failure", async () => {
    const reportBug = vi.fn();
    const store = await storeReportingBugs(reportBug, true);
    api.refusal = refusedWith(502, { detail: "docs answered the launch with 500: boom" });
    await store.runLaunch("docs", "new", "new");

    const [toast] = store.toasts.current();
    expect(toast).toMatchObject({
      message: "Docs couldn't open that.",
      details: "HTTP 502\ndocs answered the launch with 500: boom",
      isLasting: true,
      isHelpOwed: true,
      isBugReportOffered: true,
    });
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again"]);
    store.reportBugAction()?.({ message: toast.message, details: toast.details });
    expect(reportBug).toHaveBeenCalledWith({
      message: "Docs couldn't open that.",
      details: "HTTP 502\ndocs answered the launch with 500: boom",
    });
  });

  it("offers Report a bug on a toast already up once the embedder says it opens one, and redraws for it", async () => {
    const reportBug = vi.fn();
    const redraw = vi.fn();
    const store = await storeReportingBugs(reportBug, false, redraw);
    api.refusal = refusedWith(502, { detail: "docs answered the launch with 500: boom" });
    await store.runLaunch("docs", "new", "new");
    expect(store.toasts.current()[0].isHelpOwed).toBe(true);
    expect(store.reportBugAction()).toBeNull();

    redraw.mockClear();
    store.setCanReportBug(true);
    expect(redraw).toHaveBeenCalled();
    store.reportBugAction()?.({ message: "m", details: null });
    expect(reportBug).toHaveBeenCalledWith({ message: "m", details: null });

    store.setCanReportBug(false);
    expect(store.reportBugAction()).toBeNull();
  });

  it("opens a page's bug report with its failure, or with none, only while the embedder opens one", async () => {
    const reportBug = vi.fn();
    const store = await storeReportingBugs(reportBug, false);
    store.reportBugFromPage("docs", { message: "Docs couldn't save.", details: "HTTP 500" });
    expect(reportBug).not.toHaveBeenCalled();
    store.setCanReportBug(true);
    store.reportBugFromPage("docs", { message: "Docs couldn't save.", details: "HTTP 500" });
    store.reportBugFromPage("docs", null);
    expect(reportBug.mock.calls).toEqual([[{ message: "Docs couldn't save.", details: "HTTP 500" }], [null]]);
  });

  it("opens no bug report for a user's own app, from its page or from a toast about its launch", async () => {
    const reportBug = vi.fn();
    const store = await storeReportingBugs(reportBug, true);
    expect([store.canReportBugFor("docs"), store.canReportBugFor("notes")]).toEqual([true, false]);
    store.reportBugFromPage("notes", { message: "Notes couldn't save.", details: "HTTP 500" });
    expect(reportBug).not.toHaveBeenCalled();

    api.refusal = refusedWith(502, { detail: "notes answered the launch with 500: boom" });
    await store.runLaunch("notes", "new", "new");
    // No agent can be asked here, and the fault is not Imbue's: the toast stays up, with no bug report.
    expect(store.toasts.current()[0]).toMatchObject({
      message: "Notes couldn't open that.",
      isLasting: true,
      isBugReportOffered: false,
    });
  });

  it("offers Report a bug for a user's own app's window when the shell failed to open it", async () => {
    const store = await storeReportingBugs(vi.fn(), true);
    api.refusal = refusedWith(500, { detail: "the layout could not be written" });
    await store.openWindowAt("notes", "/c", "new");
    expect(store.toasts.current()[0]).toMatchObject({ isHelpOwed: true, isBugReportOffered: true });
  });

  it("shows an app's own sentence as written, which owes help unless the app calls the refusal routine", async () => {
    const store = await storeReportingBugs(vi.fn(), true);
    api.refusal = refusedWith(502, {
      detail: "docs answered the launch with 503: still loading",
      user_facing_message: "Docs is still starting. Try again in a few seconds.",
      routine: true,
    });
    await store.runLaunch("docs", "new", "new");
    api.refusal = refusedWith(502, {
      detail: "docs answered the launch with 500: index unreadable",
      user_facing_message: "Docs couldn't read its notes.",
    });
    await store.runLaunch("docs", "new", "new");

    expect(store.toasts.current().map((toast) => [toast.message, toast.isHelpOwed])).toEqual([
      ["Docs is still starting. Try again in a few seconds.", false],
      ["Docs couldn't read its notes.", true],
    ]);
  });

  it("says only that the workspace didn't answer, never prefixed with what failed", async () => {
    const store = await startedStore();
    api.refusal = refusedWith(504, null, "Backend timed out");
    await store.runLaunch("docs", "new", "new");
    expect(store.toasts.current()[0]).toMatchObject({
      message: notAnsweredSentence("change"),
      details: "HTTP 504\nBackend timed out",
      actions: [],
    });
  });

  it("leaves a plain note where the control just pressed is the retry, its reason behind See details", async () => {
    const store = await startedStore();
    api.refusal = refusedWith(409, { detail: "Window win-1 is pinned and cannot be closed" });
    await store.closeWindow("win-1");
    expect(store.toasts.current()).toMatchObject([
      {
        message: "This window couldn't be closed.",
        details: "HTTP 409\nWindow win-1 is pinned and cannot be closed",
        actions: [],
        isLasting: false,
      },
    ]);
    vi.advanceTimersByTime(TOAST_DURATION_MS);
    expect(notices()).toEqual([]);
  });

  it("leaves a plain note for a refusal the server calls routine, in the server's own sentence", async () => {
    const store = await startedStore();
    const sentence = "This is a preview of a proposed change; it cannot change the live workspace.";
    api.refusal = refusedWith(403, { detail: sentence, user_facing_message: sentence, routine: true });
    expect(await store.relayEmbedderMessage({ type: "open:file", path: "/home/user/plan.md" }, "chat")).toBe(false);
    expect(store.toasts.current()).toMatchObject([{ message: sentence, details: "HTTP 403", isLasting: false }]);
    vi.advanceTimersByTime(TOAST_DURATION_MS);
    expect(notices()).toEqual([]);
  });

  it("keeps a failure that owes help up with its details and a Try again that asks again", async () => {
    const store = await storeReportingBugs(vi.fn(), true);
    api.refusal = refusedWith(500, "<html>Internal Server Error</html>", "<html>Internal Server Error</html>");
    await store.closeWindow("win-1");
    vi.advanceTimersByTime(TOAST_DURATION_MS);
    expect(store.toasts.current()).toMatchObject([
      {
        message: "This window couldn't be closed.",
        details: "HTTP 500\n<html>Internal Server Error</html>",
        isLasting: true,
        isHelpOwed: true,
      },
    ]);
    const [toast] = store.toasts.current();
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again"]);
    api.refusal = null;
    toast.actions[0].run();
    await settle();
    expect(api.calls.filter((call) => call === "closeWindow:home:win-1")).toHaveLength(2);
  });

  it("offers no Try again for a change nothing answered, which may have gone through, nor a refusal with a reason", async () => {
    const store = await startedStore();
    api.refusal = refusedWith(504, null, "Backend timed out");
    await store.closeWindow("win-1");
    api.refusal = refusedWith(400, { detail: "Window win-1 shows a page that cannot be closed" });
    await store.runLaunch("docs", "new", "new");
    expect(store.toasts.current().map((toast) => toast.actions)).toEqual([[], []]);
  });

  it("lets a note that owes no help and has nothing to press go on its own, and keeps one that leaves the person stuck", async () => {
    const store = await startedStore();
    api.refusal = refusedWith(409, { detail: "Window win-1 is pinned and cannot be closed" });
    await store.closeWindow("win-1");
    api.refusal = null;
    // A shortcut whose app is gone leaves the person unable to open what they meant to: with no app to ask an agent
    // through, its note stays for Report a bug.
    await store.runLaunch("gone", "new", "new");
    const stuck = "This shortcut's app couldn't be found in this workspace, so nothing was opened.";
    expect(notices()).toEqual(["This window couldn't be closed.", stuck]);
    vi.advanceTimersByTime(TOAST_DURATION_MS);
    expect(notices()).toEqual([stuck]);
    expect(store.toasts.current()[0]).toMatchObject({ isLasting: true, isHelpOwed: true, actions: [] });
  });
});

describe("desktop news", () => {
  /** The id the store minted for the ``index``-th report it sent. */
  function reportIdOf(index: number): string | null {
    return socket.reports[index].reportId;
  }

  it("takes no echo of a switch the user has since replaced, nor news older than any it heard", async () => {
    const store = await startedStore();
    await store.switchDesktop("work");
    await store.switchDesktop("home");
    const reportsSent = socket.reports.length;
    const [toWork, toHome] = [reportIdOf(reportsSent - 2), reportIdOf(reportsSent - 1)];
    deliverDesktopNews("work", 1, toWork);
    await settle();
    deliverDesktopNews("home", 2, toHome);
    await settle();
    deliverDesktopNews("work", 2);
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(socket.reports).toHaveLength(reportsSent);
    expect(api.calls.filter((call) => call === "fetchPlacements:work")).toHaveLength(1);
  });

  it("reports each move at the newest revision it heard, from one page", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 4 })];
    const store = await startedStore();
    socket.deliver().onConnected();
    // The landing and the connect are made at the record's revision, and switches made before their own news
    // returns stay there.
    await store.switchDesktop("work");
    await store.switchDesktop("home");
    deliverDesktopNews("work", 7);
    await settle();
    await store.switchDesktop("home");
    expect(socket.reports).toEqual([
      moveReport("home", "", 4),
      moveReport("home", "", 4),
      moveReport("work", "home", 4),
      moveReport("home", "work", 4),
      followingReport("work"),
      moveReport("home", "work", 7),
    ]);
    expect(new Set(socket.reports.map((report) => report.pageId)).size).toBe(1);
  });

  it("ends on its latest switch when a move written before it reaches the window after it", async () => {
    const store = await startedStore();
    await store.switchDesktop("work");
    const toWork = reportIdOf(socket.reports.length - 1);
    // An agent op moved the client home just before the switch was written, and its news arrives late.
    deliverDesktopNews("home", 1);
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
    deliverDesktopNews("work", 2, toWork);
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(socket.reports.slice(-2)).toEqual([followingReport("home"), followingReport("work")]);
  });

  it("ends on the desktop chosen last when the switches wait on a save", async () => {
    const store = await startedStore();
    store.minimizeWindow("win-1");
    const answer = api.holdWrites();
    const switches = ["work", "home", "work", "home"].map((desktopId) => store.switchDesktop(desktopId));
    answer();
    await Promise.all(switches);
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(socket.reports.slice(-4)).toEqual([
      moveReport("work", "home"),
      moveReport("home", "work"),
      moveReport("work", "home"),
      moveReport("home", "work"),
    ]);
  });

  it("ends on the latest news when following waits on a save", async () => {
    const store = await startedStore();
    store.minimizeWindow("win-1");
    const reportsBefore = socket.reports.length;
    const answer = api.holdWrites();
    deliverDesktopNews("work", 1);
    deliverDesktopNews("home", 2);
    answer();
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(socket.reports.slice(reportsBefore)).toEqual([followingReport("work"), followingReport("home")]);
  });

  it("re-asserts a switch made while the socket was down over a record no newer than it heard", async () => {
    const store = await startedStore();
    socket.deliver().onConnected();
    deliverDesktopNews("work", 3);
    await settle();
    // The user goes home while the socket is down, and that report is lost with it.
    await store.switchDesktop("home");
    api.clients = [clientRecord(CLIENT, { active_desktop: "work", desktop_revision: 3 })];
    socket.deliver().onConnected();
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(last(socket.reports)).toEqual(moveReport("home", ""));
  });

  it("registers a reconnect on the desktop its record names without moving the client", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 1 })];
    await startedStore();
    socket.deliver().onConnected();
    const reportsBefore = socket.reports.length;
    socket.deliver().onConnected();
    await settle();
    // Another window moved the client to work after the record was read: nothing this window sent moves it back.
    deliverDesktopNews("work", 2);
    await settle();
    expect(socket.reports.slice(reportsBefore)).toEqual([followingReport("home"), followingReport("work")]);
  });

  it("counts from the record again when the shell's record was reset under the page", async () => {
    const store = await startedStore();
    socket.deliver().onConnected();
    deliverDesktopNews("work", 5);
    await settle();
    // The shell's client record is restored from an older copy while the socket is down.
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 1 })];
    socket.deliver().onConnected();
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(last(socket.reports)).toEqual(moveReport("work", ""));
    // The window's report is written at revision 2, and an op's move after it at 3: the window follows the op.
    deliverDesktopNews("home", 3);
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
  });

  it("follows news counted from a reset record while a reconnect waits on its save", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 5 })];
    const store = await startedStore();
    socket.deliver().onConnected();
    store.minimizeWindow("win-1");
    const answerWrites = api.holdWrites();
    // The shell's client record is restored from an older copy while the socket is down.
    api.clients = [clientRecord(CLIENT, { active_desktop: "work", desktop_revision: 1 })];
    socket.deliver().onConnected();
    await settle();
    const reportsBefore = socket.reports.length;
    // Another window moves the client to work, counted from the restored record, while this one's save is out.
    deliverDesktopNews("work", 2);
    answerWrites();
    await settle();
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(socket.reports.slice(reportsBefore)).toEqual([followingReport("home"), followingReport("work")]);
  });

  it("follows news heard while a reconnect reads the record, and moves the client nowhere", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 1 })];
    const store = await startedStore();
    socket.deliver().onConnected();
    store.minimizeWindow("win-1");
    const answerReads = api.holdReads();
    const answerWrites = api.holdWrites();
    socket.deliver().onConnected();
    const reportsBefore = socket.reports.length;
    // Another window moves the client to work while the record read is out; following it waits on this one's save.
    deliverDesktopNews("work", 2);
    answerReads();
    await settle();
    answerWrites();
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    // The follow lands before the reconnect reports, so both register the connection on the desktop followed.
    expect(socket.reports.slice(reportsBefore)).toEqual([followingReport("work"), followingReport("work")]);
  });

  it("takes a record newer than the news heard while reading it once that news's follow has landed", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 1 })];
    const store = await startedStore();
    socket.deliver().onConnected();
    store.minimizeWindow("win-1");
    const answerReads = api.holdReads();
    const answerWrites = api.holdWrites();
    // Another window moves the client to work and back home: this window hears the first move while the record read is
    // out, and following it waits on this window's save; the record it reads is the second move's.
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 3 })];
    socket.deliver().onConnected();
    deliverDesktopNews("work", 2);
    answerReads();
    await settle();
    answerWrites();
    await settle();
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
  });
});

describe("gestures", () => {
  it("a move writes the frame on release, and a release in a zone writes the state instead", async () => {
    const store = await startedStore();
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.updateWindowMove({ x: 150, y: 90 });
    expect(store.getGesture()).toMatchObject({ kind: "move", windowId: "win-1", zone: null });
    store.endWindowMove({ x: 150, y: 90 });
    const moved = last(activePlacements(store.getState()));
    expect(moved?.window_id).toBe("win-1");
    expect(moved?.frame.x).toBeCloseTo(0.1, 6);
    expect(moved?.frame.y).toBeCloseTo(0.0975, 6);
    expect(store.getGesture()).toBeNull();

    store.beginWindowMove("win-1", { x: 200, y: 100 });
    store.updateWindowMove({ x: 5, y: 400 });
    expect(store.getGesture()).toMatchObject({ zone: "SNAPPED_LEFT" });
    expect(store.snapPreviewRect()).toEqual({ x: 0, y: 0, width: 500, height: 800 });
    store.endWindowMove({ x: 5, y: 400 });
    const snapped = last(activePlacements(store.getState()));
    expect(snapped?.state).toBe("SNAPPED_LEFT");
    expect(snapped?.frame).toEqual(moved?.frame);
  });

  it("drops a raise of another window while a move or resize is in progress, and keeps the gestured window's own", async () => {
    const store = await startedStore();
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    // A page reporting focus mid-drag, a notification click: not the user choosing that window.
    store.raiseWindow("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    store.raiseWindow("win-1");
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    store.endWindowMove({ x: 150, y: 90 });
    expect(last(activePlacements(store.getState()))?.window_id).toBe("win-1");
    store.raiseWindow("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-2");

    store.beginWindowResize("win-1", "e");
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    store.raiseWindow("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    store.endWindowResize({ x: 20, y: 0 });
    expect(last(activePlacements(store.getState()))?.window_id).toBe("win-1");
  });

  it("dragging a maximized window un-snaps it after the release distance", async () => {
    const store = await startedStore();
    store.setWindowState("win-1", "MAXIMIZED");
    store.beginWindowMove("win-1", { x: 500, y: 18 });
    store.updateWindowMove({ x: 505, y: 20 });
    expect(store.getGesture()).toMatchObject({ isUnsnapped: false });
    store.updateWindowMove({ x: 500, y: 300 });
    expect(store.getGesture()).toMatchObject({ isUnsnapped: true, zone: null });
    store.endWindowMove({ x: 500, y: 300 });
    const placement = last(activePlacements(store.getState()));
    expect(placement?.state).toBe("NORMAL");
    expect(placement?.frame.width).toBeCloseTo(0.6, 6);
  });

  it("a resize writes the frame; resizing a snapped window un-snaps it first", async () => {
    const store = await startedStore();
    store.beginWindowResize("win-1", "se");
    store.updateWindowResize({ x: 100, y: 50 });
    store.endWindowResize({ x: 100, y: 50 });
    const resized = last(activePlacements(store.getState()));
    expect(resized?.frame.width).toBeCloseTo(0.7, 6);
    expect(resized?.frame.height).toBeCloseTo(0.7625, 6);

    store.setWindowState("win-1", "SNAPPED_RIGHT");
    store.beginWindowResize("win-1", "w");
    expect(last(activePlacements(store.getState()))).toMatchObject({ state: "NORMAL", frame: { x: 0.5, width: 0.5 } });
  });

  it("a window that cannot maximize moves, and is never snapped, maximized, or made fullscreen", async () => {
    api.apps = [
      appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, can_maximize: false } }),
      appRecord("notes"),
    ];
    const store = await startedStore();

    store.beginWindowMove("win-1", { x: 200, y: 100 });
    store.updateWindowMove({ x: 5, y: 400 });
    expect(store.getGesture()).toMatchObject({ zone: null });
    expect(store.snapPreviewRect()).toBeNull();
    store.endWindowMove({ x: 5, y: 400 });
    const moved = placementOf(store.getState().layout, "win-1");
    expect(moved.state).toBe("NORMAL");
    // Released where the drag took it, its bottom edge held inside the backdrop: not the left half.
    expect(moved.frame.y).toBeCloseTo(0.3, 6);
    expect(moved.frame.width).toBeCloseTo(0.6, 6);

    for (const ask of [
      () => store.setWindowState("win-1", "MAXIMIZED"),
      () => store.toggleMaximized("win-1"),
      () => store.toggleFullscreen("win-1"),
    ]) {
      ask();
      expect(placementOf(store.getState().layout, "win-1").state).toBe("NORMAL");
    }

    // Its title bar is the standard one, and so is its minimum size.
    store.beginWindowResize("win-1", "se");
    store.updateWindowResize({ x: -900, y: -900 });
    store.endWindowResize({ x: -900, y: -900 });
    expect(store.windowRect("win-1")).toMatchObject({ width: 320, height: 240 });
  });

  it("a window under the compact title bar resizes below the standard minimum, and snaps and maximizes", async () => {
    api.apps = [
      appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "compact" } }),
      appRecord("notes"),
    ];
    const store = await startedStore();

    for (const [windowId, minimum] of [
      ["win-1", { width: 200, height: 120 }],
      ["win-2", { width: 320, height: 240 }],
    ] as const) {
      store.beginWindowResize(windowId, "se");
      store.updateWindowResize({ x: -900, y: -900 });
      expect(store.gestureRectFor(windowId)).toMatchObject(minimum);
      store.endWindowResize({ x: -900, y: -900 });
      expect(store.windowRect(windowId)).toMatchObject(minimum);
    }

    store.beginWindowMove("win-1", { x: 100, y: 10 });
    store.updateWindowMove({ x: 5, y: 400 });
    expect(store.getGesture()).toMatchObject({ zone: "SNAPPED_LEFT" });
    store.endWindowMove({ x: 5, y: 400 });
    expect(placementOf(store.getState().layout, "win-1").state).toBe("SNAPPED_LEFT");
    store.toggleMaximized("win-1");
    expect(placementOf(store.getState().layout, "win-1").state).toBe("MAXIMIZED");
    store.toggleFullscreen("win-1");
    expect(placementOf(store.getState().layout, "win-1").state).toBe("FULLSCREEN");
  });

  it("a snapped window under the compact title bar un-snaps at its own size, below the standard minimum", async () => {
    api.apps = [
      appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "compact" } }),
      appRecord("notes"),
    ];
    const snapped = placementRecord("win-1", {
      state: "SNAPPED_LEFT",
      frame: { x: 0.1, y: 0.1, width: 0.2, height: 0.15 },
    });
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [snapped] });
    const store = await startedStore();

    store.beginWindowMove("win-1", { x: 250, y: 18 });
    store.updateWindowMove({ x: 400, y: 300 });
    expect(store.getGesture()).toMatchObject({ isUnsnapped: true, zone: null });
    expect(store.gestureRectFor("win-1")).toMatchObject({ width: 200, height: 120 });
    store.endWindowMove({ x: 400, y: 300 });

    expect(placementOf(store.getState().layout, "win-1").state).toBe("NORMAL");
    expect(store.windowRect("win-1")).toMatchObject({ width: 200, height: 120 });
  });

  it("the entry's Restore size brings back a window that cannot maximize from a stored fullscreen or maximized placement", async () => {
    api.apps = [
      appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "compact", can_maximize: false } }),
      appRecord("notes"),
    ];
    for (const state of ["FULLSCREEN", "MAXIMIZED"] as const) {
      api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-1", { state })] });
      const store = await startedStore();
      expect(placementOf(store.getState().layout, "win-1").state).toBe(state);

      store.toggleMaximized("win-1");

      expect(placementOf(store.getState().layout, "win-1").state).toBe("NORMAL");
    }
  });

  it("a move or resize in progress schedules no redraw; its start and end do", async () => {
    let redraws = 0;
    const store = await startedStore(() => void (redraws += 1));
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    const afterBegin = redraws;
    expect(afterBegin).toBeGreaterThan(0);
    store.updateWindowMove({ x: 150, y: 90 });
    store.updateWindowMove({ x: 5, y: 400 });
    expect(store.gestureRectFor("win-1")).not.toBeNull();
    expect(store.windowRect("win-1")).toEqual(store.gestureRectFor("win-1"));
    expect(store.snapPreviewRect()).not.toBeNull();
    expect(redraws).toBe(afterBegin);
    store.endWindowMove({ x: 200, y: 200 });
    expect(redraws).toBeGreaterThan(afterBegin);
    expect(store.gestureRectFor("win-1")).toBeNull();
    expect(store.windowRect("win-1")).toEqual(store.renderedRect(placementOf(store.getState().layout, "win-1")));

    const beforeResize = redraws;
    store.beginWindowResize("win-1", "se");
    expect(redraws).toBeGreaterThan(beforeResize);
    const afterResizeBegin = redraws;
    store.updateWindowResize({ x: 20, y: 20 });
    store.updateWindowResize({ x: 40, y: 40 });
    expect(store.gestureRectFor("win-1")?.width).toBeCloseTo(640, 6);
    expect(redraws).toBe(afterResizeBegin);
    store.endWindowResize({ x: 40, y: 40 });
    expect(redraws).toBeGreaterThan(afterResizeBegin);
  });

  /** A store whose owner has two shortcuts: docs at (0,0) and notes beside it at (1,0), or at ``notesCell`` when
   *  one is given. */
  async function shortcutStore(options: { notesCell?: GridCell; redraw?: () => void } = {}): Promise<DesktopStore> {
    api.desktops = [desktopRecord("home"), desktopRecord("work")];
    api.shortcuts = {
      [OWNER_KEY]: [
        shortcutRecord("docs", { column: 0, row: 0 }),
        shortcutRecord("notes", options.notesCell ?? { column: 1, row: 0 }),
      ],
    };
    return startedStore(options.redraw);
  }

  it("an internal app's shortcut is not drawn until the app is an ordinary one again", async () => {
    // An internal app keeps a shortcut a person already holds, undrawn, until the app is an ordinary one.
    api.apps = [appRecord("docs"), appRecord("notes", { internal: true })];
    const store = await shortcutStore();
    expect(cellsByApp(store)).toEqual({ docs: "0,0" });

    socket.deliver().onAppsUpdated([appRecord("docs"), appRecord("notes")]);
    expect(cellsByApp(store)).toEqual({ docs: "0,0", notes: "1,0" });
  });

  it("a shortcut drag lifts the icon out of its own cell and lands it in the cell under the pointer", async () => {
    const store = await shortcutStore();
    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    store.updateShortcutDrag({ x: 230, y: 260 }, { x: 200, y: 220 });
    expect(store.getGesture()).toMatchObject({
      kind: "shortcut",
      originCell: { column: 0, row: 0 },
      targetCell: { column: 2, row: 2 },
      lift: { x: 200, y: 220 },
    });
    // An empty cell needs no room made: nothing else moves.
    expect(cellsByApp(store)).toEqual({ docs: "2,2", notes: "1,0" });
    store.endShortcutDrag({ x: 230, y: 260 }, { x: 200, y: 220 });
    await settle();
    expect(api.calls).toContain("moveOwnShortcut:docs:new:2,2");
    expect(store.getGesture()).toBeNull();
    expect(store.shortcutRect("docs", "new")).toMatchObject({ x: 208, y: 240 });
  });

  it("a shortcut held over an occupied cell sends the occupant aside, and the drop draws that at once", async () => {
    const store = await shortcutStore();
    // The nearest free cell to notes is the one docs is leaving, so the two swap.
    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    store.updateShortcutDrag({ x: 130, y: 40 }, { x: 100, y: 0 });
    expect(cellsByApp(store)).toEqual({ docs: "1,0", notes: "0,0" });
    store.endShortcutDrag({ x: 130, y: 40 }, { x: 100, y: 0 });
    // Both cells are drawn before the round trip rather than after it, so the drop shows no jump back.
    expect(cellsByApp(store)).toEqual({ docs: "1,0", notes: "0,0" });
    // One request, naming the shortcut that was dragged: the shell displaces the occupant itself.
    await settle();
    expect(api.calls.filter((call) => call.startsWith("moveOwnShortcut"))).toEqual(["moveOwnShortcut:docs:new:1,0"]);
  });

  it("only a new cell under the pointer redraws during a shortcut drag: the lift itself is painted", async () => {
    let redraws = 0;
    const store = await shortcutStore({ redraw: () => void (redraws += 1) });
    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    const afterBegin = redraws;
    store.updateShortcutDrag({ x: 40, y: 45 }, { x: 10, y: 5 });
    expect(redraws).toBe(afterBegin);
    store.updateShortcutDrag({ x: 230, y: 260 }, { x: 200, y: 220 });
    expect(redraws).toBeGreaterThan(afterBegin);
  });

  it("a drop back into the cell it came from asks the shell for nothing", async () => {
    const store = await shortcutStore();
    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    store.endShortcutDrag({ x: 30, y: 40 }, { x: 0, y: 0 });
    await settle();
    expect(api.calls.filter((call) => call.startsWith("moveOwnShortcut"))).toEqual([]);
  });

  it("a drop commits what the room made moved, not a cell the placement had re-fitted", async () => {
    const store = await shortcutStore({ notesCell: { column: 20, row: 0 } });
    // notes is stored off the ten columns this backdrop gives, so the placement has always drawn it at (9,0).
    expect(cellsByApp(store)).toEqual({ docs: "0,0", notes: "9,0" });
    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    store.endShortcutDrag({ x: 30, y: 40 }, { x: 0, y: 0 });
    await settle();
    expect(api.calls.filter((call) => call.startsWith("moveOwnShortcut"))).toEqual([]);
    expect(store.getState().shortcutsByPerson[OWNER_KEY].map((shortcut) => shortcut.cell)).toEqual([
      { column: 0, row: 0 },
      { column: 20, row: 0 },
    ]);
  });

  it("puts the cells back and says so when the shell refuses an arrangement", async () => {
    const store = await shortcutStore();
    api.refusal = "down";
    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    store.endShortcutDrag({ x: 130, y: 40 }, { x: 100, y: 0 });
    await settle();
    expect(cellsByApp(store)).toEqual({ docs: "0,0", notes: "1,0" });
    expect(notices()).toEqual(["Couldn't move this shortcut, so it's back where it was."]);
  });

  it("offers Try again on a drop the shell failed with no reason, which makes the same move again", async () => {
    const store = await shortcutStore();
    api.refusal = refusedWith(500, null, "boom");
    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    store.endShortcutDrag({ x: 130, y: 40 }, { x: 100, y: 0 });
    await settle();
    expect(cellsByApp(store)).toEqual({ docs: "0,0", notes: "1,0" });
    const [toast] = store.toasts.current();
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again"]);

    api.refusal = null;
    toast.actions[0].run();
    await settle();
    const moves = api.calls.filter((call) => call.startsWith("moveOwnShortcut"));
    expect(moves).toHaveLength(2);
    expect(moves[1]).toBe(moves[0]);
    expect(cellsByApp(store)).toEqual({ docs: "1,0", notes: "0,0" });
  });
});

describe("presence", () => {
  it("a pushed presence set replaces the connected users and schedules a redraw", async () => {
    let redraws = 0;
    const store = await startedStore(() => void (redraws += 1));
    const before = redraws;
    expect(getPresentUsers()).toEqual([]);
    socket.deliver().onPresenceUpdated([presentUserRecord("user-bob-4471")]);
    expect(getPresentUsers().map((user) => user.user_id)).toEqual(["user-bob-4471"]);
    expect(redraws).toBe(before + 1);
    expect(store.getState().desktops).toHaveLength(2);
    // Who is here changed, so the clients (what each person looks at) are read again.
    await settle();
    expect(api.calls).toContain("fetchClients");
  });
});

describe("pinned entries", () => {
  const pinnedApp = appRecord("buddy", { pin: { path: "/", style: "avatar", scope: "linked", default_mode: "bar" } });

  async function pinnedStore(): Promise<DesktopStore> {
    api.desktops = [
      desktopRecord("home", {
        windows: [windowRecord("win-1", "docs", "/a"), windowRecord("win-9", "buddy", "/", { is_pinned: true })],
      }),
      desktopRecord("work"),
    ];
    api.clients = [
      clientRecord(CLIENT, {
        entries: { buddy: { mode: "floating", style: "plain", position: null, is_window_shown: true } },
      }),
    ];
    const store = makeStore();
    await store.start(NO_LINK);
    socket.deliver().onAppsUpdated([appRecord("docs"), pinnedApp]);
    return store;
  }

  it("takes the record's entries and the workspace's selection again after a reconnect", async () => {
    const store = await pinnedStore();
    socket.deliver().onConnected();
    // Another window of this client moved the entry, and someone chose a design, while the socket was down.
    api.clients = [
      clientRecord(CLIENT, {
        entries: { buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: true } },
      }),
    ];
    api.avatars = { ...api.avatars, selected: "jelly-cat" };
    socket.deliver().onConnected();
    await settle();
    expect(store.getState().entries.buddy).toEqual({
      mode: "bar",
      style: "avatar",
      position: null,
      is_window_shown: true,
    });
    expect(store.getState().avatar.design).toBe("jelly-cat");
  });

  it("an entries push that lands while the client records are read stands over the records' older answer", async () => {
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-9", "buddy", "/", { is_pinned: true })] })];
    api.clients = [
      clientRecord(CLIENT, {
        entries: { buddy: { mode: "floating", style: "plain", position: null, is_window_shown: true } },
      }),
    ];
    const answerReads = api.holdReads();
    const store = makeStore();
    const starting = store.start(NO_LINK);
    await settle();
    socket.deliver().onClientEntriesChanged({
      clientId: CLIENT,
      entries: { buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: true } },
    });
    answerReads();
    await starting;
    expect(store.getState().entries).toEqual({
      buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: true },
    });
  });

  it("leaves the pinned window where a close is refused", async () => {
    const store = await pinnedStore();
    await store.closeWindow("win-9");
    expect(api.calls).toContain("closeWindow:home:win-9");
    expect(store.getState().desktops[0].windows.map((window) => window.id)).toEqual(["win-1", "win-9"]);
  });

  it("the human-facing Close minimizes a pinned window and closes an ordinary one", async () => {
    const store = await pinnedStore();
    store.toggleTaskbarEntry("win-9");
    expect(placementOf(store.getState().layout, "win-9").is_minimized).toBe(false);
    await store.closeOrMinimizeWindow("win-9");
    expect(placementOf(store.getState().layout, "win-9").is_minimized).toBe(true);
    expect(api.calls.filter((call) => call.startsWith("closeWindow"))).toEqual([]);
    expect(store.getState().desktops[0].windows.map((window) => window.id)).toEqual(["win-1", "win-9"]);
    await store.closeOrMinimizeWindow("win-1");
    expect(api.calls).toContain("closeWindow:home:win-1");
  });

  it("drafts into the pinned window as a load the pages follow, not as the page's own report", async () => {
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("win-1", "docs", "/a"),
          windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "independent" }),
        ],
      }),
    ];
    const store = makeStore();
    await store.start(NO_LINK);
    const draftingApps = [
      appRecord("docs"),
      appRecord("buddy", {
        pin: { path: "/", style: "avatar", scope: "independent", default_mode: "floating" },
        launch_paths: [
          launchPathRecord({
            id: "draft",
            path: "/api/intake",
            method: "POST",
            params: ["message"],
            presets: { target: "current_chat", is_draft: "true" },
            draft_param: "message",
          }),
        ],
      }),
    ];
    offerApps(api, socket, draftingApps);
    api.postLaunchAnswer = "/?chat=agent-1";
    const loadsBefore = store.getLayoutLoadsRevision();
    expect(await store.draftIntoPinnedWindow("Draw me")).toBe(true);
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:buddy:draft:{"message":"Draw me"}:window:win-9`,
    );
    // Applied as a layout load: the revision moved, so the live pages follow the stored path to the page.
    expect(store.getLayoutLoadsRevision()).toBe(loadsBefore + 1);
    expect(store.getState().layout.window_paths["win-9"]).toEqual({ path: "/?chat=agent-1", title: "" });
    // Marked as this client's own navigation for that follow, so the pages honour it even where the page just
    // reported leaving that path.
    expect(store.takeOwnNavigation()).toEqual({ windowId: "win-9", path: "/?chat=agent-1" });
    // And the window is shown.
    expect(activePlacements(store.getState()).find((placement) => placement.window_id === "win-9")?.is_minimized).toBe(
      false,
    );
    // A text not about the window's page is launched without it, so the app drafts it where such a text goes.
    expect(await store.draftIntoPinnedWindow("Draw me", false)).toBe(true);
    expect(last(api.calls.filter((call) => call.startsWith("launch")))).toBe(
      `launch:home:buddy:draft:{"message":"Draw me"}:window:win-9:without-page`,
    );
    // A refused draft leaves the window where it was; its toast's Try again drafts again and shows the window.
    store.minimizeWindow("win-9");
    api.refusal = refusedWith(502, { detail: "buddy answered the launch with 500: boom" });
    expect(await store.draftIntoPinnedWindow("Draw me")).toBe(false);
    const isWin9Minimized = (): boolean | undefined =>
      activePlacements(store.getState()).find((placement) => placement.window_id === "win-9")?.is_minimized;
    expect(isWin9Minimized()).toBe(true);
    const [toast] = store.toasts.current();
    expect(toast.message).toBe("Couldn't put that into Buddy.");
    expect(toast.actions.map((action) => action.label)).toEqual(["Try again"]);
    api.refusal = null;
    toast.actions[0].run();
    await settle();
    expect(isWin9Minimized()).toBe(false);
    // A chooser's request, whose dialog has closed by the time it fails, is named in its failure.
    api.refusal = refusedWith(502, { detail: "buddy answered the launch with 500: boom" });
    expect(await store.draftIntoPinnedWindow("Draw me", false, "avatar-request")).toBe(false);
    expect(last(store.toasts.current())?.message).toBe("Couldn't start the avatar request in Buddy.");
    expect(await store.draftIntoPinnedWindow("Theme me", true, "theme-request")).toBe(false);
    expect(last(store.toasts.current())?.message).toBe("Couldn't start the theme request in Buddy.");
    api.refusal = null;
    // A desktop with no pinned app taking a draft has nowhere to put one.
    socket.deliver().onAppsUpdated([appRecord("docs"), appRecord("buddy")]);
    expect(await store.draftIntoPinnedWindow("Draw me")).toBe(false);
  });

  it("navigates this client's view of a linked pinned window as the shell's own desktops record", async () => {
    const store = await pinnedStore();
    const desktopsBefore = store.getDesktopsRevision();
    const loadsBefore = store.getLayoutLoadsRevision();
    expect(await store.navigateOwnWindow("win-9", "/?doc=4")).toBe(true);
    expect(last(api.calls.filter((call) => call.startsWith("reportWindowLocation")))).toBe(
      `reportWindowLocation:home:win-9:${CLIENT}:/?doc=4:Buddy`,
    );
    // A linked window's path is the shared record's, so the answer lands as the shell's desktops record: that
    // revision moved, the layout's own paths did not.
    expect(store.getDesktopsRevision()).toBe(desktopsBefore + 1);
    expect(store.getLayoutLoadsRevision()).toBe(loadsBefore);
    expect(store.getState().desktops[0].windows.find((window) => window.id === "win-9")?.path).toBe("/?doc=4");
    expect(store.getState().layout.window_paths["win-9"]).toBeUndefined();
    // The navigation is marked as this client's own, handed over once.
    expect(store.takeOwnNavigation()).toEqual({ windowId: "win-9", path: "/?doc=4" });
    expect(store.takeOwnNavigation()).toBeNull();
    // A window the desktops do not hold is nothing to move, and a refusal is told to the user; neither leaves a
    // mark for some later follow to lift the stale-snapshot guard by.
    const callsBefore = api.calls.length;
    expect(await store.navigateOwnWindow("win-404", "/")).toBe(false);
    expect(api.calls.length).toBe(callsBefore);
    api.refusal = "no such client";
    expect(await store.navigateOwnWindow("win-9", "/?doc=5")).toBe(false);
    expect(notices()).toEqual(["This window couldn't be moved."]);
    expect(store.getDesktopsRevision()).toBe(desktopsBefore + 1);
    expect(store.takeOwnNavigation()).toBeNull();
  });

  it("restores a pinned window the client never placed at the frame the shell answered, not the cascade", async () => {
    const store = await pinnedStore();
    expect(store.windowRect("win-9")).toEqual({ x: 50, y: 40, width: 900, height: 720 });
    store.toggleTaskbarEntry("win-9");
    expect(activePlacements(store.getState()).find((placement) => placement.window_id === "win-9")).toMatchObject({
      frame: PINNED_WINDOW_FRAME,
      is_minimized: false,
    });
  });

  it("loads this client's entries with its record and takes the shell's word on a change", async () => {
    const store = await pinnedStore();
    expect(store.getState().entries).toEqual({
      buddy: { mode: "floating", style: "plain", position: null, is_window_shown: true },
    });
    socket.deliver().onClientEntriesChanged({ clientId: "other", entries: {} });
    expect(store.getState().entries.buddy.mode).toBe("floating");
    socket.deliver().onClientEntriesChanged({
      clientId: CLIENT,
      entries: { buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: true } },
    });
    expect(store.getState().entries).toEqual({
      buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: true },
    });
  });

  it("writes one field of the presentation over the entry's current look", async () => {
    const store = await pinnedStore();
    await store.setEntryMode("buddy", "bar");
    expect(last(api.calls)).toBe("setEntryPresentation:client-1:buddy:bar:plain:-");
    expect(store.getState().entries.buddy).toEqual({
      mode: "bar",
      style: "plain",
      position: null,
      is_window_shown: true,
    });
    api.refusal = "no such client";
    await store.setEntryMode("buddy", "floating");
    expect(notices()).toEqual(["Couldn't change how Buddy shows in the taskbar, so it's back as it was."]);
    expect(store.getState().entries.buddy.mode).toBe("bar");
    // An app with no pinned window on the active desktop has nothing to write.
    api.refusal = null;
    const attempted = api.calls.filter((call) => call.startsWith("setEntryPresentation")).length;
    await store.setEntryMode("docs", "floating");
    expect(api.calls.filter((call) => call.startsWith("setEntryPresentation"))).toHaveLength(attempted);
  });

  it("an entries push that lands while a write is answered stands over the answer and over a refusal's undo", async () => {
    const store = await pinnedStore();
    // Another window of this client wrote after this one; its push arrives before this write's older answer.
    const pushed = {
      buddy: { mode: "bar", style: "avatar", position: null, is_window_shown: true },
      pal: PLAIN_BAR,
    } as const;
    const writing = store.setEntryMode("buddy", "bar");
    socket.deliver().onClientEntriesChanged({ clientId: CLIENT, entries: pushed });
    await writing;
    expect(store.getState().entries).toEqual(pushed);
    // A refused write does not put its old entry back over what a push meanwhile said of it.
    api.refusal = "no such client";
    const refused = store.setEntryMode("buddy", "floating");
    expect(store.getState().entries.buddy.mode).toBe("floating");
    socket.deliver().onClientEntriesChanged({ clientId: CLIENT, entries: { buddy: PLAIN_BAR } });
    await refused;
    // Not put back, so the toast does not say it was.
    expect(notices()).toEqual(["Couldn't change how Buddy shows in the taskbar."]);
    expect(store.getState().entries).toEqual({ buddy: PLAIN_BAR });
  });

  it("drags a floating entry, clamped inside the backdrop, and writes its position once on release", async () => {
    const store = await pinnedStore();
    // Grabbed 10 pixels inside the box at its default corner (928, 732).
    store.beginFloatingEntryDrag("buddy", { x: 938, y: 742 }, { x: 10, y: 10 });
    expect(store.getGesture()).toMatchObject({
      kind: "floating-entry",
      app: "buddy",
      currentRect: { x: 928, y: 732 },
    });
    store.updateFloatingEntryDrag({ x: 110, y: 210 });
    expect(store.renderedFloatingEntryRect("buddy", null)).toEqual({ x: 100, y: 200, width: 56, height: 56 });
    store.updateFloatingEntryDrag({ x: 5, y: 1000 });
    expect(store.renderedFloatingEntryRect("buddy", null)).toEqual({ x: 0, y: 744, width: 56, height: 56 });
    store.endFloatingEntryDrag({ x: 110, y: 210 });
    // Landed where it was dropped before the shell has answered.
    expect(store.getGesture()).toBeNull();
    expect(store.getState().entries.buddy.position).toEqual({ x: 0.1, y: 0.25 });
    await settle();
    expect(api.calls.filter((call) => call.startsWith("setEntryPresentation"))).toEqual([
      "setEntryPresentation:client-1:buddy:floating:plain:0.1,0.25",
    ]);
    expect(store.renderedFloatingEntryRect("buddy", { x: 0.1, y: 0.25 })).toEqual({
      x: 100,
      y: 200,
      width: 56,
      height: 56,
    });
    expect(store.gestureRectFor("win-9")).toBeNull();
    // An app with no pinned window on the active desktop has no entry to drag.
    store.beginFloatingEntryDrag("docs", { x: 10, y: 10 }, { x: 0, y: 0 });
    expect(store.getGesture()).toBeNull();
  });
});

describe("the avatar", () => {
  it("reads the workspace's design at start and follows the status and selection pushes", async () => {
    api.avatars = { ...api.avatars, selected: "jelly-cat" };
    const store = await startedStore();
    expect(api.calls).toContain("fetchAvatars");
    expect(store.getState().avatar).toEqual({
      design: "jelly-cat",
      defaultDesign: "gummy-seal",
      status: { mood: "idle", is_stale: true },
    });
    socket.deliver().onAvatarStatus({ mood: "working", is_stale: false });
    expect(store.getState().avatar.status).toEqual({ mood: "working", is_stale: false });
    socket.deliver().onAvatarSelectionChanged("gummy-seal");
    expect(store.getState().avatar.design).toBe("gummy-seal");
  });

  it("a selection pushed while the catalog is read stands over the catalog's older answer", async () => {
    const answerReads = api.holdReads();
    const store = makeStore();
    const starting = store.start(NO_LINK);
    await settle();
    socket.deliver().onAvatarSelectionChanged("jelly-cat");
    answerReads();
    await starting;
    await settle();
    expect(store.getState().avatar).toMatchObject({ design: "jelly-cat", defaultDesign: "gummy-seal" });
  });

  it("selects a design through the shell and tells the user about a refusal", async () => {
    const store = await startedStore();
    await store.selectAvatar("jelly-cat");
    expect(last(api.calls)).toBe("selectAvatar:jelly-cat");
    // The window follows the broadcast, not the answer.
    expect(store.getState().avatar.design).toBe("gummy-seal");
    await store.selectAvatar("nobody");
    expect(notices()).toEqual(["Couldn't change the avatar."]);
  });

  it("keeps the initial design when the catalog cannot be read", async () => {
    api.refusal = "down";
    const store = makeStore();
    await store.start(NO_LINK);
    api.refusal = null;
    expect(store.getState().avatar.design).toBe("imbue-character");
  });
});

describe("desktops and shortcuts", () => {
  it("creating a desktop switches to it, and the next one is the first free Desktop N", async () => {
    const store = await startedStore();
    await store.createDesktop("Desktop 1");
    expect(store.getState().activeDesktopId).toBe("desktop-1");
    expect(store.getState().desktops.map((desktop) => desktop.id)).toEqual(["home", "work", "desktop-1"]);
    await store.createNextDesktop();
    expect(api.calls).toContain("createDesktop:Desktop 2");
    expect(store.getState().activeDesktopId).toBe("desktop-2");
  });

  it("renames a desktop and reorders its own, taking the shell's answer, and tells the user of a refusal", async () => {
    const store = await startedStore();
    await store.renameDesktop("work", "Research");
    expect(api.calls).toContain("renameDesktop:work:Research");
    expect(store.getState().desktops[1].name).toBe("Research");
    await store.reorderDesktops(["work", "home"]);
    expect(store.getState().desktops.map((desktop) => desktop.id)).toEqual(["work", "home"]);
    await store.reorderDesktops(["home"]);
    expect(notices()).toEqual([expect.stringContaining("Your desktops couldn't be reordered")]);
    expect(store.getState().desktops.map((desktop) => desktop.id)).toEqual(["work", "home"]);
    api.refusal = "that name is taken";
    await store.renameDesktop("home", "Work");
    expect(notices()).toContain("This desktop couldn't be renamed.");
    await store.deleteDesktop("home");
    expect(notices()).toContain("This desktop couldn't be deleted.");
  });

  it("opens and closes the overview, and a desktop switch closes it", async () => {
    const store = await startedStore();
    expect(store.isOverviewOpen()).toBe(false);
    store.toggleOverview();
    expect(store.isOverviewOpen()).toBe(true);
    store.toggleOverview();
    expect(store.isOverviewOpen()).toBe(false);
    store.openOverview();
    await store.switchDesktop("work");
    expect(store.isOverviewOpen()).toBe(false);
  });

  it("reads the thumbnails' layouts once per open and forgets them, and the delete confirmation, on any close", async () => {
    const store = await startedStore();
    api.writeLayout("work", CLIENT, { updated_at: null, placements: [placementRecord("win-9")] });
    const work = store.getState().desktops.filter((desktop) => desktop.id === "work");
    const reads = (): number => api.calls.filter((call) => call === "fetchPlacements:work").length;
    // Closed, the overview reads nothing.
    store.ensureOverviewLayouts(work);
    expect(reads()).toBe(0);
    store.openOverview();
    expect(store.overviewLayoutOf("home")).toBe(store.getState().layout);
    expect(store.overviewLayoutOf("work")).toBeNull();
    store.ensureOverviewLayouts(work);
    store.ensureOverviewLayouts(work);
    await settle();
    expect(reads()).toBe(1);
    expect(store.overviewLayoutOf("work")?.placements.map((placement) => placement.window_id)).toEqual(["win-9"]);
    store.setOverviewDeletingId("work");
    expect(store.getOverviewDeletingId()).toBe("work");
    // A switch closes the overview from inside the store, and forgets what it read and was confirming.
    await store.switchDesktop("work");
    await store.switchDesktop("home");
    expect(store.isOverviewOpen()).toBe(false);
    expect(store.getOverviewDeletingId()).toBeNull();
    const before = reads();
    store.openOverview();
    expect(store.overviewLayoutOf("work")).toBeNull();
    store.ensureOverviewLayouts(work);
    await settle();
    expect(reads()).toBe(before + 1);
  });

  it("reads the active desktop's layout as held and another desktop's from the shell", async () => {
    const store = await startedStore();
    api.writeLayout("work", CLIENT, { updated_at: null, placements: [placementRecord("win-9")] });
    expect(await store.readLayoutOf("home")).toBe(store.getState().layout);
    expect((await store.readLayoutOf("work")).placements.map((placement) => placement.window_id)).toEqual(["win-9"]);
  });

  it("adds a shortcut at the first free cell over the current grid, and not a second time", async () => {
    const store = await startedStore();
    await store.addShortcut("notes", "new", "focus");
    expect(api.calls).toContain("setOwnShortcut:notes:new:0,0");
    await store.addShortcut("docs", "new", "new");
    expect(api.calls).toContain("setOwnShortcut:docs:new:1,0");
    // Already among them: the shell would move it and reset its mode, so nothing is posted.
    await store.addShortcut("docs", "new", "focus");
    expect(api.calls.filter((call) => call.startsWith("setOwnShortcut"))).toHaveLength(2);
    expect(store.getState().shortcutsByPerson[OWNER_KEY].map((shortcut) => shortcut.mode)).toEqual(["focus", "new"]);
    await store.removeShortcut("notes", "new");
    expect(store.getState().shortcutsByPerson[OWNER_KEY].map((shortcut) => shortcut.target.app)).toEqual(["docs"]);
  });

  it("the launcher opens and closes", async () => {
    const store = await startedStore();
    store.openLauncher();
    expect(store.isLauncherOpen()).toBe(true);
    store.closeLauncher();
    expect(store.isLauncherOpen()).toBe(false);
  });

  it("reports a page's location and a lifecycle refusal", async () => {
    const store = await startedStore();
    await store.reportLocation("win-1", "/?doc=2", "Plan");
    expect(api.calls).toContain("reportWindowLocation:home:win-1:client-1:/?doc=2:Plan");
    api.refusal = "critical";
    await store.quitApp("docs");
    expect(api.calls).toContain("quitApp:docs");
    expect(notices()).toEqual(["Docs couldn't be quit."]);
  });
});

describe("each person's shortcuts (the per-person desktop icons plan)", () => {
  const ALICE = "user:user-alice-0001";
  const docs = shortcutRecord("docs", { column: 0, row: 0 });
  const notes = shortcutRecord("notes", { column: 3, row: 1 });

  /** The workspace owner's page, in a workspace where Alice has a desktop and shortcuts of her own and a visiting
   *  agent has a desktop and none. */
  async function ownersStore(): Promise<DesktopStore> {
    api.desktops = [
      ...api.desktops,
      desktopRecord("alice", { owner: ALICE }),
      desktopRecord("agent", { owner: "agent:visitor-1" }),
    ];
    api.shortcuts = { [OWNER_KEY]: [docs], [ALICE]: [notes] };
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    return startedStore();
  }

  /** Alice's page on her own desktop, in the owner's workspace. */
  async function alicesStore(): Promise<DesktopStore> {
    api.desktops = [...api.desktops, desktopRecord("alice", { owner: ALICE })];
    api.shortcuts = { [OWNER_KEY]: [docs], [ALICE]: [notes] };
    api.participant = ALICE;
    api.clients = [clientRecord(CLIENT, { active_desktop: "alice" })];
    setOwnIdentityForTesting({
      owner: false,
      user_id: "user-alice-0001",
      email: "alice@example.com",
      participant: ALICE,
    });
    const store = await startedStore();
    expect(store.getState().activeDesktopId).toBe("alice");
    expect(store.viewedDesktop()).toBeNull();
    return store;
  }

  it("draws a person's shortcuts on every desktop of theirs, an edit on one showing on the others", async () => {
    const store = await ownersStore();
    expect(cellsByApp(store)).toEqual({ docs: "0,0" });
    await store.switchDesktop("work");
    expect(cellsByApp(store)).toEqual({ docs: "0,0" });
    await store.addShortcut("notes", "new", "focus");
    await store.switchDesktop("home");
    expect(cellsByApp(store)).toEqual({ docs: "0,0", notes: "1,0" });
  });

  it("draws the shortcuts of a viewed desktop's owner, and follows their changes", async () => {
    const store = await ownersStore();
    await store.switchDesktop("alice");
    expect(store.viewedDesktop()?.id).toBe("alice");
    expect(cellsByApp(store)).toEqual({ notes: "3,1" });
    // Alice rearranges hers on her own screen: every screen hears of it.
    socket.deliver().onShortcutsUpdated({
      [OWNER_KEY]: [docs],
      [ALICE]: [shortcutRecord("notes", { column: 2, row: 2 }), shortcutRecord("docs", { column: 4, row: 0 })],
    });
    expect(cellsByApp(store)).toEqual({ notes: "2,2", docs: "4,0" });
    await store.stopViewing();
    expect(cellsByApp(store)).toEqual({ docs: "0,0" });
  });

  it("draws the workspace owner's shortcuts on a desktop whose owner has none on file", async () => {
    const store = await ownersStore();
    await store.switchDesktop("agent");
    expect(store.viewedDesktop()?.id).toBe("agent");
    expect(cellsByApp(store)).toEqual({ docs: "0,0" });
    // Once that person has a list of their own, an empty one included, it is theirs that shows.
    socket.deliver().onShortcutsUpdated({ ...api.shortcuts, "agent:visitor-1": [] });
    expect(cellsByApp(store)).toEqual({});
  });

  it("takes a pushed map as the map of record, whole", async () => {
    const store = await ownersStore();
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [docs], [ALICE]: [notes] });
    const pushed = { [OWNER_KEY]: [notes], "user:user-bob-0001": [docs] };
    socket.deliver().onShortcutsUpdated(pushed);
    expect(store.getState().shortcutsByPerson).toBe(pushed);
    expect(cellsByApp(store)).toEqual({ notes: "3,1" });
    // A person the push no longer carries has no list of their own, so their desktop shows the owner's.
    await store.switchDesktop("alice");
    expect(cellsByApp(store)).toEqual({ notes: "3,1" });
  });

  it("reads everybody's shortcuts again with the inventory when the page comes back into sight", async () => {
    const store = await ownersStore();
    api.shortcuts = { [OWNER_KEY]: [docs, notes], [ALICE]: [] };
    store.onVisibilityChange(true);
    await settle();
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [docs, notes], [ALICE]: [] });
  });

  it("refuses to add or change a shortcut while viewing somebody else's desktop", async () => {
    const store = await ownersStore();
    await store.switchDesktop("alice");
    const callsBefore = api.calls.length;
    await store.addShortcut("docs", "new", "focus");
    await store.setShortcut({ ...notes, mode: "new" });
    expect(api.calls.slice(callsBefore)).toEqual([]);
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [docs], [ALICE]: [notes] });
    expect(notices()).toEqual([STOP_VIEWING_FIRST_NOTICE]);

    // Back on one of their own, the same add goes through, to their own list.
    await store.stopViewing();
    await store.addShortcut("notes", "new", "focus");
    expect(api.calls).toContain("setOwnShortcut:notes:new:1,0");
    expect(store.getState().shortcutsByPerson[ALICE]).toEqual([notes]);
  });

  it("edits the viewer's own list, taking each answer under the person the shell names", async () => {
    const store = await alicesStore();
    expect(cellsByApp(store)).toEqual({ notes: "3,1" });

    await store.addShortcut("docs", "new", "new");
    expect(api.calls).toContain("setOwnShortcut:docs:new:0,0");
    // The list held is the one the shell answered, not the one drawn while it was asked.
    expect(store.getState().shortcutsByPerson[ALICE]).toBe(api.shortcuts[ALICE]);
    expect(cellsByApp(store)).toEqual({ notes: "3,1", docs: "0,0" });

    await store.setShortcut({ ...notes, mode: "new" });
    expect(store.getState().shortcutsByPerson[ALICE]).toBe(api.shortcuts[ALICE]);
    expect(store.getState().shortcutsByPerson[ALICE].map((shortcut) => shortcut.mode)).toEqual(["new", "new"]);

    store.beginShortcutDrag("docs", "new", { x: 30, y: 40 });
    store.endShortcutDrag({ x: 230, y: 260 }, { x: 200, y: 220 });
    await settle();
    expect(api.calls).toContain("moveOwnShortcut:docs:new:2,2");
    expect(store.getState().shortcutsByPerson[ALICE]).toBe(api.shortcuts[ALICE]);

    await store.removeShortcut("notes", "new");
    expect(api.calls).toContain("removeOwnShortcut:notes:new");
    expect(store.getState().shortcutsByPerson[ALICE]).toBe(api.shortcuts[ALICE]);
    expect(cellsByApp(store)).toEqual({ docs: "2,2" });
    // Nobody else's list was touched.
    expect(store.getState().shortcutsByPerson[OWNER_KEY]).toEqual([docs]);
  });

  it("files an answer under the person the shell edited even when the page drew the edit under another", async () => {
    // Before the first heartbeat the page takes the owner's desktops for its viewer's, whoever the shell knows them as.
    api.shortcuts = { [OWNER_KEY]: [docs], [ALICE]: [notes] };
    api.participant = ALICE;
    const store = await startedStore();
    await store.addShortcut("notes", "new", "focus");
    const added = {
      ...shortcutRecord("notes", { column: 1, row: 0 }),
      app_display_name: "Notes",
      launch_label: "New notes",
    };
    expect(store.getState().shortcutsByPerson[ALICE]).toEqual([added]);
    // The broadcast every edit is followed by is the map of record, and takes the drawn edit back off the owner's.
    socket.deliver().onShortcutsUpdated(api.shortcuts);
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [docs], [ALICE]: [added] });
  });

  it("puts the person's own list back when the shell refuses an edit, and nobody else's", async () => {
    const store = await alicesStore();
    api.refusal = "down";

    const adding = store.addShortcut("docs", "new", "focus");
    expect(cellsByApp(store)).toEqual({ notes: "3,1", docs: "0,0" });
    await adding;
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [docs], [ALICE]: [notes] });

    const removing = store.removeShortcut("notes", "new");
    expect(cellsByApp(store)).toEqual({});
    await removing;
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [docs], [ALICE]: [notes] });

    store.beginShortcutDrag("notes", "new", { x: 330, y: 140 });
    store.endShortcutDrag({ x: 30, y: 40 }, { x: -300, y: -100 });
    expect(cellsByApp(store)).toEqual({ notes: "0,0" });
    await settle();
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [docs], [ALICE]: [notes] });

    await store.setShortcut({ ...notes, mode: "new" });
    expect(store.getState().shortcutsByPerson[ALICE]).toEqual([notes]);
    expect(notices()).toEqual([
      "Couldn't add this shortcut, so it's been taken off again.",
      "Couldn't remove this shortcut, so it's back.",
      "Couldn't move this shortcut, so it's back where it was.",
      "Couldn't change this shortcut.",
    ]);
    expect(api.shortcuts).toEqual({ [OWNER_KEY]: [docs], [ALICE]: [notes] });
  });

  it("leaves a refused removal off when the shell has spoken of the shortcuts since", async () => {
    const store = await alicesStore();
    api.refusal = "the answer was lost";
    const removing = store.removeShortcut("notes", "new");
    socket.deliver().onShortcutsUpdated({ [OWNER_KEY]: [docs], [ALICE]: [] });
    await removing;
    expect(store.getState().shortcutsByPerson[ALICE]).toEqual([]);
  });
});

describe("embedder messages", () => {
  /** An app registered for ``minds:focus-chat``, as its manifest's ``[[message_handlers]]`` declares. */
  const HANDLING_APP = appRecord("buddy", {
    message_handlers: [{ type: "minds:focus-chat", path: "/api/focus-chat", show: null }],
  });

  it("relays a chrome message an app registered for once, with this client and the message's own fields", async () => {
    const store = await startedStore();
    socket.deliver().onAppsUpdated([appRecord("docs"), HANDLING_APP]);

    expect(await store.relayEmbedderMessage({ type: "minds:focus-chat", chatId: "agent-7" }, null)).toBe(true);

    expect(api.relayedMessages).toEqual([
      { type: "minds:focus-chat", clientId: CLIENT, payload: { chatId: "agent-7" }, sender: "embedder" },
    ]);
  });

  it("relays no chrome message from a solo shell, whose client is the main window's", async () => {
    api.apps = [appRecord("docs"), appRecord("notes"), HANDLING_APP];
    const store = makeStore(() => undefined, { soloWindowId: "win-1" });
    await store.start(NO_LINK);

    expect(await store.relayEmbedderMessage({ type: "minds:focus-chat", chatId: "agent-7" }, null)).toBe(false);

    expect(api.relayedMessages).toEqual([]);
  });

  it("relays an app's message from a solo shell too, with the app as its sender", async () => {
    api.apps = [appRecord("docs"), appRecord("notes"), HANDLING_APP];
    const store = makeStore(() => undefined, { soloWindowId: "win-1" });
    await store.start(NO_LINK);

    expect(await store.relayEmbedderMessage({ type: "open:file", path: "/home/user/plan.md" }, "chat")).toBe(true);

    expect(api.relayedMessages).toEqual([
      { type: "open:file", clientId: CLIENT, payload: { path: "/home/user/plan.md" }, sender: "chat" },
    ]);
  });

  it("saves a raise still waiting before it relays, so what the message raises is raised over it", async () => {
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1"), placementRecord("win-2")],
    });
    const store = await startedStore();
    // The press on a lower window's page raises it, and the page's message follows within the save's debounce.
    store.raiseWindow("win-1");
    expect(isLayoutDirty(store.getState())).toBe(true);

    expect(await store.relayEmbedderMessage({ type: "open:file", path: "/home/user/plan.md" }, "docs")).toBe(true);

    const saveAt = api.calls.findIndex((call) => call.startsWith("savePlacements:home:"));
    const relayAt = api.calls.indexOf(`relayEmbedderMessage:open:file:${CLIENT}:docs`);
    expect(saveAt).toBeGreaterThanOrEqual(0);
    expect(relayAt).toBeGreaterThan(saveAt);
    expect(api.layoutOf("home", CLIENT).placements.map((placement) => placement.window_id)).toEqual([
      "win-2",
      "win-1",
    ]);
  });

  it("tells the user to reopen the main window when what an app's message showed waits on the desktop", async () => {
    api.apps = [appRecord("docs"), appRecord("notes"), HANDLING_APP];
    const store = makeStore(() => undefined, { soloWindowId: "win-1" });
    await store.start(NO_LINK);
    api.relayDeliveries = [{ app: "files", window_id: "win-1", has_no_desktop_window: false }];
    expect(await store.relayEmbedderMessage({ type: "open:file", path: "/home/user/a.md" }, "chat")).toBe(true);
    expect(notices()).toEqual([]);

    api.relayDeliveries = [{ app: "files", window_id: "win-1", has_no_desktop_window: true }];
    expect(await store.relayEmbedderMessage({ type: "open:file", path: "/home/user/b.md" }, "chat")).toBe(true);

    expect(notices()).toEqual([SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE]);
  });

  it("keeps where the chrome last said each of its controls is, redrawing only when that changes", () => {
    let redraws = 0;
    const store = makeStore(() => void (redraws += 1));
    const before = redraws;
    const box = { left: 1180, top: -36, width: 72, height: 28 };

    expect(store.getChromeAnchorBox("share")).toBeUndefined();
    store.noteChromeAnchorBox("share", box);
    expect(store.getChromeAnchorBox("share")).toEqual(box);
    expect(redraws).toBe(before + 1);
    // The same box again, as the tour's every follow tick brings it, draws nothing new; a moved one does.
    store.noteChromeAnchorBox("share", { ...box });
    expect(redraws).toBe(before + 1);
    store.noteChromeAnchorBox("share", { ...box, left: 1100 });
    expect(redraws).toBe(before + 2);
    // A control the chrome does not show is kept as none, apart from one it has not said anything of.
    store.noteChromeAnchorBox("help", null);
    expect(store.getChromeAnchorBox("help")).toBeNull();
    expect(store.getChromeAnchorBox("settings")).toBeUndefined();
    expect(redraws).toBe(before + 3);
  });

  it("relays no chrome message of a type no app registered for", async () => {
    const store = await startedStore();
    socket.deliver().onAppsUpdated([appRecord("docs"), HANDLING_APP]);

    expect(await store.relayEmbedderMessage({ type: "minds:close-active-tab" }, null)).toBe(false);

    expect(api.relayedMessages).toEqual([]);
  });

  it("says what a message that did not reach every app was for, once for a refusal that says the same", async () => {
    const store = await startedStore();
    socket
      .deliver()
      .onAppsUpdated([
        HANDLING_APP,
        appRecord("browser", { display_name: "Web Browser" }),
        appRecord("slack", { display_name: "Slack" }),
      ]);
    api.refusal = "Nothing in this workspace handles 'open:url'";
    expect(await store.relayEmbedderMessage({ type: "open:url", url: "http://localhost:3000/" }, "chat")).toBe(false);
    expect(await store.relayEmbedderMessage({ type: "open:url", url: "http://localhost:3001/" }, "chat")).toBe(false);
    api.refusal = "buddy did not take it: could not be reached";
    expect(await store.relayEmbedderMessage({ type: "minds:focus-chat", chatId: "agent-7" }, null)).toBe(false);
    api.refusal = "files did not take it: answered 500";
    expect(await store.relayEmbedderMessage({ type: "open:file", path: "/home/user/plan.md" }, "chat")).toBe(false);
    // The same refusal again replaces its note rather than stacking a second.
    expect(await store.relayEmbedderMessage({ type: "open:file", path: "/home/user/plan.md" }, "chat")).toBe(false);
    // The app that did not take a link is named as people know it, from the relay's answer.
    const detail = "browser did not take it: answered 500";
    api.refusal = new HttpError(
      readFailure({
        status: 502,
        body: { detail, deliveries: [{ app: "browser", status: 500, detail: "answered 500" }] },
        rawText: null,
        requestKind: "change",
      }),
    );
    expect(await store.relayEmbedderMessage({ type: "open:web", url: "https://example.com/" }, "chat")).toBe(false);
    // A link of any scheme is relayed as open:<scheme>, and is told as a link too.
    const slackDetail = "slack did not take it: answered 500";
    api.refusal = new HttpError(
      readFailure({
        status: 502,
        body: { detail: slackDetail, deliveries: [{ app: "slack", status: 500, detail: "answered 500" }] },
        rawText: null,
        requestKind: "change",
      }),
    );
    expect(await store.relayEmbedderMessage({ type: "open:slack", url: "slack://open" }, "chat")).toBe(false);

    expect(store.toasts.current().map((toast) => [toast.message, toast.details, toast.isLasting])).toEqual([
      ["Couldn't open this link.", "HTTP 400\nNothing in this workspace handles 'open:url'", false],
      ["Couldn't show that chat.", "HTTP 400\nbuddy did not take it: could not be reached", false],
      ["Couldn't open that file.", "HTTP 400\nfiles did not take it: answered 500", false],
      ["Web Browser couldn't open this link. Try again.", `HTTP 502\n${detail}`, true],
      ["Slack couldn't open this link. Try again.", `HTTP 502\n${slackDetail}`, true],
    ]);
  });
});

describe("a page the shell asks for by a message's type", () => {
  const SHOW_TYPE = "onboarding:show-checklist";
  /** An app that shows a page for the message, as its manifest's ``[[message_handlers]]`` declares. */
  const SHOWING_APP = appRecord("notes", { message_handlers: [{ type: SHOW_TYPE, path: null, show: "/" }] });

  /** A started store over the two-window home desktop, with ``notes`` registered for the message. */
  async function storeWithShowingApp(): Promise<DesktopStore> {
    api.apps = [appRecord("docs"), SHOWING_APP];
    return startedStore();
  }

  it("relays the message as the shell's own and leaves the window it shows where the shell puts it", async () => {
    const store = await storeWithShowingApp();
    api.relayDeliveries = [{ app: "notes", window_id: "win-2", has_no_desktop_window: false }];
    const layoutBefore = store.getState().layout;

    await store.showRegisteredPage(SHOW_TYPE);

    expect(api.relayedMessages).toEqual([
      { type: SHOW_TYPE, clientId: CLIENT, payload: {}, sender: "system_interface" },
    ]);
    expect(store.getState().layout).toEqual(layoutBefore);
    expect(notices()).toEqual([]);
  });

  it("has the page layer leave the keyboard where it is from before the relay is sent until it settles with the windows shown", async () => {
    // Docs takes the message at a route of its own, and so shows no window for it.
    api.apps = [
      appRecord("docs", { message_handlers: [{ type: SHOW_TYPE, path: "/hook", show: null }] }),
      SHOWING_APP,
    ];
    const store = await startedStore();
    api.relayDeliveries = [
      { app: "notes", window_id: "win-2", has_no_desktop_window: false },
      { app: "docs", window_id: null, has_no_desktop_window: false },
    ];
    const relayedWhenAsked: number[] = [];
    const showingApps: ReadonlySet<string>[] = [];
    const shows: Promise<readonly string[]>[] = [];
    store.setPageDriver({
      reload: () => undefined,
      reloadApp: () => undefined,
      resendTheme: () => undefined,
      broadcastKeybindingsChanged: () => undefined,
      requestClose: () => undefined,
      ownsCloseChord: () => false,
      greetAll: () => undefined,
      leaveKeyboardWhileShowing: (apps, shown) => {
        relayedWhenAsked.push(api.relayedMessages.length);
        showingApps.push(apps);
        shows.push(shown);
      },
    });

    await store.showRegisteredPage(SHOW_TYPE);

    expect(relayedWhenAsked).toEqual([0]);
    expect(showingApps).toEqual([new Set(["notes"])]);
    expect(await shows[0]).toEqual(["win-2"]);
    // A message a page or the chrome sent is somebody asking: it takes the keyboard as any raise does.
    await store.relayEmbedderMessage({ type: SHOW_TYPE }, "docs");
    expect(shows).toHaveLength(1);
  });

  it("has the shell start a stopped app before the page shows, which a message a page or the chrome sent never does", async () => {
    const store = await storeWithShowingApp();

    await store.relayEmbedderMessage({ type: SHOW_TYPE }, "docs");
    await store.relayEmbedderMessage({ type: SHOW_TYPE }, null);
    expect(api.relayedMessages).toHaveLength(2);
    expect(api.relayedTypesStartingAppFirst).toEqual([]);

    await store.showRegisteredPage(SHOW_TYPE);
    expect(api.relayedTypesStartingAppFirst).toEqual([SHOW_TYPE]);
  });

  it("does nothing when no app registered the type, and from a solo shell", async () => {
    const store = await startedStore();
    await store.showRegisteredPage(SHOW_TYPE);
    expect(api.relayedMessages).toEqual([]);
    expect(notices()).toEqual([]);

    api.apps = [appRecord("docs"), SHOWING_APP];
    const solo = makeStore(() => undefined, { soloWindowId: "win-1" });
    await solo.start(NO_LINK);
    await solo.showRegisteredPage(SHOW_TYPE);
    expect(api.relayedMessages).toEqual([]);
  });

  it("logs a relay that fails and tells the user nothing: nobody asked for the page by hand", async () => {
    const store = await storeWithShowingApp();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    api.refusal = "notes did not take it: could not be reached";

    await store.showRegisteredPage(SHOW_TYPE);

    expect(notices()).toEqual([]);
    expect(warn).toHaveBeenCalledWith(`[si] could not show the page registered for ${SHOW_TYPE}`, expect.any(Error));
    warn.mockRestore();
  });
});

describe("a window whose app declares where its windows first show", () => {
  const CORNER_PANEL: WindowSettings = {
    ...STANDARD_WINDOW_SETTINGS,
    opens_at: "bottom_left",
    open_width: 260,
    open_height: 220,
  };
  /** The backdrop every store here is measured at (``makeStore``). */
  const BACKDROP = { width: 1000, height: 800 };

  beforeEach(() => {
    api.apps = [appRecord("docs"), appRecord("notes"), appRecord("checklist", { window: CORNER_PANEL })];
  });

  /** Another client opened the checklist on the home desktop: the desktop gains the window, and this client's layout
   *  file does not move. */
  function deliverChecklistOpenedElsewhere(): void {
    const [home, ...rest] = api.desktops;
    api.desktops = [{ ...home, windows: [...home.windows, windowRecord("win-3", "checklist", "/")] }, ...rest];
    socket.deliver().onDesktopsUpdated(api.desktops);
  }

  it("opens there at once, where the shell places it", async () => {
    const store = await startedStore();
    // The layout read after the open is held, so what the window draws at once is seen before it lands.
    const answerLayout = api.holdLayoutReads();
    const windowId = await store.openWindowAt("checklist", "/", "new");
    const atOnce = last(activePlacements(store.getState()));
    answerLayout();
    await settle();

    const expected = { window_id: windowId, frame: openFrame(CORNER_PANEL, BACKDROP, 1), is_minimized: false };
    expect(atOnce).toMatchObject(expected);
    expect(last(activePlacements(store.getState()))).toMatchObject(expected);
    expect(last(api.layoutOf("home", CLIENT).placements)).toMatchObject(expected);
  });

  it("stays in its corner at its page's height when it is a compact panel fitted to its page, its open frame saved", async () => {
    const fittedPanel: WindowSettings = {
      ...CORNER_PANEL,
      title_bar: "compact",
      can_maximize: false,
      fits_content_height: true,
    };
    api.apps = [appRecord("docs"), appRecord("notes"), appRecord("checklist", { window: fittedPanel })];
    const store = await startedStore();
    const windowId = await store.openWindowAt("checklist", "/", "new");
    if (windowId === null) throw new Error("the shell did not open the checklist");
    await settle();
    const corner = openFrame(fittedPanel, BACKDROP, 1);
    const cornerBottom = BACKDROP.height - OPEN_CORNER_INSET_PX;

    store.noteWindowChromeHeight(windowId, 30);
    store.noteContentHeight(windowId, 250, 240);

    const drawn = store.windowRect(windowId);
    expect(drawn.x).toBeCloseTo(OPEN_CORNER_INSET_PX);
    expect(drawn.width).toBeCloseTo(CORNER_PANEL.open_width ?? 0);
    expect(drawn.height).toBeCloseTo(250 + 30);
    expect(drawn.y + drawn.height).toBeCloseTo(cornerBottom);
    expect(placementOf(store.getState().layout, windowId).frame).toEqual(corner);
    expect(last(api.layoutOf("home", CLIENT).placements)).toMatchObject({ window_id: windowId, frame: corner });
  });

  it("reads there while this client has never placed it, restores there, and is saved there", async () => {
    const store = await startedStore();
    deliverChecklistOpenedElsewhere();

    const corner = openFrame(CORNER_PANEL, BACKDROP, 1);
    expect(placementOf(store.getState().layout, "win-3")).toEqual({
      window_id: "win-3",
      frame: corner,
      state: "NORMAL",
      is_minimized: true,
      is_detached: false,
    });
    expect(isLayoutDirty(store.getState())).toBe(false);

    store.restoreWindow("win-3");
    await store.flushPendingSave();
    expect(last(api.layoutOf("home", CLIENT).placements)).toMatchObject({
      window_id: "win-3",
      frame: corner,
      is_minimized: false,
    });
  });

  it("is no longer counted once closed elsewhere, so the next open cascades where the shell puts it", async () => {
    const store = await startedStore();
    deliverChecklistOpenedElsewhere();
    // Closed by another client before this one saved: its layout file never held the window, so only the desktop
    // moves.
    const [home, ...rest] = api.desktops;
    api.desktops = [{ ...home, windows: home.windows.filter((window) => window.id !== "win-3") }, ...rest];
    socket.deliver().onDesktopsUpdated(api.desktops);

    const answerLayout = api.holdLayoutReads();
    const windowId = await store.openWindowAt("docs", "/new", "new");
    const atOnce = last(activePlacements(store.getState()));
    answerLayout();
    await settle();

    const expected = { window_id: windowId, frame: cascadeFrame(1) };
    expect(atOnce).toMatchObject(expected);
    expect(last(activePlacements(store.getState()))).toMatchObject(expected);
  });

  it("waits for the backdrop to be measured, since a size in pixels means nothing without it", async () => {
    const store = makeUnmeasuredStore();
    await store.start(NO_LINK);
    deliverChecklistOpenedElsewhere();
    expect(store.getState().layout.placements.map((placement) => placement.window_id)).toEqual(["win-1"]);

    store.setBackdropSize({ width: 1200, height: 700 });
    expect(placementOf(store.getState().layout, "win-3").frame).toEqual(
      openFrame(CORNER_PANEL, { width: 1200, height: 700 }, 1),
    );
  });

  it("is left to the phone, which places nothing", async () => {
    const store = await startedStore();
    store.setThemeMetrics(METRICS, { isPhone: true, isTouch: true });
    deliverChecklistOpenedElsewhere();
    expect(store.getState().layout.placements.map((placement) => placement.window_id)).toEqual(["win-1"]);
  });

  it("is left to the desktop by a pulled-out window's shell, whose measured host is no desktop's backdrop", async () => {
    const solo = makeStore(() => undefined, { soloWindowId: "win-1" });
    await solo.start(NO_LINK);
    deliverChecklistOpenedElsewhere();
    expect(solo.getState().layout.placements.map((placement) => placement.window_id)).toEqual(["win-1"]);
  });
});

describe("a window whose app fits it to its page's height", () => {
  const COMPACT_FITTED_WINDOW: WindowSettings = {
    ...STANDARD_WINDOW_SETTINGS,
    title_bar: "compact",
    can_maximize: false,
    fits_content_height: true,
  };
  /** The backdrop every store here is measured at (``makeStore``). */
  const BACKDROP = { width: 1000, height: 800 };
  const FITTED_WINDOW = { ...STANDARD_WINDOW_SETTINGS, fits_content_height: true };
  /** How much taller than its content area the page layer measures win-2's chrome as drawn. */
  const CHROME = 30;
  const CONTENT_WIDTH = 280;
  /** Where win-2 stands unless a test places it elsewhere. */
  const FRAME = { x: 0.1, y: 0.5, width: 0.3, height: 0.4 };

  function writeHomeLayout(frame: Frame): void {
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-2", { frame }), placementRecord("win-1")],
    });
  }

  /** A started store over the home desktop: docs in win-1 with ``docsWindow``'s settings, and notes in win-2 at
   *  ``frame`` with ``notesWindow``'s. */
  async function storeWithWindows(
    frame: Frame = FRAME,
    notesWindow: WindowSettings = FITTED_WINDOW,
    docsWindow: WindowSettings = STANDARD_WINDOW_SETTINGS,
    redraw: () => void = () => undefined,
  ): Promise<DesktopStore> {
    api.apps = [appRecord("docs", { window: docsWindow }), appRecord("notes", { window: notesWindow })];
    writeHomeLayout(frame);
    return startedStore(redraw);
  }

  async function storeWithFittedWindow(frame?: Frame, notesWindow?: WindowSettings): Promise<DesktopStore> {
    const store = await storeWithWindows(frame, notesWindow);
    store.noteWindowChromeHeight("win-2", CHROME);
    return store;
  }

  async function storeFittedTo(
    contentHeight: number,
    frame?: Frame,
    notesWindow?: WindowSettings,
  ): Promise<DesktopStore> {
    const store = await storeWithFittedWindow(frame, notesWindow);
    store.noteContentHeight("win-2", contentHeight, CONTENT_WIDTH);
    return store;
  }

  function drawnRect(store: DesktopStore): PixelRect {
    return store.windowRect("win-2");
  }

  function drawnBottom(store: DesktopStore): number {
    const rect = drawnRect(store);
    return rect.y + rect.height;
  }

  it("is drawn as tall as its page's content and its chrome, its bottom edge and its width kept", async () => {
    const store = await storeWithFittedWindow();
    const before = drawnRect(store);

    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);

    const after = drawnRect(store);
    expect(after.height).toBeCloseTo(250 + CHROME);
    expect(after.y + after.height).toBeCloseTo(before.y + before.height);
    expect([after.x, after.width]).toEqual([before.x, before.width]);
  });

  it("is drawn so without being saved: its frame stays as it was, and a save waiting meanwhile lands on time", async () => {
    const store = await storeWithFittedWindow();
    const moved = { x: 0.5, y: 0.1, width: 0.4, height: 0.4 };
    store.setWindowFrame("win-1", moved);

    for (const height of [200, 260, 230]) {
      store.noteContentHeight("win-2", height, CONTENT_WIDTH);
      await vi.advanceTimersByTimeAsync(100);
    }
    await settle();

    expect(api.calls.filter((call) => call.startsWith("savePlacements"))).toHaveLength(1);
    const saved = api.layoutOf("home", CLIENT).placements;
    expect(saved.find((entry) => entry.window_id === "win-1")?.frame).toEqual(moved);
    expect(saved.find((entry) => entry.window_id === "win-2")?.frame).toEqual(FRAME);
    expect(drawnRect(store).height).toBeCloseTo(230 + CHROME);
  });

  it("redraws nothing when its page says the size it said, or its chrome measures as it did after a redraw", async () => {
    let redraws = 0;
    const store = await storeWithWindows(FRAME, FITTED_WINDOW, STANDARD_WINDOW_SETTINGS, () => void (redraws += 1));
    store.noteWindowChromeHeight("win-2", CHROME);
    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);
    redraws = 0;

    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);
    store.noteWindowChromeHeight("win-2", CHROME);
    expect(redraws).toBe(0);

    store.noteWindowChromeHeight("win-2", CHROME + 2);
    store.noteContentHeight("win-2", 260, CONTENT_WIDTH);
    expect(redraws).toBe(2);
  });

  it("is drawn at its frame's height until the page layer has measured its chrome", async () => {
    const store = await storeWithWindows();
    const before = drawnRect(store);
    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);
    expect(drawnRect(store)).toEqual(before);

    store.noteWindowChromeHeight("win-2", 40);

    expect(drawnRect(store).height).toBeCloseTo(250 + 40);
  });

  it("is never drawn below the minimum window height, nor above the backdrop's top", async () => {
    const store = await storeWithFittedWindow({ x: 0.1, y: 0.1, width: 0.3, height: 0.4 });

    store.noteContentHeight("win-2", 10, CONTENT_WIDTH);
    expect(drawnRect(store).height).toBeCloseTo(METRICS.windowMinHeight);

    store.noteContentHeight("win-2", 5000, CONTENT_WIDTH);
    expect(drawnRect(store)).toMatchObject({ y: 0, height: BACKDROP.height });
  });

  it("goes down to the compact minimum height under the compact title bar", async () => {
    const store = await storeFittedTo(10, { x: 0.1, y: 0.1, width: 0.3, height: 0.4 }, COMPACT_FITTED_WINDOW);
    expect(drawnRect(store).height).toBeCloseTo(METRICS.compactWindowMinHeight);
  });

  it("leaves a window whose app does not ask for it, the compact one too, as it is", async () => {
    const store = await storeWithWindows(FRAME, FITTED_WINDOW, {
      ...COMPACT_FITTED_WINDOW,
      fits_content_height: false,
    });
    const before = store.windowRect("win-1");

    store.noteWindowChromeHeight("win-1", CHROME);
    store.noteContentHeight("win-1", 150, CONTENT_WIDTH);

    expect(store.windowRect("win-1")).toEqual(before);
  });

  it.each(["MAXIMIZED", "SNAPPED_LEFT"] as const)(
    "is drawn as tall as the backdrop when %s, whatever its page's height",
    async (state) => {
      const store = await storeFittedTo(250);
      store.setWindowState("win-2", state);
      expect(drawnRect(store).height).toBeCloseTo(BACKDROP.height);
    },
  );

  it("keeps the height a resize that un-snaps it starts from, its width alone changed, until its content changes", async () => {
    const store = await storeFittedTo(250);
    store.setWindowState("win-2", "SNAPPED_LEFT");
    const snapped = drawnRect(store);

    store.beginWindowResize("win-2", "e");
    store.endWindowResize({ x: 100, y: 0 });

    expect(drawnRect(store)).toEqual({ ...snapped, width: snapped.width + 100 });
    store.noteContentHeight("win-2", 300, CONTENT_WIDTH);
    expect(drawnRect(store)).toMatchObject({ y: BACKDROP.height - (300 + CHROME), height: 300 + CHROME });
  });

  it.each<[string, (store: DesktopStore) => Promise<void>, (store: DesktopStore) => Promise<void>]>([
    ["minimized", async (store) => store.minimizeWindow("win-2"), async (store) => store.restoreWindow("win-2")],
    ["maximized", async (store) => store.toggleMaximized("win-2"), async (store) => store.toggleMaximized("win-2")],
    [
      "pulled out",
      async (store) => {
        store.setCanPopOut(true);
        await store.detachWindow("win-2");
      },
      (store) => store.reattachWindow("win-2", null),
    ],
    ["on a desktop not shown", (store) => store.switchDesktop("work"), (store) => store.switchDesktop("home")],
  ])("is drawn at the height its page said while it was %s, once it is back", async (_, away, back) => {
    const store = await storeWithFittedWindow();
    const bottom = drawnBottom(store);
    await away(store);
    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);

    await back(store);

    expect(drawnRect(store).height).toBeCloseTo(250 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(bottom);
  });

  it("is drawn at its page's height when brought back from its own window at a frame of another height", async () => {
    const store = await storeFittedTo(250);
    store.setCanPopOut(true);
    await store.detachWindow("win-2");

    // The chrome's own window was made taller while out, and dropped back onto the desktop at that size.
    await store.reattachWindow("win-2", { x: 0.1, y: 0.2, width: 0.3, height: 0.6 });

    expect(drawnRect(store).height).toBeCloseTo(250 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(0.8 * BACKDROP.height);
  });

  it("keeps its height in pixels when the backdrop changes size, its bottom edge where the frame has it", async () => {
    const store = await storeFittedTo(370);

    store.setBackdropSize({ width: 1000, height: 600 });
    expect(drawnRect(store).height).toBeCloseTo(370 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(0.9 * 600);

    store.setBackdropSize({ width: 1000, height: 1000 });
    expect(drawnRect(store).height).toBeCloseTo(370 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(0.9 * 1000);
  });

  it("follows its chrome's height when a theme draws the chrome at another height, its bottom edge kept", async () => {
    const store = await storeFittedTo(250);
    const bottom = drawnBottom(store);

    store.noteWindowChromeHeight("win-2", 20);

    expect(drawnRect(store).height).toBeCloseTo(250 + 20);
    expect(drawnBottom(store)).toBeCloseTo(bottom);
  });

  it("is drawn where a move of it has it until the move ends, then at the height its page said meanwhile", async () => {
    const store = await storeFittedTo(250);
    const start = drawnRect(store);
    store.beginWindowMove("win-2", { x: 200, y: 500 });
    store.updateWindowMove({ x: 240, y: 480 });
    store.noteContentHeight("win-2", 300, CONTENT_WIDTH);
    expect(drawnRect(store)).toEqual({ ...start, x: start.x + 40, y: start.y - 20 });

    store.endWindowMove({ x: 240, y: 480 });

    expect(drawnRect(store).height).toBeCloseTo(300 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(start.y - 20 + start.height);
  });

  /** The shell writes win-2 at ``frame`` into this client's layout and announces it, as an agent's op or another
   *  window of this client saving does; the store reads the layout anew. */
  async function layoutFromShell(frame: Frame): Promise<void> {
    writeHomeLayout(frame);
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-shell" });
    await settle();
  }

  it("is drawn at its page's height over a frame a layout read from the shell gives it, that frame's bottom kept", async () => {
    const store = await storeFittedTo(250);

    await layoutFromShell({ x: 0.1, y: 0.3, width: 0.3, height: 0.5 });

    expect(drawnRect(store).height).toBeCloseTo(250 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(0.8 * BACKDROP.height);
  });

  async function storeWithHeightSetByHand(
    delta: { x: number; y: number },
    notesWindow?: WindowSettings,
  ): Promise<DesktopStore> {
    const store = await storeFittedTo(250, { x: 0.1, y: 0.4, width: 0.5, height: 0.4 }, notesWindow);
    store.beginWindowResize("win-2", "se");
    store.endWindowResize(delta);
    return store;
  }

  it.each<[string, number]>([
    ["taller", 120],
    ["shorter", -100],
  ])("keeps the height a person resizes it to, %s than its page's content, and the width", async (_, dy) => {
    const store = await storeWithHeightSetByHand({ x: -60, y: dy }, COMPACT_FITTED_WINDOW);

    const after = drawnRect(store);
    expect(after.width).toBeCloseTo(0.5 * BACKDROP.width - 60);
    expect(after.height).toBeCloseTo(250 + CHROME + dy);
  });

  it("keeps a height a person set when the window is moved, the backdrop changes size, its chrome changes, or its width alone is resized", async () => {
    const store = await storeWithHeightSetByHand({ x: 0, y: 120 });
    const frameHeight = placementOf(store.getState().layout, "win-2").frame.height;

    store.beginWindowMove("win-2", { x: 200, y: 400 });
    store.endWindowMove({ x: 240, y: 380 });
    store.setBackdropSize({ width: 1000, height: 600 });
    store.noteWindowChromeHeight("win-2", 20);
    store.beginWindowResize("win-2", "e");
    store.endWindowResize({ x: -80, y: 0 });

    expect(placementOf(store.getState().layout, "win-2").frame.height).toBeCloseTo(frameHeight);
    expect(drawnRect(store).height).toBeCloseTo(frameHeight * 600);
  });

  it.each<[string, () => Promise<DesktopStore>, number]>([
    ["its page's height", () => storeFittedTo(250), 250 + CHROME],
    ["a height a person set", () => storeWithHeightSetByHand({ x: 0, y: 120 }), 250 + CHROME + 120],
  ])(
    "is carried at %s when a drag un-snaps it, and lands where the drag drops it",
    async (_, storeDrawnAt, height) => {
      const store = await storeDrawnAt();
      store.setWindowState("win-2", "MAXIMIZED");
      store.beginWindowMove("win-2", { x: 500, y: 18 });
      store.updateWindowMove({ x: 500, y: 300 });
      const carried = drawnRect(store);
      expect(carried.height).toBeCloseTo(height);

      store.endWindowMove({ x: 500, y: 300 });

      const dropped = drawnRect(store);
      for (const side of ["x", "y", "width", "height"] as const) expect(dropped[side]).toBeCloseTo(carried[side]);
    },
  );

  it("is drawn as a frame a layout read from the shell gives it once a person has set its height", async () => {
    const store = await storeWithHeightSetByHand({ x: 0, y: 120 });
    await store.flushPendingSave();

    await layoutFromShell({ x: 0.1, y: 0.3, width: 0.3, height: 0.5 });

    expect(drawnRect(store)).toMatchObject({ y: 0.3 * BACKDROP.height, height: 0.5 * BACKDROP.height });
  });

  it("keeps a height a person set while its page says the same height, or a new one as its content rewraps", async () => {
    const store = await storeWithHeightSetByHand({ x: -60, y: 120 });
    const setByHand = drawnRect(store);

    // The page greeted again, then its content rewrapped at the narrower width the resize gave it: the
    // measurement can land after the resize has ended.
    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);
    store.noteContentHeight("win-2", 290, CONTENT_WIDTH - 60);

    expect(drawnRect(store)).toEqual(setByHand);
  });

  it("is drawn at its page's height again once the content changes: a new height at the width the page last measured", async () => {
    const store = await storeWithHeightSetByHand({ x: 0, y: 120 });
    const bottom = drawnBottom(store);

    store.noteContentHeight("win-2", 300, CONTENT_WIDTH);

    expect(drawnRect(store).height).toBeCloseTo(300 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(bottom);
  });

  it("keeps a height a person set before its page said one, until the content changes", async () => {
    const store = await storeWithFittedWindow({ x: 0.1, y: 0.4, width: 0.5, height: 0.4 });
    store.beginWindowResize("win-2", "s");
    store.endWindowResize({ x: 0, y: 80 });
    const setByHand = drawnRect(store);

    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);
    expect(drawnRect(store)).toEqual(setByHand);

    store.noteContentHeight("win-2", 300, CONTENT_WIDTH);
    expect(drawnRect(store).height).toBeCloseTo(300 + CHROME);
  });

  it("takes the height its page said while its width alone was being resized, as the resize ends", async () => {
    const store = await storeFittedTo(250, { x: 0.1, y: 0.5, width: 0.5, height: 0.4 });

    store.beginWindowResize("win-2", "e");
    store.updateWindowResize({ x: -120, y: 0 });
    // Narrower, its labels wrap: the page says the taller height once, mid-gesture.
    store.noteContentHeight("win-2", 290, CONTENT_WIDTH - 120);
    store.endWindowResize({ x: -120, y: 0 });

    expect(drawnRect(store).height).toBeCloseTo(290 + CHROME);
  });

  it("keeps a height picked from the size menu as a resize's, until its page's content changes", async () => {
    const store = await storeFittedTo(250);
    store.setWindowFrame("win-2", { x: 0, y: 0.5, width: 0.5, height: 0.5 });
    const picked = drawnRect(store);
    expect(picked.height).toBeCloseTo(0.5 * BACKDROP.height);

    store.beginWindowMove("win-2", { x: 100, y: 500 });
    store.endWindowMove({ x: 140, y: 480 });
    const moved = drawnRect(store);
    expect(moved.height).toBeCloseTo(picked.height);

    store.noteContentHeight("win-2", 300, CONTENT_WIDTH);
    expect(drawnRect(store).height).toBeCloseTo(300 + CHROME);
    expect(drawnBottom(store)).toBeCloseTo(moved.y + moved.height);
  });

  /** Close win-2, here or by the shell's word from elsewhere, then have a window by that id back: restored, and
   *  drawn, its chrome measured, before its page has said anything. */
  async function closeAndBringBack(store: DesktopStore, closedWhere: "here" | "elsewhere"): Promise<void> {
    const desktops = [...store.getState().desktops];
    if (closedWhere === "here") await store.closeWindow("win-2");
    else socket.deliver().onDesktopsUpdated(desktops.map((desktop) => ({ ...desktop, windows: [] })));
    socket.deliver().onDesktopsUpdated(desktops);
    store.restoreWindow("win-2");
    store.noteWindowChromeHeight("win-2", CHROME);
  }

  it.each(["here", "elsewhere"] as const)(
    "forgets what its page said when the window is closed %s",
    async (closedWhere) => {
      const store = await storeFittedTo(250);

      // The window by that id stands at its frame until its own page says a height.
      await closeAndBringBack(store, closedWhere);

      const frame = placementOf(store.getState().layout, "win-2").frame;
      expect(drawnRect(store).height).toBeCloseTo(frame.height * BACKDROP.height);
    },
  );

  it("forgets a height a person set when the window is closed", async () => {
    const store = await storeWithHeightSetByHand({ x: 0, y: 120 });

    await closeAndBringBack(store, "here");
    // The first height a page says to a window by that id fits it, as a window that was never resized.
    store.noteContentHeight("win-2", 250, CONTENT_WIDTH);

    expect(drawnRect(store).height).toBeCloseTo(250 + CHROME);
  });
});

describe("links Imbue Studio hands over", () => {
  const COORDINATE = "host-0123456789abcdef0123456789abcdef.localhost:8421";
  const SHELL_HOST = `system-interface-aa11bb22.${COORDINATE}`;
  const FILES_APP = appRecord("files", { label: "files-ab12cd34" });

  it("opens a file URL in Files through open:file, with its path decoded and sent as the page's app", async () => {
    const store = await startedStore();

    await store.openLink("file:///home/user/my%20notes/plan.md", SHELL_HOST, "chat");
    await store.openLink("file:///home/user/workspace/data/", SHELL_HOST, null);

    expect(api.relayedMessages).toEqual([
      { type: "open:file", clientId: CLIENT, payload: { path: "/home/user/my notes/plan.md" }, sender: "chat" },
      { type: "open:file", clientId: CLIENT, payload: { path: "/home/user/workspace/data" }, sender: "embedder" },
    ]);
  });

  it("opens a local URL in the workspace's browser through open:url, sent as the embedder's", async () => {
    const store = await startedStore();

    await store.openLink("http://localhost:3000/app?x=1", SHELL_HOST, null);

    expect(api.relayedMessages).toEqual([
      { type: "open:url", clientId: CLIENT, payload: { url: "http://localhost:3000/app?x=1" }, sender: "embedder" },
    ]);
  });

  it("opens a local URL at an app's registered backend port as that app's window at its path, not in the browser", async () => {
    const store = await startedStore();
    socket.deliver().onAppsUpdated([appRecord("docs"), appRecord("news", { url: "http://127.0.0.1:8095" })]);

    await store.openLink("http://localhost:8095/story/7?ref=chat", SHELL_HOST, "chat");

    expect(api.calls).toContain("openWindow:home:news:/story/7?ref=chat:focus");
    expect(api.relayedMessages).toEqual([]);
  });

  it("opens a port-less <label>.localhost or <name>.localhost link as that app's window at its path and query", async () => {
    const store = await startedStore();
    socket
      .deliver()
      .onAppsUpdated([appRecord("docs"), appRecord("news", { label: "news-ab12cd34", url: "http://127.0.0.1:8095" })]);

    await store.openLink("http://news-ab12cd34.localhost/story/7?ref=chat", SHELL_HOST, "chat");
    await store.openLink("http://news.localhost:4000/front", SHELL_HOST, "chat");

    expect(api.calls).toContain("openWindow:home:news:/story/7?ref=chat:focus");
    expect(api.calls).toContain("openWindow:home:news:/front:focus");
    expect(api.relayedMessages).toEqual([]);
  });

  it("opens a <x>.localhost link no openable app answers to in the browser", async () => {
    const store = await startedStore();
    socket
      .deliver()
      .onAppsUpdated([appRecord("docs"), appRecord("hidden", { label: "hidden-zz11yy22", internal: true })]);

    await store.openLink("http://vite.localhost:5173/", SHELL_HOST, "chat");
    await store.openLink("http://hidden-zz11yy22.localhost/", SHELL_HOST, "chat");
    await store.openLink("http://a.docs.localhost/", SHELL_HOST, "chat");

    expect(api.relayedMessages.map((message) => message.payload)).toEqual([
      { url: "http://vite.localhost:5173/" },
      { url: "http://hidden-zz11yy22.localhost/" },
      { url: "http://a.docs.localhost/" },
    ]);
  });

  it("opens a local URL at an internal app's port in the browser, an internal app having no window to open", async () => {
    const store = await startedStore();
    socket
      .deliver()
      .onAppsUpdated([appRecord("docs"), appRecord("hidden", { url: "http://127.0.0.1:8001", internal: true })]);

    await store.openLink("http://localhost:8001/", SHELL_HOST, "chat");

    expect(api.relayedMessages).toEqual([
      { type: "open:url", clientId: CLIENT, payload: { url: "http://localhost:8001/" }, sender: "chat" },
    ]);
  });

  it("opens one of this workspace's app addresses as that app's window at its path, raising one already there", async () => {
    const store = await startedStore();
    socket.deliver().onAppsUpdated([appRecord("docs"), FILES_APP]);

    await store.openLink(`http://files-ab12cd34.${COORDINATE}/home/user/?view`, SHELL_HOST, null);

    expect(api.calls).toContain("openWindow:home:files:/home/user/?view:focus");
    expect(api.relayedMessages).toEqual([]);
  });

  it("shows a link to an app's pin page in a state of its own through the shell's show, repointing that page", async () => {
    const store = await startedStore();
    socket
      .deliver()
      .onAppsUpdated([
        appRecord("docs"),
        chatLikeAppRecord("chat", { label: "chat-ab12cd34", url: "http://127.0.0.1:8096" }),
      ]);

    await store.openLink("http://chat-ab12cd34.localhost/?chat=agent-1", SHELL_HOST, "notes");
    await store.openLink("http://localhost:8096/?chat=agent-2", SHELL_HOST, "notes");

    expect(api.calls).toContain(`showPage:${CLIENT}:chat:/?chat=agent-1:/`);
    expect(api.calls).toContain(`showPage:${CLIENT}:chat:/?chat=agent-2:/`);
    expect(api.calls.filter((call) => call.startsWith("openWindow:"))).toEqual([]);
  });

  it("names the app by its display name when the shell's show refuses a link, the reason behind See details", async () => {
    const store = await startedStore();
    socket
      .deliver()
      .onAppsUpdated([
        appRecord("docs"),
        chatLikeAppRecord("chat", { label: "chat-ab12cd34", display_name: "Chats" }),
      ]);
    api.refusal = "No chat agent-1";

    await store.openLink("http://chat-ab12cd34.localhost/?chat=agent-1", SHELL_HOST, "notes");

    expect(store.toasts.current()).toMatchObject([
      { message: "Chats couldn't be opened.", details: "HTTP 400\nNo chat agent-1", actions: [], isLasting: false },
    ]);
  });

  it("focuses or opens a link to an app's pin page itself, or to its other pages, as any other page", async () => {
    const store = await startedStore();
    socket.deliver().onAppsUpdated([appRecord("docs"), chatLikeAppRecord("chat", { label: "chat-ab12cd34" })]);

    await store.openLink("http://chat-ab12cd34.localhost/", SHELL_HOST, "notes");
    await store.openLink("http://chat-ab12cd34.localhost/agent-1", SHELL_HOST, "notes");

    expect(api.calls).toContain("openWindow:home:chat:/:focus");
    expect(api.calls).toContain("openWindow:home:chat:/agent-1:focus");
    expect(api.calls.filter((call) => call.startsWith("showPage:"))).toEqual([]);
  });

  it("tells the user when a link shown through the shell's show waits for the main window", async () => {
    const store = await startedStore();
    socket.deliver().onAppsUpdated([appRecord("docs"), chatLikeAppRecord("chat", { label: "chat-ab12cd34" })]);
    api.hasNoDesktopWindow = true;

    await store.openLink("http://chat-ab12cd34.localhost/?chat=agent-1", SHELL_HOST, "notes");

    expect(notices()).toEqual([SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE]);
  });

  it("opens the address of an app whose row has no label, which its windows are framed at by its name", async () => {
    const store = await startedStore();
    socket.deliver().onAppsUpdated([appRecord("docs"), appRecord("news")]);

    await store.openLink(`http://news.${COORDINATE}/story/7`, SHELL_HOST, null);

    expect(api.calls).toContain("openWindow:home:news:/story/7:focus");
    expect(notices()).toEqual([]);
  });

  it("tells the user to reopen the main window when an app's window a link opened waits on the desktop", async () => {
    api.apps = [appRecord("docs"), FILES_APP];
    const store = makeStore(() => undefined, { soloWindowId: "win-1" });
    await store.start(NO_LINK);
    await store.openLink(`http://files-ab12cd34.${COORDINATE}/a/`, SHELL_HOST, "chat");
    expect(notices()).toEqual([]);

    api.hasNoDesktopWindow = true;
    await store.openLink(`http://files-ab12cd34.${COORDINATE}/b/`, SHELL_HOST, "chat");

    expect(api.calls.filter((call) => call.startsWith("openWindow"))).toEqual([
      "openWindow:home:files:/a/:focus",
      "openWindow:home:files:/b/:focus",
    ]);
    expect(notices()).toEqual([SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE]);
  });

  it("refuses another workspace's address, and an address no app of this workspace is at, with a notice", async () => {
    const store = await startedStore();
    const shellApp = appRecord("system_interface", { label: "system-interface-aa11bb22", internal: true });
    socket.deliver().onAppsUpdated([appRecord("docs"), FILES_APP, shellApp]);

    await store.openLink(
      "http://files-ab12cd34.host-fedcba9876543210fedcba9876543210.localhost:8421/",
      SHELL_HOST,
      null,
    );
    await store.openLink(`http://gone-zz99yy88.${COORDINATE}/`, SHELL_HOST, null);
    // The workspace's own bare address, which names no app; the desktop app forwards it like an app address.
    await store.openLink(`http://${COORDINATE}/`, SHELL_HOST, null);
    // An internal app's address (here the desktop's own) has no window to open.
    await store.openLink(`http://${SHELL_HOST}/`, SHELL_HOST, null);

    expect(notices()).toEqual([
      OTHER_WORKSPACE_LINK_NOTICE,
      `Nothing in this workspace is at http://gone-zz99yy88.${COORDINATE}/`,
      `Nothing in this workspace is at http://${COORDINATE}/`,
      `Nothing in this workspace is at http://${SHELL_HOST}/`,
    ]);
    expect(api.calls.filter((call) => call.startsWith("openWindow"))).toEqual([]);
  });

  it("tells the user when a local URL could not open", async () => {
    const store = await startedStore();
    api.refusal = "browser did not take it: Chromium is not installed";

    await store.openLink("http://localhost:3000/", SHELL_HOST, null);

    expect(notices()).toEqual(["Couldn't open this link."]);
  });

  /** A started store whose links opened outside the workspace are recorded, by where they went. */
  async function outsideRecordingStore(): Promise<{ store: DesktopStore; outside: string[] }> {
    const outside: string[] = [];
    const store = makeStore(() => undefined, {
      outsideLinks: {
        openInEmbedder: (url) => outside.push(`embedder:${url}`),
        openInBrowser: (url) => outside.push(`browser:${url}`),
        launchInSystemApp: (url) => outside.push(`app:${url}`),
      },
    });
    await store.start(NO_LINK);
    return { store, outside };
  }

  it("opens an external link no app takes in the user's browser, and through Imbue Studio once it says it can", async () => {
    const { store, outside } = await outsideRecordingStore();

    await store.openLink("https://example.com/a", SHELL_HOST, "chat");
    await store.openLink("mailto:someone@example.com", SHELL_HOST, "chat");
    // One Imbue Studio handed over goes back to it, before it said so too.
    await store.openLink("https://example.com/b", SHELL_HOST, null);
    store.setOutsideLinkCapabilities({ opensExternalLinks: true, opensCustomSchemeLinks: false });
    await store.openLink("tel:+15551234567", SHELL_HOST, "chat");

    expect(outside).toEqual([
      "browser:https://example.com/a",
      "browser:mailto:someone@example.com",
      "embedder:https://example.com/b",
      "embedder:tel:+15551234567",
    ]);
    expect(api.relayedMessages).toEqual([]);
    expect(notices()).toEqual([]);
  });

  it("hands an external link to the app registered for its kind, and opens nothing outside", async () => {
    const { store, outside } = await outsideRecordingStore();
    const mailer = appRecord("mailer", {
      message_handlers: [{ type: "open:mailto", path: "/api/compose", show: null }],
    });
    socket.deliver().onAppsUpdated([appRecord("docs"), mailer]);
    store.setOutsideLinkCapabilities({ opensExternalLinks: true, opensCustomSchemeLinks: false });

    await store.openLink("mailto:someone@example.com", SHELL_HOST, "chat");
    await store.openLink("https://example.com/a", SHELL_HOST, "chat");

    expect(api.relayedMessages).toEqual([
      { type: "open:mailto", clientId: CLIENT, payload: { url: "mailto:someone@example.com" }, sender: "chat" },
    ]);
    expect(outside).toEqual(["embedder:https://example.com/a"]);
  });

  it("hands a custom-scheme link to the app registered for its scheme, and opens one no app takes outside", async () => {
    const { store, outside } = await outsideRecordingStore();
    const slackApp = appRecord("slack-inbox", {
      message_handlers: [{ type: "open:slack", path: "/api/open", show: null }],
    });
    socket.deliver().onAppsUpdated([appRecord("docs"), slackApp]);

    await store.openLink("slack://channel?id=C1", SHELL_HOST, "chat");
    // No app takes vscode: links: with no Imbue Studio (a plain browser), a browser tab; with an older one, which
    // shows a popup of one as an empty window, launched from this page; with one that opens them, through it.
    await store.openLink("vscode://file/a", SHELL_HOST, "chat");
    store.setOutsideLinkCapabilities({ opensExternalLinks: true, opensCustomSchemeLinks: false });
    await store.openLink("vscode://file/b", SHELL_HOST, "chat");
    store.setOutsideLinkCapabilities({ opensExternalLinks: true, opensCustomSchemeLinks: true });
    await store.openLink("vscode://file/c", SHELL_HOST, "chat");
    // One Imbue Studio handed over goes back to it.
    await store.openLink("SLACK://channel?id=C2", SHELL_HOST, null);
    // A scheme whose message is the web link's goes where a web link no app takes goes.
    await store.openLink("web://example", SHELL_HOST, "chat");

    expect(api.relayedMessages).toEqual([
      { type: "open:slack", clientId: CLIENT, payload: { url: "slack://channel?id=C1" }, sender: "chat" },
      { type: "open:slack", clientId: CLIENT, payload: { url: "slack://channel?id=C2" }, sender: "embedder" },
    ]);
    expect(outside).toEqual([
      "browser:vscode://file/a",
      "app:vscode://file/b",
      "embedder:vscode://file/c",
      "embedder:web://example",
    ]);
    expect(notices()).toEqual([]);
  });

  it("opens an address on the workspace's share domain as that app's window, from a desktop shell", async () => {
    const shareDomain = "0123456789abcdef0123456789abcdef.fedcba9876543210fedcba9876543210.us1.personal-imbue.com";
    const { store, outside } = await outsideRecordingStore();
    socket
      .deliver()
      .onAppsUpdated([
        appRecord("docs", { share_url: `https://docs-zz11yy22.${shareDomain}/` }),
        appRecord("files", { label: "files-ab12cd34", share_url: `https://files-ab12cd34.${shareDomain}/` }),
      ]);

    await store.openLink(`https://files-ab12cd34.${shareDomain}/home/user/?view`, SHELL_HOST, "chat");

    expect(api.calls).toContain("openWindow:home:files:/home/user/?view:focus");
    expect(outside).toEqual([]);
  });
});

describe("pulled-out windows", () => {
  const savedCalls = (): string[] => api.calls.filter((call) => call.startsWith("savePlacements"));

  /** The stored placement of ``windowId`` on the home desktop, as the shell holds it. */
  const storedPlacement = (windowId: string) =>
    api.layoutOf("home", CLIENT).placements.find((placement) => placement.window_id === windowId);

  it("announces a title-bar drag to the chrome, detaches the window on its word, and ends the gesture on its release", async () => {
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    // The chrome is told the window's rendered size and where the pointer holds it, and watches from there.
    expect(store.getGesture()).toMatchObject({ isWatched: true, isTearingOut: false });
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject(["drag", { windowId: "win-1", title: "Docs", width: 600, height: 560 }]);
    const request = (calls[0] as [string, { grabX: number; grabY: number }])[1];
    expect(request.grabX).toBeLessThanOrEqual(600);
    expect(request.grabY).toBeLessThanOrEqual(560);
    // The pointer events here end at the chrome window's edge: a move past it is an ordinary move with a zone.
    store.updateWindowMove({ x: 1010, y: 300 });
    expect(store.getGesture()).toMatchObject({ isTearingOut: false, zone: "SNAPPED_RIGHT" });
    expect(savedCalls()).toHaveLength(0);
    // The chrome's word: the cursor is out and its own window follows it, so this one hides and offers no zone,
    // and the window is detached where it stood, its frame untouched, and saved at once for the chrome's
    // window to read.
    store.setTearOut("win-1", "out");
    expect(store.getGesture()).toMatchObject({ isTearingOut: true, zone: null });
    expect(store.isTearingOut("win-1")).toBe(true);
    expect(placementOf(store.getState().layout, "win-1")).toMatchObject({
      is_detached: true,
      is_minimized: false,
      frame: cascadeFrame(0),
    });
    // Focus skips the pulled-out window (and the other one, which the client never placed, is minimized).
    expect(activeFocusedWindowId(store.getState())).toBeNull();
    await settle();
    expect(savedCalls()).toHaveLength(1);
    expect(storedPlacement("win-1")?.is_detached).toBe(true);
    store.updateWindowMove({ x: 1020, y: 300 });
    expect(store.getGesture()).toMatchObject({ isTearingOut: true, zone: null });
    // Back inside: the chrome dropped its window and this one shows again, on the desktop, saved at once.
    store.setTearOut("win-1", "in");
    expect(store.getGesture()).toMatchObject({ isTearingOut: false });
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    await settle();
    expect(savedCalls()).toHaveLength(2);
    expect(storedPlacement("win-1")?.is_detached).toBe(false);
    // Out again and released where this shell never sees the release: the gesture is over, and nothing more is
    // written, since the detach went into the file as the window went out.
    store.setTearOut("win-1", "out");
    await settle();
    expect(savedCalls()).toHaveLength(3);
    store.setTearOut("win-1", "released");
    expect(store.getGesture()).toBeNull();
    expect(calls).toHaveLength(1);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    await settle();
    expect(savedCalls()).toHaveLength(3);
    expect(storedPlacement("win-1")?.is_detached).toBe(true);
    // A late release from the pointer itself finds no gesture and changes nothing.
    store.endWindowMove({ x: 1060, y: 300 });
    expect(calls).toHaveLength(1);
  });

  it("tells the chrome how its own release ended a watched drag, and ignores its word on a drag it does not watch", async () => {
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);
    // Never announced until the chrome says it can; its word on an unwatched drag is ignored.
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.setTearOut("win-1", "out");
    expect(store.getGesture()).toMatchObject({ isWatched: false, isTearingOut: false });
    store.endWindowMove({ x: 300, y: 200 });
    expect(calls).toEqual([]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    store.setCanPopOut(true);
    // Released inside: the chrome hears the drag ended without a detach.
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.endWindowMove({ x: 300, y: 200 });
    expect(calls.map((call) => (call as unknown[]).slice(0, 1).concat((call as unknown[]).slice(2)))).toEqual([
      ["drag"],
      ["ended", false, false],
    ]);
    // Released while out, by a pointer this shell does see: the chrome hears that the window was detached, and
    // the release itself writes nothing more.
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.setTearOut("win-1", "out");
    await settle();
    const savesBeforeRelease = savedCalls().length;
    store.endWindowMove({ x: 1060, y: 300 });
    expect(calls[3]).toEqual(["ended", "win-1", true, false]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    expect(store.getGesture()).toBeNull();
    await settle();
    expect(savedCalls()).toHaveLength(savesBeforeRelease);
    // A cancel (Escape) while out: the chrome drops its window, and the window comes back to the desktop.
    await store.reattachWindow("win-1", null);
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.setTearOut("win-1", "out");
    store.cancelGesture();
    expect(calls[5]).toEqual(["ended", "win-1", false, true]);
    expect(store.getGesture()).toBeNull();
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    await settle();
    expect(storedPlacement("win-1")?.is_detached).toBe(false);
  });

  it("takes the chrome's word on a drag whose release reached this shell before the word did", async () => {
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    // A fast drag out: this shell sees the release at the edge, in a zone, before the chrome's "out" arrives, and
    // ends the drag as released inside.
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.endWindowMove({ x: 1010, y: 300 });
    expect(calls[1]).toEqual(["ended", "win-1", false, false]);
    expect(placementOf(store.getState().layout, "win-1")).toMatchObject({
      state: "SNAPPED_RIGHT",
      is_detached: false,
    });
    // The chrome's "out" lands after the end and changes nothing on its own ...
    store.setTearOut("win-1", "out");
    expect(placementOf(store.getState().layout, "win-1")).toMatchObject({
      state: "SNAPPED_RIGHT",
      is_detached: false,
    });
    // ... and its "released" says it kept its own window: this one goes out as if the "out" had come in time,
    // from the placement the drag began at, and the detach is saved.
    store.setTearOut("win-1", "released");
    expect(placementOf(store.getState().layout, "win-1")).toMatchObject({
      state: "NORMAL",
      frame: cascadeFrame(0),
      is_detached: true,
    });
    await settle();
    expect(storedPlacement("win-1")).toMatchObject({ state: "NORMAL", frame: cascadeFrame(0), is_detached: true });
    // Taken once: a repeat changes nothing.
    const savesAfterDetach = savedCalls().length;
    store.setTearOut("win-1", "released");
    await settle();
    expect(savedCalls()).toHaveLength(savesAfterDetach);

    // The reverse: released outside after "out", but the chrome had already seen the cursor back inside and dropped
    // its window; its late "in" brings this one back.
    await store.reattachWindow("win-1", null);
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.setTearOut("win-1", "out");
    store.endWindowMove({ x: 1060, y: 300 });
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    store.setTearOut("win-1", "in");
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    await settle();
    expect(storedPlacement("win-1")?.is_detached).toBe(false);
  });

  it("ignores the chrome's late word on a cancelled drag, and on a drag another one has replaced", async () => {
    const { store } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.cancelGesture();
    store.setTearOut("win-1", "out");
    store.setTearOut("win-1", "released");
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.endWindowMove({ x: 150, y: 90 });
    store.beginWindowMove("win-2", { x: 100, y: 60 });
    store.setTearOut("win-1", "released");
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
  });

  it("announces the dragged window again at its new size when a snapped window un-snaps", async () => {
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    store.setWindowState("win-1", "MAXIMIZED");
    store.beginWindowMove("win-1", { x: 500, y: 20 });
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject(["drag", { width: 1000 }]);
    store.updateWindowMove({ x: 500, y: 200 });
    expect(store.getGesture()).toMatchObject({ isUnsnapped: true });
    expect(calls).toHaveLength(2);
    expect(calls[1]).toMatchObject(["drag", { windowId: "win-1", width: 600, height: 560 }]);
  });

  it("writes the drag's raise with the detach, so the chrome's window reads the window on top of the stack", async () => {
    // Two placed windows, the dragged one at the bottom.
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1"), placementRecord("win-2")],
    });
    const { store } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.setTearOut("win-1", "out");
    await settle();
    // One save carries both the raise (still in the debounce when the chrome spoke) and the detach.
    expect(savedCalls()).toHaveLength(1);
    expect(api.layoutOf("home", CLIENT).placements.map((placement) => placement.window_id)).toEqual([
      "win-2",
      "win-1",
    ]);
    expect(storedPlacement("win-1")?.is_detached).toBe(true);
    // A drop back onto the desktop lands on top too, whatever came between.
    store.setTearOut("win-1", "released");
    await store.reattachWindow("win-1", { x: 0.1, y: 0.1, width: 0.4, height: 0.4 });
    expect(last(activePlacements(store.getState()))).toMatchObject({ window_id: "win-1", is_detached: false });
    expect(savedCalls()).toHaveLength(2);
  });

  it("keeps the dragged window on top over a raise of another window once the chrome has brought it back", async () => {
    // Two placed windows, the dragged one at the bottom.
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1"), placementRecord("win-2")],
    });
    const { store } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    store.beginWindowMove("win-1", { x: 100, y: 60 });
    store.setTearOut("win-1", "out");
    store.setTearOut("win-1", "in");
    await settle();
    expect(savedCalls()).toHaveLength(2);
    expect(activeFocusedWindowId(store.getState())).toBe("win-1");
    // The chrome window's focus comes back with the drag, and the other window's page reports it took focus:
    // the drag still owns the top of the stack, and nothing is written for the report.
    store.raiseWindow("win-2");
    expect(activePlacements(store.getState()).map((placement) => placement.window_id)).toEqual(["win-2", "win-1"]);
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    expect(savedCalls()).toHaveLength(2);
    store.endWindowMove({ x: 150, y: 90 });
    expect(last(activePlacements(store.getState()))).toMatchObject({ window_id: "win-1", is_detached: false });
  });

  it("opens a window in its own desktop window from the menu, shows it again, and brings it back", async () => {
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);
    // Refused until the chrome can.
    await store.detachWindow("win-1");
    expect(calls).toEqual([]);
    store.setCanPopOut(true);
    // The ask goes out once the detach is in the file, which the chrome's new window reads as it loads.
    const detaching = store.detachWindow("win-1");
    await settle();
    expect(savedCalls()).toHaveLength(1);
    await detaching;
    expect(calls[0]).toEqual(["request", { windowId: "win-1", title: "Docs", width: 600, height: 560 }]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    expect(storedPlacement("win-1")?.is_detached).toBe(true);
    // The taskbar entry of a pulled-out window shows its own window rather than restoring it here.
    store.toggleTaskbarEntry("win-1");
    expect(calls[1]).toMatchObject(["request", { windowId: "win-1" }]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    // Back where a drop back onto the desktop named, on top, saved at once.
    await store.reattachWindow("win-1", { x: 0.2, y: 0.2, width: 0.5, height: 0.5 });
    const placement = last(activePlacements(store.getState()));
    expect(placement).toMatchObject({
      window_id: "win-1",
      is_detached: false,
      frame: { x: 0.2, y: 0.2, width: 0.5, height: 0.5 },
    });
    expect(savedCalls()).toHaveLength(2);
  });

  it("shows a pulled-out window's own desktop window when a show op lands on it, leaving it out", async () => {
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1", { is_detached: true })],
    });
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);

    // A show the shell raised in the layout asks nothing of the chrome; one that left the window out does.
    socket.deliver().onLayoutOp({ op: "show", args: { window: "win-1", is_detached: false }, requester: "buddy" });
    expect(calls).toEqual([]);
    socket.deliver().onLayoutOp({ op: "show", args: { window: "win-1", is_detached: true }, requester: "buddy" });

    expect(calls).toEqual([["request", expect.objectContaining({ windowId: "win-1", title: "Docs" })]]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    expect(savedCalls()).toHaveLength(0);
  });

  it("a solo shell raises its own window on a show op naming it, and leaves any other to the main window", async () => {
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1", { is_detached: true }), placementRecord("win-2", { is_detached: true })],
    });
    const { store, calls } = makePopOutStore("win-1");
    await store.start(NO_LINK);

    socket.deliver().onLayoutOp({ op: "show", args: { window: "win-2", is_detached: true }, requester: "buddy" });
    socket.deliver().onLayoutOp({ op: "show", args: { window: "win-1", is_detached: false }, requester: "buddy" });
    expect(calls).toEqual([]);

    // The main window may be closed: the pop-out asks the chrome to raise itself, and nothing is written.
    socket.deliver().onLayoutOp({ op: "show", args: { window: "win-1", is_detached: true }, requester: "buddy" });
    expect(calls).toEqual([["request", expect.objectContaining({ windowId: "win-1", title: "Docs" })]]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    expect(savedCalls()).toHaveLength(0);
  });

  it("raises a link's app window in its own window when it is popped out, rather than pulling it back", async () => {
    api.apps = [appRecord("docs", { url: "http://127.0.0.1:8095" }), appRecord("notes")];
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("win-1", "docs", "/a"),
          windowRecord("win-2", "notes", "/b"),
          windowRecord("win-3", "notes", "/c"),
        ],
      }),
    ];
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [
        placementRecord("win-1", { is_detached: true }),
        placementRecord("win-2", { is_detached: true }),
        placementRecord("win-3", { is_detached: true }),
      ],
    });
    // The link is clicked in another pop-out, so the main window may be closed.
    const { store, calls } = makePopOutStore("win-2");
    await store.start(NO_LINK);

    await store.openLink("http://localhost:8095/a", "system-interface.localhost", "notes");
    expect(calls).toEqual([["request", expect.objectContaining({ windowId: "win-1", title: "Docs" })]]);
    expect(api.calls.filter((call) => call.startsWith("openWindow"))).toEqual([]);
    expect(storedPlacement("win-1")).toMatchObject({ is_detached: true });

    // A new-window click on a link to the page's own app (its shell:open) raises that page's pop-out the same way.
    await store.openPathFromWindow("win-2", "/c", "focus");
    expect(calls).toEqual([
      ["request", expect.objectContaining({ windowId: "win-1" })],
      ["request", expect.objectContaining({ windowId: "win-3" })],
    ]);
    expect(api.calls.filter((call) => call.startsWith("openWindow"))).toEqual([]);
    expect(storedPlacement("win-3")).toMatchObject({ is_detached: true });

    // A page of the app no window is at still opens as a window.
    await store.openLink("http://localhost:8095/other", "system-interface.localhost", "notes");
    expect(api.calls.filter((call) => call.startsWith("openWindow"))).toEqual(["openWindow:home:docs:/other:focus"]);
  });

  it("a solo shell the size of a phone stays solo when the agent ops aimed at its client reach it", async () => {
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1", { is_detached: true })],
    });
    const { store, calls } = makePopOutStore("win-1");
    // A pulled-out window as small as a phone reads as a phone's viewport.
    store.setThemeMetrics(METRICS, { isPhone: true, isTouch: false });
    await store.start(NO_LINK);
    socket.deliver().onConnected();
    expect(socket.popOutReports).toBe(1);
    expect(store.isPhoneLayout()).toBe(false);

    // Registered under its client, it hears every show, open, and focus an agent aims at that client.
    socket.deliver().onLayoutOp({ op: "open", args: { window: "win-2" }, requester: "chat" });
    socket.deliver().onLayoutOp({ op: "focus", args: { window: "win-2" }, requester: "chat" });
    socket.deliver().onLayoutOp({ op: "show", args: { window: "win-2", is_detached: true }, requester: "chat" });
    await settle();

    expect(store.getState().phone.shown).toBeNull();
    expect(api.calls.filter((call) => call.startsWith("recordShown"))).toEqual([]);
    expect(calls).toEqual([]);
    expect(socket.reports).toEqual([]);
  });

  it("shows a pulled-out window's own desktop window from its taskbar entry, minimized or not, the window staying out", async () => {
    const { store, calls, reports } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    await store.detachWindow("win-1");
    expect(calls).toHaveLength(1);
    store.toggleTaskbarEntry("win-1");
    expect(calls).toHaveLength(2);
    expect(calls[1]).toMatchObject(["request", { windowId: "win-1" }]);
    // Minimized (an agent's ``layout.py minimize``): still out, still reported, and the click still shows it.
    store.minimizeWindow("win-1");
    expect(placementOf(store.getState().layout, "win-1")).toMatchObject({ is_detached: true, is_minimized: true });
    expect(last(reports)).toMatchObject([{ windowId: "win-1" }]);
    store.toggleTaskbarEntry("win-1");
    expect(calls).toHaveLength(3);
    expect(calls[2]).toMatchObject(["request", { windowId: "win-1" }]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
  });

  it("shows the avatar's pulled-out pinned window for a click on the agent, minimized or not", async () => {
    api.apps = [chatLikeAppRecord("chat")];
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-chat", "chat", "/?chat=agent-2", { is_pinned: true })] }),
    ];
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    await store.detachWindow("win-chat");
    expect(calls).toHaveLength(1);

    await store.openAgentChat();
    expect(calls).toHaveLength(2);
    expect(calls[1]).toMatchObject(["request", { windowId: "win-chat" }]);
    store.minimizeWindow("win-chat");
    await store.openAgentChat();
    expect(placementOf(store.getState().layout, "win-chat")).toMatchObject({ is_detached: true });
    expect(calls).toHaveLength(3);
    expect(calls[2]).toMatchObject(["request", { windowId: "win-chat" }]);
    expect(api.calls.filter((call) => call.startsWith("launch:"))).toEqual([]);
  });

  it("reports the active desktop's pulled-out windows with their titles whenever the set changes", async () => {
    const { store, reports } = makePopOutStore();
    await store.start(NO_LINK);
    // Reported once the layout is known (empty), and not again for redraws that change nothing.
    expect(reports).toEqual([[]]);
    store.raiseWindow("win-2");
    expect(reports).toHaveLength(1);
    store.setCanPopOut(true);
    await store.detachWindow("win-1");
    expect(reports).toHaveLength(2);
    expect(reports[1]).toEqual([{ windowId: "win-1", title: "Docs" }]);
    // A new title for a pulled-out window is a change worth reporting.
    socket.deliver().onDesktopsUpdated([
      desktopRecord("home", {
        windows: [windowRecord("win-1", "docs", "/a", { title: "Plan" }), windowRecord("win-2", "notes", "/b")],
      }),
      desktopRecord("work"),
    ]);
    expect(reports[2]).toEqual([{ windowId: "win-1", title: "Plan" }]);
    await store.reattachWindow("win-1", null);
    expect(reports[3]).toEqual([]);
  });

  it("a solo shell lands on its window's desktop without moving the client, and leaves the arrangement alone", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home" })];
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] }),
      desktopRecord("work", { windows: [windowRecord("win-5", "notes", "/n")] }),
    ];
    api.writeLayout("work", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-5", { is_detached: true })],
    });
    const { store, calls, reports } = makePopOutStore("win-5");
    await store.start(NO_LINK);
    expect(store.getSoloWindowId()).toBe("win-5");
    expect(store.getState().activeDesktopId).toBe("work");
    // The client's own desktop is never reported from here: it belongs to the main window.
    expect(socket.reports).toEqual([]);
    expect(reports).toEqual([[{ windowId: "win-5", title: "Notes" }]]);
    // The page's own focus report and the close chord rearrange nothing.
    store.raiseWindow("win-5");
    expect(placementOf(store.getState().layout, "win-5").is_detached).toBe(true);
    expect(isLayoutDirty(store.getState())).toBe(false);
    await store.closeFocusedWindow();
    expect(api.calls.filter((call) => call.startsWith("closeWindow"))).toEqual([]);
    // A push moving the client to another desktop is the main window's business.
    deliverDesktopNews("home", 1);
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    // Another window's pull-out verbs are the main window's too: a return named for one on another desktop
    // shows no other desktop here, and nothing is asked of the chrome or saved.
    store.setCanPopOut(true);
    await store.detachWindow("win-1");
    await store.reattachWindow("win-1", null);
    expect(store.getState().activeDesktopId).toBe("work");
    expect(calls).toEqual([]);
    expect(savedCalls()).toHaveLength(0);
    // Its own window's return is the one arrangement it writes, at once.
    await store.reattachWindow("win-5", null);
    expect(placementOf(store.getState().layout, "win-5").is_detached).toBe(false);
    expect(savedCalls()).toHaveLength(1);
    expect(reports[reports.length - 1]).toEqual([]);
  });

  it("a solo shell keeps its window's desktop over a reconnect that finds the client recorded elsewhere", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home" })];
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] }),
      desktopRecord("work", { windows: [windowRecord("win-5", "notes", "/n")] }),
    ];
    api.writeLayout("work", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-5", { is_detached: true })],
    });
    const { store, reports } = makePopOutStore("win-5");
    await store.start(NO_LINK);
    socket.deliver().onConnected();
    // The socket is registered as a pop-out's, under the client: the ops aimed at the client reach this window.
    expect(socket.popOutReports).toBe(1);
    expect(api.calls.filter((call) => call === "fetchPlacements:work")).toHaveLength(1);
    // The socket comes back with the client moved on home meanwhile: this window's desktop is not the client's,
    // and adopting the record would report win-5 as back, which closes its own desktop window.
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", desktop_revision: 1 })];
    socket.deliver().onConnected();
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(socket.reports).toEqual([]);
    expect(socket.popOutReports).toBe(2);
    expect(api.calls.filter((call) => call === "fetchPlacements:work")).toHaveLength(2);
    expect(api.calls.filter((call) => call === "fetchPlacements:home")).toHaveLength(0);
    expect(reports).toEqual([[{ windowId: "win-5", title: "Notes" }]]);
  });

  /** The desktop's shell writing ``placements`` for the home desktop, landing here as a broadcast. */
  async function writtenElsewhere(placements: ReturnType<typeof placementRecord>[]): Promise<void> {
    api.writeLayout("home", CLIENT, { updated_at: null, placements });
    socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-elsewhere" });
    await settle();
  }

  it("a solo shell whose first layout does not say its window is out waits for the desktop's word", async () => {
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] })];
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-1")] });
    const { store, reports } = makePopOutStore("win-1");
    await store.start(NO_LINK);
    // Nothing written and nothing reported: the desktop's detach save is on its way, and a report without the
    // window would close this window.
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    expect(savedCalls()).toHaveLength(0);
    expect(reports).toEqual([]);
    // The desktop's word lands: reported, still nothing written, and the grace is over.
    await writtenElsewhere([placementRecord("win-1", { is_detached: true })]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    expect(reports).toEqual([[{ windowId: "win-1", title: "Docs" }]]);
    await vi.advanceTimersByTimeAsync(1500);
    expect(savedCalls()).toHaveLength(0);
    // A later layout saying the window is back is the desktop's word: reported as such, not re-detached.
    await writtenElsewhere([placementRecord("win-1")]);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    expect(reports[reports.length - 1]).toEqual([]);
  });

  it("a solo shell takes its own existence as the truth when no word comes within the grace", async () => {
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] })];
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-1")] });
    const { store, reports } = makePopOutStore("win-1");
    await store.start(NO_LINK);
    await vi.advanceTimersByTimeAsync(999);
    expect(savedCalls()).toHaveLength(0);
    expect(reports).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(true);
    await settle();
    expect(savedCalls()).toHaveLength(1);
    expect(storedPlacement("win-1")?.is_detached).toBe(true);
    // Never an empty report first: the chrome closes the popout on a report without its window.
    expect(reports).toEqual([[{ windowId: "win-1", title: "Docs" }]]);
  });

  it("a solo shell the chrome reopened takes a first layout saying its window is back as the truth", async () => {
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] })];
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-1")] });
    const { store, reports } = makePopOutStore("win-1", true);
    await store.start(NO_LINK);
    // Reported at once without the window, which is what closes this window; no grace, and nothing written.
    expect(reports).toEqual([[]]);
    await vi.advanceTimersByTimeAsync(1500);
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    expect(savedCalls()).toHaveLength(0);
    expect(storedPlacement("win-1")?.is_detached).toBe(false);
  });

  it("a solo shell the chrome reopened over a window still out shows it as a freshly torn-out one does", async () => {
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] })];
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1", { is_detached: true })],
    });
    const { store, reports } = makePopOutStore("win-1", true);
    await store.start(NO_LINK);
    expect(reports).toEqual([[{ windowId: "win-1", title: "Docs" }]]);
  });

  it("a desktop shell never registers its socket as a pop-out's", async () => {
    await startedStore();
    socket.deliver().onConnected();
    expect(socket.popOutReports).toBe(0);
    expect(last(socket.reports)).toEqual(moveReport("home", ""));
  });

  it("a solo shell reports its window's return only once the return is in the file", async () => {
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] })];
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1", { is_detached: true })],
    });
    const { store, reports } = makePopOutStore("win-1");
    await store.start(NO_LINK);
    expect(reports).toEqual([[{ windowId: "win-1", title: "Docs" }]]);
    // The save is held open: the report the return owes must not go out before it lands, since the chrome
    // closes this window on that report and would abort the save with it.
    const answer = api.holdWrites();
    const returning = store.reattachWindow("win-1", null);
    await settle();
    expect(placementOf(store.getState().layout, "win-1").is_detached).toBe(false);
    expect(savedCalls()).toHaveLength(1);
    expect(reports).toHaveLength(1);
    answer();
    await returning;
    expect(storedPlacement("win-1")?.is_detached).toBe(false);
    expect(reports).toEqual([[{ windowId: "win-1", title: "Docs" }], []]);
  });

  it("brings a window of another desktop back by showing that desktop first, and ignores a window that is gone", async () => {
    api.clients = [clientRecord(CLIENT, { active_desktop: "home" })];
    api.desktops = [
      desktopRecord("home", { windows: [windowRecord("win-1", "docs", "/a")] }),
      desktopRecord("work", { windows: [windowRecord("win-5", "notes", "/n")] }),
    ];
    api.writeLayout("work", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-5", { is_detached: true })],
    });
    const { store } = makePopOutStore();
    await store.start(NO_LINK);
    expect(store.getState().activeDesktopId).toBe("home");
    // The chrome names the window, not a desktop: the drop lands on the window's own desktop.
    await store.reattachWindow("win-5", { x: 0.1, y: 0.1, width: 0.5, height: 0.5 });
    expect(store.getState().activeDesktopId).toBe("work");
    expect(last(activePlacements(store.getState()))).toMatchObject({
      window_id: "win-5",
      is_detached: false,
      frame: { x: 0.1, y: 0.1, width: 0.5, height: 0.5 },
    });
    expect(api.layoutOf("work", CLIENT).placements.find((p) => p.window_id === "win-5")?.is_detached).toBe(false);
    expect(api.layoutOf("home", CLIENT).placements.some((p) => p.window_id === "win-5")).toBe(false);
    expect(savedCalls()).toHaveLength(1);
    await store.reattachWindow("win-9", null);
    expect(savedCalls()).toHaveLength(1);
  });
});

describe("the phone layout", () => {
  const PHONE = { isPhone: true, isTouch: true };
  const chat = appRecord("chat", { pin: { path: "/", style: "avatar", scope: "linked", default_mode: "bar" } });

  /** A phone on ``home``, whose pinned chat window is chat-1; ``work`` holds win-3. */
  async function phoneStore(history: string[] = []): Promise<DesktopStore> {
    api.apps = [appRecord("docs"), appRecord("notes"), chat];
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("chat-1", "chat", "/", { is_pinned: true }),
          windowRecord("win-1", "docs", "/a"),
          windowRecord("win-2", "notes", "/b"),
        ],
      }),
      desktopRecord("work", { windows: [windowRecord("win-3", "docs", "/c")] }),
    ];
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", shown_history: history })];
    const store = makeStore();
    store.setThemeMetrics(METRICS, PHONE);
    await store.start(NO_LINK);
    return store;
  }

  it("lands on what it recorded last, else on the pinned chat window, without recording the landing", async () => {
    expect((await phoneStore(["win-3", "win-2"])).getState().phone.shown).toEqual({
      kind: "window",
      windowId: "win-2",
    });
    expect((await phoneStore()).getState().phone.shown).toEqual({ kind: "window", windowId: "chat-1" });
    expect((await phoneStore(["win-1", "home"])).getState().phone.shown).toEqual({ kind: "home" });
    expect(api.calls.filter((call) => call.startsWith("recordShown"))).toEqual([]);
  });

  it("shows a window by recording it with the shell, writing no placement and moving no desktop", async () => {
    const store = await phoneStore();
    store.showOnPhone({ kind: "window", windowId: "win-3" });
    await settle();
    vi.runAllTimers();
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-3" });
    expect(api.calls).toContain(`recordShown:${CLIENT}:win-3`);
    expect(api.clients.find((client) => client.id === CLIENT)?.shown_history).toEqual(["win-3"]);
    expect(store.getState().activeDesktopId).toBe("home");
    // A restore (a launcher row, a shortcut's raise) shows the window too, and raises nothing.
    store.restoreWindow("win-1");
    vi.runAllTimers();
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-1" });
    expect(api.calls.filter((call) => call.startsWith("savePlacements"))).toEqual([]);
  });

  it("opens on the first desktop out of every client's sight, and shows what it opened", async () => {
    const store = await phoneStore();
    // The client sits on work; the phone still opens on home, the first desktop, and stays on work.
    await store.switchDesktop("work");
    await store.runLaunch("docs", "new", "new");
    await settle();
    const opened = last(api.desktops[0].windows);
    expect(opened?.app).toBe("docs");
    expect(api.calls).toContain(`launch:home:docs:new:{}:new:minimized`);
    expect(store.getState().activeDesktopId).toBe("work");
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: opened?.id });
    expect(api.layoutOf("home", CLIENT).placements.find((placement) => placement.window_id === opened?.id)).toEqual(
      expect.objectContaining({ is_minimized: true }),
    );
  });

  it("goes home when the window it shows is closed anywhere", async () => {
    const store = await phoneStore(["win-2"]);
    socket
      .deliver()
      .onDesktopsUpdated(
        api.desktops.map((desktop) => ({ ...desktop, windows: desktop.windows.filter((w) => w.id !== "win-2") })),
      );
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "home" });
    expect(api.calls).toContain(`recordShown:${CLIENT}:home`);
  });

  it("shows the pinned chat of the desktop it is moved to, which is the one it lists", async () => {
    const store = await phoneStore();
    socket.deliver().onDesktopsUpdated([
      api.desktops[0],
      {
        ...api.desktops[1],
        windows: [...api.desktops[1].windows, windowRecord("chat-2", "chat", "/", { is_pinned: true })],
      },
    ]);
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "chat-1" });
    await store.switchDesktop("work");
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "chat-2" });
    expect(api.calls).toContain(`recordShown:${CLIENT}:chat-2`);
  });

  it("shows a second pinned app's window, and on a move that app's pinned window of the new desktop", async () => {
    const store = await phoneStore();
    const board = appRecord("board", { pin: { path: "/", style: "plain", scope: "linked", default_mode: "bar" } });
    api.apps = [...api.apps, board];
    socket.deliver().onAppsUpdated(api.apps);
    socket.deliver().onDesktopsUpdated([
      {
        ...api.desktops[0],
        windows: [...api.desktops[0].windows, windowRecord("board-1", "board", "/", { is_pinned: true })],
      },
      {
        ...api.desktops[1],
        windows: [
          ...api.desktops[1].windows,
          windowRecord("chat-2", "chat", "/", { is_pinned: true }),
          windowRecord("board-2", "board", "/", { is_pinned: true }),
        ],
      },
    ]);
    await settle();

    await store.runHomeTile("board");
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "board-1" });
    await store.switchDesktop("work");
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "board-2" });
  });

  it("closes the window it shows on the close chord, and leaves the pinned chat it shows open", async () => {
    const store = await phoneStore(["win-2"]);
    await store.closeFocusedWindow();
    await settle();
    expect(api.desktops[0].windows.map((window) => window.id)).toEqual(["chat-1", "win-1"]);

    store.showOnPhone({ kind: "window", windowId: "chat-1" });
    await store.closeFocusedWindow();
    await settle();
    expect(api.desktops[0].windows.map((window) => window.id)).toEqual(["chat-1", "win-1"]);
  });

  it("leaves the windows sheet open when the window it shows is closed from the sheet", async () => {
    const store = await phoneStore(["win-2"]);
    store.openPhoneSheet("windows");
    await store.closeWindow("win-2");
    await settle();
    expect(store.getState().phone).toEqual(expect.objectContaining({ shown: { kind: "home" }, sheet: "windows" }));
  });

  it("shows the window an agent op put on this client, once the desktops that hold it arrive", async () => {
    const store = await phoneStore();
    socket.deliver().onLayoutOp({ op: "open", args: { window: "win-9" }, requester: "chat" });
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "chat-1" });
    socket
      .deliver()
      .onDesktopsUpdated([
        { ...api.desktops[0], windows: [...api.desktops[0].windows, windowRecord("win-9", "docs", "/z")] },
        api.desktops[1],
      ]);
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-9" });
    socket.deliver().onLayoutOp({ op: "focus", args: { window: "win-1" }, requester: "chat" });
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-1" });
  });

  it("runs a home tile: an existing window is shown, an app with none is launched", async () => {
    const store = await phoneStore();
    await store.runHomeTile("notes");
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-2" });
    api.apps = [...api.apps, appRecord("sheets")];
    offerApps(api, socket, api.apps);
    await store.runHomeTile("sheets");
    await settle();
    const opened = last(api.desktops[0].windows);
    expect(opened?.app).toBe("sheets");
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: opened?.id });
  });

  it("launches a home tile's app by its desktop shortcut, passing over a first launch path that takes text", async () => {
    const store = await phoneStore();
    api.apps = [
      ...api.apps,
      appRecord("sheets", {
        default_shortcuts: [],
        launch_paths: [
          launchPathRecord({ id: "ask", label: "Ask sheets", params: ["message"], text_param: "message" }),
          launchPathRecord({ id: "open", label: "Open sheets", path: "/" }),
        ],
      }),
    ];
    offerApps(api, socket, api.apps);
    await store.runHomeTile("sheets");
    await settle();
    expect(api.calls).toContain("launch:home:sheets:open:{}:new:minimized");
  });

  it("closes every window but the pinned one, and says why in a toast when the shell refuses an open", async () => {
    const store = await phoneStore();
    await store.closeAllWindows();
    expect(api.desktops.flatMap((desktop) => desktop.windows).map((window) => window.id)).toEqual(["chat-1"]);
    api.refusal = "the shell is restarting";
    await store.runLaunch("docs", "new", "new");
    expect(notices()).toEqual(["Docs couldn't open that."]);
  });

  it("reads the shell again on coming back into sight, following a desktop deleted meanwhile", async () => {
    const store = await phoneStore(["win-3"]);
    store.onVisibilityChange(false);
    api.desktops = api.desktops.filter((desktop) => desktop.id !== "home");
    socket.reports.length = 0;
    store.onVisibilityChange(true);
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(socket.reports).toEqual([moveReport("work", "")]);
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-3" });
  });

  it("revives the socket at once on coming back into sight, and not on going out of it", async () => {
    const store = await phoneStore(["win-1"]);
    store.onVisibilityChange(false);
    expect(socket.reviveRequests).toBe(0);
    store.onVisibilityChange(true);
    expect(socket.reviveRequests).toBe(1);
  });

  it("lands on the window it last showed before its desktop's layout is read, so that page need not wait", async () => {
    api.apps = [appRecord("docs"), chat];
    api.desktops = [
      desktopRecord("home", {
        windows: [windowRecord("chat-1", "chat", "/", { is_pinned: true }), windowRecord("win-1", "docs", "/a")],
      }),
    ];
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", shown_history: ["win-1"] })];
    const answerLayout = api.holdLayoutReads();
    const store = makeStore();
    store.setThemeMetrics(METRICS, PHONE);
    const starting = store.start(NO_LINK);
    await settle();
    expect(api.calls).toContain("fetchPlacements:home");
    expect(store.getState().isLayoutLoaded).toBe(false);
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-1" });
    answerLayout();
    await starting;
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-1" });
  });

  it("lands home when the workspace has no desktop, without recording it, and lands properly once one comes", async () => {
    api.apps = [appRecord("docs"), chat];
    api.desktops = [];
    api.clients = [clientRecord(CLIENT)];
    const store = makeStore();
    store.setThemeMetrics(METRICS, PHONE);
    await store.start(NO_LINK);
    expect(store.getState().phone.shown).toEqual({ kind: "home" });
    // A reread that still finds no desktop does not record home as where this client was.
    store.onVisibilityChange(false);
    store.onVisibilityChange(true);
    await settle();
    expect(api.calls.filter((call) => call.startsWith("recordShown:"))).toEqual([]);
    api.desktops = [desktopRecord("home", { windows: [windowRecord("chat-1", "chat", "/", { is_pinned: true })] })];
    socket.deliver().onDesktopsUpdated([...api.desktops]);
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "chat-1" });
  });

  it("lands where it was once a startup read nothing answered is answered on a retry", async () => {
    api.apps = [appRecord("docs"), chat];
    api.desktops = [
      desktopRecord("home", {
        windows: [windowRecord("chat-1", "chat", "/", { is_pinned: true }), windowRecord("win-1", "docs", "/a")],
      }),
    ];
    api.clients = [clientRecord(CLIENT, { active_desktop: "home", shown_history: ["win-1"] })];
    api.refusal = new HttpError(
      readFailure({ status: 504, body: null, rawText: "Gateway Timeout", requestKind: "read" }),
    );
    const store = makeStore();
    store.setThemeMetrics(METRICS, PHONE);
    await store.start(NO_LINK);
    expect(store.getState().phone.shown).toBeNull();
    expect(store.getBootFailure()).not.toBeNull();
    // The shell back: its socket connecting tries the read again, and the phone lands where this client was.
    api.refusal = null;
    socket.deliver().onConnected();
    await settle();
    expect(store.getState().phone.shown).toEqual({ kind: "window", windowId: "win-1" });
    expect(api.clients.find((client) => client.id === CLIENT)?.shown_history).toEqual(["win-1"]);
  });

  it("tells the shell again what it shows when a reread finds the show unrecorded", async () => {
    const store = await phoneStore(["win-1"]);
    api.refusal = "the shell is restarting";
    store.showOnPhone({ kind: "window", windowId: "win-2" });
    await settle();
    api.refusal = null;
    store.onVisibilityChange(false);
    store.onVisibilityChange(true);
    await settle();
    expect(store.getState().phone.history).toEqual(["win-1", "win-2"]);
    expect(api.clients.find((client) => client.id === CLIENT)?.shown_history).toEqual(["win-1", "win-2"]);
  });

  it("reloads the shown page when the socket comes back after the page was out of sight", async () => {
    const store = await phoneStore(["win-1"]);
    const reloaded: string[] = [];
    store.setPageDriver({
      reload: (id) => void reloaded.push(id),
      reloadApp: () => undefined,
      resendTheme: () => undefined,
      broadcastKeybindingsChanged: () => undefined,
      requestClose: () => undefined,
      ownsCloseChord: () => false,
      greetAll: () => undefined,
      leaveKeyboardWhileShowing: () => undefined,
    });
    socket.deliver().onConnected();
    socket.deliver().onConnected();
    expect(reloaded).toEqual([]);
    store.onVisibilityChange(false);
    socket.deliver().onConnected();
    expect(reloaded).toEqual(["win-1"]);
  });

  it("does not reload the shown page on a later reconnect when the socket held while the page was away", async () => {
    const store = await phoneStore(["win-1"]);
    const reloaded: string[] = [];
    store.setPageDriver({
      reload: (id) => void reloaded.push(id),
      reloadApp: () => undefined,
      resendTheme: () => undefined,
      greetAll: () => undefined,
      broadcastKeybindingsChanged: () => undefined,
      requestClose: () => undefined,
      ownsCloseChord: () => false,
      leaveKeyboardWhileShowing: () => undefined,
    });
    socket.deliver().onConnected();
    store.onVisibilityChange(false);
    store.onVisibilityChange(true);
    socket.deliver().onLiveConfirmed();
    // A blip long after the page came back: the page's own connections were never in doubt.
    socket.deliver().onConnected();
    expect(reloaded).toEqual([]);
  });
});

describe("fullscreen and immersive mode", () => {
  it("fills the viewport with a window and brings it back to its kept frame, and says when one is on screen", async () => {
    const store = await startedStore();
    const before = placementOf(store.getState().layout, "win-1");
    expect(store.isFullscreenShown()).toBe(false);
    store.toggleFullscreen("win-1");
    const fullscreen = placementOf(store.getState().layout, "win-1");
    expect(fullscreen.state).toBe("FULLSCREEN");
    expect(fullscreen.frame).toEqual(before.frame);
    expect(fullscreen.is_minimized).toBe(false);
    expect(store.isFullscreenShown()).toBe(true);
    // The whole viewport: the backdrop plus the taskbar's band, with no fit applied.
    expect(store.renderedRect(fullscreen)).toEqual({ x: 0, y: 0, width: 1000, height: 800 + METRICS.taskbarHeight });
    store.minimizeWindow("win-1");
    expect(store.isFullscreenShown()).toBe(false);
    store.restoreWindow("win-1");
    expect(store.isFullscreenShown()).toBe(true);
    store.toggleFullscreen("win-1");
    const restored = placementOf(store.getState().layout, "win-1");
    expect(restored.state).toBe("NORMAL");
    expect(restored.frame).toEqual(before.frame);
    expect(store.isFullscreenShown()).toBe(false);
  });

  it("asks the chrome for immersive mode only once it said it could, and credits the answer to the window", async () => {
    const asks: [string, boolean][] = [];
    const immersive: ImmersiveBridge = { requestImmersive: (windowId, isOn) => asks.push([windowId, isOn]) };
    const store = makeStore(() => undefined, { immersive });
    await store.start(NO_LINK);
    expect(store.getCanImmerse()).toBe(false);
    store.requestImmersive("win-1");
    expect(asks).toEqual([]);
    store.setCanImmerse(true);
    store.requestImmersive("win-missing");
    expect(asks).toEqual([]);
    store.requestImmersive("win-1");
    expect(asks).toEqual([["win-1", true]]);
    expect(store.getImmersive()).toBeNull();
    store.onImmersiveChanged({ isOn: true, isKeyboardLocked: true, error: null });
    expect(store.getImmersive()).toEqual({ windowId: "win-1", isKeyboardLocked: true });
    store.leaveImmersive("win-1");
    expect(asks).toEqual([
      ["win-1", true],
      ["win-1", false],
    ]);
    // The mode ends on the chrome's word, not on the ask.
    expect(store.getImmersive()).not.toBeNull();
    store.onImmersiveChanged({ isOn: false, isKeyboardLocked: false, error: null });
    expect(store.getImmersive()).toBeNull();
    expect(notices()).toEqual([]);
  });

  it("notes a refused request and takes the chrome's own changes, lock or no lock", async () => {
    const asks: [string, boolean][] = [];
    const immersive: ImmersiveBridge = { requestImmersive: (windowId, isOn) => asks.push([windowId, isOn]) };
    const store = makeStore(() => undefined, { immersive });
    await store.start(NO_LINK);
    store.setCanImmerse(true);
    store.onImmersiveChanged({ isOn: false, isKeyboardLocked: false, error: "fullscreen refused" });
    expect(notices()).toEqual([`${IMMERSIVE_REFUSED_NOTICE}: fullscreen refused`]);
    expect(store.getImmersive()).toBeNull();
    // A change the chrome made on its own names no window.
    store.onImmersiveChanged({ isOn: true, isKeyboardLocked: false, error: null });
    expect(store.getImmersive()).toEqual({ windowId: null, isKeyboardLocked: false });
    // Leaving it is asked in the name of the window whose strip was pressed: the contract takes no empty id.
    store.leaveImmersive("win-1");
    expect(asks).toEqual([["win-1", false]]);
    expect(store.getImmersive()).not.toBeNull();
  });
});

describe("themes", () => {
  const INK_CHROME: ThemeChrome = {
    title_align: "center",
    leading: ["close", "title", "refresh", "menu"],
    trailing: ["minimize", "maximize"],
  };

  beforeEach(() => {
    api.themeCatalog = {
      ...themeCatalog(
        themeRecord("paper"),
        themeRecord("ink", { chrome: INK_CHROME }),
        themeRecord("broken", { available: false }),
      ),
      default: "ink",
    };
  });

  it("reads the catalog at start and wears the workspace default on a desktop with no theme of its own", async () => {
    const store = await startedStore();
    await settle();

    expect(api.calls).toContain("fetchThemes");
    expect(store.shownTheme().id).toBe("ink");
  });

  it("knows the theme to wear only once the catalog has arrived and a desktop is on screen", async () => {
    const store = makeStore();
    // Before either, shownTheme() is the standard look, which a themed workspace must not be switched to.
    expect(store.isShownThemeKnown()).toBe(false);
    expect(store.shownTheme().id).toBe("standard");

    await store.start(NO_LINK);
    await settle();

    expect(store.isShownThemeKnown()).toBe(true);
    expect(store.shownTheme().id).toBe("ink");
  });

  it("previews a choice on the desktop on screen until the preview is cleared, without saving it", async () => {
    const store = await startedStore();
    await settle();

    store.previewDesktopTheme("home", "paper");
    expect(store.shownTheme().id).toBe("paper");
    store.previewDesktopTheme("work", "paper");
    // A preview of another desktop leaves this one as it is.
    expect(store.shownTheme().id).toBe("ink");
    store.previewDesktopTheme("home", "broken");
    expect(store.shownTheme().id).toBe("standard");
    store.clearThemePreview();
    expect(store.shownTheme().id).toBe("ink");
    expect(api.calls.some((call) => call.startsWith("setDesktopTheme"))).toBe(false);
  });

  it("a catalog pushed while the catalog is read stands over the read's older answer", async () => {
    const answerReads = api.holdReads();
    const store = makeStore();
    const starting = store.start(NO_LINK);
    await settle();
    socket.deliver().onThemesChanged({ ...api.themeCatalog, default: "paper" });
    answerReads();
    await starting;
    await settle();
    expect(store.shownTheme().id).toBe("paper");
  });

  it("tells its shown-theme listeners when the theme or a preview changes, and only then", async () => {
    const store = makeStore();
    const heard: string[] = [];
    store.onShownThemeChanged(({ record, isPreview }) => heard.push(`${record.id}${isPreview ? " (preview)" : ""}`));
    await store.start(NO_LINK);
    await settle();
    store.dispatch({ type: "window_raised", windowId: "win-2" });

    store.previewDesktopTheme("home", "paper");
    store.previewDesktopTheme("home", "paper");
    store.clearThemePreview();
    await store.setDesktopTheme("home", "ink");

    expect(heard).toEqual(["ink", "paper (preview)", "ink"]);
  });

  it("tells its shown-theme listeners the same theme again when a new catalog arrives", async () => {
    const store = await startedStore();
    await settle();
    const heard: string[] = [];
    store.onShownThemeChanged(({ record }) => heard.push(record.id));

    socket.deliver().onThemesChanged(structuredClone(store.getThemeCatalog()));

    expect(heard).toEqual(["ink", "ink"]);
  });

  it("takes a new workspace default at once, without reading the catalog again", async () => {
    const store = await startedStore();
    await settle();
    const readsBefore = api.calls.filter((call) => call === "fetchThemes").length;

    await store.setDefaultTheme("paper");

    expect(store.shownTheme().id).toBe("paper");
    expect(api.calls.filter((call) => call === "fetchThemes").length).toBe(readsBefore);
  });

  it("reads the catalog for a new workspace default set before any catalog arrived", async () => {
    api.themeReadFailures = 1;
    const store = await startedStore();
    await settle();
    expect(store.isShownThemeKnown()).toBe(false);

    await store.setDefaultTheme("paper");

    expect(api.calls.filter((call) => call === "fetchThemes")).toHaveLength(2);
    expect(store.isShownThemeKnown()).toBe(true);
    expect(store.shownTheme().id).toBe("paper");
    expect(store.getThemeCatalog().themes.map((theme) => theme.id)).toContain("ink");
  });

  it("reads the catalog again, after a pause, when the first read fails", async () => {
    api.themeReadFailures = 1;
    const store = await startedStore();
    await settle();
    expect(store.isShownThemeKnown()).toBe(false);

    await vi.advanceTimersByTimeAsync(RECONNECT_BASE_MS * 2);

    expect(api.calls.filter((call) => call === "fetchThemes")).toHaveLength(2);
    expect(store.shownTheme().id).toBe("ink");
  });

  it("takes a pushed catalog, and a saved desktop theme over the default", async () => {
    const store = await startedStore();
    await settle();

    socket.handlers?.onThemesChanged({ ...api.themeCatalog, default: "paper" });
    expect(store.shownTheme().id).toBe("paper");
    expect(store.shownChrome()).toEqual(STANDARD_CHROME);
    await store.setDesktopTheme("home", "ink");
    expect(store.shownTheme().id).toBe("ink");
    expect(store.shownChrome()).toEqual(INK_CHROME);
  });
});

describe("the tray (the multiplayer spec, sections 6 and 7.5)", () => {
  it("keeps the roster and the chats' activity the socket pushes, and redraws for each", async () => {
    let redraws = 0;
    const store = await startedStore(() => void (redraws += 1));
    const before = redraws;
    socket.deliver().onRosterUpdated([rosterParticipantRecord("user:user-bob-4471", { display_name: "Bob" })]);
    socket.deliver().onChatsActivity([{ chat_id: "agent-1", title: "Main chat", status: "working", kind: "agent" }]);
    expect(getRoster().map((entry) => entry.display_name)).toEqual(["Bob"]);
    expect(workingOn().map((chat) => chat.title)).toEqual(["Main chat"]);
    expect(redraws).toBe(before + 2);
    expect(store.getBubbles()).toEqual([]);
  });

  it("takes the resource gauge the shell pushes and redraws", async () => {
    let redraws = 0;
    await startedStore(() => void (redraws += 1));
    const before = redraws;
    socket.deliver().onResourceGaugeChanged({
      settings: { visibility: "always" },
      readings: { cpu: null, memory: null, disk: null },
      alerts: [{ resource: "disk", severity: "warning", headline: "Disk space is low", detail: "3.2 GB left" }],
      recent_stops: [],
    });
    expect(currentResourceGauge()?.alerts.map((alert) => alert.headline)).toEqual(["Disk space is low"]);
    expect(redraws).toBe(before + 1);
  });

  it("raises a bubble per speaker, puts it away after its lifetime or on a dismiss, and opens its chat on a click", async () => {
    const store = await startedStore();
    offerApps(api, socket, [
      chatLikeAppRecord("chat", {
        message_handlers: [{ type: "minds:focus-chat", path: "/api/focus-chat", show: null }],
      }),
    ]);
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    const notification: BubbleWire = {
      speaker: "workspace-agent",
      chat_id: "agent-2",
      chat_title: "Main chat",
      text: "The report is ready.",
      message_id: "m-1",
      mentions: [],
      kind: "notification",
    };
    const mention: BubbleWire = {
      speaker: "user:user-bob-4471",
      chat_id: "agent-3",
      chat_title: "Lounge",
      text: "@Josh look",
      message_id: "m-2",
      mentions: [VIEWER],
      kind: "message",
    };
    socket.deliver().onBubble(notification);
    socket.deliver().onBubble(mention);
    expect(store.getBubbles().map((candidate) => [candidate.speaker, candidate.isMention])).toEqual([
      ["workspace-agent", false],
      ["user:user-bob-4471", true],
    ]);

    // The notification times out; the mention of the viewer never does, until it is dismissed.
    vi.advanceTimersByTime(BUBBLE_LIFETIME_MS * 10);
    expect(store.getBubbles().map((candidate) => candidate.speaker)).toEqual(["user:user-bob-4471"]);
    store.dismissBubble("user:user-bob-4471");
    expect(store.getBubbles()).toEqual([]);

    socket.deliver().onBubble({ ...notification, message_id: "m-3" });
    store.openBubble("workspace-agent");
    await settle();
    expect(store.getBubbles()).toEqual([]);
    expect(api.relayedMessages).toEqual([
      { type: "minds:focus-chat", clientId: CLIENT, payload: { chatId: "agent-2" }, sender: "system_interface" },
    ]);

    // Showing a chat from anywhere (the agent card's rows) puts its bubbles away, a mention of the viewer included;
    // a bubble of another chat stays.
    socket.deliver().onBubble({ ...mention, message_id: "m-4" });
    socket.deliver().onBubble({ ...notification, chat_id: "agent-4", message_id: "m-5" });
    expect(await store.showChat("agent-3")).toBe(true);
    expect(store.getBubbles().map((candidate) => candidate.speaker)).toEqual(["workspace-agent"]);
  });

  it("raises no bubble for a message that does not mention the viewer, the agent's words included, but hops its speaker", async () => {
    let redraws = 0;
    const store = await startedStore(() => void (redraws += 1));
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    const message: BubbleWire = {
      speaker: "user:user-bob-4471",
      chat_id: "agent-2",
      chat_title: "Lounge",
      text: "@Carol hi",
      message_id: "m-1",
      mentions: ["user:user-carol-1d2e"],
      kind: "message",
    };

    const before = redraws;
    socket.deliver().onBubble(message);
    socket.deliver().onBubble({ ...message, speaker: "workspace-agent", text: "Looking into it.", mentions: [] });

    // The hops are painted although no bubble rose.
    expect(redraws).toBe(before + 2);
    expect(store.getBubbles()).toEqual([]);
    expect(store.getHopping()).toEqual(new Set(["user:user-bob-4471", "workspace-agent"]));
  });

  it("raises no bubble for the chat the user is looking at, unless it mentions the viewer", async () => {
    api.desktops = [
      desktopRecord("home", {
        windows: [windowRecord("win-chat", "chat", "/?chat=agent-2"), windowRecord("win-1", "docs", "/a")],
      }),
    ];
    api.writeLayout("home", CLIENT, {
      updated_at: null,
      placements: [placementRecord("win-1"), placementRecord("win-chat")],
    });
    const store = await startedStore();
    const notification: BubbleWire = {
      speaker: "workspace-agent",
      chat_id: "agent-2",
      chat_title: "Lounge",
      text: "The report is ready.",
      message_id: "m-1",
      mentions: [],
      kind: "notification",
    };

    // The chat's window is focused: its notification says nothing the user cannot see, so none is raised; the
    // entry still hops, and a notification of another chat still rises.
    socket.deliver().onBubble(notification);
    expect(store.getBubbles()).toEqual([]);
    expect(store.getHopping().has(notification.speaker)).toBe(true);
    socket.deliver().onBubble({ ...notification, chat_id: "agent-3", message_id: "m-2" });
    expect(store.getBubbles().map((candidate) => candidate.chatId)).toEqual(["agent-3"]);

    // A mention of the viewer rises even over its own chat; with the chat's window minimized, a notification of it
    // rises too.
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    socket.deliver().onBubble({
      ...notification,
      speaker: "user:user-bob-4471",
      message_id: "m-3",
      mentions: [VIEWER],
      kind: "message",
    });
    expect(store.getBubbles().map((candidate) => [candidate.chatId, candidate.isMention])).toEqual([
      ["agent-3", false],
      ["agent-2", true],
    ]);
    store.minimizeWindow("win-chat");
    socket.deliver().onBubble({ ...notification, message_id: "m-4" });
    expect(store.getBubbles().map((candidate) => [candidate.speaker, candidate.chatId])).toEqual([
      ["workspace-agent", "agent-2"],
      ["user:user-bob-4471", "agent-2"],
    ]);
  });

  it("drafts a mention of a clicked person through the mention launch path into the pinned window", async () => {
    const store = await startedStore();
    const chat = chatLikeAppRecord("chat", {
      launch_paths: [
        ...chatLikeAppRecord("chat").launch_paths,
        launchPathRecord({
          id: "lounge",
          label: "Mention in the Lounge",
          path: "/api/chats/intake",
          method: "POST",
          params: ["message"],
          presets: { target: "lounge", is_draft: "true" },
          mention_param: "message",
        }),
      ],
    });
    offerApps(api, socket, [chat]);
    api.desktops = [desktopRecord("home", { windows: [windowRecord("win-chat", "chat", "/", { is_pinned: true })] })];
    socket.deliver().onDesktopsUpdated(api.desktops);

    expect(await store.mentionPerson("Bob")).toBe(true);
    expect(api.calls).toContain('launch:home:chat:lounge:{"message":"@Bob "}:window:win-chat');
  });

  it("brings the avatar's pinned window back on the chat it holds for a click on the agent, never putting it away", async () => {
    const store = await startedStore();
    offerApps(api, socket, [appRecord("docs"), chatLikeAppRecord("chat")]);
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("win-1", "docs", "/a"),
          windowRecord("win-chat", "chat", "/?chat=agent-2", { is_pinned: true }),
        ],
      }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    const barIds = () => barEntries(store.getState()).map((entry) => entry.window.id);

    // Closed for this client: out of the bar, and the click lists it back on top.
    await store.closeOrMinimizeWindow("win-chat");
    expect(barIds()).toEqual(["win-1"]);
    expect(await store.openAgentChat()).toBe(true);
    expect(activeFocusedWindowId(store.getState())).toBe("win-chat");
    expect(barIds()).toEqual(["win-1", "win-chat"]);
    store.raiseWindow("win-1");
    expect(await store.openAgentChat()).toBe(true);
    expect(activeFocusedWindowId(store.getState())).toBe("win-chat");
    // Already on top: it stays, where its own taskbar entry's click would minimize it.
    expect(await store.openAgentChat()).toBe(true);
    expect(activeFocusedWindowId(store.getState())).toBe("win-chat");
    // The window keeps its chat: nothing was launched into it.
    expect(api.calls.filter((call) => call.startsWith("launch:"))).toEqual([]);
    expect(store.getState().desktops[0].windows.find((window) => window.id === "win-chat")?.path).toBe(
      "/?chat=agent-2",
    );
  });

  it("opens the main chat for a click on the agent when the desktop has no pinned window", async () => {
    const store = await startedStore();
    offerApps(api, socket, [appRecord("docs"), appRecord("notes"), chatLikeAppRecord("chat")]);

    expect(await store.openAgentChat()).toBe(true);
    expect(api.calls).toContain("launch:home:chat:new:{}:new");
  });

  it("opens the chat about a window's app beside it through the app-chat launch path, and tells the user when there is none", async () => {
    const store = await startedStore();
    const chat = chatLikeAppRecord("chat", {
      launch_paths: [...chatLikeAppRecord("chat").launch_paths, appChatLaunchPathRecord()],
    });
    offerApps(api, socket, [chat, appRecord("docs", { display_name: "Docs" })]);
    api.desktops = [
      desktopRecord("home", {
        windows: [
          windowRecord("win-chat", "chat", "/", { is_pinned: true, scope: "independent" }),
          windowRecord("win-docs", "docs", "/?doc=1"),
        ],
      }),
    ];
    socket.deliver().onDesktopsUpdated(api.desktops);
    api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-docs")] });
    api.postLaunchAnswer = "/?chat=agent-docs";

    expect(await store.openAppChat("win-docs")).toBe(true);
    expect(api.calls).toContain(
      'launch:home:chat:app-chat:{"app":"docs","app_display_name":"Docs"}:show:beside:win-docs',
    );
    await settle();
    // The pinned chat window, never placed here, takes the right half and the window beside it the left, the chat on
    // top; this client's view of the pinned window is at the answered path.
    expect(store.getState().layout.placements.map((placement) => [placement.window_id, placement.state])).toEqual([
      ["win-docs", "SNAPPED_LEFT"],
      ["win-chat", "SNAPPED_RIGHT"],
    ]);
    expect(store.getState().layout.window_paths["win-chat"]?.path).toBe("/?chat=agent-docs");

    // The pinned window's own balloon: the show navigates that very window, so there is nothing to lay it out beside
    // and the placements stay.
    expect(await store.openAppChat("win-chat")).toBe(true);
    expect(api.calls).toContain(
      'launch:home:chat:app-chat:{"app":"chat","app_display_name":"Chat"}:show:beside:win-chat',
    );
    await settle();
    expect(store.getState().layout.placements.map((placement) => [placement.window_id, placement.state])).toEqual([
      ["win-docs", "SNAPPED_LEFT"],
      ["win-chat", "SNAPPED_RIGHT"],
    ]);

    // Without an app-chat launch path on the machine the user is told, and a window that is gone is nothing to act on.
    offerApps(api, socket, [chatLikeAppRecord("chat"), appRecord("docs", { display_name: "Docs" })]);
    expect(await store.openAppChat("win-docs")).toBe(false);
    expect(notices()).toContain("No app in this workspace can open a chat about an app");
    expect(await store.openAppChat("win-gone")).toBe(false);
  });

  it("tells the user when no app takes a mention or shows a chat, keeping the chat's bubbles, and offers the share button only under a chrome", async () => {
    const store = await startedStore();
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    socket.deliver().onBubble({
      speaker: "user:user-bob-4471",
      chat_id: "agent-1",
      chat_title: "Lounge",
      text: "@Josh look",
      message_id: "m-1",
      mentions: [VIEWER],
      kind: "message",
    });
    expect(await store.mentionPerson("Bob")).toBe(false);
    expect(await store.showChat("agent-1")).toBe(false);
    store.openBubble("user:user-bob-4471");
    await settle();
    // The bubble's click repeats the chat's notice, which replaces the one already up rather than stacking.
    expect(notices()).toEqual([NO_MENTION_APP_REASON, NO_CHAT_APP_REASON]);
    // Nothing opened the chat, the click on its bubble included, so the mention of the viewer is still up.
    expect(store.getBubbles().map((bubble) => [bubble.speaker, bubble.isMention])).toEqual([
      ["user:user-bob-4471", true],
    ]);
    expect(store.getIsEmbedderPresent()).toBe(false);
    store.setEmbedderPresent(true);
    expect(store.getIsEmbedderPresent()).toBe(true);
  });
});

describe("the tray's hops", () => {
  it("hops an entry that just became connected and a speaker whose bubble just appeared, for one hop's length", async () => {
    const store = await startedStore();
    const bob = rosterParticipantRecord("user:user-bob-4471", { is_connected: false });
    const carol = rosterParticipantRecord("user:user-carol-1d2e", { is_connected: true });
    // The first roster with anyone connected is an arrival of nobody.
    socket.deliver().onRosterUpdated([bob, carol]);
    expect(store.getHopping()).toEqual(new Set());

    socket.deliver().onRosterUpdated([{ ...bob, is_connected: true }, carol]);
    expect(store.getHopping()).toEqual(new Set([bob.key]));
    socket.deliver().onBubble({
      speaker: carol.key,
      chat_id: "agent-2",
      chat_title: "Lounge",
      text: "hi",
      message_id: "m-1",
      mentions: [],
      kind: "message",
    });
    expect(store.getHopping()).toEqual(new Set([bob.key, carol.key]));

    vi.advanceTimersByTime(TRAY_HOP_MS + 1);
    expect(store.getHopping()).toEqual(new Set());
  });
});

describe("the backdrop size report (the multiplayer spec, section 8.3)", () => {
  const reports = (): string[] => api.calls.filter((call) => call.startsWith("reportViewport:"));

  it("reports the measured backdrop once the arrival has settled, and a resize where it settles", async () => {
    const store = makeStore();
    expect(reports()).toEqual([]);
    await store.start(NO_LINK);
    expect(reports()).toEqual([`reportViewport:${CLIENT}:1000x800`]);
    expect(api.viewports.get(CLIENT)).toEqual({ width: 1000, height: 800 });

    // A resize reports only once it has settled, and only the size it settled at.
    store.setBackdropSize({ width: 900, height: 800 });
    store.setBackdropSize({ width: 800, height: 700 });
    vi.advanceTimersByTime(VIEWPORT_REPORT_DEBOUNCE_MS - 1);
    expect(reports()).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(reports()).toEqual([`reportViewport:${CLIENT}:1000x800`, `reportViewport:${CLIENT}:800x700`]);
    // A resize back to the size last reported reports nothing.
    store.setBackdropSize({ width: 820, height: 700 });
    store.setBackdropSize({ width: 800, height: 700 });
    vi.advanceTimersByTime(VIEWPORT_REPORT_DEBOUNCE_MS);
    expect(reports()).toHaveLength(2);
  });

  it("reports the backdrop measured after the arrival as soon as it is", async () => {
    const store = makeUnmeasuredStore();
    await store.start(NO_LINK);
    expect(reports()).toEqual([]);
    store.setBackdropSize({ width: 1200, height: 700 });
    expect(reports()).toEqual([`reportViewport:${CLIENT}:1200x700`]);
  });

  it("reports nothing from the phone layout or a pulled-out window's shell, and resumes on the desktop layout", async () => {
    const phone = await startedStore();
    const before = reports().length;
    phone.setThemeMetrics(METRICS, { isPhone: true, isTouch: true });
    phone.setBackdropSize({ width: 390, height: 700 });
    vi.advanceTimersByTime(VIEWPORT_REPORT_DEBOUNCE_MS);
    expect(reports()).toHaveLength(before);
    // Back on the desktop layout, the size it has now goes out once it settles.
    phone.setThemeMetrics(METRICS, MODES);
    vi.advanceTimersByTime(VIEWPORT_REPORT_DEBOUNCE_MS);
    expect(last(reports())).toBe(`reportViewport:${CLIENT}:390x700`);

    api.calls.length = 0;
    const solo = makeStore(() => undefined, { soloWindowId: "win-1" });
    await solo.start(NO_LINK);
    solo.setBackdropSize({ width: 640, height: 480 });
    vi.advanceTimersByTime(VIEWPORT_REPORT_DEBOUNCE_MS);
    expect(reports()).toEqual([]);
  });

  it("goes on without a report the shell refused", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    api.refusal = "no such client";
    const store = makeStore();
    await store.start(NO_LINK);
    await settle();
    expect(reports()).toEqual([`reportViewport:${CLIENT}:1000x800`]);
    expect(warn.mock.calls.some((call) => String(call[0]).includes("backdrop size"))).toBe(true);
    warn.mockRestore();
  });
});

describe("viewing another's desktop (the multiplayer spec, section 8.3)", () => {
  const alices = desktopRecord("alice", { owner: "user:user-alice-0001" });
  const josh = rosterParticipantRecord("user:user-josh-0001", { display_name: "Josh", is_owner: true });
  const alice = rosterParticipantRecord("user:user-alice-0001", { display_name: "Alice" });
  const bobs = desktopRecord("bob", { owner: "user:user-bob-0001" });

  /** Alice visiting a workspace whose desktops are the owner's and Bob's: none is hers. */
  function visitorWithNoDesktopOfHerOwn(): void {
    api.desktops = [api.desktops[0], bobs];
    setOwnIdentityForTesting({
      owner: false,
      user_id: "user-alice-0001",
      email: "alice@example.com",
      participant: alice.key,
    });
  }

  async function viewerStore(): Promise<DesktopStore> {
    api.desktops = [...api.desktops, alices];
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    const store = await startedStore();
    socket.deliver().onRosterUpdated([josh, alice]);
    return store;
  }

  async function storeViewingAlicesWindow(placement: Placement): Promise<DesktopStore> {
    const withWindow = desktopRecord("alice", {
      owner: "user:user-alice-0001",
      windows: [windowRecord("win-a", "docs", "/a")],
    });
    api.desktops = [...api.desktops, withWindow];
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    api.ownerLayoutClientId = "alice-laptop";
    api.ownerViewport = { width: 2000, height: 1600 };
    api.writeLayout("alice", "alice-laptop", { updated_at: "2026-10-29T00:00:00Z", placements: [placement] });
    const store = await startedStore();
    socket.deliver().onRosterUpdated([josh, alice]);
    await store.switchDesktop("alice");
    return store;
  }

  it("shows a viewed desktop as its owner arranged it, read-only, refreshed by any client's save of it", async () => {
    const withWindow = desktopRecord("alice", {
      owner: "user:user-alice-0001",
      windows: [windowRecord("win-a", "docs", "/a")],
    });
    api.desktops = [...api.desktops, withWindow];
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    api.ownerLayoutClientId = "alice-laptop";
    api.writeLayout("alice", "alice-laptop", {
      updated_at: "2026-10-29T00:00:00Z",
      placements: [placementRecord("win-a", { state: "MAXIMIZED", is_minimized: false })],
    });
    const store = await startedStore();
    socket.deliver().onRosterUpdated([josh, alice]);

    // The viewed layout is the owner's client's, not this client's own (which never arranged it).
    await store.switchDesktop("alice");
    expect(api.calls).toContain("fetchOwnerPlacements:alice");
    expect(store.getState().layout.placements).toMatchObject([{ window_id: "win-a", state: "MAXIMIZED" }]);

    // The owner rearranges on their own client: their save's push refreshes the view here.
    api.writeLayout("alice", "alice-laptop", {
      updated_at: "2026-10-29T00:01:00Z",
      placements: [placementRecord("win-a", { state: "NORMAL", is_minimized: true })],
    });
    const fetchesBefore = api.calls.filter((call) => call === "fetchOwnerPlacements:alice").length;
    socket.deliver().onPlacementsUpdated({ desktopId: "alice", clientId: "alice-laptop", saveId: "save-alices" });
    await Promise.resolve();
    expect(api.calls.filter((call) => call === "fetchOwnerPlacements:alice").length).toBe(fetchesBefore + 1);

    // Nothing a viewing window holds is this client's to save.
    store.minimizeWindow("win-a");
    await store.flushPendingSave();
    expect(api.calls.some((call) => call.startsWith("savePlacements:alice"))).toBe(false);

    // Back on an own desktop, the layout read is this client's own again.
    await store.stopViewing();
    expect(api.calls[api.calls.length - 1]).toBe("fetchPlacements:home");
  });

  it("draws a viewed desktop at its owner's backdrop size, scaled down to fit and centred, never up", async () => {
    const withWindow = desktopRecord("alice", {
      owner: "user:user-alice-0001",
      windows: [windowRecord("win-a", "docs", "/a")],
    });
    api.desktops = [...api.desktops, withWindow];
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    api.ownerLayoutClientId = "alice-laptop";
    api.ownerViewport = { width: 2000, height: 1600 };
    const placement = placementRecord("win-a", { frame: { x: 0.1, y: 0.1, width: 0.5, height: 0.5 } });
    api.writeLayout("alice", "alice-laptop", { updated_at: "2026-10-29T00:00:00Z", placements: [placement] });
    const store = await startedStore();
    socket.deliver().onRosterUpdated([josh, alice]);
    expect(store.viewingLetterbox()).toBeNull();

    // Alice arranged the desktop on a 2000x1600 backdrop: here (1000x800) it is drawn at half size, and her
    // frames are fractions of her backdrop, so her window lands where she has it.
    await store.switchDesktop("alice");
    expect(store.viewingLetterbox()).toEqual({
      size: { width: 2000, height: 1600 },
      scale: 0.5,
      offset: { x: 0, y: 0 },
    });
    expect(store.renderedRect(placement)).toEqual({ x: 200, y: 160, width: 1000, height: 800 });
    expect(store.windowRect("win-a")).toEqual({ x: 200, y: 160, width: 1000, height: 800 });
    // A bigger backdrop here never scales her desktop up: it is centred as it is.
    store.setBackdropSize({ width: 3000, height: 3000 });
    expect(store.viewingLetterbox()).toEqual({
      size: { width: 2000, height: 1600 },
      scale: 1,
      offset: { x: 500, y: 700 },
    });
    expect(store.getBackdropSize()).toEqual({ width: 3000, height: 3000 });

    // Her client reports a new size: it comes with the next read of her layout, which her save pushes.
    api.ownerViewport = { width: 1500, height: 1500 };
    api.writeLayout("alice", "alice-laptop", { updated_at: "2026-10-29T00:01:00Z", placements: [placement] });
    socket.deliver().onPlacementsUpdated({ desktopId: "alice", clientId: "alice-laptop", saveId: "save-alices" });
    await settle();
    expect(store.viewingLetterbox()?.size).toEqual({ width: 1500, height: 1500 });
    expect(store.renderedRect(placement)).toEqual({ x: 150, y: 150, width: 750, height: 750 });

    // With no size on record the desktop is drawn at this backdrop's size, as before there was one.
    api.ownerViewport = null;
    api.writeLayout("alice", "alice-laptop", { updated_at: "2026-10-29T00:02:00Z", placements: [placement] });
    socket.deliver().onPlacementsUpdated({ desktopId: "alice", clientId: "alice-laptop", saveId: "save-again" });
    await settle();
    expect(store.viewingLetterbox()).toBeNull();
    expect(store.renderedRect(placement)).toEqual({ x: 300, y: 300, width: 1500, height: 1500 });

    // Back on an own desktop there is no letterbox, whatever the last read said.
    api.ownerViewport = { width: 2000, height: 1600 };
    socket.deliver().onPlacementsUpdated({ desktopId: "alice", clientId: "alice-laptop", saveId: "save-more" });
    await settle();
    expect(store.viewingLetterbox()).not.toBeNull();
    await store.stopViewing();
    expect(store.viewingLetterbox()).toBeNull();
    expect(store.renderedRect(placement)).toEqual({ x: 300, y: 300, width: 1500, height: 1500 });
  });

  it("draws a viewed desktop's fullscreen window at the whole letterbox, never over the viewer's taskbar", async () => {
    const placement = placementRecord("win-a", { state: "FULLSCREEN" });
    const store = await storeViewingAlicesWindow(placement);

    // The letterbox is Alice's backdrop alone: her fullscreen window fills it, with no taskbar band below, and
    // the viewer's own backdrop keeps clipping so the taskbar keeps "Stop viewing".
    expect(store.renderedRect(placement)).toEqual({ x: 0, y: 0, width: 2000, height: 1600 });
    expect(store.windowRect("win-a")).toEqual({ x: 0, y: 0, width: 2000, height: 1600 });
    expect(store.isFullscreenShown()).toBe(false);

    // With no size on record the desktop is drawn at this backdrop's size, and the window fills that.
    api.ownerViewport = null;
    api.writeLayout("alice", "alice-laptop", { updated_at: "2026-10-29T00:01:00Z", placements: [placement] });
    socket.deliver().onPlacementsUpdated({ desktopId: "alice", clientId: "alice-laptop", saveId: "save-again" });
    await settle();
    expect(store.viewingLetterbox()).toBeNull();
    expect(store.renderedRect(placement)).toEqual({ x: 0, y: 0, width: 1000, height: 800 });
    expect(store.isFullscreenShown()).toBe(false);

    // Back on an own desktop a fullscreen window takes the whole viewport again.
    await store.stopViewing();
    expect(store.renderedRect(placement)).toEqual({ x: 0, y: 0, width: 1000, height: 800 + METRICS.taskbarHeight });
  });

  it("answers an agent asked for while viewing with the stop-viewing note, told once and asking for no bug report", async () => {
    const store = await viewerStore();
    socket.deliver().onAppsUpdated([
      chatLikeAppRecord("chat", {
        launch_paths: [launchPathRecord({ id: "new", path: "/new", params: ["message"], text_param: "message" })],
      }),
    ]);
    await store.switchDesktop("alice");

    await store.askAgentFromShell("Please look at this.");
    expect(notices()).toEqual([STOP_VIEWING_FIRST_NOTICE]);
    expect(api.calls.filter((call) => call.startsWith("launch"))).toEqual([]);
  });

  it("answers an agent asked for while viewing with the stop-viewing note even with no app to take the ask", async () => {
    const store = await viewerStore();
    socket.deliver().onAppsUpdated([]);
    await store.switchDesktop("alice");

    await store.askAgentFromShell("Please look at this.");
    expect(notices()).toEqual([STOP_VIEWING_FIRST_NOTICE]);
  });

  it("draws a viewed desktop's compact window at the size its owner has it, below the standard minimum", async () => {
    api.apps = [
      appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "compact" } }),
      appRecord("notes"),
    ];
    const placement = placementRecord("win-a", { frame: { x: 0.1, y: 0.1, width: 0.1, height: 0.075 } });

    const store = await storeViewingAlicesWindow(placement);

    expect(store.renderedRect(placement)).toMatchObject({ width: 200, height: 120 });
    expect(store.windowRect("win-a")).toMatchObject({ width: 200, height: 120 });
  });

  it("places none of a viewed desktop's windows whose app declares where they first show", async () => {
    api.apps = [
      ...api.apps,
      appRecord("checklist", { window: { ...STANDARD_WINDOW_SETTINGS, opens_at: "bottom_left" } }),
    ];
    const store = await viewerStore();
    await store.switchDesktop("alice");

    api.desktops = api.desktops.map((desktop) =>
      desktop.id === "alice" ? { ...desktop, windows: [windowRecord("win-c", "checklist", "/")] } : desktop,
    );
    socket.deliver().onDesktopsUpdated(api.desktops);

    expect(store.viewedDesktop()?.id).toBe("alice");
    expect(store.getState().layout.placements).toEqual([]);
  });

  it("draws a viewed desktop's window whose app fits it to its page as tall as its page's content, in its owner's pixels", async () => {
    api.apps = [
      appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, fits_content_height: true } }),
      appRecord("notes"),
    ];
    const store = await storeViewingAlicesWindow(
      placementRecord("win-a", { frame: { x: 0.1, y: 0.5, width: 0.2, height: 0.4 } }),
    );

    store.noteWindowChromeHeight("win-a", 30);
    store.noteContentHeight("win-a", 250, 380);

    expect(store.windowRect("win-a")).toEqual({ x: 200, y: 1440 - 280, width: 400, height: 280 });
    expect(api.calls.some((call) => call.startsWith("savePlacements:alice"))).toBe(false);
  });

  it("never views on the phone: a window shrunk to phone width while viewing lands on the way back", async () => {
    api.ownerLayoutClientId = "alice-laptop";
    api.ownerViewport = { width: 2000, height: 1600 };
    api.writeLayout("alice", "alice-laptop", { updated_at: "2026-10-29T00:00:00Z", placements: [] });
    const store = await viewerStore();
    await store.switchDesktop("work");
    await store.switchDesktop("alice");
    expect(store.viewingLetterbox()).not.toBeNull();
    // The phone layout draws no stage to scale and no viewing chrome: the window leaves the viewed desktop for the
    // one it came from, and nothing reads as viewed meanwhile.
    store.setThemeMetrics(METRICS, { isPhone: true, isTouch: true });
    expect(store.viewedDesktop()).toBeNull();
    expect(store.viewingLetterbox()).toBeNull();
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(last(socket.reports)).toEqual(moveReport("work", ""));
    // Wide again, the window is still on its own desktop, the way back spent.
    store.setThemeMetrics(METRICS, MODES);
    expect(store.getState().activeDesktopId).toBe("work");
    expect(store.viewedDesktop()).toBeNull();
    expect(store.viewingLetterbox()).toBeNull();
  });

  it("never views on the phone: a phone-width window found on somebody else's desktop lands on its own", async () => {
    api.desktops = [...api.desktops, alices];
    api.clients = [clientRecord(CLIENT, { active_desktop: "alice" })];
    const store = makeStore();
    store.setThemeMetrics(METRICS, { isPhone: true, isTouch: true });
    await store.start(NO_LINK);
    // Until the heartbeat has answered the desktop reads as the viewer's own, and the phone stays put.
    expect(store.getState().activeDesktopId).toBe("alice");
    expect(store.viewedDesktop()).toBeNull();
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    store.takeViewerIdentityKnown();
    await settle();
    // No way back (the window landed there): the first own desktop.
    expect(store.getState().activeDesktopId).toBe("home");
    expect(store.viewedDesktop()).toBeNull();
    expect(last(socket.reports)).toEqual(moveReport("home", ""));
    expect(api.calls.filter((call) => call === "fetchOwnerPlacements:alice")).toEqual([]);
  });

  it("tells its own desktops from the ones it views, remembers the way back, and stops viewing onto it", async () => {
    const store = await viewerStore();
    expect(store.ownDesktops().map((desktop) => desktop.id)).toEqual(["home", "work"]);
    expect(store.viewedDesktop()).toBeNull();
    await store.switchDesktop("work");
    await store.switchDesktop("alice");
    expect(store.getState().activeDesktopId).toBe("alice");
    expect(store.viewedDesktop()?.id).toBe("alice");
    await store.stopViewing();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(store.viewedDesktop()).toBeNull();
  });

  it("views nothing until a heartbeat has said who the viewer is", async () => {
    api.desktops = [...api.desktops, alices];
    const store = await startedStore();
    await store.switchDesktop("alice");
    expect(store.viewedDesktop()).toBeNull();
    setOwnIdentityForTesting({
      owner: false,
      user_id: "user-alice-0001",
      email: "alice@example.com",
      participant: alice.key,
    });
    expect(store.viewedDesktop()).toBeNull();
    setOwnIdentityForTesting({ owner: true, user_id: null, email: null, participant: "owner" });
    expect(store.viewedDesktop()?.id).toBe("alice");
  });

  it("stops viewing onto its first own desktop when the way back is gone", async () => {
    const store = await viewerStore();
    await store.switchDesktop("work");
    await store.switchDesktop("alice");
    socket.deliver().onDesktopsUpdated([api.desktops[0], alices]);
    await store.stopViewing();
    expect(store.getState().activeDesktopId).toBe("home");
  });

  it("a switch onto one of its own ends the viewing without a way back", async () => {
    const store = await viewerStore();
    await store.switchDesktop("alice");
    await store.switchDesktop("home");
    expect(store.viewedDesktop()).toBeNull();
    await store.switchDesktop("alice");
    await store.stopViewing();
    expect(store.getState().activeDesktopId).toBe("home");
  });

  it("rings the owner of a desktop a connected client of somebody else is on, following the clients' moves", async () => {
    api.clients = [
      clientRecord("josh-laptop", { participant: VIEWER, active_desktop: "home" }),
      clientRecord("alice-laptop", { participant: alice.key, active_desktop: "alice" }),
      clientRecord("alice-phone", { participant: alice.key, active_desktop: "home", is_connected: false }),
    ];
    const store = await viewerStore();
    expect([...store.viewedOwnerKeys()]).toEqual([]);
    // Alice's laptop moves onto Home: the owner's desktop, so the owner is ringed.
    deliverDesktopNews("home", 1, null, "alice-laptop");
    expect([...store.viewedOwnerKeys()]).toEqual([josh.key]);
    // Josh's laptop moves onto Alice's desktop: Alice is ringed too.
    deliverDesktopNews("alice", 2, null, "josh-laptop");
    expect([...store.viewedOwnerKeys()].sort()).toEqual([alice.key, josh.key].sort());
    // A read of the clients overtakes the news heard.
    api.clients = api.clients.map((client) => ({
      ...client,
      active_desktop: client.participant === VIEWER ? "home" : "alice",
    }));
    await store.refreshClients();
    expect([...store.viewedOwnerKeys()]).toEqual([]);
  });

  it("reads the clients again on a move by one it does not know, and when who is here changes", async () => {
    api.clients = [clientRecord("josh-laptop", { participant: VIEWER, active_desktop: "home" })];
    const store = await viewerStore();
    // Alice's phone connected after this page loaded and moved onto Home: its record is read, so the owner is ringed.
    api.clients = [...api.clients, clientRecord("alice-phone", { participant: alice.key, active_desktop: "home" })];
    deliverDesktopNews("home", 1, null, "alice-phone");
    await settle();
    expect([...store.viewedOwnerKeys()]).toEqual([josh.key]);
    // Alice left: the presence push reads the clients again, and her phone is no longer connected.
    api.clients = api.clients.map((client) =>
      client.id === "alice-phone" ? { ...client, is_connected: false } : client,
    );
    socket.deliver().onPresenceUpdated([]);
    await settle();
    expect([...store.viewedOwnerKeys()]).toEqual([]);
  });

  it("lets go of a ring when the clients listing changes under it: a viewing window closed", async () => {
    api.clients = [
      clientRecord("josh-laptop", { participant: VIEWER, active_desktop: "home" }),
      clientRecord("alice-laptop", { participant: alice.key, active_desktop: "home" }),
      clientRecord("alice-phone", { participant: alice.key, active_desktop: "alice" }),
    ];
    const store = await viewerStore();
    expect([...store.viewedOwnerKeys()]).toEqual([josh.key]);
    // Alice closes the laptop window that looked at Home while her phone keeps her connected: no presence change,
    // but the shell says the clients changed, and the read shows the laptop gone.
    api.clients = api.clients.map((client) =>
      client.id === "alice-laptop" ? { ...client, is_connected: false } : client,
    );
    socket.deliver().onClientsUpdated();
    await settle();
    expect([...store.viewedOwnerKeys()]).toEqual([]);
  });

  it("refuses a click on the agent while viewing, asking the chrome for nothing for the owner's pulled-out chat", async () => {
    api.apps = [appRecord("docs"), chatLikeAppRecord("chat")];
    api.desktops = [
      ...api.desktops,
      desktopRecord("alice", {
        owner: "user:user-alice-0001",
        windows: [windowRecord("win-chat", "chat", "/?chat=agent-2", { is_pinned: true })],
      }),
    ];
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    api.ownerLayoutClientId = "alice-laptop";
    api.writeLayout("alice", "alice-laptop", {
      updated_at: "2026-10-29T00:00:00Z",
      placements: [placementRecord("win-chat", { is_detached: true })],
    });
    const { store, calls } = makePopOutStore();
    await store.start(NO_LINK);
    store.setCanPopOut(true);
    socket.deliver().onRosterUpdated([josh, alice]);
    await store.switchDesktop("alice");
    const callsBefore = api.calls.length;

    expect(await store.openAgentChat()).toBe(false);
    expect(calls).toEqual([]);
    expect(api.calls.slice(callsBefore)).toEqual([]);
    expect(notices()).toEqual([STOP_VIEWING_FIRST_NOTICE]);
  });

  it("answers a page's Ask an agent while viewing with the refusal for its caller to tell, launching and toasting nothing", async () => {
    api.apps = [
      chatLikeAppRecord("chat", {
        launch_paths: [...chatLikeAppRecord("chat").launch_paths, appChatLaunchPathRecord()],
      }),
      appRecord("docs"),
    ];
    const store = await viewerStore();
    api.desktops = api.desktops.map((desktop) =>
      desktop.id === "alice" ? { ...desktop, windows: [windowRecord("win-a", "docs", "/a")] } : desktop,
    );
    socket.deliver().onDesktopsUpdated(api.desktops);
    await store.switchDesktop("alice");
    const callsBefore = api.calls.length;

    // An ask from a window of the viewed desktop, which would run the ask launch path, and one with no window,
    // which would run the primary text action.
    for (const windowId of ["win-a", null]) {
      expect(await store.askAgent("Fix this.", windowId)).toEqual({
        isOpened: false,
        failure: { message: `${STOP_VIEWING_FIRST_NOTICE}.`, details: null, isHelpOwed: false },
      });
    }
    expect(api.calls.slice(callsBefore)).toEqual([]);
    expect(notices()).toEqual([]);
  });

  it("refuses every change to a viewed desktop with one note, and reloads the owner's layout on every poll", async () => {
    const shortcut = shortcutRecord("docs", { column: 0, row: 0 });
    const withWindows = desktopRecord("alice", {
      owner: "user:user-alice-0001",
      windows: [windowRecord("win-a", "docs", "/a"), windowRecord("win-b", "docs", "/b")],
    });
    api.desktops = [...api.desktops, withWindows];
    api.shortcuts = { [OWNER_KEY]: [], "user:user-alice-0001": [shortcut] };
    setOwnIdentityForTesting({
      owner: true,
      user_id: "user-josh-0001",
      email: "josh@example.com",
      participant: VIEWER,
    });
    api.ownerLayoutClientId = "alice-laptop";
    const owners = {
      updated_at: "2026-10-29T00:00:00Z",
      placements: [placementRecord("win-a"), placementRecord("win-b")],
    };
    api.writeLayout("alice", "alice-laptop", owners);
    const store = await startedStore();
    socket.deliver().onRosterUpdated([josh, alice]);
    socket.deliver().onBubble({
      speaker: alice.key,
      chat_id: "agent-2",
      chat_title: "Lounge",
      text: "@Josh hi",
      message_id: "m-1",
      mentions: [VIEWER],
      kind: "message",
    });
    await store.switchDesktop("alice");
    const callsBefore = api.calls.length;

    // Every way of changing the desktop is a no-op: nothing reaches the shell, the owner's layout stands.
    store.raiseWindow("win-a");
    store.minimizeWindow("win-b");
    store.restoreWindow("win-b");
    store.setWindowState("win-a", "MAXIMIZED");
    store.toggleFullscreen("win-a");
    await store.closeWindow("win-a");
    await store.closeOrMinimizeWindow("win-b");
    await store.setDesktopWallpaper("alice", null);
    await store.setDesktopTheme("alice", null);
    await store.runShortcut(shortcut);
    await store.removeShortcut("docs", "new");
    await store.addShortcut("notes", "new", "focus");
    await store.setShortcut({ ...shortcut, mode: "new" });
    expect(await store.launchAt("docs", "new", {}, { kind: "new" })).toBeNull();
    expect(await store.openAppChat("win-a")).toBe(false);
    expect(await store.navigateOwnWindow("win-a", "/elsewhere")).toBe(false);
    expect(await store.reportLocation("win-a", "/elsewhere", "Elsewhere")).toBe(false);
    store.openBubble(alice.key);
    store.openOverview();
    expect(store.isOverviewOpen()).toBe(false);
    expect(api.calls.slice(callsBefore)).toEqual([]);
    expect(activePlacements(store.getState())).toEqual(owners.placements);
    expect(store.getState().shortcutsByPerson).toEqual({ [OWNER_KEY]: [], "user:user-alice-0001": [shortcut] });
    expect(store.getBubbles().map((bubble) => bubble.speaker)).toEqual([alice.key]);
    // One note for the lot, not one per refusal.
    expect(notices()).toEqual([STOP_VIEWING_FIRST_NOTICE]);

    // A change that slipped past the guards is undone by the next read of the owner's layout, even one whose
    // stamp has not moved.
    store.dispatch({ type: "window_raised", windowId: "win-a" });
    expect(activeFocusedWindowId(store.getState())).toBe("win-a");
    socket.deliver().onPlacementsUpdated({ desktopId: "alice", clientId: "alice-laptop", saveId: "save-same" });
    await settle();
    expect(activeFocusedWindowId(store.getState())).toBe("win-b");
    expect(activePlacements(store.getState())).toEqual(owners.placements);

    // Back on an own desktop every verb works again.
    await store.stopViewing();
    store.raiseWindow("win-2");
    expect(activeFocusedWindowId(store.getState())).toBe("win-2");
  });

  it("lands on the way back when the viewed desktop is deleted, the letterbox and the overview cleared", async () => {
    api.ownerLayoutClientId = "alice-laptop";
    api.ownerViewport = { width: 2000, height: 1600 };
    api.writeLayout("alice", "alice-laptop", { updated_at: "2026-10-29T00:00:00Z", placements: [] });
    const store = await viewerStore();
    await store.switchDesktop("work");
    await store.switchDesktop("alice");
    expect(store.viewingLetterbox()).not.toBeNull();
    // Alice deletes her desktop: the first desktop listed is Home, but the window goes back where it came from.
    socket.deliver().onDesktopsUpdated([api.desktops[0], api.desktops[1]]);
    await settle();
    expect(store.getState().activeDesktopId).toBe("work");
    expect(store.viewedDesktop()).toBeNull();
    expect(store.viewingLetterbox()).toBeNull();
    expect(store.isOverviewOpen()).toBe(false);
    expect(last(socket.reports)).toEqual(moveReport("work", ""));
    expect(api.calls[api.calls.length - 1]).toBe("fetchPlacements:work");
    // With the way back gone too, the first own desktop is where the window lands.
    socket.deliver().onDesktopsUpdated([...api.desktops.slice(0, 2), alices]);
    await store.switchDesktop("alice");
    socket.deliver().onDesktopsUpdated([api.desktops[0]]);
    await settle();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(store.viewedDesktop()).toBeNull();
  });

  it("a visitor with no desktop left arrives again when the viewed one is deleted, and lands on the seeded one", async () => {
    api.desktops = [api.desktops[0], alices, bobs];
    setOwnIdentityForTesting({
      owner: false,
      user_id: "user-alice-0001",
      email: "alice@example.com",
      participant: alice.key,
    });
    api.clients = [clientRecord(CLIENT, { participant: alice.key, active_desktop: "home" })];
    const store = await startedStore();
    expect(store.viewedDesktop()?.id).toBe("home");
    // Home and Alice's own desktop go at once: the way back and her own are both gone, and the first desktop listed
    // is Bob's; the shell seeds her another on her arrival, which is where she lands.
    api.arrival = { created_desktop: desktopRecord("alice-2", { owner: alice.key }), replaced_desktop_name: "alice" };
    socket.deliver().onDesktopsUpdated([bobs]);
    await settle();
    expect(api.calls.filter((call) => call === "arrive")).toHaveLength(2);
    expect(store.getState().activeDesktopId).toBe("alice-2");
    expect(store.viewedDesktop()).toBeNull();
    expect(store.getReplacedDesktop()?.replacedName).toBe("alice");
    expect(last(socket.reports)).toEqual(moveReport("alice-2", ""));
  });

  it("stop viewing with no desktop of its own arrives again and lands on the seeded one", async () => {
    visitorWithNoDesktopOfHerOwn();
    const store = await startedStore();
    expect(store.viewedDesktop()?.id).toBe("home");
    api.arrival = { created_desktop: desktopRecord("alice-2", { owner: alice.key }), replaced_desktop_name: null };
    await store.stopViewing();
    expect(store.getState().activeDesktopId).toBe("alice-2");
    expect(store.viewedDesktop()).toBeNull();
  });

  it("stop viewing that the shell answers with the viewed desktop says there is nowhere else to go", async () => {
    visitorWithNoDesktopOfHerOwn();
    api.clients = [clientRecord(CLIENT, { participant: alice.key, active_desktop: "home" })];
    const store = await startedStore();
    expect(store.viewedDesktop()?.id).toBe("home");

    await store.stopViewing();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(notices()).toEqual([STOP_VIEWING_NOWHERE_NOTICE]);
  });

  it("stop viewing that cannot reach the shell says so, and leaves when pressed again once the shell answers", async () => {
    visitorWithNoDesktopOfHerOwn();
    const store = await startedStore();
    expect(store.viewedDesktop()?.id).toBe("home");
    api.refusal = "the shell is down";

    await store.stopViewing();
    expect(store.getState().activeDesktopId).toBe("home");
    expect(notices()).toEqual([STOP_VIEWING_UNANSWERED_NOTICE]);

    api.refusal = null;
    api.arrival = { created_desktop: desktopRecord("alice-2", { owner: alice.key }), replaced_desktop_name: null };
    await store.stopViewing();
    expect(store.getState().activeDesktopId).toBe("alice-2");
    expect(store.viewedDesktop()).toBeNull();
  });

  it("stop viewing that finds nowhere to go after the window already moved off says nothing", async () => {
    visitorWithNoDesktopOfHerOwn();
    api.clients = [clientRecord(CLIENT, { participant: alice.key, active_desktop: "home" })];
    const store = await startedStore();
    expect(store.viewedDesktop()?.id).toBe("home");
    let answerArrival: () => void = () => undefined;
    const arrivalAnswered = new Promise<void>((resolve) => {
      answerArrival = resolve;
    });
    const arrive = api.arrive.bind(api);
    api.arrive = async () => {
      await arrivalAnswered;
      return arrive();
    };

    const stopping = store.stopViewing();
    await store.switchDesktop("bob");
    answerArrival();
    await stopping;
    expect(store.getState().activeDesktopId).toBe("bob");
    expect(notices()).toEqual([]);
  });

  it("closes an overview opened before the heartbeat said the desktop is somebody else's", async () => {
    api.desktops = [...api.desktops, alices];
    const store = await startedStore();
    await store.switchDesktop("alice");
    store.openOverview();
    expect(store.isOverviewOpen()).toBe(true);
    setOwnIdentityForTesting({ owner: true, user_id: null, email: null, participant: "owner" });
    store.takeViewerIdentityKnown();
    await settle();
    expect(store.viewedDesktop()?.id).toBe("alice");
    expect(store.isOverviewOpen()).toBe(false);
    store.toggleOverview();
    expect(store.isOverviewOpen()).toBe(false);
  });

  it("keeps a move heard while the clients were being read, which is newer than the listing", async () => {
    api.clients = [
      clientRecord("josh-laptop", { participant: VIEWER, active_desktop: "home" }),
      clientRecord("alice-laptop", { participant: alice.key, active_desktop: "home" }),
    ];
    const store = await viewerStore();
    expect([...store.viewedOwnerKeys()]).toEqual([josh.key]);
    // A presence change starts a read; Alice moves home while it is held open, so the listing it answers is older
    // than her move.
    const answer = api.holdReads();
    socket.deliver().onPresenceUpdated([]);
    deliverDesktopNews("alice", 1, null, "alice-laptop");
    expect([...store.viewedOwnerKeys()]).toEqual([]);
    answer();
    await settle();
    expect([...store.viewedOwnerKeys()]).toEqual([]);
  });
});

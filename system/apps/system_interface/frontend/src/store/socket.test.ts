// @vitest-environment jsdom
/**
 * The shell socket over a stub WebSocket: what reaches the handlers from each message type (and
 * what does not: another client's op, an unknown op, the tabbed shell's messages, a malformed
 * frame), the client-state report, the reconnect after a close, and the revival a page coming back into sight
 * asks for.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { presentUserRecord } from "../testing/records";
import { WireShapeError } from "../model/records";
import { isSessionExpired, resetSessionWatchForTesting, startSessionWatch } from "../model/sessionExpiry";
import { LIVENESS_DEADLINE_MS, ShellSocket } from "./socket";
import type { SocketHandlers } from "./socket";

class StubWebSocket {
  static readonly OPEN = 1;
  static readonly instances: StubWebSocket[] = [];
  readyState = 0;
  readonly sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(readonly url: string) {
    StubWebSocket.instances.push(this);
  }

  open(): void {
    this.readyState = StubWebSocket.OPEN;
    this.onopen?.();
  }

  receive(data: unknown): void {
    this.onmessage?.({ data: typeof data === "string" ? data : JSON.stringify(data) } as MessageEvent);
  }

  close(): void {
    this.readyState = 3;
    this.onclose?.({ code: 1006, reason: "", wasClean: false } as CloseEvent);
  }

  send(data: string): void {
    this.sent.push(data);
  }
}

let handlers: SocketHandlers;
let socket: ShellSocket;

function current(): StubWebSocket {
  const instance = StubWebSocket.instances[StubWebSocket.instances.length - 1];
  if (instance === undefined) throw new Error("no socket opened");
  return instance;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(console, "info").mockImplementation(() => undefined);
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  StubWebSocket.instances.length = 0;
  vi.stubGlobal("WebSocket", StubWebSocket);
  handlers = {
    onAppsUpdated: vi.fn(),
    onDesktopsUpdated: vi.fn(),
    onPlacementsUpdated: vi.fn(),
    onActiveDesktopChanged: vi.fn(),
    onClientEntriesChanged: vi.fn(),
    onAvatarStatus: vi.fn(),
    onAvatarSelectionChanged: vi.fn(),
    onUpdateNoticeChanged: vi.fn(),
    onThemesChanged: vi.fn(),
    onKeybindingsChanged: vi.fn(),
    onLayoutOp: vi.fn(),
    onPresenceUpdated: vi.fn(),
    onRosterUpdated: vi.fn(),
    onClientsUpdated: vi.fn(),
    onChatsActivity: vi.fn(),
    onResourceGaugeChanged: vi.fn(),
    onBubble: vi.fn(),
    onConnected: vi.fn(),
    onLiveConfirmed: vi.fn(),
  };
  socket = new ShellSocket("client-1");
  socket.connect(handlers);
});

afterEach(() => {
  resetSessionWatchForTesting();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("ShellSocket", () => {
  it("opens the shell's socket, says so once open, and reports the client state only while open", () => {
    expect(current().url).toMatch(/^ws:\/\/.+\/api\/ws$/);
    socket.reportClientState({
      activeDesktop: "home",
      previousDesktop: "",
      reportId: "report-1",
      isFollowing: false,
      pageId: "page-00000000000000aa",
      revision: 0,
    });
    expect(current().sent).toEqual([]);
    current().open();
    expect(handlers.onConnected).toHaveBeenCalledTimes(1);
    socket.reportClientState({
      activeDesktop: "home",
      previousDesktop: "work",
      reportId: "report-2",
      isFollowing: false,
      pageId: "page-00000000000000aa",
      revision: 3,
    });
    socket.reportClientState({
      activeDesktop: "work",
      previousDesktop: "",
      reportId: null,
      isFollowing: true,
      pageId: "page-00000000000000aa",
      revision: null,
    });
    expect(current().sent.map((raw) => JSON.parse(raw) as unknown)).toEqual([
      {
        type: "client_state",
        client_id: "client-1",
        active_desktop: "home",
        previous_desktop: "work",
        report_id: "report-2",
        is_following: false,
        page_id: "page-00000000000000aa",
        revision: 3,
      },
      {
        type: "client_state",
        client_id: "client-1",
        active_desktop: "work",
        previous_desktop: "",
        report_id: null,
        is_following: true,
        page_id: "page-00000000000000aa",
        revision: null,
      },
    ]);
  });

  it("hands each desktop message to its handler with the fields coerced", () => {
    current().open();
    current().receive({ type: "apps_updated", apps: [] });
    current().receive({ type: "desktops_updated", desktops: [] });
    current().receive({ type: "placements_updated", desktop_id: "home", client_id: "client-1", save_id: "s-1" });
    current().receive({ type: "active_desktop_changed", client_id: "client-1" });
    current().receive({
      type: "active_desktop_changed",
      client_id: "client-1",
      desktop_id: "work",
      revision: 7,
      report_id: "report-9",
    });
    current().receive({
      type: "client_entries_changed",
      client_id: "client-1",
      entries: { docs: { mode: "floating", style: "plain", position: { x: 0.5, y: 0.5 } } },
    });
    expect(handlers.onClientEntriesChanged).toHaveBeenCalledWith({
      clientId: "client-1",
      entries: { docs: { mode: "floating", style: "plain", position: { x: 0.5, y: 0.5 }, is_window_shown: true } },
    });
    const bob = presentUserRecord("user-bob-4471", { display_name: "Bob" });
    current().receive({ type: "presence_updated", users: [bob] });
    current().receive({ type: "clients_updated" });
    expect(handlers.onAppsUpdated).toHaveBeenCalledWith([]);
    expect(handlers.onDesktopsUpdated).toHaveBeenCalledWith([]);
    expect(handlers.onPresenceUpdated).toHaveBeenCalledWith([bob]);
    expect(handlers.onClientsUpdated).toHaveBeenCalledTimes(1);
    expect(handlers.onPlacementsUpdated).toHaveBeenCalledWith({
      desktopId: "home",
      clientId: "client-1",
      saveId: "s-1",
    });
    expect(handlers.onActiveDesktopChanged).toHaveBeenCalledWith({
      clientId: "client-1",
      desktopId: "",
      revision: 0,
      reportId: null,
    });
    expect(handlers.onActiveDesktopChanged).toHaveBeenCalledWith({
      clientId: "client-1",
      desktopId: "work",
      revision: 7,
      reportId: "report-9",
    });
    current().receive({ type: "avatar_status", mood: "working", is_stale: false });
    expect(handlers.onAvatarStatus).toHaveBeenCalledWith({ mood: "working", is_stale: false });
    current().receive({ type: "avatar_selection_changed", design: "jelly-cat" });
    expect(handlers.onAvatarSelectionChanged).toHaveBeenCalledWith("jelly-cat");
    // A selection naming no design is refused like any other malformed message, not dropped in silence.
    expect(() => current().receive({ type: "avatar_selection_changed", design: 7 })).toThrow(WireShapeError);
    expect(handlers.onAvatarSelectionChanged).toHaveBeenCalledTimes(1);
  });

  it("delivers the update notice as the shell holds it, and null once the record is cleared", () => {
    current().open();
    const notice = {
      merge_sha: "abc1234",
      applied_at: 1_780_000_000,
      driven_by: "mngr/update-widgets",
      apps: ["chat"],
      programs: ["chat"],
      needs_system_services_restart: false,
      progress: null,
      outcome: "Rolled back to the previous version.",
    };
    current().receive({ type: "update_notice_changed", notice });
    expect(handlers.onUpdateNoticeChanged).toHaveBeenCalledWith(notice);
    current().receive({ type: "update_notice_changed", notice: null });
    expect(handlers.onUpdateNoticeChanged).toHaveBeenLastCalledWith(null);
    // A record missing what the banner reads is refused rather than shown half-empty.
    expect(() => current().receive({ type: "update_notice_changed", notice: { apps: ["chat"] } })).toThrow(
      WireShapeError,
    );
    expect(handlers.onUpdateNoticeChanged).toHaveBeenCalledTimes(2);
  });

  it("hands the pushed resource gauge to its handler as it came", () => {
    current().open();
    const view = { settings: { visibility: "always" }, alerts: [] };
    current().receive({ type: "resource_gauge_changed", view });
    expect(handlers.onResourceGaugeChanged).toHaveBeenCalledWith(view);
  });

  it("delivers the theme catalog the shell pushes, leaving out a malformed theme", () => {
    current().open();
    current().receive({
      type: "themes_changed",
      catalog: {
        default: "mac-classic",
        themes: [{ id: "mac-classic", name: "Classic Mac", available: true, revision: "r1" }, { name: "no id" }],
      },
    });
    const [catalog] = vi.mocked(handlers.onThemesChanged).mock.calls[0];
    expect(catalog.default).toBe("mac-classic");
    expect(catalog.themes.map((theme) => [theme.id, theme.name, theme.available, theme.revision])).toEqual([
      ["mac-classic", "Classic Mac", true, "r1"],
    ]);
  });

  it("delivers a layout op for this client or for everyone, and drops another client's or an unknown op", () => {
    current().open();
    current().receive({ type: "layout_op", op: "refresh", args: { window: "win-1" }, target_client_id: "client-1" });
    current().receive({ type: "layout_op", op: "reload_system_interface", args: {}, requester: "chat:agent-1" });
    current().receive({ type: "layout_op", op: "refresh", args: { window: "win-2" }, target_client_id: "client-2" });
    current().receive({ type: "layout_op", op: "minimize", args: { window: "win-1" } });
    current().receive({ type: "layout_op", op: "refresh", args: null });
    current().receive({ type: "layout_op", op: "show", args: { window: "win-1" }, target_client_id: "client-1" });
    current().receive({ type: "layout_op", op: "open", args: { window: "win-3" }, target_client_id: "client-1" });
    expect(vi.mocked(handlers.onLayoutOp).mock.calls.map((call) => call[0])).toEqual([
      { op: "refresh", args: { window: "win-1" }, requester: "" },
      { op: "reload_system_interface", args: {}, requester: "chat:agent-1" },
      { op: "refresh", args: {}, requester: "" },
      { op: "show", args: { window: "win-1" }, requester: "" },
      { op: "open", args: { window: "win-3" }, requester: "" },
    ]);
  });

  it("ignores the tabbed shell's messages and a malformed frame", () => {
    current().open();
    current().receive({ type: "layout_updated", view: "everything" });
    current().receive({ type: "projects_updated", projects: [] });
    current().receive("{not json");
    for (const handler of Object.values(handlers))
      expect(handler).toHaveBeenCalledTimes(handler === handlers.onConnected ? 1 : 0);
  });

  it("reconnects after a close, on a fresh socket, and says so again once it opens", () => {
    current().open();
    const first = current();
    first.close();
    expect(StubWebSocket.instances).toHaveLength(1);
    vi.runOnlyPendingTimers();
    expect(StubWebSocket.instances).toHaveLength(2);
    expect(current()).not.toBe(first);
    current().open();
    expect(handlers.onConnected).toHaveBeenCalledTimes(2);
  });

  it("reopens a dropped socket at once when revived, without waiting out its backoff, and only once", () => {
    current().open();
    current().close();
    expect(StubWebSocket.instances).toHaveLength(1);
    socket.reviveNow();
    expect(StubWebSocket.instances).toHaveLength(2);
    // The backoff's own retry was called off, so it opens no second socket beside this one.
    vi.runOnlyPendingTimers();
    expect(StubWebSocket.instances).toHaveLength(2);
  });

  it("starts the backoff over when revived, so a revival that fails retries at the base delay", () => {
    current().open();
    // Five failed retries push the next one out to about 30 s.
    for (let attempt = 0; attempt < 5; attempt += 1) {
      current().close();
      vi.runOnlyPendingTimers();
    }
    socket.reviveNow();
    const revived = current();
    revived.close();
    vi.advanceTimersByTime(1200);
    expect(current()).not.toBe(revived);
  });

  it("replaces a socket still connecting when revived, and the one it replaced has no say after", () => {
    const hung = current();
    socket.reviveNow();
    const fresh = current();
    expect(fresh).not.toBe(hung);
    expect(hung.readyState).toBe(3);
    // The replaced socket's late events reach nothing: no reconnect is scheduled beside the fresh socket.
    hung.onclose?.({ code: 1006, reason: "", wasClean: false } as CloseEvent);
    vi.runOnlyPendingTimers();
    expect(StubWebSocket.instances).toHaveLength(2);
    fresh.open();
    expect(handlers.onConnected).toHaveBeenCalledTimes(1);
  });

  it("asks an open socket to answer when revived, and keeps it when it does", () => {
    current().open();
    socket.reviveNow();
    expect(current().sent.map((frame) => JSON.parse(frame) as { type: string })).toContainEqual({ type: "ping" });
    current().receive({ type: "pong" });
    expect(handlers.onLiveConfirmed).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(LIVENESS_DEADLINE_MS * 2);
    expect(StubWebSocket.instances).toHaveLength(1);
  });

  it("replaces an open socket that does not answer in time, as one the network dropped would", () => {
    current().open();
    const silent = current();
    socket.reviveNow();
    vi.advanceTimersByTime(LIVENESS_DEADLINE_MS - 1);
    expect(StubWebSocket.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(StubWebSocket.instances).toHaveLength(2);
    expect(silent.readyState).toBe(3);
    expect(handlers.onLiveConfirmed).not.toHaveBeenCalled();
    current().open();
    expect(handlers.onConnected).toHaveBeenCalledTimes(2);
  });

  it("tells the session watch of attempts that fail in a row, and of the one that opens", async () => {
    const probe = vi.fn(async () => "signed-out" as const);
    startSessionWatch({ probe, now: () => 0, onChange: () => undefined });
    // The gateway refusing the upgrade reaches the page as an error and a close, with nothing ever open.
    current().onerror?.();
    expect(probe).not.toHaveBeenCalled();
    vi.runOnlyPendingTimers();
    current().onerror?.();
    expect(probe).toHaveBeenCalledTimes(1);
    await Promise.resolve();
    await Promise.resolve();
    expect(isSessionExpired()).toBe(true);
    vi.runOnlyPendingTimers();
    current().open();
    expect(isSessionExpired()).toBe(false);
  });

  it("does not count a socket it replaced itself as a failed attempt", () => {
    const probe = vi.fn(async () => "signed-out" as const);
    startSessionWatch({ probe, now: () => 0, onChange: () => undefined });
    socket.reviveNow();
    socket.reviveNow();
    socket.reviveNow();
    expect(probe).not.toHaveBeenCalled();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { placementOf } from "../geometry/stack";
import { ONBOARDING_CHECKLIST_MESSAGE_TYPE } from "../model/tourCards";
import { activeFocusedWindowId } from "../reducers/desktopState";
import { FakeDesktopApi, FakeDesktopSocket, settle } from "../testing/fakeShell";
import {
  appRecord,
  chatLikeAppRecord,
  desktopRecord,
  placementRecord,
  themeMetricsRecord,
  windowRecord,
} from "../testing/records";
import { DesktopStore } from "./DesktopStore";
import { onboardingChecklistFrame, runTourAction } from "./tourActions";

const CLIENT = "client-1";
const NO_LINK = { desktopId: null, open: null, launch: null };

let api: FakeDesktopApi;
let store: DesktopStore;

/** A store over what ``api`` holds now, started. */
async function startedStore(): Promise<DesktopStore> {
  const started = new DesktopStore({
    clientId: CLIENT,
    api,
    socket: new FakeDesktopSocket(),
    metrics: themeMetricsRecord(),
    modes: { isPhone: false, isTouch: false },
    redraw: () => undefined,
    reloadInterface: () => undefined,
  });
  await started.start(NO_LINK);
  return started;
}

/** A started store whose home desktop holds a docs window on top, the avatar's pinned window (buddy's, win-9)
 *  minimized under it, and a window of the app that lists the onboarding items (win-5), also minimized. */
beforeEach(async () => {
  vi.useFakeTimers();
  api = new FakeDesktopApi();
  api.apps = [
    appRecord("docs"),
    chatLikeAppRecord("buddy"),
    appRecord("items", {
      message_handlers: [{ type: ONBOARDING_CHECKLIST_MESSAGE_TYPE, path: null, show: "/" }],
    }),
  ];
  api.desktops = [
    desktopRecord("home", {
      windows: [
        windowRecord("win-1", "docs", "/a"),
        windowRecord("win-5", "items", "/"),
        windowRecord("win-9", "buddy", "/", { is_pinned: true, scope: "independent" }),
      ],
    }),
  ];
  api.writeLayout("home", CLIENT, { updated_at: null, placements: [placementRecord("win-1")] });
  store = await startedStore();
  store.setBackdropSize({ width: 1000, height: 800 });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("what the shell does for the tour", () => {
  it("brings the avatar's window forward, restoring it when it is minimized", () => {
    expect(placementOf(store.getState().layout, "win-9").is_minimized).toBe(true);

    runTourAction(store, "show-avatar-window");

    expect(placementOf(store.getState().layout, "win-9").is_minimized).toBe(false);
    expect(activeFocusedWindowId(store.getState())).toBe("win-9");
  });

  it("opens the onboarding checklist by its message's type, at the desktop's bottom-left and in front", async () => {
    api.relayDeliveries = [{ app: "items", window_id: "win-5", shown: "opened", has_no_desktop_window: false }];
    const docsBefore = placementOf(store.getState().layout, "win-1");

    runTourAction(store, "show-onboarding-checklist");
    await settle();

    expect(api.relayedMessages).toEqual([
      { type: "onboarding:show-checklist", clientId: CLIENT, payload: {}, sender: "system_interface" },
    ]);
    const placed = placementOf(store.getState().layout, "win-5");
    expect(placed.frame).toEqual(onboardingChecklistFrame({ width: 1000, height: 800 }));
    // 260 pixels wide, 16 from the backdrop's left and bottom edges.
    expect(placed.frame.x * 1000).toBeCloseTo(16);
    expect(placed.frame.width * 1000).toBeCloseTo(260);
    expect((placed.frame.y + placed.frame.height) * 800).toBeCloseTo(784);
    expect(placed.is_minimized).toBe(false);
    expect(activeFocusedWindowId(store.getState())).toBe("win-5");
    expect(placementOf(store.getState().layout, "win-1")).toEqual(docsBefore);
  });

  it("leaves a checklist window that is already open where the person has it, raised", async () => {
    const placed = { x: 0.4, y: 0.1, width: 0.3, height: 0.3 };
    store.setWindowFrame("win-5", placed);
    await store.flushPendingSave();
    api.relayDeliveries = [{ app: "items", window_id: "win-5", shown: "raised", has_no_desktop_window: false }];

    runTourAction(store, "show-onboarding-checklist");
    await settle();

    expect(placementOf(store.getState().layout, "win-5").frame).toEqual(placed);
  });

  it("puts a checklist window another client opened, which this one never placed, at the bottom-left too", async () => {
    api.relayDeliveries = [{ app: "items", window_id: "win-5", shown: "raised", has_no_desktop_window: false }];

    runTourAction(store, "show-onboarding-checklist");
    await settle();

    expect(placementOf(store.getState().layout, "win-5")).toMatchObject({
      frame: onboardingChecklistFrame({ width: 1000, height: 800 }),
      is_minimized: false,
    });
  });

  it("does nothing for the checklist when no app registered its message", async () => {
    api.apps = [appRecord("docs"), chatLikeAppRecord("buddy")];
    const bare = await startedStore();

    runTourAction(bare, "show-onboarding-checklist");
    await settle();

    expect(api.relayedMessages).toEqual([]);
  });
});

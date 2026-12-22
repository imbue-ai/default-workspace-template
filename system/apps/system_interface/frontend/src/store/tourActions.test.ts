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
import { runTourAction } from "./tourActions";
import { avatarVisitOf } from "./avatarVisitOf";
import type { AvatarVisit } from "../model/avatarVisit";

/** A visit over ``over``, where motion is welcome. */
function visitOf(over: DesktopStore): AvatarVisit {
  return avatarVisitOf(
    over,
    () => true,
    () => undefined,
  );
}

const CLIENT = "client-1";
const NO_LINK = { desktopId: null, open: null, launch: null };

let api: FakeDesktopApi;
let socket: FakeDesktopSocket;
let store: DesktopStore;

/** A store over what ``api`` holds now, started. */
async function startedStore(): Promise<DesktopStore> {
  socket = new FakeDesktopSocket();
  const started = new DesktopStore({
    clientId: CLIENT,
    api,
    socket,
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

    runTourAction(store, visitOf(store), "show-avatar-window");

    expect(placementOf(store.getState().layout, "win-9").is_minimized).toBe(false);
    expect(activeFocusedWindowId(store.getState())).toBe("win-9");
  });

  it("asks the app registered for the onboarding checklist's message to show it, and leaves its window to the shell", async () => {
    api.relayDeliveries = [{ app: "items", window_id: "win-5", has_no_desktop_window: false }];
    const layoutBefore = store.getState().layout;

    runTourAction(store, visitOf(store), "show-onboarding-checklist");
    await settle();

    expect(api.relayedMessages).toEqual([
      { type: "onboarding:show-checklist", clientId: CLIENT, payload: {}, sender: "system_interface" },
    ]);
    expect(api.relayedTypesStartingAppFirst).toEqual(["onboarding:show-checklist"]);
    expect(store.getState().layout).toEqual(layoutBefore);
  });

  it("does nothing for the checklist when no app registered its message", async () => {
    api.apps = [appRecord("docs"), chatLikeAppRecord("buddy")];
    const bare = await startedStore();

    runTourAction(bare, visitOf(bare), "show-onboarding-checklist");
    await settle();

    expect(api.relayedMessages).toEqual([]);
  });

  describe("introducing the onboarding checklist", () => {
    /** The shell's layout of this client with the checklist's window, win-5, restored in front, delivered as the
     *  shell's broadcast of it. */
    async function deliverChecklistShown(): Promise<void> {
      api.writeLayout("home", CLIENT, {
        updated_at: null,
        placements: [placementRecord("win-1"), placementRecord("win-5")],
      });
      socket.deliver().onPlacementsUpdated({ desktopId: "home", clientId: CLIENT, saveId: "save-shell" });
      await settle();
    }

    beforeEach(() => {
      api.relayDeliveries = [{ app: "items", window_id: "win-5", has_no_desktop_window: false }];
    });

    it("shows it as the tour's end does, and has the avatar visit its window as it comes on screen", async () => {
      const visit = visitOf(store);

      runTourAction(store, visit, "introduce-onboarding-checklist");
      await settle();
      expect(api.relayedMessages.map((message) => message.type)).toEqual(["onboarding:show-checklist"]);
      expect(visit.frame()).toBeNull();

      await deliverChecklistShown();
      expect(visit.frame()).toEqual({
        windowId: "win-5",
        window: "held",
        isAvatarAway: false,
        spin: null,
        line: null,
      });
    });

    it("has no visit for the checklist the tour's end shows", async () => {
      const visit = visitOf(store);

      runTourAction(store, visit, "show-onboarding-checklist");
      await settle();
      await deliverChecklistShown();

      expect(visit.frame()).toBeNull();
    });
  });
});

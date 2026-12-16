// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  IS_CHROME_ANCHOR_BOX_DELIVERED,
  IS_WORKSPACE_COLOR_DELIVERED,
  resetEmbedEndpointForTesting,
} from "@imbue/workspace-ui/src/embed";
import { FakeDesktopApi, FakeDesktopSocket } from "../testing/fakeShell";
import { themeMetricsRecord } from "../testing/records";
import { DesktopStore } from "./DesktopStore";
import { connectEmbedderToStore, immersiveBridge, locateChromeAnchor } from "./embedderBridge";

/** What the fake embedder says: a message from this page's parent, which at the top level is the page itself. */
function embedderSays(data: Record<string, unknown>): void {
  window.dispatchEvent(new MessageEvent("message", { data, source: window }));
}

/** Everything the page posted to its embedder (its parent, itself here) until the queue drains. */
async function postedToEmbedder(): Promise<unknown[]> {
  await vi.waitFor(() => expect(posted.length).toBeGreaterThan(0));
  return posted;
}

function newStore(): DesktopStore {
  return new DesktopStore({
    clientId: "client-1",
    api: new FakeDesktopApi(),
    socket: new FakeDesktopSocket(),
    metrics: themeMetricsRecord(),
    modes: { isPhone: false, isTouch: false },
    redraw: () => undefined,
    reloadInterface: () => undefined,
    immersive: immersiveBridge,
  });
}

let posted: unknown[];
let store: DesktopStore;
const record = (event: MessageEvent): void => {
  if (event.source !== window) posted.push(event.data);
};

beforeEach(() => {
  resetEmbedEndpointForTesting();
  posted = [];
  store = newStore();
  connectEmbedderToStore(store, true);
  window.addEventListener("message", record);
});

afterEach(() => {
  window.removeEventListener("message", record);
  resetEmbedEndpointForTesting();
});

describe("connectEmbedderToStore", () => {
  // The contract the pinned mngr ships may predate the message, and then drops it before the bridge sees it.
  it.runIf(IS_WORKSPACE_COLOR_DELIVERED)(
    "asks the shell to reread the workspace colour Imbue Studio says was picked",
    async () => {
      const fetched = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ is_started: true }));

      embedderSays({ type: "minds:workspace-color", hex: "#0B292B" });

      await vi.waitFor(() => expect(fetched).toHaveBeenCalled());
      const [url, init] = fetched.mock.calls[0];
      expect(String(url)).toMatch(/\/api\/workspace-color\/refresh$/);
      expect(JSON.parse(String(init?.body))).toEqual({ hex: "#0B292B" });
      fetched.mockRestore();
    },
  );

  it("takes the chrome's capabilities, immersive and Report a bug included, and ignores a chrome that names none", () => {
    expect(store.getIsEmbedderPresent()).toBe(false);
    embedderSays({
      type: "minds:embedder-capabilities",
      canPopOut: true,
      immersive: true,
      opensHelp: true,
      drawsContextMenus: true,
    });
    expect(store.getCanPopOut()).toBe(true);
    expect(store.getCanImmerse()).toBe(true);
    expect(store.getCanReportBug()).toBe(true);
    expect(store.getDrawsContextMenus()).toBe(true);
    expect(store.getIsEmbedderPresent()).toBe(true);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false });
    expect(store.getCanPopOut()).toBe(false);
    expect(store.getCanImmerse()).toBe(false);
    expect(store.getCanReportBug()).toBe(false);
    expect(store.getDrawsContextMenus()).toBe(false);
    // The announcement itself is what says a chrome is there, whatever it can do.
    expect(store.getIsEmbedderPresent()).toBe(true);
  });

  it("has a native menu from the start in a shell no chrome frames, and waits for the chrome's word in one framed", () => {
    expect(store.getDrawsContextMenus()).toBe(false);
    const unframed = newStore();
    connectEmbedderToStore(unframed, false);
    expect(unframed.getDrawsContextMenus()).toBe(true);
  });

  it("keeps whether the chrome opens its workspace settings, off until it says so", () => {
    expect(store.getOpensWorkspaceSettings()).toBe(false);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false, opensWorkspaceSettings: true });
    expect(store.getOpensWorkspaceSettings()).toBe(true);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false });
    expect(store.getOpensWorkspaceSettings()).toBe(false);
  });

  it("keeps whether the chrome draws coach marks on its own controls, off until it says so", () => {
    expect(store.getShowsCoachMarks()).toBe(false);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false, showsCoachMarks: true });
    expect(store.getShowsCoachMarks()).toBe(true);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false });
    expect(store.getShowsCoachMarks()).toBe(false);
  });

  it("keeps whether the chrome said it relays no provider sign-in, off until it says so", () => {
    expect(store.getDeclinesProviderRelay()).toBe(false);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false, declinesProviderRelay: true });
    expect(store.getDeclinesProviderRelay()).toBe(true);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false });
    expect(store.getDeclinesProviderRelay()).toBe(false);
  });

  // An older vendored contract drops the chrome's answers, so the shell asks nothing of the chrome then.
  it.runIf(IS_CHROME_ANCHOR_BOX_DELIVERED)(
    "asks where the chrome's controls are only of a chrome that says it answers, and keeps each answer",
    async () => {
      locateChromeAnchor(store, "help");
      embedderSays({ type: "minds:embedder-capabilities", canPopOut: false, locatesChromeAnchors: true });
      expect(store.getLocatesChromeAnchors()).toBe(true);
      locateChromeAnchor(store, "share");
      expect(await postedToEmbedder()).toEqual([{ type: "minds:locate-chrome-anchor", anchor: "share" }]);

      const box = { left: 1180, top: -36, width: 72, height: 28 };
      embedderSays({ type: "minds:chrome-anchor-box", anchor: "share", box });
      embedderSays({ type: "minds:chrome-anchor-box", anchor: "help", box: null });
      expect(store.getChromeAnchorBox("share")).toEqual(box);
      expect(store.getChromeAnchorBox("help")).toBeNull();
    },
  );

  it.runIf(!IS_CHROME_ANCHOR_BOX_DELIVERED)(
    "asks nothing of a chrome whose answers the vendored contract would drop",
    async () => {
      embedderSays({ type: "minds:embedder-capabilities", canPopOut: false, locatesChromeAnchors: true });
      expect(store.getLocatesChromeAnchors()).toBe(false);
      locateChromeAnchor(store, "share");
      immersiveBridge.requestImmersive("win-0123456789abcdef", false);
      // Posted in order: had the ask gone out, it would be first.
      expect(await postedToEmbedder()).toEqual([
        { type: "minds:immersive-request", windowId: "win-0123456789abcdef", on: false },
      ]);
    },
  );

  it("keeps whether the chrome said it grants the microphone on request, off until it says so", () => {
    expect(store.getGrantsMicrophoneOnRequest()).toBe(false);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false, grantsMicrophoneOnRequest: true });
    expect(store.getGrantsMicrophoneOnRequest()).toBe(true);
    embedderSays({ type: "minds:embedder-capabilities", canPopOut: false });
    expect(store.getGrantsMicrophoneOnRequest()).toBe(false);
  });

  it("lands the chrome's immersive changes in the store, an error as a notice, and drops a malformed one", () => {
    embedderSays({ type: "minds:immersive-changed", on: true, keyboardLocked: true });
    expect(store.getImmersive()).toEqual({ windowId: null, isKeyboardLocked: true });
    embedderSays({ type: "minds:immersive-changed", on: false, keyboardLocked: false, error: "fullscreen refused" });
    expect(store.getImmersive()).toBeNull();
    expect(store.toasts.current().map((toast) => toast.message)).toEqual([
      "Immersive mode could not start: fullscreen refused",
    ]);
    // The contract's validator drops a change with no lock word before any handler runs.
    embedderSays({ type: "minds:immersive-changed", on: true });
    expect(store.getImmersive()).toBeNull();
  });

  it("the bridge posts the immersive request as the contract spells it", async () => {
    immersiveBridge.requestImmersive("win-0123456789abcdef", true);
    expect(await postedToEmbedder()).toEqual([
      { type: "minds:immersive-request", windowId: "win-0123456789abcdef", on: true },
    ]);
  });
});

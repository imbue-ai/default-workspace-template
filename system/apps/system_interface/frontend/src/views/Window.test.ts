// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { recordingFailureConnection } from "../testing/failures";
import { appRecord, windowRecord } from "../testing/records";
import { Window } from "./Window";
import type { WindowAttrs } from "./Window";
import { STANDARD_CHROME } from "../model/themes";
import { STANDARD_WINDOW_SETTINGS } from "../model/records";

afterEach(unmountViews);

function render(overrides: Partial<WindowAttrs> = {}): HTMLElement {
  const attrs: WindowAttrs = {
    window: windowRecord("win-1", "docs", "/?doc=1", { title: "Plan" }),
    app: appRecord("docs"),
    title: "Plan",
    rect: { x: 50, y: 60, width: 640, height: 480 },
    state: "NORMAL",
    stackIndex: 1,
    isFocused: true,
    isMoving: false,
    isTouch: false,
    isOnViewedDesktop: false,
    isMenuOpen: false,
    hasAppChat: true,
    hasShare: false,
    sizeMenuTrigger: {},
    isShielded: false,
    stopped: null,
    failureConnection: recordingFailureConnection(),
    gone: null,
    immersive: null,
    onRaise: vi.fn(),
    onControl: vi.fn(),
    onToggleMaximize: vi.fn(),
    onClose: vi.fn(),
    chrome: STANDARD_CHROME,
    ...overrides,
  };
  const root = mountView(() => m(Window, attrs));
  return root.querySelector('[data-window-id="win-1"]') as HTMLElement;
}

/** The names of a rendered window's controls, in bar order. */
function controlNamesOf(element: HTMLElement): (string | null)[] {
  return [...element.querySelectorAll("[data-window-control]")].map((control) =>
    control.getAttribute("data-window-control"),
  );
}

describe("Window", () => {
  it("carries the contract's selectors, its rectangle, and its stacking order", () => {
    const element = render();
    expect(element.getAttribute("data-window-state")).toBe("NORMAL");
    expect(element.getAttribute("data-minimized")).toBe("false");
    expect(element.getAttribute("data-focused")).toBe("true");
    expect(element.style.left).toBe("50px");
    expect(element.style.width).toBe("640px");
    expect(element.style.zIndex).toBe("4");
    expect(element.querySelector("[data-drag-handle]")).not.toBeNull();
    expect(element.querySelector("[data-window-content]")).not.toBeNull();
    expect(element.querySelectorAll("[data-resize-edge]")).toHaveLength(8);
    expect(element.querySelector(".window-title")?.textContent).toBe("Plan");
    expect(element.getAttribute("data-pinned")).toBe("false");
    expect(element.querySelector('[data-window-control="close"]')).not.toBeNull();
  });

  it("says which title bar it wears, and under the compact one that cannot maximize still resizes", () => {
    expect(render().getAttribute("data-title-bar")).toBe("standard");
    expect(render({ app: undefined }).getAttribute("data-title-bar")).toBe("standard");
    unmountViews();

    const onToggleMaximize = vi.fn();
    const element = render({
      app: appRecord("checklist", {
        window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "compact", can_maximize: false },
      }),
      hasShare: true,
      onToggleMaximize,
    });
    expect(element.getAttribute("data-title-bar")).toBe("compact");
    expect(controlNamesOf(element)).toEqual(["minimize", "close"]);
    expect(element.querySelector("[data-drag-handle]")).not.toBeNull();
    expect(element.querySelectorAll("[data-resize-edge]")).toHaveLength(8);
    element.querySelector("[data-drag-handle]")?.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    expect(onToggleMaximize).not.toHaveBeenCalled();
  });

  it("says it wears a preview frame's title bar", () => {
    const element = render({
      app: appRecord("inbox-sketch", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "preview" } }),
    });
    expect(element.getAttribute("data-title-bar")).toBe("preview");
    expect(element.querySelector("[data-preview-outline]")).not.toBeNull();
  });

  it("a pinned window is marked and keeps its close control", () => {
    const element = render({ window: windowRecord("win-1", "docs", "/", { is_pinned: true }) });
    expect(element.getAttribute("data-pinned")).toBe("true");
    expect(element.querySelector('[data-window-control="close"]')).not.toBeNull();
    expect(element.querySelector('[data-window-control="minimize"]')).not.toBeNull();
  });

  it("keeps the resize handles outside the clipped frame, so they can overhang its edge", () => {
    const element = render();
    const frame = element.querySelector("[data-window-frame]") as HTMLElement;
    expect(frame.classList.contains("overflow-hidden")).toBe(true);
    expect(element.classList.contains("overflow-hidden")).toBe(false);
    expect(frame.querySelector("[data-window-content]")).not.toBeNull();
    for (const handle of element.querySelectorAll("[data-resize-edge]")) {
      expect(handle.parentElement).toBe(element);
      expect(handle.className).toContain("-(--desk-resize-overhang)");
    }
    expect(element.querySelector('[data-resize-edge="se"]')?.className).toContain("size-(--desk-resize-corner)");
    expect(element.querySelector('[data-resize-edge="n"]')?.className).toContain("h-(--desk-resize-edge)");
  });

  it("lays a shield over the content when asked, for a touch client's unfocused window or a window under a menu", () => {
    const onRaise = vi.fn();
    const unfocused = render({ isFocused: false, isShielded: true, onRaise });
    const shield = unfocused.querySelector("[data-window-shield]") as HTMLElement;
    expect(shield).not.toBeNull();
    shield.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    expect(onRaise).toHaveBeenCalledTimes(1);
    unmountViews();
    expect(render({ isFocused: true, isShielded: false }).querySelector("[data-window-shield]")).toBeNull();
    unmountViews();
    const focusedUnderMenu = render({ isFocused: true, isShielded: true, onRaise });
    const focusedShield = focusedUnderMenu.querySelector("[data-window-shield]") as HTMLElement;
    expect(focusedShield).not.toBeNull();
    focusedShield.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    expect(onRaise).toHaveBeenCalledTimes(1);
  });

  it("offers the controls in the title bar's order and reports each", () => {
    const onControl = vi.fn();
    const element = render({ onControl });
    expect(controlNamesOf(element)).toEqual(["menu", "refresh", "app-chat", "minimize", "maximize", "close"]);
    (element.querySelector('[data-window-control="close"]') as HTMLElement).click();
    expect(onControl).toHaveBeenCalledWith("close", expect.anything());
    (element.querySelector('[data-window-control="app-chat"]') as HTMLElement).click();
    expect(onControl).toHaveBeenCalledWith("app-chat", expect.anything());
  });

  it("offers Share after the balloon where the caller says so, and reports it", () => {
    const onControl = vi.fn();
    const element = render({ hasShare: true, onControl });
    expect(controlNamesOf(element)).toEqual(["menu", "refresh", "app-chat", "share", "minimize", "maximize", "close"]);
    (element.querySelector('[data-window-control="share"]') as HTMLElement).click();
    expect(onControl).toHaveBeenCalledWith("share", expect.anything());
    unmountViews();
    expect(controlNamesOf(render({ hasShare: true, isFocused: false }))).toEqual(["minimize", "maximize", "close"]);
  });

  it("draws Share by the window's own width, its title, and whether the client is a touch one", () => {
    const shareTextAt = (width: number, overrides: Partial<WindowAttrs> = {}): string | null => {
      const element = render({ hasShare: true, rect: { x: 0, y: 0, width, height: 480 }, ...overrides });
      const share = element.querySelector('[data-window-control="share"]');
      unmountViews();
      return share === null ? null : share.textContent;
    };

    expect(shareTextAt(500)).toBe("Share");
    expect(shareTextAt(400)).toBe("");
    // A touch client's wider controls leave the word no room at a width a desktop client writes it at.
    expect(shareTextAt(500, { isTouch: true })).toBe("");
    // A title too long for the window leaves no room for the control at all.
    expect(shareTextAt(400, { title: "Quarterly planning notes for the whole team" })).toBeNull();
  });

  it("offers Chat about this app only where the caller says so, and no title action on an unfocused window", () => {
    expect(controlNamesOf(render({ hasAppChat: false }))).toEqual([
      "menu",
      "refresh",
      "minimize",
      "maximize",
      "close",
    ]);
    unmountViews();
    expect(controlNamesOf(render({ isFocused: false }))).toEqual(["minimize", "maximize", "close"]);
    unmountViews();
    const appChat = render().querySelector('[data-window-control="app-chat"]') as HTMLElement;
    expect(appChat.getAttribute("aria-label")).toBe("Chat about this app");
  });

  it("shows Fullscreen and Restore when maximized, and no resize edges on a touch screen", () => {
    const onControl = vi.fn();
    const maximized = render({ state: "MAXIMIZED", onControl });
    const controls = [...maximized.querySelectorAll("[data-window-control]")].map((control) =>
      control.getAttribute("data-window-control"),
    );
    expect(controls).toEqual(["menu", "refresh", "app-chat", "minimize", "fullscreen", "restore", "close"]);
    (maximized.querySelector('[data-window-control="fullscreen"]') as HTMLElement).click();
    expect(onControl).toHaveBeenCalledWith("fullscreen", expect.anything());
    unmountViews();
    expect(render({ isTouch: true }).querySelectorAll("[data-resize-edge]")).toHaveLength(0);
  });

  it("a fullscreen window has no title bar, no handles and no corners, and a strip at its top edge that exits", () => {
    const onControl = vi.fn();
    const element = render({ state: "FULLSCREEN", onControl });
    expect(element.getAttribute("data-window-state")).toBe("FULLSCREEN");
    expect(element.querySelector("[data-drag-handle]")).toBeNull();
    expect(element.querySelectorAll("[data-window-control]")).toHaveLength(0);
    expect(element.querySelectorAll("[data-resize-edge]")).toHaveLength(0);
    const frame = element.querySelector("[data-window-frame]") as HTMLElement;
    expect(frame.className).not.toContain("rounded");
    expect(frame.className).not.toContain("shadow");
    expect(element.querySelector("[data-window-content]")).not.toBeNull();
    const strip = element.querySelector("[data-fullscreen-strip]") as HTMLElement;
    expect(strip).not.toBeNull();
    expect(strip.className).toContain("h-(--desk-resize-edge)");
    // The chrome never said it could take the window immersive: the control is not there and nothing is said.
    expect(strip.querySelector('[data-fullscreen-control="immersive"]')).toBeNull();
    expect(strip.querySelector("[data-fullscreen-hint]")?.textContent).toBe("");
    (strip.querySelector('[data-fullscreen-control="exit-fullscreen"]') as HTMLElement).click();
    expect(onControl).toHaveBeenCalledWith("fullscreen", expect.anything());
  });

  it("a fullscreen window on a touch client shows the words Exit fullscreen as a button of its own, which exits", () => {
    const onControl = vi.fn();
    const element = render({ state: "FULLSCREEN", isTouch: true, onControl });
    const exit = element.querySelector("[data-fullscreen-touch-exit]") as HTMLElement;
    expect(exit.tagName).toBe("BUTTON");
    // The words are the control: they are what it shows, and so its name.
    expect(exit.textContent).toBe("Exit fullscreen");
    expect(exit.querySelector("svg")).toBeNull();
    expect(exit.hasAttribute("aria-label")).toBe(false);
    expect(exit.parentElement?.classList.contains("hidden")).toBe(false);
    // It stands where the strip's own control would, which only keeps the place.
    const stripExit = element.querySelector('[data-fullscreen-control="exit-fullscreen"]') as HTMLElement;
    expect(stripExit.classList.contains("invisible")).toBe(true);
    // Over the shield and the placeholder, which lie in the content box before it.
    const content = element.querySelector("[data-window-content]") as HTMLElement;
    expect(content.compareDocumentPosition(exit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    exit.click();
    expect(onControl).toHaveBeenCalledTimes(1);
    expect(onControl).toHaveBeenCalledWith("fullscreen", expect.anything());
  });

  it("keeps the touch client's Exit fullscreen button from a client that can hover, a viewed desktop, and every window that is not fullscreen", () => {
    const hovering = render({ state: "FULLSCREEN", isTouch: false });
    const exit = hovering.querySelector("[data-fullscreen-touch-exit]") as HTMLElement;
    // Not displayed, but for a device that is not a touch client and still cannot hover.
    expect(exit.parentElement?.classList.contains("hidden")).toBe(true);
    expect(exit.parentElement?.classList.contains("[@media(hover:none)]:flex")).toBe(true);
    const stripExit = hovering.querySelector('[data-fullscreen-control="exit-fullscreen"]') as HTMLElement;
    expect(stripExit.classList.contains("invisible")).toBe(false);
    unmountViews();
    // The viewed desktop's stage is inert: the button would be shown and do nothing.
    const viewed = render({ state: "FULLSCREEN", isTouch: true, isOnViewedDesktop: true });
    expect(viewed.querySelector("[data-fullscreen-touch-exit]")).toBeNull();
    expect(viewed.querySelector("[data-fullscreen-strip]")).not.toBeNull();
    for (const state of ["NORMAL", "MAXIMIZED", "SNAPPED_LEFT"] as const) {
      unmountViews();
      expect(render({ state, isTouch: true }).querySelector("[data-fullscreen-touch-exit]")).toBeNull();
    }
  });

  it("the strip offers Immersive where the chrome can, and Leave immersive with the lock's word while it is on", () => {
    const onEnter = vi.fn();
    const onLeave = vi.fn();
    const off = render({
      state: "FULLSCREEN",
      immersive: { isOn: false, isKeyboardLocked: false, onEnter, onLeave },
    });
    expect(off.querySelector("[data-fullscreen-hint]")?.textContent).toBe("Press Immersive to send every key");
    (off.querySelector('[data-fullscreen-control="immersive"]') as HTMLElement).click();
    expect(onEnter).toHaveBeenCalledTimes(1);
    expect(off.querySelector('[data-fullscreen-control="leave-immersive"]')).toBeNull();
    unmountViews();
    const locked = render({
      state: "FULLSCREEN",
      immersive: { isOn: true, isKeyboardLocked: true, onEnter, onLeave },
    });
    expect(locked.querySelector("[data-fullscreen-hint]")?.textContent).toBe("Every key reaches this window");
    expect(locked.querySelector('[data-fullscreen-control="immersive"]')).toBeNull();
    (locked.querySelector('[data-fullscreen-control="leave-immersive"]') as HTMLElement).click();
    expect(onLeave).toHaveBeenCalledTimes(1);
    unmountViews();
    const unlocked = render({
      state: "FULLSCREEN",
      immersive: { isOn: true, isKeyboardLocked: false, onEnter, onLeave },
    });
    expect(unlocked.querySelector("[data-fullscreen-hint]")?.textContent).toBe("Immersive, without the keyboard lock");
  });

  it("shows the shared failure state saying a stopped app isn't running, its remedy the agent asked to start it", async () => {
    const failureConnection = recordingFailureConnection();
    const element = render({
      app: appRecord("docs", { is_running: false, program: "" }),
      stopped: {
        failure: { message: "Docs isn't running.", details: null, isHelpOwed: true },
        request: { whatFailed: "Docs isn't running.", details: null, instruction: "Start it again." },
        askLabel: "Ask an agent to start it",
      },
      failureConnection,
    });
    const state = element.querySelector("[data-stopped-app] .failure-state") as HTMLElement;
    expect(state.querySelector(".failure-state-message")?.textContent).toBe("Docs isn't running.");
    // The agent is the remedy: no Report a bug is drawn beside it.
    const buttons = [...state.querySelectorAll("button")];
    expect(buttons.map((button) => button.textContent)).toEqual(["Ask an agent to start it"]);
    buttons[0].click();
    await Promise.resolve();
    expect(failureConnection.asks).toEqual([
      "Imbue Studio showed the user this failure: Docs isn't running.\n\nStart it again.",
    ]);
    unmountViews();
    // A stopped app the shell wakes on a request keeps its page: the parker answers it.
    expect(
      render({ app: appRecord("docs", { is_running: false }), stopped: null }).querySelector("[data-stopped-app]"),
    ).toBeNull();
  });

  it("offers Report a bug about a stopped app no agent can be asked about, decided as it draws", () => {
    const stopped = { failure: { message: "Chat is not running right now.", details: null, isHelpOwed: true } };
    const reportBug = vi.fn();
    let canReportBug = false;
    const failureConnection = {
      hasShell: () => false,
      askAgent: vi.fn(),
      canReportBug: () => canReportBug,
      reportBug,
    };
    const element = render({ app: appRecord("chat", { is_running: false }), stopped, failureConnection });
    expect(element.querySelector("[data-stopped-app] button")).toBeNull();
    canReportBug = true;
    m.redraw.sync();
    const button = element.querySelector("[data-stopped-app] button") as HTMLButtonElement;
    expect(button.textContent).toBe("Report a bug");
    button.click();
    expect(reportBug).toHaveBeenCalledWith({ message: stopped.failure.message, details: null });
  });

  it("shows the shared failure state in place of the page of an app that couldn't be found, and drops Refresh", async () => {
    const onClose = vi.fn();
    const failureConnection = recordingFailureConnection();
    const gone = {
      message: "This app couldn't be found in this workspace.",
      details: 'The window shows the app registered as "docs", which the workspace\'s app list does not have.',
      isHelpOwed: true,
    };
    const element = render({ app: undefined, gone, onClose, failureConnection });
    const state = element.querySelector("[data-gone-app] .failure-state") as HTMLElement;
    expect(state.querySelector(".failure-state-message")?.textContent).toBe(gone.message);
    expect(state.querySelector(".see-details pre")?.textContent).toBe(gone.details);
    const buttons = [...state.querySelectorAll("button")];
    expect(buttons.map((button) => button.textContent)).toEqual(["Close window", "Ask an agent to fix this"]);
    buttons[0].click();
    expect(onClose).toHaveBeenCalledTimes(1);
    buttons[1].click();
    await Promise.resolve();
    expect(failureConnection.asks[0]).toContain(gone.message);
    const controls = [...element.querySelectorAll("[data-window-control]")].map((control) =>
      control.getAttribute("data-window-control"),
    );
    expect(controls).toEqual(["menu", "minimize", "maximize", "close"]);
  });

  it("a double click on the title bar toggles maximize, a click on a control does not", () => {
    const onToggleMaximize = vi.fn();
    const element = render({ onToggleMaximize });
    (element.querySelector("[data-drag-handle]") as HTMLElement).dispatchEvent(
      new MouseEvent("dblclick", { bubbles: true }),
    );
    expect(onToggleMaximize).toHaveBeenCalledTimes(1);
    (element.querySelector('[data-window-control="close"]') as HTMLElement).dispatchEvent(
      new MouseEvent("dblclick", { bubbles: true }),
    );
    expect(onToggleMaximize).toHaveBeenCalledTimes(1);
  });
});

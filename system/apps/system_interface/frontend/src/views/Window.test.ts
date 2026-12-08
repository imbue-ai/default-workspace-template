// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { appRecord, windowRecord } from "../testing/records";
import { Window, stoppedInstanceActionsOf } from "./Window";
import type { StoppedInstanceVerbs, WindowAttrs } from "./Window";
import type { InstanceRevival } from "../model/instanceRevival";
import type { AppRecord } from "../model/records";
import { STANDARD_CHROME } from "../model/themes";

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
    isMenuOpen: false,
    hasAppChat: true,
    hasShare: false,
    sizeMenuTrigger: {},
    isShielded: false,
    isStopped: false,
    stoppedInstance: null,
    immersive: null,
    onRaise: vi.fn(),
    onControl: vi.fn(),
    onToggleMaximize: vi.fn(),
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

  it("shows a placeholder, and no page, for an app the caller says is stopped", () => {
    const element = render({ app: appRecord("docs", { is_running: false, program: "" }), isStopped: true });
    const placeholder = element.querySelector("[data-stopped-app]") as HTMLElement;
    expect(placeholder.textContent).toContain("Docs");
    expect(placeholder.textContent).toContain("not running (managed outside the workspace)");
    expect(placeholder.querySelector("button")).toBeNull();
    unmountViews();
    // A stopped app the shell wakes on a request keeps its page: the parker answers it.
    expect(
      render({ app: appRecord("docs", { is_running: false }), isStopped: false }).querySelector("[data-stopped-app]"),
    ).toBeNull();
  });

  it("offers a stopped preview's and UI sketch's window to start it again, ask in chat, or close it", () => {
    const onStart = vi.fn();
    const onAskInChat = vi.fn();
    const onClose = vi.fn();
    const stoppedInstance = { revival: { kind: "idle" as const }, onStart, onClose, onAskInChat };
    const preview = render({
      app: appRecord("today-preview", { is_running: false, program: "", instance_kind: "change" }),
      isStopped: true,
      stoppedInstance,
    }).querySelector("[data-stopped-app]") as HTMLElement;
    expect(preview.textContent).toContain("This preview stopped.");
    expect(preview.querySelector("[data-revive-failure]")).toBeNull();
    (preview.querySelector("[data-revive-start]") as HTMLElement).click();
    (preview.querySelector("[data-revive-ask]") as HTMLElement).click();
    (preview.querySelector("[data-revive-close]") as HTMLElement).click();
    expect([onStart.mock.calls.length, onAskInChat.mock.calls.length, onClose.mock.calls.length]).toEqual([1, 1, 1]);
    unmountViews();
    const sketch = render({
      app: appRecord("inbox-sketch", { is_running: false, program: "", instance_kind: "mock" }),
      isStopped: true,
      stoppedInstance,
    }).querySelector("[data-stopped-app]") as HTMLElement;
    expect(sketch.textContent).toContain("This UI sketch stopped.");
  });

  it("holds the start while it is under way, and after a failed start says so and still offers all three", () => {
    const onStart = vi.fn();
    const app = appRecord("today-preview", { is_running: false, program: "", instance_kind: "change" });
    const starting = render({
      app,
      isStopped: true,
      stoppedInstance: { revival: { kind: "starting" }, onStart, onClose: vi.fn(), onAskInChat: vi.fn() },
    });
    const button = starting.querySelector("[data-revive-start]") as HTMLElement;
    expect(button.textContent).toBe("Starting...");
    button.click();
    expect(onStart).not.toHaveBeenCalled();
    expect(starting.querySelector("[data-revive-ask]")).not.toBeNull();
    unmountViews();
    const failed = render({
      app,
      isStopped: true,
      stoppedInstance: {
        revival: { kind: "failed", reason: "This preview didn't start." },
        onStart,
        onClose: vi.fn(),
        onAskInChat: vi.fn(),
      },
    });
    expect(failed.querySelector("[data-revive-failure]")?.textContent).toBe("This preview didn't start.");
    expect(failed.querySelector("[data-revive-ask]")).not.toBeNull();
    expect(failed.querySelector("[data-revive-close]")).not.toBeNull();
    (failed.querySelector("[data-revive-start]") as HTMLElement).click();
    expect(onStart).toHaveBeenCalledTimes(1);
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

describe("stoppedInstanceActionsOf", () => {
  function verbsWith(revival: InstanceRevival, canRevive = true): StoppedInstanceVerbs & { drafts: string[] } {
    const drafts: string[] = [];
    return {
      drafts,
      canReviveApp: () => canRevive,
      instanceRevival: () => revival,
      reviveApp: vi.fn(async () => undefined),
      closeOrMinimizeWindow: vi.fn(async () => undefined),
      askInChat: async (app: AppRecord, windowId: string, text: string) => {
        drafts.push(`${app.name}@${windowId}: ${text}`);
        return true;
      },
    };
  }

  it("drafts what happened to the preview or UI sketch into the chat, with a failed start when there was one", () => {
    const preview = appRecord("today-preview", {
      display_name: "Today (preview)",
      is_running: false,
      instance_kind: "change",
    });
    const sketch = appRecord("inbox-sketch", {
      display_name: "Inbox (UI sketch)",
      is_running: false,
      instance_kind: "mock",
    });
    const idle = verbsWith({ kind: "idle" });
    stoppedInstanceActionsOf(idle, preview, "win-1")?.onAskInChat();
    stoppedInstanceActionsOf(idle, sketch, "win-2")?.onAskInChat();
    const failed = verbsWith({ kind: "failed", reason: "This preview didn't start." });
    stoppedInstanceActionsOf(failed, preview, "win-1")?.onAskInChat();

    expect(idle.drafts).toEqual([
      'today-preview@win-1: The "Today (preview)" preview stopped.',
      'inbox-sketch@win-2: The "Inbox (UI sketch)" UI sketch stopped.',
    ]);
    expect(failed.drafts).toEqual([
      'today-preview@win-1: The "Today (preview)" preview stopped, and starting it again failed.',
    ]);
  });

  it("offers nothing for an app that is no preview or UI sketch, or where this shell cannot start one", () => {
    const preview = appRecord("today-preview", { is_running: false, instance_kind: "change" });
    expect(stoppedInstanceActionsOf(verbsWith({ kind: "idle" }), appRecord("docs"), "win-1")).toBeNull();
    expect(stoppedInstanceActionsOf(verbsWith({ kind: "idle" }, false), preview, "win-1")).toBeNull();
  });
});

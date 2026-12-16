// @vitest-environment jsdom
/**
 * The phone's bar: its last control is the pinned chat's own icon, pressed while the chat is the page on screen,
 * and plus in a workspace with no pinned chat.
 */
import "../../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { INITIAL_AVATAR_STATE } from "../../reducers/desktopState";
import { chatLikeAppRecord, windowRecord } from "../../testing/records";
import { PhoneBar } from "./PhoneBar";
import type { PhoneBarAttrs, PhoneBarChat } from "./PhoneBar";

afterEach(unmountViews);

const chatApp = chatLikeAppRecord("chat");
// A drawn design, which is an image; the workspace's own character is a rig that needs a real browser.
const AVATAR = { ...INITIAL_AVATAR_STATE, design: "fox", defaultDesign: "fox" };
const chatWindow = windowRecord("chat-home", "chat", "/", { is_pinned: true });

function mountBar(chat: PhoneBarChat | null, handlers: Partial<PhoneBarAttrs> = {}): Element {
  return mountView(() =>
    m(PhoneBar, {
      pill: { kind: "home", title: "Workspace" },
      chat,
      count: 0,
      avatar: AVATAR,
      onHome: () => undefined,
      onPill: () => undefined,
      onPillLongPress: () => undefined,
      onChat: () => undefined,
      onNew: () => undefined,
      thresholdPx: 4,
      ...handlers,
    }),
  );
}

describe("the bar's last control", () => {
  it("is the chat's avatar after the pill, in plus's place, and runs the chat's handler", () => {
    const onChat = vi.fn();
    const root = mountBar({ window: chatWindow, app: chatApp, isShown: false }, { onChat });

    const controls = [...root.querySelectorAll<HTMLElement>("[data-phone-bar] > button")];
    expect(controls.map((control) => Object.keys(control.dataset)[0])).toEqual([
      "phoneHome",
      "phonePill",
      "phoneChat",
    ]);
    expect(root.querySelector("[data-phone-new]")).toBeNull();
    const chat = controls[2];
    // The pinned window's icon is the workspace's avatar.
    expect(chat.querySelector(".phone-chat-icon [data-avatar-image]")?.getAttribute("data-avatar-image")).toBe("fox");
    chat.click();
    expect(onChat).toHaveBeenCalledOnce();
  });

  it("says whether a press shows the chat or leaves it", () => {
    const hidden = mountBar({ window: chatWindow, app: chatApp, isShown: false }).querySelector("[data-phone-chat]");
    expect(hidden?.getAttribute("data-phone-chat")).toBe("hidden");
    expect(hidden?.getAttribute("aria-pressed")).toBe("false");
    expect(hidden?.getAttribute("aria-label")).toBe("Show Chat");
    unmountViews();

    const shown = mountBar({ window: chatWindow, app: chatApp, isShown: true }).querySelector("[data-phone-chat]");
    expect(shown?.getAttribute("data-phone-chat")).toBe("shown");
    expect(shown?.getAttribute("aria-pressed")).toBe("true");
    expect(shown?.getAttribute("aria-label")).toBe("Leave Chat");
  });

  it("is plus, which opens the start sheet, in a workspace with no pinned chat", () => {
    const onNew = vi.fn();
    const root = mountBar(null, { onNew });

    expect(root.querySelector("[data-phone-chat]")).toBeNull();
    root.querySelector<HTMLElement>("[data-phone-new]")?.click();
    expect(onNew).toHaveBeenCalledOnce();
  });
});

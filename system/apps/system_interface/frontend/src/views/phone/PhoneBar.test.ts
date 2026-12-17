// @vitest-environment jsdom
/**
 * The phone's bar: its last control is the workspace's avatar whatever the workspace holds, pressed while the chat
 * is the page on screen, and says what a press does; a dot on the avatar marks a chat that needs the user.
 */
import "../../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { INITIAL_AVATAR_STATE } from "../../reducers/desktopState";
import { NO_CHAT_APP_LABEL, PhoneBar } from "./PhoneBar";
import type { PhoneBarAttrs } from "./PhoneBar";

afterEach(unmountViews);

// A drawn design, which is an image; the workspace's own character is a rig that needs a real browser.
const AVATAR = { ...INITIAL_AVATAR_STATE, design: "fox", defaultDesign: "fox" };

function mountBar(attrs: Partial<PhoneBarAttrs> = {}): Element {
  return mountView(() =>
    m(PhoneBar, {
      pill: { kind: "home", title: "Workspace" },
      chatName: "Chat",
      isChatShown: false,
      chatAlert: null,
      count: 0,
      avatar: AVATAR,
      onHome: () => undefined,
      onPill: () => undefined,
      onPillLongPress: () => undefined,
      onChat: () => undefined,
      thresholdPx: 4,
      ...attrs,
    }),
  );
}

function chatControl(root: Element): HTMLElement {
  return root.querySelector("[data-phone-chat]") as HTMLElement;
}

describe("the bar's last control", () => {
  it("is the avatar after the pill, and runs the chat's handler", () => {
    const onChat = vi.fn();
    const root = mountBar({ onChat });

    const controls = [...root.querySelectorAll<HTMLElement>("[data-phone-bar] > button")];
    expect(controls.map((control) => Object.keys(control.dataset)[0])).toEqual([
      "phoneHome",
      "phonePill",
      "phoneChat",
    ]);
    expect(controls[2].querySelector(".phone-chat-icon [data-avatar-image]")?.getAttribute("data-avatar-image")).toBe(
      "fox",
    );
    controls[2].click();
    expect(onChat).toHaveBeenCalledOnce();
  });

  it("says whether a press shows the chat or leaves it", () => {
    const hidden = chatControl(mountBar({ isChatShown: false }));
    expect(hidden.getAttribute("data-phone-chat")).toBe("hidden");
    expect(hidden.getAttribute("aria-pressed")).toBe("false");
    expect(hidden.getAttribute("aria-label")).toBe("Show Chat");
    unmountViews();

    const shown = chatControl(mountBar({ isChatShown: true }));
    expect(shown.getAttribute("data-phone-chat")).toBe("shown");
    expect(shown.getAttribute("aria-pressed")).toBe("true");
    expect(shown.getAttribute("aria-label")).toBe("Leave Chat");
  });

  it("is the same avatar in a workspace with no chat app, where it says it opens something", () => {
    const control = chatControl(mountBar({ chatName: null }));

    expect(control.querySelector(".phone-chat-icon [data-avatar-image]")).not.toBeNull();
    expect(control.getAttribute("aria-label")).toBe(NO_CHAT_APP_LABEL);
    expect(control.getAttribute("data-phone-chat")).toBe("hidden");
  });
});

describe("the chat control's dot", () => {
  function alertDot(root: Element): HTMLElement | null {
    return chatControl(root).querySelector<HTMLElement>("[data-phone-chat-alert]");
  }

  it("is absent when no chat needs the user", () => {
    const root = mountBar();

    expect(alertDot(root)).toBeNull();
    expect(chatControl(root).getAttribute("aria-label")).toBe("Show Chat");
  });

  it("is amber on the avatar for a chat waiting on the user, and the label says so", () => {
    const root = mountBar({ chatAlert: "needs-you" });

    const dot = alertDot(root);
    expect(dot?.getAttribute("data-phone-chat-alert")).toBe("needs-you");
    expect(dot?.classList.contains("bg-surface-warning-bold")).toBe(true);
    expect(dot?.getAttribute("aria-hidden")).toBe("true");
    // Beside the avatar in one box, so it stays on the avatar wherever the control puts it.
    expect(dot?.parentElement?.querySelector(":scope > .phone-chat-icon")).not.toBeNull();
    expect(chatControl(root).getAttribute("aria-label")).toBe("Show Chat: the agent needs you");
  });

  it("is red for a chat that stopped on an error, and the label says so", () => {
    const root = mountBar({ chatAlert: "error" });

    expect(alertDot(root)?.classList.contains("bg-surface-danger-bold")).toBe(true);
    expect(chatControl(root).getAttribute("aria-label")).toBe("Show Chat: a chat hit an error");
  });

  it("stays while the chat is the page on screen, after the label's own words", () => {
    const control = chatControl(mountBar({ chatAlert: "needs-you", isChatShown: true }));

    expect(control.querySelector("[data-phone-chat-alert]")).not.toBeNull();
    expect(control.getAttribute("aria-label")).toBe("Leave Chat: the agent needs you");
  });

  it("is not drawn in a workspace with no chat app, which has no chat to show", () => {
    const control = chatControl(mountBar({ chatName: null, chatAlert: "needs-you" }));

    expect(control.querySelector("[data-phone-chat-alert]")).toBeNull();
    expect(control.getAttribute("aria-label")).toBe(NO_CHAT_APP_LABEL);
  });
});

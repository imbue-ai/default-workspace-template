// @vitest-environment jsdom
/**
 * The phone's bar: its last control is the workspace's avatar whatever the workspace holds, pressed while the chat
 * is the page on screen, and says what a press does.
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

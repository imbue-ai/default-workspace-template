// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import m from "mithril";

import {
  noteShellResponse,
  noteShellSocketOpened,
  resetSessionWatchForTesting,
  startSessionWatch,
} from "../model/sessionExpiry";
import {
  SESSION_EXPIRED_ACTION,
  SESSION_EXPIRED_TEXT,
  SessionExpiredNotice,
  sessionExpiredNotice,
} from "./SessionExpiredNotice";

function mount(vnode: () => m.Children): { root: HTMLElement; redraw: () => void } {
  const root = document.createElement("div");
  document.body.appendChild(root);
  const redraw = (): void => {
    m.render(root, vnode());
  };
  redraw();
  return { root, redraw };
}

function noticeIn(root: HTMLElement): Element | null {
  return root.querySelector(".session-expired-notice");
}

beforeEach(() => {
  resetSessionWatchForTesting();
});

afterEach(() => {
  document.body.innerHTML = "";
});

describe("SessionExpiredNotice", () => {
  it("draws an empty alert region while the session holds", () => {
    const { root } = mount(() => m(SessionExpiredNotice, { isExpired: false, onSignIn: () => undefined }));
    const region = root.querySelector(".session-expired-region");
    expect(region?.getAttribute("role")).toBe("alert");
    expect(region?.childElementCount).toBe(0);
    expect(region?.textContent).toBe("");
  });

  it("says the session expired inside that region, with a button a keyboard reaches", () => {
    const { root } = mount(() => m(SessionExpiredNotice, { isExpired: true, onSignIn: () => undefined }));
    const notice = noticeIn(root);
    expect(notice?.closest("[role='alert']")).toBe(root.querySelector(".session-expired-region"));
    expect(notice?.querySelector(".session-expired-notice-text")?.textContent).toBe(SESSION_EXPIRED_TEXT);
    const button = notice?.querySelector<HTMLButtonElement>("button.session-expired-sign-in");
    expect(button?.textContent).toBe(SESSION_EXPIRED_ACTION);
    expect(button?.disabled).toBe(false);
    expect(button?.tabIndex).toBe(0);
  });

  it("signs in again only when its button is pressed", () => {
    const onSignIn = vi.fn();
    const { root } = mount(() => m(SessionExpiredNotice, { isExpired: true, onSignIn }));
    expect(onSignIn).not.toHaveBeenCalled();
    root.querySelector<HTMLButtonElement>("button.session-expired-sign-in")?.click();
    expect(onSignIn).toHaveBeenCalledTimes(1);
  });

  it("follows the session watch as the layouts draw it: up once expired, gone once the session is back", async () => {
    const { root, redraw } = mount(sessionExpiredNotice);
    expect(noticeIn(root)).toBeNull();
    startSessionWatch({ probe: async () => "signed-out", now: () => 0, onChange: redraw });
    noteShellResponse(401);
    await Promise.resolve();
    await Promise.resolve();
    expect(noticeIn(root)).not.toBeNull();
    noteShellSocketOpened();
    expect(noticeIn(root)).toBeNull();
  });
});

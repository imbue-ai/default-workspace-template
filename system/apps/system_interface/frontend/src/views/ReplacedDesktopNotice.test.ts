// @vitest-environment jsdom
import "../testing/dom";

import { afterEach, describe, expect, it, vi } from "vitest";

import m from "mithril";

import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import { ReplacedDesktopNotice } from "./ReplacedDesktopNotice";

afterEach(() => {
  unmountViews();
});

describe("ReplacedDesktopNotice", () => {
  it("names the deleted desktop and the one seeded in its place, and dismisses from its one button", () => {
    const onDismiss = vi.fn();
    const root = mountView(() =>
      m(ReplacedDesktopNotice, { replacedDesktopName: "Alice", seededDesktopName: "Alice 2", onDismiss }),
    );
    const card = root.querySelector('[data-replaced-desktop-notice="Alice"]');
    expect(card).not.toBeNull();
    expect(card?.textContent).toContain("Alice 2");
    (card?.querySelector(".replaced-desktop-dismiss") as HTMLButtonElement).click();
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("names the gone desktop in its title alone, the sentence under it saying only what was set up in its place", () => {
    const root = mountView(() =>
      m(ReplacedDesktopNotice, { replacedDesktopName: "Alice", seededDesktopName: "Alice", onDismiss: vi.fn() }),
    );
    const card = root.querySelector('[data-replaced-desktop-notice="Alice"]') as HTMLElement;
    expect(card.textContent).toContain("Your desktop “Alice” is gone");
    expect(card.querySelector("p")?.textContent).toBe(
      "A fresh copy of the workspace's first desktop was set up for you in its place.",
    );
  });
});

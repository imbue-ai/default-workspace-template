// @vitest-environment jsdom
/**
 * The composer's "+": its menu offers Connect your data when it is given a request to send, and Attach files always,
 * each doing its own thing, and a keyboard can open it, move through it and leave it.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import m from "mithril";
import { ComposerAddMenu } from "./ComposerAddMenu";
import type { ComposerAddMenuAttrs } from "./ComposerAddMenu";

let root: HTMLElement | null = null;

afterEach(() => {
  if (root !== null) {
    m.mount(root, null);
    root.remove();
    root = null;
  }
});

function mountMenu(overrides: Partial<ComposerAddMenuAttrs> = {}): ComposerAddMenuAttrs {
  const attrs: ComposerAddMenuAttrs = {
    isDisabled: false,
    extra: "",
    onConnectData: vi.fn(),
    onAttachFiles: vi.fn(),
    ...overrides,
  };
  root = document.createElement("div");
  document.body.appendChild(root);
  m.mount(root, { view: () => m(ComposerAddMenu, attrs) });
  return attrs;
}

function plus(): HTMLButtonElement {
  return root!.querySelector<HTMLButtonElement>(".message-input-add-button")!;
}

function shownRows(): string[] {
  return [...document.querySelectorAll<HTMLElement>(".composer-add-menu [data-menu-row]")].map(
    (row) => row.getAttribute("data-menu-row") ?? "",
  );
}

function row(key: string): HTMLElement {
  return document.querySelector<HTMLElement>(`.composer-add-menu [data-menu-row="${key}"]`)!;
}

function press(key: string): void {
  (document.activeElement ?? document.body).dispatchEvent(
    new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
  );
  m.redraw.sync();
}

/** What a keyboard does to open the menu: Enter on the "+", and the click it goes on to make. */
function openFromKeyboard(): void {
  plus().focus();
  press("Enter");
  plus().click();
  m.redraw.sync();
}

describe("the composer's + menu", () => {
  it("marks the + as the control the tour's connect card points at", () => {
    mountMenu();
    expect(plus().getAttribute("data-tour-target")).toBe("composer-plus");
  });

  it("offers Connect your data and then Attach files, each doing its own thing and closing the menu", () => {
    const onConnectData = vi.fn();
    const attrs = mountMenu({ onConnectData });
    expect(plus().getAttribute("aria-label")).toBe("Add");
    expect(plus().getAttribute("aria-expanded")).toBe("false");

    plus().click();
    m.redraw.sync();
    expect(plus().getAttribute("aria-expanded")).toBe("true");
    expect(shownRows()).toEqual(["connect-data", "attach-files"]);
    expect(row("connect-data").textContent).toBe("Connect your data");
    expect(row("attach-files").textContent).toBe("Attach files");

    row("connect-data").click();
    m.redraw.sync();
    expect(onConnectData).toHaveBeenCalledTimes(1);
    expect(attrs.onAttachFiles).not.toHaveBeenCalled();
    expect(shownRows()).toEqual([]);

    plus().click();
    m.redraw.sync();
    row("attach-files").click();
    m.redraw.sync();
    expect(attrs.onAttachFiles).toHaveBeenCalledTimes(1);
    expect(onConnectData).toHaveBeenCalledTimes(1);
    expect(shownRows()).toEqual([]);
  });

  it("leaves Connect your data out when it is given no request to send", () => {
    mountMenu({ onConnectData: null });
    plus().click();
    m.redraw.sync();
    expect(shownRows()).toEqual(["attach-files"]);
  });

  it("is disabled with the composer, and closes if the composer is disabled while it is open", () => {
    const attrs = mountMenu();
    plus().click();
    m.redraw.sync();
    expect(shownRows()).toEqual(["connect-data", "attach-files"]);

    attrs.isDisabled = true;
    m.redraw.sync();
    m.redraw.sync();
    expect(plus().disabled).toBe(true);
    expect(shownRows()).toEqual([]);
  });

  it("opens from the keyboard on its first row, moves with the arrows, Home and End, and hands focus back on Escape", () => {
    mountMenu();

    openFromKeyboard();
    expect(document.activeElement).toBe(row("connect-data"));
    press("ArrowDown");
    expect(document.activeElement).toBe(row("attach-files"));
    press("ArrowDown");
    expect(document.activeElement).toBe(row("connect-data"));
    press("ArrowUp");
    expect(document.activeElement).toBe(row("attach-files"));
    press("Home");
    expect(document.activeElement).toBe(row("connect-data"));
    press("End");
    expect(document.activeElement).toBe(row("attach-files"));

    press("Escape");
    expect(shownRows()).toEqual([]);
    expect(document.activeElement).toBe(plus());
  });

  it("opens on its last row at an up arrow on the +, and closes at Tab, handing focus to the + for the Tab to leave from", () => {
    mountMenu();

    plus().focus();
    press("ArrowUp");
    expect(shownRows()).toEqual(["connect-data", "attach-files"]);
    expect(document.activeElement).toBe(row("attach-files"));

    press("Tab");
    expect(shownRows()).toEqual([]);
    expect(document.activeElement).toBe(plus());
  });

  it("hands focus back to the + once a row picked from the keyboard has done its thing", () => {
    const attrs = mountMenu();

    openFromKeyboard();
    press("End");
    expect(document.activeElement).toBe(row("attach-files"));
    row("attach-files").click();
    m.redraw.sync();

    expect(attrs.onAttachFiles).toHaveBeenCalledTimes(1);
    expect(shownRows()).toEqual([]);
    expect(document.activeElement).toBe(plus());
  });
});

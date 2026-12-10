// @vitest-environment jsdom
/**
 * The menu's behaviour, exercised the way a pointer and a keyboard exercise it. Rendered into
 * a real DOM under jsdom: the menu portals to <body>, so the assertions read <body>.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import m from "mithril";

import { tap } from "../testing/tap";
import { createMenu, MENU_PART_ATTR, MENU_ROW_ATTR, type HoverTriggerOptions, type Menu, type MenuRow } from "./menu";

const ANCHOR = { left: 100, right: 140, top: 100, bottom: 120, width: 40 };

function fakeRect(left: number, top: number, width: number, height: number): DOMRect {
  return {
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
    x: left,
    y: top,
    toJSON: () => ({}),
  } as DOMRect;
}

function part(name: string): HTMLElement | null {
  return document.body.querySelector<HTMLElement>(`[${MENU_PART_ATTR}="${name}"]`);
}

function row(key: string): HTMLElement {
  const found = document.body.querySelector<HTMLElement>(`[${MENU_ROW_ATTR}="${key}"]`);
  if (found === null) throw new Error(`no row ${key} on screen`);
  return found;
}

let root: HTMLDivElement;
let menu: Menu;
let rows: MenuRow[];

function render(): void {
  m.render(root, menu.view(rows));
}

beforeEach(() => {
  root = document.createElement("div");
  document.body.appendChild(root);
  rows = [];
});

afterEach(() => {
  // What an owner's `onremove` does.
  menu.dispose();
  m.render(root, null);
  root.remove();
  document.body.innerHTML = "";
  vi.useRealTimers();
});

describe("a menu", () => {
  beforeEach(() => {
    menu = createMenu({ placement: "below", redraw: render });
  });

  it("is closed until opened, then shows a sheet under the card", () => {
    render();
    expect(part("menu")).toBeNull();
    menu.open(ANCHOR);
    expect(part("menu")).not.toBeNull();
    expect(part("sheet")).not.toBeNull();
    // The sheet renders BEFORE the card, so the card paints over it.
    expect(part("sheet")!.compareDocumentPosition(part("menu")!) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
  });

  it("marks its card, rows, and dividers as the contract's menu parts", () => {
    rows = [
      { kind: "action", key: "go", label: "Go", onSelect: () => undefined },
      { kind: "divider" },
      { kind: "action", key: "stop", label: "Stop", onSelect: () => undefined },
    ];
    menu.open(ANCHOR);

    const parts = Array.from(
      part("menu")!.querySelectorAll<HTMLElement>("[data-part]"),
      (element) => element.dataset.part,
    );
    expect(part("menu")!.dataset.part).toBe("menu");
    expect(parts).toEqual(["menu-item", "menu-separator", "menu-item"]);
  });

  it("closes on a press on the sheet, and on Escape, and on nothing else", () => {
    menu.open(ANCHOR);
    part("sheet")!.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    expect(menu.isOpen()).toBe(false);
    expect(part("menu")).toBeNull();

    menu.open(ANCHOR);
    window.dispatchEvent(new Event("scroll"));
    window.dispatchEvent(new Event("resize"));
    part("menu")!.dispatchEvent(new MouseEvent("mouseleave"));
    expect(menu.isOpen()).toBe(true);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(menu.isOpen()).toBe(false);
  });

  it("handles a right-click on its sheet and on its card, staying open for the latter", () => {
    rows = [{ kind: "action", key: "go", label: "Go", onSelect: () => undefined }];
    menu.open(ANCHOR);
    const onCard = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    row("go").dispatchEvent(onCard);
    expect(onCard.defaultPrevented).toBe(true);
    expect(menu.isOpen()).toBe(true);
    const onSheet = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    part("sheet")!.dispatchEvent(onSheet);
    expect(onSheet.defaultPrevented).toBe(true);
  });

  it("runs an action row and closes", () => {
    const picked = vi.fn();
    rows = [{ kind: "action", key: "go", label: "Go", onSelect: picked }];
    menu.open(ANCHOR);
    row("go").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(picked).toHaveBeenCalledTimes(1);
    expect(menu.isOpen()).toBe(false);
  });

  it("ignores a disabled action row and stays open", () => {
    const picked = vi.fn();
    rows = [
      { kind: "action", key: "go", label: "Go", isDisabled: true, onSelect: picked },
      { kind: "action", key: "more", label: "More", isDisabled: true, onSelect: picked, trailing: m("span", "x") },
    ];
    menu.open(ANCHOR);
    expect(row("go").getAttribute("aria-disabled")).toBe("true");
    // A row with trailing content is a wrapper around its button; the wrapper is the menu-item part a theme
    // selects, so it carries the state too.
    expect(row("more").dataset.part).toBe("menu-item");
    expect(row("more").getAttribute("aria-disabled")).toBe("true");
    row("go").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(picked).not.toHaveBeenCalled();
    expect(menu.isOpen()).toBe(true);
  });

  it("leaves the menu up after an action that asks it to", () => {
    const picked = vi.fn();
    rows = [{ kind: "action", key: "stay", label: "Stay", keepsOpen: true, onSelect: picked }];
    menu.open(ANCHOR);
    row("stay").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(picked).toHaveBeenCalledTimes(1);
    expect(menu.isOpen()).toBe(true);
  });

  it("toggles a check row without closing", () => {
    const toggled = vi.fn();
    rows = [{ kind: "check", key: "shown", label: "Shown", isChecked: false, onToggle: toggled }];
    menu.open(ANCHOR);
    row("shown")
      .querySelector("input")!
      .dispatchEvent(new Event("change", { bubbles: true }));
    expect(toggled).toHaveBeenCalledTimes(1);
    expect(menu.isOpen()).toBe(true);
  });

  it("toggles from its trigger attrs, and says so for a screen reader", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const renderTrigger = (): void => m.render(host, m("button", { class: "probe-trigger", ...menu.triggerAttrs() }));
    renderTrigger();
    const trigger = (): HTMLElement => host.querySelector(".probe-trigger") as HTMLElement;
    expect(trigger().getAttribute("aria-expanded")).toBe("false");
    expect(trigger().getAttribute("aria-haspopup")).toBe("menu");
    trigger().dispatchEvent(new MouseEvent("click", { bubbles: true }));
    renderTrigger();
    expect(menu.isOpen()).toBe(true);
    expect(trigger().getAttribute("aria-expanded")).toBe("true");
    trigger().dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(menu.isOpen()).toBe(false);
    m.render(host, null);
  });

  it("wears a scroll of its own, for a row list taller than the window", () => {
    menu.open(ANCHOR);
    expect(part("menu")!.className).toContain("overflow-y-auto");
    expect(part("menu")!.className).toContain("max-h-");
  });

  it("seats trailing content beside the row's button, never inside it", () => {
    const picked = vi.fn();
    const edited = vi.fn();
    rows = [
      {
        kind: "action",
        key: "go",
        label: "Go",
        onSelect: picked,
        trailing: m("button", { type: "button", class: "probe-edit", onclick: edited }),
      },
    ];
    menu.open(ANCHOR);
    const rowButton = row("go").querySelector<HTMLElement>('[role="menuitem"]')!;
    expect(rowButton.querySelector("button")).toBeNull();
    expect(rowButton.textContent).toBe("Go");
    row("go").querySelector<HTMLElement>(".probe-edit")!.click();
    expect(edited).toHaveBeenCalledTimes(1);
    expect(picked).not.toHaveBeenCalled();
    expect(menu.isOpen()).toBe(true);
    rowButton.click();
    expect(picked).toHaveBeenCalledTimes(1);
    expect(menu.isOpen()).toBe(false);
  });

  it("follows its anchor element when the window resizes", () => {
    const trigger = document.createElement("button");
    document.body.appendChild(trigger);
    let rect = fakeRect(50, 40, 40, 20);
    trigger.getBoundingClientRect = () => rect;
    menu.open(trigger);
    expect(part("menu")!.style.left).toBe("50px");
    expect(part("menu")!.style.top).toBe("64px");
    rect = fakeRect(200, 80, 40, 20);
    window.dispatchEvent(new Event("resize"));
    expect(menu.isOpen()).toBe(true);
    expect(part("menu")!.style.left).toBe("200px");
    expect(part("menu")!.style.top).toBe("104px");
    trigger.remove();
  });

  it("tells the caller when it opens and closes", () => {
    const opened = vi.fn();
    const closed = vi.fn();
    menu = createMenu({ placement: "below", redraw: render, onOpen: opened, onClose: closed });
    menu.open(ANCHOR);
    expect(opened).toHaveBeenCalledTimes(1);
    menu.close();
    expect(closed).toHaveBeenCalledTimes(1);
    menu.close();
    expect(closed).toHaveBeenCalledTimes(1);
  });
});

describe("a submenu", () => {
  const changes: (string | null)[] = [];

  beforeEach(() => {
    vi.useFakeTimers();
    changes.length = 0;
    menu = createMenu({
      placement: "below",
      redraw: render,
      onSubmenuChange: (key) => changes.push(key),
    });
    rows = [
      {
        kind: "submenu",
        key: "colour",
        label: "Colour",
        value: "Red",
        rows: () => [{ kind: "action", key: "blue", label: "Blue", onSelect: () => undefined }],
      },
      { kind: "action", key: "other", label: "Other", onSelect: () => undefined },
    ];
  });

  it("opens on hover after the intent delay, not before", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 110 }));
    expect(part("submenu")).toBeNull();
    vi.advanceTimersByTime(39);
    expect(part("submenu")).toBeNull();
    vi.advanceTimersByTime(1);
    expect(part("submenu")).not.toBeNull();
    expect(menu.isSubmenuOpen("colour")).toBe(true);
    expect(row("colour").getAttribute("aria-expanded")).toBe("true");
    expect(row("blue")).not.toBeNull();
    expect(changes).toEqual(["colour"]);
  });

  it("keeps the open row filled while its submenu is up, and only that row", () => {
    rows = [
      ...rows,
      {
        kind: "submenu",
        key: "size",
        label: "Size",
        rows: () => [{ kind: "action", key: "large", label: "Large", onSelect: () => undefined }],
      },
    ];
    menu.open(ANCHOR);
    expect(row("colour").classList.contains("bg-neutral-hover")).toBe(false);
    row("colour").click();
    expect(menu.isSubmenuOpen("colour")).toBe(true);
    expect(row("colour").classList.contains("bg-neutral-hover")).toBe(true);
    expect(row("size").classList.contains("bg-neutral-hover")).toBe(false);
  });

  it("does not open for a hover the pointer did not stay for", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 110 }));
    part("menu")!.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(100);
    expect(part("submenu")).toBeNull();
  });

  it("closes once the pointer has left the menu-and-submenu pair, after the grace", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 110 }));
    vi.advanceTimersByTime(40);
    expect(part("submenu")).not.toBeNull();
    part("submenu")!.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(219);
    expect(part("submenu")).not.toBeNull();
    vi.advanceTimersByTime(1);
    expect(part("submenu")).toBeNull();
    expect(menu.isOpen()).toBe(true);
    expect(changes).toEqual(["colour", null]);
  });

  it("survives the seam between the two boxes", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 110 }));
    vi.advanceTimersByTime(40);
    part("menu")!.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(100);
    part("submenu")!.dispatchEvent(new MouseEvent("mouseenter"));
    vi.advanceTimersByTime(500);
    expect(part("submenu")).not.toBeNull();
  });

  it("gives way to a row that opens nothing", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 110 }));
    vi.advanceTimersByTime(40);
    row("other").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 150 }));
    vi.advanceTimersByTime(40);
    expect(part("submenu")).toBeNull();
  });

  it("does not open for a row the pointer has already moved on from", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 110 }));
    // The pointer settles on a plain row before the intent delay has run out.
    vi.advanceTimersByTime(20);
    row("other").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 150 }));
    vi.advanceTimersByTime(100);
    expect(part("submenu")).toBeNull();
  });

  it("opens from keyboard focus and paints at once", () => {
    menu.open(ANCHOR);
    const owner = row("colour");
    // jsdom never reports `:focus-visible`, so stand in for what a Tab landing on the row
    // would report.
    owner.matches = (selector: string): boolean => selector === ":focus-visible";
    owner.dispatchEvent(new FocusEvent("focusin"));
    expect(part("submenu")).not.toBeNull();
    expect(menu.isSubmenuOpen("colour")).toBe(true);
  });

  it("stays up past every hover while the caller reports unfinished work in it", () => {
    menu = createMenu({ placement: "below", redraw: render, holdsSubmenuOpen: () => true });
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(part("submenu")).not.toBeNull();
    part("submenu")!.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(1000);
    expect(part("submenu")).not.toBeNull();
    row("other").dispatchEvent(new MouseEvent("mousemove", { bubbles: true, clientX: 110, clientY: 150 }));
    vi.advanceTimersByTime(100);
    expect(part("submenu")).not.toBeNull();
    row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(part("submenu")).toBeNull();
  });

  it("closes on a drift again once the caller's work is done", () => {
    let held = true;
    menu = createMenu({ placement: "below", redraw: render, holdsSubmenuOpen: () => held });
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    part("submenu")!.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(1000);
    expect(part("submenu")).not.toBeNull();
    held = false;
    part("submenu")!.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(220);
    expect(part("submenu")).toBeNull();
  });

  it("toggles on a click, for a touch screen with no hover to intend anything with", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(part("submenu")).not.toBeNull();
    row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(part("submenu")).toBeNull();
    expect(menu.isOpen()).toBe(true);
  });

  it("can be closed on its own, leaving the menu up", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(part("submenu")).not.toBeNull();
    menu.closeSubmenu();
    expect(part("submenu")).toBeNull();
    expect(menu.isOpen()).toBe(true);
  });

  it("goes with the menu when the menu closes", () => {
    menu.open(ANCHOR);
    row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(part("submenu")).not.toBeNull();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(part("submenu")).toBeNull();
    expect(part("menu")).toBeNull();
    expect(changes).toEqual(["colour", null]);
  });

  it("holds custom content when it is given content rather than rows", () => {
    rows = [{ kind: "submenu", key: "custom", label: "Custom", content: () => m("p", { class: "probe" }, "hello") }];
    menu.open(ANCHOR);
    row("custom").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(part("submenu")!.querySelector(".probe")?.textContent).toBe("hello");
  });

  describe("measured for real", () => {
    // jsdom lays nothing out, so these tests measure for it: the opening row sits at y=600
    // near the window's bottom, and the submenu's content height is the test's to move.
    const originalRect = HTMLElement.prototype.getBoundingClientRect;

    function measureSubmenusAt(contentHeight: () => number): void {
      HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement): DOMRect {
        if (this.getAttribute(MENU_ROW_ATTR) === "colour") return fakeRect(0, 600, 200, 32);
        if (this.getAttribute(MENU_PART_ATTR) !== "submenu") return originalRect.call(this);
        const styled = this.style.height;
        return fakeRect(0, 0, 200, styled === "" ? contentHeight() : parseFloat(styled));
      };
    }

    afterEach(() => {
      HTMLElement.prototype.getBoundingClientRect = originalRect;
    });

    it("keeps the height it filled while its list is filtered shorter", () => {
      let contentHeight = 500;
      measureSubmenusAt(() => contentHeight);
      menu.open(ANCHOR);
      row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
      const box = part("submenu")!;
      expect(box.style.height).toBe("330px");
      expect(box.style.top).toBe("432px");
      // The list is filtered down to a few rows.
      contentHeight = 100;
      render();
      expect(box.style.height).toBe("330px");
      expect(box.style.top).toBe("432px");
    });

    it("stays content-sized while it has never filled its cap", () => {
      measureSubmenusAt(() => 100);
      menu.open(ANCHOR);
      row("colour").dispatchEvent(new MouseEvent("click", { bubbles: true }));
      const box = part("submenu")!;
      expect(box.style.height).toBe("");
      expect(box.style.top).toBe("595px");
    });
  });
});

/** A button on the page that is a hover trigger of the menu's, as a caller spreading the trigger's attributes onto
 *  its element has it: every handler among them, listening. */
function addHoverTrigger(onBeforeOpen?: () => void, hoverOptions?: HoverTriggerOptions): HTMLButtonElement {
  const trigger = document.createElement("button");
  document.body.appendChild(trigger);
  for (const [name, handler] of Object.entries(menu.hoverTriggerAttrs(onBeforeOpen, hoverOptions))) {
    if (name.startsWith("on")) trigger.addEventListener(name.slice(2), handler as EventListener);
  }
  return trigger;
}

/** A fresh menu of one row with a hover trigger on the page, under fake timers; answers the trigger. */
function setUpHoverTrigger(onBeforeOpen: () => void, hoverOptions?: HoverTriggerOptions): HTMLButtonElement {
  vi.useFakeTimers();
  menu = createMenu({ placement: "below", redraw: render });
  rows = [{ kind: "action", key: "go", label: "Go", onSelect: vi.fn() }];
  return addHoverTrigger(onBeforeOpen, hoverOptions);
}

describe("a menu opened from a hover trigger", () => {
  let trigger: HTMLButtonElement;
  const onBeforeOpen = vi.fn();

  beforeEach(() => {
    onBeforeOpen.mockClear();
    trigger = setUpHoverTrigger(onBeforeOpen);
  });

  function fire(name: "mouseenter" | "mouseleave"): void {
    trigger.dispatchEvent(new MouseEvent(name));
  }

  it("opens once the pointer has rested, and lays no sheet", () => {
    fire("mouseenter");
    expect(menu.isOpen()).toBe(false);
    vi.advanceTimersByTime(40);
    expect(menu.isOpen()).toBe(true);
    expect(onBeforeOpen).toHaveBeenCalledTimes(1);
    expect(part("menu")).not.toBeNull();
    // No sheet: the chrome the trigger sits in has to stay hoverable behind the card.
    expect(part("sheet")).toBeNull();
  });

  it("does not open when the pointer leaves before the delay is out", () => {
    fire("mouseenter");
    fire("mouseleave");
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(false);
  });

  it("does not open when the trigger is pressed before the delay is out", () => {
    fire("mouseenter");
    trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(false);
    expect(onBeforeOpen).not.toHaveBeenCalled();
  });

  it("closes once the pointer has left the trigger and the card alike, and not before", () => {
    fire("mouseenter");
    vi.advanceTimersByTime(40);
    fire("mouseleave");
    // The seam between the two boxes: the card's enter cancels the count the leave started.
    part("menu")!.dispatchEvent(new MouseEvent("mouseenter"));
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(true);

    part("menu")!.dispatchEvent(new MouseEvent("mouseleave"));
    vi.advanceTimersByTime(219);
    expect(menu.isOpen()).toBe(true);
    vi.advanceTimersByTime(1);
    expect(menu.isOpen()).toBe(false);
  });

  it("closes on a press outside it, and leaves a press on its own trigger alone", () => {
    fire("mouseenter");
    vi.advanceTimersByTime(40);
    trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    expect(menu.isOpen()).toBe(true);

    document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    expect(menu.isOpen()).toBe(false);
  });

  it("closes on Escape", () => {
    fire("mouseenter");
    vi.advanceTimersByTime(40);
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(menu.isOpen()).toBe(false);
  });

  it("lays its sheet again once a click opens it", () => {
    fire("mouseenter");
    vi.advanceTimersByTime(40);
    expect(part("sheet")).toBeNull();
    menu.open(ANCHOR);
    expect(part("sheet")).not.toBeNull();
  });

  it("opens on a tap as well", () => {
    tap(trigger);
    vi.advanceTimersByTime(40);
    expect(menu.isOpen()).toBe(true);
  });
});

describe("a hover trigger that a tap does not open", () => {
  let trigger: HTMLButtonElement;
  const onBeforeOpen = vi.fn();

  beforeEach(() => {
    onBeforeOpen.mockClear();
    trigger = setUpHoverTrigger(onBeforeOpen, { opensOnTap: false });
  });

  function fire(name: "pointerenter" | "pointerleave", pointerType: string): void {
    trigger.dispatchEvent(new PointerEvent(name, { pointerType }));
  }

  it("never opens on a tap", () => {
    tap(trigger);
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(false);
    expect(onBeforeOpen).not.toHaveBeenCalled();
  });

  it.each(["mouse", "pen"])("opens once a %s has rested on it, and closes once it has left", (pointerType) => {
    fire("pointerenter", pointerType);
    expect(menu.isOpen()).toBe(false);
    vi.advanceTimersByTime(40);
    expect(menu.isOpen()).toBe(true);
    expect(onBeforeOpen).toHaveBeenCalledTimes(1);
    expect(part("sheet")).toBeNull();

    fire("pointerleave", pointerType);
    vi.advanceTimersByTime(219);
    expect(menu.isOpen()).toBe(true);
    vi.advanceTimersByTime(1);
    expect(menu.isOpen()).toBe(false);
  });

  it("stays open while the mouse crosses onto the card and straight back, and closes once it has left both", () => {
    fire("pointerenter", "mouse");
    vi.advanceTimersByTime(40);
    const card = part("menu")!;
    fire("pointerleave", "mouse");
    card.dispatchEvent(new MouseEvent("mouseenter"));
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(true);

    // A browser sends a move's pointer events before its mouse events: the trigger hears the mouse arrive before
    // the card hears it go.
    fire("pointerenter", "mouse");
    card.dispatchEvent(new MouseEvent("mouseleave", { relatedTarget: trigger }));
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(true);

    fire("pointerleave", "mouse");
    vi.advanceTimersByTime(220);
    expect(menu.isOpen()).toBe(false);
  });

  it("opens when the mouse arrives straight from a trigger of the menu's that a tap opens", () => {
    const other = addHoverTrigger();
    other.dispatchEvent(new MouseEvent("mouseenter"));
    // The browser's order again: this trigger hears the mouse arrive before the other hears it go.
    fire("pointerenter", "mouse");
    other.dispatchEvent(new MouseEvent("mouseleave", { relatedTarget: trigger }));
    vi.advanceTimersByTime(40);
    expect(menu.isOpen()).toBe(true);
    expect(onBeforeOpen).toHaveBeenCalledTimes(1);
  });

  it("does not open when the mouse leaves before the delay is out", () => {
    fire("pointerenter", "mouse");
    fire("pointerleave", "mouse");
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(false);
  });

  it("does not open when the trigger is pressed before the delay is out", () => {
    fire("pointerenter", "mouse");
    trigger.dispatchEvent(new PointerEvent("pointerdown", { pointerType: "mouse", bubbles: true }));
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(false);
    expect(onBeforeOpen).not.toHaveBeenCalled();
  });

  it("leaves a menu the mouse opened to the trigger's own click when the trigger is tapped", () => {
    fire("pointerenter", "mouse");
    vi.advanceTimersByTime(40);
    tap(trigger);
    vi.advanceTimersByTime(500);
    expect(menu.isOpen()).toBe(true);
    expect(onBeforeOpen).toHaveBeenCalledTimes(1);
  });
});

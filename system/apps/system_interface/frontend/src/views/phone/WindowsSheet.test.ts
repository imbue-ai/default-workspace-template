// @vitest-environment jsdom
/**
 * The phone's windows sheet: its search field narrows the rows past six windows, and once the field is gone (a
 * close brought the count down) every window is listed again; a row is shown from the keyboard as from a tap.
 */
import "../../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { STANDARD_WINDOW_SETTINGS } from "../../model/records";
import { INITIAL_AVATAR_STATE } from "../../reducers/desktopState";
import type { PhoneWindowRow } from "../../reducers/phone";
import { appRecord, windowRecord } from "../../testing/records";
import { WINDOW_SEARCH_THRESHOLD, WindowsSheet } from "./WindowsSheet";
import { shownText } from "../../testing/shownText";

afterEach(unmountViews);

const docs = appRecord("docs");
const notes = appRecord("notes");

function rows(count: number): PhoneWindowRow[] {
  return Array.from({ length: count }, (_, index) => {
    const app = index === 0 ? docs : notes;
    return { window: windowRecord(`win-${index}`, app.name, "/"), app, title: `${app.display_name} ${index}` };
  });
}

function mountSheet(
  sheetRows: readonly PhoneWindowRow[],
  query: string,
  onShow: (windowId: string) => void,
  shownWindowId: string | null = null,
  onOpenSomething: (() => void) | null = null,
): Element {
  return mountView(() =>
    m(WindowsSheet, {
      rows: sheetRows,
      shownWindowId,
      avatar: INITIAL_AVATAR_STATE,
      query,
      onQuery: () => undefined,
      onShow,
      onClose: () => undefined,
      onMenu: () => undefined,
      onCloseAll: () => undefined,
      onOpenSomething,
      onDismiss: () => undefined,
    }),
  );
}

function listedIds(sheetRows: readonly PhoneWindowRow[], query: string): string[] {
  const root = mountSheet(sheetRows, query, () => undefined);
  return [...root.querySelectorAll<HTMLElement>("[data-phone-window-row]")].map(
    (row) => row.dataset.phoneWindowRow ?? "",
  );
}

describe("the windows sheet's search", () => {
  it("narrows the rows while the field is offered, and lists every window once it is not", () => {
    expect(listedIds(rows(WINDOW_SEARCH_THRESHOLD + 1), "docs")).toEqual(["win-0"]);
    expect(document.querySelector("[data-phone-window-search]")).not.toBeNull();
    unmountViews();

    expect(listedIds(rows(WINDOW_SEARCH_THRESHOLD), "docs")).toHaveLength(WINDOW_SEARCH_THRESHOLD);
    expect(document.querySelector("[data-phone-window-search]")).toBeNull();
  });
});

describe("a windows-sheet row from the keyboard", () => {
  it("shows its window on Enter or Space, and leaves the keys of its kebab to the kebab", () => {
    const onShow = vi.fn<(windowId: string) => void>();
    const root = mountSheet(rows(2), "", onShow);
    const row = root.querySelector<HTMLElement>('[data-phone-window-row="win-1"]');
    const kebab = root.querySelector<HTMLElement>('[data-phone-window-menu="win-1"]');
    if (row === null || kebab === null) throw new Error("no row");

    for (const key of ["Enter", " "]) row.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    kebab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));

    expect(onShow.mock.calls).toEqual([["win-1"], ["win-1"]]);
  });
});

describe("the windows sheet's row icon", () => {
  it("is a preview frame's outline for a preview window, and the app's own glyph otherwise", () => {
    const sketch = appRecord("docs", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "preview" } });
    const root = mountSheet([{ ...rows(1)[0], app: sketch, title: "Sketch: Inbox" }, rows(2)[1]], "", () => undefined);
    const outlined = (id: string) =>
      root.querySelector(`[data-phone-window-row="${id}"]`)?.querySelector("[data-preview-outline]") ?? null;
    expect(outlined("win-0")).not.toBeNull();
    expect(outlined("win-1")).toBeNull();
    // Beside the outline the row shows the name alone; the kind is still read out.
    const row = root.querySelector('[data-phone-window-row="win-0"]');
    expect(shownText(row)).toBe("Inbox");
    expect(row?.textContent).toContain("Sketch: Inbox");
  });
});

describe("the windows sheet's row for the window on screen", () => {
  it("is the current row: marked for assistive tech and on the selected fill, and no other row is", () => {
    const root = mountSheet(rows(2), "", () => undefined, "win-1");
    const shown = root.querySelector<HTMLElement>('[data-phone-window-row="win-1"]');
    const other = root.querySelector<HTMLElement>('[data-phone-window-row="win-0"]');
    expect(shown?.getAttribute("aria-current")).toBe("true");
    expect(shown?.classList.contains("bg-surface-selected")).toBe(true);
    expect(other?.hasAttribute("aria-current")).toBe(false);
    expect(other?.classList.contains("bg-surface-selected")).toBe(false);
  });
});

describe("the windows sheet's way to the start sheet", () => {
  it("leads the list with a row that opens it, where the bar has no plus", () => {
    const onOpenSomething = vi.fn();
    const root = mountSheet(rows(2), "", () => undefined, null, onOpenSomething);

    const row = root.querySelector<HTMLElement>("[data-phone-open-something]");
    expect(row?.textContent).toBe("Open something");
    // Ahead of the windows, and not one of them: it is neither listed nor filtered with them.
    expect(row?.compareDocumentPosition(root.querySelector("[data-phone-window-row]") as Node)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(row?.hasAttribute("data-phone-window-row")).toBe(false);
    row?.click();
    expect(onOpenSomething).toHaveBeenCalledOnce();
  });

  it("draws no such row where the bar's own plus opens it", () => {
    const root = mountSheet(rows(2), "", () => undefined);
    expect(root.querySelector("[data-phone-open-something]")).toBeNull();
  });
});

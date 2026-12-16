// @vitest-environment jsdom
import m from "mithril";
import { describe, expect, it, vi } from "vitest";
import type { Suggestion } from "../models/Suggestions";
import {
  suggestionLine,
  type SuggestionLineAttrs,
  suggestionPills,
  SuggestionStrip,
  type SuggestionStripAttrs,
  suggestionsOffNotice,
} from "./SuggestionStrip";

const START: Suggestion[] = [
  { suggestion_id: "start-describe", label: "Describe what you want to make", is_recommended: false },
  { suggestion_id: "start-showcase", label: "See what others have made", is_recommended: false },
  { suggestion_id: "start-learn", label: "Learn about Studio", is_recommended: false },
];

function renderStrip(overrides: Partial<SuggestionStripAttrs> = {}): {
  root: HTMLElement;
  attrs: SuggestionStripAttrs;
} {
  const attrs: SuggestionStripAttrs = {
    placement: "next_step",
    suggestions: START,
    isOpen: true,
    onPick: vi.fn(),
    onToggle: vi.fn(),
    onDisable: vi.fn(),
    ...overrides,
  };
  const root = document.createElement("div");
  m.render(root, m(SuggestionStrip, attrs));
  return { root, attrs };
}

function pills(root: HTMLElement): HTMLButtonElement[] {
  return [...root.querySelectorAll<HTMLButtonElement>(".suggestion-pill")];
}

function lineToggle(root: HTMLElement): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>(".suggestion-line-toggle");
}

function disableLink(root: HTMLElement): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>(".suggestion-strip-disable");
}

/** A new-chat strip as the page draws one: its pills always shown, with nothing to fold them away. */
function renderNewChatStrip(overrides: Partial<SuggestionStripAttrs> = {}): {
  root: HTMLElement;
  attrs: SuggestionStripAttrs;
} {
  return renderStrip({ placement: "new_chat", onToggle: null, ...overrides });
}

function renderLine(overrides: Partial<SuggestionLineAttrs> = {}): HTMLElement {
  const root = document.createElement("div");
  m.render(
    root,
    suggestionLine({
      label: "Suggestions",
      count: 3,
      isOpen: true,
      onToggle: vi.fn(),
      onDisable: vi.fn(),
      disableName: "Disable suggestions",
      ...overrides,
    }),
  );
  return root;
}

describe("the pills of a set", () => {
  it("are a list from the left, one to a row and all as wide as the widest", () => {
    const root = document.createElement("div");
    m.render(root, suggestionPills(START, vi.fn()));
    const list = root.querySelector<HTMLElement>(".suggestion-strip-pills");

    // A column whose items stretch is one pill to a row, each as wide as what holds the list. Nothing pushes the
    // list to the right: it starts where what holds it does.
    expect([...list!.classList]).toEqual(expect.arrayContaining(["flex", "flex-col", "items-stretch", "w-full"]));
    expect(list!.classList.contains("ml-auto")).toBe(false);
    expect(list!.classList.contains("flex-wrap")).toBe(false);
    expect([...list!.children].map((child) => child.tagName)).toEqual(["BUTTON", "BUTTON", "BUTTON"]);
  });

  it("draws each suggestion as a pill, in order, and a click picks that suggestion", () => {
    const onPick = vi.fn();
    const root = document.createElement("div");
    m.render(root, suggestionPills(START, onPick));

    expect(pills(root).map((pill) => pill.textContent)).toEqual(START.map((suggestion) => suggestion.label));

    pills(root)[2].click();
    expect(onPick).toHaveBeenCalledExactlyOnceWith(START[2]);
  });

  it("holds a pill's words in a label of their own, with its number left to the page's style", () => {
    const root = document.createElement("div");
    m.render(root, suggestionPills(START, vi.fn()));

    // The number before a label is drawn by the stylesheet, so a pill's text is its suggestion's label and nothing
    // else; the label is the element the strip is lined up with the composer's text by.
    for (const [index, pill] of pills(root).entries()) {
      const label = pill.querySelector<HTMLElement>(".suggestion-pill-label");
      expect([...pill.children]).toEqual([label]);
      expect(label?.textContent).toBe(START[index].label);
    }
  });

  it("checks off the suggestion that was picked: a check before its label, pressed, and not to be picked again", () => {
    const onPick = vi.fn();
    const root = document.createElement("div");
    m.render(root, suggestionPills(START, onPick, START[1]));

    const [first, picked, last] = pills(root);
    expect(picked.classList.contains("suggestion-pill--picked")).toBe(true);
    expect(picked.disabled).toBe(true);
    expect(picked.getAttribute("aria-pressed")).toBe("true");
    // The check is a drawing in front of the label, so the pill's text is still its suggestion's label alone.
    expect([...picked.children].map((child) => child.className)).toEqual([
      "suggestion-pill-check",
      "suggestion-pill-label",
    ]);
    expect(picked.querySelector(".suggestion-pill-check svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(picked.textContent).toBe(START[1].label);
    picked.click();
    expect(onPick).not.toHaveBeenCalled();

    // The others are what they were, and still to be picked.
    for (const pill of [first, last]) {
      expect(pill.classList.contains("suggestion-pill--picked")).toBe(false);
      expect(pill.disabled).toBe(false);
      expect(pill.hasAttribute("aria-pressed")).toBe(false);
      expect(pill.querySelector(".suggestion-pill-check")).toBeNull();
    }
    last.click();
    expect(onPick).toHaveBeenCalledExactlyOnceWith(START[2]);
  });

  it("checks off none of a set nothing was picked from", () => {
    const root = document.createElement("div");
    m.render(root, suggestionPills(START, vi.fn()));

    expect(root.querySelector(".suggestion-pill--picked")).toBeNull();
    expect(root.querySelector(".suggestion-pill-check")).toBeNull();
  });

  it("draws every suggestion of a long set", () => {
    const long: Suggestion[] = ["One", "Two", "Three", "Four", "Five"].map((label) => ({
      suggestion_id: label.toLowerCase(),
      label,
      is_recommended: false,
    }));
    const root = document.createElement("div");
    m.render(root, suggestionPills(long, vi.fn()));

    expect(pills(root).map((pill) => pill.textContent)).toEqual(["One", "Two", "Three", "Four", "Five"]);
  });

  it("marks the recommended suggestion alone for the green look", () => {
    const root = document.createElement("div");
    m.render(
      root,
      suggestionPills(
        [
          { suggestion_id: "go", label: "Go with your recommendations", is_recommended: true },
          { suggestion_id: "wait", label: "Let me think about it", is_recommended: false },
        ],
        vi.fn(),
      ),
    );

    expect(pills(root).map((pill) => pill.classList.contains("suggestion-pill--recommended"))).toEqual([true, false]);
  });
});

describe("a strip", () => {
  it("is a group named for its placement, as wide as its widest pill", () => {
    const { root } = renderStrip();
    const strip = root.querySelector<HTMLElement>(".suggestion-strip")!;

    expect(strip.getAttribute("role")).toBe("group");
    expect(strip.getAttribute("aria-label")).toBe("Suggestions");
    expect(strip.getAttribute("data-placement")).toBe("next_step");
    expect([...strip.classList]).toEqual(expect.arrayContaining(["flex", "flex-col", "w-fit", "max-w-full"]));
    expect(renderNewChatStrip().root.querySelector(".suggestion-strip")?.getAttribute("aria-label")).toBe(
      "Things to try",
    );
  });

  it("holds its line over its pills, which alone rise in and scroll", () => {
    const { root, attrs } = renderStrip();
    const strip = root.querySelector<HTMLElement>(".suggestion-strip")!;
    const line = root.querySelector<HTMLElement>(".suggestion-line");
    const body = root.querySelector<HTMLElement>(".suggestion-strip-body");
    const scroll = root.querySelector<HTMLElement>(".suggestion-layer-scroll");

    expect([...strip.children]).toEqual([line, body]);
    expect([...body!.children]).toEqual([scroll]);
    expect([...scroll!.classList]).toEqual(expect.arrayContaining(["suggestion-rise", "overflow-y-auto", "min-h-0"]));
    expect(line!.closest(".suggestion-rise")).toBeNull();
    expect(pills(root).map((pill) => pill.textContent)).toEqual(START.map((suggestion) => suggestion.label));

    pills(root)[1].click();
    expect(attrs.onPick).toHaveBeenCalledExactlyOnceWith(START[1]);
  });
});

describe("the new-chat strip", () => {
  it("has its pills always shown, under a line that names them and switches the placement off", () => {
    const { root, attrs } = renderNewChatStrip();
    const strip = root.querySelector<HTMLElement>(".suggestion-strip");
    const line = root.querySelector<HTMLElement>(".suggestion-line");
    const name = line!.querySelector<HTMLElement>(".suggestion-line-label");
    const link = disableLink(root);

    expect(strip?.classList.contains("suggestion-strip--open")).toBe(true);
    expect(pills(root)).toHaveLength(START.length);
    // Its name is words alone, with nothing to fold the pills away; what switches it off is at the line's far end.
    expect([...line!.children]).toEqual([name, link]);
    expect(name?.tagName).toBe("SPAN");
    expect(name?.textContent).toBe("Things to try");
    expect(lineToggle(root)).toBeNull();
    expect(link?.textContent).toBe("Disable");
    expect(link?.getAttribute("aria-label")).toBe("Disable new chat suggestions");

    link!.click();
    expect(attrs.onDisable).toHaveBeenCalledTimes(1);
  });

  it("offers nothing to click on its line to a viewer who may not switch it off", () => {
    const { root } = renderNewChatStrip({ onDisable: null });
    const line = root.querySelector<HTMLElement>(".suggestion-line")!;

    expect(disableLink(root)).toBeNull();
    expect(line.querySelectorAll("button")).toHaveLength(0);
    expect(line.textContent).toBe("Things to try");
  });
});

describe("the next-step strip", () => {
  it("is, with its pills folded away, one quiet line saying how many suggestions wait", () => {
    const { root, attrs } = renderStrip({ isOpen: false });
    const strip = root.querySelector<HTMLElement>(".suggestion-strip")!;
    const toggle = lineToggle(root);

    expect(toggle?.textContent).toBe("Suggestions (3)");
    expect(toggle?.getAttribute("aria-expanded")).toBe("false");
    expect([...strip.children].map((child) => child.className.split(" ")[0])).toEqual(["suggestion-line"]);
    expect([...toggle!.parentElement!.children]).toEqual([toggle]);
    expect(pills(root)).toEqual([]);
    expect(disableLink(root)).toBeNull();
    expect(strip.classList.contains("suggestion-strip--collapsed")).toBe(true);
    expect(root.querySelector(".suggestion-strip--open")).toBeNull();

    toggle!.click();
    expect(attrs.onToggle).toHaveBeenCalledTimes(1);
  });

  it("counts the suggestions it folds away", () => {
    const { root } = renderStrip({ isOpen: false, suggestions: START.slice(0, 1) });

    expect(lineToggle(root)?.textContent).toBe("Suggestions (1)");
  });

  it("offers, with its pills shown, to fold them away and, at the line's far end, to switch them off", () => {
    const { root, attrs } = renderStrip();
    const toggle = lineToggle(root);
    const link = disableLink(root);

    expect(root.querySelector(".suggestion-strip--open")).not.toBeNull();
    // The line offers to hide the pills under it, and says what it hides in its name.
    expect(toggle?.textContent).toBe("Hide");
    expect(toggle?.getAttribute("aria-label")).toBe("Hide suggestions");
    expect(toggle?.getAttribute("aria-expanded")).toBe("true");
    expect(toggle?.querySelector(".suggestion-line-chevron svg")).not.toBeNull();
    // Short on the page, with what it switches off in its name.
    expect(link?.textContent).toBe("Disable");
    expect(link?.getAttribute("aria-label")).toBe("Disable suggestions");
    // The name first, what switches the placement off after it.
    expect([...toggle!.parentElement!.children]).toEqual([toggle, link]);

    link!.click();
    expect(attrs.onDisable).toHaveBeenCalledTimes(1);
    toggle!.click();
    expect(attrs.onToggle).toHaveBeenCalledTimes(1);
  });

  it("offers to switch them off to nobody but a viewer who may", () => {
    const { root } = renderStrip({ onDisable: null });

    expect(disableLink(root)).toBeNull();
    expect(lineToggle(root)?.textContent).toBe("Hide");
  });
});

describe("the line over a set of suggestions", () => {
  it("offers to hide the suggestions while they are shown, and names and counts them once they are folded away", () => {
    const shown = renderLine({ isOpen: true }).querySelector(".suggestion-line-toggle");
    const folded = renderLine({ isOpen: false }).querySelector(".suggestion-line-toggle");

    expect(shown?.textContent).toBe("Hide");
    expect(shown?.getAttribute("aria-label")).toBe("Hide suggestions");
    expect(folded?.textContent).toBe("Suggestions (3)");
    // Folded, its words say all there is to say.
    expect(folded?.hasAttribute("aria-label")).toBe(false);
  });

  it("offers no way to switch the placement off while the suggestions are folded away", () => {
    expect(disableLink(renderLine({ isOpen: false, count: 2 }))).toBeNull();
  });

  it("offers no way to switch the placement off where it is given none", () => {
    const root = renderLine({ onDisable: null });

    expect(disableLink(root)).toBeNull();
    expect(root.querySelector(".suggestion-line")?.textContent).toBe("Hide");
  });

  it("is words alone, with nothing to fold, where the suggestions are always shown", () => {
    const root = renderLine({ label: "Things to try", onToggle: null, onDisable: null });

    expect(root.querySelectorAll("button")).toHaveLength(0);
    expect(root.querySelector(".suggestion-line-chevron")).toBeNull();
    expect(root.querySelector(".suggestion-line")?.textContent).toBe("Things to try");
  });
});

describe("what each placement's strip says", () => {
  it("new_chat's line and its notice say what they do", () => {
    const { root: strip } = renderNewChatStrip();
    expect(strip.querySelector(".suggestion-line")?.textContent).toBe("Things to tryDisable");

    const root = document.createElement("div");
    m.render(root, suggestionsOffNotice("new_chat", vi.fn()));
    expect(root.querySelector(".suggestions-off-notice span")?.textContent).toBe("New chat suggestions are off.");
  });

  it("next_step's line and its notice say what they do", () => {
    const folded = renderStrip({ isOpen: false }).root;
    expect(folded.textContent).toBe("Suggestions (3)");

    const onUndo = vi.fn();
    const root = document.createElement("div");
    m.render(root, suggestionsOffNotice("next_step", onUndo));
    expect(root.querySelector(".suggestions-off-notice span")?.textContent).toBe("Next step suggestions are off.");
    const undo = root.querySelector<HTMLButtonElement>(".suggestions-off-undo");
    expect(undo?.textContent).toBe("Undo");
    undo!.click();
    expect(onUndo).toHaveBeenCalledTimes(1);
  });
});

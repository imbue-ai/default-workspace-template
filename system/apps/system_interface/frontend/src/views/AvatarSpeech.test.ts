// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { AvatarSpeech } from "./AvatarSpeech";
import type { AvatarSpeechAttrs } from "./AvatarSpeech";

const LINES = ["Here are a few tips on how to use Studio, while you wait!", "Enjoy!"] as const;
const AVATAR = { x: 100, y: 200, width: 56, height: 56 };
const FOCUSABLE = "a[href], button, input, select, textarea, [tabindex], [contenteditable]";

afterEach(() => {
  unmountViews();
  Reflect.deleteProperty(HTMLElement.prototype, "offsetHeight");
});

/** Lay every line out at 70px tall for the first and 49px for the second, as the prototype's bubble is. */
function measuredLayout(): void {
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement) {
      const line = this.dataset.avatarSpeechMeasure;
      return line === undefined ? 0 : line === LINES[0] ? 70 : 49;
    },
  });
}

function speech(root: HTMLElement): HTMLElement {
  return root.querySelector("[data-avatar-speech]") as HTMLElement;
}

function mount(attrs: () => AvatarSpeechAttrs): HTMLElement {
  return mountView(() => m(AvatarSpeech, attrs()));
}

describe("the avatar's speech", () => {
  it("is a polite live region at the avatar's right, centred on it, that takes no press", () => {
    const region = speech(mount(() => ({ avatar: AVATAR, lines: LINES, line: null })));
    expect(region.getAttribute("role")).toBe("status");
    expect(region.getAttribute("aria-live")).toBe("polite");
    expect(region.classList).toContain("pointer-events-none");
    expect(region.style.left).toBe(`${100 + 56 + 9}px`);
    expect(region.style.top).toBe(`${200 + 28}px`);
    expect(region.style.width).toBe("230px");
    // Between lines the region is there, saying nothing.
    expect(region.getAttribute("data-avatar-speech")).toBe("");
    expect(region.querySelector("[data-avatar-speech-bubble]")).toBeNull();
  });

  it("holds nothing to focus, and is neither inert nor hidden from assistive technology", () => {
    measuredLayout();
    const root = mount(() => ({ avatar: AVATAR, lines: LINES, line: LINES[0] }));
    m.redraw.sync();
    const region = speech(root);
    expect(region.querySelectorAll(FOCUSABLE)).toHaveLength(0);
    const bubble = region.querySelector("[data-avatar-speech-bubble]") as HTMLElement;
    const said = bubble.querySelector(".avatar-speech-line") as HTMLElement;
    for (let element: HTMLElement | null = said; element !== null; element = element.parentElement) {
      expect(element.hasAttribute("inert"), element.tagName).toBe(false);
      expect(element.getAttribute("aria-hidden"), element.tagName).toBeNull();
    }
  });

  it("draws the line said in a bubble sized to it, centred on the avatar, once it has been measured", () => {
    measuredLayout();
    let line: string | null = LINES[0];
    const root = mount(() => ({ avatar: AVATAR, lines: LINES, line }));
    m.redraw.sync();
    const region = speech(root);
    expect(region.getAttribute("data-avatar-speech")).toBe(LINES[0]);
    let bubble = region.querySelector("[data-avatar-speech-bubble]") as HTMLElement;
    expect(bubble.classList).not.toContain("invisible");
    expect(bubble.classList).toContain("px-4");
    expect(bubble.classList).toContain("py-3");
    expect(bubble.style.top).toBe("-35px");
    expect(bubble.querySelector("[data-tour-bubble]")).not.toBeNull();
    expect(bubble.querySelector('[data-tour-arrow="right"]')).not.toBeNull();
    expect(bubble.querySelector(".avatar-speech-line")?.textContent).toBe(LINES[0]);

    line = LINES[1];
    m.redraw.sync();
    bubble = region.querySelector("[data-avatar-speech-bubble]") as HTMLElement;
    expect(bubble.style.top).toBe("-24.5px");
    expect(bubble.querySelector(".avatar-speech-line")?.textContent).toBe(LINES[1]);
  });

  it("draws each new line as a new element, so it fades in afresh", () => {
    measuredLayout();
    let line: string | null = LINES[0];
    const root = mount(() => ({ avatar: AVATAR, lines: LINES, line }));
    m.redraw.sync();
    const first = root.querySelector(".avatar-speech-line");
    line = LINES[1];
    m.redraw.sync();
    const second = root.querySelector(".avatar-speech-line");
    expect(second).not.toBeNull();
    expect(second).not.toBe(first);
  });

  it("keeps a line unseen until its height is known", () => {
    const root = mount(() => ({ avatar: AVATAR, lines: LINES, line: LINES[0] }));
    const bubble = root.querySelector("[data-avatar-speech-bubble]") as HTMLElement;
    expect(bubble.classList).toContain("invisible");
  });

  it("measures every line from the start, out of sight of assistive technology", () => {
    const region = speech(mount(() => ({ avatar: AVATAR, lines: LINES, line: null })));
    const measures = [...region.querySelectorAll<HTMLElement>("[data-avatar-speech-measure]")];
    expect(measures.map((element) => element.textContent)).toEqual([...LINES]);
    expect(measures[0].parentElement?.getAttribute("aria-hidden")).toBe("true");
  });
});

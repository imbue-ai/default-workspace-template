// @vitest-environment jsdom
import "../testing/dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IMBUE_CHARACTER_TAG } from "./workspace_character";

/** Let the rAF loop run: the polyfill schedules on timers, and the rig reads a real clock, so both have to move. */
async function runFrames(count: number): Promise<void> {
  for (let i = 0; i < count; i++) {
    await vi.advanceTimersByTimeAsync(16);
  }
}

function placed(markup: string): HTMLElement {
  const holder = document.createElement("div");
  holder.innerHTML = markup;
  document.body.appendChild(holder);
  return holder.firstElementChild as HTMLElement;
}

function bodyPath(element: Element): string {
  return element.querySelector("[data-character-path]")?.getAttribute("d") ?? "";
}

beforeEach(() => {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
  vi.useFakeTimers();
});

afterEach(() => {
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("<imbue-character> on a plain page", () => {
  it("draws the shell's character at the size asked for, and keeps it moving", async () => {
    const element = placed(`<${IMBUE_CHARACTER_TAG} mood="working" size="96"></${IMBUE_CHARACTER_TAG}>`);
    await runFrames(2);
    const svg = element.querySelector("svg");
    expect(svg?.getAttribute("data-avatar-kind")).toBe("character");
    expect(svg?.getAttribute("width")).toBe("96");
    const first = bodyPath(element);
    expect(first.length).toBeGreaterThan(0);

    await runFrames(40);
    expect(bodyPath(element)).not.toEqual(first);
  });

  it("keeps the same drawing when its mood changes, and stops animating once removed", async () => {
    const element = placed(`<${IMBUE_CHARACTER_TAG} mood="working"></${IMBUE_CHARACTER_TAG}>`);
    await runFrames(2);
    const path = element.querySelector("[data-character-path]");

    element.setAttribute("mood", "idle");
    await runFrames(2);
    expect(element.querySelector("[data-character-path]")).toBe(path);

    element.remove();
    const parked = path?.getAttribute("d");
    await runFrames(20);
    expect(path?.getAttribute("d")).toEqual(parked);
  });
});

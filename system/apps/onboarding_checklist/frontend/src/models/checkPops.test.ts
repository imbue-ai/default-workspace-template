// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import type { ChecklistItem } from "./ChecklistItems";
import { CheckPops } from "./checkPops";

const STORAGE_KEY = "onboarding-checklist-items-awaiting-pop";

function item(id: string, isDone: boolean): ChecklistItem {
  return { id, label: id, isDone };
}

afterEach(() => {
  window.sessionStorage.clear();
});

describe("which checks pop in", () => {
  it("pops an item shown not done and then done, and not one first shown done", () => {
    const pops = new CheckPops();
    pops.noteShown([item("tour", false), item("build_app", true)]);
    const poppingWhileNotDone = pops.isPopping(item("tour", false));

    pops.noteShown([item("tour", true), item("build_app", true)]);

    expect(poppingWhileNotDone).toBe(false);
    expect(pops.isPopping(item("tour", true))).toBe(true);
    expect(pops.isPopping(item("build_app", true))).toBe(false);
  });

  it("pops an item an earlier page of the session showed not done", () => {
    new CheckPops().noteShown([item("tour", false), item("build_app", false)]);

    const loadedAgain = new CheckPops();
    loadedAgain.noteShown([item("tour", true), item("build_app", false)]);

    expect(loadedAgain.isPopping(item("tour", true))).toBe(true);
    expect(loadedAgain.isPopping(item("build_app", false))).toBe(false);
  });

  it("keeps the pop on the page that played it, and plays it on no page loaded after", () => {
    const pops = new CheckPops();
    pops.noteShown([item("tour", false)]);
    pops.noteShown([item("tour", true)]);

    pops.notePopPlayed("tour");

    expect(pops.isPopping(item("tour", true))).toBe(true);
    expect(new CheckPops().isPopping(item("tour", true))).toBe(false);
  });

  it("plays the pop on a page loaded before it played to its end", () => {
    const pops = new CheckPops();
    pops.noteShown([item("tour", false)]);
    pops.noteShown([item("tour", true)]);

    expect(new CheckPops().isPopping(item("tour", true))).toBe(true);
  });

  it("pops again an item that went back to not done after its pop played", () => {
    const pops = new CheckPops();
    pops.noteShown([item("build_app", false)]);
    pops.noteShown([item("build_app", true)]);
    pops.notePopPlayed("build_app");

    pops.noteShown([item("build_app", false)]);

    expect(pops.isPopping(item("build_app", true))).toBe(true);
    expect(new CheckPops().isPopping(item("build_app", true))).toBe(true);
  });

  it("reads a stored value that is not a list of ids as none", () => {
    window.sessionStorage.setItem(STORAGE_KEY, '{"tour": true}');
    const fromAnObject = new CheckPops().isPopping(item("tour", true));
    window.sessionStorage.setItem(STORAGE_KEY, "not json");

    expect(fromAnObject).toBe(false);
    expect(new CheckPops().isPopping(item("tour", true))).toBe(false);
  });
});

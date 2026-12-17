// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import m from "mithril";

import { hoverTooltipAttrs, placeTooltip, setHoverTooltip } from "./hoverTooltip";
import { hoverTooltip, hoverTooltipText, shownTooltipText, unhoverTooltip } from "../testing/tooltip";

const VIEWPORT = { width: 1000, height: 800 };
const BUBBLE = { width: 100, height: 20 };

describe("placeTooltip", () => {
  it("centers the bubble under the trigger with a 6px gap", () => {
    const anchor = { left: 400, top: 300, bottom: 320, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT)).toEqual({ left: 370, top: 326 });
  });

  it("flips above the trigger when the bubble would overflow the bottom", () => {
    const anchor = { left: 400, top: 760, bottom: 790, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT)).toEqual({ left: 370, top: 734 });
  });

  it("stays below when flipping above would not fit either", () => {
    // A trigger taller than the viewport: neither side has room, so the bubble
    // keeps its natural place under the trigger and only the edge clamp applies.
    const anchor = { left: 400, top: 2, bottom: 795, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT)).toEqual({ left: 370, top: 801 });
  });

  it("clamps to 6px from the left edge for a trigger against it", () => {
    const anchor = { left: 0, top: 300, bottom: 320, width: 20 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT).left).toBe(6);
  });

  it("clamps to 6px from the right edge for a trigger against it", () => {
    const anchor = { left: 980, top: 300, bottom: 320, width: 20 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT).left).toBe(894);
  });

  it("clamps to 6px from the top for a trigger scrolled off the top", () => {
    const anchor = { left: 400, top: -60, bottom: -30, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT).top).toBe(6);
  });

  it("prefers the left clamp when the bubble is wider than the viewport", () => {
    const anchor = { left: 400, top: 300, bottom: 320, width: 40 };
    expect(placeTooltip(anchor, { width: 1200, height: 20 }, VIEWPORT).left).toBe(6);
  });

  it('defaults to the same result as an explicit "below" placement', () => {
    const anchor = { left: 400, top: 300, bottom: 320, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT)).toEqual(placeTooltip(anchor, BUBBLE, VIEWPORT, "below"));
  });
});

describe("placeTooltip above placement", () => {
  it("centers the bubble over the trigger with a 6px gap", () => {
    const anchor = { left: 400, top: 300, bottom: 320, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "above")).toEqual({ left: 370, top: 274 });
  });

  it("flips below the trigger when the bubble would overflow the top", () => {
    const anchor = { left: 400, top: 10, bottom: 40, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "above")).toEqual({ left: 370, top: 46 });
  });

  it("stays above when flipping below would not fit either", () => {
    // A trigger taller than the viewport: neither side has room, so only the edge clamp
    // applies.
    const anchor = { left: 400, top: 5, bottom: 795, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "above")).toEqual({ left: 370, top: 6 });
  });

  it("clamps to 6px from the right edge for a trigger against it", () => {
    const anchor = { left: 980, top: 300, bottom: 320, width: 20 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "above").left).toBe(894);
  });
});

describe("placeTooltip right placement", () => {
  it("sits beside the trigger with a 6px gap, vertically centered on it", () => {
    const anchor = { left: 400, top: 300, bottom: 320, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "right")).toEqual({ left: 446, top: 300 });
  });

  it("flips to the trigger's left when the bubble would overflow the right edge", () => {
    const anchor = { left: 950, top: 300, bottom: 320, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "right")).toEqual({ left: 844, top: 300 });
  });

  it("never runs off the right edge even when the left flip has nowhere to go either", () => {
    // A bubble wide enough that neither the trigger's right nor its left has
    // room: the right-hand position wins (as the primary side), but the
    // right-edge clamp still pulls it back the last two pixels so the bubble
    // ends flush with the margin instead of hanging off the viewport.
    const anchor = { left: 50, top: 300, bottom: 320, width: 40 };
    expect(placeTooltip(anchor, { width: 900, height: 20 }, VIEWPORT, "right")).toEqual({ left: 94, top: 300 });
  });

  it("clamps to 6px from the top for a trigger scrolled off the top", () => {
    const anchor = { left: 400, top: -10, bottom: 10, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "right")).toEqual({ left: 446, top: 6 });
  });

  it("clamps to the bottom margin for a trigger against the bottom edge", () => {
    // Unlike the "below" placement's flip axis, right-placement clamps its
    // perpendicular (vertical) axis on both sides, so a low trigger cannot
    // push the bubble past the viewport's bottom edge either.
    const anchor = { left: 400, top: 790, bottom: 810, width: 40 };
    expect(placeTooltip(anchor, BUBBLE, VIEWPORT, "right")).toEqual({ left: 446, top: 774 });
  });
});

describe("hoverTooltipAttrs", () => {
  // Attached to the document: the tooltip listens at the document, so a detached
  // tree never sees the hover.
  const root = document.createElement("div");
  document.body.appendChild(root);

  afterEach(() => {
    m.render(root, []);
    vi.useRealTimers();
  });

  function renderButton(text: string | null): HTMLElement {
    m.render(root, m("button", { ...hoverTooltipAttrs(text) }, m("span", "Go")));
    return root.firstElementChild as HTMLElement;
  }

  it("follows its text to and from null across redraws of the same element", () => {
    vi.useFakeTimers();
    const button = renderButton(null);
    expect(hoverTooltipText(button)).toBeNull();

    expect(renderButton("Start")).toBe(button);
    expect(hoverTooltipText(button)).toBe("Start");

    expect(renderButton(null)).toBe(button);
    expect(hoverTooltipText(button)).toBeNull();
  });

  it("drops the tooltip when a redraw stops spreading the attrs at all", () => {
    vi.useFakeTimers();
    const button = renderButton("Start");
    expect(hoverTooltipText(button)).toBe("Start");

    // The shape that used to strand a tooltip: a caller that switches to `{}`
    // rather than passing null. Mithril patches the element and runs only the
    // new vnode's hooks, so nothing gets a chance to clean up -- the text has
    // to live somewhere mithril itself diffs.
    m.render(root, m("button", {}, m("span", "Go")));
    expect(root.firstElementChild).toBe(button);
    expect(hoverTooltipText(button)).toBeNull();
  });

  it("picks up a tooltip an element gains only on a later redraw", () => {
    vi.useFakeTimers();
    m.render(root, m("button", {}, m("span", "Go")));
    const button = root.firstElementChild as HTMLElement;
    expect(hoverTooltipText(button)).toBeNull();

    // The mirror image: the element exists before it has anything to say, so
    // there is no create hook to attach anything.
    expect(renderButton("Start")).toBe(button);
    expect(hoverTooltipText(button)).toBe("Start");
  });

  it("shows its bubble as the contract's tooltip part", () => {
    vi.useFakeTimers();
    const button = renderButton("Start");
    hoverTooltip(button);

    expect(document.querySelector<HTMLElement>(".hover-tooltip")?.dataset.part).toBe("tooltip");
    unhoverTooltip(button);
  });

  it("answers a hover over anything inside the trigger", () => {
    vi.useFakeTimers();
    const button = renderButton("Start");
    expect(hoverTooltipText(button.querySelector("span")!)).toBe("Start");
  });

  it("stays down after a click until the pointer leaves the trigger", () => {
    vi.useFakeTimers();
    const button = renderButton("Start");
    const label = button.querySelector("span")!;
    hoverTooltip(button);
    expect(shownTooltipText()).toBe("Start");

    // A click dismisses the bubble, and the pointer is still on the button.
    button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(shownTooltipText()).toBeNull();

    // Crossing between the button and its own label is movement within the trigger,
    // not an entry into it -- the bubble must not come back without the pointer leaving.
    label.dispatchEvent(new MouseEvent("mouseover", { bubbles: true, relatedTarget: button }));
    vi.runAllTimers();
    expect(shownTooltipText()).toBeNull();

    // Leaving and coming back does bring it back.
    expect(hoverTooltipText(button)).toBe("Start");
  });

  it("shows an optional second line under the first, in its own quieter text", () => {
    vi.useFakeTimers();
    m.render(
      root,
      m("button", { ...hoverTooltipAttrs("Up to date", "below", { detail: "Synced at 9:30 AM" }) }, "Go"),
    );
    const button = root.firstElementChild as HTMLElement;
    hoverTooltip(button);
    const bubble = document.querySelector<HTMLElement>(".hover-tooltip")!;
    expect(bubble.style.flexDirection).toBe("column");
    expect(bubble.querySelector(".hover-tooltip-detail")?.textContent).toBe("Synced at 9:30 AM");
    expect(bubble.firstElementChild?.textContent).toBe("Up to date");
    unhoverTooltip(button);

    // The next tooltip with one line is one line again.
    const single = renderButton("Start");
    hoverTooltip(single);
    expect(bubble.style.flexDirection).toBe("");
    expect(bubble.querySelector(".hover-tooltip-detail")).toBeNull();
    expect(shownTooltipText()).toBe("Start");
    unhoverTooltip(single);
  });

  it("wears the danger banner's colours for a danger tooltip, and the inverse ones again for the next plain one", () => {
    vi.useFakeTimers();
    m.render(
      root,
      m(
        "button",
        { ...hoverTooltipAttrs("Upload failed", "below", { tone: "danger", detail: "Out of space" }) },
        "Go",
      ),
    );
    const failed = root.firstElementChild as HTMLElement;
    hoverTooltip(failed);
    const bubble = document.querySelector<HTMLElement>(".hover-tooltip")!;
    expect(bubble.classList).toContain("bg-surface-danger");
    expect(bubble.classList).not.toContain("bg-surface-inverse");
    expect(bubble.getAttribute("data-tone")).toBe("danger");
    expect(bubble.querySelector(".hover-tooltip-detail")?.classList).not.toContain("text-content-inverse-subtle");
    unhoverTooltip(failed);

    const plain = renderButton("Start");
    hoverTooltip(plain);
    expect(bubble.classList).toContain("bg-surface-inverse");
    expect(bubble.classList).not.toContain("bg-surface-danger");
    expect(bubble.hasAttribute("data-tone")).toBe(false);
    unhoverTooltip(plain);
  });

  it("drops the tone attribute along with the text", () => {
    expect(hoverTooltipAttrs(null, "below", { tone: "danger" })["data-hover-tooltip-tone"]).toBeNull();
    expect(hoverTooltipAttrs("Failed", "below", { tone: "danger" })["data-hover-tooltip-tone"]).toBe("danger");
    expect(hoverTooltipAttrs("Fine")["data-hover-tooltip-tone"]).toBeNull();
  });

  it("follows a change to the second line alone while the bubble is up", async () => {
    vi.useFakeTimers();
    const render = (detail: string): HTMLElement => {
      m.render(root, m("button", { ...hoverTooltipAttrs("Syncing", "below", { detail }) }, "Go"));
      return root.firstElementChild as HTMLElement;
    };
    const button = render("10% done");
    hoverTooltip(button);
    expect(render("40% done")).toBe(button);
    await Promise.resolve();
    expect(document.querySelector(".hover-tooltip-detail")?.textContent).toBe("40% done");
    unhoverTooltip(button);
  });

  it("follows a text change on its trigger while the bubble is up", async () => {
    vi.useFakeTimers();
    const button = renderButton("Starting");
    hoverTooltip(button);
    expect(shownTooltipText()).toBe("Starting");

    // What the dock's status dot does when an app's status changes under a resting pointer.
    expect(renderButton("Running")).toBe(button);
    await Promise.resolve();
    expect(shownTooltipText()).toBe("Running");

    unhoverTooltip(button);
  });

  it("takes the bubble down when its trigger stops offering a tooltip while it is up", async () => {
    vi.useFakeTimers();
    const button = renderButton("Starting");
    hoverTooltip(button);
    expect(shownTooltipText()).toBe("Starting");

    // What the launcher's tiles do when the apps arrive under a resting pointer: the row
    // stays, the explanation for it does not.
    expect(renderButton(null)).toBe(button);
    await Promise.resolve();
    expect(shownTooltipText()).toBeNull();

    unhoverTooltip(button);
  });

  it("takes the bubble down with an element that leaves the document while it is up", async () => {
    vi.useFakeTimers();
    // Hand-built DOM, as the lightbox and the dock's tab strip build it.
    const button = document.createElement("button");
    document.body.appendChild(button);
    setHoverTooltip(button, "Download");
    hoverTooltip(button);
    expect(shownTooltipText()).toBe("Download");

    // Torn out from under the pointer, which fires no leave event of its own,
    // and -- the point of the change -- has no teardown call to forget either.
    button.remove();
    await Promise.resolve();
    expect(shownTooltipText()).toBeNull();
  });

  it("keeps a bubble up when focus moves somewhere else entirely", () => {
    vi.useFakeTimers();
    const elsewhere = document.createElement("input");
    document.body.appendChild(elsewhere);
    const button = renderButton("Start");
    hoverTooltip(button);
    expect(shownTooltipText()).toBe("Start");

    // A rename editor opening, or a dialog taking focus, is not the pointer
    // leaving the thing it is resting on. ``focusout`` bubbles to the document,
    // so the tooltip has to tell its own trigger's blur from anyone else's.
    elsewhere.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    expect(shownTooltipText()).toBe("Start");

    button.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    expect(shownTooltipText()).toBeNull();
    elsewhere.remove();
  });

  it("hangs the bubble off the trigger's top edge when it asks to sit above", () => {
    vi.useFakeTimers();
    // jsdom measures every element as zero-sized, so the trigger's box is stubbed and the bubble's
    // stays empty: the two placements then differ only in which edge they hang the 6px gap off,
    // which is exactly the wiring under test.
    const box = { left: 400, top: 300, bottom: 320, width: 40, height: 20 } as DOMRect;
    m.render(root, m("button", { ...hoverTooltipAttrs("Plan", "above") }, m("span", "Go")));
    const button = root.firstElementChild as HTMLElement;
    button.getBoundingClientRect = () => box;
    hoverTooltip(button);
    const bubble = document.querySelector<HTMLElement>(".hover-tooltip")!;
    expect(bubble.style.top).toBe("294px");
    unhoverTooltip(button);

    // The default is unchanged: under the trigger, same gap.
    m.render(root, m("button", { ...hoverTooltipAttrs("Plan") }, m("span", "Go")));
    const belowTrigger = root.firstElementChild as HTMLElement;
    belowTrigger.getBoundingClientRect = () => box;
    hoverTooltip(belowTrigger);
    expect(bubble.style.top).toBe("326px");
    unhoverTooltip(belowTrigger);
  });

  it("wraps at the width a trigger asks for, and at the shared one otherwise", () => {
    vi.useFakeTimers();
    m.render(root, m("button", { ...hoverTooltipAttrs("A longer explanation", "right", { maxWidth: 220 }) }));
    const narrow = root.firstElementChild as HTMLElement;
    hoverTooltip(narrow);
    const bubble = document.querySelector<HTMLElement>(".hover-tooltip")!;
    expect(bubble.style.maxWidth).toBe("220px");
    unhoverTooltip(narrow);

    m.render(root, m("button", { ...hoverTooltipAttrs("Plan") }));
    const plain = root.firstElementChild as HTMLElement;
    hoverTooltip(plain);
    expect(bubble.style.maxWidth).toBe("");
    unhoverTooltip(plain);
  });

  it("keeps a bubble on one line for a trigger that asks, and wraps the next one again", () => {
    vi.useFakeTimers();
    m.render(
      root,
      m("button", { ...hoverTooltipAttrs("CPU 42% at 14:02", "below", { wrap: "nowrap", maxWidth: 120 }) }),
    );
    const oneLine = root.firstElementChild as HTMLElement;
    hoverTooltip(oneLine);
    const bubble = document.querySelector<HTMLElement>(".hover-tooltip")!;
    expect(bubble.style.whiteSpace).toBe("nowrap");
    expect(bubble.style.maxWidth).toBe("none");
    unhoverTooltip(oneLine);

    m.render(root, m("button", { ...hoverTooltipAttrs("Plan") }));
    const plain = root.firstElementChild as HTMLElement;
    hoverTooltip(plain);
    expect(bubble.style.whiteSpace).toBe("");
    expect(bubble.style.maxWidth).toBe("");
    unhoverTooltip(plain);
  });

  it("stops offering a tooltip an imperative caller takes back", () => {
    vi.useFakeTimers();
    const button = document.createElement("button");
    document.body.appendChild(button);
    setHoverTooltip(button, "Download");
    expect(hoverTooltipText(button)).toBe("Download");

    setHoverTooltip(button, null);
    expect(hoverTooltipText(button)).toBeNull();
    button.remove();
  });
});

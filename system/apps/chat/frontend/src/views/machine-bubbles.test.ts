// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import m from "mithril";
import { setParticipantsForTesting } from "../models/Participants";
import { renderAgentProse, renderAgentTurn } from "./machine-bubbles";
import { PICKER_CONNECTORS } from "./StudioPickers";

vi.mock("../markdown", () => ({ MarkdownContent: { view: () => null } }));

afterEach(() => {
  setParticipantsForTesting(null, []);
});

function render(node: m.Children): HTMLElement {
  const root = document.createElement("div");
  m.render(root, node);
  return root;
}

describe("renderAgentTurn", () => {
  it("draws the workspace agent's name over the stretch, its face beside the first piece, and the pieces down one column", () => {
    setParticipantsForTesting("owner", [
      {
        key: "workspace-agent",
        kind: "workspace_agent",
        display_name: "Atlas",
        profile_picture_url: "/api/participants/workspace-agent/picture",
        email: null,
        handle: "agent",
        color: "#000",
        is_owner: false,
        is_connected: true,
        last_seen: null,
        last_input_at: null,
      },
    ]);
    const root = render(
      renderAgentTurn([m("p.prose", { key: "prose" }, "words"), m("div.chips", { key: "chips" }, "chips")]),
    );

    expect(root.querySelector("[data-machine-header]")?.textContent).toBe("Atlas");
    const face = root.querySelector<HTMLElement>(".machine-face");
    expect(face?.querySelector("img")?.getAttribute("src")).toBe("/api/participants/workspace-agent/picture");
    expect(face?.style.width).toBe("24px");
    const column = root.querySelector("[data-agent-stretch]");
    expect([...(column?.children ?? [])].map((child) => child.className)).toEqual([
      expect.stringContaining("agent-rail"),
      "prose",
      "chips",
    ]);
  });

  it("wears a monogram before the roster has landed", () => {
    const root = render(renderAgentTurn([]));

    expect(root.querySelector("[data-machine-header]")?.textContent).toBe("Agent");
    const face = root.querySelector(".machine-face");
    expect(face?.querySelector("img")).toBeNull();
    expect(face?.textContent).toBe("A");
  });
});

describe("a staged stretch", () => {
  const staged = (isNameShown: boolean, isFaceShown: boolean): HTMLElement =>
    render(
      renderAgentTurn([m("p.prose", { key: "prose" }, "words")], {
        partClass: () => "",
        isNameShown,
        isFaceShown,
        overlay: m("div", { "data-overlay": "" }),
      }),
    );
  const isHidden = (element: Element | null): boolean => element?.classList.contains("opacity-0") === true;

  it("holds its name, face and line back until it is told to show them, fading each in", () => {
    const held = staged(false, false);
    expect(isHidden(held.querySelector("[data-machine-header]"))).toBe(true);
    expect(isHidden(held.querySelector(".machine-face"))).toBe(true);
    expect(isHidden(held.querySelector(".agent-rail"))).toBe(true);

    const named = staged(true, false);
    expect(isHidden(named.querySelector("[data-machine-header]"))).toBe(false);
    expect(isHidden(named.querySelector(".machine-face"))).toBe(true);

    const shown = staged(true, true);
    expect(isHidden(shown.querySelector(".machine-face"))).toBe(false);
    expect(isHidden(shown.querySelector(".agent-rail"))).toBe(false);
    expect(shown.querySelector(".machine-face")?.className).toContain("transition-opacity");
  });

  it("takes what it holds back away at once: only a part being shown carries a transition", () => {
    const held = staged(false, false);
    const shown = staged(true, true);
    for (const part of ["[data-machine-header]", ".machine-face", ".agent-rail"]) {
      expect(held.querySelector(part)?.className).not.toContain("transition-opacity");
      expect(shown.querySelector(part)?.className).toContain("transition-opacity");
    }
  });

  it("draws its overlay in the box the face sits in, after the column", () => {
    const root = staged(false, false);
    const overlay = root.querySelector("[data-overlay]");
    expect(overlay?.parentElement).toBe(root.querySelector(".machine-face")?.parentElement);
    expect(overlay?.previousElementSibling?.hasAttribute("data-agent-stretch")).toBe(true);
  });

  it("is drawn as usual when nothing stages it", () => {
    const root = render(renderAgentTurn([m("p.prose", { key: "prose" }, "words")]));
    expect(root.querySelector("[data-machine-header]")?.className).not.toContain("opacity");
    expect(root.querySelector(".machine-face")?.className).not.toContain("opacity");
    expect(root.querySelector(".agent-rail")?.className).not.toContain("opacity");
  });
});

describe("renderAgentProse", () => {
  const prose = (text: string, layout: "bubble" | "plain" = "bubble", isStretchHead = false): m.Vnode | null =>
    renderAgentProse({
      text,
      timestamp: "t",
      expansionKeyPrefix: "e1",
      layout,
      isStretchHead,
      chatId: "agent-1",
      isPickerLive: true,
    });

  it("draws nothing for whitespace-only text", () => {
    expect(prose("\n")).toBeNull();
    expect(prose(" \n\n ")).toBeNull();
    expect(prose("first\n\nsecond")).not.toBeNull();
  });

  it("draws a bubble on the stretch's line, its corner squared toward the face only when it opens the stretch", () => {
    const head = render(prose("words", "bubble", true)).querySelector("[data-machine-bubble]");
    expect(head?.getAttribute("data-rail-node")).toBe("box");
    expect(head?.className).toContain("rounded-tl-[4px]");
    expect(render(prose("words")).querySelector("[data-machine-bubble]")?.className).not.toContain("rounded-tl-[4px]");
  });

  it("draws a picker where the text carries its tag on a line of its own, live or not as it is told", () => {
    const withPicker = (isPickerLive: boolean): HTMLElement =>
      render(
        renderAgentProse({
          text: "**Which apps do you use most?**\n\n<studio_connector_picker/>",
          timestamp: "t",
          expansionKeyPrefix: "e1",
          layout: "bubble",
          isStretchHead: false,
          chatId: "agent-1",
          isPickerLive,
        }),
      );

    const live = withPicker(true);
    const pills = live.querySelectorAll<HTMLButtonElement>('[data-studio-picker="connector"] .studio-picker-pill');
    expect(pills).toHaveLength(PICKER_CONNECTORS.length + 1);
    expect([...pills].every((pill) => !pill.disabled)).toBe(true);
    expect(live.querySelector("[data-machine-bubble] [data-studio-picker]")).not.toBeNull();

    const earlier = withPicker(false).querySelectorAll<HTMLButtonElement>(".studio-picker-pill");
    expect([...earlier].every((pill) => pill.disabled)).toBe(true);
  });

  it("draws no picker for text without a tag", () => {
    expect(render(prose("words")).querySelector("[data-studio-picker]")).toBeNull();
  });

  it("draws plain text, off the line, inside a piece that holds it", () => {
    const root = render(prose("words", "plain"));
    expect(root.querySelector("[data-agent-prose]")).not.toBeNull();
    expect(root.querySelector("[data-machine-bubble]")).toBeNull();
    expect(root.querySelector("[data-rail-node]")).toBeNull();
  });
});

describe("renderAgentProse's usage line", () => {
  const prose = (usageLine: string | null = "Opus 5.5 · 2k in · 600 out"): HTMLElement =>
    render(
      renderAgentProse({
        text: "words",
        timestamp: "t",
        expansionKeyPrefix: "e1",
        layout: "bubble",
        isStretchHead: false,
        chatId: "agent-1",
        isPickerLive: false,
        usageLine,
      }),
    );

  it("keeps its row while unseen, so showing it on hover moves nothing below the reply", () => {
    const line = prose().querySelector<HTMLElement>(".agent-reply-usage");
    expect(line?.textContent).toBe("Opus 5.5 · 2k in · 600 out");
    expect(line?.parentElement?.hasAttribute("data-agent-prose")).toBe(true);
    // Faded out rather than taken out of the flow: the reply is the same height hovered or not.
    expect(line?.classList.contains("opacity-0")).toBe(true);
    expect(line?.classList.contains("hidden")).toBe(false);
    expect(line?.classList.contains("absolute")).toBe(false);
  });

  it("is never wider than the prose, cut short with its whole text in a tooltip", () => {
    const line = prose().querySelector<HTMLElement>(".agent-reply-usage");
    // No width of its own (so a short reply does not widen to fit it), the prose's width, and cut short there.
    for (const cls of ["w-0", "min-w-full", "max-w-full", "truncate"])
      expect(line?.classList.contains(cls)).toBe(true);
    expect(line?.classList.contains("whitespace-nowrap")).toBe(false);
    expect(line?.getAttribute("data-hover-tooltip")).toBe("Opus 5.5 · 2k in · 600 out");
  });

  it("shows on hover, on focus inside the reply and on a touchscreen, and is read out", () => {
    const root = prose();
    const line = root.querySelector<HTMLElement>(".agent-reply-usage");
    for (const cls of [
      "group-hover/reply:opacity-100",
      "group-focus-within/reply:opacity-100",
      "pointer-coarse:opacity-100",
    ]) {
      expect(line?.classList.contains(cls)).toBe(true);
    }
    expect(line?.hasAttribute("aria-hidden")).toBe(false);
    expect(root.querySelector("[data-agent-prose]")?.classList.contains("group/reply")).toBe(true);
  });

  it("draws no line, and no hover host, for a reply that reports no usage", () => {
    const root = prose(null);
    expect(root.querySelector(".agent-reply-usage")).toBeNull();
    expect(root.querySelector("[data-agent-prose]")?.classList.contains("group/reply")).toBe(false);
  });
});

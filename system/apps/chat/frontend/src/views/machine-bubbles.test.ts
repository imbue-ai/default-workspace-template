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

describe("renderAgentProse copy button", () => {
  const bubble = (text: string, layout: "bubble" | "plain" = "bubble"): HTMLElement =>
    render(
      renderAgentProse({
        text,
        timestamp: "t",
        expansionKeyPrefix: "e1",
        layout,
        isStretchHead: false,
        chatId: "agent-1",
        isPickerLive: true,
      }),
    );

  /** What a click on the bubble's copy button puts on the clipboard. */
  async function copiedFrom(root: HTMLElement): Promise<string> {
    const writeText = vi.fn((_text: string) => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    try {
      root.querySelector<HTMLButtonElement>("[data-machine-bubble] > button[data-copy-message]")?.click();
      await Promise.resolve();
      expect(writeText).toHaveBeenCalledOnce();
      return writeText.mock.calls[0][0];
    } finally {
      Reflect.deleteProperty(navigator, "clipboard");
    }
  }

  it("sits to the right of the agent's bubble, which anchors it and shows it on hover", () => {
    const root = bubble("words");
    const host = root.querySelector("[data-machine-bubble]");
    expect(host?.className).toContain("relative");
    expect(host?.className).toContain("group/copyhost");
    const button = host?.querySelector(":scope > button[data-copy-message]");
    expect(button?.className).toContain("left-full");
  });

  it("copies the bubble's markdown as written, trimmed", async () => {
    expect(await copiedFrom(bubble("\n**Bold** and `code`\n\n- one\n- two\n"))).toBe(
      "**Bold** and `code`\n\n- one\n- two",
    );
  });

  it("copies the words around a picker without the picker's tag", async () => {
    const text = "**Which apps do you use most?**\n\n<studio_connector_picker/>\n\nPick any.";
    expect(await copiedFrom(bubble(text))).toBe("**Which apps do you use most?**\n\nPick any.");
  });

  it("draws no copy button for a bubble that is only a picker", () => {
    const root = bubble("<studio_connector_picker/>");
    expect(root.querySelector("[data-studio-picker]")).not.toBeNull();
    expect(root.querySelector("[data-copy-message]")).toBeNull();
  });

  it("draws no copy button on plain prose inside a piece that holds it", () => {
    expect(bubble("words", "plain").querySelector("[data-copy-message]")).toBeNull();
  });
});

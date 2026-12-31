// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import m from "mithril";
import type { AssistantMessageEvent } from "../models/Response";
import type { AnchoredCard } from "./anchored-cards";
import { ProgressBlock } from "./ProgressBlock";
import type { StepNode, TimelineItem } from "./turn-grouping";

function agentMsg(id: string, text: string): AssistantMessageEvent {
  return {
    timestamp: id,
    type: "assistant_message",
    event_id: id,
    source: "test",
    model: "m",
    text,
    tool_calls: [],
    stop_reason: null,
    usage: null,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
    api_error_message: null,
  };
}

function step(ticketId: string, title: string, events: AssistantMessageEvent[]): TimelineItem {
  const node: StepNode = {
    ticket_id: ticketId,
    title,
    status: "done",
    summary: null,
    narration: null,
    is_carryover: false,
    is_frontier: false,
    events,
  };
  return { kind: "step", step: node };
}

function card(key: string, afterEventId: string): AnchoredCard {
  return { key, afterEventId, render: () => m("div", { "data-card": key }, `card ${key}`) };
}

/** The block mounted, as the page mounts it. */
function renderBlock(
  items: TimelineItem[],
  cards: AnchoredCard[],
  trailingReply: AssistantMessageEvent[] = [],
  liveStepId: string | null = null,
): HTMLElement {
  const cardsByEventId = new Map<string, AnchoredCard[]>();
  for (const c of cards) cardsByEventId.set(c.afterEventId, [...(cardsByEventId.get(c.afterEventId) ?? []), c]);
  const root = document.createElement("div");
  m.render(
    root,
    m(ProgressBlock, {
      id: "progress-test",
      items,
      trailing_reply: trailingReply,
      toolResults: new Map(),
      chatId: "agent-1",
      liveStepId,
      cardsByEventId,
    }),
  );
  return root;
}

/** The block's pieces top to bottom: a run of steps by its steps' titles, a card by its key. */
function pieces(root: HTMLElement): string[] {
  const block = root.querySelector(".progress-block");
  if (block === null) throw new Error("no progress block was drawn");
  return [...block.children].map((child) => {
    const cardKey = child.querySelector("[data-card]")?.getAttribute("data-card");
    if (cardKey !== undefined && cardKey !== null) return `card ${cardKey}`;
    if (child.classList.contains("pv--timeline")) {
      const titles = [...child.querySelectorAll(".pv-tl-node--step button")].map((b) => b.textContent?.trim());
      return `steps: ${titles.join(", ")}`;
    }
    return child.className;
  });
}

describe("a card in a turn's progress block", () => {
  it("stands right under the step holding its message, splitting the run of steps, while the step is folded", () => {
    const root = renderBlock(
      [step("s1", "Save the note", [agentMsg("a1", "Saving it.")]), step("s2", "Tidy up", [agentMsg("a2", "Done.")])],
      [card("k1", "a1")],
    );

    expect(pieces(root)).toEqual(["steps: Save the note", "card k1", "steps: Tidy up"]);
    expect(root.querySelector(".pv-tl-expanded")).toBeNull();
  });

  it("stands under the live step while the agent is still working in it", () => {
    const done = step("s1", "Read the notes", [agentMsg("a1", "Read them.")]);
    const live = step("s2", "Save the note", [agentMsg("a2", "Saving it.")]);
    if (live.kind === "step") live.step = { ...live.step, status: "active", is_frontier: true };

    expect(pieces(renderBlock([done, live], [card("k1", "a2")], [], "s2"))).toEqual([
      "steps: Read the notes, Save the note",
      "card k1",
    ]);
  });

  it("follows work done with no step open, and the wrap-up reply, each where its message stands", () => {
    const ungrouped: TimelineItem = { kind: "ungrouped", key: "ung-0", events: [agentMsg("a0", "Looking first.")] };
    const root = renderBlock(
      [ungrouped, step("s1", "Save the note", [agentMsg("a1", "Saving it.")])],
      [card("k0", "a0"), card("k2", "a2")],
      [agentMsg("a2", "Saved."), agentMsg("a3", "Anything else?")],
    );

    expect(pieces(root)).toEqual([
      expect.stringContaining("pv-ungrouped"),
      "card k0",
      "steps: Save the note",
      expect.stringContaining("pv-final"),
      "card k2",
      expect.stringContaining("pv-final"),
    ]);
  });

  it("follows a permission request lifted out of its step", () => {
    const request: AssistantMessageEvent = {
      ...agentMsg("a1", ""),
      tool_calls: [{ tool_call_id: "c1", tool_name: "Bash", input_chars: 96, display: "permission_request" }],
    };
    const permission: TimelineItem = {
      kind: "permission",
      event: request,
      resolutionsByRequestId: new Map(),
      secretNotesByRequestId: new Map(),
    };

    expect(pieces(renderBlock([step("s1", "Read the mail", []), permission], [card("k1", "a1")]))).toEqual([
      "steps: Read the mail",
      "pv-permission",
      "card k1",
    ]);
  });
});

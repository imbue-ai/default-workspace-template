// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import m from "mithril";
import type { AgentSwitchEvent, AssistantMessageEvent, TranscriptEvent, UserMessageEvent } from "../models/Response";
import { placeCards, renderAnchoredCard, type AnchoredCard } from "./anchored-cards";

function userMsg(id: string): UserMessageEvent {
  return { timestamp: id, type: "user_message", event_id: id, source: "test", role: "user", content: "hello" };
}

function agentMsg(id: string): AssistantMessageEvent {
  return {
    timestamp: id,
    type: "assistant_message",
    event_id: id,
    source: "test",
    model: "m",
    text: "working",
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

/** A switch that folded the person's message into the successor's prompt. */
function agentSwitch(id: string): AgentSwitchEvent {
  return {
    timestamp: id,
    type: "agent_switch",
    event_id: id,
    source: "chat",
    agent_id: "agent-b",
    from_agent_id: "agent-a",
    to_agent_id: "agent-b",
    from_harness: "claude",
    to_harness: "codex",
    seq: 1,
    message_id: "m1",
    message: "now save it",
    is_fresh_start: false,
  };
}

function card(key: string, afterEventId: string): AnchoredCard {
  return { key, afterEventId, render: () => m("div", key) };
}

/** Each anchor the cards were placed under, by the keys of its cards. */
function placed(placement: ReadonlyMap<string, readonly AnchoredCard[]>): Record<string, string[]> {
  return Object.fromEntries([...placement].map(([eventId, cards]) => [eventId, cards.map((c) => c.key)]));
}

describe("placeCards", () => {
  it("puts a card under its anchor when the page draws the anchor", () => {
    const events: TranscriptEvent[] = [userMsg("u1"), agentMsg("a1"), agentMsg("a2")];

    expect(placed(placeCards([card("k1", "a1")], events, new Set(["a1", "a2"])))).toEqual({ a1: ["k1"] });
  });

  // A hidden step command (a tk call folded into its step) is the newest message when a note is written.
  it("puts a card whose anchor is not drawn under the nearest earlier drawn message of its turn", () => {
    const events: TranscriptEvent[] = [userMsg("u1"), agentMsg("a0"), agentMsg("a1"), agentMsg("a2"), agentMsg("a3")];

    expect(placed(placeCards([card("k1", "a2")], events, new Set(["a0", "a1", "a3"])))).toEqual({ a1: ["k1"] });
  });

  it("puts a card whose anchor is not drawn, with nothing drawn before it in its turn, under the next drawn message", () => {
    const events: TranscriptEvent[] = [userMsg("u1"), agentMsg("a1"), agentMsg("a2"), agentMsg("a3")];

    expect(placed(placeCards([card("k1", "a1")], events, new Set(["a2", "a3"])))).toEqual({ a2: ["k1"] });
  });

  // The page has not loaded that part of the chat yet: the card waits for it rather than standing somewhere else.
  it("places no card whose anchor is not among the loaded events", () => {
    const events: TranscriptEvent[] = [userMsg("u1"), agentMsg("a1"), agentMsg("a2")];

    expect(placed(placeCards([card("k1", "a-older")], events, new Set(["a1", "a2"])))).toEqual({});
  });

  it("keeps every card on one anchor, in the order they were given", () => {
    const events: TranscriptEvent[] = [userMsg("u1"), agentMsg("a1")];

    expect(placed(placeCards([card("k2", "a1"), card("k1", "a1")], events, new Set(["a1"])))).toEqual({
      a1: ["k2", "k1"],
    });
  });

  // A card in another turn would stand above, or below, what the person said in between.
  it("places no card when nothing in its anchor's turn is drawn, though the turns either side are", () => {
    const events: TranscriptEvent[] = [
      userMsg("u1"),
      agentMsg("a1"),
      userMsg("u2"),
      agentMsg("a2"),
      userMsg("u3"),
      agentMsg("a3"),
    ];

    expect(placed(placeCards([card("k1", "a2")], events, new Set(["a1", "a3"])))).toEqual({});
  });

  // A switch that folds the person's message into it carries no message event of its own: the switch is the
  // boundary, and a card across it would stand in the other agent's stretch.
  it("places no card before a switch to another agent when its anchor comes after the switch", () => {
    const events: TranscriptEvent[] = [userMsg("u1"), agentMsg("a1"), agentSwitch("sw1"), agentMsg("a2")];

    expect(placed(placeCards([card("k1", "a2")], events, new Set(["a1"])))).toEqual({});
  });

  it("places no card after a switch to another agent when its anchor comes before the switch", () => {
    const events: TranscriptEvent[] = [userMsg("u1"), agentMsg("a1"), agentSwitch("sw1"), agentMsg("a2")];

    expect(placed(placeCards([card("k1", "a1")], events, new Set(["a2"])))).toEqual({});
  });
});

describe("renderAnchoredCard", () => {
  // The agent's line runs between the pieces of a stretch it knows of; a card it does not know of, it runs through.
  it("puts the card on the agent's line as a box, so the line stops at the card's edges", () => {
    const root = document.createElement("div");
    m.render(root, renderAnchoredCard(card("k1", "a1")));

    const onLine = root.querySelector("[data-rail-node]");
    expect(onLine?.getAttribute("data-rail-node")).toBe("box");
    expect(onLine?.textContent).toBe("k1");
  });
});

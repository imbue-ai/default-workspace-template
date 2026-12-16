// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({ chat: null as unknown, opened: [] as [string, string, string | undefined][] }));
vi.mock("../models/Chats", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Chats")>()),
  getChatById: () => state.chat ?? undefined,
}));
vi.mock("../shell", () => ({
  openSubagentView: (chatId: string, sessionId: string, agentId?: string) => {
    state.opened.push([chatId, sessionId, agentId]);
  },
}));

import m from "mithril";
import { chatSnapshotFixture } from "../models/chatSnapshotFixture";
import { ensureHarnessCatalogs } from "../models/HarnessCatalog";
import { appendEvents } from "../models/Response";
import type { AssistantMessageEvent } from "../models/Response";
import type { ChatUsageBreakdown, ChatUsageTotals, TokenCounts, UsageRecord } from "../models/UsageBreakdown";
import {
  agentDateRange,
  countsLine,
  hasBreakdown,
  openUsageBreakdown,
  readableModelId,
  replyUsageLine,
  resetUsageBreakdowns,
  usageBreakdownError,
} from "../models/UsageBreakdown";
import { switchUsageLine } from "./handoff-node";
import { renderAgentProse } from "./machine-bubbles";
import { renderSubagentCard } from "./message-renderers";
import { UsageBreakdownView, rawRecordsTable, sumCounts, usagePanelSections } from "./UsageBreakdownView";

const ROOT = () => document.getElementById("root") as HTMLElement;

const counts = (input: number, output: number, cached: number): TokenCounts => ({
  input_tokens: input,
  output_tokens: output,
  cached_tokens: cached,
  cost_usd: null,
});

function breakdown(overrides: Partial<ChatUsageBreakdown> = {}): ChatUsageBreakdown {
  return {
    first_reply_at: "2026-12-12T10:00:00",
    total: counts(281_000, 18_000, 25_300_000),
    main_total: counts(259_000, 16_000, 25_120_000),
    agents: [
      {
        agent_id: "agent-1",
        harness: "claude",
        account_label: "Claude plan",
        started_at: "2026-12-12T09:00:00",
        ended_at: "2026-12-14T08:00:00",
        is_active: false,
        last_model: "Opus 5.5",
        tokens: counts(259_000, 16_000, 25_120_000),
      },
      {
        agent_id: "agent-2",
        harness: "codex",
        account_label: "ChatGPT plan",
        started_at: "2026-12-14T08:00:00",
        ended_at: null,
        is_active: true,
        last_model: "gpt-5.6-terra",
        tokens: null,
      },
    ],
    models: [
      {
        model: "claude-opus-4-8",
        label: "Opus 5.5",
        agent_id: "agent-1",
        account_label: "Claude plan",
        tokens: counts(259_000, 16_000, 25_120_000),
      },
      {
        model: "gpt-5.6-terra",
        label: "gpt-5.6-terra",
        agent_id: "agent-2",
        account_label: "ChatGPT plan",
        tokens: null,
      },
    ],
    helpers: [
      {
        session_id: "agent-h1",
        agent_id: "agent-1",
        title: "Find the failing tests",
        agent_type: "general-purpose",
        is_running: false,
        tokens: counts(22_000, 2_000, 180_000),
      },
    ],
    ...overrides,
  };
}

/** The running totals the chat's snapshot carries for `breakdown()`. */
function totals(overrides: Partial<ChatUsageTotals> = {}): ChatUsageTotals {
  return {
    total: counts(281_000, 18_000, 25_300_000),
    is_cost_partial: false,
    agents: [
      {
        agent_id: "agent-1",
        account_label: "Claude plan",
        last_model: "Opus 5.5",
        tokens: counts(259_000, 16_000, 25_120_000),
      },
      { agent_id: "agent-2", account_label: "ChatGPT plan", last_model: "gpt-5.6-terra", tokens: null },
    ],
    helpers: [{ session_id: "agent-h1", tokens: counts(22_000, 2_000, 180_000) }],
    has_breakdown: true,
    ...overrides,
  };
}

function withTotals(chatTotals: ChatUsageTotals | null): void {
  state.chat = chatSnapshotFixture("chat-1", { active_agent: { usage_totals: chatTotals } });
}

function reply(usage: AssistantMessageEvent["usage"]): AssistantMessageEvent {
  return {
    type: "assistant_message",
    event_id: "e1",
    timestamp: "2026-12-12T10:00:00Z",
    model: "claude-opus-4-8",
    text: "Done.",
    tool_calls: [],
    stop_reason: null,
    usage,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
  } as unknown as AssistantMessageEvent;
}

describe("the usage breakdown", () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="root"></div>';
    state.chat = chatSnapshotFixture("chat-1");
    state.opened = [];
    resetUsageBreakdowns();
  });
  afterEach(() => resetUsageBreakdowns());

  it("words token counts, and says when none were reported", () => {
    expect(countsLine(counts(281_000, 18_000, 25_300_000))).toBe("281k in · 18k out · 25.3M cached");
    expect(countsLine(counts(280_000, 12_000, 5), false)).toBe("280k in · 12k out");
    expect(countsLine(null)).toBe("not reported");
  });

  it("offers a breakdown when the pushed totals say there is more than one row", () => {
    withTotals(totals());
    expect(hasBreakdown("chat-1")).toBe(true);
    withTotals(totals({ has_breakdown: false }));
    expect(hasBreakdown("chat-1")).toBe(false);
    withTotals(null);
    expect(hasBreakdown("chat-1")).toBe(false);
  });

  it("fetches the breakdown only when opened, and again only once the pushed totals move", async () => {
    vi.useFakeTimers();
    const request = vi.spyOn(m, "request").mockResolvedValue(breakdown());
    try {
      withTotals(totals());
      // Drawing the card's figures, a helper's card and a switch marker reads the pushed totals: no fetch, no timer.
      expect(countsLine(totals().total)).toBe("281k in · 18k out · 25.3M cached");
      expect(switchUsageLine("chat-1", "agent-1")).toBe("Opus 5.5 used 259k in · 16k out");
      expect(request).not.toHaveBeenCalled();
      expect(vi.getTimerCount()).toBe(0);

      expect(openUsageBreakdown("chat-1")).toBeNull();
      await vi.waitFor(() => expect(openUsageBreakdown("chat-1")).not.toBeNull());
      expect(request).toHaveBeenCalledTimes(1);
      // Redrawn while open with the same totals: nothing more is fetched, however long it stays open.
      vi.advanceTimersByTime(60_000);
      openUsageBreakdown("chat-1");
      expect(request).toHaveBeenCalledTimes(1);
      expect(vi.getTimerCount()).toBe(0);
      // A reply lands: the pushed totals move, and the open breakdown asks once more.
      withTotals(totals({ total: counts(290_000, 19_000, 25_400_000) }));
      openUsageBreakdown("chat-1");
      expect(request).toHaveBeenCalledTimes(2);
    } finally {
      request.mockRestore();
      vi.useRealTimers();
    }
  });

  it("asks again after a failed read only once the pushed totals move, and says why it failed", async () => {
    const request = vi.spyOn(m, "request").mockRejectedValue(Object.assign(new Error(""), { code: 500 }));
    try {
      withTotals(totals());
      const draw = (): void => m.render(ROOT(), m(UsageBreakdownView as never, { chatId: "chat-1" }));
      draw();
      expect(ROOT().textContent).toContain("Counting...");
      await vi.waitFor(() => expect(usageBreakdownError("chat-1")).not.toBeNull());
      // Redrawn again and again with the same totals, as a failed read's own redraw does: no read storm.
      for (let index = 0; index < 5; index += 1) draw();
      await Promise.resolve();
      expect(request).toHaveBeenCalledTimes(1);
      expect(ROOT().querySelector(".usage-breakdown-error")?.textContent).toBe(
        "Could not count this chat's usage: request failed (HTTP 500)",
      );
      expect(ROOT().textContent).not.toContain("Counting...");
      // A reply lands and the totals move: one more read, which lands this time.
      request.mockResolvedValue(breakdown());
      withTotals(totals({ total: counts(290_000, 19_000, 25_400_000) }));
      draw();
      expect(request).toHaveBeenCalledTimes(2);
      await vi.waitFor(() => expect(usageBreakdownError("chat-1")).toBeNull());
      draw();
      expect(ROOT().querySelector(".usage-breakdown-error")).toBeNull();
      expect(ROOT().querySelector(".usage-panel-main")).not.toBeNull();
    } finally {
      request.mockRestore();
    }
  });

  it("lists one row per account and per model, and helpers that open their conversation", () => {
    m.render(ROOT(), m("div", usagePanelSections("chat-1", breakdown())));
    const agentRows = [...ROOT().querySelectorAll(".usage-by-agent .usage-panel-row")].map((row) => row.textContent);
    expect(agentRows).toEqual(["Claude plan259k in · 16k out · 25.1M cached", "ChatGPT plannot reported"]);
    expect(ROOT().querySelector(".usage-by-agent h3")?.textContent).toBe("By account");
    const modelRows = [...ROOT().querySelectorAll(".usage-by-model .usage-panel-row")].map((row) => row.textContent);
    expect(modelRows[0]).toBe("Opus 5.5259k in · 16k out · 25.1M cached");
    expect(modelRows[1]).toContain("not reported");
    // Where it went: this conversation first, then each helper, which opens its conversation and closes the panel.
    const where = [...ROOT().querySelectorAll(".usage-where .usage-panel-row")].map((row) => row.textContent);
    expect(where).toEqual([
      "This conversation259k in · 16k out · 25.1M cached",
      "Find the failing tests22k in · 2k out · 180k cached",
    ]);
    let isCardClosed = false;
    m.render(
      ROOT(),
      m(
        "div",
        usagePanelSections("chat-1", breakdown(), () => (isCardClosed = true)),
      ),
    );
    (ROOT().querySelector(".usage-where .usage-panel-helper") as HTMLElement).click();
    expect(state.opened).toEqual([["chat-1", "agent-h1", "agent-1"]]);
    expect(isCardClosed).toBe(true);
  });

  it("sums the stretches on one account into one row, with dollars only on the per-use one", () => {
    const [agent] = breakdown().agents;
    const split = breakdown({
      agents: [
        { ...agent, account_label: "Claude (1)", billing: "subscription", ended_at: "2026-12-13T08:00:00" },
        {
          ...agent,
          account_label: "Claude (2)",
          billing: "per_use",
          started_at: "2026-12-13T08:00:00",
          ended_at: null,
          is_active: true,
          tokens: { ...counts(20_000, 2_000, 0), cost_usd: 2.5 },
        },
        // Back on the plan after the switch: the same account, so it joins the first row.
        { ...agent, account_label: "Claude (1)", billing: "subscription", tokens: counts(1_000, 100, 10_000) },
      ],
      models: [
        { ...breakdown().models[0], account_label: "Claude (1)", tokens: counts(100_000, 1_000, 1_000_000) },
        { ...breakdown().models[0], account_label: "Claude (2)", tokens: counts(5_000, 500, 0) },
        {
          ...breakdown().models[0],
          label: "Sonnet 5.5",
          account_label: "Claude (2)",
          tokens: counts(15_000, 1_500, 0),
        },
      ],
    });
    m.render(ROOT(), m("div", usagePanelSections("chat-1", split)));
    const agentRows = [...ROOT().querySelectorAll(".usage-by-agent .usage-panel-row")].map((row) => row.textContent);
    expect(agentRows).toEqual([
      "Claude (1)260k in · 16k out · 25.1M cached",
      "Claude (2)20k in · 2k out · 0 cached · $2.50",
    ]);
    // One row per model, whichever accounts it ran on.
    const modelRows = [...ROOT().querySelectorAll(".usage-by-model .usage-panel-row")].map((row) => row.textContent);
    expect(modelRows).toEqual(["Opus 5.5105k in · 1.5k out · 1M cached", "Sonnet 5.515k in · 1.5k out · 0 cached"]);
  });

  it("marks a cost estimated from list prices with ~, and explains the mark once under the panel", () => {
    const [agent] = breakdown().agents;
    const estimated = { ...counts(20_000, 2_000, 0), cost_usd: 0.96, is_cost_estimated: true };
    const panel = breakdown({
      total: { ...counts(281_000, 18_000, 25_300_000), cost_usd: 1.46, is_cost_estimated: true },
      main_total: { ...counts(259_000, 16_000, 25_120_000), cost_usd: 1.46, is_cost_estimated: true },
      agents: [
        // A pay-per-use account whose harness reports each reply's cost (pi): shown as reported.
        {
          ...agent,
          account_label: "OpenRouter",
          billing: "per_use",
          tokens: { ...counts(1_000, 100, 0), cost_usd: 0.5 },
        },
        // Claude on an API key reports none, so its replies are priced at list price; two stretches, one row.
        { ...agent, account_label: "Anthropic 2", billing: "per_use", tokens: estimated },
        { ...agent, account_label: "Anthropic 2", billing: "per_use", tokens: { ...counts(0, 0, 0), cost_usd: 0 } },
      ],
      models: [
        { ...breakdown().models[0], label: "Opus 5.5", tokens: { ...estimated, cost_usd: 0.35 } },
        { ...breakdown().models[0], label: "Sonnet 5.5", tokens: { ...estimated, cost_usd: 0.61 } },
      ],
    });
    m.render(ROOT(), m("div", usagePanelSections("chat-1", panel)));
    const agentRows = [...ROOT().querySelectorAll(".usage-by-agent .usage-panel-row")].map((row) => row.textContent);
    expect(agentRows).toEqual([
      "OpenRouter1k in · 100 out · 0 cached · $0.50",
      "Anthropic 220k in · 2k out · 0 cached · ~$0.96",
    ]);
    const modelRows = [...ROOT().querySelectorAll(".usage-by-model .usage-panel-row")].map((row) => row.textContent);
    expect(modelRows).toEqual([
      "Opus 5.520k in · 2k out · 0 cached · ~$0.35",
      "Sonnet 5.520k in · 2k out · 0 cached · ~$0.61",
    ]);
    expect(ROOT().querySelector(".usage-panel-main")?.textContent).toContain("~$1.46");
    expect(ROOT().textContent).toContain("~ estimated from public list prices.");
    // Reported costs only: no mark and no note.
    m.render(ROOT(), m("div", usagePanelSections("chat-1", breakdown())));
    expect(ROOT().textContent).not.toContain("estimated from public list prices");
    expect(ROOT().textContent).not.toContain("~$");
  });

  it("sums an estimate into a stretch's total only when it has a cost", () => {
    const estimated = { ...counts(10, 1, 0), cost_usd: null, is_cost_estimated: true };
    expect(sumCounts([estimated, counts(5, 1, 0)])?.is_cost_estimated).toBe(false);
    const priced = sumCounts([
      { ...estimated, cost_usd: 0.2 },
      { ...counts(5, 1, 0), cost_usd: 0.1 },
    ]);
    expect(priced?.cost_usd).toBeCloseTo(0.3);
    expect(priced?.is_cost_estimated).toBe(true);
    expect(countsLine(priced)).toBe("15 in · 2 out · 0 cached · ~$0.30");
  });

  it("leaves out sections with one agent, one model, or no helpers", () => {
    const single = breakdown({
      agents: breakdown().agents.slice(0, 1),
      models: breakdown().models.slice(0, 1),
      helpers: [],
    });
    m.render(ROOT(), m("div", usagePanelSections("chat-1", single)));
    expect(ROOT().querySelector(".usage-by-agent")).toBeNull();
    expect(ROOT().querySelector(".usage-by-model")).toBeNull();
    // The main conversation is always listed, so the total has somewhere to come from.
    expect([...ROOT().querySelectorAll(".usage-where .usage-panel-row")].map((row) => row.textContent)).toEqual([
      "This conversation259k in · 16k out · 25.1M cached",
    ]);
    expect(ROOT().querySelector(".usage-panel-helper")).toBeNull();
    expect(agentDateRange(single.agents[0])).toBe("Dec 12 - Dec 14");
  });

  it("shows one row per counted reply, opening onto its raw lines as JSON in a code block", () => {
    const records: UsageRecord[] = [
      {
        agent_id: "agent-1",
        helper_session_id: null,
        where: "This conversation",
        key: "msg_1",
        api_message_id: "msg_1",
        model: "claude-opus-4-8",
        model_label: "Opus 5.5",
        timestamp: new Date(2026, 11, 14, 12, 50).toISOString(),
        tokens: counts(2_100, 640, 38_000),
        raw: [
          { event_id: "a1", timestamp: null, model: "claude-opus-4-8", usage: { input_tokens: 100 } },
          { event_id: "a2", timestamp: null, model: "claude-opus-4-8", usage: { input_tokens: 100 } },
        ],
      },
      {
        agent_id: "agent-1",
        helper_session_id: "agent-h1",
        where: "Find the failing tests",
        key: "h1",
        api_message_id: null,
        model: null,
        model_label: null,
        timestamp: null,
        tokens: null,
        raw: [{ event_id: "h1", timestamp: null, model: null, usage: null }],
      },
    ];
    const expanded = new Set<string>();
    const draw = (): void =>
      m.render(
        ROOT(),
        rawRecordsTable(records, expanded, (key: string) =>
          expanded.has(key) ? expanded.delete(key) : expanded.add(key),
        ),
      );
    draw();
    const rows = [...ROOT().querySelectorAll(".usage-raw-row")];
    expect([...rows[0].querySelectorAll("td")].map((cell) => cell.textContent)).toEqual([
      "Dec 14, 12:50pm",
      "Opus 5.5(2 lines)",
      "This conversation",
      "2.1k",
      "640",
      "38k",
    ]);
    expect(rows[1].textContent).toContain("Find the failing tests");
    expect(rows[1].textContent).toContain("not reported");
    expect(ROOT().querySelector(".usage-raw-json")).toBeNull();
    (rows[0] as HTMLElement).click();
    draw();
    const json = ROOT().querySelector(".usage-raw-json pre code")?.textContent ?? "";
    expect(JSON.parse(json)).toEqual(records[0].raw);
  });

  it("opens a record from the keyboard through a button in its first cell", () => {
    const record: UsageRecord = {
      agent_id: "agent-1",
      helper_session_id: null,
      where: "This conversation",
      key: "msg_7",
      api_message_id: "msg_7",
      model: "claude-opus-4-8",
      model_label: "Opus 5.5",
      timestamp: new Date(2026, 11, 14, 12, 50).toISOString(),
      tokens: counts(2_100, 640, 38_000),
      raw: [{ event_id: "a7", timestamp: null, model: "claude-opus-4-8", usage: { input_tokens: 100 } }],
    };
    const untimed: UsageRecord = { ...record, key: "msg_8", api_message_id: "msg_8", timestamp: null };
    const expanded = new Set<string>();
    const draw = (): void =>
      m.render(
        ROOT(),
        rawRecordsTable([record, untimed], expanded, (key: string) =>
          expanded.has(key) ? expanded.delete(key) : expanded.add(key),
        ),
      );
    draw();
    const toggles = [...ROOT().querySelectorAll<HTMLButtonElement>(".usage-raw-row td:first-child button")];
    expect(toggles).toHaveLength(2);
    expect(toggles[0].type).toBe("button");
    expect(toggles[0].textContent).toBe("Dec 14, 12:50pm");
    expect(toggles[0].getAttribute("aria-expanded")).toBe("false");
    // A reply with no time still has a name to read out.
    expect(toggles[1].getAttribute("aria-label")).toBe("Show what the transcript recorded");
    // Enter or Space on a button is its click: it opens that record, once.
    toggles[0].click();
    draw();
    expect(ROOT().querySelectorAll(".usage-raw-json")).toHaveLength(1);
    expect(ROOT().querySelector(".usage-raw-row button")?.getAttribute("aria-expanded")).toBe("true");
  });

  it("puts a quiet usage line under a reply, and none when the reply reports no usage", () => {
    const line = replyUsageLine(
      reply({ input_tokens: 100, output_tokens: 640, cache_read_tokens: 38_000, cache_write_tokens: 2_000 }),
      "chat-1",
    );
    expect(line).toBe("Claude Opus 4.8 · 2.1k in · 640 out · 38k cached");
    expect(replyUsageLine(reply(null), "chat-1")).toBeNull();
    m.render(
      ROOT(),
      renderAgentProse({
        text: "Done.",
        timestamp: "",
        expansionKeyPrefix: "e1",
        layout: "plain",
        isStretchHead: false,
        chatId: "chat-1",
        isPickerLive: false,
        usageLine: line,
      }),
    );
    const footer = ROOT().querySelector(".agent-reply-usage");
    expect(footer?.textContent).toBe(line);
    // Inside the reply, its row kept while it is faded out.
    expect(footer?.parentElement?.hasAttribute("data-agent-prose")).toBe(true);
    expect(footer?.className).toContain("opacity-0");
  });

  it("shows a helper's tokens on its card, and what the agent used before a switch", () => {
    withTotals(totals());
    m.render(
      ROOT(),
      renderSubagentCard(
        {
          tool_call_id: "t1",
          tool_name: "Agent",
          description: "Find the failing tests",
          subagent_metadata: { session_id: "agent-h1", description: "", agent_type: "general-purpose" },
        } as never,
        "chat-1",
        false,
      ),
    );
    expect(ROOT().querySelector(".subagent-card-tokens")?.textContent).toBe("22k in · 2k out · 180k cached");
    expect(switchUsageLine("chat-1", "agent-1")).toBe("Opus 5.5 used 259k in · 16k out");
    expect(switchUsageLine("chat-1", "agent-2")).toBeNull();
  });
});

describe("readableModelId", () => {
  it("names a model id with no catalog entry readably", () => {
    expect(readableModelId("gpt-6-luna")).toBe("GPT-6 Luna");
    expect(readableModelId("gemini-4-hydrogen")).toBe("Gemini 4 Hydrogen");
    expect(readableModelId("grok")).toBe("Grok");
    expect(readableModelId("claude-opus-4-8")).toBe("Claude Opus 4.8");
    expect(readableModelId("")).toBe("");
  });

  it("drops a trailing date, and joins only short numbers into a version", () => {
    expect(readableModelId("claude-sonnet-4-20250514")).toBe("Claude Sonnet 4");
    expect(readableModelId("gpt-4o-2024-08-06")).toBe("GPT-4o");
    expect(readableModelId("claude-opus-4-8-20251101")).toBe("Claude Opus 4.8");
    // A long number is not a version part: it stays a word of its own.
    expect(readableModelId("model-4-1234")).toBe("Model 4 1234");
    // An id that is only a date keeps it, rather than naming nothing.
    expect(readableModelId("20250514")).toBe("20250514");
  });
});

describe("a reply's usage line", () => {
  const line = (
    id: string,
    usage: AssistantMessageEvent["usage"],
    overrides: Partial<AssistantMessageEvent> = {},
  ): AssistantMessageEvent => ({
    ...reply(usage),
    event_id: id,
    api_message_id: "msg_9",
    agent_id: "agent-1",
    ...overrides,
  });

  beforeEach(() => {
    state.chat = chatSnapshotFixture("agent-1");
  });

  it("counts a response by its last line, as the records table does", () => {
    const chatId = `chat-lines-${Math.random().toString(36).slice(2)}`;
    // Claude writes a line per content block of one response: the text first, with the usage so far, then a tool
    // call with the whole response's.
    const text = line("e1", { input_tokens: 100, output_tokens: 1, cache_read_tokens: 38_000, cache_write_tokens: 0 });
    const call = line(
      "e2",
      { input_tokens: 100, output_tokens: 640, cache_read_tokens: 38_000, cache_write_tokens: 0 },
      {
        text: "",
        model: "claude-sonnet-4-20250514",
      },
    );
    // Another agent's response that happens to share the id is its own.
    const other = line(
      "e3",
      { input_tokens: 5, output_tokens: 5, cache_read_tokens: 0, cache_write_tokens: 0 },
      {
        agent_id: "agent-2",
      },
    );
    appendEvents(chatId, [text, call, other]);
    expect(replyUsageLine(text, chatId)).toBe("Claude Sonnet 4 · 100 in · 640 out · 38k cached");
    expect(replyUsageLine(other, chatId)).toBe("Claude Opus 4.8 · 5 in · 5 out · 0 cached");
    // A reply the chat's transcript does not hold (a helper's own view) is counted by itself.
    expect(replyUsageLine(text, "chat-with-no-transcript")).toBe("Claude Opus 4.8 · 100 in · 1 out · 38k cached");
  });

  it("names the model from the catalog of the harness the reply came from", async () => {
    const option = { efforts: [], default_effort: null, supports_fast: false, in_picker: true };
    const catalog = {
      label: "",
      switch_mode: "on_change",
      picker_mode: "list",
      native_atomic_shoulder_tap_possible: true,
      supports_compaction: true,
      can_interrupt_compaction: true,
      popups: [],
    };
    const request = vi.spyOn(m, "request").mockResolvedValue({
      // Another harness's catalog, loaded first, that also knows the id.
      aaa: {
        ...catalog,
        options: [{ ...option, id: "claude-opus-4-8", label: "Not this one", harness_reported_model_id: null }],
      },
      claude: {
        ...catalog,
        options: [{ ...option, id: "opus", label: "Opus 5.5", harness_reported_model_id: "claude-opus-4-8" }],
      },
    });
    try {
      await ensureHarnessCatalogs();
      const usage = { input_tokens: 1, output_tokens: 1, cache_read_tokens: 0, cache_write_tokens: 0 };
      expect(replyUsageLine(line("e1", usage, { api_message_id: undefined }), "chat-1")).toBe(
        "Opus 5.5 · 1 in · 1 out · 0 cached",
      );
    } finally {
      request.mockRestore();
    }
  });
});

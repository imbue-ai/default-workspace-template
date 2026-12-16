// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({ chat: null as unknown }));
vi.mock("../models/Chats", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Chats")>()),
  getChatById: () => state.chat ?? undefined,
}));

import m from "mithril";
import { chatSnapshotFixture } from "../models/chatSnapshotFixture";
import type { AgentUsage } from "../models/Usage";
import {
  formatClock,
  formatCost,
  formatTokens,
  limitBannerText,
  liveMeters,
  paceLine,
  resetText,
  worstMeter,
} from "../models/Usage";
import type { ChatUsageTotals } from "../models/UsageBreakdown";
import { resetUsageBreakdowns, setUsageBreakdownForTest } from "../models/UsageBreakdown";
import {
  CONTEXT_NOTE,
  ContextMeter,
  PlanUsageMeter,
  UsageLimitBanner,
  breakdownSlot,
  contextCard,
  dismissalOf,
  isDismissed,
  isShownCostEstimated,
  planCard,
} from "./UsageMeter";
import * as css from "./usageMeterStyles";

const ROOT = () => document.getElementById("root") as HTMLElement;

// A fixed local "now": 12:40pm on a Thursday.
const NOW = new Date(2026, 11, 10, 12, 40, 0);
const epoch = (date: Date): number => date.getTime() / 1000;
const SESSION_RESET = epoch(new Date(2026, 11, 10, 14, 50, 0));
const WEEK_RESET = epoch(new Date(2026, 11, 14, 9, 0, 0));
// For the components, which read the real clock: resets still ahead of it.
const LATER = Date.now() / 1000 + 3 * 3600;

function usage(overrides: Partial<AgentUsage> = {}): AgentUsage {
  return {
    meters: [
      {
        key: "five_hour",
        label: "5-hour",
        unit: "percent",
        used_pct: 62,
        resets_at: SESSION_RESET,
        forecast: { runs_out_at: null },
      },
      { key: "seven_day", label: "Weekly", unit: "percent", used_pct: 27, resets_at: WEEK_RESET, forecast: null },
    ],
    worst_key: "five_hour",
    context_used_pct: 38,
    session_cost_usd: 4.1,
    chat_input_tokens: 412_300,
    chat_output_tokens: 18_200,
    chat_cached_tokens: 20_900_000,
    billing: "subscription",
    chat_cost_usd: null,
    chat_costed_replies: 0,
    last_reply_cost_usd: null,
    ...overrides,
  };
}

function liveUsage(sessionPct: number, overrides: Partial<AgentUsage> = {}): AgentUsage {
  return usage({
    meters: [
      { key: "five_hour", label: "5-hour", unit: "percent", used_pct: sessionPct, resets_at: LATER, forecast: null },
      { key: "seven_day", label: "Weekly", unit: "percent", used_pct: 27, resets_at: LATER + 86400, forecast: null },
    ],
    ...overrides,
  });
}

function render(children: m.Children): HTMLElement {
  m.render(ROOT(), m("div", children));
  return ROOT();
}

describe("the usage wording", () => {
  it("formats tokens, costs, clock times and resets in local time", () => {
    expect(formatTokens(980)).toBe("980");
    expect(formatTokens(412_300)).toBe("412k");
    expect(formatTokens(1_140_000)).toBe("1.1M");
    expect(formatCost(4.1)).toBe("$4.10");
    expect(formatCost(0.0042)).toBe("$0.0042");
    expect(formatCost(0)).toBe("$0");
    expect(formatClock(new Date(2026, 11, 10, 14, 50))).toBe("2:50pm");
    expect(resetText(SESSION_RESET, NOW)).toBe("Resets in 2 h 10 min (2:50pm)");
    expect(resetText(WEEK_RESET, NOW)).toBe("Resets Mon 9:00am");
    expect(resetText(null, NOW)).toBeNull();
  });

  it("rounds a token count before choosing its unit, so it never reads 1000k", () => {
    expect(formatTokens(999_499)).toBe("999k");
    expect(formatTokens(999_500)).toBe("1M");
    expect(formatTokens(999_999)).toBe("1M");
    expect(formatTokens(9_960)).toBe("10k");
    expect(formatTokens(999.6)).toBe("1k");
    expect(formatTokens(1_000)).toBe("1k");
  });

  it("words a fraction of a cent with two significant digits and no trailing zeros, and a speck as under $0.0001", () => {
    expect(formatCost(0.00999)).toBe("$0.01");
    expect(formatCost(0.005)).toBe("$0.005");
    expect(formatCost(0.00123)).toBe("$0.0012");
    expect(formatCost(0.0001)).toBe("$0.0001");
    expect(formatCost(0.0000004)).toBe("<$0.0001");
    expect(formatCost(0.01)).toBe("$0.01");
    expect(formatCost(12.5)).toBe("$12.50");
  });

  it("says when a limit's pace runs out before its reset, and nothing without a forecast", () => {
    const session = usage().meters[0];
    expect(paceLine(session, NOW)).toEqual({ text: "At this pace it lasts until the reset.", isRunningOut: false });
    const early = { ...session, forecast: { runs_out_at: epoch(new Date(2026, 11, 10, 14, 25)) } };
    expect(paceLine(early, NOW)).toEqual({
      text: "At this pace you'll reach it around 2:25pm, before the reset.",
      isRunningOut: true,
    });
    expect(paceLine({ ...session, forecast: null }, NOW)).toBeNull();
  });

  it("drops a limit once its reset time passes, rather than showing its old percentage", () => {
    const afterSessionReset = new Date(2026, 11, 10, 15, 0);
    expect(liveMeters(usage(), afterSessionReset).map((meter) => meter.key)).toEqual(["seven_day"]);
    expect(worstMeter(usage(), afterSessionReset)?.key).toBe("seven_day");
    const stale = usage({ meters: [{ ...usage().meters[0], used_pct: 92 }] });
    expect(limitBannerText(stale, "Claude", NOW)).not.toBeNull();
    expect(limitBannerText(stale, "Claude", afterSessionReset)).toBeNull();
  });

  it("raises the banner only from 90%", () => {
    expect(limitBannerText(usage(), "Claude", NOW)).toBeNull();
    const near = usage({ meters: [{ ...usage().meters[0], used_pct: 93 }] });
    expect(limitBannerText(near, "Claude", NOW)).toBe(
      "You've used 93% of your Claude 5-hour limit. Resets at 2:50pm.",
    );
  });
});

describe("the usage indicators", () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="root"></div>';
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: liveUsage(62) } });
  });
  afterEach(() => resetUsageBreakdowns());

  it("rings the context window, not the plan", () => {
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-pct")?.textContent).toBe("38%");
    expect(ROOT().querySelector(".context-ring")?.getAttribute("aria-label")).toBe("Context window 38% full");
  });

  it("draws no ring when the agent reports no context figure, never a 0%", () => {
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: { usage: liveUsage(62, { context_used_pct: null }) },
    });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring svg")).toBeNull();
    expect(ROOT().querySelector(".context-ring-pct")).toBeNull();
    // Its tokens take the ring's place.
    expect(ROOT().querySelector(".context-ring-tokens")?.textContent).toBe("431k tokens");
    state.chat = chatSnapshotFixture("agent-1");
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring")).toBeNull();
  });

  it("shows the usage ring only while a limit runs high, with that limit's percentage", () => {
    m.render(ROOT(), m(PlanUsageMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".plan-usage-ring")).toBeNull();
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: liveUsage(82) } });
    m.render(ROOT(), m(PlanUsageMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".plan-usage-pct")?.textContent).toBe("82%");
    expect(ROOT().querySelector(".plan-usage-ring")?.getAttribute("aria-label")).toBe(
      "Plan usage: 82% of your 5-hour limit used",
    );
    // The weekly limit running high raises the ring just as well.
    const weekly = liveUsage(10, { meters: [liveUsage(10).meters[0], { ...liveUsage(10).meters[1], used_pct: 91 }] });
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: weekly } });
    m.render(ROOT(), m(PlanUsageMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".plan-usage-pct")?.textContent).toBe("91%");
    // A high figure whose window has already reset is not shown.
    const reset = Date.now() / 1000 - 60;
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: { usage: liveUsage(92, { meters: [{ ...liveUsage(92).meters[0], resets_at: reset }] }) },
    });
    m.render(ROOT(), m(PlanUsageMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".plan-usage-ring")).toBeNull();
  });

  it("shows only the context window in the context card, with Claude's summarizing note and no token counts", () => {
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: usage() } });
    const root = render(contextCard("agent-1", usage()));
    // No heading naming the provider or how it is paid for: the figures speak for themselves.
    expect(root.querySelector(".usage-now")).toBeNull();
    expect(root.textContent).not.toContain("Subscription");
    expect(root.textContent).not.toContain("Memory");
    expect(root.textContent).not.toContain("Used");
    expect(root.querySelector(".context-window")?.textContent).toMatch(/^Context window38% full/);
    // Claude summarizes older messages itself as the context fills, so a Claude chat says so.
    expect(root.querySelector(".context-window-note")?.textContent).toBe(CONTEXT_NOTE);
    expect(root.querySelector(".usage-tokens")).toBeNull();
    expect(root.textContent).not.toContain("This chat");
    expect(root.querySelector("[data-usage-meter]")).toBeNull();
    // A subscription shows no billing.
    expect(root.querySelector(".usage-cost")).toBeNull();

    // Another harness is not known to, so its card makes no such claim.
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: usage(), harness: "codex" } });
    expect(render(contextCard("agent-1", usage())).querySelector(".context-window-note")).toBeNull();
  });

  it("leaves the whole chat's tokens and cost to the breakdown, and offers it when there is one", () => {
    const total = { input_tokens: 900_000, output_tokens: 40_000, cached_tokens: 30_000_000, cost_usd: null };
    const chatTotals = (overrides: Partial<ChatUsageTotals> = {}): ChatUsageTotals => ({
      total,
      is_cost_partial: false,
      agents: [],
      helpers: [],
      has_breakdown: true,
      ...overrides,
    });
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: usage(), usage_totals: chatTotals() } });
    setUsageBreakdownForTest("agent-1", {
      first_reply_at: null,
      total,
      main_total: total,
      agents: [],
      models: [],
      helpers: [],
    });
    const root = render(contextCard("agent-1", usage()));
    expect(root.querySelector(".usage-tokens")).toBeNull();
    expect(root.querySelector(".usage-chat-cost")).toBeNull();
    // The breakdown opens inside the card.
    let isOpen = false;
    const slot = (): m.Children =>
      breakdownSlot(
        "agent-1",
        isOpen,
        () => (isOpen = !isOpen),
        () => undefined,
      );
    const link = (): HTMLElement => ROOT().querySelector(".usage-see-breakdown") as HTMLElement;
    render(slot());
    expect(link().textContent).toBe("See breakdown");
    expect(link().getAttribute("aria-expanded")).toBe("false");
    // Closed, the link row is the plain right-aligned row, not stuck to the card's foot.
    expect(link().parentElement?.className).toBe(css.BREAKDOWN_LINK_ROW);
    expect(ROOT().querySelector(".usage-breakdown")).toBeNull();
    link().click();
    render(slot());
    expect(link().textContent).toBe("Hide breakdown");
    expect(link().getAttribute("aria-expanded")).toBe("true");
    expect(ROOT().querySelector(".usage-breakdown .usage-where")).not.toBeNull();
    // The breakdown opens above the link, so "Hide breakdown" stays where "See breakdown" was, at the card's foot.
    const breakdown = ROOT().querySelector(".usage-breakdown") as HTMLElement;
    expect(breakdown.compareDocumentPosition(link()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(ROOT().firstElementChild?.lastElementChild).toBe(link().parentElement);
    // While open, the link row keeps to the card's foot as the card scrolls, on the card's own surface.
    const openRowClasses = `${css.BREAKDOWN_LINK_ROW} ${css.BREAKDOWN_LINK_ROW_OPEN}`.split(" ");
    expect(link().parentElement?.classList.length).toBe(openRowClasses.length);
    for (const name of openRowClasses) expect(link().parentElement?.classList.contains(name)).toBe(true);
    // The same link closes it again, and the row goes back to the plain one.
    link().click();
    render(slot());
    expect(link().textContent).toBe("See breakdown");
    expect(ROOT().querySelector(".usage-breakdown")).toBeNull();
    expect(link().parentElement?.className).toBe(css.BREAKDOWN_LINK_ROW);
    // The whole chat's cost is not in the card either, even when per-use accounts reported one.
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: { usage: usage(), usage_totals: chatTotals({ total: { ...total, cost_usd: 2.5 } }) },
    });
    expect(render(contextCard("agent-1", usage())).querySelector(".usage-chat-cost")).toBeNull();
    // Without more than one row there is nothing to break down.
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: { usage: usage(), usage_totals: chatTotals({ has_breakdown: false }) },
    });
    render(slot());
    expect(ROOT().querySelector(".usage-see-breakdown")).toBeNull();
  });

  it("shows a token count in the ring's place when neither the context nor a cost is reported", () => {
    const tokensOnly = usage({ context_used_pct: null, billing: "subscription", chat_input_tokens: 400_000 });
    const chatTotals: ChatUsageTotals = {
      total: { input_tokens: 400_000, output_tokens: 12_000, cached_tokens: 9_000_000, cost_usd: null },
      is_cost_partial: false,
      agents: [],
      helpers: [],
      has_breakdown: false,
    };
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: tokensOnly, usage_totals: chatTotals } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-tokens")?.textContent).toBe("412k tokens");
    expect(ROOT().querySelector(".context-ring-pct")).toBeNull();
    // It opens the same card.
    (ROOT().querySelector("button") as HTMLElement).click();
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(document.querySelector("[role=dialog]")).not.toBeNull();
    expect(document.querySelector("[role=dialog] .usage-tokens")).toBeNull();
    m.render(ROOT(), null);
    // A harness that reports no usage at all, with totals from an earlier agent of the chat: still the count.
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: null, usage_totals: chatTotals } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-tokens")?.textContent).toBe("412k tokens");
    // Nothing at all: hidden.
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: null, usage_totals: null } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector("button")).toBeNull();
  });

  it("shows no indicator on a fresh chat whose figures would all read as zero", () => {
    const fresh = liveUsage(10, {
      context_used_pct: 0.3,
      billing: "per_use",
      chat_cost_usd: 0,
      chat_input_tokens: 0,
      chat_output_tokens: 0,
    });
    const zeroTotals: ChatUsageTotals = {
      total: { input_tokens: 0, output_tokens: 0, cached_tokens: 0, cost_usd: 0 },
      is_cost_partial: false,
      agents: [],
      helpers: [],
      has_breakdown: false,
    };
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: fresh, usage_totals: zeroTotals } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector("button")).toBeNull();
    // A subscription chat with no context reported yet and no tokens: nothing either.
    const unbilled = { ...fresh, context_used_pct: null, billing: "subscription" as const };
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: unbilled, usage_totals: zeroTotals } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector("button")).toBeNull();
    // The ring appears at the first fill that reads as 1%.
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: { usage: { ...fresh, context_used_pct: 0.6 }, usage_totals: zeroTotals },
    });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-pct")?.textContent).toBe("1%");
    expect(ROOT().querySelector(".context-ring-cost")).toBeNull();
    expect(ROOT().querySelector(".context-ring-tokens")).toBeNull();
    expect(ROOT().querySelector("button")?.getAttribute("aria-label")).toBe("Context window 1% full");
  });

  it("shows only the cost when the context still reads 0% on a chat billed per use", () => {
    const billed = liveUsage(10, {
      context_used_pct: 0.2,
      billing: "per_use",
      chat_cost_usd: 0.04,
      chat_costed_replies: 1,
    });
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: billed } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-pct")).toBeNull();
    expect(ROOT().querySelector(".context-ring-cost")?.textContent).toBe("$0.04");
    expect(ROOT().querySelector(".context-ring-tokens")).toBeNull();
    expect(ROOT().querySelector("button")?.getAttribute("aria-label")).toBe("$0.04 on this account");
  });

  it("puts a pay-per-use chat's cost beside the ring, and shows the cost alone where no context is reported", () => {
    const billed = liveUsage(10, { billing: "per_use", chat_cost_usd: 1.2, chat_costed_replies: 3 });
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: billed } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-pct")?.textContent).toBe("38%");
    expect(ROOT().querySelector(".context-ring-cost")?.textContent).toBe("$1.20");
    // The cost beside the ring is the current account's, as the card names it, not the whole chat's.
    expect(ROOT().querySelector("button")?.getAttribute("aria-label")).toBe(
      "Context window 38% full, $1.20 on this account",
    );
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: { ...billed, context_used_pct: null } } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-pct")).toBeNull();
    expect(ROOT().querySelector(".context-ring-cost")?.textContent).toBe("$1.20");
  });

  it("shows what a chat billed per use has cost", () => {
    const billed = usage({ billing: "per_use", chat_cost_usd: 1.2, chat_costed_replies: 4, last_reply_cost_usd: 0.4 });
    const root = render(contextCard("agent-1", billed));
    expect(root.querySelector(".usage-cost")?.textContent).toBe("Cost on this account$1.20");
    expect(root.querySelector(".usage-last-cost")?.textContent).toBe("Last reply$0.40");
    expect(root.querySelector(".usage-average-cost")?.textContent).toBe("Average reply$0.30");
    // A harness that reports no per-reply cost falls back to its session's running cost on this account.
    const session = render(contextCard("agent-1", usage({ billing: "per_use" })));
    expect(session.querySelector(".usage-cost")?.textContent).toBe("Cost on this account$4.10");
  });

  it("marks a cost estimated from list prices with ~ in the card and beside the ring", () => {
    const estimated = usage({
      billing: "per_use",
      chat_cost_usd: 0.96,
      chat_costed_replies: 3,
      last_reply_cost_usd: 0.3,
      is_chat_cost_estimated: true,
    });
    const root = render(contextCard("agent-1", estimated));
    expect(root.querySelector(".usage-cost")?.textContent).toBe("Cost on this account~$0.96");
    expect(root.querySelector(".usage-last-cost")?.textContent).toBe("Last reply~$0.30");
    expect(root.querySelector(".usage-average-cost")?.textContent).toBe("Average reply~$0.32");
    expect(root.textContent).toContain("~ estimated from public list prices.");
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: { ...estimated, context_used_pct: 10 } } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-cost")?.textContent).toBe("~$0.96");
    expect(ROOT().querySelector("button")?.getAttribute("aria-label")).toContain("~$0.96 on this account");
    // The session's running cost (the fallback when no reply has a cost) is the harness's own figure, never "~".
    const fallback = usage({ billing: "per_use", is_chat_cost_estimated: true });
    expect(isShownCostEstimated(fallback)).toBe(false);
    const session = render(contextCard("agent-1", fallback));
    expect(session.querySelector(".usage-cost")?.textContent).toBe("Cost on this account$4.10");
    expect(session.textContent).not.toContain("estimated from public list prices");
    // A reported reply cost carries no mark either.
    const reported = render(
      contextCard("agent-1", usage({ billing: "per_use", chat_cost_usd: 1.2, chat_costed_replies: 4 })),
    );
    expect(reported.querySelector(".usage-cost")?.textContent).toBe("Cost on this account$1.20");
    expect(reported.textContent).not.toContain("estimated from public list prices");
  });

  it("marks a cost that leaves out unpriced replies with + in the card and beside the ring", () => {
    const partial = usage({
      billing: "per_use",
      chat_cost_usd: 1.5,
      chat_costed_replies: 3,
      last_reply_cost_usd: 0.5,
      is_chat_cost_partial: true,
    });
    const root = render(contextCard("agent-1", partial));
    expect(root.querySelector(".usage-cost")?.textContent).toBe("Cost on this account$1.50+");
    expect(root.textContent).toContain("+ leaves out replies that report no cost.");
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: { ...partial, context_used_pct: 10 } } });
    m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".context-ring-cost")?.textContent).toBe("$1.50+");
    // The session's running cost (the fallback when no reply has a cost) is the harness's own whole figure.
    const fallback = render(contextCard("agent-1", usage({ billing: "per_use", is_chat_cost_partial: true })));
    expect(fallback.querySelector(".usage-cost")?.textContent).toBe("Cost on this account$4.10");
    expect(fallback.textContent).not.toContain("leaves out replies");
  });

  it("puts the 5-hour and weekly limits in the plan card, each with its own pace", () => {
    const both = usage({
      meters: [usage().meters[0], { ...usage().meters[1], forecast: { runs_out_at: null } }],
    });
    const root = render(planCard("agent-1", both, NOW));
    expect(root.textContent).not.toContain("Your Claude plan");
    expect([...root.querySelectorAll("[data-usage-meter]")].map((el) => el.getAttribute("data-usage-meter"))).toEqual([
      "five_hour",
      "seven_day",
    ]);
    expect(root.textContent).toContain("5-hour");
    expect(root.textContent).toContain("Weekly");
    expect(root.querySelectorAll(".usage-pace")).toHaveLength(2);
    expect(root.querySelector(".usage-foot")?.textContent).toBe(
      "Limits count all your Claude use, not just this chat.",
    );
    const runningOut = render(
      planCard(
        "agent-1",
        usage({
          meters: [
            { ...usage().meters[0], forecast: { runs_out_at: epoch(new Date(2026, 11, 10, 14, 25)) } },
            usage().meters[1],
          ],
        }),
        NOW,
      ),
    );
    expect(runningOut.querySelector(".usage-pace-running-out")).not.toBeNull();
    expect(runningOut.querySelector(".usage-tip")?.textContent).toContain("uses less of your limit per reply");
  });

  it("tells apart two quotas that share a window by their whole key", () => {
    // agy keeps its own quota name after the window when two of its quotas share one.
    const quota = (key: string, label: string, pct: number): AgentUsage["meters"][number] => ({
      key,
      label,
      unit: "percent",
      used_pct: pct,
      resets_at: LATER + 86400,
      forecast: null,
    });
    const before = usage({
      meters: [quota("seven_day:gemini-weekly", "Gemini weekly", 93), quota("seven_day:gemini-pro-weekly", "Pro", 40)],
    });
    const dismissal = dismissalOf(before, new Date());
    expect([...dismissal.keys()]).toEqual(["seven_day:gemini-weekly"]);
    expect(isDismissed(dismissal, before.meters[0])).toBe(true);
    // The other quota of the same window reaching the banner's level is not covered by the dismissal.
    expect(isDismissed(dismissal, { ...before.meters[1], used_pct: 95 })).toBe(false);
  });

  it("puts the banner over the composer from 90%, until dismissed", () => {
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { usage: liveUsage(93) } });
    m.render(ROOT(), m(UsageLimitBanner as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".usage-limit-banner")?.textContent).toContain(
      "You've used 93% of your Claude 5-hour limit",
    );
    (ROOT().querySelector(".usage-limit-banner-dismiss") as HTMLElement).click();
    m.render(ROOT(), m(UsageLimitBanner as never, { chatId: "agent-1" }));
    expect(ROOT().querySelector(".usage-limit-banner")).toBeNull();
  });

  it("keeps a dismissed banner away while the reset only jitters, and brings it back for a new window", () => {
    const banner = (): Element | null => {
      m.render(ROOT(), m(UsageLimitBanner as never, { chatId: "agent-1" }));
      return ROOT().querySelector(".usage-limit-banner");
    };
    const withLimits = (session: number, sessionReset: number, weekly: number): void => {
      state.chat = chatSnapshotFixture("agent-1", {
        active_agent: {
          usage: usage({
            meters: [
              {
                key: "five_hour",
                label: "5-hour",
                unit: "percent",
                used_pct: session,
                resets_at: sessionReset,
                forecast: null,
              },
              {
                key: "seven_day",
                label: "Weekly",
                unit: "percent",
                used_pct: weekly,
                resets_at: LATER + 86400,
                forecast: null,
              },
            ],
          }),
        },
      });
    };
    withLimits(93, LATER, 91);
    (banner()?.querySelector(".usage-limit-banner-dismiss") as HTMLElement).click();
    expect(banner()).toBeNull();
    // The next push rounds the same reset 40 seconds later: the same window, still dismissed.
    withLimits(94, LATER + 40, 91);
    expect(banner()).toBeNull();
    // The weekly limit, already past 90% when it was dismissed, becomes the worst: still dismissed.
    withLimits(92, LATER + 40, 96);
    expect(banner()).toBeNull();
    // The 5-hour window resets and fills again: a new window, so the banner is back.
    withLimits(97, LATER + 5 * 3600, 91);
    expect(banner()?.textContent).toContain("You've used 97% of your Claude 5-hour limit");
  });

  it("moves focus into an open card, and back to its button when Escape or a press outside closes it", async () => {
    const draw = (): void => m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    draw();
    const button = ROOT().querySelector<HTMLElement>(".context-ring");
    button?.focus();
    button?.click();
    draw();
    const card = document.querySelector<HTMLElement>("[role=dialog]");
    expect(card).not.toBeNull();
    await Promise.resolve();
    expect(document.activeElement).toBe(card);
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    draw();
    expect(document.querySelector("[role=dialog]")).toBeNull();
    expect(document.activeElement).toBe(button);
    // Opened again and closed by a press outside it: focus comes back the same way.
    button?.click();
    draw();
    await Promise.resolve();
    expect(document.activeElement).toBe(document.querySelector("[role=dialog]"));
    document.querySelector(".usage-card-sheet")?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    draw();
    expect(document.querySelector("[role=dialog]")).toBeNull();
    expect(document.activeElement).toBe(button);
    m.render(ROOT(), null);
  });

  it("closes an open card on Tab, handing focus to its button for the Tab to move on from", async () => {
    const draw = (): void => m.render(ROOT(), m(ContextMeter as never, { chatId: "agent-1" }));
    draw();
    const button = ROOT().querySelector<HTMLElement>(".context-ring");
    button?.focus();
    button?.click();
    draw();
    await Promise.resolve();
    expect(document.activeElement).toBe(document.querySelector("[role=dialog]"));
    const tab = new KeyboardEvent("keydown", { key: "Tab", cancelable: true });
    window.dispatchEvent(tab);
    draw();
    expect(document.querySelector("[role=dialog]")).toBeNull();
    expect(document.activeElement).toBe(button);
    // The Tab itself is left to the browser, so it moves on from the button.
    expect(tab.defaultPrevented).toBe(false);
    m.render(ROOT(), null);
  });

  it("closes an open card when focus leaves it for something else on the page", async () => {
    const draw = (): void =>
      m.render(ROOT(), [
        m(ContextMeter as never, { chatId: "agent-1" }),
        m("button", { type: "button", class: "elsewhere" }, "Elsewhere"),
      ]);
    draw();
    ROOT().querySelector<HTMLElement>(".context-ring")?.click();
    draw();
    await Promise.resolve();
    const card = document.querySelector<HTMLElement>("[role=dialog]");
    expect(document.activeElement).toBe(card);
    const elsewhere = ROOT().querySelector<HTMLElement>(".elsewhere");
    elsewhere?.focus();
    draw();
    expect(document.querySelector("[role=dialog]")).toBeNull();
    // Focus stays where it went.
    expect(document.activeElement).toBe(elsewhere);
    m.render(ROOT(), null);
  });
});

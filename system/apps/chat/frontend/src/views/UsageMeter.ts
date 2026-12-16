/**
 * The usage indicators beside the model chip, each a small ring opening a card of its own:
 *
 * - `ContextMeter`, always there while the current model reports how full its context window is (with the cost
 *   beside it on a pay-per-use account), else the chat's token count where neither is reported. Its card shows only
 *   what belongs to the model and account the chat is on now: the context window and, on a pay-per-use account,
 *   what that account has cost in the chat. Where the whole chat's tokens went (every agent, account, model and
 *   helper) is the breakdown, which opens inside the card.
 * - `PlanUsageMeter`, the usage ring, only while a plan limit runs high (from 75%), showing that limit's
 *   percentage. Its card shows every limit of the plan (5-hour and weekly for Claude), when each resets, and each
 *   one's pace. A limit's figure is the account's latest, whichever chat learned it; one past its reset is not shown.
 *
 * `UsageLimitBanner` is the line over the composer once the worst limit passes 90%. Every indicator hides when its
 * figure is not reported: never a 0%.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { meter } from "@imbue/workspace-ui/src/components/meter";
import type { MeterTone } from "@imbue/workspace-ui/src/components/meter";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { placePopover, popoverCardClass } from "@imbue/workspace-ui/src/components/popover";
import type { PopoverAnchor } from "@imbue/workspace-ui/src/components/popover";
import { Portal } from "@imbue/workspace-ui/src/portal";
import { getChatById } from "../models/Chats";
import type { CatalogModelOption } from "../models/HarnessCatalog";
import { getHarnessCatalog, startingEffort } from "../models/HarnessCatalog";
import { changedAxes, effectiveChoice, setModelChoice } from "../models/ModelSettings";
import type { AgentUsage, UsageLevel, UsageMeter as UsageMeterData } from "../models/Usage";
import {
  BANNER_PCT,
  USAGE_HIGH_PCT,
  contextLevel,
  formatPct,
  formatTokens,
  limitBannerText,
  limitLevel,
  limitPhrase,
  liveMeters,
  nextResetAt,
  paceLine,
  planProviderName,
  resetText,
  worstMeter,
} from "../models/Usage";
import type { ChatUsageTotals } from "../models/UsageBreakdown";
import { costText, ESTIMATE_NOTE, hasBreakdown, PARTIAL_NOTE, usageTotals } from "../models/UsageBreakdown";
import { UsageBreakdownView } from "./UsageBreakdownView";
import * as css from "./usageMeterStyles";

/** Claude Code summarizes older messages itself as the context window nears full (its auto-compact, on by
 *  default), so the note is shown only for Claude chats; other harnesses are not known to. */
export const CONTEXT_NOTE = "When it fills up, older messages are summarized to make room.";

const RING_SIZE = 18;
const RING_RADIUS = 7;
const RING_STROKE = 2.5;

const TONE_BY_LEVEL: Record<UsageLevel, MeterTone> = { normal: "primary", warning: "warning", danger: "danger" };
const ARC_BY_LEVEL: Record<UsageLevel, string> = {
  normal: css.RING_ARC_NORMAL,
  warning: css.RING_ARC_WARNING,
  danger: css.RING_ARC_DANGER,
};

/** The chat's live usage figures, or null when its agent reports none. */
function usageOf(chatId: string): AgentUsage | null {
  return getChatById(chatId)?.active_agent.usage ?? null;
}

/** The usage a plan usage indicator shows: only while its worst live limit is at `USAGE_HIGH_PCT` or more. */
export function highPlanUsage(chatId: string, now: Date = new Date()): AgentUsage | null {
  const usage = usageOf(chatId);
  const worst = worstMeter(usage, now);
  return worst !== null && worst.used_pct >= USAGE_HIGH_PCT ? usage : null;
}

/** The catalog's smaller model to suggest when a limit is running out, unless the chat is already on it. */
export function smallerModelOption(chatId: string): CatalogModelOption | null {
  const chat = getChatById(chatId);
  if (chat === undefined) return null;
  const catalog = getHarnessCatalog(chat.active_agent.harness);
  const current = effectiveChoice(chatId, chat.active_agent.model_choice)?.matched ?? null;
  const smaller = catalog?.options.find((option) => option.in_picker && option.label.startsWith("Sonnet")) ?? null;
  if (smaller === null || current === null || current.id === smaller.id || !/^(Opus|Fable)/.test(current.label)) {
    return null;
  }
  return smaller;
}

function switchToModel(chatId: string, option: CatalogModelOption): void {
  const choice = effectiveChoice(chatId, getChatById(chatId)?.active_agent.model_choice);
  if (!choice || choice.matched === null) return;
  const prev = { model_id: choice.matched.id, effort: choice.identity.effort, fast: choice.identity.fast };
  const next = { model_id: option.id, effort: startingEffort(option), fast: false };
  setModelChoice(chatId, next, option, changedAxes(prev, next));
}

function row(label: m.Children, value: string, marker: string): m.Vnode {
  return m("div", { class: `${marker} ${css.ROW}` }, [
    m("span", { class: css.ROW_LABEL }, label),
    m("span", { class: css.ROW_VALUE }, value),
  ]);
}

/** "See breakdown" at the foot of the card (when there is more than one agent or model, or any helper), and the
 *  breakdown itself once it is open. The breakdown opens above the link and the card grows upward from the ring, so
 *  "Hide breakdown" stays where "See breakdown" was and one place opens and closes it; while the breakdown is open the
 *  link keeps to the card's foot as the card scrolls. Exported for tests. */
export function breakdownSlot(
  chatId: string,
  isOpen: boolean,
  onToggle: () => void,
  onHelperOpened: () => void,
): m.Children {
  if (!hasBreakdown(chatId)) return null;
  return [
    isOpen ? m(UsageBreakdownView, { chatId, onHelperOpened }) : null,
    m(
      "div",
      { class: isOpen ? `${css.BREAKDOWN_LINK_ROW} ${css.BREAKDOWN_LINK_ROW_OPEN}` : css.BREAKDOWN_LINK_ROW },
      m(
        "button",
        { type: "button", class: css.BREAKDOWN_LINK, "aria-expanded": isOpen ? "true" : "false", onclick: onToggle },
        isOpen ? "Hide breakdown" : "See breakdown",
      ),
    ),
  ];
}

/** What the context indicator shows beside the ring on an account billed per use: the chat's cost, else its
 *  session's; null on a subscription or with no cost reported. */
export function shownCost(usage: AgentUsage): number | null {
  if (usage.billing !== "per_use") return null;
  return usage.chat_cost_usd ?? usage.session_cost_usd;
}

/** On an account billed for what it uses, what this account has cost so far in this chat: the replies' summed
 *  costs where the harness reports one per reply, else the harness session's running cost; with the latest and the
 *  average reply's. */
function accountCostRows(usage: AgentUsage): m.Children {
  if (usage.billing !== "per_use") return null;
  const total = shownCost(usage);
  const average =
    usage.chat_cost_usd !== null && usage.chat_costed_replies > 0
      ? usage.chat_cost_usd / usage.chat_costed_replies
      : null;
  const isEstimated = isShownCostEstimated(usage);
  const isPartial = isShownCostPartial(usage);
  return [
    total === null
      ? row("Cost on this account", "not reported", "usage-cost")
      : row("Cost on this account", costText(total, isEstimated, isPartial), "usage-cost"),
    usage.last_reply_cost_usd === null
      ? null
      : row("Last reply", costText(usage.last_reply_cost_usd, isEstimated), "usage-last-cost"),
    average === null ? null : row("Average reply", costText(average, isEstimated), "usage-average-cost"),
    isEstimated && total !== null ? m("div", { class: css.CONTEXT_NOTE }, ESTIMATE_NOTE) : null,
    isPartial ? m("div", { class: css.CONTEXT_NOTE }, PARTIAL_NOTE) : null,
  ];
}

/** Whether the cost beside the ring leaves out replies that reported no cost: the chat's summed reply costs, when
 *  some replies on this account could not be priced. The harness session's own running cost is never partial. */
export function isShownCostPartial(usage: AgentUsage): boolean {
  return usage.chat_cost_usd !== null && usage.is_chat_cost_partial === true;
}

/** Whether the cost beside the ring is a list-price estimate: the chat's summed reply costs, when they include one.
 *  The harness session's own running cost (the fallback) is shown as reported. */
export function isShownCostEstimated(usage: AgentUsage): boolean {
  return usage.chat_cost_usd !== null && usage.is_chat_cost_estimated === true;
}

function ring(usedPct: number, level: UsageLevel): m.Vnode {
  const circumference = 2 * Math.PI * RING_RADIUS;
  const filled = (Math.max(0, Math.min(usedPct, 100)) / 100) * circumference;
  const center = RING_SIZE / 2;
  return m(
    "svg",
    {
      class: css.RING_SVG,
      width: RING_SIZE,
      height: RING_SIZE,
      viewBox: `0 0 ${RING_SIZE} ${RING_SIZE}`,
      "aria-hidden": "true",
    },
    [
      m("circle", {
        class: css.RING_TRACK,
        cx: center,
        cy: center,
        r: RING_RADIUS,
        fill: "none",
        "stroke-width": RING_STROKE,
      }),
      m("circle", {
        class: `usage-ring-arc ${ARC_BY_LEVEL[level]}`,
        cx: center,
        cy: center,
        r: RING_RADIUS,
        fill: "none",
        "stroke-width": RING_STROKE,
        "stroke-linecap": "round",
        "stroke-dasharray": `${filled} ${circumference}`,
      }),
    ],
  );
}

function meterBlock(data: UsageMeterData, pace: { text: string; isRunningOut: boolean } | null, now: Date): m.Vnode {
  const reset = resetText(data.resets_at, now);
  return m("div", { class: css.METER, "data-usage-meter": data.key }, [
    m("div", { class: css.METER_LABEL }, [
      m("span", data.label),
      m("span", { class: css.METER_VALUE }, `${formatPct(data.used_pct)} used`),
    ]),
    meter({
      value: data.used_pct / 100,
      tone: TONE_BY_LEVEL[limitLevel(data.used_pct)],
      size: "md",
      label: `${data.label} limit used`,
      extra: css.METER_BAR,
    }),
    reset === null ? null : m("div", { class: css.METER_SUB }, reset),
    pace === null ? null : m("div", { class: pace.isRunningOut ? css.PACE_RUNNING_OUT : css.PACE_OK }, pace.text),
  ]);
}

/** The context window card's contents; exported for tests, which render it without the ring's placement.
 *
 *  Only what belongs to the model and account the chat is on now: how full its context window is, and on a
 *  pay-per-use account what it has cost there; then "See breakdown" for where the whole chat's usage went. */
export function contextCard(chatId: string, usage: AgentUsage, breakdown: m.Children = null): m.ChildArray {
  const used = usage.context_used_pct;
  return [
    used === null
      ? m("div", { class: css.CONTEXT_NOTE }, "This model does not report how full its context window is.")
      : m("div", { class: css.CONTEXT }, [
          m("div", { class: css.METER_LABEL }, [
            m("span", "Context window"),
            m("span", { class: css.METER_VALUE }, `${formatPct(used)} full`),
          ]),
          meter({
            value: used / 100,
            tone: TONE_BY_LEVEL[contextLevel(used)],
            size: "md",
            label: "Context window used",
            extra: css.METER_BAR,
          }),
          getChatById(chatId)?.active_agent.harness === "claude"
            ? m("div", { class: css.CONTEXT_NOTE }, CONTEXT_NOTE)
            : null,
        ]),
    accountCostRows(usage),
    breakdown,
  ];
}

/** The plan usage card's contents: every live limit (the 5-hour and the weekly one for a Claude plan), each with
 *  its own pace line. Exported for tests. */
export function planCard(chatId: string, usage: AgentUsage, now: Date): m.ChildArray {
  const meters = liveMeters(usage, now);
  const isRunningOut = meters.some((data) => paceLine(data, now)?.isRunningOut === true);
  const provider = planProviderName(getChatById(chatId)?.active_agent.harness ?? "claude");
  const smaller = isRunningOut ? smallerModelOption(chatId) : null;
  return [
    ...meters.map((data) => meterBlock(data, paceLine(data, now), now)),
    isRunningOut
      ? m("div", { class: css.TIP }, [
          m(
            "span",
            { class: "min-w-0 flex-1" },
            `${smaller?.label ?? "A smaller model"} uses less of your limit per reply, so it lasts longer.`,
          ),
          smaller === null
            ? null
            : m(
                Button,
                {
                  variant: "secondary",
                  sm: true,
                  extra: "usage-tip-switch shrink-0",
                  onclick: () => switchToModel(chatId, smaller),
                },
                `Switch to ${smaller.label}`,
              ),
        ])
      : null,
    m("div", { class: css.FOOT }, `Limits count all your ${provider} use, not just this chat.`),
  ];
}

/** The open state of one indicator's card: where its button was when pressed, which the card is placed against, and
 *  the button itself, which focus goes back to when the card closes. */
interface CardState {
  anchor: PopoverAnchor | null;
  opener: HTMLElement | null;
}

function cardStateOf(): {
  state: CardState;
  open: (opener: HTMLElement) => void;
  close: () => void;
  onFocusOut: (event: FocusEvent) => void;
} {
  const state: CardState = { anchor: null, opener: null };
  const onKeydown = (event: KeyboardEvent): void => {
    if (state.anchor === null) return;
    if (event.key === "Tab") {
      // As the composer's "+" menu does: closing hands focus to the button, and the Tab then moves on from there.
      close();
      m.redraw();
      return;
    }
    if (event.key !== "Escape") return;
    event.stopImmediatePropagation();
    close();
    m.redraw();
  };
  function open(opener: HTMLElement): void {
    if (state.anchor === null) window.addEventListener("keydown", onKeydown, true);
    state.anchor = opener.getBoundingClientRect();
    state.opener = opener;
  }
  /** Close the card, and give focus back to its button when the card held it (or nothing did); focus the user has
   *  already moved elsewhere stays there. */
  function close(): void {
    if (state.anchor === null) return;
    window.removeEventListener("keydown", onKeydown, true);
    const opener = state.opener;
    const focused = document.activeElement;
    const wasFocusInCard =
      focused === null || focused === document.body || focused.closest("[data-usage-card]") !== null;
    state.anchor = null;
    state.opener = null;
    if (opener !== null && opener.isConnected && wasFocusInCard) opener.focus({ preventScroll: true });
  }
  /** Focus left the card for something else on the page (not for nowhere, as when the window loses focus): the card
   *  closes behind it, and focus stays where it went. */
  function onFocusOut(event: FocusEvent): void {
    const card = event.currentTarget as HTMLElement;
    const next = event.relatedTarget;
    if (state.anchor === null || !(next instanceof Node) || card.contains(next)) return;
    close();
    m.redraw();
  }
  return { state, open, close, onFocusOut };
}

function placeCard(at: PopoverAnchor, vnode: m.VnodeDOM): void {
  const element = vnode.dom as HTMLElement;
  const rect = element.getBoundingClientRect();
  const viewport = { width: window.innerWidth, height: window.innerHeight };
  element.style.maxHeight = `${Math.max(160, at.top - 16)}px`;
  const placement = placePopover(at, { width: rect.width, height: rect.height }, viewport, {
    gap: 6,
    sides: ["above", "below"],
  });
  element.style.left = `${placement.left}px`;
  element.style.top = `${placement.top}px`;
}

/** An indicator button and, while it is open, its card over a sheet that closes it. */
function indicator(
  card: ReturnType<typeof cardStateOf>,
  button: { class: string; label: string; children: m.Children },
  cardLabel: string,
  content: () => m.Children,
  cardWidth: string = css.CARD_NARROW,
): m.Children {
  const at = card.state.anchor;
  return [
    m(
      "button",
      {
        type: "button",
        class: button.class,
        "aria-label": button.label,
        "aria-expanded": at === null ? "false" : "true",
        "aria-haspopup": "dialog",
        ...hoverTooltipAttrs(at === null ? button.label : null),
        onclick: (event: MouseEvent) => {
          event.stopPropagation();
          if (card.state.anchor !== null) card.close();
          else card.open(event.currentTarget as HTMLElement);
        },
      },
      button.children,
    ),
    at === null
      ? null
      : m(Portal, {
          children: [
            m("div", {
              class: css.SHEET,
              onmousedown: (event: MouseEvent) => {
                event.preventDefault();
                event.stopPropagation();
                card.close();
                m.redraw();
              },
            }),
            m(
              "div",
              {
                class: popoverCardClass(`${css.CARD_EXTRA} ${cardWidth}`),
                role: "dialog",
                "aria-label": cardLabel,
                "data-usage-card": "",
                // Focus moves into the card as it opens, so a keyboard reaches what is in it next. After this render:
                // the card renders inside the page's own render, which puts focus back where it was when it ends.
                tabindex: -1,
                style: "left: 0; top: 0;",
                onfocusout: card.onFocusOut,
                oncreate: (cardVnode: m.VnodeDOM) => {
                  placeCard(at, cardVnode);
                  const element = cardVnode.dom as HTMLElement;
                  queueMicrotask(() => {
                    if (element.isConnected) element.focus({ preventScroll: true });
                  });
                },
                onupdate: (cardVnode: m.VnodeDOM) => placeCard(at, cardVnode),
              },
              content(),
            ),
          ],
        }),
  ];
}

/** A usage with nothing reported, for a chat whose live agent reports no usage but whose totals have tokens. */
function emptyUsage(): AgentUsage {
  return {
    meters: [],
    worst_key: null,
    context_used_pct: null,
    session_cost_usd: null,
    chat_input_tokens: null,
    chat_output_tokens: null,
    chat_cached_tokens: null,
    billing: null,
    chat_cost_usd: null,
    chat_costed_replies: 0,
    last_reply_cost_usd: null,
  };
}

/** What the indicator shows where there is no ring (no context fill and no cost reported): the chat's new tokens,
 *  in plus out ("412k tokens"), from its running totals, else the live agent's own; null with no tokens at all. */
export function fallbackTokens(usage: AgentUsage | null, totals: ChatUsageTotals | null): number | null {
  const total = totals?.total ?? null;
  if (total !== null) return total.input_tokens + total.output_tokens;
  if (usage === null || (usage.chat_input_tokens === null && usage.chat_output_tokens === null)) return null;
  return (usage.chat_input_tokens ?? 0) + (usage.chat_output_tokens ?? 0);
}

/** The context window ring and its card. Where the model reports no context fill and the chat no cost, a token count
 *  takes the ring's place and opens the same card; hidden only when there is nothing at all. */
export function ContextMeter(): m.Component<{ chatId: string }> {
  const card = cardStateOf();
  let isBreakdownOpen = false;
  const closeCard = (): void => {
    card.close();
    isBreakdownOpen = false;
  };
  return {
    onremove() {
      card.close();
    },
    view(vnode) {
      const { chatId } = vnode.attrs;
      const totals = usageTotals(chatId);
      const liveUsage = usageOf(chatId);
      // A figure that would read as nothing (0%, $0, 0 tokens) is not shown: a fresh chat shows no indicator.
      const fill = liveUsage?.context_used_pct ?? null;
      const used = fill === null || formatPct(fill) === "0%" ? null : fill;
      const billed = liveUsage === null ? null : shownCost(liveUsage);
      const cost = billed === null || billed <= 0 ? null : billed;
      const counted = used === null && cost === null ? fallbackTokens(liveUsage, totals) : null;
      const tokens = counted === null || counted <= 0 ? null : counted;
      if (used === null && cost === null && tokens === null) {
        closeCard();
        return null;
      }
      const usage = liveUsage ?? emptyUsage();
      if (card.state.anchor === null) isBreakdownOpen = false;
      const costShown =
        cost === null || liveUsage === null
          ? null
          : costText(cost, isShownCostEstimated(liveUsage), isShownCostPartial(liveUsage));
      const costLabel = costShown === null ? null : m("span", { class: css.COST_LABEL }, costShown);
      return indicator(
        card,
        {
          class: css.RING_BUTTON,
          label: [
            used === null ? null : `Context window ${formatPct(used)} full`,
            costShown === null ? null : `${costShown} on this account`,
            tokens === null ? null : `This chat has used ${formatTokens(tokens)} tokens`,
          ]
            .filter((part): part is string => part !== null)
            .join(", "),
          children: [
            used === null ? null : ring(used, contextLevel(used)),
            used === null ? null : m("span", { class: css.RING_PCT }, formatPct(used)),
            costLabel,
            tokens === null ? null : m("span", { class: css.TOKENS_LABEL }, `${formatTokens(tokens)} tokens`),
          ],
        },
        "Context window",
        () =>
          contextCard(
            chatId,
            usage,
            breakdownSlot(
              chatId,
              isBreakdownOpen,
              () => (isBreakdownOpen = !isBreakdownOpen),
              () => {
                closeCard();
                m.redraw();
              },
            ),
          ),
        isBreakdownOpen ? css.CARD_WIDE : css.CARD_NARROW,
      );
    },
  };
}

/** The plan usage chip and its card, shown only while the plan's worst limit is high. It redraws itself when a
 *  limit's reset time passes, since the limit then drops out without any new figure arriving. */
export function PlanUsageMeter(): m.Component<{ chatId: string }> {
  const card = cardStateOf();
  let resetTimer: ReturnType<typeof setTimeout> | null = null;
  let timedFor: number | null = null;

  function scheduleRedrawAtReset(chatId: string): void {
    const at = nextResetAt(usageOf(chatId));
    if (at === timedFor) return;
    if (resetTimer !== null) clearTimeout(resetTimer);
    resetTimer = null;
    timedFor = at;
    if (at === null) return;
    // A timer's delay is capped near 24.8 days; a later reset is caught by an earlier redraw.
    resetTimer = setTimeout(
      () => {
        resetTimer = null;
        timedFor = null;
        m.redraw();
      },
      Math.min(Math.max(0, at - Date.now()) + 1000, 2_000_000_000),
    );
  }

  return {
    onremove() {
      card.close();
      if (resetTimer !== null) clearTimeout(resetTimer);
    },
    view(vnode) {
      const { chatId } = vnode.attrs;
      scheduleRedrawAtReset(chatId);
      const now = new Date();
      const usage = highPlanUsage(chatId, now);
      const worst = worstMeter(usage, now);
      if (usage === null || worst === null) {
        card.close();
        return null;
      }
      const level = limitLevel(worst.used_pct);
      return indicator(
        card,
        {
          class: css.PLAN_BUTTON,
          label: `Plan usage: ${formatPct(worst.used_pct)} of your ${limitPhrase(worst)} used`,
          children: [
            ring(worst.used_pct, level),
            m(
              "span",
              { class: level === "danger" ? css.PLAN_PCT_DANGER : css.PLAN_PCT_WARNING },
              formatPct(worst.used_pct),
            ),
          ],
        },
        "Plan usage",
        () => planCard(chatId, usage, new Date()),
      );
    },
  };
}

/** A reset that moves by no more than this is the same window: the provider rounding one reset time differently.
 *  The backend's ``_RESET_MOVE_TOLERANCE_SECONDS``. */
export const RESET_MOVE_TOLERANCE_SECONDS = 60;

/** The limits a dismissal covers: each one at the banner's level when it was dismissed, by key, with its window's
 *  reset (epoch seconds, or null when not reported). */
export type BannerDismissal = ReadonlyMap<string, number | null>;

/** What dismissing the banner now covers: every live limit already at the banner's level, not just the worst. */
export function dismissalOf(usage: AgentUsage, now: Date): BannerDismissal {
  return new Map(
    liveMeters(usage, now)
      .filter((data) => data.used_pct >= BANNER_PCT)
      .map((data) => [data.key, data.resets_at] as const),
  );
}

/** Whether `dismissal` covers `worst`: the same limit in the same window, its reset within the tolerance. */
export function isDismissed(dismissal: BannerDismissal | undefined, worst: UsageMeterData): boolean {
  if (dismissal === undefined || !dismissal.has(worst.key)) return false;
  const dismissedReset = dismissal.get(worst.key) ?? null;
  if (dismissedReset === null || worst.resets_at === null) return dismissedReset === worst.resets_at;
  return Math.abs(dismissedReset - worst.resets_at) <= RESET_MOVE_TOLERANCE_SECONDS;
}

/** The line over the composer once the chat's worst limit passes 90%. Dismissed per chat until the page reloads. */
export function UsageLimitBanner(): m.Component<{ chatId: string }> {
  const dismissals = new Map<string, BannerDismissal>();
  return {
    view(vnode) {
      const { chatId } = vnode.attrs;
      const now = new Date();
      const usage = usageOf(chatId);
      const worst = worstMeter(usage, now);
      const chat = getChatById(chatId);
      if (usage === null || worst === null || chat === undefined) return null;
      // A dismissal holds for the limits and windows it was made in; the next reset, or another limit reaching the
      // banner's level, brings the banner back.
      if (isDismissed(dismissals.get(chatId), worst)) return null;
      const text = limitBannerText(usage, planProviderName(chat.active_agent.harness), now);
      if (text === null) return null;
      return m(
        "div",
        {
          class: `${bannerClass("usage-limit-banner", "warning")} mx-auto mb-3 w-full max-w-(--width-message-column)`,
          role: "status",
        },
        [
          m("p", { class: "min-w-0 flex-1" }, text),
          m(
            Button,
            {
              variant: "ghost",
              sm: true,
              extra: "usage-limit-banner-dismiss shrink-0",
              onclick: () => dismissals.set(chatId, dismissalOf(usage, new Date())),
            },
            "Dismiss",
          ),
        ],
      );
    },
  };
}

/**
 * The card a failed turn renders as: what went wrong in plain words, the way forward, and the
 * harness's own failure text folded away beneath.
 *
 * The harness's text is the provider's wording ("You've hit your 5-hour limit · resets 7:30pm", a raw
 * 401 body), so it leads with nothing the user needs first. The card leads with the classified kind
 * instead, the same shape as the permission card, and keeps the provider's words one click away.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { MarkdownContent } from "../markdown";
import { getChatById } from "../models/Chats";
import { getHarnessCatalog } from "../models/HarnessCatalog";
import { accountForAgent, areAccountsLoaded, openProviderChooser } from "../models/Providers";
import type { ProviderAccount, UnpickableReason } from "../models/Providers";
import type { AssistantMessageEvent } from "../models/Response";
import { CONTEXT_TOO_LONG_KIND, USAGE_LIMIT_KIND, getEventsForChat } from "../models/Response";
import {
  armLimitRetry,
  disarmLimitRetry,
  isLimitRetryRequestInFlight,
  limitRetryRequestError,
} from "../models/LimitRetry";
import { hasRepliedSince, isAuthFailure, isUsageLimitFailure, messagesToSendAgain } from "./auth-recovery";
import { openReauthTab, prepareReauthTab } from "./ProviderChooserModal";
import { providerMark } from "./providerMarks";
import { beginSwitchToAccountId } from "./SwitchDialog";

const CARD_CLASS = cardClass({ extra: "provider-error max-w-[560px] px-3.5 py-3" });

const BADGE_CLASS =
  "provider-error-badge flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-neutral text-content-subtle";

const SWITCH_LABEL = "Switch to another provider";

interface FailureCopy {
  title: string;
  detail: string;
}

/** Whether the usage limit this failure names has lifted by `now`; false when the harness did not say when it would.
 *  A lifted limit shows as recovered rather than as a card. */
export function hasLimitLifted(event: AssistantMessageEvent, now: Date): boolean {
  const reset = limitResetTime(event);
  return reset !== null && reset.getTime() <= now.getTime();
}

/** When the usage limit this failure names lifts, or null when the harness did not say (or said it unreadably). */
function limitResetTime(event: AssistantMessageEvent): Date | null {
  if (!event.limit_resets_at) return null;
  const reset = new Date(event.limit_resets_at);
  return Number.isNaN(reset.getTime()) ? null : reset;
}

// A timeout longer than 2^31-1 ms (about 24.8 days) fires at once, and a monthly limit can reset further off than
// that, so the wait for a reset is taken in steps of at most a day.
const MAX_RESET_WAIT_STEP_MS = 24 * 60 * 60 * 1000;

// The failed turns, by event id, whose page is already waiting to redraw at their limit's reset.
const resetRedrawsScheduled = new Set<string>();

/** Redraw the page once this failure's limit resets, so its card gives way to the reset line though nothing else
 *  changes then. */
function redrawWhenLimitLifts(event: AssistantMessageEvent): void {
  const reset = limitResetTime(event);
  if (reset === null || reset.getTime() <= Date.now() || resetRedrawsScheduled.has(event.event_id)) return;
  resetRedrawsScheduled.add(event.event_id);
  const waitForReset = (): void => {
    const remaining = reset.getTime() - Date.now();
    if (remaining > 0) {
      setTimeout(waitForReset, Math.min(remaining, MAX_RESET_WAIT_STEP_MS));
      return;
    }
    resetRedrawsScheduled.delete(event.event_id);
    m.redraw();
  };
  waitForReset();
}

/** When the limit resets, as the user's clock reads it: "at 7:30 PM" today, "on Dec 12 at 7:30 PM" otherwise. A
 *  limit that has already reset gets no card at all (the chat shows it as recovered), so this only ever names a
 *  time still to come. */
function resetPhrase(event: AssistantMessageEvent, now: Date): string | null {
  const reset = limitResetTime(event);
  if (reset === null || reset.getTime() <= now.getTime()) return null;
  const time = reset.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (reset.toDateString() === now.toDateString()) return `at ${time}`;
  const date = reset.toLocaleDateString([], { month: "short", day: "numeric" });
  return `on ${date} at ${time}`;
}

/** Whether the chat app is to send the messages this failure refused once its limit resets: a retry is armed on it,
 *  and the chat has not moved on from it since, which leaves the retry nothing to send. */
export function isRetryArmed(event: AssistantMessageEvent, chatId: string): boolean {
  return (
    getChatById(chatId)?.active_agent.limit_retry?.failed_event_id === event.event_id &&
    messagesToSendAgain(getEventsForChat(chatId), event, isUsageLimitFailure) !== null
  );
}

/** What the card says, from the failure's kind, where known the provider the chat runs on, whether a retry is armed
 *  on it, and whether the chat's agent can compact its conversation. */
export function describeFailure(
  event: AssistantMessageEvent,
  provider: string | null,
  now: Date,
  isArmed: boolean,
  canCompact: boolean,
): FailureCopy {
  const who = provider ?? "The model provider";
  if (event.is_auth_error) {
    // The auth family also holds a spent credit balance or proxy budget, which signing in again does not fix.
    return {
      title: "Account not working",
      detail: `This chat's ${provider ?? "AI"} account was refused. Its sign-in may have expired, or its credit run out.`,
    };
  }
  if (event.is_provider_fault) {
    return {
      title: event.api_error_kind === "overloaded" ? `${who} is overloaded` : `${who} hit an error`,
      detail: "This isn't an Imbue Studio problem. Try again in a moment.",
    };
  }
  switch (event.api_error_kind) {
    case USAGE_LIMIT_KIND: {
      const reset = resetPhrase(event, now);
      const next =
        reset === null
          ? null
          : isArmed
            ? `Your message will be sent again when it resets ${reset}.`
            : `It resets ${reset}.`;
      return {
        title: provider ? `${provider} usage limit reached` : "Usage limit reached",
        detail: ["This account has used up its plan for now.", next].filter(Boolean).join(" "),
      };
    }
    case "rate_limit":
      return { title: "Too many requests right now", detail: `${who} is limiting requests. Try again in a moment.` };
    case CONTEXT_TOO_LONG_KIND:
      return {
        title: "This conversation is too long",
        detail: canCompact
          ? "It's too long for the model to take in. Start a new chat, or send /compact to shorten it."
          : "It's too long for the model to take in. Start a new chat.",
      };
    case "request_too_large":
      return {
        title: "This message is too large",
        detail: `${who} can't take this much at once. Try sending less.`,
      };
    case "permission":
      return { title: "Request not allowed", detail: `${who} says this account isn't allowed to make this request.` };
    case "not_found":
      return { title: "Model not found", detail: `${who} couldn't find the model this chat uses.` };
    default:
      return { title: "This reply didn't finish", detail: refusedRequestDetail(event.api_error_message) };
  }
}

/** What a refused request's card says under its title: the provider's own message for it, which is the one part of
 *  the refusal a person can act on, when the failure carried one. */
function refusedRequestDetail(providerMessage: string | null): string {
  if (providerMessage === null) return "The provider's message below says what went wrong.";
  return `The provider said: ${/[.!?]$/.test(providerMessage) ? providerMessage : `${providerMessage}.`}`;
}

/** The failed turn a switch begun from its card has the chat app send the refused messages of, read when the account
 *  is picked: none once the chat has moved on from it (a reply, a later failure of its family, or a message of the
 *  user's since), as the chat app would then send nothing and the switch waits for the next send like any other. */
function resendRefusedByAtPick(chatId: string, failed: AssistantMessageEvent | null): string | null {
  if (failed === null) return null;
  const family = failed.is_auth_error ? isAuthFailure : isUsageLimitFailure;
  return messagesToSendAgain(getEventsForChat(chatId), failed, family) === null ? null : failed.event_id;
}

/** Moves this chat to the account picked: a rebind for another account on the same harness and lane, a handoff
 *  otherwise. The chooser lists the chat's own account but refuses it, saying why. Given the failed turn whose
 *  refused messages the chat app can send again (``failed``), the switch goes at once and sends them. */
function renderSwitchButton(
  chatId: string,
  accountId: string,
  reason: UnpickableReason,
  isPrimary: boolean,
  failed: AssistantMessageEvent | null,
): m.Vnode {
  return m(
    Button,
    {
      variant: isPrimary ? "primary" : "secondary",
      extra: "provider-error-switch",
      onclick: () =>
        openProviderChooser({
          onSignedIn: (chosen) => beginSwitchToAccountId(chatId, chosen, resendRefusedByAtPick(chatId, failed)),
          ...(accountId ? { unpickable: { accountId, reason } } : {}),
        }),
    },
    SWITCH_LABEL,
  );
}

/**
 * "Sign in again" resolves the chat's own account from its `account` label, so the chooser opens ON that account
 * and re-authenticates it in place -- every chat bound to it recovers. When the label names no signed-in account (a
 * chat from before accounts, or one whose account was signed out and signed in again as a new one), there is
 * nothing to re-authenticate: the account signed in, or picked, is what this chat moves to.
 */
function renderSignInAgainButton(
  chatId: string,
  accountId: string,
  isChatKnown: boolean,
  failed: AssistantMessageEvent,
): m.Vnode {
  return m(
    Button,
    {
      variant: "primary",
      extra: "provider-error-sign-in",
      onclick: () => {
        // Before the account list has loaded no account reads as signed in, which says nothing
        // about whether this chat's is gone.
        const isOwnAccountSignedIn = accountId !== "" && (!areAccountsLoaded() || accountForAgent(accountId) !== null);
        openProviderChooser(
          isOwnAccountSignedIn
            ? { accountId, signInTab: openReauthTab(accountId) }
            : !isChatKnown
              ? {}
              : {
                  onSignedIn: (chosen) =>
                    beginSwitchToAccountId(chatId, chosen, resendRefusedByAtPick(chatId, failed)),
                },
        );
      },
    },
    "Sign in again",
  );
}

/** Has the chat app send the refused messages once the limit resets, or calls that off once armed. Offered only while
 *  the limit says when it resets and the failure still has messages to send again. */
function renderRetryButton(event: AssistantMessageEvent, chatId: string): m.Vnode | null {
  const isArmed = isRetryArmed(event, chatId);
  const isOffered =
    resetPhrase(event, new Date()) !== null &&
    messagesToSendAgain(getEventsForChat(chatId), event, isUsageLimitFailure) !== null;
  if (!isArmed && !isOffered) return null;
  return m(
    Button,
    {
      variant: "secondary",
      extra: isArmed ? "provider-error-retry-cancel" : "provider-error-retry",
      readonly: isLimitRetryRequestInFlight(event.event_id),
      onclick: () => void (isArmed ? disarmLimitRetry : armLimitRetry)(chatId, event.event_id),
    },
    isArmed ? "Don't retry" : "Retry when the limit resets",
  );
}

/** The ways forward, the first primary and the rest secondary: a sign-in failure offers signing in again (an expired
 *  login is fixable) and the switch (a spent balance mostly is not); a spent plan offers the switch and a retry once it
 *  resets, since signing in would not lift it; a conversation too long for the model offers none here, since another
 *  provider meets the same limit; any other failure offers the switch, its account named current rather than
 *  failing. Every switch but the sign-in's lasts only until the agent replies again, which says the provider answers.
 *  All wait for the chat list, which can land after the transcript: the move needs the chat, and the retry is
 *  reported on it. */
function renderActions(event: AssistantMessageEvent, chatId: string): m.Vnode[] {
  const chat = getChatById(chatId);
  const accountId = chat?.active_agent.account_id ?? "";
  if (event.is_auth_error) {
    prepareReauthTab();
    return [
      renderSignInAgainButton(chatId, accountId, chat !== undefined, event),
      ...(chat === undefined ? [] : [renderSwitchButton(chatId, accountId, "failing", false, event)]),
    ];
  }
  if (chat === undefined || hasRepliedSince(getEventsForChat(chatId), event)) return [];
  if (event.api_error_kind === USAGE_LIMIT_KIND) {
    const retry = renderRetryButton(event, chatId);
    return [renderSwitchButton(chatId, accountId, "limited", true, event), ...(retry === null ? [] : [retry])];
  }
  // Another provider meets the same limit on how much a conversation can hold.
  if (event.api_error_kind === CONTEXT_TOO_LONG_KIND) return [];
  // The card's one way forward, so its primary.
  return [renderSwitchButton(chatId, accountId, "current", true, null)];
}

function renderBadge(account: ProviderAccount | null): m.Vnode {
  const mark = account === null ? "" : providerMark(account.lane, 16);
  return m("div", { class: BADGE_CLASS }, m.trust(mark || icon("alert", { size: 16 })));
}

/** The chat's provider account, once both the chat and the account list are known. */
export function accountOfChat(chatId: string): ProviderAccount | null {
  const accountId = getChatById(chatId)?.active_agent.account_id;
  return accountId ? accountForAgent(accountId) : null;
}

/** Whether the chat's agent can compact its conversation: false until the chat page's model menu has loaded the
 *  harness catalogs, whose landing redraws the card. */
export function canChatCompact(chatId: string): boolean {
  return getHarnessCatalog(getChatById(chatId)?.active_agent.harness)?.supports_compaction === true;
}

export function renderProviderErrorCard(event: AssistantMessageEvent, chatId: string, text: string): m.Vnode {
  const account = accountOfChat(chatId);
  const copy = describeFailure(
    event,
    account?.provider ?? null,
    new Date(),
    isRetryArmed(event, chatId),
    canChatCompact(chatId),
  );
  const actions = renderActions(event, chatId);
  const retryError = limitRetryRequestError(event.event_id);
  if (event.api_error_kind === USAGE_LIMIT_KIND) redrawWhenLimitLifts(event);
  return m("div", { class: CARD_CLASS }, [
    m("div", { class: "provider-error-eyebrow flex items-center gap-1.5 type-caption text-content-subtle" }, [
      m.trust(icon("alert", { size: 16, className: "shrink-0" })),
      m("span", "Couldn't reply"),
    ]),
    m("div", { class: "provider-error-body mt-2.5 flex items-start gap-2.5" }, [
      renderBadge(account),
      m("div", { class: "min-w-0 flex-1" }, [
        m("div", { class: "provider-error-title type-title text-content" }, copy.title),
        m("div", { class: "provider-error-detail type-caption text-content-subtle" }, copy.detail),
      ]),
    ]),
    actions.length > 0
      ? m("div", { class: "provider-error-actions mt-3 flex flex-wrap items-center gap-2" }, actions)
      : null,
    retryError !== null
      ? m("p", { class: "provider-error-retry-error mt-2 type-caption text-content-danger" }, retryError)
      : null,
    m("details", { class: "provider-error-message mt-2.5 type-caption text-content-subtle" }, [
      m("summary", { class: "cursor-pointer" }, "Show the provider's message"),
      m(
        "div",
        { class: "mt-1.5 rounded-md bg-surface-sunken p-2" },
        m(MarkdownContent, { content: text, requestedAt: event.timestamp, expansionKeyPrefix: event.event_id }),
      ),
    ]),
  ]);
}

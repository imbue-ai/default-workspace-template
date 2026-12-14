/**
 * Shared rendering functions for transcript events.
 * Used by both ChatPanel and SubagentView.
 */

import { LINK_CLASS } from "@imbue/workspace-ui/src/components/page";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { Button, buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { failureButtonVariant } from "@imbue/workspace-ui/src/app_contract";
import m from "mithril";
import { MarkdownContent } from "../markdown";
import { readComposerDraft } from "../models/ComposerDraft";
import { mayHoldStudioWidget } from "../studio-widgets";
import type { TranscriptEvent, AssistantMessageEvent, ToolResultEvent, ToolCall } from "../models/Response";
import { getEventDetailState, getEventDetailVersion, getEventsForChat, requestEventDetail } from "../models/Response";
import { getChatById } from "../models/Chats";
import { accountForAgent, areAccountsLoaded, openProviderChooser } from "../models/Providers";
import { openSubagentView } from "../shell";
import { openReauthTab, prepareReauthTab } from "./ProviderChooserModal";
import { beginSwitchToAccountId } from "./SwitchDialog";
import { failedTurnRemediesSignature, renderFailedTurnRemedies } from "./failed-turn-remedies";
import { SWITCH_PROVIDER_LABEL, chooseProviderToSwitchChat } from "./provider-switch";
import {
  isResendingAfterSignIn,
  isSignedInSince,
  messagesToSendAgain,
  resendStateOf,
  sendAgain,
} from "./auth-recovery";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { activityDotClass } from "@imbue/workspace-ui/src/components/activityDot";
import { disclosureChevron } from "@imbue/workspace-ui/src/components/disclosure";
import { getExpansionVersion, isBlockExpanded, setBlockExpanded } from "./expansion-state";
import type { PermissionResolution, RequestResolution, SecretResolution } from "./message-classification";
import { asPermissionResolution, isSkillExpansionUserMessage } from "./message-classification";
import { PermissionCard, isFiledPermissionRequest, parsePermissionRequest } from "./permission-card";
import { SecretCard, isFiledSecretRequest, parseSecretRequest } from "./secret-card";
import { ToolChipGroup, type ChipEntry } from "./ToolChipGroup";
import { AutocompactNotice } from "./AutocompactNotice";
import { compactionChips, type CompactionPart } from "./compaction-chips";
import { isReplyAwaitingAnswer } from "./last-reply";
import { STRETCH_PIECES_CLASS, STRETCH_TEXT_EDGE_CLASS, renderAgentProse } from "./machine-bubbles";
import { railNodeAttrs } from "./agent-rail";
import { runningCallElapsed, runningToolCall } from "./ActivityIndicator";
import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { BADGE_PART } from "@imbue/workspace-ui/src/themes/parts";

/** A permission-request tool call's own verdict: its own request id's entry in
 *  `resolutionsByRequestId`, or null while the request awaits a decision (or
 *  when the call is unparseable). */
function resolutionForCall(
  toolCall: ToolCall,
  toolResult: ToolResultEvent | null,
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution>,
): PermissionResolution | null {
  const details = parsePermissionRequest(toolCall, toolResult);
  return asPermissionResolution(details ? resolutionsByRequestId.get(details.requestId) : undefined);
}

/** A secret request's own verdict, by its request id, or null while it awaits an answer. */
function secretResolutionForCall(
  toolCall: ToolCall,
  toolResult: ToolResultEvent | null,
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution>,
): SecretResolution | null {
  const details = parseSecretRequest(toolCall, toolResult);
  const resolution = details ? resolutionsByRequestId.get(details.requestId) : undefined;
  return resolution === "stored" || resolution === "declined" || resolution === "superseded" ? resolution : null;
}

// Per-kind user_message rendering lives in user-message-display.ts (the display
// half of the classify/display split). Re-exported here so existing importers --
// conversation-rows, ProgressBlock -- keep their import path.
export { renderUserMessage, StableUserMessage } from "./user-message-display";

/** Build a tool_call_id -> tool_result map, merging skill-expansion
 *  user_messages into the output of their preceding "Skill" tool call so
 *  the SKILL.md body renders inside the same dropdown rather than as a
 *  separate inline chip. */
export function buildToolResultsWithSkillExpansions(events: TranscriptEvent[]): Map<string, ToolResultEvent> {
  const sorted = [...events].sort((a, b) => a.timestamp.localeCompare(b.timestamp));
  const toolResults = new Map<string, ToolResultEvent>();
  for (const e of sorted) {
    if (e.type === "tool_result" && e.tool_call_id) {
      toolResults.set(e.tool_call_id, e);
    }
  }
  // Walk chronologically. Skill tool_call_ids are queued in FIFO order as
  // they appear and matched to skill-expansion user_messages in the same
  // order. A single assistant_message may carry multiple Skill calls; a
  // second assistant_message may queue another Skill call before any
  // expansion for the previous one has arrived. In both cases each
  // expansion must land on the right call, hence a queue rather than a
  // single "most recent" slot.
  const pendingSkillCallIds: string[] = [];
  for (const e of sorted) {
    if (e.type === "assistant_message" && e.tool_calls) {
      for (const tc of e.tool_calls) {
        if (tc.tool_name === "Skill") {
          pendingSkillCallIds.push(tc.tool_call_id);
        }
      }
      continue;
    }
    if (e.type === "user_message" && isSkillExpansionUserMessage(e) && pendingSkillCallIds.length > 0) {
      const targetCallId = pendingSkillCallIds.shift() as string;
      const existing = toolResults.get(targetCallId);
      const expansion = e.content ?? "";
      const baseOutput = existing?.output ?? "";
      const mergedOutput = baseOutput ? `${baseOutput}\n\n${expansion}` : expansion;
      if (existing) {
        toolResults.set(targetCallId, { ...existing, output: mergedOutput });
      } else {
        toolResults.set(targetCallId, {
          timestamp: e.timestamp,
          type: "tool_result",
          event_id: `skill-expansion-${targetCallId}`,
          source: e.source,
          tool_call_id: targetCallId,
          tool_name: "Skill",
          output_chars: mergedOutput.length,
          output: mergedOutput,
          is_error: false,
        });
      }
    }
  }
  return toolResults;
}

export function countResolvedToolResults(
  toolCalls: ToolCall[] | undefined,
  toolResults: Map<string, ToolResultEvent>,
): number {
  if (!toolCalls) return 0;
  let count = 0;
  for (const tc of toolCalls) {
    if (toolResults.has(tc.tool_call_id)) count++;
  }
  return count;
}

export function countSubagentCards(toolCalls: ToolCall[] | undefined): number {
  if (!toolCalls) return 0;
  let count = 0;
  for (const tc of toolCalls) {
    if (tc.subagent_metadata) count++;
  }
  return count;
}

/** A cheap content fingerprint of the tool_results this message resolves, so the memo
 *  below repaints when a result is SUPERSEDED in place (same tool_call_id, new content) --
 *  e.g. a codex interrupt's synthetic "Interrupted." result is later replaced by the real
 *  one. Result-presence counting alone misses this (both are "present"). */
function resolvedResultSignature(
  toolCalls: ToolCall[] | undefined,
  toolResults: Map<string, ToolResultEvent>,
): string {
  if (!toolCalls) {
    return "";
  }
  return toolCalls
    .map((tc) => {
      const result = toolResults.get(tc.tool_call_id);
      return result
        ? `${tc.tool_call_id}:${result.is_error}:${result.output_chars}:${result.error_snippet ?? ""}:${
            result.tk_stamp?.length ?? 0
          }`
        : "-";
    })
    .join("|");
}

/** The input outside the event that the auth-error note renders from: whether the chat is known
 *  yet, which account it is bound to, and, once that account signed in again, the message offered
 *  again and how its send went. The memo below has to carry it -- the chat list and the account
 *  list can land after the transcript. */
function reauthNoteSignature(event: AssistantMessageEvent, chatId: string): string {
  if (!event.is_auth_error) return "";
  const chat = getChatById(chatId);
  if (chat === undefined) return "unknown";
  const bound = `bound:${chat.active_agent.account_id ?? ""}`;
  if (!isSignedInSince(event, chatId)) return bound;
  const prompts = messagesToSendAgain(getEventsForChat(chatId), event);
  const resending = isResendingAfterSignIn(chatId) ? "resending" : "-";
  return `${bound}|recovered|${prompts?.map((prompt) => prompt.event_id).join(",") ?? "-"}|${resendStateOf(event.event_id, prompts) ?? "-"}|${resending}`;
}

/** What a picker in this event's text is drawn from outside the event: whether it takes clicks, and the draft its
 *  pills read as pressed from. Empty for text that carries no picker. */
function pickerSignature(event: AssistantMessageEvent, chatId: string): string {
  if (!mayHoldStudioWidget(event.text || "")) return "";
  return `${isReplyAwaitingAnswer(chatId, event.event_id)}|${readComposerDraft(chatId)}`;
}

/** What this event's chip row shows of the call the agent is running now: its id and how long the turn has run, or
 *  nothing when the call is not this event's. The running chip's look and clock live outside the event, so the memo
 *  below has to carry them. */
function runningChipSignature(event: AssistantMessageEvent, chatId: string): string {
  const running = runningToolCall(chatId);
  if (running === null || !event.tool_calls.some((call) => call.tool_call_id === running.tool_call_id)) return "";
  return `${running.tool_call_id}|${runningCallElapsed(chatId) ?? ""}`;
}

export function StableAssistantMessage(): m.Component<{
  event: AssistantMessageEvent;
  toolResults: Map<string, ToolResultEvent>;
  chatId: string;
  isStretchHead: boolean;
}> {
  let renderedEvent: AssistantMessageEvent | null = null;
  let renderedToolResultCount = 0;
  let renderedSubagentCardCount = 0;
  let renderedResultSignature = "";
  let renderedReauthSignature = "";
  let renderedRemediesSignature = "";
  let renderedRunningChipSignature = "";
  let renderedPickerSignature = "";
  let renderedIsStretchHead = false;
  let renderedDetailVersion = -1;
  let renderedExpansionVersion = -1;
  return {
    onbeforeupdate(vnode) {
      const { event, toolResults, chatId, isStretchHead } = vnode.attrs;
      const currentToolResultCount = countResolvedToolResults(event.tool_calls, toolResults);
      // A subagent card can appear after the message was first rendered: the
      // backend re-broadcasts the parent with subagent_metadata once a running
      // subagent's linkage lands. Repaint when that count grows so the plain
      // tool-call block upgrades to the rich card.
      const currentSubagentCardCount = countSubagentCards(event.tool_calls);
      const currentResultSignature = resolvedResultSignature(event.tool_calls, toolResults);
      return (
        // A supersession replaces the event object in the store (new reference), so a
        // reference change catches an assistant-message text/tool_calls rewrite; the
        // result signature catches a tool_result rewrite. Both are needed since the
        // presence counts alone do not move when content is replaced in place. The
        // detail version catches an on-demand payload arriving for an expanded block.
        event !== renderedEvent ||
        currentToolResultCount !== renderedToolResultCount ||
        currentSubagentCardCount !== renderedSubagentCardCount ||
        currentResultSignature !== renderedResultSignature ||
        reauthNoteSignature(event, chatId) !== renderedReauthSignature ||
        failedTurnRemediesSignature(event, chatId) !== renderedRemediesSignature ||
        runningChipSignature(event, chatId) !== renderedRunningChipSignature ||
        pickerSignature(event, chatId) !== renderedPickerSignature ||
        isStretchHead !== renderedIsStretchHead ||
        getEventDetailVersion(chatId) !== renderedDetailVersion ||
        // Opening a tool chip swaps WHICH detail panel exists, so it needs a
        // real re-render to build one.
        getExpansionVersion() !== renderedExpansionVersion
      );
    },
    view(vnode) {
      const event = vnode.attrs.event;
      const toolResults = vnode.attrs.toolResults;
      const chatId = vnode.attrs.chatId;
      const isStretchHead = vnode.attrs.isStretchHead;
      renderedEvent = event;
      renderedToolResultCount = countResolvedToolResults(event.tool_calls, toolResults);
      renderedSubagentCardCount = countSubagentCards(event.tool_calls);
      renderedResultSignature = resolvedResultSignature(event.tool_calls, toolResults);
      renderedReauthSignature = reauthNoteSignature(event, chatId);
      renderedRemediesSignature = failedTurnRemediesSignature(event, chatId);
      renderedRunningChipSignature = runningChipSignature(event, chatId);
      renderedPickerSignature = pickerSignature(event, chatId);
      renderedIsStretchHead = isStretchHead;
      renderedDetailVersion = getEventDetailVersion(chatId);
      renderedExpansionVersion = getExpansionVersion();

      return m(
        "div",
        { class: STRETCH_PIECES_CLASS },
        renderAssistantRun([event], toolResults, chatId, new Map(), new Map(), stretchRun(isStretchHead)),
      );
    },
  };
}

/** One message of a stretch of the agent's output, as a part of the stretch. */
export function renderAssistantMessage(
  event: AssistantMessageEvent,
  toolResults: Map<string, ToolResultEvent>,
  chatId: string,
  isStretchHead = false,
): m.Vnode {
  return m(
    "div",
    { id: event.event_id, class: "message message-assistant", key: event.event_id },
    m(StableAssistantMessage, { event, toolResults, chatId, isStretchHead }),
  );
}

/** Whether this call renders as a sub-agent card. Gated on the description,
 *  which a harness's parser stamps on its delegating call alone, so the card
 *  stands as soon as that call is issued -- before its subagent session is
 *  linked -- showing a non-clickable "Running…" until
 *  `subagent_metadata.session_id` arrives. A sub-agent is a whole conversation,
 *  not an action, so it never joins the chips. */
function isSubagentCardCall(toolCall: ToolCall): boolean {
  return Boolean(toolCall.subagent_metadata || toolCall.description);
}

/** Whether a call renders as a card of its own instead of joining the chip row.
 *  Naming the rule once keeps {@link isChipOnlyEvent} from drifting away from
 *  what appendEventParts actually does with a call. */
function rendersAsCard(toolCall: ToolCall, result: ToolResultEvent | null): boolean {
  return (
    isSubagentCardCall(toolCall) ||
    isFiledPermissionRequest(toolCall, result) ||
    isFiledSecretRequest(toolCall, result)
  );
}

/** Whether a call joins a chip row rather than standing as a card. */
export function rendersAsChip(toolCall: ToolCall, toolResults: Map<string, ToolResultEvent>): boolean {
  return !rendersAsCard(toolCall, toolResults.get(toolCall.tool_call_id) ?? null);
}

/** One member of an assistant run: an assistant event, or a compaction, whose chips
 *  join the run's chip row like a tool call's. */
export type RunPart = AssistantMessageEvent | CompactionPart;

/** Whether a part's entire contribution to a run is chips: no thinking
 *  toggle, no prose, and every call one that chips rather than cards. Nothing
 *  in such a part can break a chip row, which is what lets a consecutive run
 *  of them share one (see buildRows). A compaction is chips alone. */
export function isChipOnlyEvent(event: RunPart, toolResults: Map<string, ToolResultEvent>): boolean {
  if (event.type === "compaction") return true;
  if (event.has_thinking) return false;
  if (event.text) return false;
  const toolCalls = event.tool_calls || [];
  if (toolCalls.length === 0) return false;
  return toolCalls.every((call) => !rendersAsCard(call, toolResults.get(call.tool_call_id) ?? null));
}

/**
 * A run of assistant events as ONE part of the agent's turn.
 *
 * A harness emits an event per model response, so what a reader sees as one
 * message -- a line of intent, then the calls that carry it out -- arrives as
 * several. A row each sets them a full message gap apart and stacks a lone chip
 * per row; handing the run to renderAssistantRun lays them out exactly as they
 * would have laid out had the harness sent them as one event: prose, then the
 * single wrapping chip row tucked under it. Both are what a step's revealed
 * work already gets.
 *
 * Unmemoized, unlike {@link renderAssistantMessage}, which is why buildRows
 * sends a lone event there instead. The cost is a shallow vnode diff per
 * redraw: MarkdownContent guards its own re-parse on unchanged content, so the
 * markdown is not re-rendered either way.
 */
export function renderAssistantRunRow(
  events: RunPart[],
  toolResults: Map<string, ToolResultEvent>,
  chatId: string,
  isStretchHead = false,
): m.Vnode {
  const key = events[0].event_id;
  return m(
    "div",
    { id: key, class: `message message-assistant ${STRETCH_PIECES_CLASS}`, key },
    renderAssistantRun(events, toolResults, chatId, new Map(), new Map(), stretchRun(isStretchHead)),
  );
}

export function renderSubagentCard(
  toolCall: ToolCall,
  chatId: string,
  isRunning: boolean,
  layout: RunLayout = "nested",
): m.Vnode {
  const metadata = toolCall.subagent_metadata;
  // Description and agent type come from the tool call itself, so the card renders fully
  // even before the subagent session is linked; fall back to metadata if the tool input
  // fields are absent (older events).
  const description = toolCall.description || metadata?.description || "Sub-agent";
  const agentType = toolCall.subagent_type || metadata?.agent_type || "";
  const sessionId = metadata?.session_id;

  // The header status indicator communicates whether the sub-agent is still working: a pulsing
  // green dot while the Agent call is in flight (no tool result yet), switching to a muted
  // checkmark -- like a completed progress step -- once the sub-agent finishes. On completion the
  // whole card also drops its green accent for neutral grey, since green reads as "active".
  const statusIndicator = isRunning
    ? m("span", {
        class: `subagent-card-status-dot subagent-card-status-dot--running ${activityDotClass("size-2")}`,
        "aria-label": "Sub-agent is working",
        ...hoverTooltipAttrs("Working", "above"),
      })
    : m(
        "svg",
        {
          class: "subagent-card-status-check shrink-0 text-content-subtle",
          width: 16,
          height: 16,
          viewBox: "0 0 16 16",
          fill: "none",
          "aria-label": "Sub-agent finished",
          ...hoverTooltipAttrs("Finished", "above"),
        },
        // Same filled-circle-with-check mark used for a done step in the progress timeline.
        m.trust(
          '<circle cx="8" cy="8" r="7" fill="currentColor"/>' +
            '<path d="M4.5 8L7 10.5L11.5 6" stroke="white" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
        ),
      );

  const cardTone = isRunning
    ? "border-border-selected bg-surface-selected"
    : "subagent-card--done border-border bg-surface-sunken";
  const linkBase =
    "shrink-0 whitespace-nowrap rounded-sm type-body transition-[color] duration-base ease-out focus-ring-gap";
  return m(
    "div",
    {
      class:
        `subagent-card ${layout === "stretch" ? "" : "my-3 "}flex items-center justify-between gap-3 ` +
        `rounded-xl border px-4 py-3 ${cardTone}`,
      ...(layout === "stretch" ? railNodeAttrs("box") : {}),
    },
    [
      m("div", { class: "subagent-card-header flex min-w-0 flex-1 items-center gap-2" }, [
        statusIndicator,
        m("span", { class: "subagent-card-description truncate type-title text-content" }, description),
        agentType
          ? m("span", { class: badgeClass("neutral", { mono: true, extra: "shrink-0" }), ...BADGE_PART }, agentType)
          : null,
      ]),
      // The click-through needs the subagent session_id, which only arrives once the call is
      // linked. The label stays "View conversation" throughout so it doesn't flip-flop; before
      // the session is known it renders as a muted, non-clickable placeholder (there is no
      // conversation to open yet), becoming an active link the moment linkage lands.
      sessionId
        ? m(
            "a",
            {
              class: `subagent-card-link ${linkBase} ${LINK_CLASS}`,
              href: "javascript:void(0)",
              onclick(e: Event) {
                e.preventDefault();
                e.stopPropagation();
                openSubagentView(chatId, sessionId);
              },
            },
            "View conversation",
          )
        : m(
            "span",
            {
              class: `subagent-card-link subagent-card-link--pending ${linkBase} cursor-default text-content-subtlest hover:text-content-subtle`,
            },
            "View conversation",
          ),
    ],
  );
}

/** A note under an API error: why, and what to do about it. */
const API_ERROR_NOTE_CLASS = "message-api-error-note mt-1.5 type-caption text-content-subtle";

/** The row of a failed turn's buttons, the first primary and the rest secondary. */
const FAILED_TURN_ACTIONS_CLASS = "message-api-error-actions mt-2 flex flex-wrap gap-2";

/** The two ways out under an auth failure, as the turn's buttons: "Sign in again", the first and so the primary, and
 *  "Switch provider" beside it.
 *
 * "Sign in again" resolves the chat's own account from its `account` label, so the chooser opens
 * ON that account and re-authenticates it in place -- every chat bound to it recovers. When the
 * label names no signed-in account (a chat from before accounts, or one whose account was signed
 * out and signed in again as a new one), there is nothing to re-authenticate: the account signed
 * in, or picked, is what this chat moves to.
 */
function renderReauthAction(chatId: string): m.Children {
  const chat = getChatById(chatId);
  const accountId = chat?.active_agent.account_id ?? "";
  prepareReauthTab();
  return [
    m("div", { class: API_ERROR_NOTE_CLASS }, "This provider is no longer working."),
    m("div", { class: FAILED_TURN_ACTIONS_CLASS }, [
      m(
        Button,
        {
          variant: failureButtonVariant(true, false),
          sm: true,
          extra: "message-api-error-action",
          onclick: () => {
            // Before the account list has loaded no account reads as signed in, which says nothing
            // about whether this chat's is gone.
            const isOwnAccountSignedIn =
              accountId !== "" && (!areAccountsLoaded() || accountForAgent(accountId) !== null);
            openProviderChooser(
              isOwnAccountSignedIn
                ? { accountId, signInTab: openReauthTab(accountId) }
                : chat === undefined
                  ? {}
                  : { onSignedIn: (chosen) => beginSwitchToAccountId(chatId, chosen) },
            );
          },
        },
        "Sign in again",
      ),
      // Two ways out, because the right one depends on whether the credential is fixable, which
      // the user knows and we do not: an expired login is, a spent quota mostly is not. The second
      // moves this chat to the account picked. It waits for the chat list, which can land after the
      // transcript: the move needs the chat.
      chat === undefined
        ? null
        : m(
            Button,
            {
              variant: failureButtonVariant(false, false),
              sm: true,
              extra: "message-api-error-action",
              onclick: () => chooseProviderToSwitchChat(chatId),
            },
            SWITCH_PROVIDER_LABEL,
          ),
    ]),
  ];
}

/** A failed sign-in turn whose account has since been signed in again, wherever that happened: one
 *  neutral line in place of the red failure, and the message it failed on to send again while the
 *  turn is still the chat's newest. The provider's own text stays one click away. */
function renderSignedInAgain(event: AssistantMessageEvent, chatId: string, text: string): m.Vnode {
  const prompts = messagesToSendAgain(getEventsForChat(chatId), event);
  const state = resendStateOf(event.event_id, prompts);
  // An unconfirmed send may already be with the agent, so it gets the composer's unconfirmed
  // wording: check before sending, and a button that says it sends again.
  const offer =
    state === "unconfirmed"
      ? {
          lead: " Couldn't confirm your message arrived. The agent may already have it, so check its terminal before you send it again. ",
          label: "Send again",
        }
      : state === "failed"
        ? { lead: " That didn't send. ", label: "Try again" }
        : { lead: " ", label: "Send your message again" };
  // The messages a press sends again, while there are any to send.
  const resend = state === "sent" ? null : prompts;
  const isResending = resend !== null && isResendingAfterSignIn(chatId);
  return m("div", { class: bannerClass("message-auth-recovered", "neutral", { block: true }) }, [
    m("p", { class: "message-auth-recovered-lead" }, [
      "Signed in again.",
      isResending ? " Sending your message again\u2026" : resend !== null ? offer.lead.trimEnd() : null,
    ]),
    resend !== null && !isResending
      ? m(
          "div",
          { class: FAILED_TURN_ACTIONS_CLASS },
          m(
            Button,
            {
              variant: failureButtonVariant(true, false),
              sm: true,
              extra: "message-auth-recovered-action",
              disabled: state === "sending",
              onclick: () => void sendAgain(chatId, event.event_id, resend),
            },
            offer.label,
          ),
        )
      : null,
    m("details", { class: "message-auth-recovered-details mt-1.5 type-caption text-content-subtle" }, [
      m("summary", { class: "cursor-pointer" }, "See details"),
      m(MarkdownContent, { content: text, requestedAt: event.timestamp, expansionKeyPrefix: event.event_id }),
    ]),
  ]);
}

/** What a failed turn says when the provider's servers failed or nothing named the cause, in place of text that is
 *  not a sentence for people, and under a provider's own sentence about its servers failing. No blame either way:
 *  the turn may have gone through Imbue's own model proxy. */
const PROVIDER_TROUBLE_REMEDY = "Try again in a moment.";
const PROVIDER_TROUBLE_LINE = `The model provider is having trouble. ${PROVIDER_TROUBLE_REMEDY}`;
const CONTEXT_TOO_LONG_REMEDY = "Start a new chat, or send /compact to shorten it.";
const CONTEXT_TOO_LONG_LINE = `This conversation is too long for the model to take in. ${CONTEXT_TOO_LONG_REMEDY}`;
/** A request the provider refused for a reason of ours rather than its servers', with the provider's own message
 *  for it when the failure carried one: that message is the one part of the refusal a person can act on. */
function requestRefusedLine(providerMessage: string | null): string {
  if (providerMessage === null) return "The model provider refused this request.";
  return `The model provider refused this request: ${/[.!?]$/.test(providerMessage) ? providerMessage : `${providerMessage}.`}`;
}
// The line for each kind (``api_error_kind``) of request the provider refused; a refused kind not named here gets
// ``requestRefusedLine``.
const REFUSED_REQUEST_LINES: Readonly<Record<string, string>> = {
  context_too_long: CONTEXT_TOO_LONG_LINE,
  permission: "The model provider says this account isn't allowed to make this request.",
  not_found: "The model provider couldn't find the model this chat uses.",
  request_too_large: "This message is too large for the model provider to take. Try sending less at once.",
  rate_limit: "This account has reached the model provider's rate limit. Wait a little, then try again.",
};

/** The plain line a failed turn leads with when its text is not a sentence for people: "having trouble" only for a
 *  provider fault or a failure nothing named, since trying again does not help a refused request. */
function failedTurnLine(event: AssistantMessageEvent): string {
  if (event.is_provider_fault || event.api_error_kind === null) return PROVIDER_TROUBLE_LINE;
  return REFUSED_REQUEST_LINES[event.api_error_kind] ?? requestRefusedLine(event.api_error_message);
}

/** The tiny muted "thinking" toggle atop an assistant message whose harness recorded
 *  readable reasoning. The text itself loads on demand (payload-free wire) and expands
 *  inline; the toggle is deliberately minimal -- most readers never open it. */
function renderThinkingDisclosure(event: AssistantMessageEvent, chatId: string): m.Vnode {
  const expansionKey = `think:${event.event_id}`;
  const isExpanded = isBlockExpanded(expansionKey);
  if (isExpanded) {
    requestEventDetail(chatId, event.event_id);
  }
  // The body is always in the DOM (CSS reveals it under --expanded), so the click
  // handler's direct class toggle is all a collapse needs -- no re-render.
  const detail = getEventDetailState(chatId, event.event_id);
  let body: m.Vnode;
  if (detail?.state === "loaded") {
    body = m("div", { class: "thinking-body" }, detail.detail.thinking ?? "");
  } else if (detail?.state === "unavailable") {
    body = m("div", { class: "thinking-body thinking-body--note" }, "No longer available");
  } else {
    body = m("div", { class: "thinking-body thinking-body--note" }, "Loading\u2026");
  }
  return m("div", { class: `thinking-disclosure${isExpanded ? " thinking-disclosure--expanded" : ""}` }, [
    m(
      "button",
      {
        type: "button",
        class: buttonClass("quiet", { extra: "thinking-toggle" }),
        "aria-expanded": isExpanded ? "true" : "false",
        onclick(e: Event) {
          const toggle = e.currentTarget as HTMLElement;
          const disclosure = toggle.parentElement;
          if (disclosure) {
            // Toggle the DOM directly (memoized wrappers skip re-patching)
            // AND record it so a fresh mount renders in the same state.
            const nowExpanded = disclosure.classList.toggle("thinking-disclosure--expanded");
            toggle.setAttribute("aria-expanded", nowExpanded ? "true" : "false");
            setBlockExpanded(expansionKey, nowExpanded);
            if (nowExpanded) {
              // Kick off the fetch; the redraw renders the loading note (or the
              // cached text) into the just-revealed body.
              requestEventDetail(chatId, event.event_id);
              m.redraw();
            }
          }
        },
      },
      [disclosureChevron("auto", { size: 12 }), "thinking"],
    ),
    body,
  ]);
}

/** Where a run's pieces stand: on a stretch's line, each one placed for it (prose as bubbles, chip rows on the text
 *  edge), or nested inside a piece that holds them (a step's unfurled work, a handoff's summary turn), as plain text
 *  and chip rows off the line. */
export type RunLayout = "stretch" | "nested";

export interface RunPlacement {
  readonly layout: RunLayout;
  /** The stretch's first piece: a bubble that opens the run squares its corner toward the face. */
  readonly isStretchHead: boolean;
}

const NESTED_RUN: RunPlacement = { layout: "nested", isStretchHead: false };

/** A run on a stretch's line; `isStretchHead` when it is the stretch's first part. */
export function stretchRun(isStretchHead = false): RunPlacement {
  return { layout: "stretch", isStretchHead };
}

/** A chip row on the stretch's text edge, wrapping where a bubble's text would. */
const STRETCH_CHIPS_CLASS = "agent-chips max-w-[calc(80%+2rem)] px-4";

/**
 * Render a run of assistant events as interleaved prose and tool-chip rows.
 *
 * Consecutive tool calls collapse into ONE chip row even across event
 * boundaries, which is what makes a sequence read as one line of "what it did":
 * a harness emits one event per model response, so three tool calls in a row are
 * usually three events, and grouping only within an event would leave them as
 * three separate rows. Prose breaks the run and starts a fresh row after it.
 * A compaction's chips join the row like a call's, and the one-time Auto-compact
 * notice goes under the row that holds its anchor compaction.
 *
 * Callers that hold a whole list of events (a step's revealed work, an ungrouped
 * run, a handoff's body) pass them all so the merging can happen; a caller that
 * holds one event (a lone message in a stretch) passes just that one.
 */
export function renderAssistantRun(
  events: RunPart[],
  toolResults: Map<string, ToolResultEvent>,
  chatId: string,
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution> = new Map(),
  secretNotesByRequestId: ReadonlyMap<string, string> = new Map(),
  placement: RunPlacement = NESTED_RUN,
): m.Children[] {
  const children: m.Children[] = [];
  // One array for the whole run, emptied in place by `splice` rather than
  // reassigned: appendEventParts holds this same reference, so swapping in a
  // fresh array here would leave it pushing into the flushed one.
  const pendingChips: ChipEntry[] = [];
  let isNoticeUnderRow = false;
  const isOnLine = placement.layout === "stretch";

  // Anything that is not a tool chip ends the run in progress: the row has to
  // land above whatever interrupted it, in transcript order.
  const flushChips = (): void => {
    if (pendingChips.length === 0) return;
    const row = m(ToolChipGroup, { chips: pendingChips.splice(0), toolResults, chatId, isOnLine });
    children.push(isOnLine ? m("div", { class: STRETCH_CHIPS_CLASS, ...railNodeAttrs("chips") }, row) : row);
    if (isNoticeUnderRow) {
      children.push(
        isOnLine
          ? m("div", { class: STRETCH_TEXT_EDGE_CLASS, ...railNodeAttrs("box") }, m(AutocompactNotice))
          : m(AutocompactNotice),
      );
      isNoticeUnderRow = false;
    }
  };

  for (const event of events) {
    if (event.type === "compaction") {
      pendingChips.push(...compactionChips(event));
      isNoticeUnderRow ||= event.isNoticeAnchor;
      continue;
    }
    appendEventParts(
      event,
      toolResults,
      chatId,
      resolutionsByRequestId,
      secretNotesByRequestId,
      { layout: placement.layout, isStretchHead: placement.isStretchHead && children.length === 0 },
      children,
      pendingChips,
      flushChips,
    );
  }
  flushChips();
  return children;
}

/**
 * Render the children (text + tool calls) of a single assistant message.
 * The one-event case of {@link renderAssistantRun}; kept as its own name
 * because most callers have exactly one event.
 */
export function renderAssistantMessageChildren(
  event: AssistantMessageEvent,
  toolResults: Map<string, ToolResultEvent>,
  chatId: string,
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution> = new Map(),
  secretNotesByRequestId: ReadonlyMap<string, string> = new Map(),
  placement: RunPlacement = NESTED_RUN,
): m.Children[] {
  return renderAssistantRun([event], toolResults, chatId, resolutionsByRequestId, secretNotesByRequestId, placement);
}

/** A piece that is not a bubble or a chip row, met at its edge when it stands on a stretch's line. */
function onLineAsBox(piece: m.Children, placement: RunPlacement): m.Children {
  return placement.layout === "stretch" ? m("div", railNodeAttrs("box"), piece) : piece;
}

/** One event's contribution to a run: its thinking toggle, its prose and its
 *  cards, while its plain tool calls accumulate onto the run's open chip row
 *  (`pendingChips`), which `flushChips` closes off.
 *
 *  Appends into the run's own `children` rather than returning its own list:
 *  `flushChips` writes the chip row there too, and a run's parts have to
 *  interleave in ONE array to stay in transcript order -- an event that is
 *  prose, then a tool call, then a sub-agent card would otherwise land its chip
 *  row above its own prose. */
function appendEventParts(
  event: AssistantMessageEvent,
  toolResults: Map<string, ToolResultEvent>,
  chatId: string,
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution>,
  secretNotesByRequestId: ReadonlyMap<string, string>,
  placement: RunPlacement,
  children: m.Children[],
  pendingChips: ChipEntry[],
  flushChips: () => void,
): void {
  const textContent = event.text || "";
  const toolCalls = event.tool_calls || [];
  const isOnLine = placement.layout === "stretch";

  if (event.has_thinking) {
    flushChips();
    const disclosure = renderThinkingDisclosure(event, chatId);
    children.push(
      isOnLine ? m("div", { class: STRETCH_TEXT_EDGE_CLASS, ...railNodeAttrs("box") }, disclosure) : disclosure,
    );
  }
  if (textContent) {
    flushChips();
    if (event.is_auth_error && isSignedInSince(event, chatId)) {
      children.push(onLineAsBox(renderSignedInAgain(event, chatId, textContent), placement));
    } else if (event.is_api_error || event.is_auth_error) {
      // A model API error, in light red. The provider's own sentence is shown as written; a response body or a
      // status line (``is_error_text_raw``) gives way to a plain line of ours and goes behind "See details".
      //
      // An auth error gets a button as well. It is the one failure the user can actually
      // fix, and the fix is not obvious from the provider's wording -- which is usually a
      // raw 401 body. Inline rather than a modal, so it waits to be clicked instead of
      // throwing a sign-in screen over whatever the user was doing.
      const isRaw = event.is_error_text_raw;
      children.push(
        onLineAsBox(
          m("div", { class: bannerClass("message-api-error", "danger", { block: true }) }, [
            isRaw
              ? event.is_auth_error
                ? null
                : m("p", { class: "message-api-error-lead" }, failedTurnLine(event))
              : m(MarkdownContent, {
                  content: textContent,
                  requestedAt: event.timestamp,
                  expansionKeyPrefix: event.event_id,
                }),
            // A provider's own sentence says what went wrong but not, for these, what to do about it.
            !isRaw && (event.is_provider_fault || event.api_error_kind === "context_too_long")
              ? m(
                  "div",
                  { class: API_ERROR_NOTE_CLASS },
                  event.is_provider_fault ? PROVIDER_TROUBLE_REMEDY : CONTEXT_TOO_LONG_REMEDY,
                )
              : null,
            event.is_auth_error ? renderReauthAction(chatId) : null,
            renderFailedTurnRemedies(event, chatId),
            isRaw ? m("div", { class: "mt-1.5 type-caption" }, m(SeeDetails, { details: textContent })) : null,
          ]),
          placement,
        ),
      );
    } else {
      const prose = renderAgentProse({
        text: textContent,
        timestamp: event.timestamp,
        expansionKeyPrefix: event.event_id,
        layout: isOnLine ? "bubble" : "plain",
        isStretchHead: placement.isStretchHead && children.length === 0,
        chatId,
        isPickerLive: mayHoldStudioWidget(textContent) && isReplyAwaitingAnswer(chatId, event.event_id),
      });
      if (prose !== null) children.push(prose);
    }
  }
  for (const toolCall of toolCalls) {
    const result = toolResults.get(toolCall.tool_call_id) ?? null;
    if (isSubagentCardCall(toolCall)) {
      // The Agent call's tool result arrives only when the sub-agent finishes, so its
      // absence is our signal that the sub-agent is still actively working.
      const subagentRunning = !toolResults.has(toolCall.tool_call_id);
      flushChips();
      children.push(renderSubagentCard(toolCall, chatId, subagentRunning, placement.layout));
      continue;
    }
    // A permission request renders as its own card (the request, a verdict or
    // button, and the raw call) rather than a chip: it is something to ACT on,
    // so it must not be one click away behind a chip.
    // Gated on the input-only predicate so the card shows even while the request
    // is still pending -- the same signal the timeline walk uses to lift it out
    // of its step. The resolution (once the user decides) comes from the walk,
    // looked up by this call's own request id so a message batching more than
    // one permission request resolves each of its cards independently.
    if (isFiledPermissionRequest(toolCall, result)) {
      const resolution = resolutionForCall(toolCall, result, resolutionsByRequestId);
      flushChips();
      children.push(
        onLineAsBox(
          m(PermissionCard, { toolCall, toolResult: result, resolution, chatId, assistantEventId: event.event_id }),
          placement,
        ),
      );
      continue;
    }
    // A secret request renders as the secret card: the inputs the user answers on,
    // then the verdict once the chat app's notice lands (or the page's own submit).
    if (isFiledSecretRequest(toolCall, result)) {
      const resolution = secretResolutionForCall(toolCall, result, resolutionsByRequestId);
      const details = parseSecretRequest(toolCall, result);
      const note = details ? (secretNotesByRequestId.get(details.requestId) ?? null) : null;
      flushChips();
      children.push(onLineAsBox(m(SecretCard, { toolCall, toolResult: result, resolution, note, chatId }), placement));
      continue;
    }
    pendingChips.push({ kind: "tool", call: toolCall, eventId: event.event_id });
  }
}

/**
 * Render a permission-break timeline item: the issuing assistant message (its
 * prose plus the permission card), with the user's granted/denied verdict
 * threaded into the card, as a part of a stretch. Used by the timeline renderers
 * for the `permission` item; goes direct (not via the memoized
 * StableAssistantMessage) so the resolution reaches the card.
 */
export function renderPermissionItem(
  event: AssistantMessageEvent,
  toolResults: Map<string, ToolResultEvent>,
  chatId: string,
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution>,
  secretNotesByRequestId: ReadonlyMap<string, string> = new Map(),
  isStretchHead = false,
): m.Vnode {
  return m(
    "div",
    { id: event.event_id, class: `message message-assistant ${STRETCH_PIECES_CLASS}`, key: event.event_id },
    renderAssistantMessageChildren(
      event,
      toolResults,
      chatId,
      resolutionsByRequestId,
      secretNotesByRequestId,
      stretchRun(isStretchHead),
    ),
  );
}

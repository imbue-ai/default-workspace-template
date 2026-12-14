import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import m from "mithril";
import type { ToolCall, TranscriptEvent } from "../models/Response";
import type { AssistantMessageEvent } from "../models/Response";
import {
  buildToolResultsWithSkillExpansions,
  renderAssistantMessageChildren,
  renderAssistantRun,
  renderSubagentCard,
} from "./message-renderers";
import { isSkillExpansionUserMessage } from "./message-classification";
import { setBlockExpanded } from "./expansion-state";
import { resetResendStatesForTesting } from "./auth-recovery";
import { getOutgoingMessages } from "../models/OutgoingMessages";
import { chatSnapshotFixture } from "../models/chatSnapshotFixture";
import {
  closeProviderChooser,
  getUnpickableAccount,
  isPickingAccount,
  isProviderChooserOpen,
  pickAccount,
  takeChooserAccountId,
  takeChooserSignInTab,
} from "../models/Providers";
import { startChatOnAccount } from "../shell";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";

// Avoid importing the shell connection (chat/shell.ts, which pulls in the agents store) and
// the DOM-dependent markdown renderer (dompurify) at test time; renderSubagentCard only
// needs openSubagentView, and the card path never calls MarkdownContent.
vi.mock("../shell", () => ({ openSubagentView: vi.fn(), startChatOnAccount: vi.fn() }));
vi.mock("../markdown", () => ({ MarkdownContent: () => null }));

// The auth-error note moves the chat through the switch dialog's entry point and reads the chat
// from its model; the chooser's open/pick state is the real module's.
const switching = vi.hoisted(() => {
  // Opening the chooser redraws, and mithril schedules a redraw on an animation frame.
  globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
    setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;
  return {
    chat: undefined as unknown,
    beginSwitchToAccountId: vi.fn(),
    // The account ids the page lists as signed in, and whether it has read that list yet; the rest
    // of the providers module is real.
    signedInAccountIds: new Set<string>(),
    // When each signed-in account last finished a sign-in; absent reads as never stamped.
    signedInAtById: new Map<string, string>(),
    areAccountsLoaded: true,
    // The account a new chat would start on; none at rest.
    selectedAccount: null as { id: string } | null,
    // What a sibling of the composer handed its failure notice; the rest of the composer's module is real.
    raiseFailureNotice: vi.fn(),
    // The tab a click opens for the page of an account's sign-in, or null where the click opens none.
    reauthTab: null as { show: () => void; close: () => void } | null,
    prepareReauthTab: vi.fn(),
  };
});
vi.mock("./SwitchDialog", () => ({ beginSwitchToAccountId: switching.beginSwitchToAccountId }));
vi.mock("./MessageInput", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./MessageInput")>()),
  raiseFailureNotice: switching.raiseFailureNotice,
}));
vi.mock("./ProviderChooserModal", () => ({
  openReauthTab: () => switching.reauthTab,
  prepareReauthTab: switching.prepareReauthTab,
}));
vi.mock("../models/Providers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Providers")>()),
  accountForAgent: (accountId?: string) =>
    accountId !== undefined && switching.signedInAccountIds.has(accountId)
      ? { id: accountId, signed_in_at: switching.signedInAtById.get(accountId) ?? null }
      : null,
  areAccountsLoaded: () => switching.areAccountsLoaded,
  getSelectedAccount: () => switching.selectedAccount,
}));
vi.mock("../models/Chats", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Chats")>()),
  getChatById: () => switching.chat,
}));

// The render paths ask the detail cache for on-demand payloads (and kick off fetches);
// stub those three so tests control the state machine without mithril's XHR.
const { mockDetailState, mockRequestDetail, transcript } = vi.hoisted(() => ({
  mockDetailState: vi.fn(),
  mockRequestDetail: vi.fn(),
  // The chat's held transcript, and the send the recovered sign-in note makes.
  transcript: {
    events: [] as unknown[],
    sendMessage: vi.fn(async () => "ok"),
  },
}));
vi.mock("../models/Response", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Response")>()),
  getEventDetailState: mockDetailState,
  getEventDetailVersion: () => 0,
  requestEventDetail: mockRequestDetail,
  getEventsForChat: () => transcript.events,
  sendMessage: transcript.sendMessage,
}));

function skillToolCall(ts: string, callId: string): TranscriptEvent {
  return {
    timestamp: ts,
    type: "assistant_message",
    event_id: `a-${callId}`,
    source: "test",
    model: "test-model",
    text: "",
    tool_calls: [{ tool_call_id: callId, tool_name: "Skill", input_chars: 2 }],
    stop_reason: null,
    usage: null,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
    api_error_message: null,
    is_error_text_raw: false,
  };
}

function toolResult(ts: string, callId: string, output: string): TranscriptEvent {
  // `output` models the inline body only a frontend-synthesized result carries; real wire
  // events are payload-free (output_chars only). The merge tests exercise both.
  return {
    timestamp: ts,
    type: "tool_result",
    event_id: `r-${callId}`,
    source: "test",
    tool_call_id: callId,
    tool_name: "test-tool",
    output_chars: output.length,
    output,
    is_error: false,
  };
}

function skillExpansion(ts: string, skillName: string, eventId: string): TranscriptEvent {
  return {
    timestamp: ts,
    type: "user_message",
    event_id: eventId,
    source: "test",
    role: "user",
    content: `Base directory for this skill: /home/.claude/skills/${skillName}/\n\n# ${skillName}\n\nBody of ${skillName}.`,
    display: "skill_expansion",
    display_label: skillName,
  };
}

/** What the backend says about a failed turn's text, which the page never reads for itself. */
interface FailedTurnText {
  readonly isRaw: boolean;
  readonly providerMessage?: string;
}
const RAW_TEXT: FailedTurnText = { isRaw: true };
const A_SENTENCE: FailedTurnText = { isRaw: false };

// `isApiError` is separate from `kind`: the backend flags a failure it cannot name, so the
// two are not in lockstep on the wire.
function apiErrorEvent(
  text: string,
  kind: string | null,
  providerFault: boolean,
  failedTurnText: FailedTurnText = A_SENTENCE,
  isApiError: boolean = kind !== null,
): AssistantMessageEvent {
  return {
    timestamp: "2026-08-06T00:00:00.000Z",
    type: "assistant_message",
    event_id: "err-1",
    source: "test",
    model: "<synthetic>",
    text,
    tool_calls: [],
    stop_reason: null,
    usage: null,
    is_auth_error: false,
    is_api_error: isApiError,
    api_error_kind: kind,
    is_provider_fault: providerFault,
    api_error_message: failedTurnText.providerMessage ?? null,
    is_error_text_raw: failedTurnText.isRaw,
  };
}

/** The text behind the tree's "See details", or null when it has none. */
function seeDetailsOf(node: unknown): string | null {
  const found: string[] = [];
  const walk = (current: unknown): void => {
    if (current === null || current === undefined || typeof current !== "object") return;
    if (Array.isArray(current)) {
      current.forEach(walk);
      return;
    }
    const vnode = current as { tag?: unknown; attrs?: { details?: unknown }; children?: unknown };
    if (vnode.tag === SeeDetails && typeof vnode.attrs?.details === "string") found.push(vnode.attrs.details);
    walk(vnode.children);
  };
  walk(node);
  return found.length === 0 ? null : found.join("\n");
}

// Uses allText + collectClasses (defined lower in this file) to read the rendered tree.
describe("renderAssistantMessageChildren API errors", () => {
  it("puts a provider's status line behind See details and leads with a plain line, blaming nobody", () => {
    const children = renderAssistantMessageChildren(
      apiErrorEvent("API Error: 529 Overloaded", "overloaded", true, RAW_TEXT),
      new Map(),
      "agent-1",
    );
    expect(collectClasses(children)).toContain("message-api-error");
    expect(allText(children)).toContain("The model provider is having trouble. Try again in a moment.");
    expect(allText(children)).not.toContain("isn't Imbue Studio's fault");
    expect(seeDetailsOf(children)).toBe("API Error: 529 Overloaded");
  });

  it("keeps a provider's own sentence on screen, with only what to do under it when its servers failed", () => {
    const children = renderAssistantMessageChildren(
      apiErrorEvent("The service is overloaded right now.", "overloaded", true),
      new Map(),
      "agent-1",
    );
    expect(collectClasses(children)).toContain("message-api-error-note");
    expect(allText(children)).toContain("Try again in a moment.");
    expect(allText(children)).not.toContain("having trouble");
    expect(seeDetailsOf(children)).toBeNull();
  });

  it("leads a conversation too long for the model with what gets past it, since trying again fails the same way", () => {
    const body =
      'API Error: 400 {"type":"error","error":{"type":"invalid_request_error",' +
      '"message":"prompt is too long: 214332 tokens > 200000 maximum"}}';
    for (const [text, failedTurnText, line] of [
      [
        body,
        RAW_TEXT,
        "This conversation is too long for the model to take in. Start a new chat, or send /compact to shorten it.",
      ],
      // The provider's own sentence already says it is too long, so the note under it carries only the way out.
      ["Prompt is too long", A_SENTENCE, "Start a new chat, or send /compact to shorten it."],
    ] as const) {
      const children = renderAssistantMessageChildren(
        apiErrorEvent(text, "context_too_long", false, failedTurnText),
        new Map(),
        "agent-1",
      );
      expect(allText(children)).toContain(line);
      expect(allText(children)).not.toContain("having trouble");
    }
  });

  it("leads a request the provider refused with the provider's own message, the body behind See details", () => {
    const body =
      'API Error: 400 {"type":"error","error":{"type":"invalid_request_error","message":"max_tokens: too large"}}';
    const children = renderAssistantMessageChildren(
      apiErrorEvent(body, "invalid_request", false, { isRaw: true, providerMessage: "max_tokens: too large" }),
      new Map(),
      "agent-1",
    );
    expect(allText(children)).toContain("The model provider refused this request: max_tokens: too large.");
    expect(allText(children)).not.toContain("having trouble");
    expect(seeDetailsOf(children)).toBe(body);
  });

  it("says only that the provider refused a request whose failure carried no message", () => {
    const children = renderAssistantMessageChildren(
      apiErrorEvent("API Error: 400", "invalid_request", false, RAW_TEXT),
      new Map(),
      "agent-1",
    );
    expect(allText(children)).toContain("The model provider refused this request.");
    expect(seeDetailsOf(children)).toBe("API Error: 400");
  });

  it("shows a failed turn's text as the backend says to, whatever the text looks like", () => {
    // The page decides nothing from the text: a body the backend did not call raw stays on screen.
    const text = 'The provider said {"no": true}';
    const children = renderAssistantMessageChildren(
      apiErrorEvent(text, "invalid_request", false, A_SENTENCE),
      new Map(),
      "agent-1",
    );
    expect(findVnode(children, (vnode) => vnode.attrs?.content === text)).not.toBeNull();
    expect(allText(children)).not.toContain("The model provider refused this request");
    expect(seeDetailsOf(children)).toBeNull();
  });

  it("leads a credential failure whose text is a raw body with the way to sign in again", () => {
    const body = '401 {"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}';
    const children = renderAssistantMessageChildren(
      { ...apiErrorEvent(body, null, false, RAW_TEXT, false), is_auth_error: true },
      new Map(),
      "agent-1",
    );
    expect(allText(children)).toContain("This provider is no longer working.");
    expect(allText(children)).not.toContain("having trouble");
    expect(seeDetailsOf(children)).toBe(body);
  });

  it("styles a client-side error red but adds no not-our-fault note", () => {
    const children = renderAssistantMessageChildren(
      apiErrorEvent("API Error: 429 rate_limit_error", "rate_limit", false, RAW_TEXT),
      new Map(),
      "agent-1",
    );
    const classes = collectClasses(children);
    expect(classes).toContain("message-api-error");
    expect(classes).not.toContain("message-api-error-note");
  });

  it("styles a failure whose kind is unnamed red, with no not-our-fault note", () => {
    // The largest family of Claude Code failures: stamped as a failure, but its `server_error`
    // label covers failures that never reached a server, so no kind is claimed. The red block
    // hangs off `is_api_error` alone -- gate it on the kind and these render as plain prose.
    const children = renderAssistantMessageChildren(
      apiErrorEvent("API Error: Your computer went to sleep mid-response.", null, false, RAW_TEXT, true),
      new Map(),
      "agent-1",
    );
    const classes = collectClasses(children);
    expect(classes).toContain("message-api-error");
    expect(classes).not.toContain("message-api-error-note");
  });

  it("leaves an ordinary assistant message unstyled", () => {
    const children = renderAssistantMessageChildren(
      apiErrorEvent("Here's the fix.", null, false),
      new Map(),
      "agent-1",
    );
    expect(collectClasses(children)).not.toContain("message-api-error");
  });
});

describe("isSkillExpansionUserMessage", () => {
  it("reads the backend's display decision, with zero content sniffing", () => {
    expect(isSkillExpansionUserMessage({ content: "x", display: "skill_expansion" })).toBe(true);
    expect(isSkillExpansionUserMessage({ content: "Base directory for this skill: /x" })).toBe(false);
    expect(isSkillExpansionUserMessage({ content: "hello" })).toBe(false);
  });
});

describe("buildToolResultsWithSkillExpansions", () => {
  it("folds a skill-expansion user_message into the matching Skill tool call's output", () => {
    const events = [
      skillToolCall("2026-04-28T01:00:00Z", "tc-skill"),
      toolResult("2026-04-28T01:00:01Z", "tc-skill", "Loading skill..."),
      skillExpansion("2026-04-28T01:00:02Z", "build-app", "u-exp"),
    ];
    const results = buildToolResultsWithSkillExpansions(events);
    const skillResult = results.get("tc-skill");
    expect(skillResult).toBeDefined();
    expect(skillResult?.output).toContain("Loading skill...");
    expect(skillResult?.output).toContain("Base directory for this skill:");
    expect(skillResult?.output).toContain("# build-app");
  });

  it("creates a synthetic tool_result if the Skill tool call has no explicit result", () => {
    const events = [
      skillToolCall("2026-04-28T01:00:00Z", "tc-skill"),
      skillExpansion("2026-04-28T01:00:01Z", "frontend-design", "u-exp"),
    ];
    const results = buildToolResultsWithSkillExpansions(events);
    const skillResult = results.get("tc-skill");
    expect(skillResult).toBeDefined();
    expect(skillResult?.output).toContain("# frontend-design");
    expect(skillResult?.tool_call_id).toBe("tc-skill");
  });

  it("matches two back-to-back Skill calls to their respective expansions in order", () => {
    const events = [
      skillToolCall("2026-04-28T01:00:00Z", "tc-1"),
      skillExpansion("2026-04-28T01:00:01Z", "alpha", "u-1"),
      skillToolCall("2026-04-28T01:00:02Z", "tc-2"),
      skillExpansion("2026-04-28T01:00:03Z", "beta", "u-2"),
    ];
    const results = buildToolResultsWithSkillExpansions(events);
    expect(results.get("tc-1")?.output).toContain("# alpha");
    expect(results.get("tc-1")?.output).not.toContain("# beta");
    expect(results.get("tc-2")?.output).toContain("# beta");
    expect(results.get("tc-2")?.output).not.toContain("# alpha");
  });

  it("matches two Skill calls inside one assistant_message to expansions in order", () => {
    // Claude may emit multiple parallel tool_use blocks in a single
    // assistant_message. Each Skill call must get its own expansion.
    const events: TranscriptEvent[] = [
      {
        timestamp: "2026-04-28T01:00:00Z",
        type: "assistant_message",
        event_id: "a-multi",
        source: "test",
        model: "test-model",
        text: "",
        tool_calls: [
          { tool_call_id: "tc-a", tool_name: "Skill", input_chars: 2 },
          { tool_call_id: "tc-b", tool_name: "Skill", input_chars: 2 },
        ],
        stop_reason: null,
        usage: null,
        is_auth_error: false,
        is_api_error: false,
        api_error_kind: null,
        is_provider_fault: false,
        api_error_message: null,
        is_error_text_raw: false,
      },
      skillExpansion("2026-04-28T01:00:01Z", "alpha", "u-a"),
      skillExpansion("2026-04-28T01:00:02Z", "beta", "u-b"),
    ];
    const results = buildToolResultsWithSkillExpansions(events);
    expect(results.get("tc-a")?.output).toContain("# alpha");
    expect(results.get("tc-a")?.output).not.toContain("# beta");
    expect(results.get("tc-b")?.output).toContain("# beta");
    expect(results.get("tc-b")?.output).not.toContain("# alpha");
  });

  it("keeps earlier Skill calls queued when a later Skill call appears before any expansion", () => {
    // Two assistant_messages each issue one Skill call, then two
    // expansions arrive. The first expansion must match the first Skill
    // call, not the most recent one.
    const events: TranscriptEvent[] = [
      skillToolCall("2026-04-28T01:00:00Z", "tc-first"),
      skillToolCall("2026-04-28T01:00:01Z", "tc-second"),
      skillExpansion("2026-04-28T01:00:02Z", "first-skill", "u-1"),
      skillExpansion("2026-04-28T01:00:03Z", "second-skill", "u-2"),
    ];
    const results = buildToolResultsWithSkillExpansions(events);
    expect(results.get("tc-first")?.output).toContain("# first-skill");
    expect(results.get("tc-second")?.output).toContain("# second-skill");
  });

  it("leaves non-Skill tool_results alone", () => {
    const events = [
      {
        timestamp: "2026-04-28T01:00:00Z",
        type: "assistant_message" as const,
        event_id: "a-1",
        source: "test",
        model: "test-model",
        text: "",
        tool_calls: [{ tool_call_id: "tc-read", tool_name: "Read", input_chars: 0 }],
        stop_reason: null,
        usage: null,
        is_auth_error: false,
        is_api_error: false,
        api_error_kind: null,
        is_provider_fault: false,
        api_error_message: null,
        is_error_text_raw: false,
      },
      toolResult("2026-04-28T01:00:01Z", "tc-read", "file contents"),
    ];
    const results = buildToolResultsWithSkillExpansions(events);
    expect(results.get("tc-read")?.output).toBe("file contents");
  });
});

// Recursively gather every string in a Mithril vnode tree (text + children).
function allText(node: unknown): string {
  if (node == null) return "";
  if (typeof node === "string") return node;
  if (Array.isArray(node)) return node.map(allText).join(" ");
  if (typeof node === "object") {
    const v = node as { text?: unknown; children?: unknown };
    return `${allText(v.text)} ${allText(v.children)}`;
  }
  return "";
}

describe("renderSubagentCard", () => {
  it("renders a rich card from the tool call alone, with a non-clickable pending state", () => {
    const toolCall: ToolCall = {
      tool_call_id: "t1",
      tool_name: "Agent",
      input_chars: 2,
      description: "explore foo",
      subagent_type: "Explore",
    };
    const vnode = renderSubagentCard(toolCall, "agent-1", true);
    const text = allText(vnode);
    const classes = collectClasses(vnode).join(" ");

    expect(text).toContain("explore foo");
    expect(text).toContain("Explore");
    // Not yet linked: the label is the muted, non-clickable "View conversation" placeholder.
    expect(text).toContain("View conversation");
    expect(classes).toContain("subagent-card-link--pending");
  });

  it("shows a pulsing running dot on a green card while the sub-agent is working", () => {
    const toolCall: ToolCall = {
      tool_call_id: "t1",
      tool_name: "Agent",
      input_chars: 2,
      description: "explore foo",
      subagent_type: "Explore",
      subagent_metadata: { agent_type: "Explore", description: "explore foo", session_id: "agent-sub1" },
    };
    const classes = collectClasses(renderSubagentCard(toolCall, "agent-1", true)).join(" ");
    expect(classes).toContain("subagent-card-status-dot--running");
    expect(classes).not.toContain("subagent-card-status-check");
    expect(classes).not.toContain("subagent-card--done");
  });

  it("switches to a checkmark and greys the card once the sub-agent finishes", () => {
    const toolCall: ToolCall = {
      tool_call_id: "t1",
      tool_name: "Agent",
      input_chars: 2,
      description: "explore foo",
      subagent_type: "Explore",
      subagent_metadata: { agent_type: "Explore", description: "explore foo", session_id: "agent-sub1" },
    };
    const classes = collectClasses(renderSubagentCard(toolCall, "agent-1", false)).join(" ");
    expect(classes).toContain("subagent-card-status-check");
    expect(classes).toContain("subagent-card--done");
    expect(classes).not.toContain("subagent-card-status-dot--running");
  });

  it("renders a clickable conversation link once the subagent session is linked", () => {
    const toolCall: ToolCall = {
      tool_call_id: "t1",
      tool_name: "Agent",
      input_chars: 2,
      description: "explore foo",
      subagent_type: "Explore",
      subagent_metadata: { agent_type: "Explore", description: "explore foo", session_id: "agent-sub1" },
    };
    const vnode = renderSubagentCard(toolCall, "agent-1", false);
    const text = allText(vnode);
    const classes = collectClasses(vnode).join(" ");

    expect(text).toContain("View conversation");
    // Linked: the active link, not the muted pending placeholder.
    expect(classes).not.toContain("subagent-card-link--pending");
  });

  it("falls back to subagent_metadata fields when the tool call lacks description", () => {
    const toolCall: ToolCall = {
      tool_call_id: "t1",
      tool_name: "Agent",
      input_chars: 2,
      subagent_metadata: { agent_type: "Explore", description: "from metadata", session_id: "agent-sub1" },
    };
    const text = allText(renderSubagentCard(toolCall, "agent-1", false));
    expect(text).toContain("from metadata");
    expect(text).toContain("View conversation");
  });
});

describe("renderAssistantRun", () => {
  function assistantEvent(id: string, text: string, calls: ToolCall[]): AssistantMessageEvent {
    return {
      timestamp: "t",
      type: "assistant_message",
      event_id: id,
      source: "test",
      model: "m",
      text,
      tool_calls: calls,
      stop_reason: null,
      usage: null,
      is_auth_error: false,
      is_api_error: false,
      api_error_kind: null,
      is_provider_fault: false,
      api_error_message: null,
      is_error_text_raw: false,
    };
  }

  function call(id: string, name = "Read"): ToolCall {
    return { tool_call_id: id, tool_name: name, input_chars: 10 };
  }

  /** The chips of each ToolChipGroup in a rendered run, in order. */
  function chipRows(children: unknown[]): string[][] {
    return children
      .filter((c): c is m.Vnode<{ chips: { call: ToolCall }[] }> => {
        const v = c as { attrs?: { chips?: unknown } };
        return Array.isArray(v?.attrs?.chips);
      })
      .map((group) => group.attrs.chips.map((chip) => chip.call.tool_call_id));
  }

  it("merges consecutive tool calls into one row, across event boundaries", () => {
    // A harness emits one event per model response, so a run of tool calls is
    // usually a run of EVENTS -- the case that matters most and the one that
    // grouping within a single event would miss entirely.
    const children = renderAssistantRun(
      [
        assistantEvent("a1", "", [call("t1")]),
        assistantEvent("a2", "", [call("t2", "Bash")]),
        assistantEvent("a3", "", [call("t3")]),
      ],
      new Map(),
      "agent-x",
    );
    expect(chipRows(children)).toEqual([["t1", "t2", "t3"]]);
  });

  it("breaks the row where the agent speaks", () => {
    const children = renderAssistantRun(
      [assistantEvent("a1", "", [call("t1")]), assistantEvent("a2", "and now the other file", [call("t2")])],
      new Map(),
      "agent-x",
    );
    expect(chipRows(children)).toEqual([["t1"], ["t2"]]);
  });

  it("keeps each chip pointing at the event that issued it", () => {
    const children = renderAssistantRun(
      [assistantEvent("a1", "", [call("t1")]), assistantEvent("a2", "", [call("t2")])],
      new Map(),
      "agent-x",
    );
    const group = children.find((c) =>
      Array.isArray((c as { attrs?: { chips?: unknown } })?.attrs?.chips),
    ) as m.Vnode<{
      chips: { eventId: string }[];
    }>;
    // The input of a call is fetched from ITS event, so a merged row cannot
    // collapse them onto one id.
    expect(group.attrs.chips.map((chip) => chip.eventId)).toEqual(["a1", "a2"]);
  });

  it("breaks the row for a sub-agent card, which is a conversation rather than an action", () => {
    const agentCall: ToolCall = {
      tool_call_id: "t2",
      tool_name: "Agent",
      input_chars: 10,
      description: "explore foo",
      subagent_type: "Explore",
    };
    const children = renderAssistantRun(
      [assistantEvent("a1", "", [call("t1"), agentCall, call("t3")])],
      new Map(),
      "agent-x",
    );
    expect(chipRows(children)).toEqual([["t1"], ["t3"]]);
  });

  it("draws the card for any harness's delegating call, by the fields its parser stamped", () => {
    const taskCall: ToolCall = {
      tool_call_id: "t2",
      tool_name: "Task",
      input_chars: 10,
      description: "stub subagent fg",
      subagent_type: "general-purpose",
      subagent_metadata: { agent_type: "general-purpose", description: "stub subagent fg", session_id: "s-1" },
    };
    const children = renderAssistantRun(
      [assistantEvent("a1", "", [call("t1", "Shell"), taskCall])],
      new Map(),
      "agent-x",
    );
    expect(chipRows(children)).toEqual([["t1"]]);
    expect(allText(children)).toContain("stub subagent fg");
    expect(collectClasses(children)).not.toContain("subagent-card-link--pending");
  });

  it("keeps a call with no sub-agent fields among the chips, whatever its tool is named", () => {
    const children = renderAssistantRun(
      [assistantEvent("a1", "", [call("t1"), call("t2", "Agent")])],
      new Map(),
      "agent-x",
    );
    expect(chipRows(children)).toEqual([["t1", "t2"]]);
  });
});

// Walk a mithril vnode tree and collect every element's class string, so tests can assert
// on structural state (e.g. the running vs done status indicator) that allText can't see.
function collectClasses(node: unknown): string[] {
  if (node == null) return [];
  if (Array.isArray(node)) return node.flatMap(collectClasses);
  if (typeof node === "object") {
    // Mithril normalizes the `class` hyperscript attr into `className` on the
    // vnode. Split into tokens so marker classes are found individually even
    // when utilities share the class string.
    const v = node as { attrs?: { className?: unknown }; children?: unknown };
    const own = typeof v.attrs?.className === "string" ? v.attrs.className.split(/\s+/).filter(Boolean) : [];
    return [...own, ...collectClasses(v.children)];
  }
  return [];
}

describe("thinking disclosure", () => {
  function assistantWithThinking(eventId: string, hasThinking: boolean): AssistantMessageEvent {
    return {
      timestamp: "2026-08-06T00:00:00.000Z",
      type: "assistant_message",
      event_id: eventId,
      source: "test",
      model: "m",
      text: "the answer",
      tool_calls: [],
      stop_reason: null,
      usage: null,
      is_auth_error: false,
      is_api_error: false,
      api_error_kind: null,
      is_provider_fault: false,
      api_error_message: null,
      is_error_text_raw: false,
      ...(hasThinking ? { has_thinking: true } : {}),
    };
  }

  beforeEach(() => {
    mockDetailState.mockReset();
    mockRequestDetail.mockReset();
  });

  it("renders the toggle only when the harness recorded readable thinking", () => {
    const withToggle = renderAssistantMessageChildren(assistantWithThinking("th-1", true), new Map(), "agent-1");
    expect(collectClasses(withToggle)).toContain("thinking-toggle");

    const without = renderAssistantMessageChildren(assistantWithThinking("th-2", false), new Map(), "agent-1");
    expect(collectClasses(without)).not.toContain("thinking-toggle");
  });

  it("shows a loading note, then the fetched thinking, then unavailable, when expanded", () => {
    setBlockExpanded("think:th-3", true);
    const event = assistantWithThinking("th-3", true);

    mockDetailState.mockReturnValue(undefined);
    let children = renderAssistantMessageChildren(event, new Map(), "agent-1");
    expect(allText(children)).toContain("Loading");
    // Expanding kicks off (or heals) the on-demand fetch.
    expect(mockRequestDetail).toHaveBeenCalledWith("agent-1", "th-3");

    mockDetailState.mockReturnValue({
      state: "loaded",
      detail: { inputs_by_tool_call_id: {}, output: null, thinking: "pondering deeply" },
    });
    children = renderAssistantMessageChildren(event, new Map(), "agent-1");
    expect(allText(children)).toContain("pondering deeply");

    mockDetailState.mockReturnValue({ state: "unavailable" });
    children = renderAssistantMessageChildren(event, new Map(), "agent-1");
    expect(allText(children)).toContain("No longer available");
  });

  it("does not fetch while collapsed", () => {
    renderAssistantMessageChildren(assistantWithThinking("th-4", true), new Map(), "agent-1");
    expect(mockRequestDetail).not.toHaveBeenCalled();
  });

  it("renders a fresh mount in the recorded expansion state", () => {
    setBlockExpanded("think:th-5", true);
    const expanded = renderAssistantMessageChildren(assistantWithThinking("th-5", true), new Map(), "agent-1");
    expect(collectClasses(expanded)).toContain("thinking-disclosure--expanded");

    const collapsed = renderAssistantMessageChildren(assistantWithThinking("th-6", true), new Map(), "agent-1");
    expect(collectClasses(collapsed)).toContain("thinking-disclosure");
    expect(collectClasses(collapsed)).not.toContain("thinking-disclosure--expanded");
  });

  it("collapses via the DOM class alone, so the memoized wrapper needs no repaint", () => {
    // Regression: the assistant-message wrapper is memoized and skips re-rendering on a
    // toggle, so a collapse that depends on a vdom re-render never happens. The handler
    // must instead flip the class directly on the mounted element (and record the state),
    // exactly like the tool-call header does.
    const redraw = vi.spyOn(m, "redraw").mockImplementation(() => undefined);
    setBlockExpanded("think:th-7", true);
    const children = renderAssistantMessageChildren(assistantWithThinking("th-7", true), new Map(), "agent-1");
    const toggle = findByClass(children, "thinking-toggle");
    const classes = new Set(["thinking-disclosure", "thinking-disclosure--expanded"]);
    const disclosureStub = {
      classList: {
        toggle(name: string): boolean {
          if (classes.has(name)) {
            classes.delete(name);
            return false;
          }
          classes.add(name);
          return true;
        },
      },
    };
    let ariaExpanded = (toggle?.attrs as { "aria-expanded": string })["aria-expanded"];
    expect(ariaExpanded).toBe("true");
    const click = () =>
      (toggle?.attrs as { onclick: (e: unknown) => void }).onclick({
        currentTarget: {
          parentElement: disclosureStub,
          setAttribute(name: string, value: string): void {
            if (name === "aria-expanded") ariaExpanded = value;
          },
        },
      });

    mockRequestDetail.mockReset();
    click();
    expect(classes.has("thinking-disclosure--expanded")).toBe(false);
    expect(ariaExpanded).toBe("false");
    // A collapse fetches nothing and needs no redraw -- the class flip IS the collapse.
    expect(mockRequestDetail).not.toHaveBeenCalled();
    expect(redraw).not.toHaveBeenCalled();

    click();
    expect(classes.has("thinking-disclosure--expanded")).toBe(true);
    expect(ariaExpanded).toBe("true");
    expect(mockRequestDetail).toHaveBeenCalledWith("agent-1", "th-7");

    // The recorded state followed both flips, so a fresh mount agrees with the DOM.
    const remount = renderAssistantMessageChildren(assistantWithThinking("th-7", true), new Map(), "agent-1");
    expect(collectClasses(remount)).toContain("thinking-disclosure--expanded");
    redraw.mockRestore();
  });
});

interface VnodeLike {
  tag?: unknown;
  text?: unknown;
  children?: unknown;
  attrs?: Record<string, unknown>;
}

// Walk a mithril vnode tree and return the first vnode `isMatch` accepts. A match is not
// descended into, so the outermost of a nest of matches wins.
function findVnode(node: unknown, isMatch: (vnode: VnodeLike) => boolean): VnodeLike | null {
  if (node == null || typeof node !== "object") return null;
  if (Array.isArray(node)) {
    for (const child of node) {
      const found = findVnode(child, isMatch);
      if (found !== null) return found;
    }
    return null;
  }
  const v = node as VnodeLike;
  if (isMatch(v)) return v;
  return findVnode(v.children, isMatch);
}

// The first element vnode whose class contains `name`.
function findByClass(node: unknown, name: string): { attrs?: Record<string, unknown> } | null {
  return findVnode(node, (v) => {
    const className = v.attrs?.className;
    return typeof className === "string" && className.split(" ").includes(name);
  });
}

describe("the auth-error note's switch link", () => {
  const OPENAI_ID = "acct-openai";
  const ANTHROPIC_ID = "acct-anthropic";

  function authErrorEvent(): AssistantMessageEvent {
    return { ...apiErrorEvent("API Error: 401 invalid api key", null, false, RAW_TEXT, true), is_auth_error: true };
  }

  function findButton(node: unknown, label: string): { attrs: { onclick: () => void } } | null {
    const found = findVnode(node, (v) => (v.tag === "button" || v.tag === Button) && allText(v).trim() === label);
    return found === null ? null : (found as { attrs: { onclick: () => void } });
  }

  beforeEach(() => {
    closeProviderChooser();
    switching.beginSwitchToAccountId.mockClear();
    vi.mocked(startChatOnAccount).mockClear();
    switching.chat = chatSnapshotFixture("chat-1", { active_agent: { harness: "codex", account_id: OPENAI_ID } });
    switching.signedInAccountIds = new Set([OPENAI_ID, ANTHROPIC_ID]);
    switching.signedInAtById = new Map();
    switching.areAccountsLoaded = true;
    switching.reauthTab = null;
    switching.prepareReauthTab.mockClear();
  });

  it("offers its ways out as buttons, Sign in again primary and Switch provider secondary", () => {
    const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
    const variantOf = (label: string): unknown =>
      (findButton(children, label) as { tag?: unknown; attrs: { variant?: unknown } } | null)?.attrs.variant;

    expect(findButton(children, "Sign in again")).toMatchObject({ tag: Button });
    expect(variantOf("Sign in again")).toBe("primary");
    expect(variantOf("Switch provider")).toBe("secondary");
  });

  it('prepares the tab of its "Sign in again" when the note is drawn, ahead of the click', () => {
    renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

    expect(switching.prepareReauthTab).toHaveBeenCalledOnce();
  });

  it("hands the chooser the tab its click opened for the page of the account's sign-in", () => {
    switching.reauthTab = { show: () => undefined, close: vi.fn() };
    const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
    findButton(children, "Sign in again")!.attrs.onclick();

    expect(takeChooserAccountId()).toBe(OPENAI_ID);
    expect(takeChooserSignInTab()).toBe(switching.reauthTab);
    closeProviderChooser();
  });

  it("signs the chat's own account in again in place while that account is still signed in", () => {
    const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
    findButton(children, "Sign in again")!.attrs.onclick();

    expect(isProviderChooserOpen()).toBe(true);
    expect(isPickingAccount()).toBe(false);
    expect(takeChooserAccountId()).toBe(OPENAI_ID);
    closeProviderChooser();
  });

  it("moves a chat whose account is gone onto the account signed in again, rather than leaving it unbound", () => {
    // Signed out and signed in again: the new sign-in is a new account, and the chat's label still
    // names the old one.
    switching.signedInAccountIds = new Set([ANTHROPIC_ID]);
    const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
    findButton(children, "Sign in again")!.attrs.onclick();

    expect(isPickingAccount()).toBe(true);
    expect(takeChooserAccountId()).toBeNull();
    pickAccount(ANTHROPIC_ID);

    expect(switching.beginSwitchToAccountId).toHaveBeenCalledExactlyOnceWith("chat-1", ANTHROPIC_ID);
  });

  it("signs the chat's own account in again in place while the account list has not loaded", () => {
    switching.areAccountsLoaded = false;
    switching.signedInAccountIds = new Set();
    const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
    findButton(children, "Sign in again")!.attrs.onclick();

    expect(isPickingAccount()).toBe(false);
    expect(takeChooserAccountId()).toBe(OPENAI_ID);
    closeProviderChooser();
  });

  it("switches the failed chat to the account picked, rather than starting a new chat", () => {
    const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
    findButton(children, "Switch provider")!.attrs.onclick();

    expect(isProviderChooserOpen()).toBe(true);
    expect(isPickingAccount()).toBe(true);
    expect(getUnpickableAccount()).toEqual({ accountId: OPENAI_ID, reason: "failing" });

    pickAccount(ANTHROPIC_ID);

    expect(switching.beginSwitchToAccountId).toHaveBeenCalledExactlyOnceWith("chat-1", ANTHROPIC_ID);
    expect(startChatOnAccount).not.toHaveBeenCalled();
    expect(isProviderChooserOpen()).toBe(false);
  });

  describe("once the account has signed in again", () => {
    const PROMPT = {
      timestamp: "2026-08-05T23:59:59.000Z",
      type: "user_message",
      event_id: "prompt-1",
      source: "test",
      content: "Summarize the deploy thread",
    };

    beforeEach(() => {
      resetResendStatesForTesting();
      transcript.sendMessage.mockClear();
      switching.signedInAtById = new Map([[OPENAI_ID, "2026-08-06T00:05:00.000Z"]]);
    });

    it("stops asking for a sign-in and offers the failed message again while nothing came after it", async () => {
      transcript.events = [PROMPT, authErrorEvent()];
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      expect(allText(children)).toContain("Signed in again.");
      expect(findButton(children, "Sign in again")).toBeNull();
      expect(collectClasses(children)).not.toContain("message-api-error");
      findButton(children, "Send your message again")!.attrs.onclick();
      await Promise.resolve();
      expect(transcript.sendMessage).toHaveBeenCalledExactlyOnceWith(
        "chat-1",
        "Summarize the deploy thread",
        expect.any(String),
      );
    });

    it("sends a prompt that carried context as it was first sent, and paints only the user's words", async () => {
      transcript.events = [
        {
          ...PROMPT,
          display: "prompt_with_context",
          content: "<context>seed</context>\nSummarize the deploy thread",
          display_body: "Summarize the deploy thread",
        },
        authErrorEvent(),
      ];
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
      const bubblesBefore = getOutgoingMessages("chat-1").length;

      findButton(children, "Send your message again")!.attrs.onclick();
      expect(
        getOutgoingMessages("chat-1")
          .slice(bubblesBefore)
          .map((bubble) => bubble.content),
      ).toEqual(["Summarize the deploy thread"]);
      await Promise.resolve();
      expect(transcript.sendMessage).toHaveBeenCalledExactlyOnceWith(
        "chat-1",
        "<context>seed</context>\nSummarize the deploy thread",
        expect.any(String),
      );
    });

    it("offers the message the failure refused when the failure was written ahead of it", () => {
      transcript.events = [authErrorEvent(), PROMPT];
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      expect(findButton(children, "Send your message again")).not.toBeNull();
    });

    it("says the chat app is sending the message again, and offers no send of its own, while it does", () => {
      switching.chat = chatSnapshotFixture("chat-1", {
        active_agent: { harness: "codex", account_id: OPENAI_ID, is_resending_after_sign_in: true },
      });
      transcript.events = [PROMPT, authErrorEvent()];
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      expect(allText(children)).toContain("Sending your message again");
      expect(findButton(children, "Send your message again")).toBeNull();
    });

    it("offers nothing to send for a prompt that carried no words of the user's", () => {
      transcript.events = [
        { ...PROMPT, display: "prompt_with_context", content: "<context>seed</context>", display_body: "" },
        authErrorEvent(),
      ];
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      expect(allText(children)).toContain("Signed in again.");
      expect(findButton(children, "Send your message again")).toBeNull();
    });

    it("drops the sending bubble of a resend the chat app took back", async () => {
      transcript.events = [PROMPT, authErrorEvent()];
      transcript.sendMessage.mockResolvedValueOnce("withdrawn");
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      const bubblesBefore = getOutgoingMessages("chat-1").length;
      findButton(children, "Send your message again")!.attrs.onclick();
      expect(getOutgoingMessages("chat-1")).toHaveLength(bubblesBefore + 1);
      await vi.waitFor(() => expect(getOutgoingMessages("chat-1")).toHaveLength(bubblesBefore));
    });

    it("sends none of the remaining messages once Stop took one back", async () => {
      const second = { ...PROMPT, event_id: "prompt-2", content: "And the release notes" };
      transcript.events = [PROMPT, second, authErrorEvent()];
      transcript.sendMessage.mockResolvedValueOnce("withdrawn");
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      findButton(children, "Send your message again")!.attrs.onclick();
      await vi.waitFor(() =>
        expect(allText(renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1"))).not.toContain(
          "Send your message again",
        ),
      );
      expect(transcript.sendMessage).toHaveBeenCalledExactlyOnceWith(
        "chat-1",
        "Summarize the deploy thread",
        expect.any(String),
      );
    });

    it("says the resend didn't go and offers it again when the send fails", async () => {
      transcript.events = [PROMPT, authErrorEvent()];
      transcript.sendMessage.mockRejectedValueOnce(new Error("offline"));
      vi.spyOn(console, "error").mockImplementationOnce(() => {});
      const bubblesBefore = getOutgoingMessages("chat-1").length;

      findButton(
        renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1"),
        "Send your message again",
      )!.attrs.onclick();
      await vi.waitFor(() => expect(getOutgoingMessages("chat-1")).toHaveLength(bubblesBefore));

      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
      expect(allText(children)).toContain("That didn't send.");
      expect(findButton(children, "Try again")).not.toBeNull();
    });

    it("takes a resend the chat app had to send twice as sent", async () => {
      transcript.events = [PROMPT, authErrorEvent()];
      transcript.sendMessage.mockResolvedValueOnce("resent");
      transcript.sendMessage.mockClear();

      findButton(
        renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1"),
        "Send your message again",
      )!.attrs.onclick();
      await vi.waitFor(() => expect(transcript.sendMessage).toHaveBeenCalledTimes(1));

      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
      expect(allText(children)).not.toContain("That didn't send.");
      expect(allText(children)).not.toContain("Couldn't confirm your message arrived");
    });

    it("asks the user to check the agent before sending a resend mngr could not confirm again", async () => {
      transcript.events = [PROMPT, authErrorEvent()];
      transcript.sendMessage.mockRejectedValueOnce(
        Object.assign(new Error("{}"), {
          code: 500,
          response: { detail: "Timeout waiting for message submission evidence", kind: "submission_unconfirmed" },
        }),
      );
      vi.spyOn(console, "error").mockImplementationOnce(() => {});
      const bubblesBefore = getOutgoingMessages("chat-1").length;

      findButton(
        renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1"),
        "Send your message again",
      )!.attrs.onclick();
      await vi.waitFor(() => expect(getOutgoingMessages("chat-1")).toHaveLength(bubblesBefore));

      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
      expect(allText(children)).toContain("Couldn't confirm your message arrived");
      expect(allText(children)).not.toContain("That didn't send.");
      expect(findButton(children, "Try again")).toBeNull();
      expect(findButton(children, "Send again")).not.toBeNull();
    });

    it("reads a resend that got no answer as unconfirmed, and sends it again under the same id", async () => {
      transcript.events = [PROMPT, authErrorEvent()];
      transcript.sendMessage.mockRejectedValueOnce({ code: 0, response: null });
      vi.spyOn(console, "error").mockImplementationOnce(() => {});
      const bubblesBefore = getOutgoingMessages("chat-1").length;

      findButton(
        renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1"),
        "Send your message again",
      )!.attrs.onclick();
      await vi.waitFor(() => expect(getOutgoingMessages("chat-1")).toHaveLength(bubblesBefore));

      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");
      expect(allText(children)).toContain("Couldn't confirm your message arrived");
      expect(findButton(children, "Try again")).toBeNull();
      findButton(children, "Send again")!.attrs.onclick();
      await vi.waitFor(() => expect(transcript.sendMessage).toHaveBeenCalledTimes(2));
      const [first, second] = transcript.sendMessage.mock.calls as unknown as [string, string, string][];
      expect(second[2]).toBe(first[2]);
    });

    it("offers nothing to send once the user has written since", () => {
      transcript.events = [
        PROMPT,
        authErrorEvent(),
        { ...PROMPT, event_id: "prompt-2", timestamp: "2026-08-06T00:01:00.000Z", content: "Never mind" },
      ];
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      expect(allText(children)).toContain("Signed in again.");
      expect(findButton(children, "Send your message again")).toBeNull();
    });

    it("still asks for a sign-in when the account last signed in before the turn failed", () => {
      switching.signedInAtById = new Map([[OPENAI_ID, "2026-08-05T00:00:00.000Z"]]);
      transcript.events = [PROMPT, authErrorEvent()];
      const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

      expect(findButton(children, "Sign in again")).not.toBeNull();
      expect(allText(children)).not.toContain("Signed in again.");
    });

    it("leaves a failure of an agent the chat switched away from as it was, offering no send", () => {
      const predecessorFailure = { ...authErrorEvent(), agent_id: "agent-before-the-switch" };
      transcript.events = [{ ...PROMPT, agent_id: "agent-before-the-switch" }, predecessorFailure];
      const children = renderAssistantMessageChildren(predecessorFailure, new Map(), "chat-1");

      expect(allText(children)).not.toContain("Signed in again.");
      expect(findButton(children, "Send your message again")).toBeNull();
      expect(findButton(children, "Sign in again")).not.toBeNull();
    });
  });

  it("is not offered until the chat itself is known", () => {
    switching.chat = undefined;
    const children = renderAssistantMessageChildren(authErrorEvent(), new Map(), "chat-1");

    expect(findButton(children, "Switch provider")).toBeNull();
    expect(findButton(children, "Sign in again")).not.toBeNull();
  });
});

describe("the ways out under a failed turn", () => {
  const OPENAI_ID = "acct-openai";
  const ANTHROPIC_ID = "acct-anthropic";
  const TOO_LONG =
    'API Error: 400 {"type":"error","error":{"message":"prompt is too long: 214332 tokens > 200000 maximum"}}';

  interface FailureNotice {
    tone?: "neutral";
    describe: (error: unknown) => { body: readonly (string | null)[]; details: string | null; isHelpOwed: boolean };
    error: unknown;
    retry?: () => Promise<void>;
  }

  /** A refusal as mithril rejects with it: the parsed body, its status as ``code``, and the raw body as the message. */
  function refusal(status: number, body: Record<string, unknown>): Error {
    return Object.assign(new Error(JSON.stringify(body)), { code: status, response: body });
  }

  function findRemedy(node: unknown, label: string): { attrs: { onclick: () => void; disabled?: boolean } } | null {
    const found = findVnode(node, (v) => v.tag === Button && allText(v).trim() === label);
    return found === null ? null : (found as { attrs: { onclick: () => void; disabled?: boolean } });
  }

  function render(event: AssistantMessageEvent): unknown {
    return renderAssistantMessageChildren(event, new Map(), "chat-1");
  }

  function raisedNotice(): FailureNotice {
    expect(switching.raiseFailureNotice).toHaveBeenCalledOnce();
    const [chatId, notice] = switching.raiseFailureNotice.mock.calls[0] as [string, FailureNotice];
    expect(chatId).toBe("chat-1");
    return notice;
  }

  async function flushAsync(): Promise<void> {
    for (let i = 0; i < 10; i++) await Promise.resolve();
  }

  beforeEach(() => {
    closeProviderChooser();
    switching.beginSwitchToAccountId.mockClear();
    switching.raiseFailureNotice.mockClear();
    vi.mocked(startChatOnAccount).mockReset();
    vi.mocked(startChatOnAccount).mockResolvedValue(undefined);
    transcript.sendMessage.mockReset();
    transcript.sendMessage.mockResolvedValue("ok");
    switching.chat = chatSnapshotFixture("chat-1", { active_agent: { harness: "codex", account_id: OPENAI_ID } });
    switching.signedInAccountIds = new Set([OPENAI_ID, ANTHROPIC_ID]);
    switching.areAccountsLoaded = true;
    switching.selectedAccount = null;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  describe("Switch provider", () => {
    it.each([
      [
        "a rate limit told as a status line",
        apiErrorEvent("API Error: 429 rate_limit_error", "rate_limit", false, RAW_TEXT),
      ],
      [
        "a usage limit in the provider's own words",
        apiErrorEvent("You've hit your session limit \u00b7 resets 3pm", "rate_limit", false),
      ],
      ["a provider whose servers failed", apiErrorEvent("API Error: 529 Overloaded", "overloaded", true, RAW_TEXT)],
    ])("moves the chat off the failing account for %s", (_case, event) => {
      findRemedy(render(event), "Switch provider")!.attrs.onclick();

      expect(isPickingAccount()).toBe(true);
      expect(getUnpickableAccount()).toEqual({ accountId: OPENAI_ID, reason: "failing" });

      pickAccount(ANTHROPIC_ID);

      expect(switching.beginSwitchToAccountId).toHaveBeenCalledExactlyOnceWith("chat-1", ANTHROPIC_ID);
      expect(startChatOnAccount).not.toHaveBeenCalled();
    });

    it.each([
      [
        "a request the provider refused",
        apiErrorEvent("API Error: 400 max_tokens: too large", "invalid_request", false, RAW_TEXT),
      ],
      [
        "a failure nothing named",
        apiErrorEvent("API Error: Your computer went to sleep.", null, false, RAW_TEXT, true),
      ],
      ["a conversation too long for the model", apiErrorEvent(TOO_LONG, "context_too_long", false, RAW_TEXT)],
      ["an ordinary reply", apiErrorEvent("Here's the fix.", null, false)],
    ])("is not offered for %s, which another provider does not cure", (_case, event) => {
      expect(findRemedy(render(event), "Switch provider")).toBeNull();
    });

    it("makes a failed turn's first way out primary and the rest secondary", () => {
      const tooLong = render(apiErrorEvent(TOO_LONG, "context_too_long", false, RAW_TEXT));
      const variantOf = (node: unknown, label: string): unknown =>
        (findRemedy(node, label) as { attrs: { variant?: unknown } } | null)?.attrs.variant;

      expect(variantOf(tooLong, "Start a new chat")).toBe("primary");
      expect(variantOf(tooLong, "Compact")).toBe("secondary");
      expect(
        variantOf(
          render(apiErrorEvent("API Error: 429 rate limited", "rate_limit", false, RAW_TEXT)),
          "Switch provider",
        ),
      ).toBe("primary");
    });

    it("leaves a sign-in failure to its own buttons, which already offer the switch", () => {
      const children = render({
        ...apiErrorEvent("API Error: 429 You're out of extra usage", "rate_limit", false, RAW_TEXT),
        is_auth_error: true,
      });

      // One Switch provider, the sign-in note's own, beside its Sign in again.
      expect(findRemedy(children, "Switch provider")?.attrs).toMatchObject({ extra: "message-api-error-action" });
      expect(findRemedy(children, "Sign in again")).not.toBeNull();
    });

    it("waits for the chat, which the switch moves", () => {
      switching.chat = undefined;

      expect(
        findRemedy(
          render(apiErrorEvent("API Error: 529 Overloaded", "overloaded", true, RAW_TEXT)),
          "Switch provider",
        ),
      ).toBeNull();
    });
  });

  describe("a conversation too long for the model", () => {
    const tooLong = (): AssistantMessageEvent => apiErrorEvent(TOO_LONG, "context_too_long", false, RAW_TEXT);

    it("offers a new chat and a compaction, and neither for any other failure", () => {
      const children = render(tooLong());
      expect(findRemedy(children, "Start a new chat")).not.toBeNull();
      expect(findRemedy(children, "Compact")).not.toBeNull();

      const rateLimited = render(apiErrorEvent("API Error: 429 rate_limit_error", "rate_limit", false, RAW_TEXT));
      expect(findRemedy(rateLimited, "Start a new chat")).toBeNull();
      expect(findRemedy(rateLimited, "Compact")).toBeNull();
    });

    it("starts a new chat on the account a new chat would start on", async () => {
      switching.selectedAccount = { id: ANTHROPIC_ID };

      findRemedy(render(tooLong()), "Start a new chat")!.attrs.onclick();
      await flushAsync();

      expect(startChatOnAccount).toHaveBeenCalledExactlyOnceWith(ANTHROPIC_ID);
      expect(transcript.sendMessage).not.toHaveBeenCalled();
    });

    it("starts one new chat however often Start a new chat is pressed while it is on its way", async () => {
      switching.selectedAccount = { id: ANTHROPIC_ID };
      let finishCreate: () => void = () => undefined;
      vi.mocked(startChatOnAccount).mockImplementationOnce(
        () => new Promise<void>((resolve) => (finishCreate = resolve)),
      );

      findRemedy(render(tooLong()), "Start a new chat")!.attrs.onclick();
      findRemedy(render(tooLong()), "Start a new chat")!.attrs.onclick();

      expect(startChatOnAccount).toHaveBeenCalledOnce();
      finishCreate();
      await flushAsync();

      findRemedy(render(tooLong()), "Start a new chat")!.attrs.onclick();
      await flushAsync();
      expect(startChatOnAccount).toHaveBeenCalledTimes(2);
    });

    it("sends /compact to the chat, once, however often Compact is pressed while it is on its way", async () => {
      let accept: (status: string) => void = () => undefined;
      transcript.sendMessage.mockImplementationOnce(() => new Promise<string>((resolve) => (accept = resolve)));

      findRemedy(render(tooLong()), "Compact")!.attrs.onclick();
      const sending = findRemedy(render(tooLong()), "Sending /compact\u2026");
      expect(sending?.attrs.disabled).toBe(true);
      sending!.attrs.onclick();

      expect(transcript.sendMessage).toHaveBeenCalledExactlyOnceWith("chat-1", "/compact", expect.any(String));
      accept("ok");
      await flushAsync();

      expect(findRemedy(render(tooLong()), "Compact")?.attrs.disabled).toBe(false);
      expect(switching.raiseFailureNotice).not.toHaveBeenCalled();
    });

    it("says why a /compact the chat app declined was not sent, and keeps both ways out on screen", async () => {
      const declined = refusal(409, {
        detail: "Nothing to compact yet.",
        user_facing_message: "Nothing to compact yet.",
        kind: "nothing_to_compact",
      });
      transcript.sendMessage.mockRejectedValueOnce(declined);

      findRemedy(render(tooLong()), "Compact")!.attrs.onclick();
      await flushAsync();

      const notice = raisedNotice();
      expect(notice.tone).toBe("neutral");
      expect(notice.describe(notice.error).body).toEqual(["/compact wasn't sent.", "Nothing to compact yet."]);
      expect(notice.retry).toBeUndefined();
      const after = render(tooLong());
      expect(findRemedy(after, "Start a new chat")).not.toBeNull();
      expect(findRemedy(after, "Compact")?.attrs.disabled).toBe(false);
    });

    it("tells a /compact that failed, with a way to send it again", async () => {
      transcript.sendMessage.mockRejectedValueOnce(refusal(500, { detail: "mngr message exited 1" }));

      findRemedy(render(tooLong()), "Compact")!.attrs.onclick();
      await flushAsync();

      const notice = raisedNotice();
      expect(notice.describe(notice.error)).toMatchObject({
        body: ["This conversation couldn't be compacted. Try again."],
        isHelpOwed: true,
      });
      expect(notice.describe(notice.error).details).toContain("mngr message exited 1");
      expect(findRemedy(render(tooLong()), "Start a new chat")).not.toBeNull();

      await notice.retry!();
      expect(transcript.sendMessage).toHaveBeenCalledTimes(2);
      expect(transcript.sendMessage).toHaveBeenLastCalledWith("chat-1", "/compact", expect.any(String));
    });

    it("offers no second send of a /compact nothing answered, which may be compacting already", async () => {
      transcript.sendMessage.mockRejectedValueOnce(Object.assign(new Error("null"), { code: 0, response: null }));

      findRemedy(render(tooLong()), "Compact")!.attrs.onclick();
      await flushAsync();

      const notice = raisedNotice();
      expect(notice.describe(notice.error).body).toEqual([
        "The workspace didn't answer. /compact may not have been sent.",
      ]);
      expect(notice.retry).toBeUndefined();
    });
  });

  it("offers none of them in a side conversation's view, where they would act on the chat it came from", () => {
    vi.stubGlobal("document", {
      querySelector: (selector: string) =>
        selector.includes("system-interface-chat-session-id") ? { getAttribute: () => "session-1" } : null,
    });

    const tooLong = render(apiErrorEvent(TOO_LONG, "context_too_long", false, RAW_TEXT));
    const overloaded = render(apiErrorEvent("API Error: 529 Overloaded", "overloaded", true, RAW_TEXT));

    expect(findRemedy(tooLong, "Start a new chat")).toBeNull();
    expect(findRemedy(tooLong, "Compact")).toBeNull();
    expect(findRemedy(overloaded, "Switch provider")).toBeNull();
  });
});

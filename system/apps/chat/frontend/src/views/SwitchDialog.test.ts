// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

// The dialog reads the chat, its transcript, and the accounts through their models, and acts
// through the switch route, the shell, and the composer; every one is served from here so a test
// reads what the dialog did off plain lists.
const state = vi.hoisted(() => {
  globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
    setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;
  return {
    chat: null as unknown,
    events: [] as unknown[],
    accounts: [] as { id: string; harness: string; lane: string; label: string }[],
    options: [] as unknown[],
    optionsError: null as string | Error | null,
    switches: [] as unknown[][],
    // Every ordinary send, as the arguments it was made with, and the error the next one is refused with.
    sends: [] as unknown[][],
    sendRefusal: null as Error | null,
    started: [] as unknown[][],
    notices: [] as unknown[],
    draft: "",
    draftAttachments: [] as unknown[],
    isStartAccepted: true,
    isTranscriptLoaded: true,
    // What a load in flight lands, when the transcript has not loaded: its events, or null for a
    // load that fails (or none at all).
    loadLands: null as unknown[] | null,
    restored: [] as unknown[],
    // Every block handed back to the composer.
    prepended: [] as string[],
    // Every launch of a chat awaiting its first send, and why the next one is refused (null for none).
    launches: [] as unknown[][],
    launchRefusal: null as string | null,
  };
});
vi.mock("../models/Chats", () => ({
  getChatById: () => state.chat ?? undefined,
  addChatsUpdatedListener: () => undefined,
  addActiveAgentChangedListener: () => undefined,
  ChatNotStartedError: class extends Error {},
  launchChat: (...args: unknown[]) => {
    state.launches.push(args);
    return state.launchRefusal === null ? Promise.resolve({}) : Promise.reject(new Error(state.launchRefusal));
  },
}));
vi.mock("../models/HarnessCatalog", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/HarnessCatalog")>()),
  getHarnessCatalog: (await import("../models/harnessCatalogFixture")).harnessCatalogFixture,
}));
vi.mock("../models/Providers", () => ({
  accountForAgent: (id?: string) => state.accounts.find((account) => account.id === id) ?? null,
  isAccountSignedOut: (id?: string | null) => !!id && !state.accounts.some((account) => account.id === id),
}));
vi.mock("../models/Response", () => ({
  getEventsForChat: () => state.events,
  isTranscriptLoaded: () => state.isTranscriptLoaded,
  whenTranscriptLoadSettles: () => {
    if (state.loadLands !== null) {
      state.events = state.loadLands;
      state.isTranscriptLoaded = true;
    }
    return Promise.resolve(state.isTranscriptLoaded);
  },
  mintMessageId: () => "m-1",
  sendMessage: (...args: unknown[]) => {
    state.sends.push(args);
    const refusal = state.sendRefusal;
    state.sendRefusal = null;
    return refusal === null ? Promise.resolve("held") : Promise.reject(refusal);
  },
  USAGE_LIMIT_KIND: "usage_limit",
}));
vi.mock("../models/Handoffs", () => ({
  switchChat: vi.fn((...args: unknown[]) => {
    state.switches.push(args);
    return Promise.resolve({ kind: "handoff", phase: "summarizing", returned_block: "" });
  }),
}));
vi.mock("../shell", () => ({
  startChatOnAccount: (...args: unknown[]) => {
    state.started.push(args);
    return state.isStartAccepted ? Promise.resolve() : Promise.reject(new Error("Chat creation refused"));
  },
}));
vi.mock("./MessageInput", () => ({
  // The real one expands the text with the composer's attachment references and hands them back
  // together; the dialog must move both, not just the text.
  takeComposerDraft: () => {
    const taken = {
      text: state.draft,
      finalText: state.draftAttachments.length === 0 ? state.draft : `${state.draft} + attachments`,
      attachments: state.draftAttachments,
    };
    state.draft = "";
    state.draftAttachments = [];
    return Promise.resolve(taken);
  },
  restoreComposerDraft: (_chatId: string, taken: unknown) => state.restored.push(taken),
  raiseFailureNotice: (_chatId: string, notice: unknown) => state.notices.push(notice),
  prependToComposer: (_chatId: string, block: string) => {
    state.prepended.push(block);
    if (block) state.draft = state.draft === "" ? block : `${block}\n\n${state.draft}`;
  },
}));
vi.mock("../chatToasts", () => ({
  toastNewChatFailure: (error: unknown) => state.notices.push({ newChatFailure: error }),
}));
vi.mock("../models/AccountModelOptions", () => ({
  fetchAccountModelOptions: () =>
    state.optionsError === null
      ? Promise.resolve(state.options)
      : Promise.reject(typeof state.optionsError === "string" ? new Error(state.optionsError) : state.optionsError),
}));

import m from "mithril";
import { DROPDOWN_OPTION_ATTR, DROPDOWN_PART_ATTR } from "@imbue/workspace-ui/src/components/dropdown";
import type { ChatSnapshot } from "../models/Chats";
import type { RetryMeans } from "@imbue/workspace-ui/src/models/failure";
import type { FailureLines } from "./failure-lines";
import { chatSnapshotFixture } from "../models/chatSnapshotFixture";
import { getPendingAccountId, getPendingPick, setPendingAccount } from "../models/PendingLane";
import type { ProviderAccount } from "../models/Providers";
import type { AssistantMessageEvent, UserMessageEvent } from "../models/Response";
import { isUsageLimitFailure, resendStateOf, resetResendStatesForTesting } from "./auth-recovery";
import {
  SwitchDialog,
  beginSwitchTo,
  beginSwitchToAccountId,
  closeSwitchDialog,
  launchAwaitingChatAsRoom,
  openSwitchDialog,
  takeBackSwitch,
} from "./SwitchDialog";

const OWN = { id: "acct-anthropic", harness: "claude", lane: "anthropic", label: "Anthropic (Claude Code)" };
const CODEX = { id: "acct-openai", harness: "codex", lane: "openai", label: "OpenAI (Codex)" };
const OTHER_CLAUDE = {
  id: "acct-anthropic-2",
  harness: "claude",
  lane: "anthropic",
  label: "Anthropic 2 (Claude Code)",
};
const GOOGLE = { id: "acct-google", harness: "antigravity", lane: "google", label: "Gemini (Antigravity CLI)" };
const OTHER_GOOGLE = { ...GOOGLE, id: "acct-google-2", label: "Gemini 2 (Antigravity CLI)" };
const ASTRA = {
  id: "gpt-6-astra",
  label: "GPT-6 Astra",
  efforts: [
    { level: "low", in_picker: true },
    { level: "high", in_picker: true },
  ],
  supports_fast: true,
  in_picker: true,
  harness_reported_model_id: null,
  default_effort: null,
};
const WELCOME = { type: "user_message", event_id: "u-w", content: "/welcome", display: "hidden", timestamp: "t1" };
const TYPED = { type: "user_message", event_id: "u-1", content: "hello", timestamp: "t2" };
const LIMITED = {
  type: "assistant_message",
  event_id: "err-1",
  timestamp: "t3",
  is_api_error: true,
  api_error_kind: "usage_limit",
} as unknown as AssistantMessageEvent;
const FROM_LIMITED_CARD = { event: LIMITED, isFailure: isUsageLimitFailure };
// A second message the limit refused after the first, and the failure that refused it.
const SECOND_TYPED = { type: "user_message", event_id: "u-2", content: "and this", timestamp: "t4" };
const LIMITED_AGAIN: AssistantMessageEvent = { ...LIMITED, event_id: "err-2", timestamp: "t5" };
const FROM_LIMITED_AGAIN_CARD = { event: LIMITED_AGAIN, isFailure: isUsageLimitFailure };

const ROOT = () => document.getElementById("root") as HTMLElement;

function render(): void {
  m.render(ROOT(), m(SwitchDialog as never, { chatId: "agent-1" }));
}

/** The chat on OWN with a turn in progress. */
function workingChat(): ChatSnapshot {
  return chatSnapshotFixture("agent-1", {
    status: "working",
    active_agent: { harness: "claude", account_id: OWN.id },
  });
}

async function flush(): Promise<void> {
  for (let i = 0; i < 10; i++) await Promise.resolve();
}

function click(element: Element | null): void {
  if (element === null) throw new Error("nothing to click");
  element.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  render();
}

function pickerTrigger(pickerClass: string): HTMLElement {
  const trigger = ROOT().querySelector<HTMLElement>(`.${pickerClass}[${DROPDOWN_PART_ATTR}="trigger"]`);
  if (trigger === null) throw new Error(`no ${pickerClass} picker`);
  return trigger;
}

/** What one of the dialog's pickers shows as picked. */
function pickedLabel(pickerClass: string): string | undefined {
  return ROOT().querySelector(`.${pickerClass}[${DROPDOWN_PART_ATTR}="trigger"]`)?.textContent ?? undefined;
}

/** The labels one of the dialog's pickers offers, read from its open list. */
function offeredLabels(pickerClass: string): (string | null)[] {
  click(pickerTrigger(pickerClass));
  const labels = [...document.querySelectorAll(`[${DROPDOWN_OPTION_ATTR}]`)].map((option) => option.textContent);
  click(pickerTrigger(pickerClass));
  return labels;
}

/** Choose an option of one of the dialog's pickers, as a user would. */
function choose(pickerClass: string, value: string): void {
  click(pickerTrigger(pickerClass));
  click(document.querySelector(`[${DROPDOWN_OPTION_ATTR}="${value}"]`));
}

/** Leave the transcript unloaded, with a load in flight that lands ``events``. */
function loadInFlightLanding(events: unknown[]): void {
  state.isTranscriptLoaded = false;
  state.events = [];
  state.loadLands = events;
}

/** A refusal the chat app answers with a server error. */
function serverError(): Error {
  return Object.assign(new Error("{}"), { code: 500, response: {} });
}

/** Have the next switch request fail with ``error``; it is not recorded among the switches. */
async function refuseNextSwitch(error: Error): Promise<void> {
  const { switchChat } = await import("../models/Handoffs");
  vi.mocked(switchChat).mockRejectedValueOnce(error);
}

function pressButton(label: string): void {
  const button = [...document.querySelectorAll("button")].find((b) => b.textContent?.trim() === label);
  if (button === undefined) throw new Error(`no button labelled ${label}`);
  button.click();
}

describe("the switch dialog", () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="root"></div>';
    state.chat = chatSnapshotFixture("agent-1", { active_agent: { harness: "claude", account_id: OWN.id } });
    state.events = [WELCOME, { type: "assistant_message", event_id: "a-1", timestamp: "t1" }, TYPED];
    state.accounts = [OWN, CODEX, OTHER_CLAUDE];
    state.options = [ASTRA];
    state.optionsError = null;
    state.switches.length = 0;
    state.sends.length = 0;
    state.sendRefusal = null;
    state.started.length = 0;
    state.notices.length = 0;
    state.restored.length = 0;
    state.prepended.length = 0;
    state.draft = "";
    state.draftAttachments = [];
    state.isStartAccepted = true;
    state.isTranscriptLoaded = true;
    state.loadLands = null;
    state.launches.length = 0;
    state.launchRefusal = null;
    resetResendStatesForTesting();
    setPendingAccount("agent-1", null);
    // The dialog is module state: a test that leaves it up would render into the next one's root.
    closeSwitchDialog();
  });

  it("launches a chat awaiting its first send as a room, on no account and with nothing said", async () => {
    await launchAwaitingChatAsRoom("agent-first");
    expect(state.launches).toEqual([["agent-first", "", "", "room"]]);
    expect(state.notices).toEqual([]);
  });

  it("raises the composer's failure notice when the room's launch is refused", async () => {
    state.launchRefusal = "no room for you";
    await launchAwaitingChatAsRoom("agent-first");
    const [notice] = state.notices as { describe: (e: unknown, retry: RetryMeans) => FailureLines; error: unknown }[];
    expect(notice.describe(notice.error, "redo").body).toEqual(["The room couldn't be made. Try again."]);
  });

  it("switches a chat with no user turn at once, with no dialog and nothing to say", async () => {
    state.events = [WELCOME, { type: "assistant_message", event_id: "a-1", timestamp: "t1" }];
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    await flush();
    expect(state.switches).toEqual([["agent-1", "acct-openai", "", "m-1"]]);
    render();
    expect(ROOT().textContent).toBe("");
    expect(getPendingAccountId("agent-1")).toBeNull();
  });

  it("waits out a load in flight on a new chat, and switches it at once when it has no user turn", async () => {
    // A new chat's page asks for its transcript again once the chat app lists it; a press right
    // after lands before that load does. Nothing may be armed: there is nothing to hand over.
    loadInFlightLanding([WELCOME]);
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    await flush();
    expect(state.switches).toEqual([["agent-1", "acct-openai", "", "m-1"]]);
    render();
    expect(ROOT().textContent).toBe("");
    expect(getPendingAccountId("agent-1")).toBeNull();
  });

  it("decides only the latest of the presses made while a load is in flight", async () => {
    loadInFlightLanding([WELCOME]);
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    beginSwitchTo("agent-1", OTHER_CLAUDE as ProviderAccount);
    await flush();
    expect(state.switches).toEqual([["agent-1", "acct-anthropic-2", "", "m-1"]]);
    expect(state.notices).toEqual([]);
  });

  it("drops a press made while a load is in flight once the choice is taken back", async () => {
    loadInFlightLanding([WELCOME]);
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    takeBackSwitch("agent-1");
    await flush();
    expect(state.switches).toEqual([]);
    render();
    expect(ROOT().textContent).toBe("");
    expect(getPendingAccountId("agent-1")).toBeNull();
  });

  it("waits out a load in flight, and asks when the chat turns out to have a user turn", async () => {
    loadInFlightLanding([WELCOME, TYPED]);
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    await flush();
    expect(state.switches).toEqual([]);
    render();
    expect(ROOT().textContent).toContain("Switch to Codex?");
  });

  it("asks rather than switching at once when the transcript does not load", async () => {
    // The window is empty because nothing landed, not because the chat is new: acting on it would
    // switch a chat of any length with no dialog, no summary and no message.
    state.isTranscriptLoaded = false;
    state.events = [];
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    await flush();
    expect(state.switches).toEqual([]);
    render();
    expect(ROOT().textContent).toContain("Switch to Codex?");
  });

  it("does nothing for the account the chat already runs on, fresh or not", async () => {
    // A sign-in again from the chooser hands back the chat's own account.
    state.events = [WELCOME];
    beginSwitchTo("agent-1", OWN as ProviderAccount);
    state.events = [WELCOME, TYPED];
    beginSwitchTo("agent-1", OWN as ProviderAccount);
    await flush();
    render();
    expect(ROOT().textContent).toBe("");
    expect(state.switches).toEqual([]);
    expect(getPendingAccountId("agent-1")).toBeNull();
  });

  it("begins the switch for an account id the page knows, and nothing for one it does not", () => {
    // The provider chooser hands back an id, not an account.
    beginSwitchToAccountId("agent-1", "acct-gone");
    render();
    expect(ROOT().textContent).toBe("");
    expect(getPendingAccountId("agent-1")).toBeNull();

    beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id);
    expect(getPendingAccountId("agent-1")).toBe(OTHER_CLAUDE.id);
  });

  it("reports a refused immediate switch through the composer's notice", async () => {
    state.events = [WELCOME];
    const { switchChat } = await import("../models/Handoffs");
    const sentence = "That account is signed out. Sign in to it again, or pick another one.";
    vi.mocked(switchChat).mockRejectedValueOnce(
      Object.assign(new Error("{}"), {
        code: 400,
        response: { detail: "no such account: acct-openai", user_facing_message: sentence },
      }),
    );
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    await flush();
    const [notice] = state.notices as { describe: (e: unknown, retry: RetryMeans) => FailureLines; error: unknown }[];
    expect(notice.describe(notice.error, "button").body).toEqual([
      "This chat couldn't be moved to OpenAI (Codex). It's still running where it was.",
      sentence,
    ]);
  });

  it("asks a chat with context, and arms the switch with the model picked", async () => {
    state.chat = workingChat();
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    expect(state.switches).toEqual([]);
    render();
    expect(ROOT().textContent).toContain("Switch to Codex?");
    expect(ROOT().textContent).toContain(
      "Claude Code wraps up what it is doing and hands the conversation to OpenAI (Codex)",
    );
    expect(ROOT().textContent).toContain("Loading models…");
    await flush();
    render();
    expect(offeredLabels("switch-dialog-model")).toEqual(["Default model", "GPT-6 Astra"]);
    choose("switch-dialog-model", "gpt-6-astra");
    choose("switch-dialog-effort", "high");
    // The primary action arms the switch; nothing is sent until the next message.
    const primary = [...document.querySelectorAll("button")].find((b) => b.textContent?.trim() === "Switch this chat");
    expect(primary?.className).toContain("btn--primary");
    pressButton("Switch this chat");
    expect(getPendingAccountId("agent-1")).toBe("acct-openai");
    expect(getPendingPick("agent-1")).toEqual({
      identity: { model_id: "gpt-6-astra", effort: "high", fast: false },
      label: "GPT-6 Astra · High",
      option: ASTRA,
    });
    expect(state.switches).toEqual([]);
    render();
    expect(ROOT().textContent).toBe("");
  });

  it("starts a chosen model's effort at the model's default", async () => {
    const sol = {
      ...ASTRA,
      id: "gpt-6-sol",
      label: "GPT-6-Sol",
      efforts: [
        { level: "low", in_picker: true },
        { level: "medium", in_picker: true },
        { level: "high", in_picker: true },
      ],
      default_effort: "medium",
    };
    state.options = [sol];
    state.chat = workingChat();
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    await flush();
    render();
    choose("switch-dialog-model", "gpt-6-sol");
    expect(pickedLabel("switch-dialog-effort")).toBe("Medium");
  });

  it("does not say an idle agent wraps up what it is doing", async () => {
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    render();
    expect(ROOT().textContent).toContain(
      "Claude Code hands the conversation to OpenAI (Codex), starting with your next message.",
    );
    expect(ROOT().textContent).not.toContain("wraps up");
  });

  it("arms the switch at once, with no dialog, for a chat whose account was signed out", () => {
    // Signed out of the chat's own account (OWN is no longer listed), then into another from the chat.
    state.accounts = [CODEX, OTHER_CLAUDE];
    beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id);
    render();
    expect(ROOT().textContent).toBe("");
    expect(state.switches).toEqual([]);
    expect(getPendingAccountId("agent-1")).toBe(OTHER_CLAUDE.id);
    expect(getPendingPick("agent-1")).toBeNull();

    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    render();
    expect(ROOT().textContent).toBe("");
    expect(getPendingAccountId("agent-1")).toBe(CODEX.id);
  });

  it("says a signed-out chat's conversation moves, not that its agent wraps up, when the switch is changed", () => {
    state.accounts = [CODEX, OTHER_CLAUDE];
    state.chat = workingChat();
    // What the strip's "Change" opens for the switch the sign-in armed.
    openSwitchDialog("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    expect(ROOT().textContent).toContain(
      "This conversation moves to Anthropic 2 (Claude Code), starting with your next message.",
    );
    expect(ROOT().textContent).not.toContain("wraps up");
  });

  it("starts a new chat on the target with the draft and the pick, leaving this chat alone", async () => {
    state.draft = "moving house";
    // Attached in the old composer: what the new chat starts with is the expanded text, not the
    // bare draft, so the file is not left behind by the move.
    state.draftAttachments = [{ localId: "a1", fileName: "plan.pdf" }];
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    render();
    await flush();
    render();
    choose("switch-dialog-model", "gpt-6-astra");
    const secondary = [...document.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Start a new chat",
    );
    expect(secondary?.className).toContain("btn--secondary");
    pressButton("Start a new chat");
    await flush();
    expect(state.started).toEqual([
      ["acct-openai", "moving house + attachments", { model_id: "gpt-6-astra", effort: "low", fast: false }],
    ]);
    expect(getPendingAccountId("agent-1")).toBeNull();
    expect(state.switches).toEqual([]);
    render();
    expect(ROOT().textContent).toBe("");
  });

  it("hands the draft back, attachments and all, when the new chat could not be started", async () => {
    state.draft = "moving house";
    state.draftAttachments = [{ localId: "a1", fileName: "plan.pdf" }];
    state.isStartAccepted = false;
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    render();
    await flush();
    render();
    pressButton("Start a new chat");
    await flush();
    expect(state.restored).toEqual([
      {
        text: "moving house",
        finalText: "moving house + attachments",
        attachments: [{ localId: "a1", fileName: "plan.pdf" }],
      },
    ]);
    expect(state.notices).toEqual([{ newChatFailure: new Error("Chat creation refused") }]);
  });

  it("offers a new chat on the target, not another try, for a fresh chat that can't be moved there", async () => {
    state.events = [WELCOME];
    const { switchChat } = await import("../models/Handoffs");
    vi.mocked(switchChat).mockRejectedValueOnce(
      Object.assign(new Error("{}"), {
        code: 400,
        response: {
          detail: "Chat 'agent-1' cannot change to account acct-openai in place; it is on another harness or lane",
          user_facing_message: "This chat can't be moved to that account. Start a new chat on it instead.",
          kind: "cannot_move_to_account",
        },
      }),
    );
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    await flush();
    const [notice] = state.notices as { retry?: unknown; action?: { label: string } }[];
    expect(notice.retry).toBeUndefined();
    expect(notice.action?.label).toBe("Start a new chat");
  });

  it("says the models could not be loaded rather than that the harness has none", async () => {
    state.optionsError = "the daemon is not answering";
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    render();
    await flush();
    render();
    const text = ROOT().textContent ?? "";
    expect(text).toContain(
      "Couldn't load the list of models. Codex will start on its " +
        "default model, and you can change it once it's running.",
    );
    expect(ROOT().querySelector(".see-details-text")?.textContent).toContain("the daemon is not answering");
    // The switch itself needs no model, so the dialog stays usable.
    expect(text).toContain("Switch this chat");
  });

  it("says only that the workspace didn't answer when nothing answered the model list", async () => {
    state.optionsError = Object.assign(new Error("Backend timed out"), { code: 504, response: null });
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    render();
    await flush();
    render();
    expect(ROOT().querySelector(".switch-dialog-models-failed p")?.textContent).toBe(
      "The workspace didn't answer. Codex will start on its default model, and you can change " +
        "it once it's running.",
    );
  });

  it("arms a rebind at once, with no dialog and no pick, for an account on the chat's own harness and lane", () => {
    beginSwitchTo("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    expect(ROOT().textContent).toBe("");
    // Armed rather than run: the agent keeps its conversation, and the next send restarts it, so
    // a turn in progress is not cut short by the press.
    expect(state.switches).toEqual([]);
    expect(getPendingAccountId("agent-1")).toBe("acct-anthropic-2");
    expect(getPendingPick("agent-1")).toBeNull();
  });

  it("offers a rebind the model it keeps by default, arms another picked there, and shows that pick on reopening", async () => {
    // What the strip's "Change" opens for a rebind, which the provider menu armed without asking.
    openSwitchDialog("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    expect(ROOT().textContent).toContain("Switch to Anthropic 2 (Claude Code)?");
    expect(ROOT().textContent).toContain(
      "Claude Code restarts on Anthropic 2 (Claude Code) and keeps this conversation, starting with your next message.",
    );
    await flush();
    render();
    expect(offeredLabels("switch-dialog-model")).toEqual(["Keep the current model", "GPT-6 Astra"]);
    pressButton("Switch this chat");
    expect(getPendingAccountId("agent-1")).toBe("acct-anthropic-2");
    expect(getPendingPick("agent-1")).toBeNull();

    openSwitchDialog("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    await flush();
    render();
    choose("switch-dialog-model", "gpt-6-astra");
    choose("switch-dialog-effort", "high");
    pressButton("Switch this chat");
    expect(getPendingPick("agent-1")).toEqual({
      identity: { model_id: "gpt-6-astra", effort: "high", fast: false },
      label: "GPT-6 Astra · High",
      option: ASTRA,
    });

    // Reopened, the dialog starts from what is armed, so confirming it again does not drop the pick.
    openSwitchDialog("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    await flush();
    render();
    expect(pickedLabel("switch-dialog-model")).toBe("GPT-6 Astra");
    expect(pickedLabel("switch-dialog-effort")).toBe("High");
    pressButton("Switch this chat");
    expect(getPendingPick("agent-1")?.identity).toEqual({ model_id: "gpt-6-astra", effort: "high", fast: false });
    expect(state.switches).toEqual([]);
  });

  it("keeps a rebind's armed pick when its account is picked again from the chooser", async () => {
    openSwitchDialog("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    await flush();
    render();
    choose("switch-dialog-model", "gpt-6-astra");
    pressButton("Switch this chat");
    expect(getPendingPick("agent-1")?.identity.model_id).toBe("gpt-6-astra");

    // The auth-error card's chooser hands back the same account.
    beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id);
    expect(getPendingAccountId("agent-1")).toBe(OTHER_CLAUDE.id);
    expect(getPendingPick("agent-1")?.identity.model_id).toBe("gpt-6-astra");
  });

  it("starts a rebind's new chat on the model this chat runs on when nothing new is picked", async () => {
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: {
        harness: "claude",
        account_id: OWN.id,
        model_choice: {
          identity: { model_id: "claude-opus-5", effort: "high", fast: false },
          matched: { ...ASTRA, id: "opus[1m]", label: "Opus 5" },
        },
      },
    });
    state.draft = "a fresh start";
    openSwitchDialog("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    await flush();
    render();
    pressButton("Start a new chat");
    await flush();
    // The live identity carries the raw id claude reports; a new chat is started on the catalog id it matched.
    expect(state.started).toEqual([
      ["acct-anthropic-2", "a fresh start", { model_id: "opus[1m]", effort: "high", fast: false }],
    ]);
  });

  it("starts a rebind's new chat on the default effort this chat runs at when it never picked one", async () => {
    // codex records no effort until one is picked, and a pick for a model with efforts must name one.
    const otherCodex = { ...CODEX, id: "acct-openai-2", label: "OpenAI 2 (Codex)" };
    state.accounts = [CODEX, otherCodex];
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: {
        harness: "codex",
        account_id: CODEX.id,
        model_choice: {
          identity: { model_id: "gpt-6-astra", effort: null, fast: false },
          matched: { ...ASTRA, default_effort: "high" },
        },
      },
    });
    state.draft = "a fresh start";
    openSwitchDialog("agent-1", otherCodex as ProviderAccount);
    render();
    await flush();
    render();
    pressButton("Start a new chat");
    await flush();
    expect(state.started).toEqual([
      ["acct-openai-2", "a fresh start", { model_id: "gpt-6-astra", effort: "high", fast: false }],
    ]);
  });

  it("starts a rebind's new chat on the antigravity model the chat runs on", async () => {
    state.accounts = [GOOGLE, OTHER_GOOGLE];
    state.options = [];
    state.chat = chatSnapshotFixture("agent-1", {
      active_agent: {
        harness: "antigravity",
        account_id: GOOGLE.id,
        model_choice: {
          identity: { model_id: "Gemini 3.8 Flash", effort: "medium", fast: false },
          matched: {
            ...ASTRA,
            id: "gemini-3.8-flash",
            label: "Gemini 3.8 Flash",
            efforts: [
              { level: "low", in_picker: true },
              { level: "medium", in_picker: true },
              { level: "high", in_picker: true },
            ],
            supports_fast: false,
            default_effort: "high",
          },
        },
      },
    });
    state.draft = "a fresh start";
    openSwitchDialog("agent-1", OTHER_GOOGLE as ProviderAccount);
    render();
    await flush();
    render();
    expect(ROOT().textContent).toContain("Switch to Gemini 2 (Antigravity CLI)?");
    pressButton("Start a new chat");
    await flush();
    expect(state.started).toEqual([
      ["acct-google-2", "a fresh start", { model_id: "gemini-3.8-flash", effort: "medium", fast: false }],
    ]);
  });

  it("says a rebind keeps its model when the account has none to offer", async () => {
    state.options = [];
    openSwitchDialog("agent-1", OTHER_CLAUDE as ProviderAccount);
    render();
    await flush();
    render();
    expect(ROOT().querySelector(`[${DROPDOWN_PART_ATTR}]`)).toBeNull();
    expect(ROOT().textContent).toContain("Claude Code keeps its current model; you can change it once it is running.");
  });

  it("offers only the default when the target has no models to offer", async () => {
    state.options = [];
    beginSwitchTo("agent-1", CODEX as ProviderAccount);
    render();
    await flush();
    render();
    expect(ROOT().querySelector(`[${DROPDOWN_PART_ATTR}]`)).toBeNull();
    expect(ROOT().textContent).toContain("Codex starts on its default model");
    pressButton("Switch this chat");
    expect(getPendingPick("agent-1")).toBeNull();
  });

  describe("begun from a usage-limited turn's card", () => {
    beforeEach(() => {
      state.events = [WELCOME, { type: "assistant_message", event_id: "a-1", timestamp: "t1" }, TYPED, LIMITED];
    });

    it("rebinds at once with the refused message, rather than arming the switch for the next send", async () => {
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      expect(state.switches).toEqual([["agent-1", OTHER_CLAUDE.id, "hello", "m-1", null]]);
      expect(state.sends).toEqual([]);
      render();
      expect(ROOT().textContent).toBe("");
    });

    it("says the handoff sends the message again, and carries it out with the model picked", async () => {
      beginSwitchToAccountId("agent-1", CODEX.id, FROM_LIMITED_CARD);
      await flush();
      render();
      expect(ROOT().textContent).toContain(
        "Claude Code hands the conversation to OpenAI (Codex) and sends your message again.",
      );
      expect(state.switches).toEqual([]);
      choose("switch-dialog-model", "gpt-6-astra");
      choose("switch-dialog-effort", "high");
      pressButton("Switch this chat");
      await flush();
      expect(state.switches).toEqual([
        ["agent-1", CODEX.id, "hello", "m-1", { model_id: "gpt-6-astra", effort: "high", fast: false }],
      ]);
      render();
      expect(ROOT().textContent).toBe("");
    });

    it("says a handoff sends every refused message, and sends the first with the switch and the rest after it", async () => {
      state.events = [...state.events, SECOND_TYPED, LIMITED_AGAIN];
      beginSwitchToAccountId("agent-1", CODEX.id, FROM_LIMITED_AGAIN_CARD);
      await flush();
      render();
      expect(ROOT().textContent).toContain("hands the conversation to OpenAI (Codex) and sends your messages again.");
      pressButton("Switch this chat");
      await flush();
      expect(state.switches).toEqual([["agent-1", CODEX.id, "hello", "m-1", null]]);
      expect(state.sends.map((send) => send[1])).toEqual(["and this"]);
    });

    it("tells on the composer a later refused message that did not go after the switch, and sends it on Try again", async () => {
      state.events = [...state.events, SECOND_TYPED, LIMITED_AGAIN];
      state.sendRefusal = serverError();
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_AGAIN_CARD);
      await flush();
      expect(state.switches).toEqual([["agent-1", OTHER_CLAUDE.id, "hello", "m-1", null]]);
      const [notice] = state.notices as {
        describe: (error: unknown, retry: string) => FailureLines;
        error: unknown;
        retry?: () => Promise<void>;
      }[];
      expect(notice.describe(notice.error, "button").body.join(" ")).toContain(
        "This chat moved to Anthropic 2 (Claude Code), but your other message wasn't sent again",
      );
      await notice.retry?.();
      expect(state.sends.map((send) => send[1])).toEqual(["and this", "and this"]);
      expect(resendStateOf(LIMITED_AGAIN.event_id, null)).toBe("sent");
    });

    it("sends nothing from a later refused message's Try again once the user has moved on", async () => {
      state.events = [...state.events, SECOND_TYPED, LIMITED_AGAIN];
      state.sendRefusal = serverError();
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_AGAIN_CARD);
      await flush();
      const [notice] = state.notices as { retry?: () => Promise<void> }[];
      state.events = [
        ...state.events,
        { type: "user_message", event_id: "u-3", content: "hello", timestamp: "t6" },
        { type: "user_message", event_id: "u-4", content: "never mind", timestamp: "t7" },
      ];
      await notice.retry?.();
      expect(state.sends.map((send) => send[1])).toEqual(["and this"]);
    });

    it("sends a later refused message on Try again after the handoff's successor has answered the first", async () => {
      state.events = [...state.events, SECOND_TYPED, LIMITED_AGAIN];
      state.sendRefusal = serverError();
      beginSwitchToAccountId("agent-1", CODEX.id, FROM_LIMITED_AGAIN_CARD);
      await flush();
      render();
      pressButton("Switch this chat");
      await flush();
      const [notice] = state.notices as { retry?: () => Promise<void> }[];
      // The handoff folds the first message into the successor's opening, which the switch event carries.
      state.events = [
        ...state.events,
        { type: "agent_switch", event_id: "sw-1", timestamp: "t6", message_id: "m-1", message: "hello" },
        { type: "assistant_message", event_id: "a-2", timestamp: "t7" },
      ];
      await notice.retry?.();
      expect(state.sends.map((send) => send[1])).toEqual(["and this", "and this"]);
    });

    it("tells the failed turn its message is on its way, so the turn does not offer it a second time", async () => {
      const { switchChat } = await import("../models/Handoffs");
      let accept: (result: { kind: string; phase: string; returned_block: string }) => void = () => undefined;
      vi.mocked(switchChat).mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            accept = resolve as typeof accept;
          }),
      );
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      expect(resendStateOf(LIMITED.event_id, null)).toBe("sending");
      accept({ kind: "rebind", phase: "draining", returned_block: "" });
      await flush();
      expect(resendStateOf(LIMITED.event_id, null)).toBe("sent");
    });

    it("arms a second switch from the card while the first one's message has not landed, rather than sending it twice", async () => {
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      beginSwitchToAccountId("agent-1", CODEX.id, FROM_LIMITED_CARD);
      await flush();
      render();
      expect(ROOT().textContent).toContain("starting with your next message");
      pressButton("Switch this chat");
      await flush();
      expect(state.switches).toEqual([["agent-1", OTHER_CLAUDE.id, "hello", "m-1", null]]);
      expect(getPendingAccountId("agent-1")).toBe(CODEX.id);
    });

    it("arms the switch as before once the user has moved on from the failure", () => {
      state.events = [
        ...state.events,
        { type: "user_message", event_id: "u-2", content: "never mind", timestamp: "t4" },
      ];
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      expect(state.switches).toEqual([]);
      expect(getPendingAccountId("agent-1")).toBe(OTHER_CLAUDE.id);
    });

    it("tells a refused switch on the composer, and sends the same message on Try again", async () => {
      await refuseNextSwitch(serverError());
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      const [notice] = state.notices as { retry?: () => Promise<void> }[];
      expect(notice.retry).toBeDefined();
      expect(resendStateOf(LIMITED.event_id, null)).toBe("failed");
      // Still armed, so the composer's next send would carry the switch out too.
      expect(getPendingAccountId("agent-1")).toBe(OTHER_CLAUDE.id);
      // The refused call is not recorded: only Try again's is.
      await notice.retry?.();
      expect(state.switches).toEqual([["agent-1", OTHER_CLAUDE.id, "hello", "m-1", null]]);
    });

    it("does not send the message again from a refused switch's Try again once another switch sent it", async () => {
      await refuseNextSwitch(serverError());
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      const [stale] = state.notices as { retry?: () => Promise<void> }[];
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      expect(state.switches).toHaveLength(1);
      await stale.retry?.();
      expect(state.switches).toHaveLength(1);
    });

    it("starts the new chat a refused switch offers with the refused message, above the draft", async () => {
      await refuseNextSwitch(
        Object.assign(new Error("{}"), {
          code: 400,
          response: {
            user_facing_message: "This chat can't be moved to that account. Start a new chat on it instead.",
            kind: "cannot_move_to_account",
          },
        }),
      );
      state.draft = "also this";
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      const [notice] = state.notices as { action?: { label: string; onclick: () => void } }[];
      notice.action?.onclick();
      await flush();
      expect(state.started).toEqual([[OTHER_CLAUDE.id, "hello\n\nalso this", null]]);
      // The composer refills from what it is handed on its next pass, so the moved text must not be handed to it.
      expect(state.prepended).toEqual([]);
    });

    it("offers no Try again for a switch nothing answered, which may already have moved the chat", async () => {
      await refuseNextSwitch(Object.assign(new Error(""), { code: 0, response: null }));
      beginSwitchToAccountId("agent-1", OTHER_CLAUDE.id, FROM_LIMITED_CARD);
      await flush();
      const [notice] = state.notices as { retry?: () => Promise<void> }[];
      expect(notice.retry).toBeUndefined();
      expect(resendStateOf(LIMITED.event_id, [TYPED as UserMessageEvent])).toBe("unconfirmed");
    });
  });
});

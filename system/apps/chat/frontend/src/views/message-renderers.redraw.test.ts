// @vitest-environment jsdom
/**
 * A failed turn's card must catch up when the chat or the harness catalogs land after the transcript, when its
 * account is renamed, when a usage limit's reset time passes, and when the agent replies after it.
 *
 * `message-renderers.test.ts` calls the render functions directly, which is exactly the
 * redraw whose absence was the bug: assistant messages go on screen through the memoized
 * `StableAssistantMessage`, and the card inside one reads the chat from the Chats store --
 * a value that arrives over the chat app's WebSocket, after the transcript's own fetch.
 * Nothing about the EVENT moves when it does, so a memo keyed on the event alone holds the
 * first, chat-less paint for good and the switch button never appears.
 *
 * So this file MOUNTS the message (auto-redraw on, like the real app) and never renders by
 * hand.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const store = vi.hoisted(() => ({
  chat: undefined as unknown,
  account: null as unknown,
  areCatalogsLoaded: true,
  sendMessage: vi.fn(async (_chatId: string, _text: string, _messageId: string): Promise<string> => "ok"),
}));
vi.mock("../models/Chats", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Chats")>()),
  getChatById: () => store.chat,
}));
vi.mock("../models/Response", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Response")>()),
  sendMessage: store.sendMessage,
}));
vi.mock("../models/Providers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Providers")>()),
  accountForAgent: () => store.account,
}));
vi.mock("../models/HarnessCatalog", async (importOriginal) => {
  const { harnessCatalogFixture } = await import("../models/harnessCatalogFixture");
  return {
    ...(await importOriginal<typeof import("../models/HarnessCatalog")>()),
    getHarnessCatalog: (harness: string | undefined) =>
      store.areCatalogsLoaded ? harnessCatalogFixture(harness) : null,
  };
});
vi.mock("../shell", () => ({ openSubagentView: vi.fn(), startChatOnAccount: vi.fn() }));
// A mounted tree instantiates its components, so this stand-in has to be a real one
// (the direct-render tests get away with a bare function).
vi.mock("../markdown", () => ({ MarkdownContent: { view: () => null } }));
vi.mock("./SwitchDialog", () => ({ beginSwitchToAccountId: vi.fn() }));

import m from "mithril";

import { CONTEXT_TOO_LONG_KIND, USAGE_LIMIT_KIND, appendEvents } from "../models/Response";
import type { AssistantMessageEvent, ToolResultEvent } from "../models/Response";
import type { ProviderAccount } from "../models/Providers";
import type { ChatSnapshot } from "../models/Chats";
import { chatSnapshotFixture } from "../models/chatSnapshotFixture";
import { toggleComposerFragment } from "../models/ComposerDraft";
import { closeProviderChooser, getUnpickableAccount } from "../models/Providers";
import { setParticipantsForTesting } from "../models/Participants";
import { StableAssistantMessage, renderAssistantMessage } from "./message-renderers";
import { renderAgentTurn } from "./machine-bubbles";

const ACCOUNT_ID = "acct-openai";

function authErrorEvent(): AssistantMessageEvent {
  return {
    timestamp: "2026-08-06T00:00:00.000Z",
    type: "assistant_message",
    event_id: "err-1",
    source: "test",
    model: "<synthetic>",
    text: "Login expired -- please run /login",
    tool_calls: [],
    stop_reason: null,
    usage: null,
    is_auth_error: true,
    is_api_error: true,
    api_error_kind: null,
    is_provider_fault: false,
    api_error_message: null,
  };
}

function usageLimitEvent(resetsAt?: Date): AssistantMessageEvent {
  return {
    ...authErrorEvent(),
    text: "You've hit your 5-hour limit",
    is_auth_error: false,
    api_error_kind: USAGE_LIMIT_KIND,
    ...(resetsAt === undefined ? {} : { limit_resets_at: resetsAt.toISOString() }),
  };
}

function overloadedEvent(): AssistantMessageEvent {
  return {
    ...authErrorEvent(),
    text: "API Error: 529 Overloaded",
    is_auth_error: false,
    api_error_kind: "overloaded",
    is_provider_fault: true,
  };
}

/** The chat as the chat list reports it, bound to `accountId`. */
function chatOn(accountId: string): ChatSnapshot {
  return chatSnapshotFixture("chat-1", { active_agent: { harness: "codex", account_id: accountId } });
}

/** Mithril redraws on an animation frame; give it one, plus a microtask tick. */
async function settle(): Promise<void> {
  await new Promise((resolve) => {
    requestAnimationFrame(() => resolve(undefined));
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
}

function buttonLabelled(label: string): HTMLButtonElement | null {
  const buttons = [...document.querySelectorAll<HTMLButtonElement>("button")];
  return buttons.find((b) => b.textContent?.trim() === label) ?? null;
}

function switchLink(): HTMLElement | null {
  return buttonLabelled("Switch to another provider");
}

function accountNamed(provider: string): ProviderAccount {
  return {
    id: ACCOUNT_ID,
    lane: "openai",
    harness: "codex",
    provider,
    harness_label: "Codex",
    seq: 1,
    name: "",
    label: `${provider} (Codex)`,
    reauth_method: "subscription",
    signed_in_at: null,
  };
}

beforeEach(() => {
  store.account = null;
  store.areCatalogsLoaded = true;
  closeProviderChooser();
  const previous = document.getElementById("root");
  if (previous !== null) m.mount(previous, null);
  document.body.innerHTML = '<div id="root"></div>';
});

describe.each([
  { card: "auth-error", event: authErrorEvent(), reason: "failing" },
  { card: "usage-limit", event: usageLimitEvent(), reason: "limited" },
  { card: "overloaded", event: overloadedEvent(), reason: "current" },
])("the $card card without a hand-cranked render", ({ event, reason }) => {
  beforeEach(() => {
    // The transcript's first paint, before the chat list has arrived. The event and its result
    // map are built ONCE and handed back on every redraw, as the stores hand back the same
    // objects for an untouched message -- a fresh object each pass would defeat the memo under
    // test and let these pass against the bug.
    store.chat = undefined;
    const toolResults = new Map<string, ToolResultEvent>();
    m.mount(document.getElementById("root") as HTMLElement, {
      view: () => m(StableAssistantMessage, { event, toolResults, chatId: "chat-1", isStretchHead: false }),
    });
  });

  it("offers the switch button once the chat list lands", async () => {
    expect(switchLink()).toBeNull();

    store.chat = chatOn(ACCOUNT_ID);
    m.redraw();
    await settle();

    expect(switchLink()).not.toBeNull();
  });

  it("refuses the account the chat moved to, not the one it started on", async () => {
    store.chat = chatOn(ACCOUNT_ID);
    m.redraw();
    await settle();

    // A rebind lands: the chooser this card opens has to refuse the NEW account.
    store.chat = chatOn("acct-other");
    m.redraw();
    await settle();

    switchLink()?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await settle();

    expect(getUnpickableAccount()).toEqual({ accountId: "acct-other", reason });
  });

  it("names the account as it is called now, after a rename", async () => {
    store.chat = chatOn(ACCOUNT_ID);
    store.account = accountNamed("OpenAI");
    m.redraw();
    await settle();
    expect(document.querySelector(".provider-error")?.textContent).toContain("OpenAI");

    store.account = accountNamed("Work");
    m.redraw();
    await settle();

    expect(document.querySelector(".provider-error")?.textContent).toContain("Work");
  });
});

describe("an overloaded provider's card without a hand-cranked render", () => {
  it("drops the switch once the agent replies after it", async () => {
    const chatId = "chat-overloaded";
    const event = { ...overloadedEvent(), event_id: "overloaded-1" };
    appendEvents(chatId, [event]);
    store.chat = chatSnapshotFixture(chatId, { active_agent: { harness: "codex", account_id: ACCOUNT_ID } });
    const toolResults = new Map<string, ToolResultEvent>();
    m.mount(document.getElementById("root") as HTMLElement, {
      view: () => m(StableAssistantMessage, { event, toolResults, chatId, isStretchHead: false }),
    });
    expect(switchLink()).not.toBeNull();

    appendEvents(chatId, [
      {
        ...event,
        event_id: "answer-1",
        timestamp: "2026-08-06T01:00:00.000Z",
        text: "Done.",
        is_api_error: false,
        api_error_kind: null,
        is_provider_fault: false,
      },
    ]);
    await settle();

    expect(document.querySelector(".provider-error")).not.toBeNull();
    expect(switchLink()).toBeNull();
  });
});

describe("a too-long conversation's card without a hand-cranked render", () => {
  it("names /compact once the harness catalogs land after the transcript", async () => {
    const event = {
      ...overloadedEvent(),
      text: "Prompt is too long",
      api_error_kind: CONTEXT_TOO_LONG_KIND,
      is_provider_fault: false,
    };
    store.chat = chatSnapshotFixture("chat-1", { active_agent: { harness: "claude", account_id: ACCOUNT_ID } });
    store.areCatalogsLoaded = false;
    const toolResults = new Map<string, ToolResultEvent>();
    m.mount(document.getElementById("root") as HTMLElement, {
      view: () => m(StableAssistantMessage, { event, toolResults, chatId: "chat-1", isStretchHead: false }),
    });
    expect(document.querySelector(".provider-error")?.textContent).not.toContain("/compact");

    store.areCatalogsLoaded = true;
    m.redraw();
    await settle();

    expect(document.querySelector(".provider-error")?.textContent).toContain("send /compact to shorten it");
  });
});

describe("a usage-limit card without a hand-cranked render", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("turns into the reset line once its reset time passes, with nothing else to redraw the page", async () => {
    // The clock and timeouts are faked; jsdom's animation frames, which carry the redraw, run on setInterval.
    vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(new Date(2026, 11, 10, 15, 0));
    const event = usageLimitEvent(new Date(2026, 11, 10, 19, 30));
    store.chat = chatOn(ACCOUNT_ID);
    const toolResults = new Map<string, ToolResultEvent>();
    m.mount(document.getElementById("root") as HTMLElement, {
      view: () => m(StableAssistantMessage, { event, toolResults, chatId: "chat-1", isStretchHead: false }),
    });
    expect(document.querySelector(".provider-error")?.textContent).toContain("It resets at ");

    vi.advanceTimersByTime(4.5 * 60 * 60 * 1000);
    // Real timeouts again for settling, with the clock held just past the reset.
    vi.useRealTimers();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 10, 19, 31));
    await settle();

    expect(document.querySelector(".provider-error")).toBeNull();
    expect(document.querySelector(".message-limit-reset")?.textContent).toContain("Usage limit reset.");
  });
});

describe("the ways out under a failed turn without a hand-cranked render", () => {
  /** Mount a failed turn as the transcript holds it: the same event and result map on every redraw, so only what
   *  the memo watches beyond the event can repaint it. */
  function mountFailedTurn(text: string, kind: string): void {
    const event: AssistantMessageEvent = { ...authErrorEvent(), is_auth_error: false, text, api_error_kind: kind };
    const toolResults = new Map<string, ToolResultEvent>();
    m.mount(document.getElementById("root") as HTMLElement, {
      view: () => m(StableAssistantMessage, { event, toolResults, chatId: "chat-1", isStretchHead: false }),
    });
  }

  beforeEach(() => {
    store.sendMessage.mockReset();
    store.sendMessage.mockResolvedValue("ok");
  });

  it("shows a Compact press on its way, and the button back once the send is answered", async () => {
    store.chat = chatSnapshotFixture("chat-1", { active_agent: { harness: "codex", account_id: ACCOUNT_ID } });
    let accept: (status: string) => void = () => undefined;
    store.sendMessage.mockImplementationOnce(() => new Promise<string>((resolve) => (accept = resolve)));
    mountFailedTurn("prompt is too long: 214332 tokens > 200000 maximum", "context_too_long");

    buttonLabelled("Compact")!.click();
    await settle();

    expect(buttonLabelled("Compact")).toBeNull();
    expect(buttonLabelled("Sending /compact\u2026")?.disabled).toBe(true);
    expect(store.sendMessage).toHaveBeenCalledExactlyOnceWith("chat-1", "/compact", expect.any(String));

    accept("ok");
    await settle();

    expect(buttonLabelled("Compact")?.disabled).toBe(false);
  });
});

describe("the agent's header without a hand-cranked render", () => {
  afterEach(() => {
    setParticipantsForTesting(null, []);
  });

  it("wears the workspace agent's name and face once the roster lands", async () => {
    // The transcript's first paint, before the roster has arrived: the same event object on
    // every redraw, as the store hands it back for an untouched message.
    const event: AssistantMessageEvent = {
      ...authErrorEvent(),
      is_auth_error: false,
      is_api_error: false,
      text: "words",
    };
    const toolResults = new Map<string, ToolResultEvent>();
    m.mount(document.getElementById("root") as HTMLElement, {
      view: () => m("div", renderAgentTurn([renderAssistantMessage(event, toolResults, "chat-1")])),
    });
    const header = (): HTMLElement | null => document.querySelector("[data-machine-header]");
    const face = (): HTMLElement | null => document.querySelector(".machine-face");
    expect(header()?.textContent).toBe("Agent");
    expect(face()?.textContent).toBe("A");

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
    m.redraw();
    await settle();

    expect(header()?.textContent).toBe("Atlas");
    expect(face()?.querySelector("img")?.getAttribute("src")).toBe("/api/participants/workspace-agent/picture");
  });
});

describe("a picker in a message without a hand-cranked render", () => {
  const CHAT = "chat-picker";
  const pill = (label: string): HTMLButtonElement | undefined =>
    [...document.querySelectorAll<HTMLButtonElement>(".studio-picker-pill")].find(
      (each) => each.textContent === label,
    );

  beforeEach(() => {
    localStorage.clear();
  });

  it("presses a pill when the draft takes its label, and goes dead once the chat is no longer waiting on it", async () => {
    // The same event object on every redraw, as the store hands it back for an untouched message: the draft
    // and the chat's state are what move, and the memo has to see both.
    const event: AssistantMessageEvent = {
      ...authErrorEvent(),
      event_id: "ask-1",
      is_auth_error: false,
      is_api_error: false,
      text: "**What do you want to use this Studio for?**\n\n<studio_category_picker/>",
    };
    appendEvents(CHAT, [event]);
    store.chat = chatSnapshotFixture(CHAT, { active_agent: { activity_state: "IDLE" } });
    const toolResults = new Map<string, ToolResultEvent>();
    m.mount(document.getElementById("root") as HTMLElement, {
      view: () => m(StableAssistantMessage, { event, toolResults, chatId: CHAT, isStretchHead: false }),
    });
    expect(pill("Sales")?.disabled).toBe(false);
    expect(pill("Sales")?.getAttribute("aria-pressed")).toBe("false");

    toggleComposerFragment(CHAT, "Sales");
    await settle();
    expect(pill("Sales")?.getAttribute("aria-pressed")).toBe("true");

    store.chat = chatSnapshotFixture(CHAT, { active_agent: { activity_state: "THINKING" } });
    m.redraw();
    await settle();
    expect(pill("Sales")?.disabled).toBe(true);
  });
});

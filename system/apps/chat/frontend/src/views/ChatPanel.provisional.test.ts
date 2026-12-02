// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import m from "mithril";

// vi.mock factories are hoisted above module scope, so anything they close over must come from
// vi.hoisted. Mithril captures requestAnimationFrame at import time, and jsdom has none.
const mocks = vi.hoisted(() => {
  globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
    setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;
  return {
    proto: null as unknown,
    // The chat the list names, once its agent exists; undefined while it is provisional.
    chat: undefined as unknown,
    chatsUpdatedListener: null as (() => void) | null,
    launchChat: vi.fn(async (_chatId: string, _accountId: string) => ({})),
    fetchEvents: vi.fn(async (_chatId: string) => undefined),
    loadSnapshotWithStream: vi.fn(async (_chatId: string) => undefined),
    connectToStream: vi.fn(),
    noteLoadedArrivals: vi.fn(),
    // The page's not-yet-real bubbles, as the outgoing view renders them, and whether each render was told they
    // carry on the viewer's run from a bubble above them.
    outgoingBubbles: [] as unknown[],
    outgoingAfterOwnTurn: [] as (boolean | undefined)[],
    // Whether the transcript load 404'd, and whether the chat app has sent its chat list yet.
    isConversationNotFound: false,
    isTranscriptLoaded: false,
    reportChatOnScreenOnce: vi.fn(),
    isChatListReceived: true,
    loadState: { phase: "idle", error: null } as unknown,
    destroyChat: vi.fn(async (_chatId: string) => undefined),
    startChat: vi.fn(async (_chatId: string) => undefined),
    // What the panel last made its scroll engine from.
    engineConfig: null as { getEndOverlayEl?: () => HTMLElement | null } | null,
    // The ids the account list holds, and the one a new chat would start on.
    accountIds: ["acct-1"] as string[],
    selectedAccountId: "acct-1" as string | null,
    openProviderChooser: vi.fn((_intent: ChooserIntent) => undefined),
    // Every chat the list names, and which of them is the main chat: where an ask about a failed create can go.
    chats: [] as unknown[],
    mainChatId: null as string | null,
    sendMessage: vi.fn(async (_chatId: string, _text: string, _messageId: string): Promise<string> => "ok"),
    openChatPage: vi.fn(),
  };
});

interface ChooserIntent {
  onSignedIn?: (accountId: string) => void;
  unpickable?: { accountId: string; reason: string };
}

vi.mock("../root/verbs", () => ({ destroyChat: mocks.destroyChat, startChat: mocks.startChat }));
vi.mock("../models/Providers", () => ({
  whenAccountsReadyToChoose: async () => undefined,
  accountForFirstSend: (accountId: string | undefined) => {
    const id = accountId !== undefined && mocks.accountIds.includes(accountId) ? accountId : mocks.selectedAccountId;
    return id === null ? null : { id };
  },
  openProviderChooser: (intent: ChooserIntent) => mocks.openProviderChooser(intent),
}));

vi.mock("../models/Chats", () => ({
  isLaunchInFlight: () => false,
  addSuggestionsUpdatedListener: () => undefined,
  removeSuggestionsUpdatedListener: () => undefined,
  getChatById: (chatId: string) =>
    chatId === AGENT_ID ? mocks.chat : (mocks.chats as ChatSnapshot[]).find((chat) => chat.chat_id === chatId),
  getChats: () => mocks.chats,
  getMainChatId: () => mocks.mainChatId,
  getProvisionalChat: () => mocks.proto,
  hasReceivedChatList: () => mocks.isChatListReceived,
  launchChat: (chatId: string, accountId: string) => mocks.launchChat(chatId, accountId),
  addChatsUpdatedListener: (listener: () => void) => {
    mocks.chatsUpdatedListener = listener;
  },
  removeChatsUpdatedListener: () => undefined,
  buildAgentTerminalUrl: () => "",
  getTerminalUrl: () => "",
  isRoomChat: () => false,
}));
vi.mock("../models/Response", () => ({
  hasMoreAfter: () => false,
  addMessageSentListener: () => undefined,
  removeMessageSentListener: () => undefined,
  evictEvents: () => undefined,
  fetchBackfillEvents: async () => undefined,
  fetchEvents: (chatId: string) => mocks.fetchEvents(chatId),
  fetchForwardEvents: async () => undefined,
  fetchWindowAtOffset: async () => undefined,
  getConversationLoadState: () => mocks.loadState,
  getEventsForChat: () => [],
  getEventCount: () => 0,
  getFirstOffset: () => 0,
  getRenderVersion: () => 0,
  getTotalEventCount: () => 0,
  isConversationNotFound: () => mocks.isConversationNotFound,
  isTranscriptLoaded: () => mocks.isTranscriptLoaded,
  noteLoadedArrivals: mocks.noteLoadedArrivals,
  sendMessage: mocks.sendMessage,
  mintMessageId: () => "minted-id",
}));
vi.mock("../shell", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../shell")>()),
  reportChatOnScreenOnce: mocks.reportChatOnScreenOnce,
  openChatPage: mocks.openChatPage,
}));
vi.mock("../models/StreamingMessage", () => ({
  connectToStream: mocks.connectToStream,
  disconnectFromStream: () => undefined,
  loadSnapshotWithStream: (chatId: string) => mocks.loadSnapshotWithStream(chatId),
}));
vi.mock("../models/ComposerAttachments", () => ({ uploadFilesToComposer: () => undefined }));
vi.mock("./transcript-scroll-engine", () => ({
  createTranscriptScrollEngine: (config: { getEndOverlayEl?: () => HTMLElement | null }) => {
    mocks.engineConfig = config;
    return {
      setChat: () => undefined,
      detach: () => undefined,
      noteMessageSent: () => undefined,
      afterRender: () => undefined,
      computeRenderPlan: () => ({ topPadPx: 0, startIndex: 0, endIndex: 0, bottomPadPx: 0 }),
      isViewportInSpacer: () => false,
    };
  },
}));
// The views beside the transcript are not what this file pins; each becomes an inert component
// (a factory is hoisted, so it cannot share one constant).
vi.mock("./TranscriptScrollbar", () => ({ TranscriptScrollbar: { view: () => null } }));
vi.mock("./MessageInput", () => ({ MessageInput: { view: () => null } }));
vi.mock("./ModelProviderMenu", () => ({ ModelProviderMenu: { view: () => null } }));
vi.mock("./AgentTerminalPanel", () => ({ AgentTerminalPanel: { view: () => null } }));
vi.mock("./ActivityIndicator", () => ({ ActivityIndicator: { view: () => null } }));
vi.mock("./TerminalViewToggle", () => ({ TerminalViewToggle: { view: () => null } }));
vi.mock("./EmptySlot", () => ({ EmptySlot: { view: () => null } }));
vi.mock("./QueuedMessageView", () => ({ renderQueuedMessages: () => [] }));
vi.mock("./OutgoingMessageView", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./OutgoingMessageView")>()),
  renderOutgoingMessages: (_chatId: string, ownRun?: { isOpen: boolean }) => {
    mocks.outgoingAfterOwnTurn.push(ownRun?.isOpen);
    return mocks.outgoingBubbles;
  },
}));
vi.mock("./fast-mode-limit", () => ({ maybeApplyFastModeLimit: () => undefined }));
vi.mock("./FastModeNotice", () => ({ FastModeNotice: { view: () => null } }));

import type { ChatSnapshot, CreateFailureKind } from "../models/Chats";
import { chatSnapshotFixture } from "../models/chatSnapshotFixture";
import { ChatPanel } from "./ChatPanel";
import {
  AskAgentToFixButton,
  FailureRemedies,
  ReportBugButton,
} from "@imbue/workspace-ui/src/components/FailureButtons";
import type {
  AskAgentToFixButtonAttrs,
  ReportBugButtonAttrs,
} from "@imbue/workspace-ui/src/components/FailureButtons";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { ChatSuggestions } from "./ChatSuggestions";
import { MESSAGE_LIST_CLASS } from "./conversation-rows";
import { framePageInShell, stubShellConnection } from "../shellConnectionFixture";
import type { FramedPage } from "../shellConnectionFixture";
import { SuggestionLayer } from "./SuggestionLayer";

type AnyVnode = { tag?: unknown; key?: unknown; attrs?: Record<string, unknown>; children?: unknown };

const AGENT_ID = "agent-1";

/** Every vnode in the tree, depth-first, component vnodes included (their attrs are what the
 *  assertions read; their bodies are not rendered). */
function flatten(node: unknown): AnyVnode[] {
  if (node === null || node === undefined || typeof node !== "object") return [];
  if (Array.isArray(node)) return node.flatMap(flatten);
  const vnode = node as AnyVnode;
  return [vnode, ...flatten(vnode.children)];
}

function renderedText(node: unknown): string {
  return flatten(node)
    .map((vnode) => (typeof vnode.children === "string" ? vnode.children : ""))
    .join(" ");
}

function findByClass(node: unknown, className: string): AnyVnode | undefined {
  return flatten(node).find((vnode) => {
    const attrs = vnode.attrs ?? {};
    return [attrs.class, attrs.className].some((v) => typeof v === "string" && v.includes(className));
  });
}

/** A Button by the `extra` class the page marks it with. */
function findButton(node: unknown, extra: string): AnyVnode | undefined {
  return flatten(node).find((vnode) => vnode.attrs?.extra === extra);
}

/** What each "See details" in the tree holds. */
function detailsShown(node: unknown): string {
  return flatten(node)
    .filter((vnode) => vnode.tag === SeeDetails)
    .map((vnode) => String(vnode.attrs?.details ?? ""))
    .join("\n");
}

function click(button: AnyVnode | undefined): void {
  expect(button, "the button should be rendered").toBeTruthy();
  (button!.attrs!.onclick as () => void)();
}

async function flushAsync(): Promise<void> {
  for (let i = 0; i < 10; i++) await Promise.resolve();
}

function mountPanel(): () => unknown {
  const panel = ChatPanel();
  panel.oninit!({ attrs: { chatId: AGENT_ID } } as never);
  return () => panel.view({ attrs: { chatId: AGENT_ID } } as m.Vnode<{ chatId: string }>);
}

/** A seeded chat (the Imbue Studio app's onboarding conversation) in `phase`, its create having failed
 *  with `error` in the failed phase. */
function seeded(phase: "awaiting_first_send" | "creating" | "failed", error: string | null = null): void {
  mocks.proto = {
    chat_id: AGENT_ID,
    name: "Getting started",
    account_id: phase === "awaiting_first_send" ? "" : "acct-1",
    phase,
    error,
    is_seeded: true,
    held_sends: [],
  };
}

/** A chat whose create failed on `accountId`, with `error` as the reason and `failureKind` as its known kind. */
function failed(accountId: string, error: string, failureKind: CreateFailureKind | null = null): void {
  mocks.proto = {
    chat_id: AGENT_ID,
    name: "Chat 1",
    account_id: accountId,
    phase: "failed",
    error,
    failure_kind: failureKind,
    is_seeded: false,
    held_sends: [],
  };
}

/** A chat whose create is running. */
function creating(): void {
  mocks.proto = {
    chat_id: AGENT_ID,
    name: "Chat 1",
    account_id: "acct-1",
    phase: "creating",
    error: null,
    is_seeded: false,
    held_sends: [],
  };
}

/** A chat with no seed that waits for its first send (an intake that could not launch it at once). */
function awaiting(accountId: string): void {
  mocks.proto = {
    chat_id: AGENT_ID,
    name: "Chat 2",
    account_id: accountId,
    phase: "awaiting_first_send",
    error: null,
    is_seeded: false,
    held_sends: [],
  };
}

/** The list the page's bubbles sit in: the child of the scroll area's content, by its class. */
function bubbleListOf(tree: unknown): AnyVnode | undefined {
  const wrapper = findByClass(tree, "message-list-wrapper");
  return flatten(wrapper?.children).find((vnode) =>
    [vnode.attrs?.class, vnode.attrs?.className].includes(MESSAGE_LIST_CLASS),
  );
}

describe("ChatPanel over a provisional chat", () => {
  beforeEach(() => {
    mocks.isConversationNotFound = false;
    mocks.isChatListReceived = true;
    mocks.launchChat.mockReset();
    mocks.launchChat.mockImplementation(async () => ({}));
    mocks.accountIds = ["acct-1"];
    mocks.selectedAccountId = "acct-1";
    mocks.openProviderChooser.mockClear();
    mocks.chat = undefined;
    mocks.outgoingBubbles = [];
    mocks.outgoingAfterOwnTurn = [];
    mocks.fetchEvents.mockClear();
    mocks.chats = [];
    mocks.mainChatId = null;
    mocks.sendMessage.mockReset();
    mocks.sendMessage.mockResolvedValue("ok");
    mocks.openChatPage.mockClear();
  });

  it("shows a chat being created as an empty conversation that says it is starting", () => {
    creating();
    const tree = mountPanel()();

    expect(renderedText(tree).trim()).toBe("Starting your chat…");
    expect(findByClass(tree, "message-list-creating")).toBeTruthy();
    expect(bubbleListOf(tree)?.children).toEqual([]);
  });

  it("says a created chat with no events is ready, in the same empty conversation", () => {
    creating();
    const render = mountPanel();
    const starting = render();
    mocks.proto = undefined;
    mocks.chat = chatSnapshotFixture(AGENT_ID);

    const started = render();

    expect(renderedText(started).trim()).toBe("Your chat is ready.");
    expect(findByClass(started, "message-list-empty")).toBeTruthy();
    expect(bubbleListOf(started)?.attrs).toEqual(bubbleListOf(starting)?.attrs);
  });

  it("shows the status row instead of the ready line in an empty chat whose agent is busy", () => {
    mocks.chat = chatSnapshotFixture(AGENT_ID, { active_agent: { activity_state: "COMPACTING" } });

    const tree = mountPanel()();

    expect(renderedText(tree)).not.toContain("Your chat is ready.");
    expect(bubbleListOf(tree)?.children).toEqual([expect.objectContaining({ key: "turn-status" })]);
  });

  it("drops the starting line once a message is on its way", () => {
    mocks.outgoingBubbles = [{ tag: "div", key: "outgoing-0", attrs: { class: "outgoing-message" }, children: [] }];
    creating();

    const tree = mountPanel()();

    expect(renderedText(tree)).not.toContain("Starting your chat");
  });

  it("shows the messages the chat app holds for a chat being created, from its record", () => {
    creating();
    mocks.proto = { ...(mocks.proto as object), held_sends: [{ message_id: "m-1", text: "sent from another page" }] };

    const tree = mountPanel()();

    expect(renderedText(tree)).toContain("sent from another page");
    expect(renderedText(tree)).not.toContain("Starting your chat");
  });

  it("names the viewer once over the held messages and the sends after them while the chat starts", () => {
    creating();
    mountPanel()();
    expect(mocks.outgoingAfterOwnTurn.map(Boolean)).toEqual([false]);

    mocks.outgoingAfterOwnTurn = [];
    mocks.proto = { ...(mocks.proto as object), held_sends: [{ message_id: "m-1", text: "sent from another page" }] };
    mountPanel()();
    expect(mocks.outgoingAfterOwnTurn.map(Boolean)).toEqual([true]);
  });

  it("keeps a failed create's held messages in view above its reason", () => {
    failed("acct-1", "mngr create exited with code 1");
    mocks.proto = { ...(mocks.proto as object), held_sends: [{ message_id: "m-1", text: "still waiting" }] };

    const tree = mountPanel()();

    expect(findByClass(tree, "message-list-held-through-failure")).toBeTruthy();
    expect(renderedText(tree)).toContain("still waiting");
  });

  it("keeps a message sent while the chat starts where the empty transcript after it puts the message", () => {
    const bubble = { tag: "div", key: "outgoing-0", attrs: { class: "outgoing-message" }, children: [] };
    mocks.outgoingBubbles = [bubble];
    creating();
    const render = mountPanel();

    const starting = render();
    mocks.proto = undefined;
    mocks.chat = chatSnapshotFixture(AGENT_ID);
    const started = render();

    // The bubble, then the status row saying where it is, in the same places before and after.
    const keysOf = (list: AnyVnode | undefined): unknown[] => flatten(list?.children).map((child) => child.key);
    expect(flatten(bubbleListOf(starting)?.children)[0]).toEqual(bubble);
    expect(flatten(bubbleListOf(started)?.children)[0]).toEqual(bubble);
    expect(keysOf(bubbleListOf(starting))).toEqual(["outgoing-0", "turn-status"]);
    expect(keysOf(bubbleListOf(started))).toEqual(["outgoing-0", "turn-status"]);
  });

  it("shows an unseeded chat awaiting its first send as an empty conversation with no placeholder, not a failure", () => {
    awaiting("");
    const render = mountPanel();

    const tree = render();

    expect(findByClass(tree, "message-list-awaiting")).toBeTruthy();
    expect(findByClass(tree, "message-list-create-failed")).toBeUndefined();
    expect(findByClass(tree, "message-list-creating")).toBeUndefined();
    expect(renderedText(tree).trim()).toBe("");
    // Nothing to read: the chat has no seed and no agent.
    expect(mocks.fetchEvents).not.toHaveBeenCalled();
  });

  it("shows a failed create's reason and retries it on the record's account", async () => {
    failed("acct-1", "mngr create exited with code 1");
    const render = mountPanel();

    const tree = render();

    expect(findByClass(tree, "message-list-create-failed")).toBeTruthy();
    expect(renderedText(tree)).toContain(
      "The agent for this chat couldn't be started. Try again, or switch to another provider.",
    );
    expect(renderedText(tree)).not.toContain("mngr create exited with code 1");
    expect(detailsShown(tree)).toContain("mngr create exited with code 1");
    click(findButton(tree, "message-list-create-retry"));
    await flushAsync();
    expect(mocks.launchChat).toHaveBeenCalledWith(AGENT_ID, "acct-1");
  });

  it("removes a chat whose create failed", async () => {
    failed("acct-1", "mngr create exited with code 1");
    const render = mountPanel();

    click(findButton(render(), "message-list-remove-chat"));
    await flushAsync();

    expect(mocks.destroyChat).toHaveBeenCalledWith(AGENT_ID);
  });

  it("asks for a provider, not a retry, for a failed chat that names no account", () => {
    failed("", "No provider account is signed in for this workspace.");
    const tree = mountPanel()();

    expect(renderedText(tree)).toContain("Sign in to a provider to start this chat.");
    expect(findButton(tree, "message-list-create-retry")).toBeUndefined();
    expect(findButton(tree, "message-list-choose-provider")).toBeTruthy();
  });

  it("retries a failed create on the account a new chat would start on once the record's was signed out", async () => {
    failed("acct-removed", "mngr create exited with code 1");
    mocks.accountIds = ["acct-live"];
    mocks.selectedAccountId = "acct-live";

    click(findButton(mountPanel()(), "message-list-create-retry"));
    await flushAsync();

    expect(mocks.launchChat).toHaveBeenCalledWith(AGENT_ID, "acct-live");
    expect(mocks.openProviderChooser).not.toHaveBeenCalled();
  });

  it("retries a failed create through the provider chooser when nothing is signed in", async () => {
    failed("acct-removed", "mngr create exited with code 1");
    mocks.accountIds = [];
    mocks.selectedAccountId = null;

    click(findButton(mountPanel()(), "message-list-create-retry"));
    await flushAsync();

    expect(mocks.launchChat).not.toHaveBeenCalled();
    expect(mocks.openProviderChooser).toHaveBeenCalledOnce();
    mocks.openProviderChooser.mock.calls[0][0].onSignedIn?.("acct-new");
    await flushAsync();
    expect(mocks.launchChat).toHaveBeenCalledWith(AGENT_ID, "acct-new");
  });

  it("shows a refused relaunch's reason beside the create's, and forgets it once the chat is being created", async () => {
    failed("acct-1", "mngr create exited with code 1");
    mocks.launchChat.mockImplementationOnce(async () => {
      throw new Error("account acct-1 is on a lane this build does not have");
    });
    const render = mountPanel();
    click(findButton(render(), "message-list-create-retry"));
    await flushAsync();

    const refused = render();

    expect(detailsShown(refused)).toContain("mngr create exited with code 1");
    expect(renderedText(refused)).toContain("This chat couldn't be started. Try again.");
    expect(detailsShown(refused)).toContain("account acct-1 is on a lane this build does not have");
    // The refused relaunch is the page's own failure again, so it gets no remedies beside the page's, whose bug
    // report (in the ask's place, with no other chat to ask) carries its details.
    expect(flatten(refused).filter((vnode) => vnode.tag === FailureRemedies)).toEqual([]);
    const reports = flatten(refused).filter((vnode) => vnode.tag === ReportBugButton);
    expect(reports.map((vnode) => (vnode.attrs as unknown as ReportBugButtonAttrs).failure.details)).toEqual([
      expect.stringMatching(/mngr create exited with code 1[\s\S]*is on a lane this build does not have/),
    ]);

    mocks.proto = {
      chat_id: AGENT_ID,
      name: "Chat 1",
      account_id: "acct-1",
      phase: "creating",
      error: null,
      is_seeded: false,
      held_sends: [],
    };
    render();
    failed("acct-1", "mngr create exited with code 2");
    const tree = render();

    expect(detailsShown(tree)).toContain("mngr create exited with code 2");
    expect(detailsShown(tree)).not.toContain("is on a lane this build does not have");
  });

  describe("the ways out of a failed create beyond trying again", () => {
    afterEach(unmountViews);

    /** The failure the page's own "Report a bug" files; undefined when the page offers none. */
    function pageReport(tree: unknown): ReportBugButtonAttrs["failure"] | undefined {
      const report = flatten(tree).find((vnode) => vnode.tag === ReportBugButton);
      return report === undefined ? undefined : (report.attrs as unknown as ReportBugButtonAttrs).failure;
    }

    /** The page's "Ask an agent to fix this", mounted so it can be pressed; null when the page offers none. */
    function mountAskButton(tree: unknown): HTMLElement | null {
      const ask = flatten(tree).find((vnode) => vnode.tag === AskAgentToFixButton);
      if (ask === undefined) return null;
      return mountView(() => m(AskAgentToFixButton, ask.attrs as unknown as AskAgentToFixButtonAttrs));
    }

    /** Press the mounted button and let the page draw what the press changed. */
    function press(ask: HTMLElement): void {
      ask.querySelector("button")!.click();
      m.redraw.sync();
    }

    it("relaunches the chat on the provider picked in place of the one it failed on", async () => {
      failed("acct-1", "mngr create exited with code 1");

      click(findButton(mountPanel()(), "message-list-switch-provider"));

      expect(mocks.launchChat).not.toHaveBeenCalled();
      expect(mocks.openProviderChooser).toHaveBeenCalledOnce();
      const intent = mocks.openProviderChooser.mock.calls[0][0];
      expect(intent.unpickable).toEqual({ accountId: "acct-1", reason: "failing" });
      intent.onSignedIn?.("acct-2");
      await flushAsync();
      expect(mocks.launchChat).toHaveBeenCalledExactlyOnceWith(AGENT_ID, "acct-2");
    });

    it("offers neither a switch nor an agent to a failed chat that names no account, which a sign-in fixes", () => {
      mocks.chats = [chatSnapshotFixture("chat-main")];
      mocks.mainChatId = "chat-main";
      failed("", "No provider account is signed in for this workspace.");

      const tree = mountPanel()();

      expect(findButton(tree, "message-list-switch-provider")).toBeUndefined();
      expect(mountAskButton(tree)).toBeNull();
      expect(pageReport(tree)).toBeUndefined();
    });

    it("asks the main chat to fix what stopped the create, and shows that chat", async () => {
      mocks.chats = [chatSnapshotFixture("chat-main"), chatSnapshotFixture("chat-other", { last_messaged_at: 900 })];
      mocks.mainChatId = "chat-main";
      failed("acct-1", "mngr create exited with code 1: no space left on device");
      let accept: (status: string) => void = () => undefined;
      mocks.sendMessage.mockImplementationOnce(() => new Promise<string>((resolve) => (accept = resolve)));

      const ask = mountAskButton(mountPanel()())!;
      const button = ask.querySelector("button")!;
      expect(button.textContent).toBe("Ask an agent to fix this");
      press(ask);

      expect(button.textContent).toBe("Asking an agent\u2026");
      expect(button.disabled).toBe(true);
      expect(mocks.sendMessage).toHaveBeenCalledExactlyOnceWith(
        "chat-main",
        '/assist Imbue Studio showed the user this failure: The chat "Chat 1" couldn\'t be started.\n\n' +
          "Details:\n```\nmngr create exited with code 1: no space left on device\n```\n\n" +
          "Find out why it failed and fix it, then tell the user what was wrong and what you changed.",
        "minted-id",
      );
      expect(mocks.openChatPage).not.toHaveBeenCalled();

      accept("ok");
      await flushAsync();
      m.redraw.sync();

      expect(mocks.openChatPage).toHaveBeenCalledExactlyOnceWith("chat-main");
      expect(button.textContent).toBe("Ask an agent to fix this");
      expect(ask.querySelector(".ask-agent-failure")).toBeNull();
    });

    it("asks the agent chat messaged last when the workspace has no main agent chat", async () => {
      mocks.chats = [
        chatSnapshotFixture("chat-older", { last_messaged_at: 100 }),
        chatSnapshotFixture("chat-newer", { last_messaged_at: 500 }),
        chatSnapshotFixture("chat-lounge", { kind: "room", last_messaged_at: 900 }),
      ];
      failed("acct-1", "mngr create exited with code 1");

      press(mountAskButton(mountPanel()())!);
      await flushAsync();

      expect(mocks.sendMessage).toHaveBeenCalledExactlyOnceWith("chat-newer", expect.any(String), "minted-id");
    });

    it("withholds the agent, leaving the bug report, when the workspace has no other agent chat to ask", () => {
      mocks.chats = [chatSnapshotFixture(AGENT_ID), chatSnapshotFixture("chat-lounge", { kind: "room" })];
      mocks.mainChatId = AGENT_ID;
      failed("acct-1", "mngr create exited with code 1");

      const tree = mountPanel()();

      expect(mountAskButton(tree)).toBeNull();
      expect(pageReport(tree)).toEqual({
        message: "The agent for this chat couldn't be started. Try again, or switch to another provider.",
        details: "mngr create exited with code 1",
      });
      expect(findButton(tree, "message-list-switch-provider")).toBeTruthy();
    });

    it("says under the button that the chat it asked could not be asked, with the reason behind See details", async () => {
      mocks.chats = [chatSnapshotFixture("chat-main", { title: "Main chat" })];
      mocks.mainChatId = "chat-main";
      failed("acct-1", "mngr create exited with code 1");
      mocks.sendMessage.mockRejectedValueOnce(
        Object.assign(new Error("{}"), {
          code: 500,
          response: {
            detail: "A dialog (a permission prompt) is open in the agent's terminal. Clear it there.",
            user_facing_message: "The agent is waiting on something in its terminal. Answer it there and try again.",
            kind: "input_blocked",
            routine: true,
          },
        }),
      );

      const ask = mountAskButton(mountPanel()())!;
      press(ask);
      await flushAsync();
      m.redraw.sync();

      expect(ask.querySelector(".ask-agent-failure-message")?.textContent).toBe(
        'Couldn\'t ask "Main chat". The agent is waiting on something in its terminal. Answer it there and try again.',
      );
      expect(ask.querySelector(".ask-agent-failure .see-details-text")?.textContent).toBe(
        'Asking "Main chat":\nHTTP 500\n' +
          "A dialog (a permission prompt) is open in the agent's terminal. Clear it there.",
      );
      expect(mocks.openChatPage).not.toHaveBeenCalled();
      expect(ask.querySelector("button")?.textContent).toBe("Ask an agent to fix this");
    });

    it("tells a refused ask under the ask's button, after the page's other ways out", async () => {
      mocks.chats = [chatSnapshotFixture("chat-main")];
      mocks.mainChatId = "chat-main";
      failed("acct-1", "mngr create exited with code 1");
      mocks.sendMessage.mockRejectedValueOnce(
        Object.assign(new Error("{}"), { code: 500, response: { detail: "mngr message exited 1" } }),
      );
      const render = mountPanel();
      const page = mountView(() => render() as m.Children);

      page.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.click();
      await flushAsync();
      m.redraw.sync();

      const refusedAsk = page.querySelector(".message-list-create-failed .ask-agent-failure")!;
      const pageButtons = [...page.querySelectorAll(".message-list-create-failed button")].filter(
        (button) => !refusedAsk.contains(button),
      );
      expect(pageButtons.map((button) => button.textContent)).toContain("Remove this chat");
      expect(
        pageButtons.every(
          (button) => (button.compareDocumentPosition(refusedAsk) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
        ),
      ).toBe(true);
      // The refused ask owes help, so the same request can be left as a draft instead.
      expect(refusedAsk.querySelector(".draft-ask")?.textContent).toBe("Draft it in a chat");
    });

    it.each([
      { outcome: "sent", error: null, offeredAfter: [] },
      {
        outcome: "refused",
        error: Object.assign(new Error("{}"), { code: 500, response: { detail: "mngr message exited 1" } }),
        offeredAfter: ["Draft it in a chat"],
      },
    ])("lets no way out be pressed while an ask is pending, and every one again once it is $outcome", async (ask) => {
      mocks.chats = [chatSnapshotFixture("chat-main")];
      mocks.mainChatId = "chat-main";
      failed("acct-1", "mngr create exited with code 1");
      let settle: () => void = () => undefined;
      mocks.sendMessage.mockImplementationOnce(
        () =>
          new Promise<string>((resolve, reject) => {
            settle = () => (ask.error === null ? resolve("ok") : reject(ask.error));
          }),
      );
      const render = mountPanel();
      const page = mountView(() => render() as m.Children);
      const buttons = (): [string | null, boolean][] =>
        [...page.querySelectorAll<HTMLButtonElement>(".message-list-create-failed button")].map((button) => [
          button.textContent,
          button.disabled,
        ]);

      page.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.click();
      m.redraw.sync();

      expect(buttons()).toEqual([
        ["Try again", true],
        ["Switch provider", true],
        ["Remove this chat", true],
        ["Asking an agent…", true],
      ]);

      settle();
      await flushAsync();
      m.redraw.sync();

      expect(buttons()).toEqual([
        ["Try again", false],
        ["Switch provider", false],
        ["Remove this chat", false],
        ["Ask an agent to fix this", false],
        ...ask.offeredAfter.map((label): [string, boolean] => [label, false]),
      ]);
    });
  });
});

describe("ChatPanel over a failed create, told by its kind and reported as a bug", () => {
  // What mngr printed when the Codex plugin installer refused: its wrap of the installer's stderr, with the marker the
  // backend matched to set the kind.
  const CODEX_REFUSAL =
    "mngr create exited with code 1\nExtra provision command failed: bash system/scripts/codex_update_plugin.sh\n" +
    "stderr: error: codex-plugin-install-refused: MNGR_AGENT_STATE_DIR is required; refusing a shared-home install";
  let shell: FramedPage;

  beforeEach(() => {
    mocks.chat = undefined;
    mocks.chats = [];
    mocks.mainChatId = null;
    mocks.sendMessage.mockReset();
    mocks.openChatPage.mockClear();
    shell = framePageInShell(true);
  });

  afterEach(() => {
    unmountViews();
    shell.release();
    // The page's connection outlives a release: leave one that offers no report, as the other tests expect.
    stubShellConnection(false);
  });

  function mountPage(): HTMLElement {
    const render = mountPanel();
    return mountView(() => render() as m.Children);
  }

  it.each([
    {
      case: "a Codex create the plugin installer refused",
      kind: "codex_plugin_install_refused" as const,
      error: CODEX_REFUSAL,
      sentence: "This chat's agent couldn't be set up. Try again, or switch to another provider.",
    },
    {
      case: "any other failed create",
      kind: null,
      error: "mngr create exited with code 3\nno space left on device",
      sentence: "The agent for this chat couldn't be started. Try again, or switch to another provider.",
    },
  ])(
    "says what failed for $case, and with no agent to ask files it with what mngr printed from Report a bug",
    (example) => {
      failed("acct-1", example.error, example.kind);

      const page = mountPage();

      expect(page.querySelector(".message-list-create-failed-text")?.textContent).toBe(example.sentence);
      page.querySelector<HTMLButtonElement>(".message-list-create-report-bug")!.click();
      expect(shell.posted("shell:report-bug")).toEqual([
        { type: "shell:report-bug", message: example.sentence, details: example.error },
      ]);
    },
  );

  it("says a failed chat that names no account needs a sign-in, which is no bug to report", () => {
    failed("", "No provider account is signed in for this workspace.");

    const page = mountPage();

    expect(page.querySelector(".message-list-create-failed-text")?.textContent).toBe(
      "Sign in to a provider to start this chat.",
    );
    expect(page.querySelector(".report-bug")).toBeNull();
    expect(page.querySelector(".ask-agent-to-fix")).toBeNull();
  });

  it("offers the agent alone, and under an ask refused by a fault its draft and a Report a bug", async () => {
    mocks.chats = [chatSnapshotFixture("chat-main")];
    mocks.mainChatId = "chat-main";
    failed("acct-1", "mngr create exited with code 3");
    mocks.sendMessage.mockRejectedValueOnce(
      Object.assign(new Error("{}"), { code: 500, response: { detail: "mngr message exited 1" } }),
    );
    const page = mountPage();
    const controls = (): string[] =>
      [...page.querySelectorAll(".message-list-create-failed :is(button, .ask-agent-failure)")].map((control) =>
        control.classList.contains("ask-agent-failure") ? "(refused ask)" : (control.textContent ?? ""),
      );
    expect(controls().slice(-2)).toEqual(["Remove this chat", "Ask an agent to fix this"]);

    page.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.click();
    await flushAsync();
    m.redraw.sync();

    expect(controls().slice(-4)).toEqual([
      "Ask an agent to fix this",
      "(refused ask)",
      "Draft it in a chat",
      "Report a bug",
    ]);
  });

  it("offers no Report a bug where the shell said Imbue Studio cannot open one", () => {
    shell.release();
    shell = framePageInShell(false);
    failed("acct-1", CODEX_REFUSAL, "codex_plugin_install_refused");

    const page = mountPage();

    expect(page.querySelector(".message-list-create-failed-text")).not.toBeNull();
    expect(page.querySelector(".report-bug")).toBeNull();
  });

  it("files a refused ask with the create's failure from the one Report a bug under it", async () => {
    mocks.chats = [chatSnapshotFixture("chat-main")];
    mocks.mainChatId = "chat-main";
    failed("acct-1", CODEX_REFUSAL, "codex_plugin_install_refused");
    mocks.sendMessage.mockRejectedValueOnce(
      Object.assign(new Error("{}"), { code: 500, response: { detail: "mngr message exited 1" } }),
    );
    const page = mountPage();

    page.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.click();
    await flushAsync();
    m.redraw.sync();

    const refusal = page.querySelector(".ask-agent-failure-message")?.textContent ?? "";
    expect(refusal).toContain("Couldn't ask");
    expect(page.querySelectorAll(".report-bug")).toHaveLength(1);
    page.querySelector<HTMLButtonElement>(".ask-agent-failure .report-bug")!.click();
    expect(shell.posted("shell:report-bug")).toEqual([
      {
        type: "shell:report-bug",
        message: "This chat's agent couldn't be set up. Try again, or switch to another provider.",
        details:
          `${CODEX_REFUSAL}\n\nAsking an agent to fix this failed too:\n${refusal}\n` +
          page.querySelector(".ask-agent-failure .see-details-text")?.textContent,
      },
    ]);
  });
});

describe("ChatPanel over a transcript that 404'd", () => {
  beforeEach(() => {
    mocks.proto = undefined;
    mocks.chat = undefined;
    mocks.outgoingBubbles = [];
    mocks.isConversationNotFound = true;
    mocks.isChatListReceived = true;
    mocks.loadSnapshotWithStream.mockReset();
    mocks.loadSnapshotWithStream.mockImplementation(async () => undefined);
  });

  afterEach(() => {
    mocks.loadSnapshotWithStream.mockImplementation(async () => undefined);
  });

  it("draws a chat the page has not been told about yet as an empty chat, not as one with no conversation", () => {
    // A new chat's page can load, and its transcript 404, before the chat app's list reaches it.
    mocks.isChatListReceived = false;

    const tree = mountPanel()();

    expect(renderedText(tree)).not.toContain("This chat is no longer here.");
    expect(findByClass(tree, "message-list-loading")).toBeTruthy();
  });

  it("says a chat the app does not list is no longer here, and offers a new one", () => {
    const tree = mountPanel()();

    expect(renderedText(tree)).toContain("This chat is no longer here.");
    expect(renderedText(tree)).not.toContain("Claude session");
    expect(findButton(tree, "message-list-new-chat")).toBeTruthy();
  });

  it("offers to start a listed chat whose agent is stopped and has nothing to show", async () => {
    mocks.chat = chatSnapshotFixture(AGENT_ID, { active_agent: { state: "STOPPED" } });
    const render = mountPanel();

    const tree = render();

    expect(renderedText(tree)).toContain("This chat has nothing to show yet -- its agent isn't running.");
    click(findButton(tree, "message-list-start-chat"));
    await flushAsync();
    expect(mocks.startChat).toHaveBeenCalledWith(AGENT_ID);
  });

  it("keeps a chat that has just come up empty while its transcript is reloaded", async () => {
    let finishReload: () => void = () => {};
    mocks.loadSnapshotWithStream.mockImplementation(
      () =>
        new Promise<undefined>((resolve) => {
          finishReload = () => resolve(undefined);
        }),
    );
    const render = mountPanel();
    render();
    mocks.chat = chatSnapshotFixture(AGENT_ID);
    mocks.chatsUpdatedListener?.();

    const reloading = render();

    expect(renderedText(reloading)).not.toContain("This chat has nothing to show yet.");
    mocks.isConversationNotFound = false;
    finishReload();
    await flushAsync();
    expect(renderedText(render())).not.toContain("No conversation data");
  });
});

describe("ChatPanel over a seeded chat", () => {
  beforeEach(() => {
    mocks.isConversationNotFound = false;
    mocks.isChatListReceived = true;
    mocks.fetchEvents.mockClear();
    mocks.loadSnapshotWithStream.mockClear();
    mocks.connectToStream.mockClear();
    mocks.noteLoadedArrivals.mockClear();
    mocks.chat = undefined;
    mocks.chatsUpdatedListener = null;
  });

  it("shows the seed as a transcript, read once with no stream until its first agent lands", async () => {
    seeded("awaiting_first_send");
    const render = mountPanel();

    const tree = render();
    render();

    // The transcript path, not a provisional screen: the seed segment is what the page reads.
    expect(findByClass(tree, "message-list-creating")).toBeUndefined();
    expect(findByClass(tree, "message-list-empty")).toBeTruthy();
    expect(mocks.fetchEvents).toHaveBeenCalledTimes(1);
    expect(mocks.fetchEvents).toHaveBeenCalledWith(AGENT_ID);
    // No agent, so nothing for a stream to follow: connecting one would 404 and loop on reconnects.
    expect(mocks.loadSnapshotWithStream).not.toHaveBeenCalled();
    expect(mocks.connectToStream).not.toHaveBeenCalled();

    // The first send's create in flight keeps the transcript up too.
    seeded("creating");
    expect(findByClass(render(), "message-list-creating")).toBeUndefined();

    // The agent landed: the chat is listed, and the transcript is reloaded with its stream.
    mocks.proto = null;
    mocks.chat = chatSnapshotFixture(AGENT_ID);
    expect(mocks.chatsUpdatedListener).toBeTruthy();
    mocks.chatsUpdatedListener!();
    await flushAsync();

    expect(mocks.loadSnapshotWithStream).toHaveBeenCalledTimes(1);
    expect(mocks.loadSnapshotWithStream).toHaveBeenCalledWith(AGENT_ID);
    // The first send landed before the stream existed: the placed snapshot stands its bubble down.
    expect(mocks.noteLoadedArrivals).toHaveBeenCalledWith(AGENT_ID);
    expect(mocks.loadSnapshotWithStream.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.noteLoadedArrivals.mock.invocationCallOrder[0],
    );
  });

  it("shows the messages the chat app holds for the seeded chat's agent being created, under its transcript", () => {
    seeded("creating");
    mocks.proto = { ...(mocks.proto as object), held_sends: [{ message_id: "m-1", text: "sent from the launcher" }] };

    const tree = mountPanel()();

    expect(findByClass(tree, "message-list-creating")).toBeUndefined();
    expect(findByClass(tree, "held-send")).toBeTruthy();
    expect(renderedText(tree)).toContain("sent from the launcher");
  });

  it("reports the chat on screen from each draw of its transcript, with whether the transcript has loaded", () => {
    seeded("awaiting_first_send");
    mocks.reportChatOnScreenOnce.mockClear();
    const transcript = findByClass(mountPanel()(), "transcript-scroll");
    const draw = { dom: document.createElement("main") };

    mocks.isTranscriptLoaded = false;
    (transcript!.attrs!.oncreate as (vnode: unknown) => void)(draw);
    mocks.isTranscriptLoaded = true;
    (transcript!.attrs!.onupdate as (vnode: unknown) => void)(draw);

    expect(mocks.reportChatOnScreenOnce.mock.calls).toEqual([
      [AGENT_ID, false],
      [AGENT_ID, true],
    ]);
  });

  it("shows a failed create's reason over a seeded chat like any other", () => {
    seeded("failed", "mngr create exited with code 3");
    const render = mountPanel();

    const tree = render();

    expect(findByClass(tree, "message-list-create-failed")).toBeTruthy();
    expect(detailsShown(tree)).toContain("mngr create exited with code 3");
    expect(mocks.fetchEvents).not.toHaveBeenCalled();
  });
});

describe("ChatPanel over a transcript that could not be loaded", () => {
  beforeEach(() => {
    mocks.proto = undefined;
    mocks.chat = chatSnapshotFixture(AGENT_ID);
    mocks.outgoingBubbles = [];
    mocks.isConversationNotFound = false;
    mocks.isChatListReceived = true;
  });

  afterEach(() => {
    mocks.loadState = { phase: "idle", error: null };
  });

  it("says the workspace didn't answer for a load nothing answered, with Refresh", () => {
    mocks.loadState = {
      phase: "error",
      error: describeRequestFailure(Object.assign(new Error("Request timed out"), { code: 0 }), "read"),
    };

    const tree = mountPanel()();

    expect(renderedText(findByClass(tree, "message-list-error-text")).trim()).toBe(
      "The workspace didn't answer. Try again in a moment.",
    );
    expect(findButton(tree, "message-list-reload")).toBeTruthy();
    expect(renderedText(tree)).not.toContain("Error:");
  });

  it("names what failed for a refused load and keeps the server's text behind See details", () => {
    mocks.loadState = {
      phase: "error",
      error: describeRequestFailure(
        Object.assign(new Error("{}"), { code: 500, response: { detail: "transcript file is unreadable" } }),
        "read",
      ),
    };

    const tree = mountPanel()();

    expect(renderedText(findByClass(tree, "message-list-error-text")).trim()).toBe(
      "This conversation couldn't be loaded. Try again.",
    );
    const details = flatten(tree).find((vnode) => vnode.tag === SeeDetails);
    expect(details?.attrs?.details).toContain("transcript file is unreadable");
  });
});

describe("where ChatPanel draws a chat's suggestions", () => {
  beforeEach(() => {
    mocks.proto = undefined;
    mocks.chat = chatSnapshotFixture(AGENT_ID);
    mocks.isConversationNotFound = false;
  });

  function hasComponent(node: unknown, component: unknown): boolean {
    return flatten(node).some((vnode) => vnode.tag === component);
  }

  it("ends the transcript's scroll element with the layer of open pills, and keeps the lines in the footer", () => {
    const tree = mountPanel()();
    const scroller = findByClass(tree, "transcript-scroll")!;
    const footer = findByClass(tree, "app-footer")!;
    const scrolled = scroller.children as AnyVnode[];

    expect(scrolled[scrolled.length - 1].tag).toBe(SuggestionLayer);
    expect(hasComponent(scroller.children, ChatSuggestions)).toBe(false);
    expect(hasComponent(footer.children, ChatSuggestions)).toBe(true);
    expect(hasComponent(footer.children, SuggestionLayer)).toBe(false);
  });

  it("lays the scroll element out as a column with no padding at its end, in either layout", () => {
    for (const isCompact of [false, true]) {
      const panel = ChatPanel();
      panel.oninit!({ attrs: { chatId: AGENT_ID } } as never);
      const tree = panel.view({ attrs: { chatId: AGENT_ID, isCompact } } as never);
      const attrs = findByClass(tree, "transcript-scroll")!.attrs!;
      const classes = String(attrs.className ?? attrs.class).split(" ");

      // The layer's `mt-auto` puts it at the column's bottom edge under a short transcript.
      expect(classes).toEqual(expect.arrayContaining(["flex", "flex-col", "overflow-y-auto", "*:shrink-0"]));
      expect(classes).toEqual(expect.arrayContaining(isCompact ? ["px-4", "pt-4"] : ["px-6", "pt-6"]));
      expect(classes.filter((name) => /^p[yb]?-/.test(name))).toEqual([]);
    }
  });

  it("hands the scroll engine the layer's element, and null once the layer is gone", () => {
    const tree = mountPanel()();
    const scrolled = findByClass(tree, "transcript-scroll")!.children as AnyVnode[];
    const onElement = scrolled[scrolled.length - 1].attrs!.onElement as (element: HTMLElement | null) => void;
    const element = document.createElement("div");

    expect(mocks.engineConfig?.getEndOverlayEl?.()).toBeNull();
    onElement(element);
    expect(mocks.engineConfig?.getEndOverlayEl?.()).toBe(element);
    onElement(null);
    expect(mocks.engineConfig?.getEndOverlayEl?.()).toBeNull();
  });
});

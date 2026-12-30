/**
 * The chat pages' live chat state: the chat list (each with its active agent's activity, model
 * choice and queued messages) and the provisional chats (minted here, not agents yet), as the
 * chat app pushes them over its own WebSocket (``/api/ws``).
 */

import m from "mithril";
import { getClientId } from "@imbue/workspace-ui/src/models/ClientIdentity";
import { apiUrl, wsUrl } from "@imbue/workspace-ui/src/base-path";
import { getChatKind, getTerminalOriginLabel } from "../document-meta";
import { deriveAppOrigin } from "@imbue/workspace-ui/src/origin";
import { ReconnectBackoff } from "@imbue/workspace-ui/src/models/backoff";
import { SilenceDeadline } from "./silenceDeadline";
import type { ModelChoice, ModelIdentity } from "./ModelSettings";
import type { CompactionCause, UserMessageEvent } from "./Response";
import { parseJsonMessage } from "@imbue/workspace-ui/src/models/ws-json";
import { fetchOrNotAnswered, postJson, readResponseFailure } from "@imbue/workspace-ui/src/models/http";
import type { RequestKind } from "@imbue/workspace-ui/src/models/failure";
import { loadAccounts } from "./Providers";
import { rereadChatSettings } from "./ChatSettings";

/** The tool call a chat's agent is running (the backend's ``RunningToolCall``): the latest call of its current turn
 *  with no result yet, in its own conversation. */
export interface RunningToolCall {
  tool_call_id: string;
  // The caption its harness's parser gave it, or null for none.
  caption_label: string | null;
}

/** A usage-limit retry the user armed (the backend's ``ArmedLimitRetry``): which failure of which agent, and when
 *  its limit resets (ISO 8601). */
export interface LimitRetry {
  agent_id: string;
  failed_event_id: string;
  resets_at: string;
}

/** The agent-level facts about a chat's active agent that the pages render (the backend's
 *  ``ActiveAgentSnapshot``). */
export interface ActiveAgent {
  agent_id: string;
  // The agent's mngr name: what its tmux session is addressed by.
  name: string;
  // The agent's harness ("claude", "codex", ...). Used only as a lookup key into the
  // per-harness catalog (GET /api/harnesses).
  harness: string;
  // The account the agent is bound to (its ``account`` label), or null for one from before accounts.
  account_id: string | null;
  // The agent's mngr lifecycle state.
  state: string;
  // THINKING/TOOL_RUNNING/COMPACTING/IDLE, or null when the chat app has no activity tracking for it.
  activity_state: string | null;
  // Who started the compaction while ``activity_state`` is COMPACTING; null otherwise, or when the
  // chat app cannot tell.
  compaction_cause: CompactionCause | null;
  // The tool call the agent is running while ``activity_state`` is TOOL_RUNNING; null otherwise.
  running_tool_call: RunningToolCall | null;
  // The live model/effort/fast selection plus the catalog option it matched. Null when no
  // model resolution is available.
  model_choice: ModelChoice | null;
  // Full snapshot of the messages currently parked in the harness queue, in enqueue order.
  // Replaced wholesale on each push; the frontend holds no queued state of its own.
  queued_messages: QueuedMessage[];
  // Backend-computed shoulder-tap availability: true iff something is queued AND no send is in
  // flight.
  shoulder_tap_available: boolean;
  // A send is in flight and waiting for the agent to come up: the Connecting sub-state of
  // Sending, shown on the status row at the end of the transcript.
  is_connecting: boolean;
  // The connecting send is starting the agent from stopped (an older chat left idle), not waiting on
  // one already starting: the status row says "Waking up" rather than "Connecting".
  is_waking_up: boolean;
  // The account was signed in again and the chat app is restarting the agent to send it the
  // message its sign-in failure refused, if any: the page offers no send of its own meanwhile.
  is_resending_after_sign_in: boolean;
  // The retry the user armed on this agent's usage-limit failure: the chat app sends the messages the limit
  // refused once it resets, and keeps reporting the retry until that send is over. Null when none is armed.
  limit_retry: LimitRetry | null;
  // The agent will resume on its own: a turn is in flight, or a background task is pending.
  is_busy: boolean;
  // The background tasks the chat waits on, oldest first. Rendered as given.
  background_tasks: BackgroundTask[];
  // The agent's process died mid-turn and nothing has reached it since: the page offers to resume it.
  is_interrupted: boolean;
}

/** Who recorded a background task: the workspace's runner (``run_in_background.py``), which outlives the agent and
 *  reports how its command ended to the chat, or the harness's own task list, whose tasks end with the agent's
 *  process, unreported. */
export type BackgroundTaskSource = "run_in_background" | "harness";

/** One background task a chat waits on (the backend's ``BackgroundTaskSnapshot``): a command the agent
 *  started whose completion will start its next turn. */
export interface BackgroundTask {
  id: string;
  source: BackgroundTaskSource;
  // The harness that recorded a "harness" task ("claude", ...); empty for the runner's.
  harness: string;
  // The harness's type for a "harness" task; empty for the runner's.
  kind: string;
  description: string;
  // When it started (ISO 8601, UTC); for a "harness" task, when its turn-end hook first recorded it, at the
  // end of the turn that started it.
  started_at: string;
}

/** A handoff runs draining, summarizing, switching; a rebind runs draining, restarting; both can end failed. */
export type HandoffPhase = "draining" | "summarizing" | "switching" | "restarting" | "failed";

/** What a converging chat is doing: moving to another harness on a new agent, or changing account in place. */
export type TransitionKind = "handoff" | "rebind";

/** The render decision a not-yet-delivered message's text would get in the transcript (a
 *  user_message's fields of the same names; the backend's ``DisplayDecisionFields``); null for a
 *  plain message. */
export interface DisplayDecision {
  display?: UserMessageEvent["display"] | null;
  display_label?: string | null;
  display_body?: string | null;
  resolution?: UserMessageEvent["resolution"] | null;
  display_details?: string | null;
}

/** Who sent a message not on the transcript yet, joined from the chat's author annotations as its turn's will
 *  be (a user_message's fields of the same names; the backend's ``MessageAuthorFields``); null for an
 *  unattributed one, which is the owner's. */
export interface MessageAuthor {
  author?: string | null;
  author_name?: string | null;
}

/** One message the chat app holds while the chat switches or is still being created (the backend's
 *  ``HeldSendSnapshot``). Rendered from the backend's record until it lands in the transcript. */
export interface HeldSend extends DisplayDecision, MessageAuthor {
  // The send-time message_id (contract A4); the page's own bubble for the same send carries it too.
  message_id: string;
  text: string;
  // Whether the switch has delivered it, so its turn may already be in the transcript or the agent's queue. False
  // for a provisional chat's held sends; absent from an older backend's snapshot.
  is_delivered?: boolean;
}

/** The in-progress switch a chat carries while it converges: a handoff or a rebind (spec 5, 6). */
export interface HandoffState {
  kind: TransitionKind;
  phase: HandoffPhase;
  // When the switch was confirmed (ISO 8601): a summary request on the transcript from before it
  // belongs to an earlier switch that was called off, not to this one.
  started_at: string;
  target_lane: string;
  target_account_id: string;
  // The harness the chat is moving to (a rebind keeps its own), for the phase text.
  target_harness: string;
  // What the phase text names the destination by: the harness for a handoff, the account for a rebind.
  target_label: string;
  // The messages sent during the switch, the confirming one first, those it has already delivered
  // included until it is done.
  held_sends: HeldSend[];
  // The model the chat runs on once the switch lands, applied on the far side of the restart or
  // the create; null when none was picked. Read by a page that has no armed switch of its own to
  // name it -- one reloaded mid-switch -- since the pushed live choice does not carry it yet.
  model_pick: ModelIdentity | null;
  // Why the switch failed, in the failed phase; null otherwise.
  error: string | null;
  // Which step failed, in the failed phase: the agent's start, or the model picked for it.
  failed_step: "start" | "model" | null;
  // Whether the chat had no user turn to carry over, so the switch only starts it on the target: no handoff to show.
  is_fresh_start: boolean;
  // A handoff whose successor is already the chat's agent, with only the prompt and the held sends left to
  // deliver: the page shows that agent as it shows any, and its Stop waits for the delivery on the server.
  has_landed: boolean;
}

/** Whether the switch can still be called off: a handoff only until the old agent is stopped (spec 5.6);
 *  a rebind never, since the agent restarts as soon as the switch is confirmed (spec 6). */
export function isHandoffCancellable(handoff: HandoffState): boolean {
  return handoff.kind === "handoff" && (handoff.phase === "draining" || handoff.phase === "summarizing");
}

/** A message delivered by sending it a second time (the backend's ``ResentSendSnapshot``). */
export interface ResentSend {
  text: string;
  sent_after: number;
  closed_at: number | null;
}

/** What a chat is (the backend's ``ChatKind``): a conversation with an agent, or a room, a message log among the
 *  workspace's people whose agent is the room's reader (the multiplayer spec, section 7.3). */
export type ChatKind = "agent" | "room";

/** One chat as the pages see it (the backend's ``ChatSnapshot``, one entry of ``chats_updated``). */
export interface ChatSnapshot {
  chat_id: string;
  kind: ChatKind;
  // The name the user sees: the ``display_name`` label, else the mngr name.
  title: string;
  // The chat's canonical mngr name, the only way to address it by name.
  name: string;
  // The mngr ``project`` label: the project this chat was created in, which mngr propagates to
  // the agent's own children. Null when the agent carries no label.
  project: string | null;
  // The chat's status: the `ChatStatus` value the `chats_updated` snapshot carries.
  status: string;
  // The active agent's mngr labels.
  labels: Record<string, string>;
  // Every agent of the chat, in order; the last is the active one.
  agent_ids: string[];
  // Null while the chat is not converging on a new agent.
  handoff: HandoffState | null;
  active_agent: ActiveAgent;
  // Epoch seconds of the chat's most recent message from the UI; null when it has never been messaged.
  last_messaged_at: number | null;
  // Epoch seconds of the later of that message and its agent's most recent finished turn; null when neither has
  // happened. The chat root's list orders on it and shows it.
  last_active_at: number | null;
  // The backend's ``ResentSendSnapshot``s, oldest first (see ResentSends.ts).
  resent_sends?: ResentSend[];
  /** The chats a mention from this room sent to and has not heard back from: the room's row shows a working dot
   *  while one of them works (section 7.4). Empty for an agent chat. */
  awaiting_chat_ids: string[];
  /** Who has written in the chat (people and visiting agents, never the workspace agent), each once, in order of
   *  first message: the row shows their pictures when there are two or more (section 5.4). Absent from an older
   *  backend's snapshot. */
  participants?: string[];
}

/** One message currently parked in an agent's harness queue (the wire shape of the backend
 *  ``QueuedMessageState``). The frontend keys the bubble on ``queued_id`` and never derives or
 *  reconciles these. */
export interface QueuedMessage extends DisplayDecision, MessageAuthor {
  queued_id: string;
  content: string;
  timestamp: string;
  // True while the backend is actively delivering this chip (a codex shoulder-tap's
  // interrupt+resend, or a Claude message still queued when the reply landed): it renders as an
  // ordinary send's bubble rather than as a plain queued chip.
  is_sending?: boolean;
}

/** Where a chat that is not an agent yet stands (the backend's ``ProvisionalChatPhase``). */
export type ProvisionalChatPhase = "awaiting_first_send" | "creating" | "failed";

/** A chat the app minted but mngr does not know yet: the backend's ``ProvisionalChat`` as its
 *  ``ProvisionalChatAsShown`` sends it, its held sends as the page draws them. */
export interface ProvisionalChat {
  chat_id: string;
  name: string;
  // The account it launches on; empty while it waits for one.
  account_id: string;
  // What it launches as: an agent chat, or a room.
  kind: ChatKind;
  phase: ProvisionalChatPhase;
  // The first message the chat sends once it launches: what its create or its launch brought. Empty for none, as
  // for a chat awaiting its first send and for one launched with nothing to say.
  message: string;
  // Why the create failed, in the failed phase.
  error: string | null;
  // Whether the chat has a seed segment to show while it is created: turns written before any agent
  // joined it (the Imbue Studio app's onboarding, or the main chat the app opens on an update). Its page
  // keeps the transcript and the composer up through the create rather than the provisional screens.
  is_seeded: boolean;
  // The messages sent while it is created, in order, which the chat app delivers once the agent lands
  // (and a failed create's retry delivers then).
  held_sends: HeldSend[];
  // The model chosen for it; null for its harness's default.
  model_pick: ModelIdentity | null;
}

type WsEvent =
  | {
      type: "chats_updated";
      chats: ChatSnapshot[];
      main_chat_id: string | null;
      is_first_conversation_pending?: boolean;
      is_tour_asked_by_first_conversation?: boolean;
    }
  | { type: "mentions_updated" }
  | ({ type: "provisional_chat_created" } & ProvisionalChat)
  | {
      type: "provisional_chat_completed";
      chat_id: string;
      success: boolean;
      error: string | null;
      // A discard's: the messages the chat held, dropped with it. Absent from any other completion.
      held_sends?: HeldSend[];
    }
  | { type: "accounts_updated" }
  // The answer to a ``ping``.
  | { type: "pong" }
  | { type: "settings_updated" }
  | { type: "suggestions_updated"; chat_id: string }
  | { type: "held_send_failed"; chat_id: string; message_id: string; detail: string; kind: string };

/** Notified when a message the chat app held while its agent came up never reached the agent: the chat, the message's
 *  send-time id, why (in the harness's words when it gave any) and mngr's classification of it. */
export type HeldSendFailedListener = (chatId: string, messageId: string, detail: string, kind: string) => void;

/** Notified when the chat app says a chat's stored next-step suggestions were replaced or removed. */
export type SuggestionsUpdatedListener = (chatId: string) => void;

/** A send refused because its chat never became an agent (its create failed, or it was closed first): there is no
 *  agent behind it to retry or restart. */
export class ChatNotStartedError extends Error {}

export type ChatsUpdatedListener = (chats: ChatSnapshot[]) => void;
/**
 * Notified when a chat's active agent's ``activity_state`` changes between two consecutive
 * ``chats_updated`` snapshots. ``previous`` is ``null`` when the chat had no prior tracked
 * state (it just appeared, or its state was untracked).
 */
export type ChatActivityListener = (chatId: string, previous: string | null, current: string | null) => void;
/**
 * Notified when a chat runs on a different agent than in the previous ``chats_updated`` snapshot
 * (a handoff completed). Per-agent state a view holds (an optimistic model pick) is stale then.
 */
export type ChatActiveAgentListener = (chatId: string, previousAgentId: string, currentAgentId: string) => void;

/** A chat deleted before its agent landed, with the messages the chat app was holding for it, dropped with it, in the
 *  order they were held. */
export interface DiscardedChat {
  chat_id: string;
  held_sends: readonly HeldSend[];
}

/** Told when a chat that was not yet an agent is discarded: by the chat app's discard (live, or replayed to a page that
 *  connects after it), or, for a record a reconnect's replay no longer carries at all, from that record. */
export type ProvisionalChatDiscardedListener = (discarded: DiscardedChat) => void;

let chats: ChatSnapshot[] = [];
// The workspace's main chat (the backend's ``main_chat.py``): listed first, and where a text with no chat of its
// own goes. It can be a chat that is still provisional. Null while the workspace has no chat to take it.
let mainChatId: string | null = null;
// Whether a first-run chat among them is still following its tree (the backend's ``first_run_tree.py``), which the
// chat root passes on to the shell.
let firstConversationPending = false;
// Whether that conversation ended asking to see what Studio can do, which the root passes on beside it.
let firstConversationTourAsked = false;
// The JSON of the last chats_updated payload, to skip redundant identical pushes.
let lastChatsSerialized = "";
let provisionalChats: ProvisionalChat[] = [];
// Whether the chat app has sent its chat list at least once: before that, a chat the page names
// may simply not be known here yet.
let isChatListReceived = false;
// The ids of the provisional chats a (re)connect's replay has carried so far, while the replay
// is in flight: from the socket opening to the chat list that ends it. Null otherwise.
let replayedProvisionalIds: Set<string> | null = null;
// Who is waiting for a provisional chat to become an agent (a send typed while it was being
// created), settled by the push that registers it or the one that fails it.
const registrationWaiters = new Map<string, { resolve: () => void; reject: (error: Error) => void }[]>();
// The chats whose launch this page posted and has not yet seen move past awaiting its first send: the backend
// refuses a second launch of a chat it is already creating, so a send typed in the meantime waits for the chat
// to land and goes to it then, as a send into any creating chat does.
const launchesInFlight = new Set<string>();
let chatsUpdatedListeners: ChatsUpdatedListener[] = [];
let mentionsUpdatedListeners: (() => void)[] = [];
const heldSendFailedListeners: HeldSendFailedListener[] = [];
let suggestionsUpdatedListeners: SuggestionsUpdatedListener[] = [];
let chatActivityListeners: ChatActivityListener[] = [];
let chatActiveAgentListeners: ChatActiveAgentListener[] = [];
const provisionalChatDiscardedListeners: ProvisionalChatDiscardedListener[] = [];
let ws: WebSocket | null = null;
// Whether the socket has opened before, so an open is a reconnect.
let hasConnectedBefore = false;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let connected = false;

const reconnectBackoff = new ReconnectBackoff();
/** How long a socket has to open: one started as a phone changes networks can hang for minutes. */
const SOCKET_OPEN_DEADLINE_MS = 10_000;
/** How long the open socket has to answer a page back in sight; the server reads its pings about once a second. */
const PONG_DEADLINE_MS = 4000;
const socketDeadline = new SilenceDeadline(() => {
  console.warn("[chat-ws] no answer from the socket: replacing it");
  dropSocket();
  connect();
});

/** Let go of the socket without waiting for its close, which a dead connection can take minutes to report. */
function dropSocket(): void {
  socketDeadline.clear();
  if (ws === null) return;
  ws.onopen = null;
  ws.onmessage = null;
  ws.onclose = null;
  ws.onerror = null;
  ws.close();
  ws = null;
  connected = false;
}

/** The page is back in sight, and a phone closes a page's connections while it is away: make the socket live now,
 *  reopening one that is not open and asking an open one to answer, since a dead one can still read as open. */
function reviveSocket(): void {
  reconnectBackoff.resume();
  if (ws !== null && connected) {
    ws.send(JSON.stringify({ type: "ping" }));
    socketDeadline.expectWithin(PONG_DEADLINE_MS);
    return;
  }
  if (reconnectTimer !== null) clearTimeout(reconnectTimer);
  reconnectTimer = null;
  dropSocket();
  connect();
}

function connect(): void {
  if (ws !== null) return;
  const url = wsUrl("/api/ws");
  console.info(`[chat-ws] connecting to ${url}`);
  ws = new WebSocket(url);
  socketDeadline.expectWithin(SOCKET_OPEN_DEADLINE_MS);

  ws.onopen = () => {
    connected = true;
    socketDeadline.clear();
    console.info("[chat-ws] connected");
    reconnectBackoff.reset();
    // A change to the account list, to the settings, or to someone's pending mentions, while the socket was down
    // was pushed to no one.
    if (hasConnectedBefore) {
      rereadAccounts();
      rereadChatSettings();
      notifyMentionsUpdated();
    }
    hasConnectedBefore = true;
    // The app replays what it holds (its provisional chats, then its chat list) on every
    // connection; the list ends the replay and must be handled even when nothing changed.
    replayedProvisionalIds = new Set();
    lastChatsSerialized = "";
    m.redraw();
  };

  ws.onmessage = (event: MessageEvent) => {
    const data = parseJsonMessage<WsEvent>(event.data as string);
    if (data === null) return;
    handleEvent(data);
    m.redraw();
  };

  ws.onclose = (event: CloseEvent) => {
    console.warn(
      `[chat-ws] closed (code=${event.code} reason=${JSON.stringify(event.reason)} wasClean=${event.wasClean})`,
    );
    ws = null;
    connected = false;
    socketDeadline.clear();
    scheduleReconnect();
    m.redraw();
  };

  ws.onerror = () => {
    console.warn("[chat-ws] socket error");
    ws?.close();
  };
}

function scheduleReconnect(): void {
  if (reconnectTimer !== null) return;
  const delayMs = reconnectBackoff.nextDelay();
  console.info(`[chat-ws] reconnecting in ${delayMs}ms`);
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, delayMs);
}

/** Tell the pages someone's pending mentions changed, so each reads its own again. */
function notifyMentionsUpdated(): void {
  for (const listener of mentionsUpdatedListeners) {
    listener();
  }
}

/** Read the account list again because it changed outside this page (a sign-in or a removal in another chat or
 *  window), so a chat whose account was removed shows it at once; a failed read keeps the list read before. */
function rereadAccounts(): void {
  loadAccounts().then(
    () => m.redraw(),
    (error: unknown) => console.warn("[chat-ws] could not re-read the account list", error),
  );
}

function handleEvent(event: WsEvent): void {
  switch (event.type) {
    case "accounts_updated":
      rereadAccounts();
      break;
    case "settings_updated":
      rereadChatSettings();
      break;
    case "suggestions_updated":
      for (const listener of suggestionsUpdatedListeners) listener(event.chat_id);
      break;
    case "mentions_updated":
      notifyMentionsUpdated();
      break;
    case "pong":
      // Only the answer counts: a message that arrived before the page slept can be handed over after the return.
      socketDeadline.clear();
      break;
    case "held_send_failed":
      for (const listener of heldSendFailedListeners) {
        listener(event.chat_id, event.message_id, event.detail, event.kind);
      }
      break;
    case "chats_updated": {
      isChatListReceived = true;
      // The backend can broadcast the same snapshot many times during a turn (transcript
      // churn), and a redraw on each identical push makes the model bar visibly flicker.
      const isFirstConversationPending = event.is_first_conversation_pending === true;
      const isTourAsked = event.is_tour_asked_by_first_conversation === true;
      const serialized = JSON.stringify([event.chats, event.main_chat_id, isFirstConversationPending, isTourAsked]);
      if (serialized === lastChatsSerialized) break;
      lastChatsSerialized = serialized;
      mainChatId = event.main_chat_id;
      firstConversationPending = isFirstConversationPending;
      firstConversationTourAsked = isTourAsked;
      // Diff against the outgoing snapshot (still in `chats` here) so per-chat activity
      // transitions can be reported before replacing it.
      const previousActivityById = new Map(chats.map((c) => [c.chat_id, c.active_agent.activity_state]));
      const previousAgentIdById = new Map(chats.map((c) => [c.chat_id, c.active_agent.agent_id]));
      chats = event.chats;
      // A provisional chat the list now names is an agent, whatever order the pushes came in.
      const registeredIds = new Set(chats.map((c) => c.chat_id));
      provisionalChats = provisionalChats.filter((p) => !registeredIds.has(p.chat_id));
      for (const chatId of registeredIds) settleRegistration(chatId, null);
      if (replayedProvisionalIds !== null) {
        // The list ends a (re)connect's replay. A record the app neither replayed nor replayed a
        // discard of is one it forgot (it restarted while the create ran), so no push is coming for
        // it: the record goes as a discarded one, its own held list standing in for the one the app
        // no longer has, and a send waiting on it proceeds to report the backend's refusal.
        const replayed = replayedProvisionalIds;
        replayedProvisionalIds = null;
        const vanished = provisionalChats.filter((p) => !replayed.has(p.chat_id));
        provisionalChats = provisionalChats.filter((p) => replayed.has(p.chat_id));
        for (const chatId of [...registrationWaiters.keys()]) {
          if (getProvisionalChat(chatId) === undefined) settleRegistration(chatId, null);
        }
        for (const discarded of vanished) {
          for (const listener of provisionalChatDiscardedListeners) {
            listener({ chat_id: discarded.chat_id, held_sends: discarded.held_sends });
          }
        }
      }
      for (const listener of chatsUpdatedListeners) {
        listener(getChats());
      }
      for (const chat of chats) {
        const current = chat.active_agent.activity_state;
        const previous = previousActivityById.get(chat.chat_id) ?? null;
        if (previous !== current) {
          for (const listener of chatActivityListeners) {
            listener(chat.chat_id, previous, current);
          }
        }
        const previousAgentId = previousAgentIdById.get(chat.chat_id);
        if (previousAgentId !== undefined && previousAgentId !== chat.active_agent.agent_id) {
          for (const listener of chatActiveAgentListeners) {
            listener(chat.chat_id, previousAgentId, chat.active_agent.agent_id);
          }
        }
      }
      break;
    }
    case "provisional_chat_created": {
      // Also how a chat moves between phases (a seeded chat launched, a failed one retried):
      // the backend pushes the whole record again. A reconnect replays every provisional chat
      // this way too, so a failed record seen here settles a send held for it as the
      // completion message would have.
      const { type: _type, ...provisional } = event;
      provisionalChats = [...provisionalChats.filter((p) => p.chat_id !== provisional.chat_id), provisional];
      replayedProvisionalIds?.add(provisional.chat_id);
      if (provisional.phase !== "awaiting_first_send") launchesInFlight.delete(provisional.chat_id);
      if (provisional.phase === "failed") {
        settleRegistration(
          provisional.chat_id,
          new ChatNotStartedError(provisional.error ?? "The chat could not be started"),
        );
      }
      break;
    }
    case "provisional_chat_completed":
      launchesInFlight.delete(event.chat_id);
      if (event.success) {
        // The chat itself arrives on the chats_updated push, which is what settles waiters.
        provisionalChats = provisionalChats.filter((p) => p.chat_id !== event.chat_id);
      } else if (event.error === null) {
        // Discarded before it launched: gone, with nothing to show.
        provisionalChats = provisionalChats.filter((p) => p.chat_id !== event.chat_id);
        settleRegistration(event.chat_id, new ChatNotStartedError("The chat was closed before it started"));
        const heldSends = event.held_sends;
        if (heldSends !== undefined) {
          for (const listener of provisionalChatDiscardedListeners)
            listener({ chat_id: event.chat_id, held_sends: heldSends });
        }
      } else {
        const error = event.error;
        provisionalChats = provisionalChats.map((p) =>
          p.chat_id === event.chat_id ? { ...p, phase: "failed", error } : p,
        );
        settleRegistration(event.chat_id, new ChatNotStartedError(error));
      }
      break;
  }
}

function settleRegistration(chatId: string, error: Error | null): void {
  const waiters = registrationWaiters.get(chatId);
  if (waiters === undefined) return;
  registrationWaiters.delete(chatId);
  for (const waiter of waiters) {
    if (error === null) waiter.resolve();
    else waiter.reject(error);
  }
}

/**
 * Resolves once ``chatId`` is a chat the app lists: at once for one it already lists, and
 * for a chat still being created when its create lands. Rejects, with the reason, when the
 * create fails or the chat is discarded first -- at once for a chat whose create has already
 * failed, since nothing but a retry could ever land it. What a send typed into a chat that
 * does not exist yet waits on.
 *
 * A chat the app neither lists nor holds a provisional record for (destroyed while its page
 * was open, a stale URL) resolves at once too: no push is coming that could settle it, and the
 * send itself reports the backend's refusal. A held send is released the same way when a
 * reconnect's replay turns out not to carry the chat's record any more.
 */
/**
 * Refuse a send to a chat whose create has failed, with the reason its page shows: it takes no sends until
 * its Try again starts it again. Any other chat's send goes to the send route, which holds one for a chat
 * still being created until the agent lands, so the message is the chat app's to keep from then on.
 */
export function refuseSendToFailedChat(chatId: string): void {
  const provisional = getProvisionalChat(chatId);
  if (getChatById(chatId) === undefined && provisional?.phase === "failed") {
    throw new ChatNotStartedError(provisional.error ?? "The chat could not be started");
  }
}

export function whenChatRegistered(chatId: string): Promise<void> {
  const provisional = getProvisionalChat(chatId);
  if (getChatById(chatId) !== undefined || provisional === undefined) return Promise.resolve();
  if (provisional.phase === "failed") {
    return Promise.reject(new ChatNotStartedError(provisional.error ?? "The chat could not be started"));
  }
  return new Promise((resolve, reject) => {
    const waiters = registrationWaiters.get(chatId) ?? [];
    waiters.push({ resolve, reject });
    registrationWaiters.set(chatId, waiters);
  });
}

export function initChats(): void {
  connect();
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") reviveSocket();
  });
}

export function isConnected(): boolean {
  return connected;
}

/** Whether the chat app has sent its chat list yet; until it has, a chat missing from it is unknown, not gone. */
export function hasReceivedChatList(): boolean {
  return isChatListReceived;
}

/** Every chat the app lists: the backend keeps the workspace's services-only "primary" agent
 *  out of the snapshots it pushes, so nothing here needs filtering. */
export function getChats(): ChatSnapshot[] {
  return chats;
}

export function getMainChatId(): string | null {
  return mainChatId;
}

/** Whether the workspace's first conversation is still following its tree, as the last chat list said. */
export function isFirstConversationPending(): boolean {
  return firstConversationPending;
}

/** Whether the workspace's first conversation ended asking to see what Studio can do, as the last chat list said. */
export function isTourAskedByFirstConversation(): boolean {
  return firstConversationTourAsked;
}

export function getChatById(chatId: string): ChatSnapshot | undefined {
  return chats.find((c) => c.chat_id === chatId);
}

/** The full snapshot of the messages queued on the chat's active agent, in enqueue order. */
export function getQueuedMessagesForChat(chatId: string): QueuedMessage[] {
  return getChatById(chatId)?.active_agent.queued_messages ?? [];
}

/** Whether the shoulder-tap is available for this chat, per the backend. */
export function getShoulderTapAvailableForChat(chatId: string): boolean {
  return getChatById(chatId)?.active_agent.shoulder_tap_available === true;
}

/** Whether ``chatId`` is a room: the list says so, or, before the list has arrived, the page's own document does. */
export function isRoomChat(chatId: string): boolean {
  const listed = getChatById(chatId);
  if (listed !== undefined) return listed.kind === "room";
  return getChatKind() === "room";
}

/** Notified when someone's pending mentions changed, so a page reads its own again. */
export function addMentionsUpdatedListener(listener: () => void): void {
  mentionsUpdatedListeners.push(listener);
}

export function removeMentionsUpdatedListener(listener: () => void): void {
  mentionsUpdatedListeners = mentionsUpdatedListeners.filter((entry) => entry !== listener);
}

export function addHeldSendFailedListener(listener: HeldSendFailedListener): void {
  heldSendFailedListeners.push(listener);
}

export function addSuggestionsUpdatedListener(listener: SuggestionsUpdatedListener): void {
  suggestionsUpdatedListeners.push(listener);
}

export function removeSuggestionsUpdatedListener(listener: SuggestionsUpdatedListener): void {
  suggestionsUpdatedListeners = suggestionsUpdatedListeners.filter((entry) => entry !== listener);
}

/** Every chat the app has minted that is not an agent yet, for the root's list. */
export function getProvisionalChats(): ProvisionalChat[] {
  return provisionalChats;
}

/** The provisional record of ``chatId``, while the app lists it as one. */
export function getProvisionalChat(chatId: string): ProvisionalChat | undefined {
  return provisionalChats.find((p) => p.chat_id === chatId);
}

export function addChatsUpdatedListener(listener: ChatsUpdatedListener): void {
  chatsUpdatedListeners.push(listener);
}

export function removeChatsUpdatedListener(listener: ChatsUpdatedListener): void {
  chatsUpdatedListeners = chatsUpdatedListeners.filter((l) => l !== listener);
}

export function addChatActivityListener(listener: ChatActivityListener): void {
  chatActivityListeners.push(listener);
}

export function removeChatActivityListener(listener: ChatActivityListener): void {
  chatActivityListeners = chatActivityListeners.filter((l) => l !== listener);
}

export function addProvisionalChatDiscardedListener(listener: ProvisionalChatDiscardedListener): void {
  provisionalChatDiscardedListeners.push(listener);
}

export function addActiveAgentChangedListener(listener: ChatActiveAgentListener): void {
  chatActiveAgentListeners.push(listener);
}

export function removeActiveAgentChangedListener(listener: ChatActiveAgentListener): void {
  chatActiveAgentListeners = chatActiveAgentListeners.filter((l) => l !== listener);
}

/** The terminal app's origin, where the chat's terminal back face is served from: derived
 *  from the label the chat app read out of the registry into the page. */
export function getTerminalUrl(): string {
  return deriveAppOrigin(getTerminalOriginLabel() || "terminal");
}

/** The argument the terminal app's dispatch reads as "attach as a viewer" (its ``VIEWER_ARGUMENT``, pinned here):
 *  read-only, and never the client tmux sizes the window by (the multiplayer spec, section 8.3). */
const TERMINAL_VIEWER_ARGUMENT = "view";

/** Build the iframe URL that attaches a terminal to ``agentName``'s tmux session (the ambient one when the chat
 *  has no agent in the list yet). The terminal app's dispatch takes the URL's ``arg`` values in order: a placeholder
 *  ("_", which lands in ``$0``), the dispatch key ("agent"), the agent name (empty for the ambient session, so the
 *  next argument keeps its place), then the viewer argument while the shell says the chat's window is being looked
 *  at on somebody else's desktop.
 *
 *  Only the back face of that agent's chat attaches one: two live ttyd clients on one tmux
 *  window keep resizing it out from under each other. */
export function buildAgentTerminalUrl(agentName: string | null, isViewing: boolean): string {
  const baseUrl = getTerminalUrl();
  const separator = baseUrl.includes("?") ? "&" : "?";
  const dispatchArguments = ["_", "agent", agentName ?? "", ...(isViewing ? [TERMINAL_VIEWER_ARGUMENT] : [])];
  return `${baseUrl}${separator}${dispatchArguments.map((value) => `arg=${encodeURIComponent(value)}`).join("&")}`;
}

/** A freshly-created chat's identity: its id and its name pair. */
export interface CreatedChat {
  chatId: string;
  name: string;
  displayName: string;
}

/**
 * Start a chat, returning the id it will be known by and its name pair.
 *
 * The create returns as soon as the chat has an id: its agent is still starting (the chat
 * shows up as provisional until mngr registers it). The display name is minted server-side.
 * ``projectId`` becomes the agent's ``project`` label and is empty for a chat started outside
 * any project; ``message`` is the chat's first message, sent once it runs (empty sends none).
 * Always an agent chat: a room starts from a chat awaiting its first send (``launchChat``).
 * ``clientId`` names the browser a person asked for the chat from (the New chat button, or "Start a new chat" in
 * the switch dialog), which is how the chat app tells such a chat from one a script made; empty for a create
 * nobody pressed a button for.
 * Throws an ``HttpError`` on a refusal (its ``failure.kind`` says when the account is the reason) or no answer.
 */
export function createChat(
  projectId: string,
  accountId: string = "",
  message: string = "",
  pick: ModelIdentity | null = null,
  clientId: string = "",
): Promise<CreatedChat> {
  // No harness: the account decides it. An empty account_id takes the most recently used account.
  const body = { project_id: projectId, account_id: accountId, message, model: pick };
  return postCreateChat(clientId === "" ? body : { ...body, client_id: clientId });
}

/** The chat a chat list with none to show opens on: one waiting for its first send, which launches it on the
 *  selected account. Nothing is created until then, and a list asking while another waits gets that one. */
export async function awaitingChatForEmptyList(): Promise<string> {
  const data = await postJson<{ chat_id: string }>(apiUrl("/api/chats/awaiting"), {});
  return data.chat_id;
}

/** Choose the account and model a chat with no agent yet runs on: it launches on them, or takes them as its
 *  create lands. The provisional record the chat app pushes back carries the choice. */
export async function setLaunchChoice(chatId: string, accountId: string, pick: ModelIdentity | null): Promise<void> {
  await postJson<unknown>(apiUrl(`/api/chats/${encodeURIComponent(chatId)}/launch-choice`), {
    account_id: accountId,
    model: pick,
  });
}

/**
 * Launch a chat minted earlier (a seeded one awaiting its first send, or one whose create
 * failed) on ``accountId``, or as a room when ``kind`` says so: it keeps its id and name, so the
 * window showing it becomes the chat.
 */
export async function launchChat(
  chatId: string,
  accountId: string,
  message = "",
  kind: ChatKind = "agent",
): Promise<CreatedChat> {
  launchesInFlight.add(chatId);
  try {
    // A seeded chat's launch brings the user's first message; a failed create's retry has none
    // to bring, so the field is left out then.
    const body = { chat_id: chatId, account_id: accountId, kind };
    // A launch is always a person's, from this page, so it names the client it came from as the New chat
    // button's create does.
    const clientId = getClientId();
    const identified = clientId === "" ? body : { ...body, client_id: clientId };
    return await postCreateChat(message === "" ? identified : { ...identified, message });
  } catch (error) {
    // The launch did not take: the next send may launch the chat, and a send that waited on this
    // one gets the refusal back rather than waiting for a chat that is not coming.
    launchesInFlight.delete(chatId);
    settleRegistration(chatId, error instanceof Error ? error : new Error(String(error)));
    throw error;
  }
}

/** Whether this page has posted a launch of ``chatId`` that the backend has not yet reported as creating. */
export function isLaunchInFlight(chatId: string): boolean {
  return launchesInFlight.has(chatId);
}

async function postCreateChat(body: Record<string, string | ModelIdentity | null>): Promise<CreatedChat> {
  const created = await postJson<{ chat_id?: string; name?: string; display_name?: string }>(
    apiUrl("/api/chats/create"),
    body,
  );
  if (!created.chat_id) {
    throw new Error("Chat creation returned no chat id");
  }
  return {
    chatId: created.chat_id,
    name: created.name ?? "",
    displayName: created.display_name ?? created.name ?? "",
  };
}

/** A held intake as ``GET /api/chats/intakes/<token>`` answers it (the backend's ``PendingIntakeView``). */
export interface PendingIntake {
  message: string;
  isDraft: boolean;
  // Whether the root has to offer the picker over the chats before the intake can be applied.
  needsPick: boolean;
  // The chat the intake resolved to; null for a choice the user makes.
  chatId: string | null;
  // The chat's composer placeholder until its next send, focused (the multiplayer spec, section 9.2); null for none.
  hint: string | null;
}

/** What applying a held intake came to (the backend's ``IntakeApplyResponse``). */
export interface AppliedIntake {
  chatId: string;
  // Text for the chat's composer, unsent; null when nothing is drafted.
  composerText: string | null;
  // The first message of a chat awaiting its first send with no account: the root launches it with this.
  firstMessage: string | null;
  // The chat's composer placeholder until its next send, focused; null for none.
  hint: string | null;
}

/** Thrown when a token names no held intake: it was applied, dismissed, or expired. */
export class PendingIntakeGoneError extends Error {}

async function readIntakeResponse<T>(response: Response, token: string, kind: RequestKind): Promise<T> {
  if (response.status === 404) throw new PendingIntakeGoneError(`no pending intake ${token}`);
  if (!response.ok) throw await readResponseFailure(response, kind);
  return (await response.json()) as T;
}

/** The held intake a token names. Throws ``PendingIntakeGoneError`` when it is gone. */
export async function fetchPendingIntake(token: string): Promise<PendingIntake> {
  const response = await fetchOrNotAnswered(apiUrl(`/api/chats/intakes/${encodeURIComponent(token)}`), {}, "read");
  const data = await readIntakeResponse<{
    message: string;
    is_draft: boolean;
    needs_pick: boolean;
    chat_id: string | null;
    hint?: string | null;
  }>(response, token, "read");
  return {
    message: data.message,
    isDraft: data.is_draft,
    needsPick: data.needs_pick,
    chatId: data.chat_id,
    hint: data.hint ?? null,
  };
}

/** Apply a held intake, on ``chatId`` when it needed a pick; the token is consumed. Throws
 *  ``PendingIntakeGoneError`` when another apply got there first. */
export async function applyPendingIntake(token: string, chatId: string | null = null): Promise<AppliedIntake> {
  const response = await fetchOrNotAnswered(
    apiUrl(`/api/chats/intakes/${encodeURIComponent(token)}/apply`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(chatId === null ? {} : { chat_id: chatId }),
    },
    "change",
  );
  const data = await readIntakeResponse<{
    chat_id: string;
    composer_text: string | null;
    first_message: string | null;
    hint?: string | null;
  }>(response, token, "change");
  return {
    chatId: data.chat_id,
    composerText: data.composer_text,
    firstMessage: data.first_message,
    hint: data.hint ?? null,
  };
}

/** Drop a held intake unapplied (the picker was dismissed); a token already gone is fine. The dismissal never
 *  waits on this, so a failure is logged rather than thrown. */
export async function discardPendingIntake(token: string): Promise<void> {
  try {
    const response = await fetch(apiUrl(`/api/chats/intakes/${encodeURIComponent(token)}`), { method: "DELETE" });
    if (!response.ok && response.status !== 404) {
      console.warn(`Could not drop the pending intake ${token}: HTTP ${response.status}`);
    }
  } catch (error) {
    console.warn(`Could not drop the pending intake ${token}`, error);
  }
}

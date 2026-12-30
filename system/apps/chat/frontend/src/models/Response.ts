/**
 * Event store for common transcript events.
 * Replaces the LLM response model with events fetched from session files.
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { getActiveDesktopId, getClientId } from "@imbue/workspace-ui/src/models/ClientIdentity";
import { isHandoffPromptChip } from "./handoffPrompt";
import { dropOutgoingByMessageId, noteBackendArrivals } from "./OutgoingMessages";
import type { Failure } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestFailure, isUnansweredRequest } from "@imbue/workspace-ui/src/models/request-error";
import { ensureParticipantsKnowAuthors } from "./Participants";
import { framingChatRoot } from "../embedApi";
import { FILL_CHUNK_LIMIT } from "./transcriptScroll/fillPlanner";

export interface SubagentMetadata {
  agent_type: string;
  description: string;
  session_id: string;
}

export interface ToolCall {
  tool_call_id: string;
  tool_name: string;
  // Size of the tool's raw input. The input itself never rides the event (the backend's
  // payload-free wire contract): expanding the row fetches it whole via the detail
  // endpoint; this only says whether there is anything to fetch.
  input_chars: number;
  // A tk lifecycle command, stamped whole so the step progress view reads titles and
  // close summaries without fetching the input. Absent for every other call.
  tk_command?: string;
  // Human labels, computed by the harness's own parser: the tool's identity for
  // the transcript block header, and verb + target for the live activity strip.
  // They differ for claude ("Tool: Read" / "Reading foo.py") and are usually equal
  // for codex, whose header would otherwise read a useless "Tool: exec". Rendering
  // these is why no view needs to know which harness produced the event. Optional
  // only for events parsed before the labels existed.
  header_label?: string;
  caption_label?: string;
  // What the call DID, for the transcript's tool chips -- past tense, and in two
  // halves because the chip sets them in different type: `action_verb` is prose
  // ("ran", "read"), `action_target` is the machine's own text (a path, a pattern,
  // a command) and may be absent when the call acted on nothing nameable.
  action_verb?: string;
  action_target?: string;
  // The agent's OWN words for why it made this call, present only where the tool
  // records them. Never inferred, so an absent note means the chip says what the
  // call did instead of why.
  action_note?: string;
  // For a call that delegates to a sub-agent, and no other: the description and subagent_type
  // from the tool input, present as soon as the call appears so the rich card can render before
  // the subagent session is linked. subagent_metadata (with the session_id for the click-through)
  // is filled in once the linkage is resolved.
  description?: string;
  subagent_type?: string;
  subagent_metadata?: SubagentMetadata;
  // The backend's render decision for this call: "hidden" (a tk lifecycle call --
  // a structural marker consumed by the step timeline, not work to render),
  // "permission_request" (render the rich permission card), or "secret_request"
  // (render the secret card with its password inputs). Absent = normal row.
  display?: "hidden" | "permission_request" | "secret_request";
}

/**
 * Fields shared by every event, regardless of `type`. The `/events` stream is
 * the session transcript (user/assistant/tool_result); these are the only
 * transport-level fields guaranteed on all variants. tk step state (titles,
 * summaries) is carried in the transcript itself -- the lines tk prints on
 * stdout -- not in any side-channel.
 */
export interface BaseTranscriptEvent {
  timestamp: string;
  event_id: string;
  source: string;
  // message_uuid is always set for transcript events; session_id is set only
  // when the backend knows which session file an event came from, so it is
  // conditional on every variant.
  message_uuid?: string;
  session_id?: string;
  // The agent whose transcript this event came from. A chat can span several agents
  // (docs/system/blueprint/chat-agent-split), so every event names its own; absent only on
  // an event from a chat app that predates the split.
  agent_id?: string;
}

/**
 * A message from the user (or a hook/system message rendered as one).
 * session_parser only emits this event when there is real user text, so
 * `content` is always present and non-empty.
 */
export interface UserMessageEvent extends BaseTranscriptEvent {
  type: "user_message";
  role: string;
  content: string;
  // The backend's render decision (harnesses/events.DisplayKind, stamped by every
  // harness's parser off the shared detector table): how this message renders.
  // Absent = the baseline user bubble. The raw harness markers (claude's isMeta /
  // sentinel tags) never reach the wire -- the decision does.
  display?:
    | "hidden"
    | "chip"
    // A chip of the person's own doing (a bash-mode command and its output), drawn on their side.
    | "person_chip"
    | "skill_expansion"
    | "permission_resolution"
    | "secret_resolution"
    | "status"
    | "notice"
    | "prompt_with_context";
  // Chip title ("Stop hook feedback", "Background task", ...) or skill name.

  display_label?: string;
  // True for a message the agent took into the turn it was already running (the user sent
  // it while the agent worked), rather than one that started a turn. Claude's, Codex's and Pi's parsers stamp it.
  delivered_mid_turn?: boolean;
  // The body to display when a wrapper sentinel was stripped (a fleet nudge), a notice's
  // summary line, or the user's own words behind machine context (prompt_with_context: a
  // seeded chat's context block, or background-task reports flushed into the turn). On a
  // secret_resolution, the notice without the reports a harness flushed with it.
  display_body?: string;
  // permission_resolution / secret_resolution only: the verdict written onto the
  // earlier card (granted / denied / error / cloud_connections for a permission card;
  // stored / declined / superseded for a secret card). notice only: failed, for a background
  // task that did not exit cleanly.
  resolution?: "granted" | "denied" | "error" | "cloud_connections" | "stored" | "declined" | "superseded" | "failed";
  // notice only: what goes behind "See details" (a failed task's exit code or signal).
  display_details?: string;
  // permission_resolution / secret_resolution only: the resolved request's own id,
  // when the notice carries one (absent for a permission notice recorded before
  // request-id embedding shipped, which the walk instead correlates by arrival
  // order -- see turn-grouping.ts; a secret notice always carries one).
  request_id?: string;
  // The activity path's signal that no model reply follows this message (model-bar
  // traffic, framework injections). Read by the backend's own activity derivation;
  // carried on the wire for completeness.
  non_turn_tail?: boolean;
  // status (a compaction) only: who started it -- the chat's idle sweep, the user's /compact, or
  // the harness itself. Null or absent when the chat app could not tell.
  compaction_cause?: CompactionCause | null;
  // Who wrote the message when it was not the owner (the multiplayer spec, section 5.2): their
  // participant key, joined from the chat's author annotations, and the name they were called at
  // the time. Absent for the owner's turns and for every turn from before authors were kept.
  author?: string;
  author_name?: string;
}

/** Who started a compaction (the backend's ``CompactionCause``). */
export type CompactionCause = "idle" | "manual" | "native";

/** The API-error kind of a plan whose usage ran out (a 5-hour, weekly or monthly limit): unlike a
 *  rate limit it does not pass in a moment, so its card leads with the move to another provider. */
export const USAGE_LIMIT_KIND = "usage_limit";

/** The API-error kind of a conversation too long for the model to take in: another provider meets the same limit, so
 *  its card offers a new chat instead, and a compaction where the chat's agent can compact. */
export const CONTEXT_TOO_LONG_KIND = "context_too_long";

/**
 * A model turn: prose text and/or tool calls. Every field below is always
 * present in the backend's emit (`session_parser._parse_assistant_message`);
 * `text` may be empty and `tool_calls` may be empty, but the keys are always
 * there, and `stop_reason` / `usage` are present-but-nullable.
 */
export interface AssistantMessageEvent extends BaseTranscriptEvent {
  type: "assistant_message";
  model: string;
  text: string;
  tool_calls: ToolCall[];
  stop_reason: string | null;
  usage: {
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number | null;
    cache_write_tokens: number | null;
  } | null;
  // True when the harness says the credential is the problem.
  is_auth_error: boolean;
  // True when the turn failed against the model API (e.g. "API Error: 529 Overloaded",
  // "You've hit your monthly spend limit"), stamped by the backend so the frontend can
  // style it as an error. Harness-agnostic: any harness that surfaces a provider error
  // stamps these same fields.
  is_api_error: boolean;
  // The normalized error kind ("overloaded", "rate_limit", "usage_limit", ...). Null when
  // this is not an API error, and also when it is one whose kind we do not name -- so it
  // decides what the failed turn's card says, and never whether the card renders.
  api_error_kind: string | null;
  // True when the API error is the model provider's fault (a 5xx / overloaded)
  // rather than our request -- these say it isn't an Imbue Studio problem.
  is_provider_fault: boolean;
  // The provider's own message for a request it refused ("max_tokens: too large"), read by the
  // backend out of the response body the failure carried. Null when this is not an API error,
  // and when the failure carried no such message.
  api_error_message: string | null;
  // When a usage-limit error's limit lifts (ISO 8601), on a harness that states it (claude);
  // absent otherwise.
  limit_resets_at?: string;
  // True when the harness recorded READABLE reasoning for this turn (codex summaries,
  // pi thinking blocks, agy step reasoning; never claude, whose thinking is encrypted).
  // The text itself loads on demand through the detail endpoint.
  has_thinking?: boolean;
}

/**
 * The result of a single tool call, keyed back by `tool_call_id`.
 * session_parser skips emitting a tool_result with no tool_use_id, so when
 * one exists `tool_call_id` is always a non-empty string.
 */
export interface ToolResultEvent extends BaseTranscriptEvent {
  type: "tool_result";
  tool_call_id: string;
  tool_name: string;
  // Size of the raw output. The output itself never rides the event (the backend's
  // payload-free wire contract): expanding the row fetches it whole via the detail
  // endpoint; this only says whether there is anything to fetch.
  output_chars: number;
  is_error: boolean;
  // A failed call's first output line, stamped resident so failures stay glanceable
  // without a fetch. Present only when is_error and the output had a line.
  error_snippet?: string;
  // The tk decoration lines the step progress view reads (Created/Updated/tk-step, plus
  // step-id echoes), stamped resident so the view never needs the raw output.
  tk_stamp?: string;
  // The permission request a latchkey creation POST echoed on stdout, parsed whole by
  // the backend off the full output; the permission card renders from this field.
  permission_request?: Record<string, unknown>;
  // The secret request the request script echoed on stdout, parsed the same way; the
  // secret card renders from this field.
  secret_request?: Record<string, unknown>;
  // How many images the output carries, each served by the result's images route;
  // absent when it carries none.
  image_count?: number;
  // True when those images were made by image generation, rather than one the agent
  // only looked at (codex's view_image).
  is_generated_image?: boolean;
  // NEVER on the wire: only the frontend-synthesized skill-expansion results (see
  // buildToolResultsWithSkillExpansions) carry inline output.
  output?: string;
}

/** Whether a result says its call never ran: it failed with neither tk output nor an error snippet, and the
 *  backend gives a hook's or a guard's refusal neither. */
export function isRefusedResult(toolResult: ToolResultEvent | null | undefined): boolean {
  return toolResult?.is_error === true && !toolResult.tk_stamp && !toolResult.error_snippet;
}

/**
 * Every non-message marker a harness may emit. Mirrors the backend's
 * `SpecialEventKind` (harnesses/events.py); the two must be kept in step, which is what
 * turns an undeclared kind into a type error here rather than an event silently dropped.
 *
 * Turn boundaries come from codex, which records them in its rollout in real time.
 * Claude's transcript has no equivalent and emits none.
 */
export type SpecialEventKind = "turn_started" | "turn_completed" | "turn_aborted";

/**
 * A harness marker that is not a message. Nothing renders these -- they exist so the
 * event stream reflects the true transcript, and so the backend's activity derivation
 * has an authoritative signal. Declared here so the union stays exhaustive.
 */
export interface SpecialTranscriptEvent extends BaseTranscriptEvent {
  type: "special";
  kind: SpecialEventKind;
}

/** The ``source`` of the events of a seeded chat's seed segment (the backend's ``SEED_SOURCE``):
 *  turns written before any agent joined the chat. */
export const SEED_SOURCE = "seed";

/** The pseudo-harness a seed segment reads as (the backend's ``HarnessType.SEED``). */
export const SEED_HARNESS = "seed";

/** Where a recurrence of a recurring chat begins (the backend's ``RECURRENCE_START_FIELD``): its number, and when
 *  its first agent started. */
export interface RecurrenceStart {
  recurrence: number;
  // ISO 8601.
  started_at: string;
}

/**
 * The chat moved from one agent to the next (a handoff between harnesses): the chat-level
 * event the backend synthesizes between two agents' segments (`chat_transcript.py`), never
 * emitted by a harness. Rendered as a chip ("Switched from Claude to Codex") and treated as a
 * turn boundary: the next agent starts fresh.
 */
export interface AgentSwitchEvent extends BaseTranscriptEvent {
  type: "agent_switch";
  from_agent_id: string;
  to_agent_id: string;
  from_harness: string;
  to_harness: string;
  // The retiring agent's position in the chat.
  seq: number;
  // The message the user switched with, when the handoff folded it into the successor's
  // prompt: it is no event of the successor's own, so the switch carries it (with its
  // send-time id) and the page shows it as the successor's opening turn. Null when the
  // message arrived as a turn of its own (a fresh start) or there was none.
  message_id: string | null;
  message: string | null;
  // Whether the switch was a fresh start: the retiring agent had no user turn, so no summary was
  // asked for and no handoff prompt delivered. There was no handoff to show, so the page shows no
  // node for it.
  is_fresh_start: boolean;
  // Present only on the switch into the first agent of another recurrence, where the page draws a divider.
  recurrence_start?: RecurrenceStart;
}

/**
 * A single entry in the transcript event stream, discriminated by `type`.
 * Narrow on `event.type` before touching variant-specific fields.
 *
 * The first three types are the core contract: every harness emits them with the same
 * fields, which is why no view needs to know which harness produced an event. `special`
 * is the declared extension point -- a harness may emit the kinds it registers, and
 * renderers ignore them. `agent_switch` is the chat app's own: the seam between two agents.
 */
export type TranscriptEvent =
  UserMessageEvent | AssistantMessageEvent | ToolResultEvent | SpecialTranscriptEvent | AgentSwitchEvent;

// For hook compatibility
export interface ResponseItem {
  id: string;
  model: string;
  prompt: string | null;
  system: string | null;
  response: string;
  conversation_id: string;
  datetime_utc: string;
  duration_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
}

export interface EventsResponse {
  events: TranscriptEvent[];
  // Global index of the first returned event within the full transcript, and the
  // transcript's total length. Together they place the loaded window in the whole
  // conversation: the client sizes the scrollbar for `total` and derives whether
  // more history exists above (offset > 0) and below (offset + events < total).
  offset?: number;
  total?: number;
  // Part of the chat's history existed and is gone (claude deleted a session file mngr's raw copy
  // still holds), so the page says so rather than showing less without a word.
  history_missing?: boolean;
}

// Hard cap on every transcript fetch. A request that never settles (e.g. a
// proxy holding the connection through a tunnel outage) would otherwise pin
// the panel's single-fetch-at-a-time guard forever, freezing all paging until
// a full page reload. Matches the forwarding proxy's own 30s timeout.
const EVENTS_REQUEST_TIMEOUT_MS = 30_000;

/** m.request config hook applying the transcript-fetch timeout. */
function applyEventsRequestTimeout(xhr: XMLHttpRequest): XMLHttpRequest {
  xhr.timeout = EVENTS_REQUEST_TIMEOUT_MS;
  return xhr;
}

// Client-side memory for a transcript is bounded by the scroll engine's fill
// planner (see models/transcriptScroll/fillPlanner), which drives loading up to
// its physical cap and issues explicit evictions beyond it; the store itself
// imposes no cap.

// All per-chat transcript state is owned by one TranscriptStore instance per
// chat (see storeByChat below). The held events are a single contiguous window
// of the full transcript: `firstOffset` is the global index of events[0] and
// `total` the full length; whether more history exists above/below and the
// scrollbar size are derived from those two. The window can sit anywhere (the live
// tail is just the case where it ends at `total`), so it pages in both directions
// and can be replaced wholesale by a jump to an arbitrary offset.
//
// `renderVersion` is a monotonic counter the chat view memoizes its (expensive)
// turn-grouping on, so a scroll-only redraw -- which changes no data -- reuses the
// cached rows instead of re-walking the whole held transcript every frame (the
// dominant scroll cost on a long conversation). Its invariant: it must bump on
// every mutation that changes what renders and never on a no-op. The fields are
// #private and the only writer of renderVersion is the private #commit funnel, so
// no mutation -- here or in a future method -- can change the store without going
// through the one place the version is bumped. The store is a pure data holder: a
// mutation returns whether anything changed so the module-level wrappers can decide
// redraws, but the store never touches the view layer itself.
class TranscriptStore {
  #events: TranscriptEvent[] = [];
  // event_id -> stored event, mirroring #events: O(1) dedup on append/prepend and
  // O(1) lookup so a re-broadcast can upgrade an event in place (see append).
  #byId = new Map<string, TranscriptEvent>();
  #firstOffset = 0;
  // Total events in the full server-side transcript (see EventsResponse.total).
  #total = 0;
  #renderVersion = 0;

  get events(): TranscriptEvent[] {
    return this.#events;
  }

  get eventCount(): number {
    return this.#events.length;
  }

  get firstOffset(): number {
    return this.#firstOffset;
  }

  /** Total events in the full transcript, for scrollbar sizing. Never less than
   *  the loaded window's end, so the window always fits inside it. */
  get total(): number {
    return Math.max(this.#total, this.#firstOffset + this.#events.length);
  }

  get renderVersion(): number {
    return this.#renderVersion;
  }

  /** Older history exists before the window (it doesn't start at 0). */
  get hasMoreBefore(): boolean {
    return this.#firstOffset > 0;
  }

  /** Newer history exists after the window (it doesn't reach the live tail) --
   *  true only after a jump/scroll moved the window off the end. */
  get hasMoreAfter(): boolean {
    return this.#firstOffset + this.#events.length < this.total;
  }

  get firstEventId(): string | null {
    return this.#events.length > 0 ? this.#events[0].event_id : null;
  }

  get lastEventId(): string | null {
    return this.#events.length > 0 ? this.#events[this.#events.length - 1].event_id : null;
  }

  /**
   * The single mutation funnel and the ONLY writer of #renderVersion. Each mutator
   * expresses its change as `mutate` and returns whether anything that renders
   * changed; the version bumps iff it did, and #commit returns that flag so the
   * caller can skip a redraw on a no-op. Private alongside the #private fields, this
   * is what makes the bump impossible to forget -- there is no other way to change
   * the store.
   */
  #commit(mutate: () => boolean): boolean {
    const changed = mutate();
    if (changed) {
      this.#renderVersion += 1;
    }
    return changed;
  }

  /**
   * Append live tail events. They only belong in the window when it is
   * tail-anchored (reaches the live end); if the user has jumped to an earlier
   * position, appending would break contiguity, so brand-new events are dropped
   * (re-fetched via forward paging on return to the tail). A late re-broadcast that
   * upgrades an already-held event in place is applied regardless of position.
   */
  append(newEvents: TranscriptEvent[]): boolean {
    const tailAnchored = !this.hasMoreAfter;
    return this.#commit(() => {
      let added = false;
      let merged = false;
      for (const event of newEvents) {
        const prior = this.#byId.get(event.event_id);
        if (prior === undefined) {
          if (tailAnchored) {
            this.#events.push(event);
            this.#byId.set(event.event_id, event);
            added = true;
          }
        } else if (mergeLateSubagentMetadata(prior, event)) {
          // The narrow claude case: late subagent linkage merges onto the held call.
          merged = true;
        } else if (JSON.stringify(prior) !== JSON.stringify(event)) {
          // A general supersession: the backend re-broadcast an already-held event with
          // updated content (codex re-serialises an event under the same id). Replace it
          // in place -- position unchanged -- so the held view reflects the latest.
          const index = this.#events.indexOf(prior);
          if (index !== -1) {
            this.#events[index] = event;
            this.#byId.set(event.event_id, event);
            merged = true;
          }
        }
      }
      if (added) {
        // Tail-anchored, so the window still reaches the end: total grows with it.
        this.#total = this.#firstOffset + this.#events.length;
      }
      return added || merged;
    });
  }

  /**
   * Prepend an older page. When `offset` is given (the global index of the page's
   * first event, from the server) it becomes the window's new start; otherwise the
   * start shifts back by the number of events added (used by tests that prepend
   * without a server round-trip).
   */
  prepend(olderEvents: TranscriptEvent[], offset?: number, total?: number): boolean {
    return this.#commit(() => {
      // Contiguity guard: a server page carries the global index of its first
      // event, and a *current* backfill response always ends exactly where the
      // window starts (it was fetched with before=<window's first event>). A
      // page that does not reach the window start is stale -- issued against a
      // window that has since been replaced (e.g. a reconnect snapshot landed
      // while it was in flight). Gluing it on would corrupt the window's
      // offset arithmetic permanently, so discard it instead.
      if (offset !== undefined && (offset > this.#firstOffset || offset + olderEvents.length < this.#firstOffset)) {
        return false;
      }
      const deduped = olderEvents.filter((e) => !this.#byId.has(e.event_id));
      if (deduped.length === 0) {
        return false;
      }
      for (const event of deduped) {
        this.#byId.set(event.event_id, event);
      }
      this.#events = [...deduped, ...this.#events];
      this.#firstOffset = offset !== undefined ? offset : Math.max(0, this.#firstOffset - deduped.length);
      if (total !== undefined) {
        this.#total = total;
      }
      return true;
    });
  }

  /** Append a newer page (paging toward the tail from a window moved off the end
   *  by a jump). The window start is unchanged. */
  appendForward(newerEvents: TranscriptEvent[], total?: number): boolean {
    return this.#commit(() => {
      const deduped = newerEvents.filter((e) => !this.#byId.has(e.event_id));
      if (deduped.length === 0) {
        return false;
      }
      for (const event of deduped) {
        this.#byId.set(event.event_id, event);
      }
      this.#events = [...this.#events, ...deduped];
      if (total !== undefined) {
        this.#total = total;
      }
      return true;
    });
  }

  /**
   * Drop `count` events from one end of the window (the scroll engine's fill
   * planner decides which side and how many). Evicting older events advances the
   * window start, so the dropped history (still on the server) reads as
   * backfillable again; evicting newer events pulls the window off the live tail,
   * so it reads as forward-pageable.
   */
  evict(side: "older" | "newer", count: number): number {
    let removeCount = 0;
    this.#commit(() => {
      removeCount = Math.min(Math.max(0, count), this.#events.length);
      if (removeCount === 0) {
        return false;
      }
      const removed =
        side === "older" ? this.#events.slice(0, removeCount) : this.#events.slice(this.#events.length - removeCount);
      for (const event of removed) {
        this.#byId.delete(event.event_id);
      }
      if (side === "older") {
        this.#events = this.#events.slice(removeCount);
        this.#firstOffset += removeCount;
      } else {
        this.#events = this.#events.slice(0, this.#events.length - removeCount);
      }
      return true;
    });
    return removeCount;
  }

  /** Replace the held window wholesale (initial load, or a jump to an offset). */
  reset(events: TranscriptEvent[], offset: number, total: number): void {
    this.#commit(() => {
      this.#events = events;
      this.#byId = new Map(events.map((e) => [e.event_id, e]));
      this.#firstOffset = offset;
      this.#total = total;
      return true;
    });
  }

  /**
   * Take a newer page that continues the held window: it lands over the window's end, whose events it replaces (one
   * may have been updated since it was read). What the window holds before the page stays, so a reader up there keeps
   * their place. False, changing nothing, when the page does not start at the event the window holds there.
   */
  continueWith(page: TranscriptEvent[], offset: number, total: number): boolean {
    const keptCount = offset - this.#firstOffset;
    if (page.length === 0 || keptCount < 0 || keptCount >= this.#events.length) {
      return false;
    }
    // The window can hold fewer events than its indexes span (one the stream never delivered), and the transcript
    // can be another by now, so the index alone does not decide.
    if (this.#events[keptCount].event_id !== page[0].event_id) {
      return false;
    }
    this.reset([...this.#events.slice(0, keptCount), ...page], this.#firstOffset, total);
    return true;
  }

  /** An older page came back empty: the window already starts at the beginning. */
  markReachedStart(total?: number): void {
    this.#commit(() => {
      this.#firstOffset = 0;
      if (total !== undefined) {
        this.#total = total;
      }
      return true;
    });
  }

  /** A newer page came back empty: the window reaches the live tail; reconcile the
   *  total the server now reports. */
  reconcileTotalAtTail(total: number): void {
    this.#commit(() => {
      this.#total = total;
      // The server just said "nothing exists after your last event": the held
      // window IS the live tail. If the bookkeeping still thinks the window
      // falls short of `total` (events were missed during an outage, so the
      // held count undercounts the range), shift the believed window start so
      // the end lines up with the tail. The discrepancy moves above the
      // window, where backfill can genuinely re-fetch it. Without this,
      // hasMoreAfter sticks true forever: forward paging refires with no
      // possible progress and append() drops every future live event.
      this.#firstOffset = Math.max(0, total - this.#events.length);
      return true;
    });
  }
}

const storeByChat: Record<string, TranscriptStore> = {};
const notFoundChatIds = new Set<string>();
// Chats whose transcript snapshot has landed at least once. An empty window means two different
// things -- an empty transcript, or one that has not loaded (or whose load failed) -- and a caller
// that acts on "this chat has no user turn" must be able to tell them apart.
const loadedChatIds = new Set<string>();
// Chats whose latest transcript read reported deleted history (`EventsResponse.history_missing`).
const historyMissingChatIds = new Set<string>();

/** Where a chat's transcript snapshot stands: in flight, failed, or settled. */
export interface TranscriptLoadState {
  readonly phase: "idle" | "loading" | "error";
  /** Why it failed. Set when `phase` is "error", null otherwise. */
  readonly error: Failure | null;
}

const IDLE_LOAD_STATE: TranscriptLoadState = { phase: "idle", error: null };

// Where each chat's snapshot load stands. It lives here rather than in the
// panel because every path that reloads a transcript -- the panel's own load,
// the window menu's Refresh, and the stream's background reconnect -- goes through
// `fetchEvents`, and only one of those is the panel. A panel holding its own
// copy could not be cleared by the other two, so a recovered transcript stayed
// hidden behind a stale error until the page was reloaded. Holding the whole
// phase rather than just the error keeps the in-flight state visible to those
// same three paths, so a reload nobody started still reads as loading.
const loadStateByChat = new Map<string, TranscriptLoadState>();

// Which snapshot attempt a chat's state belongs to. Those same three paths can
// have two fetches outstanding at once, and they settle in whatever order the
// network allows: a request hung on a dead tunnel settles up to
// EVENTS_REQUEST_TIMEOUT_MS after a later one has already landed. Only the newest
// attempt speaks for the chat, so an older one's failure cannot put the panel
// back on an error screen for a transcript that has since loaded. Same staleness
// fence the paging fetches below apply to their window.
let loadAttemptCounter = 0;
const newestLoadAttemptByChat = new Map<string, number>();

// When the newest snapshot attempt settles, once its outcome is recorded; never rejects.
const newestLoadByChat = new Map<string, Promise<void>>();

/** Whether this attempt is still the chat's newest, i.e. whether its outcome still counts. */
function isNewestLoadAttempt(chatId: string, attempt: number): boolean {
  return newestLoadAttemptByChat.get(chatId) === attempt;
}

function storeFor(chatId: string): TranscriptStore {
  let store = storeByChat[chatId];
  if (store === undefined) {
    store = new TranscriptStore();
    storeByChat[chatId] = store;
  }
  return store;
}

// Read accessors. These never create a store, so an unknown chat reads as empty
// defaults rather than allocating one on a mere read.
export function getRenderVersion(chatId: string): number {
  return storeByChat[chatId]?.renderVersion ?? 0;
}

export function getFirstOffset(chatId: string): number {
  return storeByChat[chatId]?.firstOffset ?? 0;
}

export function getTotalEventCount(chatId: string): number {
  return storeByChat[chatId]?.total ?? 0;
}

export function hasMoreBefore(chatId: string): boolean {
  return storeByChat[chatId]?.hasMoreBefore ?? false;
}

export function hasMoreAfter(chatId: string): boolean {
  return storeByChat[chatId]?.hasMoreAfter ?? false;
}

export function isConversationNotFound(chatId: string): boolean {
  return notFoundChatIds.has(chatId);
}

/** Whether this chat's latest transcript read said part of its history was deleted. */
export function isHistoryMissing(chatId: string): boolean {
  return historyMissingChatIds.has(chatId);
}

/** Whether a transcript snapshot for this chat has landed, so an empty window means an empty
 *  transcript rather than one that has not loaded. */
export function isTranscriptLoaded(chatId: string): boolean {
  return loadedChatIds.has(chatId);
}

/** Where this chat's transcript snapshot load stands; "idle" for one never attempted. */
export function getConversationLoadState(chatId: string): TranscriptLoadState {
  return loadStateByChat.get(chatId) ?? IDLE_LOAD_STATE;
}

export function getEventsForChat(chatId: string): TranscriptEvent[] {
  return storeByChat[chatId]?.events ?? [];
}

/** Whether a switch marker on the chat's loaded transcript carries the message sent under ``messageId``:
 *  the handoff folded it into the successor's prompt, and the marker is where the page shows it. */
export function isMessageCarriedBySwitch(chatId: string, messageId: string): boolean {
  return getEventsForChat(chatId).some((event) => event.type === "agent_switch" && event.message_id === messageId);
}

export function getEventCount(chatId: string): number {
  return storeByChat[chatId]?.eventCount ?? 0;
}

export function getFirstEventId(chatId: string): string | null {
  return storeByChat[chatId]?.firstEventId ?? null;
}

export function getLastEventId(chatId: string): string | null {
  return storeByChat[chatId]?.lastEventId ?? null;
}

/**
 * Merge late-arriving subagent_metadata from a re-broadcast assistant message
 * onto an already-stored one.
 *
 * A running subagent's parent Agent tool_call is streamed before the subagent's
 * session linkage is known, so it first arrives with no subagent_metadata. The
 * backend re-broadcasts the same assistant_message (same event_id) once linkage
 * lands; without this merge appendEvents would discard the re-broadcast as a
 * duplicate and the plain tool-call block would never upgrade to the rich card.
 *
 * Mutates `prior.tool_calls` in place (matched by tool_call_id) and returns
 * whether anything changed.
 */
function mergeLateSubagentMetadata(prior: TranscriptEvent, incoming: TranscriptEvent): boolean {
  if (prior.type !== "assistant_message" || incoming.type !== "assistant_message") {
    return false;
  }
  const incomingByCallId = new Map<string, ToolCall>();
  for (const tc of incoming.tool_calls ?? []) {
    incomingByCallId.set(tc.tool_call_id, tc);
  }
  let changed = false;
  for (const tc of prior.tool_calls ?? []) {
    if (tc.subagent_metadata !== undefined) {
      continue;
    }
    const incomingTc = incomingByCallId.get(tc.tool_call_id);
    if (incomingTc?.subagent_metadata !== undefined) {
      tc.subagent_metadata = incomingTc.subagent_metadata;
      changed = true;
    }
  }
  return changed;
}

/** The user turns among `events` that stand a page's "Sending…" bubble down: what a user sent.
 *  Not a successor's handoff prompt (the chat app's own message; the message it folds in is the
 *  switch marker's to show), and not a seed segment's turns (written before any page existed). */
function arrivedUserEventIds(events: readonly TranscriptEvent[]): string[] {
  return events.filter(isSentUserTurn).map((event) => event.event_id);
}

/** How many turns users' messages opened for ``agentId`` from ``since`` (ISO 8601) on, in the chat's loaded
 *  transcript: the real forms of the messages a switch that began then has delivered to it. */
export function countSentTurnsSince(chatId: string, agentId: string, since: string): number {
  const sinceMs = Date.parse(since);
  return getEventsForChat(chatId).filter(
    (event) =>
      isSentUserTurn(event) && (event.agent_id ?? agentId) === agentId && Date.parse(event.timestamp) >= sinceMs,
  ).length;
}

function isSentUserTurn(event: TranscriptEvent): event is UserMessageEvent {
  return event.type === "user_message" && event.source !== SEED_SOURCE && !isHandoffPromptChip(event);
}

/** The user turns the chat's loaded transcript holds now, so a turn that lands later can be told apart. */
export function sentUserTurnIds(chatId: string): ReadonlySet<string> {
  return new Set(arrivedUserEventIds(getEventsForChat(chatId)));
}

/**
 * Whether a user turn holding exactly ``text`` has reached the chat's transcript since ``priorTurnIds``
 * were read. Matched on the text, not by position: another turn landing meanwhile (a queued message, a
 * send from another window) is not this one.
 */
export function hasUserTurnLandedSince(chatId: string, text: string, priorTurnIds: ReadonlySet<string>): boolean {
  return userTurnIdsLandedSince(getEventsForChat(chatId), text, priorTurnIds).length > 0;
}

/** The user turns among ``events`` holding exactly ``text``, oldest first. */
export function userTurnsHolding(events: readonly TranscriptEvent[], text: string): UserMessageEvent[] {
  const wanted = text.trim();
  return events.filter(isSentUserTurn).filter((event) => event.content.trim() === wanted);
}

/** Whether ``event`` holds exactly ``wanted``, as delivered or as the words the page shows behind the machine
 *  context the chat app put ahead of them (the build-app request's block, a visitor's prefix). */
function isUserTurnHolding(event: UserMessageEvent, wanted: string): boolean {
  if (event.content.trim() === wanted) return true;
  return event.display === "prompt_with_context" && event.display_body?.trim() === wanted;
}

/** The ids of the user turns among ``events`` holding exactly ``text`` that are not among ``priorTurnIds`` and
 *  came after all of them, oldest first (see ``hasUserTurnLandedSince``). */
export function userTurnIdsLandedSince(
  events: readonly TranscriptEvent[],
  text: string,
  priorTurnIds: ReadonlySet<string>,
): string[] {
  const wanted = text.trim();
  const landed: string[] = [];
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (!isSentUserTurn(event)) {
      continue;
    }
    // Everything before a turn that was already there was already there too.
    if (priorTurnIds.has(event.event_id)) {
      break;
    }
    if (isUserTurnHolding(event, wanted)) {
      landed.unshift(event.event_id);
    }
  }
  return landed;
}

// Per chat, the agent's latest work (a reply, a tool call or its result) the live stream brought this
// page, and when: when the user saw it land, on this page's clock.
const liveAgentWorkByChat = new Map<string, { eventId: string; at: number }>();

/** When the live stream brought this page the agent's work `eventId`, or null when that is not the
 *  latest such event it brought (or it brought none). */
export function liveArrivalOfAgentWork(chatId: string, eventId: string): number | null {
  const latest = liveAgentWorkByChat.get(chatId);
  return latest !== undefined && latest.eventId === eventId ? latest.at : null;
}

export function appendEvents(chatId: string, newEvents: TranscriptEvent[]): void {
  if (storeFor(chatId).append(newEvents)) {
    m.redraw();
  }
  for (let i = newEvents.length - 1; i >= 0; i--) {
    const event = newEvents[i];
    if (event.type === "assistant_message" || event.type === "tool_result") {
      liveAgentWorkByChat.set(chatId, { eventId: event.event_id, at: Date.now() });
      break;
    }
  }
  // Route live user-message arrivals through the optimistic-send layer so a
  // "Sending…" bubble drops the instant its real message lands in the transcript
  // (no overlap). Deduped by event_id in noteBackendArrivals, so a re-streamed
  // event is harmless. Only the live tail feeds this -- paging/backfill of old
  // history goes through the other append paths and must not drop live bubbles.
  const userEventIds = arrivedUserEventIds(newEvents);
  if (userEventIds.length > 0) {
    noteBackendArrivals(chatId, userEventIds);
  }
  ensureParticipantsKnowAuthors(newEvents.filter(isSentUserTurn));
  // A switch marker is the real form of the message it carries (the successor's opening
  // bubble), so it stands that message's bubble down by id: a bubble the switch's end
  // brought back before the marker landed goes here, and one the marker preceded is
  // never brought back (``trackBackendArrivals``).
  const carriedMessageIds = newEvents.flatMap((event) =>
    event.type === "agent_switch" && event.message_id !== null ? [event.message_id] : [],
  );
  dropOutgoingByMessageId(chatId, carriedMessageIds);
}

/**
 * Route the user turns of the chat's loaded window through the optimistic-send layer, for a
 * message that landed before this page had a stream to see it arrive on: a seeded chat's first
 * send rides its agent's create, and the reload once the agent lands places it as a snapshot,
 * not a delta. Deduped by event_id like the live path, so a turn the stream did carry counts once.
 */
export function noteLoadedArrivals(chatId: string): void {
  const userEventIds = arrivedUserEventIds(getEventsForChat(chatId));
  if (userEventIds.length > 0) {
    noteBackendArrivals(chatId, userEventIds);
  }
}

export function prependEvents(chatId: string, olderEvents: TranscriptEvent[], offset?: number, total?: number): void {
  if (storeFor(chatId).prepend(olderEvents, offset, total)) {
    m.redraw();
  }
}

export function appendForwardEvents(chatId: string, newerEvents: TranscriptEvent[], total?: number): void {
  if (storeFor(chatId).appendForward(newerEvents, total)) {
    m.redraw();
  }
}

export function evictEvents(chatId: string, side: "older" | "newer", count: number): number {
  const removed = storeFor(chatId).evict(side, count);
  if (removed > 0) {
    m.redraw();
  }
  return removed;
}

/** Record what a read said about deleted history. Any read counts, not just the snapshot: the server
 *  reports on every segment loaded so far, and an earlier agent's segment is first loaded by a page
 *  that reaches it. */
export function noteHistoryMissing(chatId: string, result: EventsResponse): void {
  if (result.history_missing === true) {
    historyMissingChatIds.add(chatId);
  } else {
    historyMissingChatIds.delete(chatId);
  }
}

// How far back into the held window a read that bridges a gap starts, so it meets events the window holds, and reads
// again those updated since.
const BRIDGE_OVERLAP_COUNT = 50;

/**
 * Place a snapshot of the newest events, keeping the window the page already holds whenever the snapshot can be
 * joined to it: a reconnect must not take the transcript out from under someone reading further up. More events than
 * the snapshot carries may have landed since the window's end, or since a gap just before it (the stream goes on
 * delivering while a failed snapshot waits to be read again); those are read first. A snapshot that cannot be joined
 * replaces the window.
 */
async function placeSnapshot(chatId: string, attempt: number, snapshot: EventsResponse): Promise<void> {
  const store = storeFor(chatId);
  const { offset, total } = placementOf(snapshot);
  if (store.continueWith(snapshot.events, offset, total)) {
    return;
  }
  if (store.eventCount > 0 && offset > store.firstOffset) {
    const heldEnd = store.firstOffset + store.eventCount;
    const bridgeOffset = Math.max(store.firstOffset, heldEnd - BRIDGE_OVERLAP_COUNT);
    const bridge = await requestEventsAtOffset(chatId, bridgeOffset, FILL_CHUNK_LIMIT);
    const placement = placementOf(bridge);
    // A newer load speaks for the window by now.
    if (!isNewestLoadAttempt(chatId, attempt)) {
      return;
    }
    if (store.continueWith(bridge.events, placement.offset, placement.total)) {
      return;
    }
  }
  placeWindow(chatId, snapshot);
}

/** Where a page of events sits in the whole transcript, and how long that is. */
function placementOf(result: EventsResponse): { offset: number; total: number } {
  const offset = result.offset ?? 0;
  return { offset, total: result.total ?? offset + result.events.length };
}

function placeWindow(chatId: string, result: EventsResponse): void {
  const { offset, total } = placementOf(result);
  storeFor(chatId).reset(result.events, offset, total);
}

export function fetchEvents(chatId: string): Promise<TranscriptEvent[]> {
  const load = loadSnapshot(chatId);
  newestLoadByChat.set(
    chatId,
    load.then(
      () => undefined,
      () => undefined,
    ),
  );
  return load;
}

/** Wait out the chat's transcript snapshot loads, including any a newer attempt starts meanwhile:
 *  true once one has landed, false when the newest failed or none was ever made. */
export async function whenTranscriptLoadSettles(chatId: string): Promise<boolean> {
  let awaited: Promise<void> | undefined;
  while (!isTranscriptLoaded(chatId)) {
    const newest = newestLoadByChat.get(chatId);
    if (newest === undefined || newest === awaited) return false;
    awaited = newest;
    await newest;
  }
  return true;
}

/** The chat's newest events, as a first load reads them. */
export function requestTailEvents(chatId: string): Promise<EventsResponse> {
  return m.request<EventsResponse>({
    method: "GET",
    url: apiUrl("/api/chats/:chatId/events"),
    params: { chatId },
    config: applyEventsRequestTimeout,
  });
}

/** The read the chat root started as it created this page's frame when there is one, else this page's own. A failed
 *  root read is asked again here, so its failure (a 404 latching not-found, say) is always this page's own. */
async function readTailSnapshot(chatId: string): Promise<EventsResponse> {
  const fromRoot = framingChatRoot()?.takeTranscriptSnapshot(chatId) ?? null;
  if (fromRoot !== null) {
    try {
      // Copied into this window, so nothing here holds objects of the root's (their prototypes are the root's).
      return structuredClone(await fromRoot);
    } catch (error) {
      console.info(`The chat root's transcript read for chat ${chatId} failed; reading it again`, error);
    }
  }
  return requestTailEvents(chatId);
}

async function loadSnapshot(chatId: string): Promise<TranscriptEvent[]> {
  notFoundChatIds.delete(chatId);
  // Moved on the attempt, not on its outcome: whoever is about to learn the
  // outcome must not be shown the previous one. Only the snapshot tracks this --
  // a failed page or jump below leaves the loaded window intact and is
  // deliberately non-fatal, so it must not blank a readable transcript. Starting
  // an attempt always supersedes any outstanding one, so this write needs no
  // fence; only the outcomes below do.
  const attempt = ++loadAttemptCounter;
  newestLoadAttemptByChat.set(chatId, attempt);
  loadStateByChat.set(chatId, { phase: "loading", error: null });

  try {
    const result = await readTailSnapshot(chatId);
    // Fenced for the same reason the outcome writes below are, and it matters
    // more here: a superseded attempt can still *succeed*, just late, and
    // `placeSnapshot` can replace the window wholesale. Letting an older snapshot land
    // on top of a newer one reverts the transcript and drops whatever the stream
    // appended in between, with no way back -- a replaced window also resets
    // firstOffset and hasMoreAfter, so neither backfill nor forward paging can
    // reach the lost events again.
    if (!isNewestLoadAttempt(chatId, attempt)) {
      return result.events;
    }
    await placeSnapshot(chatId, attempt, result);
    if (!isNewestLoadAttempt(chatId, attempt)) {
      return result.events;
    }
    noteHistoryMissing(chatId, result);
    loadStateByChat.set(chatId, IDLE_LOAD_STATE);
    loadedChatIds.add(chatId);
    // A read the root made resolves in the root's window, which redraws the root rather than this page.
    m.redraw();
    return result.events;
  } catch (error) {
    // The not-found latch is fenced alongside the state because the panel acts on
    // it harder: it renders "No conversation data" ahead of (and unlike) the load
    // state, ungated by whether a transcript is already on screen, and disconnects
    // the stream. A superseded attempt's 404 would blank a live chat.
    if (isNewestLoadAttempt(chatId, attempt)) {
      const requestError = error as { code?: number; message?: string };
      if (requestError.code === 404) {
        notFoundChatIds.add(chatId);
      }
      loadStateByChat.set(chatId, { phase: "error", error: describeRequestFailure(error, "read") });
    }
    throw error;
  }
}

/** A page of the chat's events starting at a global offset; nothing is applied. */
function requestEventsAtOffset(chatId: string, offset: number, limit: number): Promise<EventsResponse> {
  return m.request<EventsResponse>({
    method: "GET",
    url: apiUrl("/api/chats/:chatId/events"),
    params: { chatId, offset: String(Math.max(0, offset)), limit: String(limit) },
    config: applyEventsRequestTimeout,
  });
}

/** Jump the window to an arbitrary global offset in one request (e.g. a scrollbar
 *  drag far from the loaded window), replacing the held events. */
export async function fetchWindowAtOffset(chatId: string, offset: number, limit: number): Promise<void> {
  try {
    const result = await requestEventsAtOffset(chatId, offset, limit);
    placeWindow(chatId, result);
    noteHistoryMissing(chatId, result);
  } catch (error) {
    console.warn(`Failed to load events at offset ${offset} for chat ${chatId}`, error);
  }
}

export async function fetchBackfillEvents(chatId: string, limit: number): Promise<void> {
  if (!hasMoreBefore(chatId)) {
    return;
  }
  const firstEventId = getFirstEventId(chatId);
  if (!firstEventId) {
    return;
  }

  try {
    const result = await m.request<EventsResponse>({
      method: "GET",
      url: apiUrl("/api/chats/:chatId/events"),
      params: { chatId, before: firstEventId, limit: String(limit) },
      config: applyEventsRequestTimeout,
    });
    // Staleness fence: if the window changed while this page was in flight
    // (a reconnect snapshot or a jump replaced it), the response was issued
    // against coordinates that no longer exist -- applying it would corrupt
    // the window arithmetic. Discard; the next scroll retries with a
    // current cursor.
    if (getFirstEventId(chatId) !== firstEventId) {
      console.warn(`[si-transcript] discarding stale backfill page for chat ${chatId} (window changed)`);
      return;
    }
    noteHistoryMissing(chatId, result);
    if (result.events.length > 0) {
      prependEvents(chatId, result.events, result.offset, result.total);
    } else {
      // Nothing before the cursor: the window already starts at the beginning.
      storeFor(chatId).markReachedStart(result.total);
    }
  } catch (error) {
    // Backfill failure is non-fatal: the older history just isn't loaded, and
    // the window start is unchanged so the next scroll retries. Log it so a
    // persistent failure is diagnosable instead of vanishing silently.
    console.warn(`Failed to backfill older events for chat ${chatId}`, error);
  }
}

export async function fetchForwardEvents(chatId: string, limit: number): Promise<void> {
  if (!hasMoreAfter(chatId)) {
    return;
  }
  const lastEventId = getLastEventId(chatId);
  if (!lastEventId) {
    return;
  }

  try {
    const result = await m.request<EventsResponse>({
      method: "GET",
      url: apiUrl("/api/chats/:chatId/events"),
      params: { chatId, after: lastEventId, limit: String(limit) },
      config: applyEventsRequestTimeout,
    });
    // Staleness fence, mirroring fetchBackfillEvents: discard the page if the
    // window's tail moved while it was in flight (live append or a snapshot
    // reset) -- the next maybePage refires against the current cursor.
    if (getLastEventId(chatId) !== lastEventId) {
      console.warn(`[si-transcript] discarding stale forward page for chat ${chatId} (window changed)`);
      return;
    }
    noteHistoryMissing(chatId, result);
    if (result.events.length > 0) {
      appendForwardEvents(chatId, result.events, result.total);
    } else if (result.total !== undefined) {
      // Nothing after the cursor: the window reaches the live tail.
      storeFor(chatId).reconcileTotalAtTail(result.total);
    }
  } catch (error) {
    console.warn(`Failed to load newer events for chat ${chatId}`, error);
  }
}

/** The events after `afterEventId` in the chat's transcript, with where they sit in it; nothing is applied. */
export function requestEventsAfter(chatId: string, afterEventId: string, limit: number): Promise<EventsResponse> {
  return m.request<EventsResponse>({
    method: "GET",
    url: apiUrl("/api/chats/:chatId/events"),
    params: { chatId, after: afterEventId, limit: String(limit) },
    config: applyEventsRequestTimeout,
  });
}

/** The full deferred payloads of one event, fetched on demand from the detail endpoint. */
export interface EventDetail {
  inputs_by_tool_call_id: Record<string, string>;
  output: string | null;
  thinking: string | null;
}

export type EventDetailState =
  | { state: "loading" }
  | { state: "loaded"; detail: EventDetail }
  // The source line is gone (the transcript was rewritten/cleaned up); render a quiet
  // "payload no longer available" placeholder.
  | { state: "unavailable" };

// Frontend-only payload cache, per chat, for the page session: the backend serves detail
// reads statelessly and never caches them, so whatever the user expanded is remembered
// here (alongside expansion-state) and survives virtualization remounts without refetching.
const detailByChat = new Map<string, Map<string, EventDetailState>>();
// Bumped on every detail-state change, per chat, so memoized message wrappers know to
// repaint an expanded block whose payload just arrived.
const detailVersionByChat = new Map<string, number>();
// How long a transiently-failed detail fetch blocks its retry (the failed entry stays in
// "loading" until then), pacing the expanded row's heal-on-render re-request.
const DETAIL_RETRY_DELAY_MS = 3000;

export function getEventDetailState(chatId: string, eventId: string): EventDetailState | undefined {
  return detailByChat.get(chatId)?.get(eventId);
}

export function getEventDetailVersion(chatId: string): number {
  return detailVersionByChat.get(chatId) ?? 0;
}

function bumpDetailVersion(chatId: string): void {
  detailVersionByChat.set(chatId, getEventDetailVersion(chatId) + 1);
}

/** Kick off a detail fetch if none is cached or in flight. Idempotent; redraws on arrival. */
export function requestEventDetail(chatId: string, eventId: string): void {
  let byEvent = detailByChat.get(chatId);
  if (byEvent === undefined) {
    byEvent = new Map<string, EventDetailState>();
    detailByChat.set(chatId, byEvent);
  }
  if (byEvent.has(eventId)) {
    return;
  }
  byEvent.set(eventId, { state: "loading" });
  void m
    .request<EventDetail>({
      method: "GET",
      url: apiUrl("/api/chats/:chatId/events/:eventId/detail"),
      params: { chatId, eventId },
      config: applyEventsRequestTimeout,
    })
    .then((detail) => {
      byEvent.set(eventId, { state: "loaded", detail });
      bumpDetailVersion(chatId);
      m.redraw();
    })
    .catch((error: { code?: number }) => {
      if (error.code === 404) {
        byEvent.set(eventId, { state: "unavailable" });
        bumpDetailVersion(chatId);
        m.redraw();
        return;
      }
      // Transient failure: drop the entry so a still-expanded row retries -- but only
      // after a delay. Dropping immediately would let the expanded render's healing
      // re-request turn a persistent failure (backend restarting) into a tight
      // fetch loop; holding the "loading" entry blocks re-requests until the timer.
      setTimeout(() => {
        if (byEvent.get(eventId)?.state === "loading") {
          byEvent.delete(eventId);
          bumpDetailVersion(chatId);
          m.redraw();
        }
      }, DETAIL_RETRY_DELAY_MS);
    });
}

/** Mint a stable per-message id at send time (contract A4). The backend keys its
 *  'Sending' record on it so an interrupt can reconcile the message per id and
 *  return it to the composer if it never committed. Returned to the caller so a
 *  later optimistic "Sending..." paint can carry the same id. */
export function mintMessageId(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `msg-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

// Subscribers told when the user submits a message for an agent. The scroll
// engine snaps back to following the tail on send (MESSAGE_SENT transition);
// routing the signal through here covers every send path without the composer
// knowing about scrolling.
const messageSentListeners = new Set<(chatId: string) => void>();

export function addMessageSentListener(listener: (chatId: string) => void): void {
  messageSentListeners.add(listener);
}

export function removeMessageSentListener(listener: (chatId: string) => void): void {
  messageSentListeners.delete(listener);
}

/** Tell the send listeners a message just went out for ``chatId`` (the switch route's send calls this too). */
export function announceMessageSent(chatId: string): void {
  for (const listener of messageSentListeners) {
    listener(chatId);
  }
}

/** How the message route took a send: delivered ("ok"), delivered by a second send because the first could
 *  not be confirmed and may have landed too ("resent"), held while the chat switches agents ("held"),
 *  run as a compaction instead of being sent ("compaction_requested", a `/compact` no transcript
 *  turn will echo), or taken back by Stop before it landed ("withdrawn", nothing delivered). */
export type SendStatus = "ok" | "resent" | "held" | "compaction_requested" | "withdrawn";

/** Send a message to a chat; resolves with how the route took it, or null when there was nothing to send. */
export async function sendMessage(
  chatId: string,
  message: string,
  messageId?: string,
  isSingleSend = false,
): Promise<SendStatus | null> {
  const trimmed = message.trim();
  const id = messageId ?? mintMessageId();
  if (!trimmed) {
    return null;
  }
  announceMessageSent(chatId);

  // The client identity rides along so the server can record which browser
  // (and which named layout) the message came from -- that is how agents
  // attribute a request to a client via `workspace-layout context`. The message_id is
  // the stable send-time id the backend reconciles delivery against (A4), and answers a
  // repeat under it as it answered the first, so a send that got no answer is sent again.
  // A repeat says it is one, so it gets the first send's refusal too rather than a send of its own.
  for (let attempt = 0; ; attempt++) {
    try {
      const response = await m.request<{ status: SendStatus }>({
        method: "POST",
        url: apiUrl("/api/chats/:chatId/message"),
        params: { chatId },
        body: {
          message: trimmed,
          message_id: id,
          is_single_send: isSingleSend,
          client_id: getClientId(),
          desktop_id: getActiveDesktopId(),
          is_repeat: attempt > 0,
        },
      });
      return response.status;
    } catch (error) {
      const delayMs = UNANSWERED_SEND_RETRY_DELAYS_MS[attempt];
      if (!isUnansweredRequest(error) || delayMs === undefined) throw error;
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  }
}

/** How long a send that got no answer waits before each repeat under its id: about half a minute in all. */
const UNANSWERED_SEND_RETRY_DELAYS_MS: readonly number[] = [1000, 2000, 4000, 8000, 15000];

export async function interruptAgent(chatId: string): Promise<void> {
  await m.request({
    method: "POST",
    url: apiUrl("/api/chats/:chatId/interrupt"),
    params: { chatId },
  });
}

/** Shoulder tap: deliver the queued messages to the agent now. ONE harness-agnostic call --
 *  the backend dispatches per harness (pi inbox sentinel, codex ledger gate, claude cancel
 *  chord) behind this single endpoint, so the frontend never branches on harness. Fire-and-
 *  forget: the next WS snapshot (empty group) plus the committed turn reflect the result and
 *  nothing is painted locally. Whether the tap is available at all is the backend's
 *  ``shoulder_tap_available`` flag, which greys the button -- so this is never called when the
 *  backend would refuse it, and a benign no-op status is returned rather than an error. */
export async function shoulderTap(chatId: string): Promise<{ status: string; block: string }> {
  const result = await m.request<{ status: string; block?: string }>({
    method: "POST",
    url: apiUrl("/api/chats/:chatId/shoulder-tap-atomic"),
    params: { chatId },
  });
  // ``block`` is non-empty only when a native (codex) tap's combined resend failed to submit: the
  // parked text is handed back for the composer so it is never swallowed (contract A1a). Default to
  // "" for the harnesses/paths that never return one.
  return { status: result.status, block: result.block ?? "" };
}

/** Interrupt to composer: restart the agent and get the queued messages back as
 *  one concatenated block to drop into the composer, unsent. */
export async function drainToComposer(chatId: string): Promise<{ block: string }> {
  return await m.request<{ block: string }>({
    method: "POST",
    url: apiUrl("/api/chats/:chatId/drain-to-composer"),
    params: { chatId },
  });
}

// Compatibility shims
export class ConversationNotFoundError extends Error {
  constructor(chatId: string) {
    super(`Chat not found: ${chatId}`);
    this.name = "ConversationNotFoundError";
  }
}

export function getResponsesForConversation(_chatId: string): ResponseItem[] {
  return [];
}

export function getAllResponses(): Record<string, ResponseItem[]> {
  return {};
}

export function getLastResponseModel(_chatId: string): string | null {
  return null;
}

export function appendSyntheticResponse(): void {}

export async function insertResponseItem(): Promise<void> {}

export function fetchResponses(chatId: string): Promise<ResponseItem[]> {
  return fetchEvents(chatId).then(() => []);
}

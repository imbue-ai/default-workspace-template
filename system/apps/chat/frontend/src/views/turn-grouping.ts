/**
 * Step grouping: a single in-order walk of the transcript.
 *
 * The progress view is a pure frontend for the agent session transcript.
 * BOTH structure and decoration come from the transcript -- there is no
 * side-channel.
 *
 * - *Structure* (which steps exist, their order, their open/close transitions,
 *   which events belong to which step) is read from transcript position. tk
 *   lifecycle commands (`tk create/start/close`) appear as Bash tool calls;
 *   their results carry the canonical id and status (`Updated <id> -> <status>`),
 *   which is all the structure we need.
 * - *Decoration* (titles, close summaries) is read from the machine-readable
 *   lines tk prints on stdout: `Created <id>: <title>` (create),
 *   `tk-step <id> title: <title>` (start/close), and
 *   `tk-step <id> summary: <summary>` (close). These are parsed in one global
 *   pass over all events into a per-id decoration map, so a carried-over node
 *   resolves its title from the `tk start`/create line in an earlier turn.
 * - For *historical* transcripts that predate those output lines, a best-effort
 *   input-preview fallback recovers titles/summaries from the tk command inputs
 *   (`tk create --step "Title"`, `tk close <id> "summary"`). It is allowed to be
 *   imperfect; it serves a frozen corpus only.
 *
 * The walk maintains a single "current open step": events while a step is open
 * group under it; events while none is open fall into an ungrouped run rendered
 * inline (the same plain-chat path used for turns with no steps). When a step
 * closes, any prose it spoke after its last work is ejected into the ungrouped
 * inline stream right after the step node, so a closing remark is promoted out
 * of the step rather than buried in it. The turn's wrap-up reply is simply the
 * final run of ungrouped prose, rendered below the timeline.
 *
 * A step still open when the next user message arrives carries over: it
 * re-renders at the top of the new turn, while the prior turn's node freezes at
 * its last-known state. It belongs to the earlier request, so the new turn's
 * prose does not join it until the agent works while it is open or moves a
 * step (re-starting that same step is no move). The agent's first prose in a
 * turn the user started, before it moves a step, is its answer: it stays a
 * reply even if the agent worked first and works on after it. After a message
 * the agent took into the turn it was running (sent while it worked), all of
 * its prose to that turn's end is a reply: its answer can follow a line about
 * the earlier work or a step move, so its work still groups under the steps but
 * its prose does not. A turn that never works in the carried-over step or closes
 * it does not draw it at all; the same holds for a step carried over a switch to
 * another agent, whose successor starts on the message the user switched with.
 * A turn the agent did nothing in (two boundaries back to back) keeps no copy
 * either, so the step is drawn again at most once, under the later boundary.
 *
 * A switch into another recurrence of a recurring chat (one that carries
 * `recurrence_start`) is where both step rules stop: it carries no step over, and
 * the pending roster at the tail lists only the steps created after the last such
 * switch. The section it opens holds its divider.
 *
 * A system chip or notice (Stop-hook feedback, a browser-fleet nudge, a finished
 * background task, a bash-mode command and its output) breaks the timeline the
 * same way, though it is not a turn the user took: it lands between two of the
 * agent's requests, so whatever the agent does next happens after it. The
 * section closes there, any open step carries over (a step the turn before it
 * never took up stays out of it and off its timeline), and the chip heads the
 * next section. The reply the agent gave before it stays above it, and the work
 * it does after renders below it. The one exception is a chip landing inside an
 * open handoff node, which stays in the handoff's turn.
 *
 * Images a call generated are never folded away either: they are lifted out of any
 * open step into a `generated_images` timeline item right after the message that
 * made the call, so they show with no click. The call itself stays where it is
 * (its chip in the step or its chip row).
 *
 * One message is never grouped under a step: an agent permission request, or a
 * secret request (the same shape, answered on the card itself). It
 * is lifted out into a dedicated inline break (the `permission` timeline item)
 * so the user always sees it and can respond without expanding a step. The step
 * it interrupted stays open, so work resumed afterwards keeps grouping under it.
 * When the user later grants or denies the request, the app injects a plain
 * notification user message. The walk reads its verdict onto the request's card
 * and treats the notification as a turn boundary (the agent blocked on the
 * request and is now resuming), so any open step carries over and continues in
 * the new turn rather than the same node resuming beneath the card (as after a
 * chip, a step the turn before it never took up stays off its timeline). The
 * raw text isn't shown (its verdict is on the card). The notification carries the
 * resolved request's own id (see message-classification's resolutionRequestIdOf),
 * so a card looks up its verdict by that id rather than by arrival order: two
 * requests resolved out of the order they were created never swap their
 * cards' verdicts, and a message that batches more than one permission request
 * resolves each of its cards independently. A notification with no id (recorded
 * before Imbue Studio embedded ids) attributes nothing here -- an embedded page
 * recovers such verdicts from the response log via the card's hydration query.
 *
 * A compaction ("Context was compacted") breaks nothing. It joins the inline
 * stream at its transcript position, where its chips share a chip row with the
 * tool calls beside it, or follows the wrap-up reply when it landed after one
 * (`trailing_status`). While the agent compacts, the compaction running now is
 * placed the same way, at the end of the transcript, until its event lands.
 * The `/compact` the idle sweep sends a Claude agent breaks nothing either: it
 * shows on its compaction's start chip, not as a bubble.
 *
 * This module reads no timestamps. Pending placeholders are ordered by
 * transcript position; grouping and the positioning of any transitioned step
 * read transcript order alone.
 */

import type {
  TranscriptEvent,
  AgentSwitchEvent,
  AssistantMessageEvent,
  UserMessageEvent,
  ToolResultEvent,
  ToolCall,
  CompactionCause,
  RecurrenceStart,
} from "../models/Response";
import type { HandoffState } from "../models/Chats";
import { landedCompaction, runningCompaction, type CompactionPart } from "./compaction-chips";
import type { RunPart } from "./message-renderers";
import { COMPACTING_STATE } from "../models/activityState";
import { SEED_HARNESS } from "../models/Response";
import { isHandoffPromptChip } from "../models/handoffPrompt";
import type { RequestResolution } from "./message-classification";
import { isFiledPermissionRequest } from "./permission-card";
import { isFiledSecretRequest, parseSecretRequest } from "./secret-card";
import { hasGeneratedImages } from "./tool-result-images";
import {
  isHandoffSummaryRequest,
  isNonBoundaryUserMessage,
  isNoticeUserMessage,
  isPromptWithContext,
  isStatusUserMessage,
  isSystemChipUserMessage,
  resolutionOf,
  resolutionRequestIdOf,
  secretResolutionNoteOf,
  secretResolutionOf,
  secretResolutionRequestIdOf,
  sweepCompactCommandIds,
  sweepCompactCommands,
} from "./message-classification";

export type StepStatus = "pending" | "active" | "done";

/** A step as it should render in one section. The same ticket id can produce
 *  two independent nodes across two sections (carryover); each holds its own
 *  state and never updates the other. */
export interface StepNode {
  ticket_id: string;
  title: string;
  status: StepStatus;
  /** Close summary, shown when done. */
  summary: string | null;
  /** Latest in-step prose, shown as the live caption under the step. For a
   *  non-frontier step this is the latest prose followed by more work in the
   *  same step (trailing closing prose having been ejected); for the live
   *  frontier step it is the last thing the agent said, so a just-spoken line
   *  shows even before the next tool call. */
  narration: string | null;
  /** True when this node carried over from a prior section (re-rendered at the
   *  top of this section because it was still open at the boundary). */
  is_carryover: boolean;
  /** True when this is the live step the agent is currently on -- the only one
   *  that may show a spinner. False once settled (idle, past section, or
   *  superseded by a later step). */
  is_frontier: boolean;
  /** The grouped real-work events (assistant text + non-tk tool calls) that
   *  occurred while this step was the open step in this section. */
  events: AssistantMessageEvent[];
}

/** The handoff between two agents of one chat, as one node: the chat app's summary request, the
 *  retiring agent's work in answer (the summary write), and the switch that closed it. Open while
 *  the switch has not landed: a handoff still running, one that failed, or one called off. */
export interface HandoffNode {
  key: string;
  /** The summary request that opened the node; null for a node the switch alone made: the
   *  loaded window starts after the request, or a fresh start asked for no summary. */
  request: UserMessageEvent | null;
  /** The retiring agent's turn after the request: what expanding the node shows. */
  events: AssistantMessageEvent[];
  /** The switch that completed the handoff, once it has. */
  switch: AgentSwitchEvent | null;
  /** The prompt the successor was started with (the chip carrying the summary and the user's message),
   *  once it has reached the successor's segment: shown inside the node rather than as a chip of its own. */
  prompt: UserMessageEvent | null;
}

/** Whether the node's switch was a fresh start, which had no handoff to show. */
export function isFreshStartNode(node: HandoffNode): boolean {
  return node.switch !== null && node.switch.is_fresh_start;
}

/** One item on a section's timeline, in transcript order. */
export type TimelineItem =
  | { kind: "step"; step: StepNode }
  /** Real work and/or prose with no step open: pre-step work, or a step's
   *  ejected closing prose, and any compaction among it. Rendered inline,
   *  exactly like a no-steps turn. */
  | { kind: "ungrouped"; key: string; events: RunPart[] }
  /** An agent permission request, lifted out of any open step so it always
   *  renders inline, on the stretch's line between the steps. The user must be able to see and
   *  act on it without expanding a step. `event` may carry more than one
   *  permission-request tool call (a batched request); each card resolves its
   *  own verdict by looking up its own request id in `resolutionsByRequestId`
   *  (shared across the whole transcript, built once in buildSections), which
   *  has no entry while the request still awaits a decision. */
  | {
      kind: "permission";
      event: AssistantMessageEvent;
      resolutionsByRequestId: ReadonlyMap<string, RequestResolution>;
      /** The user's note on a declined secret request, by request id (shared like the verdicts). */
      secretNotesByRequestId: ReadonlyMap<string, string>;
    }
  /** The images `event`'s calls generated (one result per call that carries some), right after it in
   *  transcript order and outside any step, so they show without opening the step or the call's chip. */
  | { kind: "generated_images"; event: AssistantMessageEvent; results: ToolResultEvent[] }
  /** A system chip or notice that landed inside an open handoff node, shown inline after it.
   *  Anywhere else a chip heads a section of its own (SectionView.user_event). */
  | { kind: "chip"; event: UserMessageEvent }
  /** The chat's handoff to another agent, at the point its summary was asked for (or, with no
   *  request in the window, at the switch itself, when its prompt reached it). */
  | { kind: "handoff"; node: HandoffNode };

/** Where a recurrence begins: the divider drawn above the section the switch into it opens. */
export interface RecurrenceDivider {
  /** The switch that carries it. */
  switch_event_id: string;
  start: RecurrenceStart;
}

/** A turn: the user message, its timeline, and the wrap-up reply below it. */
export interface SectionView {
  /** The user message that opened this section -- a human turn, or a system chip
   *  or notice the agent resumed after -- or null for content that precedes the
   *  first user message or follows a permission or secret verdict or an agent
   *  switch that carries no message. */
  user_event: UserMessageEvent | null;
  key: string;
  /** Whether the section opens on an agent switch: what follows is another agent's. */
  is_after_switch: boolean;
  /** The divider of the recurrence the section begins, when it opens on the switch into one. */
  recurrence_divider: RecurrenceDivider | null;
  items: TimelineItem[];
  /** The final run of ungrouped prose: the user-facing reply, rendered below
   *  the timeline. */
  trailing_reply: AssistantMessageEvent[];
  /** Compactions that landed after the trailing reply, rendered below the timeline and reply. */
  trailing_status: CompactionPart[];
  /** The step the agent's next words join, where a reply it is still writing shows: the live
   *  frontier step, while no handoff node is taking its words. Null on every other section. */
  live_step_id: string | null;
}

/** A status transition line printed by tk on every state change:
 *  `Updated <id> -> <status>` (see system/vendor/tk/ticket). Global so a batched
 *  command that flips several tickets is read in order. */
const TK_UPDATED_RE = /^Updated (\S+) -> (open|in_progress|closed)\r?$/gm;

/** A step id (minted by `tk create --step`) carries a literal `-step-` segment,
 *  e.g. `cod-step-f1zl`; a regular ticket id has none (`cod-f1zl`). The walk
 *  uses this to recognise a step from its transition id alone, so a regular
 *  ticket the agent picked up (which prints the same `Updated <id> -> <status>`
 *  line) is never minted as a phantom timeline node. */
const STEP_ID_RE = /-step-[a-z0-9]+$/;

/** Decoration output lines tk prints on stdout. The format is defined in
 *  `system/vendor/tk/ticket` (cmd_create/start/close) and is also protected from
 *  truncation by the backend parser (`session_parser.py`); keep all three in
 *  sync. The id is required to carry the `-step-` segment so a stray
 *  "Created ..." line in other tool output (e.g. a scaffolder's "Created lib
 *  at ...") is never mistaken for a step. */
const CREATED_RE = /^Created (\S+-step-[a-z0-9]+): (.*)$/gm;
const TK_STEP_TITLE_RE = /^tk-step (\S+) title: (.*)$/gm;
const TK_STEP_SUMMARY_RE = /^tk-step (\S+) summary: (.*)$/gm;

/** Historical input fallback: titles from `tk create --step "Title"` and
 *  summaries from `tk close <id> "summary"`, pulled from the (un-truncated) tk
 *  command. `\b` anchors the verb to a word boundary so a tk mention inside
 *  another token is not matched. Both single- and double-quoted arguments are
 *  accepted (agents use both); the title/summary is whichever group matched. */
const CREATE_TITLE_RE = /\b(?:tk|ticket)\s+(?:super\s+)?create\b[^"']*?(?:"([^"]*)"|'([^']*)')/g;
const CLOSE_SUMMARY_RE = /\b(?:tk|ticket)\s+(?:super\s+)?close\s+(\S+)\s+(?:"([^"]*)"|'([^']*)')/g;

function isStepId(id: string): boolean {
  return STEP_ID_RE.test(id);
}

/** True when a tool call is a tk lifecycle command (consumed as a structural
 *  marker, not rendered as work). The backend's parser decides -- the start-anchored
 *  pure-invocation rule over the UNTRUNCATED command, identical for every harness --
 *  and ships `display: "hidden"`; nothing here parses tool input. */
function isTkLifecycleCall(tc: ToolCall): boolean {
  return tc.display === "hidden";
}

/** True when a tool call ran a tk lifecycle command that a step hook refused (a `cd` before a
 *  `tk close`), so it did no work and moved no step. Counting it as work would turn a line the agent
 *  said just before closing a step into mid-step narration. A refusal fails with neither tk output
 *  nor an error snippet (the backend gives a hook's refusal none); a chained command whose own work
 *  failed (`pytest && tk close s1`) has a snippet and still renders. */
function isRefusedTkCall(tc: ToolCall, toolResults: Map<string, ToolResultEvent>): boolean {
  const toolResult = toolResults.get(tc.tool_call_id);
  return tkCommand(tc) !== null && toolResult?.is_error === true && !toolResult.tk_stamp && !toolResult.error_snippet;
}

/** True when an assistant message FILED a permission request -- one the user can
 *  still answer. A call the harness refused never reached the gateway, so it
 *  neither breaks out of its step nor takes a place in the queue a later verdict
 *  is matched against. */
function hasPermissionRequest(e: AssistantMessageEvent, toolResults: Map<string, ToolResultEvent>): boolean {
  return e.tool_calls.some((tc) => {
    const toolResult = toolResults.get(tc.tool_call_id) ?? null;
    return isFiledPermissionRequest(tc, toolResult) || isFiledSecretRequest(tc, toolResult);
  });
}

/** The results of a message's calls that carry generated images, in call order. */
function generatedImageResults(
  e: AssistantMessageEvent,
  toolResults: Map<string, ToolResultEvent>,
): ToolResultEvent[] {
  return e.tool_calls.flatMap((tc) => {
    const toolResult = toolResults.get(tc.tool_call_id);
    return toolResult !== undefined && hasGeneratedImages(toolResult) ? [toolResult] : [];
  });
}

/** Supersede the pending secret cards this message's own secret requests replace: a
 *  newer request for the same file closes the older card in this transcript, exactly
 *  as the backend closes the older request. `pendingByFile` is the walk's running
 *  memory of the newest unresolved request per file. */
function supersedeOlderSecretRequests(
  e: AssistantMessageEvent,
  toolResults: Map<string, ToolResultEvent>,
  pendingByFile: Map<string, string>,
  resolutionsByRequestId: Map<string, RequestResolution>,
): void {
  for (const tc of e.tool_calls) {
    const details = parseSecretRequest(tc, toolResults.get(tc.tool_call_id) ?? null);
    if (details === null) continue;
    const older = pendingByFile.get(details.file);
    if (older !== undefined && older !== details.requestId && !resolutionsByRequestId.has(older)) {
      resolutionsByRequestId.set(older, "superseded");
    }
    pendingByFile.set(details.file, details.requestId);
  }
}

/** The tk lifecycle command a tool call ran, or null. The backend stamps `tk_command`
 *  (recognised off the FULL input, per harness -- claude/pi's "command", agy's
 *  "CommandLine", codex's exec program) exactly when the call carries a tk lifecycle verb,
 *  so nothing here parses tool input. */
function tkCommand(tc: ToolCall): string | null {
  return tc.tk_command ?? null;
}

interface Decoration {
  title?: string;
  summary?: string;
}

interface DecorationResult {
  deco: Map<string, Decoration>;
  /** Ids known to be steps (seen in a create / tk-step line / create input). */
  knownSteps: Set<string>;
  /** Step ids created since the last recurrence began, in first-created (transcript) order, for the pending
   *  roster. */
  createdOrder: string[];
}

/** Build the per-id decoration map in one global pass over all events, so a
 *  carried-over node resolves its title from a `tk start`/create line in an
 *  earlier turn. Authoritative tk output lines win; the historical input
 *  fallback only fills gaps. */
function buildDecorationMap(events: TranscriptEvent[], toolResults: Map<string, ToolResultEvent>): DecorationResult {
  const deco = new Map<string, Decoration>();
  const knownSteps = new Set<string>();
  const createdOrder: string[] = [];

  const ensure = (id: string): Decoration => {
    let d = deco.get(id);
    if (d === undefined) {
      d = {};
      deco.set(id, d);
    }
    return d;
  };
  const registerCreated = (id: string): void => {
    knownSteps.add(id);
    if (!createdOrder.includes(id)) createdOrder.push(id);
  };

  for (const e of events) {
    if (e.type === "agent_switch" && e.recurrence_start !== undefined) {
      // A recurrence has steps of its own (spec 7.3): the earlier ones are no longer pending.
      createdOrder.splice(0);
      continue;
    }
    if (e.type !== "assistant_message") continue;
    for (const tc of e.tool_calls) {
      const command = tkCommand(tc);
      if (command === null) continue;
      // The backend stamps the tk-relevant output lines resident (`tk_stamp`); the raw
      // output never rides the event.
      const output = toolResults.get(tc.tool_call_id)?.tk_stamp ?? "";

      // Authoritative new-format output lines.
      for (const m of output.matchAll(CREATED_RE)) {
        ensure(m[1]).title = m[2].trim();
        registerCreated(m[1]);
      }
      for (const m of output.matchAll(TK_STEP_TITLE_RE)) {
        ensure(m[1]).title = m[2].trim();
        knownSteps.add(m[1]);
      }
      for (const m of output.matchAll(TK_STEP_SUMMARY_RE)) {
        ensure(m[1]).summary = m[2].trim();
        knownSteps.add(m[1]);
      }

      // Historical input fallback (fills only what the output lines did not).
      applyInputFallback(command, output, ensure, registerCreated, knownSteps);
    }
  }
  return { deco, knownSteps, createdOrder };
}

/** Recover decoration from a tk command's input (historical transcripts):
 *  - create titles: zipped positionally onto the step ids echoed in the output
 *    (the create command captured the id into a shell var, so id and title only
 *    pair by order). Skipped unless the counts match.
 *  - close summaries: id and summary are both in the command. */
function applyInputFallback(
  command: string,
  output: string,
  ensure: (id: string) => Decoration,
  registerCreated: (id: string) => void,
  knownSteps: Set<string>,
): void {
  const titles = [...command.matchAll(CREATE_TITLE_RE)].map((m) => m[1] ?? m[2]);
  if (titles.length > 0) {
    const ids = output.split(/[^A-Za-z0-9_-]+/).filter((t) => STEP_ID_RE.test(t));
    if (ids.length === titles.length) {
      for (let i = 0; i < ids.length; i++) {
        const d = ensure(ids[i]);
        if (d.title === undefined) d.title = titles[i].trim();
        registerCreated(ids[i]);
      }
    }
  }
  for (const m of command.matchAll(CLOSE_SUMMARY_RE)) {
    const id = m[1];
    if (!isStepId(id)) continue; // a regular ticket close is not a step
    const d = ensure(id);
    if (d.summary === undefined) d.summary = (m[2] ?? m[3]).trim();
    knownSteps.add(id);
  }
}

interface ParsedMessage {
  /** Start/close transitions this message caused, in order. (Creates are not
   *  positioned here -- pending steps come from the created roster.) */
  transitions: { id: string; status: "in_progress" | "closed" }[];
  /** The renderable remainder: the message stripped of its tk lifecycle calls.
   *  Null when nothing renderable remains (a pure tk command). */
  render: AssistantMessageEvent | null;
}

/** Split an assistant message into the tk transitions it caused and the
 *  renderable remainder (text + non-tk tool calls). */
function parseMessage(e: AssistantMessageEvent, toolResults: Map<string, ToolResultEvent>): ParsedMessage {
  // Only actual lifecycle commands can change the timeline. A Read/search result
  // can quote another agent's commands or even a whole transcript verbatim.
  // Non-pure invocations (e.g. `cd x && tk close s1`) still carry tk_command.
  const transitions: { id: string; status: "in_progress" | "closed" }[] = [];
  for (const tc of e.tool_calls) {
    if (tkCommand(tc) === null) continue;
    const output = toolResults.get(tc.tool_call_id)?.tk_stamp ?? "";
    TK_UPDATED_RE.lastIndex = 0;
    let match: RegExpExecArray | null;
    while ((match = TK_UPDATED_RE.exec(output)) !== null) {
      const status = match[2];
      if (status === "in_progress" || status === "closed") {
        transitions.push({ id: match[1], status });
      }
    }
  }

  // Only a recognised, pure tk lifecycle call or a refused one is hidden from the
  // rendered output. Anything else (including a command that merely mentions a tk
  // verb) renders as normal work, so real work is never silently dropped.
  const realCalls = e.tool_calls.filter((tc) => !isTkLifecycleCall(tc) && !isRefusedTkCall(tc, toolResults));
  if (realCalls.length === e.tool_calls.length) {
    return { transitions, render: e };
  }
  // Pure tk command (no text, no real work): fully consumed.
  if (!e.text && realCalls.length === 0) {
    return { transitions, render: null };
  }
  return { transitions, render: { ...e, tool_calls: realCalls } };
}

/** True when a renderable message represents real work (issues a non-tk tool
 *  call), as opposed to prose. */
function isWork(e: AssistantMessageEvent): boolean {
  return e.tool_calls.length > 0;
}

/** True when a renderable message is prose (has text, no tool calls). */
function isProse(e: AssistantMessageEvent): boolean {
  return !!e.text && e.tool_calls.length === 0;
}

// Section assembly

/** An ordered skeleton entry recorded as the transcript is walked. A `step`
 *  entry marks where a step node first appears -- its first transition (an
 *  open, or a close with no prior open) -- so the node is positioned by that
 *  transition even when the step carries no work. An `event` entry is a routed
 *  assistant message. Timeline items are rebuilt from these in transcript
 *  order. */
type SectionEntry =
  | { kind: "step"; id: string }
  /** A permission request, lifted out of any open step to render inline as a
   *  visible break (see hasPermissionRequest / the `permission` TimelineItem). */
  | { kind: "permission"; event: AssistantMessageEvent }
  /** Generated images, lifted out of any open step (see the `generated_images` TimelineItem). */
  | { kind: "generated_images"; event: AssistantMessageEvent; results: ToolResultEvent[] }
  /** A system chip or notice that landed inside an open handoff node. */
  | { kind: "chip"; event: UserMessageEvent }
  /** A compaction, landed or running. */
  | { kind: "status"; part: CompactionPart }
  /** The handoff node, at the summary request that opened it or at a switch with no request. */
  | { kind: "handoff"; node: HandoffNode }
  | { kind: "event"; event: AssistantMessageEvent; step_id: string | null };

/** Returns true if an entry represents conversation progress or work rather than a trailing status. */
function isSubsequentTurnActivity(entry: SectionEntry): boolean {
  return entry.kind !== "status";
}

interface SectionBuilder {
  user_event: UserMessageEvent | null;
  key: string;
  is_after_switch: boolean;
  recurrence_divider: RecurrenceDivider | null;
  /** Step nodes in first-appearance (transcript) order. */
  steps: Map<string, StepNode>;
  step_order: string[];
  /** Ordered skeleton of step appearances, chips and routed events (see
   *  SectionEntry), used to assemble timeline items in transcript order. */
  entries: SectionEntry[];
  current_step_id: string | null;
  /** A step carried over into a turn the user started (a message, or a switch to another
   *  agent), which the agent has not taken up again in it: nothing the agent says joins it until
   *  the agent works while it is open or moves a step (re-starting this one is no move). */
  dormant_step_id: string | null;
  /** Carried-over steps left off this section's timeline unless the agent takes them up in it
   *  (they still show, frozen, in the turn they came from): all of them in a turn the user started,
   *  and after a chip those the turn before it never took up. */
  untaken_carryover_ids: Set<string>;
  /** In a turn the user started, true until the agent's first prose or its first step move: that
   *  prose is its answer to them, so it stays a reply even when the agent looked something up
   *  first and keeps working after it. */
  awaiting_answer: boolean;
  /** In a turn opened by a message the agent took into the turn it was running, true to the turn's
   *  end: everything it says is shown as a reply. Its answer to a question asked mid-task can come
   *  after a line about the earlier work or a step move, so no single line can be picked out. */
  answering_mid_task: boolean;
  /** The handoff node open in this section: every assistant message from the summary request
   *  on belongs to it, until the switch closes it. */
  open_handoff: HandoffNode | null;
}

function newSection(
  user_event: UserMessageEvent | null,
  key: string,
  is_after_switch: boolean,
  recurrence_divider: RecurrenceDivider | null,
): SectionBuilder {
  return {
    user_event,
    key,
    is_after_switch,
    recurrence_divider,
    steps: new Map(),
    step_order: [],
    entries: [],
    current_step_id: null,
    dormant_step_id: null,
    untaken_carryover_ids: new Set(),
    awaiting_answer: false,
    answering_mid_task: false,
    open_handoff: null,
  };
}

/** True for a transcript event that carries the user's own words: a ``user_message`` with no display
 *  decision, one sent with machine context stripped for display (a seeded chat's first send, or a
 *  turn a harness flushed together with background-task reports), or the
 *  handoff prompt a successor started with (a chip that holds the message the user switched with).
 *  The backend's rule for whether a handoff has anything to summarize (``has_user_turn``), read
 *  here so the page can tell a fresh chat, whose switch needs no dialog, from one with context. */
export function isGenuineUserTurn(event: TranscriptEvent): boolean {
  if (event.type !== "user_message") return false;
  return event.display === undefined || isPromptWithContext(event) || isHandoffPromptChip(event);
}

export function hasUserTurn(events: readonly TranscriptEvent[]): boolean {
  return events.some(isGenuineUserTurn);
}

/** The successor's opening turn, built from the switch that carries the message the user switched
 *  with: folded into the successor's prompt, that message is no event of the transcript's own. Null
 *  for a switch that carries none (a fresh start's message arrives as a turn of its own). */
export function openingTurnOf(event: AgentSwitchEvent): UserMessageEvent | null {
  if (event.message === null || event.message_id === null) return null;
  return {
    type: "user_message",
    event_id: `${event.event_id}:message`,
    timestamp: event.timestamp,
    source: event.source,
    role: "user",
    content: event.message,
  };
}

/** Whether a summary request on the transcript is the chat's live switch's own, rather than one an
 *  earlier switch sent before it was called off: the live switch asked after it was confirmed. Timestamps
 *  that do not parse cannot be told apart, and read as the live switch's. */
export function isLiveHandoffRequest(request: UserMessageEvent, handoff: HandoffState | null): boolean {
  if (handoff === null) return false;
  const requestedAt = Date.parse(request.timestamp);
  const startedAt = Date.parse(handoff.started_at);
  if (Number.isNaN(requestedAt) || Number.isNaN(startedAt)) return true;
  return requestedAt >= startedAt;
}

/** Whether the transcript's live segment holds the live switch's summary request, with no switch
 *  closing it yet: the handoff node the walk builds from it is then the one showing the switch's
 *  progress, and the page needs no node of its own for it. */
export function hasOpenHandoffRequest(events: readonly TranscriptEvent[], handoff: HandoffState | null): boolean {
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (event.type === "agent_switch") return false;
    if (event.type === "user_message" && isHandoffSummaryRequest(event)) return isLiveHandoffRequest(event, handoff);
  }
  return false;
}

/** Whether the live switch has already landed on the transcript: its ``agent_switch`` marker is there while the
 *  chat still delivers to the successor. The walk's node for that switch is then the one showing it, done. */
export function hasLandedLiveSwitch(events: readonly TranscriptEvent[], handoff: HandoffState | null): boolean {
  if (handoff === null) return false;
  const startedAt = Date.parse(handoff.started_at);
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (event.type !== "agent_switch") continue;
    const switchedAt = Date.parse(event.timestamp);
    return !Number.isNaN(switchedAt) && !Number.isNaN(startedAt) && switchedAt >= startedAt;
  }
  return false;
}

/** Whether the tail turn renders as settled (no frontier spinner, closing prose as the reply) for
 *  an agent in this activity state. A compaction counts as settled: an idle compaction runs with no
 *  turn open, and one inside a running turn only hides that turn's frontier until it resumes. */
export function isTailTurnSettled(activityState: string | null | undefined): boolean {
  return activityState === "IDLE" || activityState === COMPACTING_STATE;
}

/** A compaction the agent is running now, by who started it. */
export interface LiveCompaction {
  cause: CompactionCause | null;
}

/** The compaction an agent in this activity state is running, or null when it is not compacting. */
export function liveCompactionOf(
  activityState: string | null | undefined,
  cause: CompactionCause | null | undefined,
): LiveCompaction | null {
  return activityState === COMPACTING_STATE ? { cause: cause ?? null } : null;
}

/** Whether the transcript ends on a compaction that landed: nothing after it but lines that
 *  render nowhere. The running compaction's event is then on the transcript already, so the
 *  walk places no running one beside it. */
function endsOnLandedCompaction(events: readonly TranscriptEvent[]): boolean {
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (event.type !== "user_message") return false;
    if (isStatusUserMessage(event)) return true;
    if (!isNonBoundaryUserMessage(event)) return false;
  }
  return false;
}

/** The latest idle compaction's event id, which the one-time Auto-compact notice sits under. */
function autocompactNoticeAnchorId(events: readonly TranscriptEvent[]): string | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (event.type === "user_message" && isStatusUserMessage(event) && event.compaction_cause === "idle") {
      return event.event_id;
    }
  }
  return null;
}

/** Walk the visible transcript into ordered sections. `toolResults` resolves tk
 *  command outputs (and is reused by the renderer). `isTailSettled` (see
 *  `isTailTurnSettled`) settles the spinner on the tail section. `liveCompaction` (see
 *  `liveCompactionOf`) places the compaction running now where its event will land.
 *  All decoration is derived from the transcript; there is no enrichment argument. */
export function buildSections(
  events: TranscriptEvent[],
  toolResults: Map<string, ToolResultEvent>,
  isTailSettled: boolean,
  liveCompaction: LiveCompaction | null = null,
): SectionView[] {
  const { deco, knownSteps, createdOrder } = buildDecorationMap(events, toolResults);
  const noticeAnchorId = autocompactNoticeAnchorId(events);
  const compactCommands = sweepCompactCommands(events, liveCompaction?.cause ?? null);
  const compactCommandIds = sweepCompactCommandIds(compactCommands);

  const builders: SectionBuilder[] = [];
  let current: SectionBuilder | null = null;
  // Steps open at the end of the prior section, to re-open as carryover.
  let carryover: string[] = [];
  // The primary correlation path: every id-keyed verdict, keyed by the resolved
  // request's own id (PermissionRequestDetails.requestId) -- shared across the
  // whole transcript and looked up per-card at render time, so it is immune to
  // requests being resolved out of the order they were created, and to more
  // than one permission request being batched into one message.
  const resolutionsByRequestId = new Map<string, RequestResolution>();
  // The newest secret request per file that has not resolved yet, so a later request
  // for the same file can mark the earlier card superseded.
  const pendingSecretRequestByFile = new Map<string, string>();
  const secretNotesByRequestId = new Map<string, string>();
  const ensureSection = (
    user_event: UserMessageEvent | null,
    key: string,
    is_after_switch = false,
    recurrence_divider: RecurrenceDivider | null = null,
  ): SectionBuilder => {
    const section = newSection(user_event, key, is_after_switch, recurrence_divider);
    // Re-open carried-over steps at the top of the new section.
    for (const id of carryover) {
      openStep(section, id, /* is_carryover */ true);
    }
    carryover = [];
    builders.push(section);
    return section;
  };
  // Close the current section, carrying its open steps over, and open the next. A turn the user
  // started is a new request, so the carried-over steps wait until the agent takes them up again;
  // any other break continues the request the closed section was answering.
  const breakSection = (
    user_event: UserMessageEvent | null,
    key: string,
    isNewRequest: boolean,
    isAfterSwitch = false,
    recurrenceDivider: RecurrenceDivider | null = null,
  ): void => {
    const previous = current;
    // A step does not cross into another recurrence (spec 7.3).
    carryover = previous === null || recurrenceDivider !== null ? [] : openStepsAtEnd(previous);
    current = ensureSection(user_event, key, isAfterSwitch, recurrenceDivider);
    if (isNewRequest) {
      setCarryoverDormant(current);
      current.awaiting_answer = true;
      current.answering_mid_task = user_event?.delivered_mid_turn === true;
    } else {
      continueCarryover(previous, current);
      current.awaiting_answer = previous?.awaiting_answer ?? false;
      current.answering_mid_task = previous?.answering_mid_task ?? false;
    }
  };

  // The node a switch just closed, until the successor's first turn-making event: the handoff
  // prompt lands on it rather than in the successor's section. Hidden lines the successor's
  // setup sends before the prompt (a model pick's slash commands) leave it armed.
  let lastSwitched: HandoffNode | null = null;
  for (const e of events) {
    if (e.type === "agent_switch" && e.from_harness === SEED_HARNESS) {
      // The chat's first agent taking over from the seed segment, which no agent wrote: nothing
      // was handed off, so no node marks it; the agent's first turn simply opens a section.
      if (current !== null) carryover = openStepsAtEnd(current);
      current = ensureSection(openingTurnOf(e), `section-switch-${e.event_id}`, true);
      continue;
    }
    if (e.type === "agent_switch") {
      // The chat moved to another agent. The switch closes the handoff node the summary
      // request opened (the node stays where the request was, at the end of the retiring
      // agent's last turn); with no request (a fresh start) the switch is the node. The new
      // agent starts fresh, so the switch is a turn boundary: the prior section closes,
      // carrying whatever was still open, and the successor's opens on the message the user
      // switched with when the switch carries it, else with no bubble.
      if (current === null) current = ensureSection(null, "section-pre");
      if (current.open_handoff !== null) {
        current.open_handoff.switch = e;
        lastSwitched = current.open_handoff;
        current.open_handoff = null;
      } else {
        lastSwitched = { key: e.event_id, request: null, events: [], switch: e, prompt: null };
        current.entries.push({ kind: "handoff", node: lastSwitched });
      }
      // The successor starts on the message the user switched with, so a step the retiring
      // agent left open does not take its answer unless it takes the step up.
      breakSection(
        openingTurnOf(e),
        `section-switch-${e.event_id}`,
        /* isNewRequest */ true,
        /* isAfterSwitch */ true,
        e.recurrence_start === undefined ? null : { switch_event_id: e.event_id, start: e.recurrence_start },
      );
      continue;
    }
    if (e.type === "user_message") {
      if (lastSwitched !== null && isHandoffPromptChip(e)) {
        // The prompt the switch started the successor with: it belongs to the handoff, so the
        // node shows it and the successor's section opens on its reply.
        lastSwitched.prompt = e;
        lastSwitched = null;
        continue;
      }
      if (isHandoffSummaryRequest(e)) {
        lastSwitched = null;
        // The chat app asked the agent for its handoff summary: the node opens here and takes
        // the agent's answer, so the pause reads as one thing rather than a chip and a write.
        if (current === null) current = ensureSection(null, "section-pre");
        const node: HandoffNode = { key: e.event_id, request: e, events: [], switch: null, prompt: null };
        current.entries.push({ kind: "handoff", node });
        current.open_handoff = node;
        continue;
      }
      // A granted/denied notification for an earlier permission request. Record
      // the verdict (it reflects on that request's card, not as a user prompt),
      // then treat the notification as the turn boundary it naturally is: the
      // agent blocked on the request and is now resuming, so close the current
      // section -- carrying any open step over -- and open a fresh one. The step
      // then continues in the normal carryover way rather than the same node
      // resuming inline beneath the card. The raw text is not shown (its verdict
      // is on the card), so the new section has no user bubble.
      //
      // The notification's own request id is the correlation key. A
      // notification with NO id (recorded before Imbue Studio embedded ids)
      // attributes nothing -- guessing by arrival order is what swapped
      // verdicts between cards, and an embedded page recovers the verdict
      // from the response log instead (the card's hydration query). The
      // break-with-no-bubble applies either way.
      const resolution = resolutionOf(e);
      if (resolution !== null) {
        lastSwitched = null;
        const requestId = resolutionRequestIdOf(e);
        if (requestId !== null) resolutionsByRequestId.set(requestId, resolution);
        breakSection(null, `section-after-${e.event_id}`, /* isNewRequest */ false);
        continue;
      }
      // The chat app's notice that a secret card was answered: the same break as a
      // permission verdict, keyed by the request's own id (a secret notice always
      // carries one).
      const secretResolution = secretResolutionOf(e);
      if (secretResolution !== null) {
        lastSwitched = null;
        const requestId = secretResolutionRequestIdOf(e);
        if (requestId !== null) resolutionsByRequestId.set(requestId, secretResolution);
        const note = secretResolutionNoteOf(e);
        if (requestId !== null && note !== null) secretNotesByRequestId.set(requestId, note);
        breakSection(null, `section-after-${e.event_id}`, /* isNewRequest */ false);
        continue;
      }
      if (
        current !== null &&
        current.open_handoff !== null &&
        (isSystemChipUserMessage(e) || isNoticeUserMessage(e))
      ) {
        // The handoff node takes the retiring agent's whole summary turn, so a chip landing
        // inside it stays in that turn, at its spot after the node.
        current.entries.push({ kind: "chip", event: e });
        continue;
      }
      if (isStatusUserMessage(e)) {
        if (current === null) current = ensureSection(null, "section-pre");
        const command = compactCommands.byCompactionId.get(e.event_id) ?? null;
        current.entries.push({ kind: "status", part: landedCompaction(e, e.event_id === noticeAnchorId, command) });
        continue;
      }
      if (isNonBoundaryUserMessage(e) || compactCommandIds.has(e.event_id)) {
        // Skill expansions and hidden framework injections (/welcome, image notes, resume
        // markers) render nowhere on the user rail, so they are dropped here, as is the idle
        // sweep's /compact, which its compaction's start chip shows.
        continue;
      }

      // A boundary -- a real user turn, or a system chip or notice (see the
      // module docstring): close the prior section (carrying open steps) and open a new one
      // headed by the message.
      lastSwitched = null;
      breakSection(e, `section-${e.event_id}`, isGenuineUserTurn(e));
      continue;
    }
    if (e.type === "assistant_message") {
      lastSwitched = null;
      if (current === null) current = ensureSection(null, "section-pre");
      if (current.open_handoff !== null) {
        // The retiring agent's answer to the summary request, whole: the node shows it.
        current.open_handoff.events.push(e);
        continue;
      }
      const parsed = parseMessage(e, toolResults);
      // Only step records render in the timeline. A `tk start`/`tk close` on a
      // regular ticket the agent picked up prints the same
      // `Updated <id> -> <status>` line as a step does; skip it (it is neither
      // a `-step-` id nor a known step) rather than mint a phantom node titled
      // with the raw ticket id. Any work batched with that command stays in
      // the step that was already open (or renders inline if none was).
      const knownTransitions = parsed.transitions.filter((t) => isStepId(t.id) || knownSteps.has(t.id));
      const isWorkMessage = parsed.render !== null && isWork(parsed.render);
      // Re-starting the dormant step itself, as the open-steps reminder asks the agent to do before
      // it answers, only says the step is still open: the step stays out of the new turn, so the
      // answer that follows stays a reply, until the agent does real work.
      const dormantId = current.dormant_step_id;
      const onlyRestartsDormant =
        dormantId !== null &&
        !isWorkMessage &&
        knownTransitions.length > 0 &&
        knownTransitions.every((t) => t.status === "in_progress" && t.id === dormantId);
      const stepTransitions = onlyRestartsDormant ? [] : knownTransitions;
      if (current.dormant_step_id !== null && (isWorkMessage || stepTransitions.length > 0)) {
        current.current_step_id = current.dormant_step_id;
        current.dormant_step_id = null;
      }
      // Apply transitions in transcript order so each step node lands at its
      // real position -- a batched `tk close a && tk start b` must keep a's node
      // before b's. Then route this message's content to the step it belongs
      // to: the step it opened (work shares a message with its `tk start`), or
      // else the step that was current before the message (work shares a
      // message with a `tk close` -- it stays in the closing step).
      const stepBefore = current.current_step_id;
      let lastOpened: string | null = null;
      for (const t of stepTransitions) {
        applyTransition(current, t);
        if (t.status === "in_progress") lastOpened = t.id;
      }
      if (stepTransitions.length > 0) current.awaiting_answer = false;
      // Whitespace-only text draws nothing, so it counts as no text.
      if (parsed.render !== null && (parsed.render.text.trim() || parsed.render.tool_calls.length > 0)) {
        if (hasPermissionRequest(parsed.render, toolResults)) {
          // A permission or secret request breaks out of any open step: it must
          // always be directly visible, never collapsed inside a step node. The step
          // stays open (current_step_id is untouched), so work resumed after the user
          // responds keeps grouping under it.
          supersedeOlderSecretRequests(parsed.render, toolResults, pendingSecretRequestByFile, resolutionsByRequestId);
          current.entries.push({ kind: "permission", event: parsed.render });
        } else if ((current.awaiting_answer || current.answering_mid_task) && isProse(parsed.render)) {
          routeMessage(current, parsed.render, null);
          current.awaiting_answer = false;
        } else {
          routeMessage(current, parsed.render, lastOpened ?? stepBefore);
        }
        // The call stays where it was routed; only its images break out, right after it.
        const imageResults = generatedImageResults(parsed.render, toolResults);
        if (imageResults.length > 0) {
          current.entries.push({ kind: "generated_images", event: parsed.render, results: imageResults });
        }
      }
      continue;
    }
    // tool_result events are resolved by id via toolResults; no routing needed.
  }

  // The compaction running now goes where its event will land: at the end of the transcript.
  if (liveCompaction !== null && !endsOnLandedCompaction(events)) {
    if (current === null) current = ensureSection(null, "section-pre");
    current.entries.push({ kind: "status", part: runningCompaction(liveCompaction.cause, compactCommands.running) });
  }

  // Pending roster: created steps that never transitioned anywhere, in
  // transcript (creation) order.
  const transitioned = new Set<string>();
  for (const b of builders) for (const id of b.step_order) transitioned.add(id);
  const pending: { id: string; title: string }[] = createdOrder
    .filter((id) => !transitioned.has(id))
    .map((id) => ({ id, title: deco.get(id)?.title ?? id }));

  const lastBuilder = builders[builders.length - 1];
  return builders.map((b) =>
    finalizeSection(
      b,
      deco,
      resolutionsByRequestId,
      secretNotesByRequestId,
      b === lastBuilder ? pending : [],
      isTailSettled,
      b === lastBuilder,
    ),
  );
}

/** Open (or re-open) a step node as the current step. */
function openStep(section: SectionBuilder, id: string, is_carryover: boolean): void {
  const existing = section.steps.get(id);
  if (existing === undefined) {
    section.steps.set(id, {
      ticket_id: id,
      title: id,
      status: "active",
      summary: null,
      narration: null,
      is_carryover,
      is_frontier: false,
      events: [],
    });
    section.step_order.push(id);
    section.entries.push({ kind: "step", id });
  } else if (existing.status === "done") {
    // Re-opened (a `tk start` on a previously-closed id in this section): it is
    // active again, so it must not keep showing as done/settled.
    existing.status = "active";
    existing.summary = null;
  }
  section.current_step_id = id;
}

/** Keep the step carried over into a new turn out of it until the agent takes it up again
 *  (see SectionBuilder.dormant_step_id). */
function setCarryoverDormant(section: SectionBuilder): void {
  section.dormant_step_id = section.current_step_id;
  section.current_step_id = null;
  section.untaken_carryover_ids = new Set(section.step_order);
}

/** Open `next` on the same request `previous` was answering (after a chip, a notice, or a request's
 *  verdict), which does not change what the agent is answering: a dormant step stays dormant, and
 *  the carried-over steps `previous` never took up stay off `next`'s timeline. */
function continueCarryover(previous: SectionBuilder | null, next: SectionBuilder): void {
  if (previous === null) return;
  if (previous.dormant_step_id !== null) {
    setCarryoverDormant(next);
    return;
  }
  next.untaken_carryover_ids = new Set(untakenCarryoverIds(previous));
  if (next.current_step_id !== null && next.untaken_carryover_ids.has(next.current_step_id)) {
    next.current_step_id = previous.current_step_id;
  }
}

/** The steps in untaken_carryover_ids the agent has not taken up in the section so far. */
function untakenCarryoverIds(section: SectionBuilder): string[] {
  return section.step_order.filter((id) => {
    const node = section.steps.get(id)!;
    return (
      section.untaken_carryover_ids.has(id) &&
      node.status === "active" &&
      node.events.length === 0 &&
      id !== section.current_step_id
    );
  });
}

function applyTransition(section: SectionBuilder, t: { id: string; status: "in_progress" | "closed" }): void {
  if (t.status === "in_progress") {
    openStep(section, t.id, /* is_carryover */ false);
    return;
  }
  // closed
  const node = section.steps.get(t.id);
  if (node !== undefined) {
    node.status = "done";
  } else {
    // A close with no preceding start in this section (e.g. created and closed
    // before any start was observed): still surface it as a done node.
    section.steps.set(t.id, {
      ticket_id: t.id,
      title: t.id,
      status: "done",
      summary: null,
      narration: null,
      is_carryover: false,
      is_frontier: false,
      events: [],
    });
    section.step_order.push(t.id);
    section.entries.push({ kind: "step", id: t.id });
  }
  if (section.current_step_id === t.id) section.current_step_id = null;
}

function routeMessage(section: SectionBuilder, e: AssistantMessageEvent, step_id: string | null): void {
  section.entries.push({ kind: "event", event: e, step_id });
  if (step_id !== null) {
    section.steps.get(step_id)?.events.push(e);
  }
}

/** Ids of steps still open (active, not done) at the end of a section, in
 *  first-appearance order -- the carryover set. */
function openStepsAtEnd(section: SectionBuilder): string[] {
  return section.step_order.filter((id) => section.steps.get(id)!.status === "active");
}

/** Collect each step's closing remarks: the prose it spoke after its last work
 *  in this section. The live frontier step is exempt: nothing has ended it, so
 *  its trailing prose is in-flight narration shown as a caption (see step 3). */
function collectEjectedProse(section: SectionBuilder, frontierId: string | null): Set<string> {
  const ejected = new Set<string>();
  for (const id of section.step_order) {
    if (id === frontierId) continue;
    const events = section.steps.get(id)!.events;
    let lastWorkIdx = -1;
    for (let i = 0; i < events.length; i++) if (isWork(events[i])) lastWorkIdx = i;
    for (let i = lastWorkIdx + 1; i < events.length; i++) {
      if (isProse(events[i])) ejected.add(events[i].event_id);
    }
  }
  return ejected;
}

/** Finalize a section: eject each step's closing prose, pull out the trailing
 *  reply, attribute narration, join decoration, append the pending roster, and
 *  emit items in transcript order. */
function finalizeSection(
  section: SectionBuilder,
  deco: Map<string, Decoration>,
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution>,
  secretNotesByRequestId: ReadonlyMap<string, string>,
  pending: { id: string; title: string }[],
  isTailSettled: boolean,
  is_tail: boolean,
): SectionView {
  // The live frontier step (the open step the agent is actively on) -- the only
  // one that may show a spinner. Computed up front because the live step is
  // treated specially below: prose it just spoke is in-flight narration, not a
  // closing remark, since the step has not closed.
  const frontierId = is_tail && !isTailSettled ? section.current_step_id : null;

  // A fresh start asked for no summary and delivered no prompt: there was no handoff to show, so
  // its node comes off the timeline rather than standing as an empty line.
  section.entries = section.entries.filter((entry) => entry.kind !== "handoff" || !isFreshStartNode(entry.node));

  // A section the agent did nothing in (two boundaries back to back) holds only the steps it
  // carried over, which the next section shows again: drop them rather than show each twice.
  const isUntouched = section.entries.every((entry) => {
    if (entry.kind !== "step") return false;
    const node = section.steps.get(entry.id)!;
    return node.is_carryover && node.status === "active" && node.events.length === 0;
  });
  if (!is_tail && isUntouched) {
    section.entries = [];
    section.steps.clear();
    section.step_order = [];
  }

  // A step left open by an earlier request that the agent never took up in this turn is not part
  // of it: showing it again here would read as the agent going back to it.
  const untakenIds = new Set(untakenCarryoverIds(section));
  if (untakenIds.size > 0) {
    section.entries = section.entries.filter((entry) => entry.kind !== "step" || !untakenIds.has(entry.id));
    section.step_order = section.step_order.filter((id) => !untakenIds.has(id));
    for (const id of untakenIds) section.steps.delete(id);
  }

  // 1. Ejection: prose spoken inside a step AFTER its last work (so it is NOT
  //    narration, which is prose *followed* by more work in the same step). It
  //    is the step's closing remark -- ejected from the step so it renders in
  //    the ungrouped inline stream right after the step node, rather than buried
  //    inside it. (If it is the last thing in the section it becomes the
  //    trailing reply below; see step 2.)
  const ejectedIds = collectEjectedProse(section, frontierId);
  for (const id of section.step_order) {
    const node = section.steps.get(id)!;
    node.events = node.events.filter((ev) => !ejectedIds.has(ev.event_id));
  }

  // 2. Trailing reply: the final run of ungrouped prose -- prose entries after
  //    the reply boundary (the latest of the last real work and the last step
  //    appearance). Including the last step appearance keeps a closing remark
  //    promoted to an inline break the moment the next step starts, rather than
  //    sinking below the timeline. These render below the timeline (not inline).
  let lastWorkEntryIdx = -1;
  let lastStepEntryIdx = -1;
  for (let i = 0; i < section.entries.length; i++) {
    const en = section.entries[i];
    // A permission request or generated images are real (non-tk) activity, so
    // they act as a reply boundary just like a work event -- prose before them
    // stays inline at its spot, not hoisted below the timeline as a reply.
    if (en.kind === "permission" || en.kind === "generated_images") lastWorkEntryIdx = i;
    else if (en.kind === "event" && isWork(en.event)) lastWorkEntryIdx = i;
    // A handoff node bounds the reply too: what the agent said before the switch stays above it.
    else if (en.kind === "step" || en.kind === "handoff") lastStepEntryIdx = i;
    else if (en.kind === "status") {
      const hasLaterContent = section.entries.slice(i + 1).some(isSubsequentTurnActivity);
      if (hasLaterContent) {
        lastWorkEntryIdx = i;
      }
    }
  }
  const replyBoundary = Math.max(lastWorkEntryIdx, lastStepEntryIdx);
  const trailingIds = new Set<string>();
  const trailing_reply: AssistantMessageEvent[] = [];
  let lastTrailingReplyEntryIdx = replyBoundary;
  for (let i = replyBoundary + 1; i < section.entries.length; i++) {
    const en = section.entries[i];
    if (en.kind !== "event" || !isProse(en.event)) continue;
    // Prose the agent just spoke inside the live frontier step is that step's
    // in-flight narration (a caption under the still-spinning step), not the
    // turn's wrap-up reply -- the step has not closed, so there is no reply yet.
    if (en.step_id !== null && en.step_id === frontierId) continue;
    trailing_reply.push(en.event);
    trailingIds.add(en.event.event_id);
    lastTrailingReplyEntryIdx = i;
  }

  // A compaction after the reply follows it below the timeline. With no reply to follow, it
  // stays in the inline stream, where its chips join the turn's last chip row.
  const trailing_status: CompactionPart[] = [];
  const trailingStatusIndices = new Set<number>();
  for (let i = lastTrailingReplyEntryIdx + 1; i < section.entries.length && trailing_reply.length > 0; i++) {
    const en = section.entries[i];
    if (en.kind === "status") {
      trailing_status.push(en.part);
      trailingStatusIndices.add(i);
    }
  }

  // 3. Narration: the latest in-step prose -- the live caption under the step.
  //    For a non-frontier step this is the latest prose followed by more work in
  //    the same step (its trailing closing prose was already ejected in step 1).
  //    For the live frontier step (not ejected) it is simply the last thing the
  //    agent said, so a just-spoken line shows as a caption even before the next
  //    tool call.
  for (const id of section.step_order) {
    const node = section.steps.get(id)!;
    let narration: string | null = null;
    for (const ev of node.events) {
      if (isProse(ev)) narration = ev.text;
    }
    node.narration = narration;
  }

  // 4. Join decoration onto each node. A node with no decoration entry keeps the
  //    raw id as its title and has no summary (its create/tk-step lines scrolled
  //    out of the loaded window -- an accepted loss for very old steps).
  for (const id of section.step_order) {
    const node = section.steps.get(id)!;
    const d = deco.get(id);
    if (d?.title) node.title = d.title;
    if (node.status === "done") node.summary = d?.summary ?? null;
    node.is_frontier = node.ticket_id === frontierId && node.status === "active";
  }

  // 5. Build timeline items by walking the entry skeleton in transcript order.
  //    Each step node is emitted at its first appearance (its transition), so a
  //    step renders at its transcript position even if it carried no work. An
  //    ungrouped event (no step open) or an ejected closing-prose event coalesces
  //    into an inline ungrouped run; an in-step event lives inside its node.
  //    Carryover steps were recorded as the section's first entries, so they
  //    lead the timeline.
  const items: TimelineItem[] = [];
  const emittedSteps = new Set<string>();
  let ungrouped: RunPart[] = [];
  let ungroupedKey = 0;
  const flushUngrouped = (): void => {
    if (ungrouped.length > 0) {
      items.push({ kind: "ungrouped", key: `${section.key}-ung-${ungroupedKey++}`, events: ungrouped });
      ungrouped = [];
    }
  };

  for (let i = 0; i < section.entries.length; i++) {
    const entry = section.entries[i];
    if (entry.kind === "step") {
      flushUngrouped();
      if (!emittedSteps.has(entry.id)) {
        items.push({ kind: "step", step: section.steps.get(entry.id)! });
        emittedSteps.add(entry.id);
      }
    } else if (entry.kind === "permission") {
      // A permission break ends any in-flight ungrouped run and stands as its
      // own always-visible item at its transcript position. Each card looks up
      // its own verdict in resolutionsByRequestId by its own request id.
      flushUngrouped();
      items.push({ kind: "permission", event: entry.event, resolutionsByRequestId, secretNotesByRequestId });
    } else if (entry.kind === "generated_images") {
      flushUngrouped();
      items.push({ kind: "generated_images", event: entry.event, results: entry.results });
    } else if (entry.kind === "chip") {
      // Likewise a chip: it ends any in-flight ungrouped run and stands at its
      // own transcript position.
      flushUngrouped();
      items.push({ kind: "chip", event: entry.event });
    } else if (entry.kind === "status") {
      // A compaction joins the inline run, so its chips share a row with the calls beside it.
      if (!trailingStatusIndices.has(i)) ungrouped.push(entry.part);
    } else if (entry.kind === "handoff") {
      flushUngrouped();
      items.push({ kind: "handoff", node: entry.node });
    } else if (trailingIds.has(entry.event.event_id)) {
      // Trailing reply: rendered below the timeline (see trailing_reply).
    } else if (entry.step_id === null || ejectedIds.has(entry.event.event_id)) {
      // An ungrouped event (no step open) or a step's ejected closing prose:
      // coalesce into an inline run. In-step events render inside the step node.
      ungrouped.push(entry.event);
    }
  }
  flushUngrouped();

  // 6. Pending roster (tail section only): created steps that never started, as
  //    dashed placeholders at the tail, in transcript order.
  if (is_tail) {
    for (const p of pending) {
      items.push({
        kind: "step",
        step: {
          ticket_id: p.id,
          title: p.title,
          status: "pending",
          summary: null,
          narration: null,
          is_carryover: false,
          is_frontier: false,
          events: [],
        },
      });
    }
  }

  return {
    user_event: section.user_event,
    key: section.key,
    is_after_switch: section.is_after_switch,
    recurrence_divider: section.recurrence_divider,
    items,
    trailing_reply,
    trailing_status,
    live_step_id:
      section.open_handoff === null && !section.awaiting_answer && !section.answering_mid_task ? frontierId : null,
  };
}

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type {
  TranscriptEvent,
  ToolResultEvent,
  AssistantMessageEvent,
  AgentSwitchEvent,
  CompactionCause,
  UserMessageEvent,
} from "../models/Response";
import type { HandoffNode, StepNode, TimelineItem } from "./turn-grouping";
import { handoffStateFixture } from "../models/chatSnapshotFixture";
import {
  buildSections,
  hasLandedLiveSwitch,
  hasOpenHandoffRequest,
  hasUserTurn,
  isTailTurnSettled,
  liveCompactionOf,
  type LiveCompaction,
} from "./turn-grouping";
import { landedCompaction, runningCompaction } from "./compaction-chips";
import type { RequestResolution } from "./message-classification";

function userMsg(
  ts: string,
  content: string,
  id = `u-${ts}`,
  extra: Partial<UserMessageEvent> = {},
): UserMessageEvent {
  return { timestamp: ts, type: "user_message", event_id: id, source: "test", role: "user", content, ...extra };
}

/** A compaction's "Context was compacted" status event. */
function compacted(ts: string, id: string, cause?: CompactionCause): UserMessageEvent {
  return userMsg(ts, "Context was compacted", id, {
    role: "system",
    display: "status",
    non_turn_tail: true,
    ...(cause === undefined ? {} : { compaction_cause: cause }),
  });
}

function assistantText(ts: string, text: string, id = `a-${ts}`): AssistantMessageEvent {
  return {
    timestamp: ts,
    type: "assistant_message",
    event_id: id,
    source: "test",
    model: "m",
    text,
    tool_calls: [],
    stop_reason: null,
    usage: null,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
  };
}

/** A non-tk work message: one tool call, no prose. */
function workMsg(ts: string, toolName: string, callId: string, id = `a-${callId}`): AssistantMessageEvent {
  return {
    timestamp: ts,
    type: "assistant_message",
    event_id: id,
    source: "test",
    model: "m",
    text: "",
    tool_calls: [{ tool_call_id: callId, tool_name: toolName, input_chars: 12 }],
    stop_reason: null,
    usage: null,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
  };
}

/** A tk lifecycle command as it appears in the transcript: a Bash tool call carrying the
 *  backend's hidden decision and the resident `tk_command` stamp. */
function tkMsg(ts: string, command: string, callId: string, id = `a-${callId}`): AssistantMessageEvent {
  return bashMsg(ts, command, callId, id, "hidden");
}

/** A plain Bash command (e.g. a look-alike merely mentioning a tk verb): the backend
 *  stamps NO display decision, so it renders as ordinary work. */
function bashMsg(
  ts: string,
  command: string,
  callId: string,
  id = `a-${callId}`,
  display?: "hidden",
): AssistantMessageEvent {
  return {
    timestamp: ts,
    type: "assistant_message",
    event_id: id,
    source: "test",
    model: "m",
    text: "",
    tool_calls: [
      {
        tool_call_id: callId,
        tool_name: "Bash",
        input_chars: JSON.stringify({ command }).length,
        // The backend stamps the command resident exactly when it carries a tk lifecycle
        // verb -- which is also when it stamps the hidden decision these fixtures model.
        ...(display ? { display, tk_command: command } : {}),
      },
    ],
    stop_reason: null,
    usage: null,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
  };
}

/** The codex form of a tk lifecycle command: a code-mode `exec` call whose stamped
 *  tk_command is the inner shell command the backend unwrapped from the JS program. */
function codexTkMsg(ts: string, command: string, callId: string, id = `a-${callId}`): AssistantMessageEvent {
  return {
    ...tkMsg(ts, command, callId, id),
    tool_calls: [
      {
        tool_call_id: callId,
        tool_name: "exec",
        input_chars: 64,
        tk_command: command,
        display: "hidden",
      },
    ],
  };
}

/** A permission-request message: a Bash latchkey POST to the reserved host,
 *  optionally carrying explanatory prose alongside the call. */
function permissionMsg(ts: string, callId: string, text = "", id = `a-${callId}`): AssistantMessageEvent {
  return {
    timestamp: ts,
    type: "assistant_message",
    event_id: id,
    source: "test",
    model: "m",
    text,
    tool_calls: [
      {
        tool_call_id: callId,
        tool_name: "Bash",
        input_chars: 96,
        display: "permission_request",
      },
    ],
    stop_reason: null,
    usage: null,
    is_auth_error: false,
    is_api_error: false,
    api_error_kind: null,
    is_provider_fault: false,
  };
}

/** A secret-request message: the request script run as a Bash call, carrying the
 *  backend's `secret_request` display decision. */
function secretMsg(ts: string, callId: string, id = `a-${callId}`): AssistantMessageEvent {
  return {
    ...permissionMsg(ts, callId, "", id),
    tool_calls: [{ tool_call_id: callId, tool_name: "Bash", input_chars: 140, display: "secret_request" }],
  };
}

/** The result of a filed secret request: the echoed object, structured as `secret_request`. */
function secretResult(ts: string, callId: string, requestId: string, file: string): ToolResultEvent {
  return {
    timestamp: ts,
    type: "tool_result",
    event_id: `r-${callId}`,
    source: "test",
    tool_call_id: callId,
    tool_name: "Bash",
    output_chars: 200,
    is_error: false,
    secret_request: { request_id: requestId, file, env_path: `data/.secrets/${file}.env`, variables: ["A"] },
  };
}

function result(ts: string, callId: string, output: string): ToolResultEvent {
  // Mirror the backend: a parseable response object rides along structured as
  // `permission_request`, the only field the card reads.
  let permissionRequest: Record<string, unknown> | undefined;
  const start = output.indexOf("{");
  if (start >= 0) {
    try {
      const parsed: unknown = JSON.parse(output.slice(start));
      if (typeof parsed === "object" && parsed !== null) permissionRequest = parsed as Record<string, unknown>;
    } catch {
      permissionRequest = undefined;
    }
  }
  return {
    timestamp: ts,
    type: "tool_result",
    event_id: `r-${callId}`,
    source: "test",
    tool_call_id: callId,
    tool_name: "test",
    output_chars: output.length,
    // These fixtures' outputs are tk decoration / step-id echoes, which the backend
    // stamps resident verbatim.
    tk_stamp: output,
    is_error: false,
    ...(permissionRequest === undefined ? {} : { permission_request: permissionRequest }),
  };
}

// tk stdout decoration helpers (the lines tk prints; see system/vendor/tk/ticket)

/** `tk start` output: the transition line plus, for a step, its title line. */
function startOut(id: string, title?: string): string {
  const base = `Updated ${id} -> in_progress`;
  return title === undefined ? base : `${base}\ntk-step ${id} title: ${title}`;
}

/** `tk close` output: the transition line plus, for a step, its title + summary. */
function closeOut(id: string, title?: string, summary?: string): string {
  let out = `Updated ${id} -> closed`;
  if (title !== undefined) out += `\ntk-step ${id} title: ${title}`;
  if (summary !== undefined) out += `\ntk-step ${id} summary: ${summary}`;
  return out;
}

/** Build the toolResults map from the event list (as ChatPanel does) and run.
 *  No enrichment argument -- structure and decoration both come from the walk. */
function run(events: TranscriptEvent[], isTailSettled = true, liveCompaction: LiveCompaction | null = null) {
  const toolResults = new Map<string, ToolResultEvent>();
  for (const e of events) {
    if (e.type === "tool_result") toolResults.set(e.tool_call_id, e);
  }
  return buildSections(events, toolResults, isTailSettled, liveCompaction);
}

function stepItems(items: TimelineItem[]): StepNode[] {
  return items.filter((i): i is { kind: "step"; step: StepNode } => i.kind === "step").map((i) => i.step);
}

/** The event ids of every inline (ungrouped) part, in order. */
function ungroupedIds(items: TimelineItem[]): string[] {
  return items.flatMap((item) =>
    item.kind === "ungrouped" ? item.events.flatMap((part) => ("event_id" in part ? [part.event_id] : [])) : [],
  );
}

describe("bug fixes", () => {
  // Work done before the first step must not vanish.
  it("renders tool calls done before the first step in an ungrouped item", () => {
    const events = [
      userMsg("t0", "go"),
      workMsg("t1", "Read", "tc-read"),
      result("t2", "tc-read", "file contents"),
      tkMsg("t3", "tk start s1", "tc-start"),
      result("t4", "tc-start", startOut("s1", "Do it")),
      workMsg("t5", "Edit", "tc-edit"),
      result("t6", "tc-edit", "ok"),
    ];
    const sections = run(events);
    expect(sections).toHaveLength(1);
    const items = sections[0].items;
    expect(items[0].kind).toBe("ungrouped");
    const ung = items[0] as { kind: "ungrouped"; events: AssistantMessageEvent[] };
    expect(ung.events.map((e) => e.event_id)).toEqual(["a-tc-read"]);
    expect(items[1].kind).toBe("step");
    const step = (items[1] as { kind: "step"; step: StepNode }).step;
    expect(step.ticket_id).toBe("s1");
    expect(step.title).toBe("Do it");
    expect(step.events.map((e) => e.event_id)).toEqual(["a-tc-edit"]);
  });

  // A started step renders in its transcript position, never hoisted up.
  it("positions an in-progress step after earlier closed steps, not at the top", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start a", "t-a-start"),
      result("t1", "t-a-start", startOut("a", "A")),
      workMsg("t2", "Edit", "w-a"),
      result("t2", "w-a", "ok"),
      tkMsg("t3", "tk close a", "t-a-close"),
      result("t3", "t-a-close", closeOut("a", "A", "did a")),
      tkMsg("t4", "tk start b", "t-b-start"),
      result("t4", "t-b-start", startOut("b", "B")),
      workMsg("t5", "Edit", "w-b"),
      result("t5", "w-b", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps.map((s) => s.ticket_id)).toEqual(["a", "b"]);
    expect(steps[0].status).toBe("done");
    expect(steps[1].status).toBe("active");
    expect(steps[1].is_frontier).toBe(true);
  });
});

describe("step ordering edge cases", () => {
  // A step closed without ever being started -- and thus with no work events --
  // must still render at its transcript position, not be shoved below a later
  // step that does have work. p5jc closes (no work) before ts53 starts.
  it("positions a no-work step at its transition spot, not below a later working step", () => {
    const events = [
      userMsg("t0", "set up my inbox view"),
      tkMsg("t1", "tk start nzb4", "k1"),
      result("t1", "k1", startOut("nzb4", "First")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      tkMsg("t3", "tk close nzb4", "k2"),
      result("t3", "k2", closeOut("nzb4", "First", "did first")),
      // p5jc is closed directly, with no start and no work.
      tkMsg("t4", "tk close p5jc", "k3"),
      result("t4", "k3", closeOut("p5jc", "Second", "did second")),
      tkMsg("t5", "tk start ts53", "k4"),
      result("t5", "k4", startOut("ts53", "Third")),
      assistantText("t6", "Now let me fetch a sample.", "narr"),
      workMsg("t7", "Bash", "w2"),
      result("t7", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps.map((s) => s.ticket_id)).toEqual(["nzb4", "p5jc", "ts53"]);
    expect(steps[1].status).toBe("done"); // p5jc: done, in the middle
    expect(steps[2].status).toBe("active"); // ts53: active, at the bottom
  });
});

describe("decoration from the transcript", () => {
  it("groups a step's work and shows its title and close summary from tk stdout", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Fix it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      tkMsg("t3", "tk close s1", "t2"),
      result("t3", "t2", closeOut("s1", "Fix it", "Fixed the bug")),
    ];
    const sections = run(events);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].title).toBe("Fix it");
    expect(steps[0].status).toBe("done");
    expect(steps[0].summary).toBe("Fixed the bug");
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-w1"]);
  });

  // pi's shell tool is lowercase `bash` (not claude's `Bash` / codex's `exec`); its tk
  // lifecycle calls must still be recognised as step markers, or the pi step timeline
  // would render nothing.
  it("recognises a lowercase pi `bash` tk call as a step marker", () => {
    const piTk = (ts: string, command: string, callId: string): AssistantMessageEvent => ({
      ...tkMsg(ts, command, callId),
      tool_calls: [
        { tool_call_id: callId, tool_name: "bash", input_chars: 24, tk_command: command, display: "hidden" },
      ],
    });
    const events = [
      userMsg("t0", "go"),
      piTk("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Fix it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      piTk("t3", "tk close s1", "t2"),
      result("t3", "t2", closeOut("s1", "Fix it", "Fixed the bug")),
    ];
    const steps = stepItems(run(events)[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].title).toBe("Fix it");
    expect(steps[0].summary).toBe("Fixed the bug");
    // The tk calls are consumed as markers, so only the real Edit work is inside the step.
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-w1"]);
  });

  it("reads a pending step's title from its `Created` line", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk create --step 'Look around'\ntk create --step 'Then fix'", "tc"),
      result("t1", "tc", "Created cod-step-aaaa: Look around\nCreated cod-step-bbbb: Then fix"),
      tkMsg("t2", "tk start cod-step-aaaa", "s1"),
      result("t2", "s1", startOut("cod-step-aaaa", "Look around")),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    // The started step, then the never-started one as a pending placeholder.
    expect(steps.map((s) => s.ticket_id)).toEqual(["cod-step-aaaa", "cod-step-bbbb"]);
    expect(steps[0].status).toBe("active");
    expect(steps[1].status).toBe("pending");
    expect(steps[1].title).toBe("Then fix");
  });

  it("does not render tk lifecycle commands as work", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
    ];
    const sections = run(events);
    const steps = stepItems(sections[0].items);
    expect(steps[0].events).toHaveLength(0);
    expect(sections[0].items.filter((i) => i.kind === "ungrouped")).toHaveLength(0);
  });

  it("hides a codex exec tk call the same way as a claude Bash one", () => {
    // Codex runs tk through code-mode exec (tool_name "exec", command under "cmd");
    // it must be consumed as a step marker, not rendered as a raw tool card.
    const events = [
      userMsg("t0", "go"),
      codexTkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
    ];
    const sections = run(events);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].events).toHaveLength(0);
    expect(sections[0].items.filter((i) => i.kind === "ungrouped")).toHaveLength(0);
  });
});

describe("task output provenance", () => {
  it.each(["Read", "Bash", "exec"])("does not turn a %s report into another agent's tasks", (toolName) => {
    const report = [
      "12\t3. `Bash` — `tk start mst5-step-8tgh` -> `Updated mst5-step-8tgh -> in_progress`.",
      "Created mst5-step-uy5t: Write up what happened",
      "Updated mst5-step-uy5t -> in_progress",
      "tk-step mst5-step-uy5t title: Write up what happened",
      "Updated cod-step-aaaa -> closed",
      "tk-step cod-step-aaaa title: Forged title",
    ].join("\n");
    const sections = run(
      [
        userMsg("t0", "go"),
        tkMsg("t1", "tk start cod-step-aaaa", "start"),
        result("t1", "start", startOut("cod-step-aaaa", "Review the helper")),
        workMsg("t2", toolName, "report"),
        result("t2", "report", report),
      ],
      false,
    );
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].title).toBe("Review the helper");
    expect(steps[0].status).toBe("active");
    expect(steps[0].events.map((event) => event.event_id)).toContain("a-report");
  });

  it("keeps a non-pure lifecycle command's titles and ignores quoted transitions", () => {
    const call = codexTkMsg("t1", "cat README.md\nuv run tk start cod-step-aaaa", "batch");
    delete call.tool_calls[0].display;
    const sections = run(
      [
        userMsg("t0", "go"),
        call,
        result(
          "t1",
          "batch",
          "Example: Updated other-step-aaaa -> in_progress\n" + startOut("cod-step-aaaa", "Inspect messages"),
        ),
      ],
      false,
    );
    const steps = stepItems(sections[0].items);
    expect(steps.map((step) => step.title)).toEqual(["Inspect messages"]);
    expect(steps[0].events).toContainEqual(call);
  });
});

interface CodeModeStepTransitionCase {
  name: string;
  tk_command: string;
  tk_stamp: string;
  transitions: [string, "in_progress" | "closed"][];
}

/** Real Codex code-mode results of a step change batched with other work, with the stamp the
 *  backend parser makes of each (its own test pins that stamp against the same file). */
const CODE_MODE_STEP_TRANSITIONS = JSON.parse(
  readFileSync(
    join(__dirname, "../../../imbue/chat/harnesses/codex/testdata/code_mode_step_transitions.json"),
    "utf8",
  ),
) as CodeModeStepTransitionCase[];

describe("codex code-mode step changes", () => {
  it.each(CODE_MODE_STEP_TRANSITIONS.map((testCase) => [testCase.name, testCase]))(
    "moves the steps of %s",
    (_name, testCase) => {
      const sections = run(
        [
          userMsg("t0", "go"),
          codexTkMsg("t1", testCase.tk_command, "batch"),
          result("t1", "batch", testCase.tk_stamp),
        ],
        false,
      );
      const statusById = new Map(stepItems(sections[0].items).map((step) => [step.ticket_id, step.status]));
      const expected = new Map(
        testCase.transitions.map(([id, status]) => [id, status === "closed" ? "done" : "active"] as const),
      );
      expect(statusById).toEqual(expected);
    },
  );
});

describe("historical input fallback", () => {
  // Pre-redesign transcripts predate the tk stdout decoration lines. Titles live
  // in the batched `S1=$(tk create --step "...")` command input (the id was
  // captured into a shell var and only the var=id echo reaches the output);
  // summaries live in the `tk close <id> "summary"` input. The fallback recovers
  // both -- titles by zipping the create titles onto the echoed ids in order.
  it("recovers titles (batched create) and a close summary from old-format inputs", () => {
    const batchedCreate =
      'S1=$(tk create --step "Locate the folder")\n' +
      'S2=$(tk create --step "Read the docs")\n' +
      'echo "S1=$S1"; echo "S2=$S2"';
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", batchedCreate, "tc"),
      result("t1", "tc", "S1=cod-step-6xo5\nS2=cod-step-uazv"),
      tkMsg("t2", "tk start cod-step-6xo5", "s1"),
      result("t2", "s1", "Updated cod-step-6xo5 -> in_progress"),
      workMsg("t3", "Edit", "w1"),
      result("t3", "w1", "ok"),
      tkMsg("t4", 'tk close cod-step-6xo5 "Found and read it all."', "c1"),
      result("t4", "c1", "Updated cod-step-6xo5 -> closed"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    const located = steps.find((s) => s.ticket_id === "cod-step-6xo5")!;
    expect(located.title).toBe("Locate the folder"); // recovered from create input
    expect(located.status).toBe("done");
    expect(located.summary).toBe("Found and read it all."); // recovered from close input
    // The never-started second step shows as a pending placeholder, titled.
    const pending = steps.find((s) => s.ticket_id === "cod-step-uazv")!;
    expect(pending.status).toBe("pending");
    expect(pending.title).toBe("Read the docs");
  });

  // agy's `run_command` keeps its command under `CommandLine`.
  it("recovers decoration from an agy-shaped tool call", () => {
    const agyMsg = (ts: string, command: string, callId: string): AssistantMessageEvent => ({
      ...tkMsg(ts, command, callId),
      tool_calls: [
        {
          tool_call_id: callId,
          tool_name: "run_command",
          input_chars: 48,
          tk_command: command,
          display: "hidden" as const,
        },
      ],
    });
    const events = [
      userMsg("t0", "go"),
      agyMsg("t1", 'S1=$(tk create --step "Build the app")\necho "S1=$S1"', "tc"),
      result("t1", "tc", "S1=agy-step-aaaa"),
      agyMsg("t2", 'tk close agy-step-aaaa "Shipped it."', "c1"),
      result("t2", "c1", "Updated agy-step-aaaa -> closed"),
    ];
    const sections = run(events, /* idle */ false);
    const step = stepItems(sections[0].items).find((s) => s.ticket_id === "agy-step-aaaa")!;
    expect(step.title).toBe("Build the app");
    expect(step.summary).toBe("Shipped it.");
  });
});

describe("narration and close-time ejection", () => {
  it("keeps mid-work narration in the step, not as the reply", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      assistantText("t2", "Found it, patching now.", "narr"),
      workMsg("t3", "Edit", "w1"),
      result("t3", "w1", "ok"),
      assistantText("t4", "Done.", "reply"),
    ];
    const sections = run(events);
    const steps = stepItems(sections[0].items);
    expect(steps[0].narration).toBe("Found it, patching now.");
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["reply"]);
  });

  // The live moment after the agent starts a step and speaks, but before it has
  // issued any tool call: the prose is the step's in-flight narration (a caption
  // under the still-spinning step), NOT the below-timeline wrap-up reply.
  it("shows a live step's just-spoken prose as narration before any tool call", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      assistantText("t2", "Looking into it now.", "narr"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].is_frontier).toBe(true);
    expect(steps[0].narration).toBe("Looking into it now.");
    // Not ejected into an inline run, and not the below-timeline reply.
    expect(sections[0].items.filter((i) => i.kind === "ungrouped")).toHaveLength(0);
    expect(sections[0].trailing_reply).toHaveLength(0);
  });

  // Same live step, after it has done work and then spoken again: the caption
  // tracks the LATEST line, not the earlier prose that happened to precede work.
  it("updates a live step's narration to the latest prose after its work", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      assistantText("t2", "Patching now.", "narr1"),
      workMsg("t3", "Edit", "w1"),
      result("t3", "w1", "ok"),
      assistantText("t4", "Checking the result.", "narr2"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps[0].is_frontier).toBe(true);
    expect(steps[0].narration).toBe("Checking the result.");
    expect(sections[0].trailing_reply).toHaveLength(0);
  });

  // A reply still being written goes where its words will land: in the live step, which is
  // where prose the agent speaks next joins.
  it("names the live step as the one the agent's next words join", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
    ];
    expect(run(events, /* idle */ false)[0].live_step_id).toBe("s1");
    expect(run(events, /* idle */ true)[0].live_step_id).toBeNull();
  });

  // A step carried over a user message shows in both sections; only the tail's copy is live.
  it("names only the tail section's copy of a carried-over step as live", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "also check this"),
      assistantText("t3a", "Sure, checking it too.", "ans"),
      workMsg("t4", "Read", "w2"),
      result("t4", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.live_step_id)).toEqual([null, "s1"]);
  });

  // A step the agent left open belongs to the earlier request: an answer to the user's next
  // message is the turn's reply, not that step's narration, while it is written and once it lands.
  it("keeps a step left open by an earlier turn out of the next turn's answer", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "what's the difference between RAM and disk?"),
      assistantText("t4", "RAM is short-term memory; disk keeps files.", "ans"),
    ];
    const writing = run(events.slice(0, -1), /* idle */ false);
    expect(writing[1].live_step_id).toBeNull();

    const landed = run(events, /* idle */ true);
    expect(landed[1].trailing_reply.map((e) => e.event_id)).toEqual(["ans"]);
    // The step stays where it was left, frozen, and is not drawn again in a turn that never took it up.
    expect(stepItems(landed[1].items)).toHaveLength(0);
    expect(stepItems(landed[0].items).map((step) => step.ticket_id)).toEqual(["s1"]);
  });

  // The agent working while the carried-over step is open takes it up again.
  it("takes a carried-over step up again once the agent works in it", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      userMsg("t3", "keep going"),
      assistantText("t4", "Looking at the cache next.", "narr"),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections[1].live_step_id).toBe("s1");
    expect(stepItems(sections[1].items)[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // The open-steps reminder asks the agent to re-start a step it means to keep working on, which it
  // does before answering. That only says the step is still open: the answer stays the turn's reply,
  // and the step joins the turn with the agent's next real work.
  it("keeps the answer out of a carried-over step the agent re-starts before answering", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "what's the difference between RAM and disk?"),
      tkMsg("t4", "tk start s1", "t4"),
      result("t4", "t4", startOut("s1", "Check overall disk usage")),
      assistantText("t5", "RAM is short-term memory; disk keeps files. Back to the cleanup.", "ans"),
    ];
    const answering = run(events, /* idle */ false);
    expect(answering[1].live_step_id).toBeNull();

    const idle = run(events, /* idle */ true);
    expect(idle[1].trailing_reply.map((e) => e.event_id)).toEqual(["ans"]);
    expect(stepItems(idle[1].items)).toHaveLength(0);

    const working = run(
      [
        ...events,
        assistantText("t6", "Looking at the cache next.", "narr"),
        workMsg("t7", "Bash", "w2"),
        result("t7", "w2", "ok"),
      ],
      /* idle */ false,
    );
    const inlineIds = ungroupedIds(working[1].items);
    expect(inlineIds).toContain("ans");
    expect(working[1].live_step_id).toBe("s1");
    expect(stepItems(working[1].items)[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // The agent often looks something up before answering, then goes back to the earlier work. The
  // lookup takes the carried-over step up, but the answer is still the reply to the user's message.
  it("keeps the answer out of a carried-over step the agent works in before answering", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "how big is the cache?"),
      workMsg("t4", "Bash", "w2"),
      result("t4", "w2", "ok"),
      assistantText("t5", "The cache is 4 GB. Back to the cleanup.", "ans"),
      assistantText("t6", "Looking at old logs next.", "narr"),
      workMsg("t7", "Bash", "w3"),
      result("t7", "w3", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const inlineIds = ungroupedIds(sections[1].items);
    expect(inlineIds).toEqual(["ans"]);
    const step = stepItems(sections[1].items)[0];
    expect(step.events.map((e) => e.event_id)).toEqual(["a-w2", "narr", "a-w3"]);
    expect(step.narration).toBe("Looking at old logs next.");
    expect(sections[1].live_step_id).toBe("s1");

    // While the answer is still being written, it streams as a reply, not under the step.
    expect(run(events.slice(0, 8), /* idle */ false)[1].live_step_id).toBeNull();
  });

  // Moving a step is the agent taking up the work, so what it says after that is the step's.
  it("treats prose after a step move in a new turn as the step's narration", () => {
    const events = [
      userMsg("t0", "add a login page"),
      tkMsg("t1", "tk start s2", "t1"),
      result("t1", "t1", startOut("s2", "Build the login page")),
      workMsg("t2", "Read", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "The routes live in one file; adding the page there.", "narr"),
      workMsg("t4", "Edit", "w2"),
      result("t4", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const step = stepItems(sections[0].items)[0];
    expect(step.events.map((e) => e.event_id)).toEqual(["a-w1", "narr", "a-w2"]);
    expect(step.narration).toBe("The routes live in one file; adding the page there.");
  });

  // A message sent while the agent works reaches it inside the turn it is running. Its answer can
  // come after a step move and a lookup, so every line it writes from
  // there to the turn's end is a reply; its work still groups under the steps.
  it("shows every line after a message sent mid-task, when the answer follows a step move", () => {
    const events = [
      userMsg("t0", "summarize each app"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Summarize the chat app")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "which app folder is the biggest?", "q", { delivered_mid_turn: true }),
      tkMsg("t4", "tk close s1 done; tk start s2", "t4"),
      result(
        "t4",
        "t4",
        `${closeOut("s1", "Summarize the chat app", "Read it")}\n${startOut("s2", "Summarize the data library")}`,
      ),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
      assistantText("t6", "The chat folder is the biggest, at 92 KB.", "ans"),
      workMsg("t7", "Read", "w3"),
      result("t7", "w3", "ok"),
      assistantText("t8", "Six of the ten apps are done.", "narr"),
      workMsg("t9", "Bash", "w4"),
      result("t9", "w4", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const inlineIds = ungroupedIds(sections[1].items);
    expect(inlineIds).toEqual(["ans", "narr"]);
    const step = stepItems(sections[1].items).find((s) => s.ticket_id === "s2")!;
    expect(step.events.map((e) => e.event_id)).toEqual(["a-w2", "a-w3", "a-w4"]);
    expect(step.narration).toBeNull();
    expect(sections[1].live_step_id).toBeNull();
  });

  it("shows the answer to a message sent mid-task after a line about the earlier work", () => {
    const events = [
      userMsg("t0", "summarize each app"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Summarize the data library")),
      workMsg("t2", "Read", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "which app folder is the biggest?", "q", { delivered_mid_turn: true }),
      assistantText("t4", "The data library summary didn't save, so I'm adding it again.", "old"),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
      tkMsg("t6", "tk close s1 done; tk start s2", "t6"),
      result(
        "t6",
        "t6",
        `${closeOut("s1", "Summarize the data library", "Read it")}\n${startOut("s2", "Summarize files")}`,
      ),
      assistantText("t7", "The chat folder is the biggest, at 92 KB.", "ans"),
      workMsg("t8", "Bash", "w3"),
      result("t8", "w3", "ok"),
    ];
    const sections = run(events, /* idle */ true);
    const visibleIds = [...ungroupedIds(sections[1].items), ...sections[1].trailing_reply.map((e) => e.event_id)];
    expect(visibleIds).toEqual(["old", "ans"]);
    expect(stepItems(sections[1].items).flatMap((s) => s.events.map((e) => e.event_id))).not.toContain("ans");
  });

  // A finished background task's notice continues the turn it lands in, so it keeps showing every line.
  it("keeps showing every line after a message sent mid-task past a background task's notice", () => {
    const events = [
      userMsg("t0", "summarize each app"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Summarize the chat app")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "how long will this take?", "q", { delivered_mid_turn: true }),
      workMsg("t4", "Bash", "w2"),
      result("t4", "w2", "ok"),
      notice("t5", "n1"),
      workMsg("t6", "Bash", "w3"),
      result("t6", "w3", "ok"),
      assistantText("t7", "About two more minutes; the build is done.", "ans"),
      workMsg("t8", "Bash", "w4"),
      result("t8", "w4", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const afterNotice = sections[2];
    expect(afterNotice.user_event?.event_id).toBe("n1");
    const inlineIds = ungroupedIds(afterNotice.items);
    expect(inlineIds).toEqual(["ans"]);
    expect(stepItems(afterNotice.items).flatMap((s) => s.events.map((e) => e.event_id))).not.toContain("ans");
    expect(afterNotice.live_step_id).toBeNull();
  });

  // Agents often write `cd x && tk close s1`, which the step hooks refuse before it runs. The refused
  // call did no work, so a finding said just before it is still the step's closing remark.
  it("shows a line said before a refused tk call and the close that follows as the step's closing remark", () => {
    const refusedClose: AssistantMessageEvent = {
      ...bashMsg("t4", "cd /repo && tk close s1 done", "t4"),
      tool_calls: [
        {
          ...bashMsg("t4", "cd /repo && tk close s1 done", "t4").tool_calls[0],
          tk_command: "cd /repo && tk close s1 done",
        },
      ],
    };
    const events = [
      userMsg("t0", "summarize each app; tell me anything surprising"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Read the shorter app write-ups")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "Datalib stays off by default, and its server can run shell commands.", "finding"),
      refusedClose,
      { ...result("t4", "t4", ""), is_error: true, tk_stamp: undefined },
      tkMsg("t5", "tk close s1 done; tk start s2", "t5"),
      result(
        "t5",
        "t5",
        `${closeOut("s1", "Read the shorter app write-ups", "Read them")}\n${startOut("s2", "Read the rest")}`,
      ),
      workMsg("t6", "Bash", "w2"),
      result("t6", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const inlineIds = ungroupedIds(sections[0].items);
    expect(inlineIds).toEqual(["finding"]);
    expect(stepItems(sections[0].items)[0].events.map((e) => e.event_id)).toEqual(["a-w1"]);
  });

  // A chained command whose own work failed before tk ran (no hook refused it) is real work.
  it("still shows a chained tk call whose own work failed", () => {
    const chained = bashMsg("t2", "uv run pytest && tk close s1 done", "t2");
    const events = [
      userMsg("t0", "run the tests"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Run the tests")),
      { ...chained, tool_calls: [{ ...chained.tool_calls[0], tk_command: "uv run pytest && tk close s1 done" }] },
      { ...result("t2", "t2", ""), is_error: true, error_snippet: "FAILED test_x.py::test_y", tk_stamp: undefined },
    ];
    const sections = run(events, /* idle */ false);
    expect(stepItems(sections[0].items)[0].events.map((e) => e.event_id)).toEqual(["a-t2"]);
  });

  // Sent after the agent stopped (a Stop, or a turn's end), a message starts a new turn: once the agent
  // takes up a step, its progress lines stay that step's captions.
  it("keeps progress lines in the steps after a message that started a new turn", () => {
    const events = [
      userMsg("t0", "summarize each app"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Summarize the chat app")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "keep going"),
      tkMsg("t4", "tk close s1 done; tk start s2", "t4"),
      result(
        "t4",
        "t4",
        `${closeOut("s1", "Summarize the chat app", "Read it")}\n${startOut("s2", "Summarize the data library")}`,
      ),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
      assistantText("t6", "Six of the ten apps are done.", "narr"),
      workMsg("t7", "Bash", "w3"),
      result("t7", "w3", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const step = stepItems(sections[1].items).find((s) => s.ticket_id === "s2")!;
    expect(step.events.map((e) => e.event_id)).toEqual(["a-w2", "narr", "a-w3"]);
    expect(sections[1].live_step_id).toBe("s2");
  });

  // Moving a step ends the carried-over step's claim on the turn without taking it up: the agent
  // closing it and answering leaves the answer as the turn's reply.
  it("leaves a carried-over step out of the turn once the agent moves a step", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      userMsg("t3", "never mind, what's RAM?"),
      tkMsg("t4", "tk close s1", "c1"),
      result("t4", "c1", closeOut("s1", "Check overall disk usage", "Stopped early")),
      assistantText("t5", "RAM is short-term memory.", "ans"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections[1].live_step_id).toBeNull();
    expect(stepItems(sections[1].items)[0].status).toBe("done");
    expect(sections[1].trailing_reply.map((e) => e.event_id)).toEqual(["ans"]);
  });

  // Closing another step left open earlier is the agent back on that request: the step still
  // open is current again, so the work that follows joins it.
  it("takes a carried-over step up again once the agent closes another one left open", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      tkMsg("t2", "tk start s2", "t2"),
      result("t2", "t2", startOut("s2", "Clear the cache")),
      userMsg("t3", "keep going"),
      tkMsg("t4", "tk close s1", "c1"),
      result("t4", "c1", closeOut("s1", "Check overall disk usage", "Checked")),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections[1].live_step_id).toBe("s2");
    expect(stepItems(sections[1].items).map((step) => [step.ticket_id, step.status])).toEqual([
      ["s1", "done"],
      ["s2", "active"],
    ]);
    expect(stepItems(sections[1].items)[1].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // Starting another step moves on without taking the carried-over one up, so the new turn draws
  // only the step it works in.
  it("draws only the new step when the agent starts another one in the next turn", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      userMsg("t3", "do the photos instead"),
      tkMsg("t4", "tk start s2", "t2"),
      result("t4", "t2", startOut("s2", "Sort the photos")),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(stepItems(sections[0].items).map((step) => step.ticket_id)).toEqual(["s1"]);
    expect(stepItems(sections[1].items).map((step) => step.ticket_id)).toEqual(["s2"]);
    expect(sections[1].live_step_id).toBe("s2");
  });

  // An empty turn keeps no copy and the turn after it never took the step up: the step is drawn
  // once, in the turn that opened it.
  it("draws a step left open past back-to-back messages only in the turn that opened it", () => {
    const events = [
      userMsg("t0", "free up disk", "u1"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "wait", "u2"),
      userMsg("t4", "what's RAM?", "u3"),
      assistantText("t5", "RAM is short-term memory.", "ans"),
    ];
    const sections = run(events, /* idle */ true);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u1", "u2", "u3"]);
    expect(sections.map((s) => stepItems(s.items).map((step) => step.ticket_id))).toEqual([["s1"], [], []]);
    expect(sections[2].trailing_reply.map((e) => e.event_id)).toEqual(["ans"]);
  });

  // Work batched with the carried-over step's close is work done while it was open: it stays in
  // the step, as it does in the turn that opened it.
  it("keeps work batched with a carried-over step's close inside the step", () => {
    const closeWithWork: AssistantMessageEvent = {
      ...tkMsg("t4", "tk close s1", "c1"),
      tool_calls: [
        { tool_call_id: "w2", tool_name: "Edit", input_chars: 12 },
        { tool_call_id: "c1", tool_name: "Bash", input_chars: 26, tk_command: "tk close s1", display: "hidden" },
      ],
    };
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      userMsg("t3", "finish up and tell me what's RAM"),
      closeWithWork,
      result("t4", "w2", "ok"),
      result("t4", "c1", closeOut("s1", "Check overall disk usage", "Cleared the cache")),
      assistantText("t5", "RAM is short-term memory.", "ans"),
    ];
    const sections = run(events, /* idle */ false);
    expect(stepItems(sections[1].items)[0].events.map((e) => e.event_id)).toEqual(["a-c1"]);
    expect(sections[1].trailing_reply.map((e) => e.event_id)).toEqual(["ans"]);
  });

  // A chip landing before the agent took the step up does not hand it the agent's next words.
  it("keeps a carried-over step out of the turn across a chip", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      userMsg("t3", "what's RAM?"),
      assistantText("t4", "RAM is short-term memory.", "ans"),
      notice("t5", "n1"),
      assistantText("t6", "The download you asked about earlier finished.", "after"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "u-t3", "n1"]);
    expect(sections[2].live_step_id).toBeNull();
    expect(stepItems(sections[2].items)).toHaveLength(0);
    expect(sections[2].trailing_reply.map((e) => e.event_id)).toEqual(["after"]);
  });

  // A step the turn moved past without taking it up stays off the timeline after a chip too.
  it("keeps a step the turn moved past off the timeline across a chip", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "do the photos instead"),
      tkMsg("t4", "tk start s2", "t2"),
      result("t4", "t2", startOut("s2", "Sort the photos")),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
      notice("t6", "n1"),
      workMsg("t7", "Bash", "w3"),
      result("t7", "w3", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "u-t3", "n1"]);
    expect(sections.map((s) => stepItems(s.items).map((step) => step.ticket_id))).toEqual([["s1"], ["s2"], ["s2"]]);
    expect(sections[2].live_step_id).toBe("s2");
  });

  // Once the step the turn started has closed, the one it never took up is still not current
  // after a chip: the agent's next words are the turn's reply, not that step's caption.
  it("keeps a step the turn never took up from taking the agent's words after a chip", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      userMsg("t3", "sort the photos instead"),
      tkMsg("t4", "tk start s2", "t2"),
      result("t4", "t2", startOut("s2", "Sort the photos")),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
      tkMsg("t6", 'tk close s2 "sorted"', "c2"),
      result("t6", "c2", closeOut("s2", "Sort the photos", "sorted")),
      notice("t7", "n1"),
      assistantText("t8", "The photos are sorted.", "after"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "u-t3", "n1"]);
    expect(sections[2].live_step_id).toBeNull();
    expect(stepItems(sections[2].items)).toHaveLength(0);
    expect(sections[2].trailing_reply.map((e) => e.event_id)).toEqual(["after"]);
  });

  // A regular ticket is not a step, so picking one up leaves the carried-over step to be taken up
  // by the work that follows. The agent has not answered yet, so its next words are the answer and
  // are written as a reply, not into the step.
  it("takes a carried-over step up again after a regular ticket transition", () => {
    const events = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Check overall disk usage")),
      userMsg("t3", "keep going"),
      tkMsg("t4", "tk start cod-oglc", "k2"),
      result("t4", "k2", startOut("cod-oglc")),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections[1].live_step_id).toBeNull();
    expect(stepItems(sections[1].items).map((s) => s.ticket_id)).toEqual(["s1"]);
    expect(stepItems(sections[1].items)[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // With every step closed, the agent's next words are ungrouped prose, not a step's.
  it("names no live step once the open step has closed", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      tkMsg("t2", 'tk close s1 "did it"', "t2"),
      result("t2", "t2", closeOut("s1", "Do it", "did it")),
    ];
    expect(run(events, /* idle */ false)[0].live_step_id).toBeNull();
  });

  // When the agent goes idle with a step still open, its trailing prose is the
  // wrap-up reply (no spinner, so no in-flight narration to preserve).
  it("treats trailing prose of an idle open step as the below-timeline reply", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "All done.", "reply"),
    ];
    const sections = run(events, /* idle */ true);
    const steps = stepItems(sections[0].items);
    expect(steps[0].is_frontier).toBe(false);
    expect(steps[0].narration).toBeNull();
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["reply"]);
  });

  it("counts a compaction as settled, so the tail turn renders as it did when idle", () => {
    expect(isTailTurnSettled("IDLE")).toBe(true);
    expect(isTailTurnSettled("COMPACTING")).toBe(true);
    expect(isTailTurnSettled("THINKING")).toBe(false);
    expect(isTailTurnSettled("TOOL_RUNNING")).toBe(false);
    expect(isTailTurnSettled(null)).toBe(false);
    expect(isTailTurnSettled(undefined)).toBe(false);
  });

  // An idle compaction runs after the turn ended: the finished turn must not re-open with a
  // spinning step and its closing prose demoted to narration.
  it("keeps a finished turn settled while the agent compacts after it", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "All done.", "reply"),
    ];
    const compacting = run(events, isTailTurnSettled("COMPACTING"));
    expect(compacting).toEqual(run(events, isTailTurnSettled("IDLE")));
    const steps = stepItems(compacting[0].items);
    expect(steps[0].is_frontier).toBe(false);
    expect(compacting[0].trailing_reply.map((e) => e.event_id)).toEqual(["reply"]);
  });

  // A compaction inside a running turn hides the frontier only until the turn resumes.
  it("restores the live frontier once a mid-turn compaction gives way to work", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      assistantText("t2", "Looking into it now.", "narr"),
    ];
    const during = stepItems(run(events, isTailTurnSettled("COMPACTING"))[0].items);
    expect(during).toHaveLength(1);
    expect(during[0].is_frontier).toBe(false);
    const resumed = run(events, isTailTurnSettled("TOOL_RUNNING"));
    const steps = stepItems(resumed[0].items);
    expect(steps[0].is_frontier).toBe(true);
    expect(steps[0].narration).toBe("Looking into it now.");
    expect(resumed[0].trailing_reply).toHaveLength(0);
  });

  it("treats prose before the first step as an ungrouped (leading) item", () => {
    const events = [
      userMsg("t0", "go"),
      assistantText("t1", "Sure, tracing the auth path.", "lead"),
      tkMsg("t2", "tk start s1", "t1"),
      result("t2", "t1", startOut("s1", "Trace")),
      workMsg("t3", "Edit", "w1"),
      result("t3", "w1", "ok"),
    ];
    const sections = run(events);
    const items = sections[0].items;
    expect(items[0].kind).toBe("ungrouped");
    const ung = items[0] as { kind: "ungrouped"; events: AssistantMessageEvent[] };
    expect(ung.events.map((e) => e.event_id)).toEqual(["lead"]);
    expect(sections[0].trailing_reply).toHaveLength(0);
  });

  // A step's closing prose (after its last work) is ejected into the inline
  // stream right after the step node -- it is NOT buried in the step and NOT the
  // below-timeline reply when more steps follow.
  it("ejects a step's closing prose to an ungrouped block between the two steps", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "First")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "Found the theme; wiring it up next.", "mid"),
      tkMsg("t4", "tk close s1", "t1c"),
      result("t4", "t1c", closeOut("s1", "First", "did first")),
      tkMsg("t5", "tk start s2", "t2"),
      result("t5", "t2", startOut("s2", "Second")),
      workMsg("t6", "Edit", "w2"),
      result("t6", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const items = sections[0].items;
    expect(items.map((i) => i.kind)).toEqual(["step", "ungrouped", "step"]);
    const ung = items[1] as { kind: "ungrouped"; events: AssistantMessageEvent[] };
    expect(ung.events.map((e) => e.event_id)).toEqual(["mid"]);
    const steps = stepItems(items);
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-w1"]); // not buried
    expect(steps[0].narration).toBeNull();
    expect(sections[0].trailing_reply).toHaveLength(0);
  });

  // The live moment between "start the next step" and "issue its first tool
  // call": the closing prose is already ejected, not the below-timeline reply.
  it("ejects closing prose the moment the next step starts, before it does work", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "First")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "Done with that; on to the next.", "mid"),
      tkMsg("t4", "tk close s1", "t1c"),
      result("t4", "t1c", closeOut("s1", "First", "did first")),
      tkMsg("t5", "tk start s2", "t2"),
      result("t5", "t2", startOut("s2", "Second")),
    ];
    const sections = run(events, /* idle */ false);
    const items = sections[0].items;
    expect(items.map((i) => i.kind)).toEqual(["step", "ungrouped", "step"]);
    const ung = items[1] as { kind: "ungrouped"; events: AssistantMessageEvent[] };
    expect(ung.events.map((e) => e.event_id)).toEqual(["mid"]);
    expect(sections[0].trailing_reply).toHaveLength(0);
    const steps = stepItems(items);
    expect(steps[1].is_frontier).toBe(true);
  });

  // Closing prose with nothing after it (the last step of the turn) is the
  // below-timeline reply, not an inline ejected block.
  it("keeps closing prose of the last step as the below-timeline reply", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "First")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "All done -- anything else?", "reply"),
      tkMsg("t4", "tk close s1", "t1c"),
      result("t4", "t1c", closeOut("s1", "First", "did first")),
    ];
    const sections = run(events);
    expect(sections[0].items.every((i) => i.kind !== "ungrouped")).toBe(true);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["reply"]);
  });

  // Narration (prose followed by more work in the SAME step) stays in the step;
  // only the prose after the step's last work is ejected.
  it("keeps mid-step narration in the step while ejecting only the closing prose", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "First")),
      assistantText("t2", "Patching now.", "narr"),
      workMsg("t3", "Edit", "w1"),
      result("t3", "w1", "ok"),
      assistantText("t4", "Patched; moving on.", "close"),
      tkMsg("t5", "tk close s1", "t1c"),
      result("t5", "t1c", closeOut("s1", "First", "did first")),
      tkMsg("t6", "tk start s2", "t2"),
      result("t6", "t2", startOut("s2", "Second")),
      workMsg("t7", "Edit", "w2"),
      result("t7", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps[0].narration).toBe("Patching now.");
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["narr", "a-w1"]);
    const ung = sections[0].items.find((i) => i.kind === "ungrouped") as { events: AssistantMessageEvent[] };
    expect(ung.events.map((e) => e.event_id)).toEqual(["close"]);
  });
});

describe("carryover", () => {
  it("re-renders a still-open step at the top of the next turn with frozen prior state", () => {
    const events = [
      userMsg("t0", "first", "u1"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t10", "second", "u2"),
      workMsg("t11", "Edit", "w2"),
      result("t11", "w2", "ok"),
      tkMsg("t12", "tk close s1", "t2"),
      result("t12", "t2", closeOut("s1", "Do it", "did it")),
    ];
    const sections = run(events);
    expect(sections).toHaveLength(2);

    const s1FirstTurn = stepItems(sections[0].items)[0];
    expect(s1FirstTurn.is_carryover).toBe(false);
    expect(s1FirstTurn.status).toBe("active"); // frozen: never flips to done here
    expect(s1FirstTurn.title).toBe("Do it"); // title resolved from the global decoration map
    expect(s1FirstTurn.events.map((e) => e.event_id)).toEqual(["a-w1"]);

    const s1SecondTurn = stepItems(sections[1].items)[0];
    expect(sections[1].items[0].kind).toBe("step"); // at the top
    expect(s1SecondTurn.is_carryover).toBe(true);
    expect(s1SecondTurn.status).toBe("done");
    expect(s1SecondTurn.summary).toBe("did it");
    expect(s1SecondTurn.events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // A user message arriving mid-work (no stop hook) is just another boundary:
  // the open step carries over via the open-stack, with no auto-close involved.
  it("carries a step over a mid-work user message", () => {
    const events = [
      userMsg("t0", "first", "u1"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      userMsg("t5", "actually also check X", "u2"),
      workMsg("t6", "Edit", "w2"),
      result("t6", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections).toHaveLength(2);
    expect(stepItems(sections[1].items)[0].is_carryover).toBe(true);
    expect(stepItems(sections[1].items)[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // Two messages sent back to back reach the agent together; the open step shows once, under the
  // second, not also as an empty node under the first.
  it("carries a step past back-to-back user messages without an empty node between them", () => {
    const events = [
      userMsg("t0", "first", "u1"),
      tkMsg("t1", "tk start s1", "t1"),
      result("t1", "t1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t5", "also check X", "u2"),
      userMsg("t6", "and Y", "u3"),
      workMsg("t7", "Edit", "w2"),
      result("t7", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u1", "u2", "u3"]);
    expect(sections[1].items).toEqual([]);
    const carried = stepItems(sections[2].items);
    expect(carried.map((s) => s.ticket_id)).toEqual(["s1"]);
    expect(carried[0].is_carryover).toBe(true);
    expect(carried[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // A fresh start leaves no handoff node behind, so a message the retiring agent never answered
  // leaves a section holding only the carried-over step: it shows once, in the successor's turn.
  it("carries a step past a message and a fresh-start switch without an empty node between them", () => {
    const events: TranscriptEvent[] = [
      userMsg("t0", "first", "u1"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      userMsg("t3", "never mind, switch", "u2"),
      agentSwitch("t4", "sw1", "claude", "pi", null, true),
      userMsg("t5", "carry on in pi", "u3"),
      workMsg("t6", "Edit", "w2"),
      result("t6", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id ?? null)).toEqual(["u1", "u2", null, "u3"]);
    expect(sections[1].items).toEqual([]);
    expect(sections[2].items).toEqual([]);
    const carried = stepItems(sections[3].items);
    expect(carried.map((s) => s.ticket_id)).toEqual(["s1"]);
    expect(carried[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // A recurrence starts fresh (spec 7.3): a step the previous recurrence left in progress is not its successor's, even
  // once the successor works.
  it("carries no step into another recurrence, and still carries one over a switch inside a recurrence", () => {
    const start = { recurrence: 2, started_at: "2026-12-01T09:00:00+00:00" };
    const freshStart = agentSwitch("t3", "sw1", "claude", "claude", null, true);
    const transcript = (switchEvent: AgentSwitchEvent): TranscriptEvent[] => [
      userMsg("t0", "run the routine", "u1"),
      tkMsg("t1", "tk start cod-step-aaaa", "k1"),
      result("t1", "k1", startOut("cod-step-aaaa", "Check the inbox")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      switchEvent,
      userMsg("t4", "run the routine again", "u2"),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
    ];

    const across = run(transcript({ ...freshStart, recurrence_start: start }), /* idle */ false);
    expect(across.map((s) => s.user_event?.event_id ?? null)).toEqual(["u1", null, "u2"]);
    expect(stepItems(across[2].items)).toEqual([]);
    expect(across[2].items.map((i) => i.kind)).toEqual(["ungrouped"]);
    expect(across[2].live_step_id).toBeNull();

    const inside = run(transcript(freshStart), /* idle */ false);
    const carried = stepItems(inside[2].items);
    expect(carried.map((s) => s.ticket_id)).toEqual(["cod-step-aaaa"]);
    expect(carried[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });
});

describe("pending roster", () => {
  it("appends never-started steps as pending placeholders at the tail, in transcript order", () => {
    const events = [
      userMsg("t0", "go"),
      // Batched create declares three steps up front, in this order.
      tkMsg("t1", "tk create --step 'One'\ntk create --step 'Two'\ntk create --step 'Three'", "tc"),
      result("t1", "tc", "Created cod-step-1: One\nCreated cod-step-2: Two\nCreated cod-step-3: Three"),
      tkMsg("t2", "tk start cod-step-1", "t1"),
      result("t2", "t1", startOut("cod-step-1", "One")),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    // cod-step-1 active first; then cod-step-2, cod-step-3 pending in creation order.
    expect(steps.map((s) => s.ticket_id)).toEqual(["cod-step-1", "cod-step-2", "cod-step-3"]);
    expect(steps[1].status).toBe("pending");
    expect(steps[1].title).toBe("Two");
    expect(steps[2].status).toBe("pending");
    expect(steps[0].is_frontier).toBe(true);
  });

  it("does not show pending placeholders in a non-tail section", () => {
    const events = [
      userMsg("t0", "first", "u1"),
      tkMsg("t1", "tk create --step 'Main'\ntk create --step 'Later'", "tc"),
      result("t1", "tc", "Created cod-step-main: Main\nCreated cod-step-later: Later"),
      tkMsg("t2", "tk start cod-step-main", "t1"),
      result("t2", "t1", startOut("cod-step-main", "Main")),
      tkMsg("t3", "tk close cod-step-main", "t1c"),
      result("t3", "t1c", closeOut("cod-step-main", "Main", "did main")),
      userMsg("t10", "second", "u2"),
    ];
    const sections = run(events);
    // The pending step shows only in the tail (second) section.
    expect(stepItems(sections[0].items).map((s) => s.ticket_id)).toEqual(["cod-step-main"]);
    expect(stepItems(sections[1].items).map((s) => s.ticket_id)).toEqual(["cod-step-later"]);
  });

  // Each recurrence has its own steps (spec 7.3): those an earlier recurrence created and never started are no
  // longer pending at the chat's tail.
  it("lists at the tail only the steps created since the last recurrence began, and every one without one", () => {
    const freshStart = agentSwitch("t3", "sw1", "claude", "claude", null, true);
    const transcript = (switchEvent: AgentSwitchEvent): TranscriptEvent[] => [
      userMsg("t0", "run the routine", "u1"),
      tkMsg("t1", "tk create --step 'Old one'\ntk create --step 'Old two'", "c1"),
      result("t1", "c1", "Created cod-step-old1: Old one\nCreated cod-step-old2: Old two"),
      switchEvent,
      userMsg("t4", "run the routine again", "u2"),
      tkMsg("t5", "tk create --step 'New one'", "c2"),
      result("t5", "c2", "Created cod-step-new1: New one"),
    ];
    const pendingAtTail = (sections: ReturnType<typeof run>): string[] =>
      stepItems(sections[sections.length - 1].items)
        .filter((step) => step.status === "pending")
        .map((step) => step.ticket_id);

    const start = { recurrence: 2, started_at: "2026-12-01T09:00:00+00:00" };
    expect(pendingAtTail(run(transcript({ ...freshStart, recurrence_start: start })))).toEqual(["cod-step-new1"]);
    expect(pendingAtTail(run(transcript(freshStart)))).toEqual(["cod-step-old1", "cod-step-old2", "cod-step-new1"]);
  });
});

describe("audit regressions", () => {
  // A Bash command that merely mentions a tk verb must render as work, not be
  // misclassified as a tk lifecycle command and silently dropped.
  it("renders a non-tk command that mentions a tk verb as work (grouped under the open step)", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      // A real git command whose message mentions "tk close" -- not a tk command.
      bashMsg("t2", "git commit -m 'tk close the bug'", "gc"),
      result("t2", "gc", "[main abc] tk close the bug"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-gc"]);
  });

  it("keeps a tk-mentioning command visible (ungrouped) when no step is open", () => {
    const events = [
      userMsg("t0", "go"),
      bashMsg("t1", "echo 'run tk start later'", "e1"),
      result("t1", "e1", "run tk start later"),
    ];
    const sections = run(events);
    const ung = sections[0].items.filter((i) => i.kind === "ungrouped");
    expect(ung).toHaveLength(1);
  });

  it("still applies a transition when the tk command is not at the command's front", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start cod-step-s1", "k1"),
      result("t1", "k1", startOut("cod-step-s1", "Do it")),
      tkMsg("t2", "cd /code && tk close cod-step-s1", "cc"),
      result("t2", "cc", closeOut("cod-step-s1", "Do it", "did it")),
    ];
    const sections = run(events);
    expect(stepItems(sections[0].items)[0].status).toBe("done");
  });

  // Real work batched in the SAME assistant message as a tk close must stay
  // inside the step, not fall out into an ungrouped run.
  it("keeps work batched with tk close in the same message inside the step", () => {
    const mixed: TranscriptEvent = {
      timestamp: "t3",
      type: "assistant_message",
      event_id: "a-mixed",
      source: "test",
      model: "m",
      text: "",
      tool_calls: [
        { tool_call_id: "real1", tool_name: "Edit", input_chars: 12 },
        {
          tool_call_id: "tkc",
          tool_name: "Bash",
          input_chars: 26,
          tk_command: "tk close s1",
          display: "hidden",
        },
      ],
      stop_reason: null,
      usage: null,
      is_auth_error: false,
      is_api_error: false,
      api_error_kind: null,
      is_provider_fault: false,
    };
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      mixed,
      result("t3", "real1", "ok"),
      result("t3", "tkc", closeOut("s1", "Do it", "did it")),
    ];
    const sections = run(events);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].status).toBe("done");
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-mixed"]);
    expect(sections[0].items.filter((i) => i.kind === "ungrouped")).toHaveLength(0);
  });

  // A step started again after being closed is active again.
  it("re-activates a step started again after being closed", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      tkMsg("t3", "tk close s1", "k2"),
      result("t3", "k2", closeOut("s1", "Do it", "did it")),
      tkMsg("t4", "tk start s1", "k3"),
      result("t4", "k3", startOut("s1", "Do it")),
      workMsg("t5", "Edit", "w2"),
      result("t5", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].status).toBe("active");
    expect(steps[0].is_frontier).toBe(true);
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-w1", "a-w2"]);
  });

  // The post-auto-compaction status carries display: "status" and is the FIRST
  // event of a resumed session -- there is no section open yet. It must still
  // render (as a compaction in the opening section's inline stream), not be dropped.
  it("renders a LEADING compaction status in the opening section's inline stream", () => {
    const summary = compacted("t0", "cs1");
    const events = [summary, assistantText("t1", "continuing the work", "a1")];
    const sections = run(events);
    expect(sections.length).toBe(1);
    expect(sections[0].user_event).toBeNull();
    expect(sections[0].items).toEqual([
      { kind: "ungrouped", key: "section-pre-ung-0", events: [landedCompaction(summary, false)] },
    ]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["a1"]);
    expect(sections[0].trailing_status).toHaveLength(0);
  });

  it("keeps mid-session compaction inline within the section without opening a new section", () => {
    const summary = compacted("t2", "cs2");
    const events = [
      userMsg("t0", "go"),
      assistantText("t1", "working", "a1"),
      summary,
      assistantText("t3", "more", "a2"),
    ];
    const sections = run(events);
    expect(sections.length).toBe(1);
    expect(sections[0].user_event?.event_id).toBe("u-t0");
    // The compaction joins the inline run it landed in, so its chips share that run's chip row.
    expect(sections[0].items).toEqual([
      {
        kind: "ungrouped",
        key: "section-u-t0-ung-0",
        events: [events[1] as AssistantMessageEvent, landedCompaction(summary, false)],
      },
    ]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["a2"]);
    expect(sections[0].trailing_status).toHaveLength(0);
  });

  // The agent's own compaction lands mid-turn, between two runs of tool calls: one run of parts.
  it("puts a native compaction between the tool calls it landed between", () => {
    const summary = compacted("t3", "cs-native", "native");
    const events = [
      userMsg("t0", "go"),
      workMsg("t1", "Read", "w1"),
      result("t1", "w1", "ok"),
      summary,
      workMsg("t4", "Edit", "w2"),
      result("t4", "w2", "ok"),
      assistantText("t5", "Done.", "reply"),
    ];
    const sections = run(events);
    expect(sections).toHaveLength(1);
    const ung = sections[0].items.filter((i) => i.kind === "ungrouped");
    expect(ung).toHaveLength(1);
    expect(ung[0].kind === "ungrouped" && ung[0].events.map((e) => e.event_id)).toEqual(["a-w1", "cs-native", "a-w2"]);
    expect(sections[0].trailing_status).toHaveLength(0);
  });

  it("preserves trailing reply and records trailing status when compaction occurs after assistant prose at turn end", () => {
    const summary = compacted("t2", "cs3", "idle");
    const events = [userMsg("t0", "Hi", "u1"), assistantText("t1", "Hi Daniel", "a1"), summary];
    const sections = run(events);
    expect(sections.length).toBe(1);
    expect(sections[0].user_event?.event_id).toBe("u1");
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["a1"]);
    expect(sections[0].trailing_status).toEqual([landedCompaction(summary, true)]);
  });

  it("records trailing status under ProgressBlock without creating a new section or duplicating steps", () => {
    const summary = compacted("t5", "cs4");
    const events = [
      userMsg("t0", "fix bug", "u1"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      tkMsg("t3", "tk close s1", "k2"),
      result("t3", "k2", closeOut("s1", "Do it", "did it")),
      assistantText("t4", "All fixed.", "reply"),
      summary,
    ];
    const sections = run(events);
    expect(sections.length).toBe(1);
    expect(sections[0].user_event?.event_id).toBe("u1");
    const steps = stepItems(sections[0].items);
    expect(steps.map((s) => s.ticket_id)).toEqual(["s1"]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["reply"]);
    expect(sections[0].trailing_status.map((e) => e.event_id)).toEqual(["cs4"]);
  });

  // With no reply to follow, a compaction at the end of a turn joins the turn's last chip run.
  it("appends a compaction that follows no reply to the turn's last chip run", () => {
    const summary = compacted("t3", "cs-tail", "idle");
    const events = [userMsg("t0", "go"), workMsg("t1", "Read", "w1"), result("t1", "w1", "ok"), summary];
    const sections = run(events);
    expect(sections[0].trailing_status).toHaveLength(0);
    expect(sections[0].items).toEqual([
      {
        kind: "ungrouped",
        key: "section-u-t0-ung-0",
        events: [events[1] as AssistantMessageEvent, landedCompaction(summary, true)],
      },
    ]);
  });

  it("does not duplicate active or pending steps when compaction occurs", () => {
    const summary = compacted("t5", "cs5");
    const events = [
      userMsg("t0", "fix bug", "u1"),
      tkMsg("t1", "tk create --step 'Step 1'\ntk create --step 'Step 2'\ntk create --step 'Step 3'", "tc"),
      result("t1", "tc", "Created cod-step-s1: Step 1\nCreated cod-step-s2: Step 2\nCreated cod-step-s3: Step 3"),
      tkMsg("t2", "tk start cod-step-s1", "k1"),
      result("t2", "k1", startOut("cod-step-s1", "Step 1")),
      workMsg("t3", "Edit", "w1"),
      result("t3", "w1", "ok"),
      tkMsg("t4", "tk close cod-step-s1", "k2"),
      result("t4", "k2", closeOut("cod-step-s1", "Step 1", "did it")),
      tkMsg("t5", "tk start cod-step-s2", "k3"),
      result("t5", "k3", startOut("cod-step-s2", "Step 2")),
      assistantText("t6", "Working on step 2", "reply"),
      summary,
    ];
    const sections = run(events, /* isTailSettled */ false);
    expect(sections.length).toBe(1);
    const steps = stepItems(sections[0].items);
    // Steps must appear exactly once: cod-step-s1, cod-step-s2, and pending cod-step-s3
    expect(steps.map((s) => s.ticket_id)).toEqual(["cod-step-s1", "cod-step-s2", "cod-step-s3"]);
    expect(sections[0].trailing_reply).toHaveLength(0);
    // No reply to follow, so the compaction stays inline after the live step, ahead of the pending one.
    expect(sections[0].trailing_status).toHaveLength(0);
    expect(sections[0].items.map((i) => (i.kind === "step" ? i.step.ticket_id : i.kind))).toEqual([
      "cod-step-s1",
      "cod-step-s2",
      "ungrouped",
      "cod-step-s3",
    ]);
  });

  it("marks the latest idle compaction as the Auto-compact notice's anchor, and no other", () => {
    const events = [
      userMsg("t0", "hello"),
      assistantText("t1", "hi there", "a1"),
      compacted("t2", "cs-old-idle", "idle"),
      userMsg("t3", "more"),
      assistantText("t4", "still here", "a2"),
      compacted("t5", "cs-new-idle", "idle"),
      userMsg("t6", "/compact"),
      compacted("t7", "cs-manual", "manual"),
    ];
    const anchors = run(events)
      .flatMap((s) => [...s.items.flatMap((i) => (i.kind === "ungrouped" ? i.events : [])), ...s.trailing_status])
      .flatMap((part) => (part.type === "compaction" ? [[part.event_id, part.isNoticeAnchor] as const] : []));
    expect(anchors).toEqual([
      ["cs-old-idle", false],
      ["cs-new-idle", true],
      ["cs-manual", false],
    ]);
  });
});

describe("the compaction running now", () => {
  it("is placed only while the agent compacts", () => {
    expect(liveCompactionOf("COMPACTING", "idle")).toEqual({ cause: "idle" });
    expect(liveCompactionOf("COMPACTING", undefined)).toEqual({ cause: null });
    expect(liveCompactionOf("IDLE", "idle")).toBeNull();
    expect(liveCompactionOf("THINKING", null)).toBeNull();
    expect(liveCompactionOf(null, null)).toBeNull();
  });

  // idle: the sweep compacts after the turn's reply, so its start chip follows that reply.
  it("follows the last turn's reply for an idle compaction", () => {
    const events = [userMsg("t0", "Hi", "u1"), assistantText("t1", "Hi there", "a1")];
    const sections = run(events, true, { cause: "idle" });
    expect(sections).toHaveLength(1);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["a1"]);
    expect(sections[0].trailing_status).toEqual([runningCompaction("idle")]);
  });

  // manual: the typed /compact is a turn of its own, and the start chip stands under it.
  it("stands under the /compact bubble for a compaction the user asked for", () => {
    const events = [
      userMsg("t0", "Hi", "u1"),
      assistantText("t1", "Hi there", "a1"),
      userMsg("t2", "/compact", "u-compact", { non_turn_tail: true }),
      userMsg("t2", "/compact", "u-compact-expansion", { display: "hidden", non_turn_tail: true }),
    ];
    const sections = run(events, true, { cause: "manual" });
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u1", "u-compact"]);
    expect(sections[1].items).toEqual([
      { kind: "ungrouped", key: "section-u-compact-ung-0", events: [runningCompaction("manual")] },
    ]);
    expect(sections[1].trailing_status).toHaveLength(0);
  });

  // native: the agent compacts mid-turn, so the start chip joins the turn's last chip run.
  it("joins the turn's last chip run for the agent's own compaction", () => {
    const events = [userMsg("t0", "go"), workMsg("t1", "Read", "w1"), result("t1", "w1", "ok")];
    const sections = run(events, true, { cause: "native" });
    expect(sections[0].items).toEqual([
      {
        kind: "ungrouped",
        key: "section-u-t0-ung-0",
        events: [events[1] as AssistantMessageEvent, runningCompaction("native")],
      },
    ]);
  });

  // The marker can outlast the event by a poll: once the event is on the transcript, it alone shows.
  it("gives way to the compaction's own event once that lands, whatever hidden lines follow it", () => {
    const events = [
      userMsg("t0", "Hi", "u1"),
      assistantText("t1", "Hi there", "a1"),
      userMsg("t2", "/compact", "u-compact", { non_turn_tail: true }),
      compacted("t3", "cs-manual", "manual"),
      userMsg("t2", "/compact", "u-compact-expansion", { display: "hidden", non_turn_tail: true }),
    ];
    const parts = run(events, true, { cause: "manual" }).flatMap((s) => [
      ...s.items.flatMap((i) => (i.kind === "ungrouped" ? i.events : [])),
      ...s.trailing_status,
    ]);
    expect(parts.map((part) => part.event_id)).toEqual(["cs-manual"]);
  });

  it("is placed again for a later compaction, after an earlier one's event", () => {
    const events = [
      userMsg("t0", "Hi", "u1"),
      assistantText("t1", "Hi there", "a1"),
      compacted("t2", "cs-earlier", "idle"),
      userMsg("t3", "more", "u2"),
      assistantText("t4", "sure", "a2"),
    ];
    const sections = run(events, true, { cause: "idle" });
    expect(sections[1].trailing_status).toEqual([runningCompaction("idle")]);
  });
});

/** A background task's completion, as the backend classifies it: a one-line notice. */
function notice(ts: string, id: string): UserMessageEvent {
  return userMsg(ts, "<task-notification>\n<status>completed</status>\n</task-notification>", id, {
    display: "notice",
    display_label: "Background task completed",
    display_body: 'Background command "Wait for the worker" completed',
  });
}

function stopHook(ts: string, id: string): UserMessageEvent {
  return userMsg(ts, "Stop hook feedback:\nhook", id, { display: "chip", display_label: "Stop hook feedback" });
}

function fleetNudge(ts: string, id: string): UserMessageEvent {
  return userMsg(ts, "<use-browser>Browser foo-1 was handed back to you.</use-browser>", id, {
    display: "chip",
    display_label: "Browser fleet",
    display_body: "Browser foo-1 was handed back to you.",
  });
}

// A system chip or notice arrives between two of the agent's requests and the agent resumes after
// it, so the timeline breaks there: what the agent said before it stays above it, and what it does
// after renders below it, in the step carried over to the chip's section.
describe("system chips and notices break the timeline", () => {
  it("renders the work the agent resumes after a notice below it, in the step carried over", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Run the update")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "It's running in the background; I'll report back.", "wrapup"),
      notice("t4", "n1"),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
      assistantText("t6", "The worker stalled, so I restarted it.", "narr"),
      workMsg("t7", "Bash", "w3"),
      result("t7", "w3", "ok"),
      tkMsg("t8", "tk close s1", "k2"),
      result("t8", "k2", closeOut("s1", "Run the update", "Ran it")),
      assistantText("t9", "Done.", "reply"),
    ];
    const sections = run(events);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "n1"]);

    const before = stepItems(sections[0].items);
    expect(sections[0].items.map((i) => i.kind)).toEqual(["step"]);
    expect(before[0].events.map((e) => e.event_id)).toEqual(["a-w1"]);
    expect(before[0].status).toBe("active");
    // The reply the agent gave before it stopped is that turn's reply, above the notice.
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["wrapup"]);

    const after = stepItems(sections[1].items);
    expect(after).toHaveLength(1);
    expect(after[0].ticket_id).toBe("s1");
    expect(after[0].is_carryover).toBe(true);
    expect(after[0].status).toBe("done");
    expect(after[0].events.map((e) => e.event_id)).toEqual(["a-w2", "narr", "a-w3"]);
    expect(sections[1].trailing_reply.map((e) => e.event_id)).toEqual(["reply"]);
  });

  // The moment a notice lands, before the agent has done anything: the agent is busy again, but the
  // reply it gave stays above the notice, and the spinner moves to the step below it.
  it("keeps the reply above a notice that lands before the agent has resumed", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "All three parts are done.", "wrapup"),
      notice("t4", "n1"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "n1"]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["wrapup"]);
    expect(stepItems(sections[0].items)[0].is_frontier).toBe(false);
    const live = stepItems(sections[1].items)[0];
    expect(live.is_frontier).toBe(true);
    expect(live.events).toEqual([]);
    expect(sections[1].trailing_reply).toEqual([]);

    // What the agent says next, before its first tool call, is the live step's narration, below
    // the notice -- the earlier reply does not move.
    const speaking = run([...events, assistantText("t5", "Checking what it reported.", "narr")], false);
    expect(stepItems(speaking[1].items)[0].narration).toBe("Checking what it reported.");
    expect(speaking[0].trailing_reply.map((e) => e.event_id)).toEqual(["wrapup"]);
  });

  // A chip can also land mid-step, right after a tool result (a browser handed back while the agent
  // works). The step's work up to it stays above; the rest renders below it.
  it("splits a step at a chip that lands between two tool calls", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Sign in")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      fleetNudge("t3", "bf1"),
      workMsg("t4", "Bash", "w2"),
      result("t4", "w2", "ok"),
      assistantText("t5", "Signed in; checking the session.", "narr"),
      workMsg("t6", "Bash", "w3"),
      result("t6", "w3", "ok"),
    ];
    const sections = run(events);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "bf1"]);
    expect(stepItems(sections[0].items)[0].events.map((e) => e.event_id)).toEqual(["a-w1"]);
    const after = stepItems(sections[1].items)[0];
    expect(after.events.map((e) => e.event_id)).toEqual(["a-w2", "narr", "a-w3"]);
    expect(after.narration).toBe("Signed in; checking the session.");
  });

  // A Stop hook fires once the agent has already answered. The answer stays the turn's reply; the
  // hook and what the agent does about it follow it.
  it("keeps the answer as the turn's reply when a stop hook fires after it", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      tkMsg("t3", "tk close s1", "k2"),
      result("t3", "k2", closeOut("s1", "Do it", "did it")),
      assistantText("t4", "Here is what changed.", "answer"),
      stopHook("t5", "sh1"),
      workMsg("t6", "Bash", "w2"),
      result("t6", "w2", "ok"),
      assistantText("t7", "Back at the repo root.", "after"),
    ];
    const sections = run(events);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "sh1"]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["answer"]);
    // The step closed before the hook, so nothing carries over.
    expect(sections[1].items.map((i) => i.kind)).toEqual(["ungrouped"]);
    expect(sections[1].trailing_reply.map((e) => e.event_id)).toEqual(["after"]);
  });

  it("keeps a plain reply above a notice that follows it in a turn with no steps", () => {
    const events = [
      userMsg("t0", "what's up?"),
      assistantText("t1", "Nothing yet.", "answer"),
      notice("t2", "n1"),
      assistantText("t3", "The build finished too.", "followup"),
    ];
    const sections = run(events);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "n1"]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["answer"]);
    expect(sections[1].trailing_reply.map((e) => e.event_id)).toEqual(["followup"]);
  });

  // Two background tasks finishing together deliver two notices back to back. The open step shows
  // once below them, not also as an empty node between them.
  it("carries an open step past back-to-back notices without an empty node between them", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Do it")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      assistantText("t3", "Waiting on both.", "wrapup"),
      notice("t4", "n1"),
      notice("t5", "n2"),
      workMsg("t6", "Bash", "w2"),
      result("t6", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id)).toEqual(["u-t0", "n1", "n2"]);
    expect(sections[1].items).toEqual([]);
    const live = stepItems(sections[2].items);
    expect(live).toHaveLength(1);
    expect(live[0].ticket_id).toBe("s1");
    expect(live[0].is_frontier).toBe(true);
    expect(live[0].events.map((e) => e.event_id)).toEqual(["a-w2"]);
  });

  // The retiring agent's summary turn is one handoff node that takes all of its work, so a chip
  // landing inside it stays in that turn rather than cutting the node off from its switch.
  it("leaves a chip that lands inside an open handoff in the handoff's turn", () => {
    const events: TranscriptEvent[] = [
      userMsg("t0", "do the thing"),
      summaryRequest("t1"),
      workMsg("t2", "Write", "w1"),
      stopHook("t3", "sh1"),
      workMsg("t4", "Bash", "w2"),
      agentSwitch("t5", "sw1"),
      assistantText("t6", "hello from codex"),
    ];
    const sections = run(events);
    expect(sections).toHaveLength(2);
    expect(sections[0].items.map((i) => i.kind)).toEqual(["handoff", "chip"]);
    const node = handoffNodeOf(sections[0].items[0]);
    expect(node.events.map((e) => e.event_id)).toEqual(["a-w1", "a-w2"]);
    expect(node.switch?.event_id).toBe("sw1");
  });
});

describe("regular ticket transitions", () => {
  // While step s1 was open, a Bash command created AND started a *regular*
  // ticket (cod-oglc, no `-step-` id), so its output carried
  // `Updated cod-oglc -> in_progress`. A regular ticket must NOT appear as a
  // timeline node -- it is neither a `-step-` id nor a known step.
  it("does not render a started regular ticket as a step node", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start cod-step-s1", "k1"),
      result("t1", "k1", startOut("cod-step-s1", "Do it")),
      // The crystallize command: not a recognised pure-tk call (begins with cd),
      // so it renders as work; its output starts a regular ticket.
      bashMsg("t2", "cd /code && tk create x && tk start cod-oglc", "cr"),
      result("t2", "cr", "Updated cod-oglc -> in_progress\nTICKET=cod-oglc"),
      workMsg("t3", "Bash", "w1"),
      result("t3", "w1", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps.map((s) => s.ticket_id)).toEqual(["cod-step-s1"]);
    // The command and the work after it stay inside the open step.
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-cr", "a-w1"]);
  });
});

describe("batched transitions (one command, several transitions)", () => {
  // The agent batched `tk close nzb4 && tk close p5jc && tk start ts53` into ONE
  // Bash command, so all three transitions arrive in one tool output. Node order
  // must follow transition order, not opens-first.
  it("orders a batched close+close+start by transition order, not opens-first", () => {
    const events = [
      userMsg("t0", "set up my inbox view"),
      tkMsg("t1", "tk start cod-step-nzb4", "k1"),
      result("t1", "k1", startOut("cod-step-nzb4", "First")),
      workMsg("t2", "Bash", "w1"),
      result("t2", "w1", "ok"),
      tkMsg("t3", "tk close cod-step-nzb4 && tk close cod-step-p5jc && tk start cod-step-ts53", "kb"),
      result(
        "t3",
        "kb",
        [
          closeOut("cod-step-nzb4", "First", "did first"),
          closeOut("cod-step-p5jc", "Second", "did second"),
          startOut("cod-step-ts53", "Third"),
        ].join("\n"),
      ),
      assistantText("t4", "Now let me fetch a sample.", "narr"),
      workMsg("t5", "Bash", "w2"),
      result("t5", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps.map((s) => s.ticket_id)).toEqual(["cod-step-nzb4", "cod-step-p5jc", "cod-step-ts53"]);
  });
});

describe("step-id fallback (no decoration in the loaded window)", () => {
  // A step id minted by `tk create --step` carries a `-step-` segment, so the
  // walk recognises it as a step from the transition line alone even when its
  // create/decoration lines scrolled out of the window. The title falls back to
  // the raw id; there is no summary.
  it("keeps a step's grouping when its decoration is absent", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start cod-step-aaaa", "k1"),
      result("t1", "k1", "Updated cod-step-aaaa -> in_progress"),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
      tkMsg("t3", "tk close cod-step-aaaa 'did it'", "k2"),
      result("t3", "k2", "Updated cod-step-aaaa -> closed"),
    ];
    const sections = run(events);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(1);
    expect(steps[0].ticket_id).toBe("cod-step-aaaa");
    expect(steps[0].status).toBe("done");
    // Title falls back to the raw id; the close summary IS recovered from the
    // close command input (id + summary both present there).
    expect(steps[0].title).toBe("cod-step-aaaa");
    expect(steps[0].summary).toBe("did it");
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-w1"]);
  });

  it("still filters a picked-up regular ticket with no decoration", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start cod-step-aaaa", "k1"),
      result("t1", "k1", "Updated cod-step-aaaa -> in_progress"),
      // A regular ticket the agent picked up: renders as work; output starts it.
      bashMsg("t2", "cd /code && tk start cod-oglc", "cr"),
      result("t2", "cr", "Updated cod-oglc -> in_progress"),
      workMsg("t3", "Bash", "w1"),
      result("t3", "w1", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps.map((s) => s.ticket_id)).toEqual(["cod-step-aaaa"]);
    expect(steps[0].events.map((e) => e.event_id)).toEqual(["a-cr", "a-w1"]);
  });

  it("drops an old marker-less step id with no decoration (accepted limitation)", () => {
    const events = [
      userMsg("t0", "go"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", "Updated s1 -> in_progress"),
      workMsg("t2", "Edit", "w1"),
      result("t2", "w1", "ok"),
    ];
    // An old-format step id (no `-step-`) with no decoration cannot be told
    // apart from a regular ticket, so it is skipped -- the work renders inline.
    const sections = run(events, /* idle */ false);
    const steps = stepItems(sections[0].items);
    expect(steps).toHaveLength(0);
    expect(sections[0].items.some((i) => i.kind === "ungrouped")).toBe(true);
  });
});

describe("permission request breaks", () => {
  // A permission request must never be collapsed inside a step -- the user has
  // to see and act on it. It is lifted out into its own inline `permission`
  // item, and detection is input-only so it surfaces even while still pending.

  it("lifts a permission request out of the open step, even while pending", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Do it")),
      workMsg("2026-05-01T01:00:02Z", "Edit", "w1"),
      result("2026-05-01T01:00:02Z", "w1", "ok"),
      // Permission request with NO tool result yet: still pending.
      permissionMsg("2026-05-01T01:00:03Z", "perm"),
      // Work resumes in the same step after the (modelled) approval.
      workMsg("2026-05-01T01:00:04Z", "Edit", "w2"),
      result("2026-05-01T01:00:04Z", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const items = sections[0].items;
    expect(items.map((i) => i.kind)).toEqual(["step", "permission"]);

    const step = (items[0] as { kind: "step"; step: StepNode }).step;
    // The step stays active and keeps BOTH the pre- and post-request work; the
    // permission message itself is not among its grouped events.
    expect(step.status).toBe("active");
    expect(step.events.map((e) => e.event_id)).toEqual(["a-w1", "a-w2"]);

    const perm = items[1] as { kind: "permission"; event: AssistantMessageEvent };
    expect(perm.event.event_id).toBe("a-perm");
  });

  it("renders a permission request with no open step as its own break", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      workMsg("2026-05-01T01:00:01Z", "Read", "w1"),
      result("2026-05-01T01:00:01Z", "w1", "ok"),
      permissionMsg("2026-05-01T01:00:02Z", "perm"),
      result("2026-05-01T01:00:02Z", "perm", '{"request_id":"abc"}'),
    ];
    const sections = run(events);
    const items = sections[0].items;
    // The pre-request work coalesces into an ungrouped run; the request stands
    // apart as its own permission break rather than merging into that run.
    expect(items.map((i) => i.kind)).toEqual(["ungrouped", "permission"]);
  });

  it("places the break between the step it interrupted and a later step", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "S1")),
      permissionMsg("2026-05-01T01:00:02Z", "perm"),
      result("2026-05-01T01:00:02Z", "perm", '{"request_id":"abc"}'),
      tkMsg("2026-05-01T01:00:03Z", "tk close s1", "x-s1"),
      result("2026-05-01T01:00:03Z", "x-s1", closeOut("s1", "S1")),
      tkMsg("2026-05-01T01:00:04Z", "tk start s2", "c-s2"),
      result("2026-05-01T01:00:04Z", "c-s2", startOut("s2", "S2")),
      workMsg("2026-05-01T01:00:05Z", "Edit", "w2"),
      result("2026-05-01T01:00:05Z", "w2", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    const items = sections[0].items;
    expect(items.map((i) => i.kind)).toEqual(["step", "permission", "step"]);
    expect((items[0] as { kind: "step"; step: StepNode }).step.ticket_id).toBe("s1");
    expect((items[2] as { kind: "step"; step: StepNode }).step.ticket_id).toBe("s2");
  });

  it("keeps in-step prose before a trailing permission request out of the reply", () => {
    // Prose that precedes a trailing permission request is in-step narration,
    // not the wrap-up reply -- the request acts as the reply boundary, so the
    // prose stays in its step rather than being hoisted below the timeline.
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Do it")),
      workMsg("2026-05-01T01:00:02Z", "Edit", "w1"),
      result("2026-05-01T01:00:02Z", "w1", "ok"),
      assistantText("2026-05-01T01:00:03Z", "About to do the risky bit."),
      permissionMsg("2026-05-01T01:00:04Z", "perm"),
      result("2026-05-01T01:00:04Z", "perm", '{"request_id":"abc"}'),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections[0].trailing_reply).toHaveLength(0);
    expect(sections[0].items.map((i) => i.kind)).toEqual(["step", "permission"]);
  });
});

type PermissionItem = {
  kind: "permission";
  resolutionsByRequestId: ReadonlyMap<string, RequestResolution>;
  secretNotesByRequestId: ReadonlyMap<string, string>;
};

/** The verdict a card would show: its own request's id looked up in the id-keyed
 *  map -- mirrors resolutionForCall in message-renderers.ts. */
function verdictFor(item: PermissionItem, requestId: string): RequestResolution | null {
  return item.resolutionsByRequestId.get(requestId) ?? null;
}

describe("permission resolutions", () => {
  // When the user grants/denies, the app injects a plain user message; the walk
  // reads its verdict onto the card and treats the notification as a turn
  // boundary (no user bubble) so an open step carries over the normal way.

  it("marks the card granted and opens a fresh turn with no user bubble", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      permissionMsg("2026-05-01T01:00:01Z", "perm"),
      result("2026-05-01T01:00:01Z", "perm", '{"request_id":"r1"}'),
      userMsg(
        "2026-05-01T01:00:02Z",
        "Your permission request for Slack was granted with the following permissions: slack-read-all. Please retry the call that was blocked. (request_id: r1)",
        "u-res",
        { display: "permission_resolution", resolution: "granted", request_id: "r1" },
      ),
    ];
    const sections = run(events);
    // The card (in the first turn) carries the verdict...
    expect(sections[0].items.map((i) => i.kind)).toEqual(["permission"]);
    expect(verdictFor(sections[0].items[0] as PermissionItem, "r1")).toBe("granted");
    // ...and the notification opened a new turn rather than rendering as a
    // user prompt: a second section exists with no user bubble, and the raw
    // "was granted" text appears as no section's user message.
    expect(sections).toHaveLength(2);
    expect(sections[1].user_event).toBeNull();
    expect(sections.every((s) => !(s.user_event?.content ?? "").includes("was granted"))).toBe(true);
  });

  it("keeps a step the turn moved past off the timeline across a permission verdict", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "free up disk"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Check overall disk usage")),
      userMsg("2026-05-01T01:00:02Z", "show me my gmail unreads instead"),
      tkMsg("2026-05-01T01:00:03Z", "tk start s2", "c-s2"),
      result("2026-05-01T01:00:03Z", "c-s2", startOut("s2", "Connect to your Gmail account")),
      permissionMsg("2026-05-01T01:00:04Z", "perm"),
      result("2026-05-01T01:00:04Z", "perm", '{"request_id":"r1"}'),
      userMsg(
        "2026-05-01T01:00:05Z",
        "Your permission request for Gmail was granted. Retry. (request_id: r1)",
        "u-res",
        {
          display: "permission_resolution",
          resolution: "granted",
          request_id: "r1",
        },
      ),
      workMsg("2026-05-01T01:00:06Z", "Bash", "w-after"),
      result("2026-05-01T01:00:06Z", "w-after", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => stepItems(s.items).map((step) => step.ticket_id))).toEqual([["s1"], ["s2"], ["s2"]]);
    expect(sections[2].live_step_id).toBe("s2");
    expect(stepItems(sections[2].items)[0].events.map((e) => e.event_id)).toEqual(["a-w-after"]);
  });

  it("carries an open step over the approval so it continues in the new turn", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "show me my gmail unreads"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Connect to your Gmail account")),
      permissionMsg("2026-05-01T01:00:02Z", "perm"),
      result("2026-05-01T01:00:02Z", "perm", '{"request_id":"r1"}'),
      userMsg(
        "2026-05-01T01:00:03Z",
        "Your permission request for Gmail was granted. Retry. (request_id: r1)",
        "u-res",
        {
          display: "permission_resolution",
          resolution: "granted",
          request_id: "r1",
        },
      ),
      // Post-approval work and the step closing happen after the boundary.
      workMsg("2026-05-01T01:00:04Z", "Bash", "w-after"),
      result("2026-05-01T01:00:04Z", "w-after", "ok"),
      tkMsg("2026-05-01T01:00:05Z", "tk close s1", "x-s1"),
      result("2026-05-01T01:00:05Z", "x-s1", closeOut("s1", "Connect to your Gmail account")),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections).toHaveLength(2);
    // First turn: the step (still open at the boundary) and the granted card.
    expect(sections[0].items.map((i) => i.kind)).toEqual(["step", "permission"]);
    const s1First = stepItems(sections[0].items)[0];
    expect(s1First.ticket_id).toBe("s1");
    expect(s1First.status).toBe("active");
    // Second turn: the step carried over, did the post-approval work, and closed.
    const s1Second = stepItems(sections[1].items)[0];
    expect(s1Second.ticket_id).toBe("s1");
    expect(s1Second.is_carryover).toBe(true);
    expect(s1Second.status).toBe("done");
    expect(s1Second.events.map((e) => e.event_id)).toEqual(["a-w-after"]);
    expect(sections[1].user_event).toBeNull();
  });

  it("marks the card denied", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      permissionMsg("2026-05-01T01:00:01Z", "perm"),
      result("2026-05-01T01:00:01Z", "perm", '{"request_id":"r1"}'),
      userMsg(
        "2026-05-01T01:00:02Z",
        "Your permission request for Slack was denied. Do not retry the blocked call. (request_id: r1)",
        "u-res",
        { display: "permission_resolution", resolution: "denied", request_id: "r1" },
      ),
    ];
    const sections = run(events);
    expect(verdictFor(sections[0].items[0] as PermissionItem, "r1")).toBe("denied");
  });

  it("attaches each verdict to its own card by request id, even when resolved out of order", () => {
    // Request A (Gmail) is created first,
    // B (Slack) second, but B's verdict lands FIRST -- deny is fire-and-forget
    // on the frontend while grant can block on a real OAuth browser flow, so
    // denying the newer request while the older one's grant is still working
    // through sign-in resolves them out of creation order. A stale positional
    // (FIFO) correlation would attach B's "denied" to A's card and vice versa;
    // id-based correlation must not.
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      permissionMsg("2026-05-01T01:00:01Z", "perm-a"),
      result("2026-05-01T01:00:01Z", "perm-a", '{"request_id":"req-a"}'),
      permissionMsg("2026-05-01T01:00:02Z", "perm-b"),
      result("2026-05-01T01:00:02Z", "perm-b", '{"request_id":"req-b"}'),
      // B (created second) resolves first.
      userMsg("2026-05-01T01:00:03Z", "Your permission request for Slack was denied. (request_id: req-b)", "u-res-b", {
        display: "permission_resolution",
        resolution: "denied",
        request_id: "req-b",
      }),
      userMsg(
        "2026-05-01T01:00:04Z",
        "Your permission request for Gmail was granted with the following permissions: gmail.readonly. " +
          "(request_id: req-a)",
        "u-res-a",
        { display: "permission_resolution", resolution: "granted", request_id: "req-a" },
      ),
    ];
    const sections = run(events);
    const perms = sections.flatMap((s) => s.items).filter((i) => i.kind === "permission") as PermissionItem[];
    expect(perms).toHaveLength(2);
    // A (created first) shows its OWN verdict -- granted -- not B's.
    expect(verdictFor(perms[0], "req-a")).toBe("granted");
    // B (created second, resolved first) shows its OWN verdict -- denied.
    expect(verdictFor(perms[1], "req-b")).toBe("denied");
  });

  it("hides an id-less notification instead of guessing which card it resolves", () => {
    // A notice recorded before Imbue Studio embedded ids attributes nothing; an
    // embedded page recovers the verdict from the response log via the card's hydration
    // query. The notice still acts as the turn boundary it is, with no bubble.
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      permissionMsg("2026-05-01T01:00:01Z", "perm"),
      result("2026-05-01T01:00:01Z", "perm", '{"request_id":"r1"}'),
      userMsg("2026-05-01T01:00:02Z", "Your permission request for Slack was granted. Retry.", "u-legacy", {
        display: "permission_resolution",
        resolution: "granted",
      }),
    ];
    const sections = run(events);
    expect(verdictFor(sections[0].items[0] as PermissionItem, "r1")).toBeNull();
    expect(sections).toHaveLength(2);
    expect(sections[1].user_event).toBeNull();
  });
});

// Agent switches

function agentSwitch(
  ts: string,
  id: string,
  fromHarness = "claude",
  toHarness = "codex",
  message: [string, string] | null = null,
  isFreshStart = false,
): AgentSwitchEvent {
  return {
    timestamp: ts,
    type: "agent_switch",
    event_id: id,
    source: "chat",
    agent_id: "agent-b",
    from_agent_id: "agent-a",
    to_agent_id: "agent-b",
    from_harness: fromHarness,
    to_harness: toHarness,
    seq: 1,
    message_id: message === null ? null : message[0],
    message: message === null ? null : message[1],
    is_fresh_start: isFreshStart,
  };
}

/** The chat app's summary request, as the retiring agent's transcript records it: a chip. */
function summaryRequest(ts: string, id = `u-${ts}`): UserMessageEvent {
  return userMsg(ts, "/handoff-summary data/.apps/chat/chats/agent-a/summaries/1.md", id, {
    display: "chip",
    display_label: "Asked for a handoff summary",
  });
}

function handoffNodeOf(item: TimelineItem | undefined): HandoffNode {
  if (item === undefined || item.kind !== "handoff") throw new Error(`expected a handoff node, got ${item?.kind}`);
  return item.node;
}

describe("agent switches", () => {
  it("gives the section a switch into another recurrence opens its divider, and no other section one", () => {
    const start = { recurrence: 2, started_at: "2026-12-01T09:00:00+00:00" };
    const events: TranscriptEvent[] = [
      userMsg("t1", "run the routine"),
      assistantText("t2", "done"),
      agentSwitch("t3", "sw1"),
      assistantText("t4", "still on it"),
      { ...agentSwitch("t5", "sw2", "codex", "claude", null, true), recurrence_start: start },
      userMsg("t6", "run the routine again"),
      assistantText("t7", "on it"),
    ];
    const sections = buildSections(events, new Map(), true);

    expect(sections.map((s) => s.user_event?.event_id ?? null)).toEqual(["u-t1", null, null, "u-t6"]);
    expect(sections.map((s) => s.recurrence_divider)).toEqual([null, null, { switch_event_id: "sw2", start }, null]);
  });

  it("closes the prior turn on a switch with no summary and opens a bubble-less section for the new agent", () => {
    const events: TranscriptEvent[] = [
      userMsg("t1", "before the switch"),
      assistantText("t2", "done on claude"),
      agentSwitch("t3", "sw1"),
      assistantText("t4", "hello from codex"),
      userMsg("t5", "after the switch"),
    ];
    const sections = buildSections(events, new Map(), true);

    expect(sections.map((s) => s.user_event?.event_id ?? null)).toEqual(["u-t1", null, "u-t5"]);
    // With no summary request the switch itself is the node, at the end of the retiring agent's
    // turn; what that agent said before it stays above the node rather than sinking below.
    expect(sections[0].items.map((i) => i.kind)).toEqual(["ungrouped", "handoff"]);
    const node = handoffNodeOf(sections[0].items[1]);
    expect(node.switch?.event_id).toBe("sw1");
    expect(node.request).toBeNull();
    expect(sections[0].trailing_reply).toEqual([]);
    // The new agent's section opens with nothing but its greeting as its reply.
    expect(sections[1].items).toEqual([]);
    expect(sections[1].trailing_reply.map((e) => e.event_id)).toEqual(["a-t4"]);
  });

  it("shows no node for a fresh start, which had no handoff to show, and still closes the turn", () => {
    const events: TranscriptEvent[] = [
      assistantText("t2", "welcome from claude"),
      agentSwitch("t3", "sw1", "claude", "pi", null, true),
      userMsg("t4", "first message to pi"),
      assistantText("t5", "hello from pi"),
    ];
    const sections = buildSections(events, new Map(), true);

    expect(sections.map((s) => s.user_event?.event_id ?? null)).toEqual([null, null, "u-t4"]);
    // The retiring agent's turn reads as it would with no switch: the node is gone, and the greeting
    // is its reply rather than an item above an empty line.
    expect(sections[0].items).toEqual([]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["a-t2"]);
    expect(sections[1].items).toEqual([]);
    expect(sections[2].trailing_reply.map((e) => e.event_id)).toEqual(["a-t5"]);
  });

  it("folds the summary request, the retiring agent's answer, and the switch into one node", () => {
    const events: TranscriptEvent[] = [
      userMsg("t1", "do the thing"),
      assistantText("t2", "on it"),
      summaryRequest("t3"),
      workMsg("t4", "Write", "w1"),
      assistantText("t5", ""),
      agentSwitch("t6", "sw1"),
      assistantText("t7", "hello from codex"),
    ];
    const sections = buildSections(events, new Map(), true);

    expect(sections).toHaveLength(2);
    expect(sections[0].items.map((i) => i.kind)).toEqual(["ungrouped", "handoff"]);
    const node = handoffNodeOf(sections[0].items[1]);
    expect(node.request?.event_id).toBe("u-t3");
    expect(node.events.map((e) => e.event_id)).toEqual(["a-w1", "a-t5"]);
    expect(node.switch?.event_id).toBe("sw1");
    // Nothing of the summary turn leaks into the section's own flow or reply.
    expect(sections[0].trailing_reply).toEqual([]);
    expect(sections[1].trailing_reply.map((e) => e.event_id)).toEqual(["a-t7"]);
  });

  it("keeps the node open while the switch has not landed, and reports the open request", () => {
    const events: TranscriptEvent[] = [
      userMsg("t1", "do the thing"),
      summaryRequest("t2"),
      workMsg("t3", "Write", "w1"),
    ];
    const sections = buildSections(events, new Map(), false);

    expect(sections).toHaveLength(1);
    const node = handoffNodeOf(sections[0].items[0]);
    expect(node.switch).toBeNull();
    expect(node.events.map((e) => e.event_id)).toEqual(["a-w1"]);
    expect(hasOpenHandoffRequest(events, handoffStateFixture())).toBe(true);
    // Once the switch lands, the live segment has no open request.
    expect(hasOpenHandoffRequest([...events, agentSwitch("t4", "sw1")], handoffStateFixture())).toBe(false);
    // With nothing converging, an unclosed request is a switch that was called off.
    expect(hasOpenHandoffRequest(events, null)).toBe(false);
    // A handoff called off leaves the node where it was, and a later turn is its own section.
    const cancelled = [...events, userMsg("t5", "never mind, carry on here"), assistantText("t6", "ok")];
    const after = buildSections(cancelled, new Map(), true);
    expect(after.map((s) => s.user_event?.event_id ?? null)).toEqual(["u-t1", "u-t5"]);
    expect(handoffNodeOf(after[0].items[0]).switch).toBeNull();
    expect(after[1].trailing_reply.map((e) => e.event_id)).toEqual(["a-t6"]);
  });

  it("reports the live switch as landed once its marker is on the transcript, while the chat still delivers", () => {
    const live = handoffStateFixture({ phase: "switching", started_at: "2026-09-16T00:44:10.000Z" });
    const before: TranscriptEvent[] = [userMsg("2026-09-16T00:44:00.000Z", "do the thing")];
    expect(hasLandedLiveSwitch(before, live)).toBe(false);
    // The marker is stamped when the retiring agent was archived, after the switch began.
    const landed = [...before, agentSwitch("2026-09-16T00:45:00.000Z", "sw2")];
    expect(hasLandedLiveSwitch(landed, live)).toBe(true);
    expect(hasLandedLiveSwitch([...landed, assistantText("2026-09-16T00:45:30.000Z", "hi")], live)).toBe(true);
    // An earlier switch's marker says nothing about the one running now.
    const earlier = [agentSwitch("2026-09-16T00:40:00.000Z", "sw1"), ...before];
    expect(hasLandedLiveSwitch(earlier, live)).toBe(false);
    expect(hasLandedLiveSwitch(landed, null)).toBe(false);
  });

  it("tells the live switch's request from an earlier one that was called off, by when the switch began", () => {
    const stale = summaryRequest("2026-09-16T00:43:00.000Z", "u-stale");
    const live = summaryRequest("2026-09-16T00:44:20.000Z", "u-live");
    const second = handoffStateFixture({ phase: "summarizing", started_at: "2026-09-16T00:44:10.000Z" });
    // The second switch confirmed, its request not yet on the stream: the page owes its own node.
    expect(hasOpenHandoffRequest([userMsg("2026-09-16T00:42:00.000Z", "hi"), stale], second)).toBe(false);
    // Its request lands: the walk's node takes over.
    expect(hasOpenHandoffRequest([userMsg("2026-09-16T00:42:00.000Z", "hi"), stale, live], second)).toBe(true);
  });

  it("counts a user turn only for a message the user typed", () => {
    // The fresh-start rule the page shares with the backend: hidden and chip messages are not turns.
    const welcome = userMsg("t1", "/welcome", "u-w", { display: "hidden" });
    const chip = userMsg("t2", "Stop hook feedback:\nx", "u-c", { display: "chip" });
    expect(hasUserTurn([welcome, assistantText("t3", "hi"), chip])).toBe(false);
    expect(hasUserTurn([welcome, userMsg("t4", "hello")])).toBe(true);
    // A successor's handoff prompt is a chip that carries the user's own message: context to hand on.
    const prompt = userMsg("t5", 'You are continuing the chat "Chat 1" (chat id agent-a). Read the summary.', "u-p", {
      display: "chip",
      display_label: "Handoff prompt",
    });
    expect(hasUserTurn([welcome, prompt])).toBe(true);
    // A seeded chat's first send is the user's own words behind the context block the chat app
    // prefixed for the agent, so it counts even though the bubble shows only the words.
    const seededFirstSend = userMsg("t7", "<chat-seed-context>...</chat-seed-context>\n1", "u-s", {
      display: "prompt_with_context",
      display_body: "1",
    });
    expect(hasUserTurn([seededFirstSend])).toBe(true);
    // And it belongs to the handoff node the switch closed, not to the successor's opening section,
    // which then holds only the successor's reply.
    const sections = buildSections(
      [userMsg("t0", "do it"), summaryRequest("t3"), agentSwitch("t4", "sw1"), prompt, assistantText("t6", "hello")],
      new Map(),
      true,
    );
    expect(sections).toHaveLength(2);
    const node = handoffNodeOf(sections[0].items[0]);
    expect(node.switch?.event_id).toBe("sw1");
    expect(node.prompt?.event_id).toBe("u-p");
    const opening = sections[1];
    expect(opening.user_event).toBeNull();
    expect(opening.items.map((i) => i.kind)).toEqual([]);
    expect(opening.trailing_reply.map((e) => e.event_id)).toEqual(["a-t6"]);
    // With no summary request in the loaded window the switch made the node itself; the prompt
    // still lands on it, past the hidden lines a model pick sends the successor first. A reply
    // before it means the successor's own turn has begun, and a later chip is the successor's own.
    const modelPick = userMsg("t4a", "/model claude-opus-5", "u-m", { display: "hidden" });
    const pickOutput = userMsg("t4b", "<local-command-stdout>Set model</local-command-stdout>", "u-o", {
      display: "hidden",
    });
    const switchOnly = buildSections([agentSwitch("t4", "sw1"), modelPick, pickOutput, prompt], new Map(), true);
    expect(handoffNodeOf(switchOnly[0].items[0]).prompt?.event_id).toBe("u-p");
    expect(switchOnly[1].items).toEqual([]);
    const replied = buildSections([agentSwitch("t4", "sw1"), assistantText("t5", "hi"), prompt], new Map(), true);
    expect(handoffNodeOf(replied[0].items[0]).prompt).toBeNull();
    expect(replied.map((s) => s.user_event?.event_id ?? null)).toEqual([null, null, "u-p"]);
    const other = buildSections([agentSwitch("t4", "sw1"), chip], new Map(), true);
    expect(handoffNodeOf(other[0].items[0]).prompt).toBeNull();
    expect(other.map((s) => s.user_event?.event_id ?? null)).toEqual([null, null, "u-c"]);
  });

  it("opens the successor's section on the message the switch carries", () => {
    // The message the user switched with rides inside the successor's prompt, so the switch
    // marker carries it and the section it opens shows it as the user's bubble; a marker with
    // none (a fresh start, whose message arrives as a turn of its own) opens a bubble-less one.
    const carried = agentSwitch("t4", "sw1", "claude", "codex", ["m-trigger", "Carry on in Codex"]);
    const prompt = userMsg("t5", 'You are continuing the chat "Chat 1" (chat id agent-a). Carry on in Codex', "u-p", {
      display: "chip",
      display_label: "Handoff prompt",
    });
    const sections = buildSections(
      [userMsg("t1", "do it"), summaryRequest("t3"), carried, prompt, assistantText("t6", "on it")],
      new Map(),
      true,
    );
    expect(sections).toHaveLength(2);
    const opening = sections[1];
    expect(opening.user_event?.content).toBe("Carry on in Codex");
    expect(opening.user_event?.event_id).toBe("sw1:message");
    expect(opening.trailing_reply.map((e) => e.event_id)).toEqual(["a-t6"]);
    expect(handoffNodeOf(sections[0].items[0]).prompt?.event_id).toBe("u-p");
    const bare = buildSections([userMsg("t1", "do it"), agentSwitch("t4", "sw1")], new Map(), true);
    expect(bare[1].user_event).toBeNull();
  });

  it("marks nothing where the chat's first agent takes over from the seed segment", () => {
    // The seed segment is the conversation the Imbue Studio app wrote before the workspace existed;
    // nothing was handed off to the first agent, so the switch after it is a turn boundary
    // with no handoff node, and the user's first message opens its own section.
    const events: TranscriptEvent[] = [
      userMsg("t1", "Wait.. what is honest software?", "u-t1", { source: "seed" }),
      assistantText("t2", "Software that works for you."),
      agentSwitch("t3", "sw1", "seed", "claude"),
      userMsg("t4", "Let's build something"),
      assistantText("t5", "On it."),
    ];
    const sections = buildSections(events, new Map(), true);

    expect(sections.flatMap((s) => s.items.map((i) => i.kind))).not.toContain("handoff");
    expect(sections.map((s) => s.user_event?.event_id ?? null)).toEqual(["u-t1", null, "u-t4"]);
    expect(sections[0].trailing_reply.map((e) => e.event_id)).toEqual(["a-t2"]);
    expect(sections[1].items).toEqual([]);
    expect(sections[2].trailing_reply.map((e) => e.event_id)).toEqual(["a-t5"]);
  });

  it("carries a step still open at the switch over into the new agent's section", () => {
    const events: TranscriptEvent[] = [
      userMsg("t1", "do it"),
      tkMsg("t2", 'tk create --step "Carry me"', "c1"),
      tkMsg("t3", "tk start cod-step-aaaa", "c2"),
      agentSwitch("t4", "sw1"),
      workMsg("t5", "Read", "c3"),
    ];
    const results = new Map<string, ToolResultEvent>([
      ["c1", result("t2r", "c1", "Created cod-step-aaaa: Carry me")],
      ["c2", result("t3r", "c2", "Updated cod-step-aaaa -> in_progress\ntk-step cod-step-aaaa title: Carry me")],
    ]);
    const sections = buildSections(events, results, true);

    expect(sections).toHaveLength(2);
    const carried = sections[1].items.filter((i): i is Extract<TimelineItem, { kind: "step" }> => i.kind === "step");
    expect(carried.map((i) => i.step.ticket_id)).toEqual(["cod-step-aaaa"]);
    expect(carried[0].step.is_carryover).toBe(true);
    // A carried step leads its section, as it does after a user turn; the switch node stays behind
    // in the retiring agent's turn.
    expect(sections[1].items.map((i) => i.kind)).toEqual(["step"]);
    expect(sections[0].items.map((i) => i.kind)).toEqual(["step", "handoff"]);
  });

  // The successor answers the message the user switched with: a step the retiring agent left open
  // does not take that answer as its caption, until the successor works in it.
  it("keeps a step carried over a switch out of the successor's answer until it works in it", () => {
    const events: TranscriptEvent[] = [
      userMsg("t0", "free up disk"),
      tkMsg("t1", "tk start s1", "k1"),
      result("t1", "k1", startOut("s1", "Check overall disk usage")),
      agentSwitch("t2", "sw1", "claude", "codex", ["m-trigger", "what's RAM?"]),
      assistantText("t3", "RAM is short-term memory.", "ans"),
    ];
    const answering = run(events, /* idle */ false);
    expect(answering[1].live_step_id).toBeNull();
    expect(stepItems(answering[1].items)).toHaveLength(0);
    expect(answering[1].trailing_reply.map((e) => e.event_id)).toEqual(["ans"]);

    const working = run([...events, workMsg("t4", "Bash", "w1"), result("t4", "w1", "ok")], /* idle */ false);
    expect(working[1].live_step_id).toBe("s1");
    expect(stepItems(working[1].items)[0].events.map((e) => e.event_id)).toEqual(["a-w1"]);
  });
});

describe("secret requests", () => {
  // The secret card is the permission card's sibling: lifted out of any open step,
  // resolved by its own request id when the chat app's notice lands, and the notice
  // opens a fresh turn with no user bubble.

  it("lifts a secret request out of the open step and marks it stored by id, carrying the step over", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "connect me to the widget API"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Connect to the widget API")),
      secretMsg("2026-05-01T01:00:02Z", "sec"),
      secretResult("2026-05-01T01:00:02Z", "sec", "secret-1", "svc"),
      userMsg(
        "2026-05-01T01:00:03Z",
        "Secret stored: data/.secrets/svc.env (A) (secret: stored, request_id: secret-1)",
        "u-res",
        { display: "secret_resolution", resolution: "stored", request_id: "secret-1" },
      ),
      workMsg("2026-05-01T01:00:04Z", "Bash", "w-after"),
      result("2026-05-01T01:00:04Z", "w-after", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections).toHaveLength(2);
    expect(sections[0].items.map((i) => i.kind)).toEqual(["step", "permission"]);
    expect(verdictFor(sections[0].items[1] as PermissionItem, "secret-1")).toBe("stored");
    expect(sections[1].user_event).toBeNull();
    expect(stepItems(sections[1].items)[0].is_carryover).toBe(true);
  });

  it("keeps a step the turn moved past off the timeline across a secret's notice", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "free up disk"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Check overall disk usage")),
      userMsg("2026-05-01T01:00:02Z", "connect me to the widget API instead"),
      tkMsg("2026-05-01T01:00:03Z", "tk start s2", "c-s2"),
      result("2026-05-01T01:00:03Z", "c-s2", startOut("s2", "Connect to the widget API")),
      secretMsg("2026-05-01T01:00:04Z", "sec"),
      secretResult("2026-05-01T01:00:04Z", "sec", "secret-1", "svc"),
      userMsg(
        "2026-05-01T01:00:05Z",
        "Secret stored: data/.secrets/svc.env (A) (secret: stored, request_id: secret-1)",
        "u-res",
        { display: "secret_resolution", resolution: "stored", request_id: "secret-1" },
      ),
      workMsg("2026-05-01T01:00:06Z", "Bash", "w-after"),
      result("2026-05-01T01:00:06Z", "w-after", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => stepItems(s.items).map((step) => step.ticket_id))).toEqual([["s1"], ["s2"], ["s2"]]);
    expect(sections[2].live_step_id).toBe("s2");
  });

  it("carries the decline note onto the card by id", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      secretMsg("2026-05-01T01:00:01Z", "sec"),
      secretResult("2026-05-01T01:00:01Z", "sec", "secret-1", "svc"),
      userMsg(
        "2026-05-01T01:00:02Z",
        "Secret declined: data/.secrets/svc.env (A) (secret: declined, request_id: secret-1) not this account",
        "u-res",
        { display: "secret_resolution", resolution: "declined", request_id: "secret-1" },
      ),
    ];
    const sections = run(events);
    const item = sections[0].items[0] as PermissionItem;
    expect(verdictFor(item, "secret-1")).toBe("declined");
    expect(item.secretNotesByRequestId.get("secret-1")).toBe("not this account");
  });

  it("marks an earlier pending request for the same file superseded when a later one appears", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      secretMsg("2026-05-01T01:00:01Z", "sec-1"),
      secretResult("2026-05-01T01:00:01Z", "sec-1", "secret-1", "svc"),
      secretMsg("2026-05-01T01:00:02Z", "sec-other"),
      secretResult("2026-05-01T01:00:02Z", "sec-other", "secret-other", "other"),
      secretMsg("2026-05-01T01:00:03Z", "sec-2"),
      secretResult("2026-05-01T01:00:03Z", "sec-2", "secret-2", "svc"),
    ];
    const sections = run(events);
    const item = sections[0].items[0] as PermissionItem;
    expect(verdictFor(item, "secret-1")).toBe("superseded");
    expect(verdictFor(item, "secret-other")).toBeNull();
    expect(verdictFor(item, "secret-2")).toBeNull();
  });

  it("does not supersede a request that had already been answered", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "go"),
      secretMsg("2026-05-01T01:00:01Z", "sec-1"),
      secretResult("2026-05-01T01:00:01Z", "sec-1", "secret-1", "svc"),
      userMsg(
        "2026-05-01T01:00:02Z",
        "Secret stored: data/.secrets/svc.env (A) (secret: stored, request_id: secret-1)",
        "u-res",
        { display: "secret_resolution", resolution: "stored", request_id: "secret-1" },
      ),
      secretMsg("2026-05-01T01:00:03Z", "sec-2"),
      secretResult("2026-05-01T01:00:03Z", "sec-2", "secret-2", "svc"),
    ];
    const sections = run(events);
    expect(verdictFor(sections[0].items[0] as PermissionItem, "secret-1")).toBe("stored");
  });

  // The agent is woken by the secret notice and a background task's notice together: the step
  // shows once, under the notice, not also as an empty node in the verdict's section.
  it("carries an open step past a secret notice and a notice that follows it without an empty node", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "connect me to the widget API", "u1"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Connect to the widget API")),
      secretMsg("2026-05-01T01:00:02Z", "sec"),
      secretResult("2026-05-01T01:00:02Z", "sec", "secret-1", "svc"),
      userMsg(
        "2026-05-01T01:00:03Z",
        "Secret stored: data/.secrets/svc.env (A) (secret: stored, request_id: secret-1)",
        "u-res",
        { display: "secret_resolution", resolution: "stored", request_id: "secret-1" },
      ),
      notice("2026-05-01T01:00:04Z", "n1"),
      workMsg("2026-05-01T01:00:05Z", "Bash", "w-after"),
      result("2026-05-01T01:00:05Z", "w-after", "ok"),
    ];
    const sections = run(events, /* idle */ false);
    expect(sections.map((s) => s.user_event?.event_id ?? null)).toEqual(["u1", null, "n1"]);
    expect(verdictFor(sections[0].items[1] as PermissionItem, "secret-1")).toBe("stored");
    expect(sections[1].items).toEqual([]);
    const live = stepItems(sections[2].items);
    expect(live.map((s) => s.ticket_id)).toEqual(["s1"]);
    expect(live[0].is_carryover).toBe(true);
    expect(live[0].is_frontier).toBe(true);
    expect(live[0].events.map((e) => e.event_id)).toEqual(["a-w-after"]);
  });
});

describe("generated images", () => {
  // Images a call generated are what the user asked for, so they break out of any
  // step into their own item right after the call's message -- while the call itself
  // stays where it was routed.

  /** The result of a call whose output carries images. */
  function imageResult(ts: string, callId: string, count: number, isGenerated: boolean): ToolResultEvent {
    return {
      timestamp: ts,
      type: "tool_result",
      event_id: `r-${callId}`,
      source: "test",
      tool_call_id: callId,
      tool_name: "exec",
      output_chars: 40,
      is_error: false,
      image_count: count,
      ...(isGenerated ? { is_generated_image: true } : {}),
    };
  }

  type ImagesItem = Extract<TimelineItem, { kind: "generated_images" }>;

  function imagesItems(items: TimelineItem[]): ImagesItem[] {
    return items.filter((i): i is ImagesItem => i.kind === "generated_images");
  }

  it("lifts the images out of the open step, leaving the call that made them inside it", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "draw me a fox"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Draw the fox")),
      workMsg("2026-05-01T01:00:02Z", "exec", "gen"),
      imageResult("2026-05-01T01:00:02Z", "gen", 1, true),
      workMsg("2026-05-01T01:00:03Z", "exec", "w2"),
      result("2026-05-01T01:00:03Z", "w2", "ok"),
    ];
    const items = run(events, /* idle */ false)[0].items;
    expect(items.map((i) => i.kind)).toEqual(["step", "generated_images"]);
    expect(stepItems(items)[0].events.map((e) => e.event_id)).toEqual(["a-gen", "a-w2"]);
    const [images] = imagesItems(items);
    expect(images.event.event_id).toBe("a-gen");
    expect(images.results.map((r) => r.event_id)).toEqual(["r-gen"]);
  });

  it("stands between the steps around it, at the call's position", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "draw me a fox, then frame it"),
      tkMsg("2026-05-01T01:00:01Z", "tk start s1", "c-s1"),
      result("2026-05-01T01:00:01Z", "c-s1", startOut("s1", "Draw the fox")),
      workMsg("2026-05-01T01:00:02Z", "exec", "gen"),
      imageResult("2026-05-01T01:00:02Z", "gen", 1, true),
      tkMsg("2026-05-01T01:00:03Z", "tk close s1; tk start s2", "x-s1"),
      result("2026-05-01T01:00:03Z", "x-s1", `${closeOut("s1", "Draw the fox")}\n${startOut("s2", "Frame it")}`),
      workMsg("2026-05-01T01:00:04Z", "exec", "w2"),
      result("2026-05-01T01:00:04Z", "w2", "ok"),
    ];
    const items = run(events, /* idle */ false)[0].items;
    expect(items.map((i) => (i.kind === "step" ? i.step.ticket_id : i.kind))).toEqual([
      "s1",
      "generated_images",
      "s2",
    ]);
  });

  it("splits a run with no step open at the call, so the images follow the chips of the calls before them", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "draw me a fox"),
      workMsg("2026-05-01T01:00:01Z", "exec", "w1"),
      result("2026-05-01T01:00:01Z", "w1", "ok"),
      workMsg("2026-05-01T01:00:02Z", "exec", "gen"),
      imageResult("2026-05-01T01:00:02Z", "gen", 2, true),
      workMsg("2026-05-01T01:00:03Z", "exec", "w3"),
      result("2026-05-01T01:00:03Z", "w3", "ok"),
    ];
    const items = run(events)[0].items;
    expect(items.map((i) => i.kind)).toEqual(["ungrouped", "generated_images", "ungrouped"]);
    expect(ungroupedIds(items)).toEqual(["a-w1", "a-gen", "a-w3"]);
  });

  it("appears once the result that carries the images lands, on whichever call's result that is", () => {
    // Codex can start generating in one `exec` and get the image back on a later `wait`.
    const started = [
      userMsg("2026-05-01T01:00:00Z", "draw me a fox"),
      workMsg("2026-05-01T01:00:01Z", "exec", "gen"),
      result("2026-05-01T01:00:01Z", "gen", "Script running with cell ID 1"),
      workMsg("2026-05-01T01:00:02Z", "wait", "wait"),
    ];
    expect(imagesItems(run(started, /* idle */ false)[0].items)).toHaveLength(0);

    const landed = run([...started, imageResult("2026-05-01T01:00:03Z", "wait", 1, true)], /* idle */ false);
    const [images] = imagesItems(landed[0].items);
    expect(images.event.event_id).toBe("a-wait");
    expect(landed[0].items.map((i) => i.kind)).toEqual(["ungrouped", "generated_images"]);
  });

  it("bounds the reply: what the agent said before the images stays above them, what it said after is the reply", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "draw me a fox"),
      assistantText("2026-05-01T01:00:01Z", "Drawing it now.", "a-before"),
      workMsg("2026-05-01T01:00:02Z", "exec", "gen"),
      imageResult("2026-05-01T01:00:02Z", "gen", 1, true),
      assistantText("2026-05-01T01:00:03Z", "Here is your fox.", "a-after"),
    ];
    const [section] = run(events);
    expect(section.items.map((i) => i.kind)).toEqual(["ungrouped", "generated_images"]);
    expect(ungroupedIds(section.items)).toEqual(["a-before", "a-gen"]);
    expect(section.trailing_reply.map((e) => e.event_id)).toEqual(["a-after"]);
  });

  it("leaves images the agent only looked at in the call's chip", () => {
    const events = [
      userMsg("2026-05-01T01:00:00Z", "what is in this screenshot?"),
      workMsg("2026-05-01T01:00:01Z", "exec", "view"),
      imageResult("2026-05-01T01:00:01Z", "view", 1, false),
    ];
    const items = run(events)[0].items;
    expect(items.map((i) => i.kind)).toEqual(["ungrouped"]);
  });
});

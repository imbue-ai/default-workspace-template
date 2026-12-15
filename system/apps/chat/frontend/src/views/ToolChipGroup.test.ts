// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The panel asks the detail cache for on-demand payloads (and kicks off fetches);
// stub those so the tests drive the state machine without mithril's XHR.
const { mockDetailState, mockRequestDetail, agent } = vi.hoisted(() => ({
  mockDetailState: vi.fn(),
  mockRequestDetail: vi.fn(),
  // What the chats model and the transcript store report for the chat: the agent's activity and its events.
  agent: { activityState: "IDLE", runningCallId: null as string | null, events: [] as unknown[] },
}));
vi.mock("../models/Response", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Response")>()),
  getEventDetailState: mockDetailState,
  getEventDetailVersion: () => 0,
  getEventsForChat: () => agent.events,
  requestEventDetail: mockRequestDetail,
}));
vi.mock("../models/Chats", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Chats")>()),
  getChatById: () => ({
    active_agent: {
      activity_state: agent.activityState,
      running_tool_call:
        agent.runningCallId === null ? null : { tool_call_id: agent.runningCallId, caption_label: null },
    },
  }),
}));

import m from "mithril";
import { icon, type IconName } from "@imbue/workspace-ui/src/components/icons";
import type { ToolCall, ToolResultEvent } from "../models/Response";
import { setBlockExpanded } from "./expansion-state";
import { ToolChipGroup, formatToolInput, type ChipCall, type ChipEntry, type StatusChip } from "./ToolChipGroup";

function chip(call: ToolCall, eventId = "a-1"): ChipCall {
  return { kind: "tool", call, eventId };
}

function result(over: Partial<ToolResultEvent> & Pick<ToolResultEvent, "tool_call_id">): ToolResultEvent {
  return {
    timestamp: "t",
    type: "tool_result",
    event_id: `r-${over.tool_call_id}`,
    source: "test",
    tool_name: "Bash",
    output_chars: 0,
    is_error: false,
    ...over,
  };
}

let root: HTMLElement;

function mount(chips: ChipEntry[], results: ToolResultEvent[] = [], isOnLine = false): void {
  const toolResults = new Map(results.map((r) => [r.tool_call_id, r]));
  m.render(root, m(ToolChipGroup, { chips, toolResults, chatId: "agent-x", isOnLine }));
}

function chipButtons(): HTMLButtonElement[] {
  return [...root.querySelectorAll<HTMLButtonElement>(".tool-chip")];
}

function labels(): string[] {
  return [...root.querySelectorAll(".tool-chip-label")].map((el) => el.textContent ?? "");
}

function detailText(): string {
  return root.querySelector(".tool-chip-detail")?.textContent ?? "";
}

/** Click a chip and re-render, as a redraw would. */
function click(index: number, chips: ChipEntry[], results: ToolResultEvent[] = []): void {
  chipButtons()[index].click();
  mount(chips, results);
}

beforeEach(() => {
  mockDetailState.mockReset();
  mockRequestDetail.mockReset();
  agent.activityState = "IDLE";
  agent.runningCallId = null;
  agent.events = [];
  root = document.createElement("div");
  document.body.appendChild(root);
});

describe("the tool chip row", () => {
  const read: ToolCall = { tool_call_id: "c1", tool_name: "Read", input_chars: 20, header_label: "Tool: Read" };
  // A real codex code-mode call: tool_name is always "exec"; the operation is buried in
  // the JS input as tools.<fn>(...), and the parser's label is what says what it ran.
  const exec: ToolCall = { tool_call_id: "c2", tool_name: "exec", input_chars: 72, header_label: "Tool: Bash" };
  const unlabelled: ToolCall = { tool_call_id: "c3", tool_name: "Grep", input_chars: 6 };

  it("says what the call did, in two halves", () => {
    const edit: ToolCall = {
      tool_call_id: "c-edit",
      tool_name: "Edit",
      input_chars: 20,
      action_verb: "edited",
      action_target: "timeline-node.ts",
    };
    mount([chip(edit)]);
    // Separate elements because they are separate facts, though they are set alike
    // -- the chip reads as one sentence, not as console output in a pill.
    expect(root.querySelector(".tool-chip-verb")?.textContent).toBe("edited");
    expect(root.querySelector(".tool-chip-target")?.textContent).toBe("timeline-node.ts");
  });

  it("prefers the agent's own words when the tool recorded any", () => {
    const bash: ToolCall = {
      tool_call_id: "c-bash",
      tool_name: "Bash",
      input_chars: 60,
      action_verb: "ran",
      action_target: "rg -n 'font-size' src/style.css",
      action_note: "Sweep the stylesheet for every size",
    };
    mount([chip(bash)]);
    // Nothing beats the agent saying what the command was for, so the note
    // replaces the verb+target rather than joining it.
    expect(labels()).toEqual(["Sweep the stylesheet for every size"]);
    expect(root.querySelector(".tool-chip-target")).toBeNull();
  });

  it("falls back to the live strip's caption for a harness that stamps no action", () => {
    // Every harness stamps `caption_label`; only some stamp the action fields. The
    // caption is the same phrase in the present tense, which reads fine on a chip
    // and beats dropping back to a bare tool name.
    const other: ToolCall = {
      tool_call_id: "c-other",
      tool_name: "exec",
      input_chars: 6,
      caption_label: "Reading foo.py",
    };
    mount([chip(other)]);
    expect(labels()).toEqual(["Reading foo.py"]);
  });

  it("falls back to the tool name for a call parsed before any label existed", () => {
    mount([chip(unlabelled)]);
    expect(labels()).toEqual(["Grep"]);
  });

  it("carries the whole phrase in the tooltip, and the tool's name only for an outside tool", () => {
    const edit: ToolCall = {
      tool_call_id: "c-title",
      tool_name: "Edit",
      input_chars: 20,
      action_verb: "edited",
      action_target: "timeline-node.ts",
    };
    const outside: ToolCall = {
      tool_call_id: "c-mcp",
      tool_name: "mcp__linear__create_issue",
      input_chars: 20,
      action_verb: "called create issue",
      action_target: "",
    };
    mount([chip(edit), chip(outside, "a-2")]);
    const [builtIn, connected] = chipButtons();
    // The row truncates a long target, so the tooltip carries the whole phrase. A built-in tool's verb already
    // says which tool ran ("edited" is Edit); an outside tool's does not say which service it came from.
    expect(builtIn.getAttribute("data-hover-tooltip")).toBe("edited timeline-node.ts");
    expect(builtIn.hasAttribute("data-hover-tooltip-detail")).toBe(false);
    expect(builtIn.hasAttribute("title")).toBe(false);
    expect(connected.getAttribute("data-hover-tooltip")).toBe("called create issue");
    expect(connected.getAttribute("data-hover-tooltip-detail")).toBe("mcp__linear__create_issue");
  });

  it("shows no detail until a chip is picked", () => {
    mount([chip(read), chip(exec)]);
    expect(root.querySelector(".tool-chip-detail")).toBeNull();
    expect(chipButtons().every((b) => b.getAttribute("aria-pressed") === "false")).toBe(true);
  });

  it("opens one chip at a time, and closes it when picked again", () => {
    mockDetailState.mockReturnValue(undefined);
    const chips = [chip(read), chip(exec)];
    mount(chips);

    click(0, chips);
    expect(chipButtons()[0].getAttribute("aria-pressed")).toBe("true");
    expect(root.querySelectorAll(".tool-chip-detail")).toHaveLength(1);

    // Picking the other one moves the panel rather than opening a second.
    click(1, chips);
    expect(chipButtons()[0].getAttribute("aria-pressed")).toBe("false");
    expect(chipButtons()[1].getAttribute("aria-pressed")).toBe("true");
    expect(root.querySelectorAll(".tool-chip-detail")).toHaveLength(1);

    click(1, chips);
    expect(root.querySelector(".tool-chip-detail")).toBeNull();
  });

  it("marks the open chip's panel as the chat's tool-call part, which themes style", () => {
    mockDetailState.mockReturnValue(undefined);
    const chips = [chip(read), chip(exec)];
    mount(chips);

    click(0, chips);
    expect(root.querySelector(".tool-chip-detail")?.getAttribute("data-part")).toBe("chat.tool-call");
  });

  it("puts the panel directly after the chip that opened it, inside the row", () => {
    mockDetailState.mockReturnValue(undefined);
    const chips = [chip(read), chip(exec), chip(unlabelled)];
    mount(chips);
    click(1, chips);

    // A long run wraps onto several lines, so a panel hung below the whole row
    // would sit lines away from its own chip. Being the chip's next sibling --
    // and full-width, which no line can share -- is what puts it directly
    // underneath wherever the chip happens to have wrapped to.
    const panel = root.querySelector(".tool-chip-detail");
    expect(panel?.previousElementSibling).toBe(chipButtons()[1]);
    expect(panel?.parentElement?.className).toContain("tool-chip-row");
  });

  it("keeps a chip open across a remount, so virtualization does not collapse it", () => {
    mockDetailState.mockReturnValue(undefined);
    // Its own call id: the expansion store is module-global and session-scoped
    // (it has to outlive the rows it describes), so a test that leaves a key set
    // would otherwise hand the next one an already-open chip.
    const kept: ToolCall = { tool_call_id: "c-kept", tool_name: "Read", input_chars: 20 };
    setBlockExpanded("chip:c-kept", true);
    mount([chip(kept)]);
    expect(root.querySelector(".tool-chip-detail")).not.toBeNull();
    setBlockExpanded("chip:c-kept", false);
  });

  // Asserted on the class rather than a computed style: Tailwind v4 emits
  // nothing for a utility that does not resolve, and jsdom has no layout.
  it("gives up its own margin at the edges of the message it sits in", () => {
    mount([chip(read)]);
    const group = root.querySelector(".tool-chip-group")!;
    expect(group.className).toContain("first:mt-0");
    expect(group.className).toContain("last:mb-0");
  });

  // The two are uneven on purpose: the line above introduces the run, the one
  // below is the agent moving on to what it found. Evening them up (to a `my-`)
  // is the tempting tidy-up, and it reads as the result being part of the work.
  it("sits closer to the line that introduces it than to what follows", () => {
    mount([chip(read)]);
    const group = root.querySelector(".tool-chip-group")!;
    expect(group.className).toContain("mt-1.5");
    expect(group.className).toContain("mb-5");
  });

  // Deliberately unmarked -- the agent explains a failure in prose below it, so
  // the chip reads like any other.
  it("leaves a failed call looking like every other chip", () => {
    // The expansion store outlives a test, and an open chip has a tone of its
    // own; closing both is what leaves the failure as the only difference.
    setBlockExpanded("chip:c1", false);
    setBlockExpanded("chip:c2", false);
    mount([chip(read), chip(exec)], [result({ tool_call_id: "c2", is_error: true })]);
    expect(chipButtons()[0].className).toContain("text-content-subtlest");
    expect(chipButtons()[1].className).toContain("text-content-subtlest");
    expect(chipButtons()[1].className).not.toContain("text-content-danger");
  });
});

describe("the call the agent is running", () => {
  const NOW = Date.UTC(2026, 10, 4, 12, 0, 0);
  const read: ToolCall = { tool_call_id: "c1", tool_name: "Read", input_chars: 20, header_label: "Tool: Read" };
  const tests: ToolCall = {
    tool_call_id: "c2",
    tool_name: "Bash",
    input_chars: 20,
    action_note: "Run the tests",
    caption_label: "Running npm test",
  };

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows the call running in its chip on the stretch's line, with how long the turn has run, then settles", () => {
    vi.spyOn(Date, "now").mockReturnValue(NOW);
    agent.activityState = "TOOL_RUNNING";
    agent.runningCallId = "c2";
    agent.events = [
      {
        timestamp: new Date(NOW - 75_000).toISOString(),
        type: "user_message",
        event_id: "u1",
        source: "test",
        role: "user",
        content: "test it",
      },
      {
        timestamp: new Date(NOW - 70_000).toISOString(),
        type: "assistant_message",
        event_id: "a-1",
        source: "test",
        model: "m",
        text: "",
        tool_calls: [read, tests],
        stop_reason: "tool_use",
        usage: null,
        is_auth_error: false,
        is_api_error: false,
        api_error_kind: null,
        is_provider_fault: false,
        api_error_message: null,
      },
      result({ tool_call_id: "c1", timestamp: new Date(NOW - 69_000).toISOString() }),
    ];
    const chips = [chip(read), chip(tests)];

    mount(chips, [result({ tool_call_id: "c1" })], true);
    const [done, running] = chipButtons();
    expect(done.classList.contains("tool-chip--running")).toBe(false);
    expect(running.classList.contains("tool-chip--running")).toBe(true);
    // The working dot stands where the icon goes, as the mark the stretch's line runs through.
    expect(running.querySelector(".tool-chip-icon")).toBeNull();
    expect(running.querySelector("[data-rail-icon]")).not.toBeNull();
    expect(running.querySelector(".tool-chip-label")?.textContent).toBe("Running npm test");
    expect(running.querySelector(".tool-chip-elapsed")?.textContent).toBe("\u00b7 1m 15s");

    // Off the line (a step's opened work), the status row says the call, so its chip stays an ordinary chip.
    mount(chips, [result({ tool_call_id: "c1" })], false);
    const offLine = chipButtons()[1];
    expect(offLine.classList.contains("tool-chip--running")).toBe(false);
    expect(offLine.querySelector(".tool-chip-icon")).not.toBeNull();
    expect(offLine.querySelector(".tool-chip-label")?.textContent).toBe("Run the tests");

    // The call running now is one past the held events (the reader paged back), so no held chip is it.
    agent.runningCallId = "c3";
    mount(chips, [result({ tool_call_id: "c1" })], true);
    const pastTheWindow = chipButtons()[1];
    expect(pastTheWindow.classList.contains("tool-chip--running")).toBe(false);
    expect(pastTheWindow.querySelector(".tool-chip-label")?.textContent).toBe("Run the tests");

    agent.activityState = "THINKING";
    agent.runningCallId = null;
    mount(chips, [result({ tool_call_id: "c1" }), result({ tool_call_id: "c2" })], true);
    const settled = chipButtons()[1];
    expect(settled.classList.contains("tool-chip--running")).toBe(false);
    expect(settled.querySelector(".tool-chip-icon")).not.toBeNull();
    expect(settled.querySelector(".tool-chip-label")?.textContent).toBe("Run the tests");
  });
});

describe("the open chip's detail panel", () => {
  const call: ToolCall = { tool_call_id: "pc-1", tool_name: "Bash", input_chars: 4000 };
  const done = result({ tool_call_id: "pc-1", output_chars: 5000 });

  beforeEach(() => {
    setBlockExpanded("chip:pc-1", true);
    setBlockExpanded("chip-output:pc-1", false);
  });

  it("shows loading notes and requests both payloads while nothing is cached", () => {
    mockDetailState.mockReturnValue(undefined);
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).toContain("Loading");
    expect(mockRequestDetail).toHaveBeenCalledWith("agent-x", "a-pc-1");
    expect(mockRequestDetail).toHaveBeenCalledWith("agent-x", "r-pc-1");
  });

  it("renders the full fetched input and output once loaded", () => {
    mockDetailState.mockImplementation((_chatId: string, eventId: string) =>
      eventId === "a-pc-1"
        ? {
            state: "loaded",
            detail: { inputs_by_tool_call_id: { "pc-1": "the whole input" }, output: null, thinking: null },
          }
        : { state: "loaded", detail: { inputs_by_tool_call_id: {}, output: "the whole output", thinking: null } },
    );
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).toContain("the whole input");
    expect(detailText()).toContain("the whole output");
  });

  /** Stub the detail fetch so the output pane loads `output` and the input is absent. */
  function loadOutput(output: string): void {
    mockDetailState.mockImplementation((_chatId: string, eventId: string) =>
      eventId === "a-pc-1"
        ? { state: "loaded", detail: { inputs_by_tool_call_id: {}, output: null, thinking: null } }
        : { state: "loaded", detail: { inputs_by_tool_call_id: {}, output, thinking: null } },
    );
  }

  function toggle(): HTMLButtonElement | null {
    return root.querySelector<HTMLButtonElement>(".tool-call-output-toggle");
  }

  // The chip that opened the panel can be a screenful above it once the output is
  // long, so the header repeats what the call was and carries the way out.
  it("heads the panel with the call's own phrase and a close control", () => {
    loadOutput("out");
    mount([chip({ ...call, action_note: "Check disk usage" }, "a-pc-1")], [done]);
    const header = root.querySelector(".tool-chip-detail-header")!;
    expect(header.textContent).toContain("Check disk usage");
    expect(header.querySelector(".tool-chip-detail-close")).not.toBeNull();
  });

  it("closes the chip from the header's close control", () => {
    loadOutput("out");
    mount([chip(call, "a-pc-1")], [done]);
    root.querySelector<HTMLButtonElement>(".tool-chip-detail-close")!.click();
    mount([chip(call, "a-pc-1")], [done]);
    expect(root.querySelector(".tool-chip-detail")).toBeNull();
  });

  it("shows a short output whole, with nothing to ask about", () => {
    loadOutput(Array.from({ length: 20 }, (_, i) => `line ${i + 1}`).join("\n"));
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).toContain("line 20");
    expect(toggle()).toBeNull();
  });

  // A trailing newline must not make a 20-line output look like 21 and get clamped.
  it("does not count the empty line a trailing newline leaves behind", () => {
    loadOutput(Array.from({ length: 20 }, (_, i) => `line ${i + 1}`).join("\n") + "\n");
    mount([chip(call, "a-pc-1")], [done]);
    expect(toggle()).toBeNull();
  });

  it("clamps a long output and offers the whole of it by line count", () => {
    loadOutput(Array.from({ length: 64 }, (_, i) => `line ${i + 1}`).join("\n"));
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).toContain("line 20");
    expect(detailText()).not.toContain("line 21");
    expect(toggle()!.textContent).toBe("View all 64 lines");
  });

  it("opens the clamp up, and offers the way back", () => {
    loadOutput(Array.from({ length: 64 }, (_, i) => `line ${i + 1}`).join("\n"));
    mount([chip(call, "a-pc-1")], [done]);
    toggle()!.click();
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).toContain("line 64");
    expect(toggle()!.textContent).toBe("Show less");
  });

  // The unfold is a second key in a store nothing sweeps, so it has to be cleared
  // with the chip or a reopened panel dumps the whole log again.
  it("forgets an unfolded output when the chip is closed", () => {
    loadOutput(Array.from({ length: 64 }, (_, i) => `line ${i + 1}`).join("\n"));
    mount([chip(call, "a-pc-1")], [done]);
    toggle()!.click();
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).toContain("line 64");

    root.querySelector<HTMLButtonElement>(".tool-chip-detail-close")!.click();
    setBlockExpanded("chip:pc-1", true);
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).not.toContain("line 64");
    expect(toggle()!.textContent).toBe("View all 64 lines");
  });

  // Minified JSON, base64, a captured request body: one logical line the pane
  // wraps into hundreds of visual ones, which a line count alone never catches.
  it("clamps a payload with no newlines in it at all", () => {
    loadOutput("x".repeat(5000));
    mount([chip(call, "a-pc-1")], [done]);
    expect(toggle()!.textContent).toBe("Show the whole output");
    expect(root.querySelector(".tool-call-output")!.textContent!.length).toBeLessThan(5000);
  });

  it("shows the quiet placeholder when the payload is gone", () => {
    mockDetailState.mockReturnValue({ state: "unavailable" });
    mount([chip(call, "a-pc-1")], [done]);
    expect(detailText()).toContain("No longer available");
  });

  it("leads with a failure's resident snippet, which is readable before any fetch lands", () => {
    mockDetailState.mockReturnValue(undefined);
    const failed = result({
      tool_call_id: "pc-1",
      output_chars: 5000,
      is_error: true,
      error_snippet: "FileNotFoundError: no such file",
    });
    mount([chip(call, "a-pc-1")], [failed]);
    expect(root.querySelector(".tool-call-error-snippet")?.textContent).toContain("FileNotFoundError: no such file");
    // Still loading the real output, and the snippet did not wait for it.
    expect(detailText()).toContain("Loading");
  });

  function paneImages(): HTMLImageElement[] {
    return [...root.querySelectorAll<HTMLImageElement>(".tool-chip-detail img")];
  }

  it("shows the images an output carries under its text, each from the result's images route", () => {
    loadOutput("Viewed the screenshot");
    mount([chip(call, "a-pc-1")], [{ ...done, image_count: 2 }]);
    const sections = [...root.querySelectorAll(".tool-call-output, .tool-call-images")];
    expect(sections.map((section) => section.className.split(" ")[0])).toEqual([
      "tool-call-output",
      "tool-call-images",
    ]);
    expect(paneImages().map((image) => image.getAttribute("src"))).toEqual([
      "/api/chats/agent-x/events/r-pc-1/images/0",
      "/api/chats/agent-x/events/r-pc-1/images/1",
    ]);
  });

  it("leaves generated images out, since they show on the transcript by themselves", () => {
    loadOutput("Generated an image");
    mount([chip(call, "a-pc-1")], [{ ...done, image_count: 1, is_generated_image: true }]);
    expect(paneImages()).toEqual([]);
  });
});

describe("a status chip in the row", () => {
  const read: ToolCall = { tool_call_id: "sc-read", tool_name: "Read", input_chars: 20, header_label: "Tool: Read" };

  function statusChip(id: string, output: string): StatusChip {
    return {
      kind: "status",
      id,
      label: `Status ${id}`,
      icon: "package",
      chipClass: "status-marker",
      detailClass: "status-detail-marker",
      sections: [
        { kind: "content", render: () => m("div", { class: "status-intro" }, "Why it happened") },
        { kind: "output", marker: "status-output", text: output },
      ],
    };
  }

  beforeEach(() => {
    for (const key of ["chip:sc-read", "chip:sc-1", "chip:sc-2", "chip-output:sc-1"]) setBlockExpanded(key, false);
  });

  it("wears the tool chip's chrome, with its own marker, glyph and label", () => {
    mount([chip(read), statusChip("sc-1", "out")]);
    const button = chipButtons()[1];
    expect(button.className).toContain("tool-chip");
    expect(button.className).toContain("status-marker");
    expect(button.getAttribute("data-hover-tooltip")).toBe("Status sc-1");
    expect(labels()[1]).toBe("Status sc-1");
    // lucide `package`: the polyline that draws its lid.
    expect(button.querySelector("svg polyline")?.getAttribute("points")).toBe("3.29 7 12 12 20.71 7");
  });

  it("opens one at a time with the tool chips around it", () => {
    mockDetailState.mockReturnValue(undefined);
    const chips: ChipEntry[] = [chip(read), statusChip("sc-1", "out"), statusChip("sc-2", "out")];
    mount(chips);
    click(0, chips);
    click(1, chips);
    expect(chipButtons().map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "true", "false"]);
    click(2, chips);
    expect(chipButtons().map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "false", "true"]);
    expect(root.querySelectorAll(".tool-chip-detail")).toHaveLength(1);
  });

  it("heads its panel with its own glyph and label, and lays its sections out with the dashed rule", () => {
    setBlockExpanded("chip:sc-1", true);
    mount([statusChip("sc-1", "the summary")]);
    const panel = root.querySelector(".tool-chip-detail")!;
    expect(panel.classList.contains("status-detail-marker")).toBe(true);
    const header = panel.querySelector(".tool-chip-detail-header")!;
    expect(header.querySelector(".tool-chip-detail-title")?.textContent).toBe("Status sc-1");
    expect(header.querySelector("svg polyline")?.getAttribute("points")).toBe("3.29 7 12 12 20.71 7");
    const [first, second, ...rest] = Array.from(panel.children).slice(1);
    expect(first.classList.contains("status-intro")).toBe(true);
    expect(second.className).toContain("border-dashed");
    expect(second.querySelector(".status-output")?.textContent).toBe("the summary");
    expect(rest).toEqual([]);
    // Everything it shows is the page's own: nothing is fetched.
    expect(mockRequestDetail).not.toHaveBeenCalled();
  });

  it("is not marked as the tool-call part: it is not a tool the agent called", () => {
    setBlockExpanded("chip:sc-1", true);
    mount([statusChip("sc-1", "the summary")]);
    expect(root.querySelector(".tool-chip-detail")?.hasAttribute("data-part")).toBe(false);
  });

  it("clamps a long output the way a tool's is, and forgets the unfold when closed", () => {
    setBlockExpanded("chip:sc-1", true);
    const long = Array.from({ length: 30 }, (_, i) => `line ${i + 1}`).join("\n");
    const chips = [statusChip("sc-1", long)];
    mount(chips);
    expect(detailText()).not.toContain("line 21");
    root.querySelector<HTMLButtonElement>(".tool-call-output-toggle")!.click();
    mount(chips);
    expect(detailText()).toContain("line 30");

    root.querySelector<HTMLButtonElement>(".tool-chip-detail-close")!.click();
    mount(chips);
    expect(root.querySelector(".tool-chip-detail")).toBeNull();
    setBlockExpanded("chip:sc-1", true);
    mount(chips);
    expect(detailText()).not.toContain("line 21");
  });
});

describe("the input a panel shows", () => {
  it("shows a lone remaining field bare -- for a shell call, just the command", () => {
    const raw = JSON.stringify({ command: "rg -n 'font-size' src/style.css", description: "Sweep the stylesheet" });
    // The note is already the chip; printing it here too would leave the panel a
    // JSON blob whose only real content is the command.
    expect(formatToolInput(raw, "Sweep the stylesheet")).toBe("rg -n 'font-size' src/style.css");
  });

  it("still drops the note's field when the backend clipped the note to fit the chip", () => {
    // A long description is shown on the chip as a shortened note (79 chars + an
    // ellipsis), so it no longer equals the raw value -- but it is still the field
    // the note came from, and printing it in full here would repeat the chip.
    const description =
      "Run the full backend and frontend suites, then confirm the coverage threshold still holds fine";
    const note = description.slice(0, 79) + "…";
    const raw = JSON.stringify({ command: "uv run pytest", description });
    expect(formatToolInput(raw, note)).toBe("uv run pytest");
  });

  it("still drops the note's field when the backend collapsed the value's whitespace", () => {
    // The note is the description with its whitespace collapsed, so a raw value
    // with a newline or a doubled space no longer matches it verbatim.
    const raw = JSON.stringify({ command: "ls", description: "List   the\nfiles" });
    expect(formatToolInput(raw, "List the files")).toBe("ls");
  });

  it("keeps the note when it is not what the chip is showing", () => {
    const raw = JSON.stringify({ command: "ls", description: "List files" });
    expect(formatToolInput(raw, undefined)).toBe("command: ls\ndescription: List files");
  });

  it("lays several fields out as lines, dropping a multi-line value below its key", () => {
    const raw = JSON.stringify({ file_path: "src/a.ts", old_string: "one\ntwo", new_string: "three" });
    expect(formatToolInput(raw)).toBe("file_path: src/a.ts\nold_string:\none\ntwo\nnew_string: three");
  });

  it("leaves an input that is not a JSON object alone", () => {
    // codex's code-mode input is a JavaScript program, not an object.
    expect(formatToolInput("await tools.exec_command({ cmd: 'ls' })")).toBe("await tools.exec_command({ cmd: 'ls' })");
  });

  it("leads with the verb only where the chip is showing the note instead", () => {
    const bash: ToolCall = {
      tool_call_id: "pv-1",
      tool_name: "Bash",
      input_chars: 60,
      action_verb: "ran",
      action_target: "npm test",
      action_note: "Run the chat frontend tests",
    };
    const edit: ToolCall = {
      tool_call_id: "pv-2",
      tool_name: "Edit",
      input_chars: 60,
      action_verb: "edited",
      action_target: "src/a.ts",
    };
    mockDetailState.mockReturnValue({
      state: "loaded",
      detail: {
        inputs_by_tool_call_id: {
          "pv-1": JSON.stringify({ command: "npm test", description: "Run the chat frontend tests" }),
          "pv-2": JSON.stringify({ file_path: "src/a.ts", new_string: "x" }),
        },
        output: null,
        thinking: null,
      },
    });

    setBlockExpanded("chip:pv-1", true);
    mount([chip(bash)]);
    // The chip says the note, so the pane supplies the missing half.
    expect(root.querySelector(".tool-call-input .tool-call-verb")?.textContent).toBe("ran");
    setBlockExpanded("chip:pv-1", false);

    setBlockExpanded("chip:pv-2", true);
    mount([chip(edit)]);
    // The chip already reads "edited src/a.ts", so the verb here would say it
    // twice.
    expect(root.querySelector(".tool-call-input .tool-call-verb")).toBeNull();
    setBlockExpanded("chip:pv-2", false);
  });

  it("leads a call that was refused or failed with no output with no verb, since it may not have run", () => {
    const sleep: ToolCall = {
      tool_call_id: "pv-3",
      tool_name: "Shell",
      input_chars: 60,
      action_verb: "ran",
      action_target: "sleep 20",
      action_note: "slow foreground sleep",
    };
    mockDetailState.mockReturnValue({
      state: "loaded",
      detail: {
        inputs_by_tool_call_id: {
          "pv-3": JSON.stringify({ command: "sleep 20", description: "slow foreground sleep" }),
        },
        output: "Blocked by a workspace guard: Do not wait with a foreground `sleep`.",
        thinking: null,
      },
    });
    const refused = result({ tool_call_id: "pv-3", is_error: true, output_chars: 69 });

    setBlockExpanded("chip:pv-3", true);
    mount([chip(sleep)], [refused]);
    expect(root.querySelector(".tool-call-input")?.textContent).toBe("sleep 20");
    expect(root.querySelector(".tool-call-input .tool-call-verb")).toBeNull();
    // A call that failed with an error of its own ran, and still says so.
    mount([chip(sleep)], [{ ...refused, error_snippet: "Exit code 1" }]);
    expect(root.querySelector(".tool-call-input .tool-call-verb")?.textContent).toBe("ran");
    setBlockExpanded("chip:pv-3", false);
  });

  it("renders nothing when the chip already said everything the input held", () => {
    expect(formatToolInput(JSON.stringify({ description: "Only a note" }), "Only a note")).toBe("");
  });
});

describe("tool chip icons", () => {
  function renderedIconHtml(call: ToolCall): string {
    mount([chip(call)]);
    return root.querySelector(".tool-chip-icon")?.innerHTML ?? "";
  }

  function expectedIconHtml(name: IconName): string {
    const tmp = document.createElement("div");
    tmp.innerHTML = icon(name);
    return tmp.querySelector("svg")?.innerHTML ?? "";
  }

  it.each<[string, ToolCall, IconName]>([
    [
      "codex exec_command uses terminal via header_label",
      { tool_call_id: "i1", tool_name: "exec", input_chars: 10, header_label: "Tool: Bash" },
      "terminal",
    ],
    [
      "codex apply_patch update uses edit via header_label",
      { tool_call_id: "i2", tool_name: "exec", input_chars: 10, header_label: "Tool: Edit" },
      "edit",
    ],
    [
      "codex apply_patch delete uses trash via header_label",
      { tool_call_id: "i3", tool_name: "exec", input_chars: 10, header_label: "Tool: Delete" },
      "trash",
    ],
    [
      "codex web search uses globe via header_label",
      { tool_call_id: "i4", tool_name: "exec", input_chars: 10, header_label: "Tool: WebSearch" },
      "globe",
    ],
    [
      "codex view_image uses file via header_label",
      { tool_call_id: "i5", tool_name: "exec", input_chars: 10, header_label: "Tool: ViewImage" },
      "file",
    ],
    [
      "snake_case tool_name uses normalized header_label",
      { tool_call_id: "i6", tool_name: "read_file", input_chars: 10, header_label: "Tool: Read" },
      "file",
    ],
    ["unlabelled call falls back to tool_name", { tool_call_id: "i7", tool_name: "Grep", input_chars: 10 }, "search"],
    [
      "unrecognised tool falls back to wrench",
      { tool_call_id: "i8", tool_name: "wait", input_chars: 0, header_label: "Tool: Wait" },
      "wrench",
    ],
  ])("%s", (_label, call, expectedIcon) => {
    expect(renderedIconHtml(call)).toBe(expectedIconHtml(expectedIcon));
  });
});

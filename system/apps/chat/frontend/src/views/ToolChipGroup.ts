/**
 * A run of tool calls as a row of inline chips.
 *
 * The run collapses into one wrapping row of small ghost chips that reads as a
 * single line of what the agent did, and only the chip a reader picks opens its
 * detail below the row. One open at a time: the row is a list to scan.
 *
 * Runs merge across assistant events, so the chips carry the id of the event
 * each call came from -- that event is where the call's input is fetched from
 * (see tool-payloads).
 *
 * A row can also hold status chips, for something that happened to the agent
 * rather than a call it made (a compaction of its context). They wear the same
 * chrome and open the same panel, filled with what the page composes for them.
 *
 * On a stretch's line, the call the agent is running right now is its chip,
 * running: the working dot in its icon's place, the harness's caption for it, and
 * how long the turn has run once that is worth saying. It stands in for the status
 * row (see ActivityIndicator) and settles into an ordinary chip when its result
 * lands. A row off the line (a step's opened work) leaves the call to the status
 * row, so only one of the two ever says it.
 */

import m from "mithril";
import { isRefusedResult, type ToolCall, type ToolResultEvent } from "../models/Response";
import { activityDotClass } from "@imbue/workspace-ui/src/components/activityDot";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon, type IconName } from "@imbue/workspace-ui/src/components/icons";
import { labelForToolCall, runningCallElapsed, runningToolCall } from "./ActivityIndicator";
import { isBlockExpanded, setBlockExpanded } from "./expansion-state";
import { TOOL_CALL_PART } from "./ToolCallBlock";
import { resolveToolPayloads } from "./tool-payloads";
import { hasOutputImages, renderToolResultImages } from "./tool-result-images";

/** One call in a run, with the assistant event that issued it. */
export interface ChipCall {
  kind: "tool";
  call: ToolCall;
  /** The issuing assistant message's event_id -- the handle its input is fetched by. */
  eventId: string;
}

/** One part of a status chip's panel: content the page renders (only once the panel
 *  opens), or text set like a tool's output (the same pane, clamped the same way when
 *  it is long). */
export type StatusChipSection =
  { kind: "content"; render: () => m.Vnode } | { kind: "output"; marker: string; text: string };

/** A chip for something that happened to the agent. Everything its panel shows is
 *  composed by the page, so nothing is fetched when it opens. */
export interface StatusChip {
  kind: "status";
  /** Unique across the transcript: the chip's open/closed state and its key in the
   *  row derive from it. */
  id: string;
  label: string;
  icon: IconName;
  /** Bare markers on the chip and on its panel, for the tests and the e2e suite. */
  chipClass: string;
  detailClass: string;
  sections: StatusChipSection[];
}

export type ChipEntry = ChipCall | StatusChip;

function entryId(entry: ChipEntry): string {
  return entry.kind === "tool" ? entry.call.tool_call_id : entry.id;
}

/** The normalized tool noun for a call: its parser's `header_label` without
 *  the `Tool: ` prefix, falling back to `tool_name` for unlabelled events.
 *  Non-Claude harnesses put the real operation in `header_label` (codex's
 *  `tool_name` is `exec`, antigravity's is snake_case), so icons key off this. */
function normalizedToolNoun(call: ToolCall): string {
  const header = (call.header_label ?? "").replace(/^Tool:\s*/, "").trim();
  return header || call.tool_name;
}

/** The glyph for a tool, keyed on its normalized noun (see
 *  {@link normalizedToolNoun}); anything unrecognised gets the wrench so an
 *  unfamiliar tool still reads as a tool. */
function toolIcon(toolName: string): IconName {
  switch (toolName) {
    case "Read":
    case "NotebookRead":
    case "ViewImage":
      return "file";
    case "Bash":
    case "BashOutput":
    case "Shell":
    case "WriteStdin":
      return "terminal";
    case "Edit":
    case "MultiEdit":
    case "Write":
    case "NotebookEdit":
    case "EditNotebook":
    case "StrReplace":
      return "edit";
    case "Delete":
      return "trash";
    case "Skill":
      return "sparkle";
    case "Grep":
    case "Glob":
    case "Find":
    case "List":
      return "search";
    case "Agent":
    case "Task":
      return "bot";
    case "WebFetch":
    case "WebSearch":
      return "globe";
    default:
      return "wrench";
  }
}

/**
 * What a chip says about its call, in the order the reader is best served. The
 * tool's own name would tell one call from another only while there are few of
 * them, so the harness's two better answers come first:
 *
 * 1. The agent's OWN words: a short description of what the call is for ("Read
 *    the transcript container markup"). Claude's delegation tool requires one;
 *    its shell tool only takes one optionally. Nothing beats it, so it wins
 *    whenever the agent wrote one.
 * 2. Otherwise, what the call did: a past-tense verb and the thing it acted on
 *    ("read ChatPanel.ts", `searched "font-size" in views`). A file is named, not
 *    pathed -- the parser shortens it, and the whole path is in the panel.
 *
 * The fallbacks below that cover an event parsed before the fields existed, and
 * a harness whose parser stamps no action: the live strip's caption ("Reading
 * foo.py") is the same thing in the present tense and reads fine on a chip, and
 * the bare tool name is the last resort.
 */
type ChipText = { kind: "note"; text: string } | { kind: "action"; verb: string; target: string };

export function chipText(call: ToolCall): ChipText {
  if (call.action_note) return { kind: "note", text: call.action_note };
  if (call.action_verb) return { kind: "action", verb: call.action_verb, target: call.action_target ?? "" };
  const caption = (call.caption_label ?? "").trim();
  if (caption) return { kind: "note", text: caption };
  return { kind: "note", text: normalizedToolNoun(call) };
}

/** The tool a call came from, for the chip's tooltip, when the phrase does not already say it: a connected
 *  service's tool (``mcp__<server>__<tool>``, the one naming every harness uses), whose phrase names the tool but
 *  not the service. A built-in tool's phrase restates it ("edited" is Edit), and a tool with no verb of its own
 *  reads as its name, so neither gets a second line. */
function outsideToolName(call: ToolCall): string | null {
  return call.tool_name.startsWith("mcp__") ? call.tool_name : null;
}

/** The whole phrase as one string -- the hover tooltip, where the row's truncation
 *  does not apply and the reader wants all of it. */
function chipTitle(text: ChipText): string {
  return text.kind === "note" ? text.text : `${text.verb} ${text.target}`.trim();
}

/** Where a chip's open/closed state lives. Keyed by the call (or the status
 *  chip's own id), so it survives the row unmounting and remounting
 *  (virtualization) or re-rendering (streaming) -- the same store the step
 *  bodies and blocks use. */
function chipKey(entry: ChipEntry): string {
  return `chip:${entryId(entry)}`;
}

/** The group's own margins separate it from its SIBLINGS inside a message, and
 *  they are deliberately NOT equal. Above it is the line that introduces the
 *  run ("Checking how much disk..."), which the run belongs to: tight, so it
 *  reads as that sentence's work. Below it the agent has moved on to what it
 *  found, which is a new message however the harness packaged it: the full
 *  message gap, so it reads as one.
 *
 *  At the edges of a message they would instead add to the message's own
 *  margin, making that seam wider than every other seam in the transcript -- so
 *  there they collapse and the message rhythm alone does the spacing, the same
 *  shape as the `p:last-child` rules the markdown blocks carry. */
const GROUP_CLASS = "tool-chip-group mt-1.5 mb-5 first:mt-0 last:mb-0";

/** `-ml-1` cancels the first chip's own left padding, so the row's ink starts
 *  where the prose above it does: a ghost button needs that padding for its
 *  hover fill to have a shape, but the padding is chrome. It tracks the chip's
 *  `px-1`, as does the panel's own margin below. */
const ROW_CLASS = "tool-chip-row -ml-1 flex flex-wrap items-center gap-1";

/** A ghost button: no fill at rest, a wash on hover, a stronger fill and full-
 *  strength text once it is the open one.
 *
 *  `max-w-[15rem]`: a chip carries a phrase, and one long one must not take a
 *  whole line of the row to itself. Past that width the target truncates and the
 *  hover tooltip carries the rest. */
const CHIP_BASE =
  "tool-chip inline-flex max-w-[15rem] cursor-pointer appearance-none items-center gap-1 rounded-sm border-0 " +
  "px-1 py-0.5 type-caption transition-colors duration-base ease-out focus-ring-gap " +
  "hover:bg-neutral-hover active:bg-neutral-pressed";

/**
 * The two halves of a chip's phrase read as ONE sentence: same face, same size,
 * same colour, separated by an ordinary word space. A chip is a thing to read,
 * so it is set like reading rather than like the console output it describes.
 *
 * They stay separate elements because they are separate facts, which the tests
 * and the e2e suite locate individually. Both are bare markers: the wrapping
 * label owns the layout, so the space between them is a real text node rather
 * than the row's flex gap, which at this size reads as a double space.
 */
const CHIP_LABEL_CLASS = "tool-chip-label min-w-0 truncate";

/** The detail panel: a bordered box with no fill of its own, so it reads as an
 *  annotation on the row rather than as another block in the transcript.
 *
 *  It is a flex item of the chip row. `basis-full` is what forces the wrap
 *  break, since an item that wants the whole width cannot share a line. `ml-1`
 *  and the matching narrower basis put it back in line with the prose, undoing
 *  the row's own `-ml-1` for this one child. */
const DETAIL_CLASS = "tool-chip-detail mt-1 mb-0.5 ml-1 basis-[calc(100%-0.25rem)] rounded-sm border px-3 py-1.5";

/** The panel's header: which call this is, and the way out of it.
 *
 *  What it is for is room. A chip caps its phrase at 20rem and truncates, so the
 *  full text of what a call did had nowhere to be said; here it has the panel's
 *  whole width, and wraps rather than truncating when even that is not enough.
 *  `items-start` keeps the glyph and the close control on the first line when it
 *  does.
 *
 *  The negative margins undo the panel's own padding, so the header spans its full
 *  width and meets its rounded top corners. */
const DETAIL_HEADER_CLASS =
  "tool-chip-detail-header -mx-3 -mt-1.5 mb-1.5 flex items-start gap-1.5 " +
  "rounded-t-sm border-b px-3 py-1.5 type-caption";

/** The code itself adds only how it wraps; the pane around it sets the face. */
const PANE_CODE_CLASS = "break-all whitespace-pre-wrap";

/** The pane itself carries the face and size, so everything in it -- the verb,
 *  the command, and the space BETWEEN them -- is set alike. The space is an
 *  ordinary text node, and a text node takes the face of whatever contains it,
 *  so on the pane's default face it would be a sans space beside monospace. */
const PANE_CLASS = "py-0.5 type-caption type-literal";

function renderPane(marker: string, text: string, extra = "", verb?: string): m.Vnode {
  return m("div", { class: `${marker} ${PANE_CLASS} ${extra}`.trim() }, [
    // Beside the command rather than above it, so a one-line input stays one
    // line, and in the command's own face so the two read as one line rather
    // than as a label stuck to a value.
    verb ? m("span", { class: "tool-call-verb text-content-subtle" }, verb) : null,
    verb ? " " : null,
    m(
      "pre",
      { class: `m-0 overflow-x-auto border-0 bg-transparent p-0${verb ? " inline align-top" : ""}` },
      m("code", { class: PANE_CODE_CLASS }, text),
    ),
  ]);
}

/** Whether `value` is the field the chip's note was made from. The note is not
 *  the raw field: the backend runs it through a whitespace-collapse and an
 *  80-char clip (see `stated_note`/`shorten`), so a raw description with a
 *  newline, a doubled space, or more than 80 characters no longer equals its
 *  note. Matching the same normalization -- and, for a clipped note (one that
 *  ends in the ellipsis), its leading run -- drops the field the note came from
 *  rather than leaving it to print a second time under the chip. */
function noteEchoesValue(value: string, note: string): boolean {
  const collapsed = value.replace(/\s+/g, " ").trim();
  if (collapsed === note) return true;
  return note.endsWith("…") && collapsed.startsWith(note.slice(0, -1));
}

/**
 * A tool's input as something a person reads, rather than the raw JSON object it
 * arrives as.
 *
 * The object's braces and quoting are the wire's, not the reader's. A lone
 * remaining field renders as its bare value -- which for a shell call is exactly
 * the command -- and several render as `key: value` lines, with a multi-line
 * value dropped below its key rather than run onto it.
 *
 * `omit` drops what the panel has already said. The chip is the agent's own note,
 * and that note IS one of these fields (a shell call's `description`), so leaving
 * it in would print it twice. Matched by (normalized) value, so it only ever
 * drops the field the note actually came from.
 *
 * An input that is not a JSON object at all -- codex's code-mode program, a bare
 * string -- is shown verbatim; there is nothing to unpack.
 */
export function formatToolInput(raw: string, omit?: string): string {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return raw;
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return raw;

  const entries = Object.entries(parsed as Record<string, unknown>)
    .filter(([, value]) => value !== null && value !== undefined && value !== "")
    .filter(
      ([, value]) => !(omit !== undefined && omit !== "" && typeof value === "string" && noteEchoesValue(value, omit)),
    )
    .map(([key, value]) => [key, typeof value === "string" ? value : JSON.stringify(value)] as const);

  if (entries.length === 0) return "";
  if (entries.length === 1) return entries[0][1];
  return entries.map(([key, value]) => (value.includes("\n") ? `${key}:\n${value}` : `${key}: ${value}`)).join("\n");
}

/** A pane still fetching, or one whose payload the backend no longer holds. */
function renderPaneNote(marker: string, state: "loading" | "unavailable", extra = ""): m.Vnode {
  return m(
    "div",
    {
      class: `${marker} tool-call-payload-note py-0.5 type-caption italic text-content-subtle ${extra}`.trim(),
    },
    state === "loading" ? "Loading…" : "No longer available",
  );
}

/** How much of a long output the panel shows before asking. Enough that most calls
 *  are unaffected and a long one still opens with its shape visible, short enough
 *  that a thousand-line log does not bury the rest of the transcript when a chip is
 *  opened by mistake.
 *
 *  Both limits are needed. Lines alone miss the payload with no newlines in it at
 *  all -- minified JSON, base64, a captured request body -- which the pane wraps
 *  (`break-all whitespace-pre-wrap`) into hundreds of visual lines from one logical
 *  one. Characters alone would clamp mid-line on ordinary console output. */
const OUTPUT_CLAMP_LINES = 20;
const OUTPUT_CLAMP_CHARS = 2000;

/** Where the "showing all of it" state lives. Its own key rather than the chip's,
 *  so unfolding a log does not also count as opening the chip -- and cleared with
 *  the chip (see {@link closeChip}), so reopening one starts clamped again. */
function outputKey(entry: ChipEntry): string {
  return `chip-output:${entryId(entry)}`;
}

/** Close a chip. The unfolded-output state is a second key, and the expansion store
 *  is never swept, so without clearing it here "showing all" would outlive the panel
 *  it belongs to and a reopened chip would dump its whole log again. */
export function closeChip(entry: ChipEntry): void {
  setBlockExpanded(chipKey(entry), false);
  setBlockExpanded(outputKey(entry), false);
}

/** The lines of an output, without the empty one a trailing newline leaves behind --
 *  otherwise a 20-line log that ends in a newline reports itself as 21. */
function outputLines(text: string): string[] {
  const lines = text.split("\n");
  if (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

/** What to show of an output and what to call the rest, or null when the whole of
 *  it is short enough to show. */
function clampedOutput(text: string): { shown: string; label: string } | null {
  const lines = outputLines(text);
  const byLines = lines.length > OUTPUT_CLAMP_LINES;
  let shown = byLines ? lines.slice(0, OUTPUT_CLAMP_LINES).join("\n") : text;
  const byChars = shown.length > OUTPUT_CLAMP_CHARS;
  if (byChars) shown = shown.slice(0, OUTPUT_CLAMP_CHARS);
  if (!byLines && !byChars) return null;
  // Counting lines is the useful measure when there are lines to count; for one
  // long line it would read "View all 1 lines" and promise nothing.
  return { shown, label: byLines ? `View all ${lines.length} lines` : "Show the whole output" };
}

/** The output pane, clamped when it is long enough to be worth asking about. */
function renderOutput(entry: ChipEntry, marker: string, text: string): m.Vnode {
  const clamped = clampedOutput(text);
  if (clamped === null) return renderPane(marker, text);
  const showingAll = isBlockExpanded(outputKey(entry));
  return m("div", [
    renderPane(marker, showingAll ? text : clamped.shown),
    m(
      Button,
      {
        variant: "quiet",
        extra: "tool-call-output-toggle mt-1",
        onclick: () => setBlockExpanded(outputKey(entry), !showingAll),
      },
      showingAll ? "Show less" : clamped.label,
    ),
  ]);
}

function entryIcon(entry: ChipEntry): IconName {
  return entry.kind === "tool" ? toolIcon(normalizedToolNoun(entry.call)) : entry.icon;
}

/** The panel's own title bar: which call this is, and the way out of it. */
function renderDetailHeader(entry: ChipEntry): m.Vnode {
  return m("div", { class: DETAIL_HEADER_CLASS }, [
    m.trust(
      // `mt-0.5` centres the 14px glyph on the first line of the caption's 17px line box, which
      // matters only once the title wraps and `items-start` stops doing it.
      icon(entryIcon(entry), {
        size: 16,
        strokeWidth: 1.75,
        className: "tool-chip-icon mt-0.5 shrink-0",
      }),
    ),
    // The whole phrase, wrapping if it must -- the chip above truncated it, and this
    // is the one place with the width to say it in full.
    m(
      "span",
      {
        class: "tool-chip-detail-title min-w-0 text-content-subtle",
        ...hoverTooltipAttrs(entry.kind === "tool" ? outsideToolName(entry.call) : null, "above"),
      },
      entry.kind === "tool" ? chipTitle(chipText(entry.call)) : entry.label,
    ),
    m(
      Button,
      {
        variant: "ghost",
        icon: true,
        xs: true,
        // `-mr-1.5` sets it nearer the panel's edge than its own box would: the gap that reads as right is the one
        // to the glyph.
        extra: "tool-chip-detail-close -mr-1.5 ml-auto",
        "aria-label": "Close",
        ...hoverTooltipAttrs("Close", "above"),
        onclick: () => closeChip(entry),
      },
      m.trust(icon("close", { size: 16, strokeWidth: 1.75 })),
    ),
  ]);
}

function toolDetailSections(chip: ChipCall, toolResult: ToolResultEvent | null, chatId: string): m.Vnode[] {
  const { inputText, inputState, outputText, outputState, requestPayloads } = resolveToolPayloads(
    chip.call,
    toolResult,
    chatId,
    chip.eventId,
  );
  // Re-requested on every open render: a no-op when cached or in flight, and it
  // heals an entry dropped by a transient fetch failure.
  requestPayloads();

  const isError = toolResult?.is_error === true;
  const sections: m.Vnode[] = [];

  // A failed call leads with what went wrong. The snippet rides the event, so
  // it is readable the instant the panel opens, while the full output -- which
  // is what actually has to be fetched -- is still on its way.
  if (isError && toolResult?.error_snippet) {
    sections.push(renderPane("tool-call-error-snippet", toolResult.error_snippet));
  }
  if (inputState === "loaded") {
    const input = formatToolInput(inputText, chip.call.action_note);
    // The verb leads the input only when the chip is showing the agent's note
    // instead: there it is the missing half, turning the pane into "ran <the
    // command>". When the chip already reads "edited <file>", the verb here
    // would say it twice, and a call that was refused did not do what it says.
    const verb = chip.call.action_note && !isRefusedResult(toolResult) ? chip.call.action_verb : undefined;
    if (input) sections.push(renderPane("tool-call-input", input, "", verb));
  } else {
    sections.push(renderPaneNote("tool-call-input", inputState));
  }
  if (outputState === "loaded") {
    if (outputText) sections.push(renderOutput(chip, "tool-call-output", outputText));
  } else {
    sections.push(renderPaneNote("tool-call-output", outputState));
  }
  // Generated images show on the transcript on their own (see tool-result-images), so only the others are here.
  if (toolResult !== null && hasOutputImages(toolResult)) {
    sections.push(
      m("div", { class: "tool-call-images py-1" }, renderToolResultImages(chatId, toolResult, "Image from this call")),
    );
  }

  // A call with nothing recorded either way still says so: an empty box would
  // read as the panel having failed to open.
  if (sections.length === 0) {
    sections.push(
      m(
        "div",
        { class: "tool-call-payload-note py-0.5 type-caption italic text-content-subtle" },
        "Nothing was recorded for this call.",
      ),
    );
  }
  return sections;
}

function statusDetailSections(chip: StatusChip): m.Vnode[] {
  return chip.sections.map((section) =>
    section.kind === "content" ? section.render() : renderOutput(chip, section.marker, section.text),
  );
}

function renderDetail(entry: ChipEntry, toolResults: Map<string, ToolResultEvent>, chatId: string): m.Vnode {
  const sections =
    entry.kind === "tool"
      ? toolDetailSections(entry, toolResults.get(entry.call.tool_call_id) ?? null, chatId)
      : statusDetailSections(entry);
  // A hairline between whatever sections there turned out to be, rather than a
  // rule pinned to one pair: which of the three exist depends on the call.
  return m(
    "div",
    // Keyed because its siblings in the row are: mithril rejects a fragment
    // that mixes keyed and unkeyed children.
    {
      class: entry.kind === "tool" ? DETAIL_CLASS : `${DETAIL_CLASS} ${entry.detailClass}`,
      key: `detail-${entryId(entry)}`,
      // A status chip (a compaction) is not a tool the agent called.
      ...(entry.kind === "tool" ? TOOL_CALL_PART : {}),
    },
    [
      renderDetailHeader(entry),
      // Dashed: the rule between the panes separates two parts of one call, which is
      // a lighter claim than the solid one under the header (that divides the panel's
      // chrome from its contents).
      ...sections.map((section, i) =>
        i === 0 ? section : m("div", { class: "mt-1.5 border-t border-dashed pt-1.5" }, section),
      ),
    ],
  );
}

function renderChipLabel(text: ChipText): m.Vnode {
  return text.kind === "note"
    ? m("span", { class: CHIP_LABEL_CLASS }, text.text)
    : m("span", { class: CHIP_LABEL_CLASS }, [
        m("span", { class: "tool-chip-verb" }, text.verb),
        text.target ? " " : null,
        text.target ? m("span", { class: "tool-chip-target" }, text.target) : null,
      ]);
}

/** A running chip's face: the working dot in its icon's box (which the stretch's line runs through, as it does a
 *  chip's icon), the call's caption, and the turn's clock once it has run long enough to show one. */
function renderRunningChipFace(call: ToolCall, chatId: string): m.Children[] {
  const elapsed = runningCallElapsed(chatId);
  return [
    m(
      "span",
      { class: "tool-chip-running-mark flex size-icon shrink-0 items-center justify-center", "data-rail-icon": "" },
      m("span", { class: activityDotClass("h-1.5 w-1.5", "accent") }),
    ),
    m("span", { class: CHIP_LABEL_CLASS, "aria-live": "polite" }, labelForToolCall(call)),
    elapsed === null
      ? null
      : m("span", { class: "tool-chip-elapsed shrink-0 tabular-nums text-content-subtlest" }, `\u00b7 ${elapsed}`),
  ];
}

interface ToolChipGroupAttrs {
  chips: ChipEntry[];
  toolResults: Map<string, ToolResultEvent>;
  chatId: string;
  /** The row stands on a stretch's line, where the running call's chip shows it running. */
  isOnLine?: boolean;
}

export const ToolChipGroup: m.Component<ToolChipGroupAttrs> = {
  view(vnode) {
    const { chips, toolResults, chatId } = vnode.attrs;
    const open = chips.find((chip) => isBlockExpanded(chipKey(chip))) ?? null;
    const running = vnode.attrs.isOnLine === true ? runningToolCall(chatId) : null;

    // The panel goes INSIDE the row, immediately after the chip that opened it,
    // because a long run wraps and a panel hung below the whole row would sit
    // lines away from its own chip. As a full-width flex item it cannot share a
    // line, which breaks the wrap exactly where it sits: the chip that opened it
    // ends its line, the panel spans the width underneath, and the rest of the
    // run resumes below.
    return m("div", { class: GROUP_CLASS }, [
      m(
        "div",
        { class: ROW_CLASS },
        chips.flatMap((chip) => {
          const id = entryId(chip);
          const isOpen = open !== null && entryId(open) === id;
          // A failed call is NOT marked here: the agent says what it means, in
          // prose, a line or two below, which is the form a reader can act on.
          // Colour is left to say the one thing nothing else does -- which chip
          // is open.
          const isRunning =
            chip.kind === "tool" && running !== null && chip.call.tool_call_id === running.tool_call_id;
          const tone = isOpen ? "text-content" : isRunning ? "text-content-subtle" : "text-content-subtlest";
          const fill = isOpen ? "tool-chip--selected bg-neutral-pressed" : "bg-transparent";
          const button = m(
            "button",
            {
              type: "button",
              class:
                chip.kind === "tool"
                  ? `${CHIP_BASE}${isRunning ? " tool-chip--running" : ""} ${tone} ${fill}`
                  : `${CHIP_BASE} ${chip.chipClass} ${tone} ${fill}`,
              "aria-pressed": isOpen ? "true" : "false",
              // The untruncated phrase, plus an outside tool's own name, which the chip does not say.
              ...(chip.kind === "tool"
                ? hoverTooltipAttrs(chipTitle(chipText(chip.call)), "above", { detail: outsideToolName(chip.call) })
                : hoverTooltipAttrs(chip.label, "above")),
              key: id,
              onclick: () => {
                // One open at a time: opening a chip closes whichever was open.
                if (open !== null) closeChip(open);
                if (!isOpen) setBlockExpanded(chipKey(chip), true);
              },
            },
            isRunning && chip.kind === "tool"
              ? renderRunningChipFace(chip.call, chatId)
              : [
                  m.trust(
                    icon(entryIcon(chip), {
                      size: 16,
                      strokeWidth: 1.75,
                      className: "tool-chip-icon shrink-0",
                    }),
                  ),
                  chip.kind === "tool"
                    ? renderChipLabel(chipText(chip.call))
                    : m("span", { class: CHIP_LABEL_CLASS }, chip.label),
                ],
          );
          if (!isOpen) return [button];
          return [button, renderDetail(chip, toolResults, chatId)];
        }),
      ),
    ]);
  },
};

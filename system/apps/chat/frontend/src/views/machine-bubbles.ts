/**
 * Machine bubbles (the multiplayer spec, section 5.4): a stretch of the agent's output drawn as the agent speaking,
 * laid out the way another person's turn is -- the name above, the face beside the first piece -- so a turn reads
 * beside the people's bubbles rather than as a block of text.
 *
 * A stretch runs until a person speaks or another agent takes over. Its prose is a grey bubble per message; what it
 * did between them -- tool calls, steps, notices, the working dot -- sits on the chat on the bubbles' text edge, and
 * its cards line up with the bubbles. One line threads the stretch's pieces (see agent-rail).
 */

import m from "mithril";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { MarkdownContent } from "../markdown";
import { splitStudioWidgets } from "../studio-widgets";
import { getWorkspaceAgent } from "../models/Participants";
import { AgentRail, railNodeAttrs } from "./agent-rail";
import { FACE_COLUMN_CLASS, TURN_FACE_SIZE_PX, participantPicture } from "./participant-picture";
import { StudioPicker } from "./StudioPickers";

/** The bubbles' text edge, for a line of the agent's that stands outside a stretch (the status row under a person's
 *  turn, a notice not yet on the transcript): the face column plus a bubble's left padding. */
export const AGENT_TEXT_EDGE_CLASS = "ml-(--width-agent-text-edge)";

/** The bubbles' text edge, for a piece inside a stretch's column. */
export const STRETCH_TEXT_EDGE_CLASS = "pl-4";

/** The pieces of a stretch, or of one part of it, 12px apart. */
export const STRETCH_PIECES_CLASS = "flex flex-col gap-3";

/** A prose bubble, as wide as its text and capped a little past a person's: 80% of the column plus its own padding. */
const AGENT_BUBBLE_CLASS =
  "machine-bubble w-fit min-w-0 max-w-[calc(80%+2rem)] rounded-xl bg-surface-sunken px-4 py-2.5 " +
  "type-body text-content wrap-break-word";

/** Where the agent's prose sits: a bubble of its own in a stretch, or plain text inside a piece that holds it (a
 *  step's unfurled work, a handoff's summary turn). */
export type ProseLayout = "bubble" | "plain";

export interface AgentProseAttrs {
  readonly text: string;
  readonly timestamp: string;
  readonly expansionKeyPrefix: string;
  readonly layout: ProseLayout;
  /** The stretch's first piece: its corner squares toward the face beside it. */
  readonly isStretchHead: boolean;
  readonly chatId: string;
  /** Whether a picker the text carries takes clicks (``views/StudioPickers.ts``). */
  readonly isPickerLive: boolean;
  /** The quiet line under the prose, shown on hover or focus ("Opus 5.5 · 2.1k in · 640 out · 38k cached"); null
   *  or absent for none. */
  readonly usageLine?: string | null;
}

/** Inside the prose under its text, its row always reserved so showing it moves nothing, and only ever as wide as
 *  the prose (it is cut short with its full text in a tooltip, rather than widening a short reply). Shown while the
 *  reply is hovered or holds focus, and always on a touchscreen, which has no hover: there it wraps onto more lines
 *  instead, since no tooltip would show the rest. */
const USAGE_LINE_CLASS =
  "agent-reply-usage mt-1 w-0 min-w-full max-w-full truncate type-micro tabular-nums text-content-subtlest " +
  "opacity-0 transition-opacity duration-base group-hover/reply:opacity-100 group-focus-within/reply:opacity-100 " +
  "pointer-coarse:opacity-100 pointer-coarse:whitespace-normal";

function usageLine(attrs: AgentProseAttrs): m.Vnode | null {
  const line = attrs.usageLine ?? null;
  if (line === null) return null;
  return m("div", { class: USAGE_LINE_CLASS, ...hoverTooltipAttrs(line, "below", { wrap: "nowrap" }) }, line);
}

/** The prose as it is drawn: its markdown, with a picker wherever the text carries a picker's tag on a line of its
 *  own. Text with no picker is one markdown block. */
function proseContent(attrs: AgentProseAttrs, text: string): m.Children {
  const segments = splitStudioWidgets(text);
  if (segments.length === 1 && segments[0].kind === "markdown") {
    return m(MarkdownContent, {
      content: text,
      requestedAt: attrs.timestamp,
      expansionKeyPrefix: attrs.expansionKeyPrefix,
    });
  }
  return m(
    "div",
    { class: "flex flex-col gap-3" },
    segments.map((segment, index) =>
      segment.kind === "markdown"
        ? m(MarkdownContent, {
            key: index,
            content: segment.text,
            requestedAt: attrs.timestamp,
            expansionKeyPrefix: `${attrs.expansionKeyPrefix}:${index}`,
          })
        : m(StudioPicker, { key: index, kind: segment.widget, chatId: attrs.chatId, isLive: attrs.isPickerLive }),
    ),
  );
}

/** The agent's prose. Null for whitespace-only text (a lone newline before a tool call), which draws nothing. */
export function renderAgentProse(attrs: AgentProseAttrs): m.Vnode | null {
  const trimmed = attrs.text.trim();
  if (!trimmed) return null;
  const content = proseContent(attrs, trimmed);
  const footer = usageLine(attrs);
  const hoverHost = footer === null ? "" : " group/reply";
  if (attrs.layout === "plain") {
    return m("div", { class: `agent-prose${hoverHost}`, "data-agent-prose": "" }, [content, footer]);
  }
  return m(
    "div",
    {
      class: `agent-prose ${AGENT_BUBBLE_CLASS}${attrs.isStretchHead ? " rounded-tl-[4px]" : ""}${hoverHost}`,
      "data-agent-prose": "",
      "data-machine-bubble": "",
      ...railNodeAttrs("box"),
    },
    [content, footer],
  );
}

/** A stretch drawn while something introduces it (the first-run welcome, ``views/first-run-welcome.ts``): its
 *  parts as they come in, its name, picture and line held back until they do, and what stands over it meanwhile.
 *  Everything keeps its place throughout, so the transcript's layout never moves under it. */
export interface StretchStaging {
  /** What `class` the part that shows the message `eventId` adds: hidden, coming in, or "" to draw it as usual. */
  readonly partClass: (eventId: string | null) => string;
  readonly isNameShown: boolean;
  /** The picture beside the stretch, and the line through it. */
  readonly isFaceShown: boolean;
  /** Drawn over the stretch, in the box its picture sits in. */
  readonly overlay: m.Children;
}

/** How the name, and the picture and line, fade in once a staging shows them. */
const STAGED_NAME_CLASS = "transition-opacity duration-slow";
const STAGED_FACE_CLASS = "transition-opacity duration-slow ease-out";

/** The transition rides on the shown state alone: a browser reads it off the style being entered, so a part fades in
 *  when it is shown and is gone at once when it is held back. */
function stagedClass(isShown: boolean, transition: string): string {
  return isShown ? transition : "opacity-0";
}

/** A stretch of the agent's output: the agent's name over it, its face beside the first piece, and `parts` down
 *  the column on the line. Every part is keyed, as the line is. */
export function renderAgentTurn(parts: m.Children[], staging: StretchStaging | null = null): m.Children {
  const agent = getWorkspaceAgent();
  const name = agent?.display_name ?? "Agent";
  return [
    m(
      "div",
      {
        class:
          `machine-bubbles-header mb-1 ${FACE_COLUMN_CLASS} ${STRETCH_TEXT_EDGE_CLASS} ` +
          "type-caption text-content-subtlest" +
          (staging === null ? "" : ` ${stagedClass(staging.isNameShown, STAGED_NAME_CLASS)}`),
        "data-machine-header": "",
      },
      name,
    ),
    m("div", { class: "relative" }, [
      participantPicture({
        name,
        pictureUrl: agent?.profile_picture_url ?? null,
        color: agent?.color ?? null,
        size: TURN_FACE_SIZE_PX,
        extra:
          "machine-face absolute top-0 left-0" +
          (staging === null ? "" : ` ${stagedClass(staging.isFaceShown, STAGED_FACE_CLASS)}`),
      }),
      m(
        "div",
        { class: `agent-stretch relative ${FACE_COLUMN_CLASS} ${STRETCH_PIECES_CLASS}`, "data-agent-stretch": "" },
        [
          m(AgentRail, {
            key: "agent-rail",
            extra: staging === null ? "" : stagedClass(staging.isFaceShown, STAGED_FACE_CLASS),
          }),
          ...parts,
        ],
      ),
      staging?.overlay ?? null,
    ]),
  ];
}

/**
 * The workspace's segmented control: a few choices side by side in one outlined well, exactly one of them chosen and
 * filled. A segment shows a glyph (named by its label, which the tooltip and a screen reader read) or its label.
 *
 * It is a radio group: the chosen segment is the one tab stop, and the arrow keys move the choice along it. With
 * nothing chosen (a value the segments do not offer) the first segment that can be chosen is the tab stop.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal.
 */

import m from "mithril";

import { hoverTooltipAttrs } from "./hoverTooltip";
import { icon, type IconName } from "./icons";

export interface Segment<V extends string> {
  value: V;
  label: string;
  /** Show this glyph in place of the label, which becomes the segment's tooltip and accessible name. */
  icon?: IconName;
  /** A choice that cannot be made now: dimmed, skipped by the arrow keys. */
  disabled?: boolean;
  /** More attributes for the segment's button (a `data-*` hook for tests). */
  attrs?: m.Attributes;
}

export interface SegmentedControlAttrs<V extends string> {
  /** What the group chooses, for a screen reader. */
  label: string;
  segments: readonly Segment<V>[];
  value: V;
  onSelect: (value: V) => void;
  /** As wide as its container, the segments sharing the width equally. */
  stretch?: boolean;
  /** `lg` is 36px segments, for a touch layout only. Default `md`, 24px. */
  size?: "md" | "lg";
  /** Classes for the well (where it sits in its row: `ml-auto`). */
  extra?: string;
  /** Classes for every segment (a fixed width: `w-10`). */
  segmentExtra?: string;
}

const WELL_CLASS = "segmented flex shrink-0 items-center gap-0.5 rounded-lg border border-border p-0.5";
// Segments 24 tall, sides 8, radius md (nesting in the track's lg), control text; the chosen one on the neutral subtle surface. 30 overall:
// 24 + 2 of padding + 1 of edge, each side.
const SEGMENT_CLASS =
  "flex min-w-0 items-center justify-center rounded-md transition-colors duration-base ease-out " +
  "focus-ring-inside disabled:cursor-not-allowed disabled:opacity-disabled";
const GLYPH_SEGMENT_CLASS = "w-7";
const LABEL_SEGMENT_CLASS = "px-2 type-control";
const CHOSEN_CLASS = "bg-surface-neutral text-content-on-neutral";
const IDLE_CLASS =
  "text-content-subtle not-disabled:hover:bg-neutral-hover not-disabled:hover:text-content not-disabled:active:bg-neutral-pressed";

export function SegmentedControl<V extends string>(): m.Component<SegmentedControlAttrs<V>> {
  return {
    view({ attrs: { label, segments, value, onSelect, stretch, size, extra, segmentExtra } }) {
      const wellParts = [WELL_CLASS];
      if (stretch === true) wellParts.push("w-full");
      if (extra !== undefined && extra !== "") wellParts.push(extra);
      const shape = [SEGMENT_CLASS, size === "lg" ? "h-control-md" : "h-6"];
      if (stretch === true) shape.push("flex-1");
      if (segmentExtra !== undefined && segmentExtra !== "") shape.push(segmentExtra);
      const segmentShape = shape.join(" ");
      const onKeydown = (event: KeyboardEvent): void => {
        const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[event.key];
        if (step === undefined) return;
        event.preventDefault();
        const index = segments.findIndex((segment) => segment.value === value);
        // From nothing chosen, forward lands on the first segment and back on the last.
        let nextIndex = index === -1 && step === -1 ? 0 : index;
        let tries = 0;
        do nextIndex = (nextIndex + step + segments.length) % segments.length;
        while (segments[nextIndex].disabled === true && ++tries < segments.length);
        if (nextIndex === index || segments[nextIndex].disabled === true) return;
        const next = segments[nextIndex];
        onSelect(next.value);
        const group = (event.currentTarget as HTMLElement).closest('[role="radiogroup"]');
        // The chosen segment is the tab stop, so focus follows the choice once the redraw has moved it.
        requestAnimationFrame(() =>
          group?.querySelector<HTMLElement>(`[data-segment="${CSS.escape(next.value)}"]`)?.focus(),
        );
      };
      const hasChosen = segments.some((segment) => segment.value === value);
      const firstEnabled = segments.find((segment) => segment.disabled !== true);
      return m(
        "div",
        { role: "radiogroup", "aria-label": label, class: wellParts.join(" ") },
        segments.map((segment) => {
          const isChosen = segment.value === value;
          const isTabStop = hasChosen ? isChosen : segment === firstEnabled;
          return m(
            "button",
            {
              key: segment.value,
              type: "button",
              role: "radio",
              "aria-checked": isChosen ? "true" : "false",
              "data-segment": segment.value,
              tabindex: isTabStop ? 0 : -1,
              disabled: segment.disabled === true,
              class: `${segmentShape} ${
                segment.icon === undefined ? LABEL_SEGMENT_CLASS : stretch === true ? "" : GLYPH_SEGMENT_CLASS
              } ${isChosen ? CHOSEN_CLASS : `cursor-pointer ${IDLE_CLASS}`}`,
              ...(segment.icon === undefined
                ? {}
                : { "aria-label": segment.label, ...hoverTooltipAttrs(segment.label) }),
              ...segment.attrs,
              onclick: () => {
                if (!isChosen) onSelect(segment.value);
              },
              onkeydown: onKeydown,
            },
            segment.icon === undefined ? segment.label : m.trust(icon(segment.icon, { size: 16 })),
          );
        }),
      );
    },
  };
}

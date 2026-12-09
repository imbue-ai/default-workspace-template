/* Meter: how full something is (a disk, a quota, an upload), as a bar filled from the left. The track is the
 * neutral fill; the bar is the primary, or the tone of what the level means. A level that is not known is a dashed
 * outline with nothing in it. Keep every utility name a contiguous literal. */

import m from "mithril";

export type MeterTone = "primary" | "success" | "warning" | "danger";

export interface MeterOptions {
  /** From 0 (empty) to 1 (full), held to that range; null when the level is not known. */
  value: number | null;
  tone?: MeterTone;
  /** 4px tall, or 8px. Default sm. */
  size?: "sm" | "md";
  /** What is being measured, for assistive tech. */
  label: string;
  extra?: string;
  /** What sits over the bar (a threshold's mark). */
  children?: m.Children;
}

const FILL_BY_TONE: Record<MeterTone, string> = {
  primary: "bg-surface-primary-bold",
  success: "bg-surface-success-bold",
  warning: "bg-surface-warning-bold",
  danger: "bg-surface-danger-bold",
};

const TRACK_CLASS = "meter relative block overflow-hidden rounded-full";
const FILL_CLASS = "absolute inset-y-0 left-0 block rounded-full transition-[width] duration-base ease-out";

export function meter(options: MeterOptions): m.Vnode {
  const { value, tone = "primary", size = "sm", label, extra = "", children = null } = options;
  const level = value === null || Number.isNaN(value) ? null : Math.max(0, Math.min(value, 1));
  const parts = [
    TRACK_CLASS,
    size === "md" ? "h-2" : "h-1",
    level === null ? "border border-dashed border-border-strong" : "bg-surface-neutral",
  ];
  if (extra !== "") parts.push(extra);
  return m(
    "span",
    {
      class: parts.join(" "),
      role: "meter",
      "aria-label": label,
      "aria-valuemin": 0,
      "aria-valuemax": 100,
      "aria-valuenow": level === null ? undefined : Math.round(level * 100),
      "aria-valuetext": level === null ? "Unknown" : undefined,
    },
    [
      level === null
        ? null
        : m("span", {
            class: `${FILL_CLASS} ${FILL_BY_TONE[tone]}`,
            style: { width: `${level * 100}%` },
            "data-meter-fill": "",
          }),
      children,
    ],
  );
}

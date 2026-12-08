/**
 * What every view is built from: a section with its heading, a hint, a figure with its unit, a meter, and the inks
 * the graphs and meters are drawn in.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal.
 */

import m from "mithril";

import { SECTION_HEADING_CLASS } from "@imbue/workspace-ui/src/components/page";

/** The inks: colours that encode which resource a graph or a meter is of, so they are steps of the system's colour
 * families rather than roles. CPU is the accent family, memory the primary (the workspace colour's own), and the
 * disk the neutral. A graph's line is the family's step 9 and the area under it step 3, a lighter tint of the same
 * hue in place of a see-through fill. */
export const INKS = {
  cpu: { stroke: "stroke-(--color-accent-9)", fill: "fill-(--color-accent-3)", bar: "bg-(--color-accent-9)" },
  memory: { stroke: "stroke-(--color-primary-9)", fill: "fill-(--color-primary-3)", bar: "bg-(--color-primary-9)" },
  disk: { bar: "bg-(--color-neutral-9)" },
} as const;

/** The memory meter's ink once memory runs short. */
export const MEMORY_SHORT_BAR = "bg-surface-warning-bold";

/** The swatch of each row of the disk breakdown: the disk's ink, lighter down the rows, and the lightest step for
 * the rest of the machine's disk. */
export const DISK_SHADES: Record<string, string> = {
  workspace: "bg-(--color-neutral-10)",
  uploads: "bg-(--color-neutral-9)",
  apps: "bg-(--color-neutral-8)",
  caches: "bg-(--color-neutral-7)",
  home: "bg-(--color-neutral-6)",
  other: "bg-(--color-neutral-4)",
};
export const DISK_SHADE_FALLBACK = "bg-(--color-neutral-4)";

export const TAG_CLASS = "tag ml-1.5 type-caption text-content-subtlest";
export const ROW_CLASS = "flex justify-between gap-3 type-caption text-content-subtle tabular-nums";
export const HINT_CLASS = "type-caption text-content-subtlest";

export function section(attrs: m.Attributes, children: m.Children): m.Vnode {
  return m("section", { class: "border-t border-border py-4 first:border-t-0", ...attrs }, children);
}

/** A section's heading, with an optional quieter tag after it ("last 24 hours"). */
export function sectionHeading(text: string, tag: string | null = null): m.Vnode {
  return m("h2", { class: `mb-3 ${SECTION_HEADING_CLASS}` }, [
    text,
    tag === null ? null : m("span", { class: TAG_CLASS }, tag),
  ]);
}

export function hint(text: string, attrs: m.Attributes = {}): m.Vnode {
  return m("p", { class: `-mt-1 mb-2 ${HINT_CLASS}`, ...attrs }, text);
}

/** The view's figure: the number, then what it is of. */
export function bigFigure(value: string, unit: m.Children): m.Vnode {
  return m("div", { class: "big-figure type-heading tabular-nums text-content" }, [
    m("span", { "data-figure": "" }, value),
    " ",
    m("small", { class: "type-body text-content-subtle" }, unit),
  ]);
}

/** A meter filled to ``percent`` in ``ink``; ``children`` sit over it (the memory guard's mark). */
export function meter(percent: number, ink: string, extra: string, children: m.Children = null): m.Vnode {
  return m("div", { class: `meter flex rounded-sm bg-surface-neutral ${extra}` }, [
    m("span", {
      class: `block h-full rounded-sm transition-[width] duration-base ease-out ${ink}`,
      style: { width: `${percent}%` },
      "data-meter-fill": "",
    }),
    children,
  ]);
}

/** A status dot: live (success), warn, bad (danger), or none. */
export function dot(tone: "none" | "live" | "warn" | "bad", extra = ""): m.Vnode {
  const color = {
    none: "bg-content-subtlest",
    live: "bg-surface-success-bold",
    warn: "bg-surface-warning-bold",
    bad: "bg-surface-danger-bold",
  }[tone];
  return m("span", {
    class: `inline-block size-2 shrink-0 rounded-full ${color} ${extra}`,
    "aria-hidden": "true",
  });
}

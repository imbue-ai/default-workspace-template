/**
 * The tray's resource gauge. A raised disk or memory warning is a pill that says what is wrong in words ("Disk
 * space is low"); a raised CPU warning is the CPU bar, drawn in the warning colour. With the bars always shown,
 * there are three small bars for the workspace's CPU, memory and disk.
 * Resting the pointer on either opens the resource card; a click opens the System Monitor on that resource's view;
 * a right-click opens the gauge's menu.
 *
 * Nothing here says a state in colour alone: a warning has its words and a mark, and a bar that is not being
 * updated is drawn dashed and empty.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal.
 */

import m from "mithril";
import {
  RESOURCE_SHORT_LABELS,
  describeBar,
  isGaugeShown,
  levelOf,
  pillAlertsOf,
  shownBarsOf,
  shownPercentOf,
  type GaugeLevel,
  type GaugeResource,
  type ResourceAlert,
  type ResourceGaugeView,
} from "../../model/resourceGauge";

export interface ResourceGaugeAttrs {
  readonly view: ResourceGaugeView | null;
  /** The shell has stopped sending the gauge: its figures are not drawn. */
  readonly isStale: boolean;
  readonly onOpen: (resource: GaugeResource) => void;
  readonly onContextMenu: (x: number, y: number) => void;
  /** Spread onto the gauge: resting on it opens the resource card (the caller's menu). */
  readonly cardTrigger: m.Attributes;
}

const BAR_FILL_CLASS: Readonly<Record<GaugeLevel, string>> = {
  normal: "bg-primary-surface",
  warning: "bg-warning-surface",
  critical: "bg-danger-surface",
  unknown: "bg-transparent",
};

const BAR_LABEL_CLASS: Readonly<Record<GaugeLevel, string>> = {
  normal: "text-content-secondary",
  warning: "font-bold text-content",
  critical: "font-bold text-danger-surface",
  unknown: "text-content-faint",
};

function bar(
  view: ResourceGaugeView,
  resource: GaugeResource,
  isStale: boolean,
  onOpen: (resource: GaugeResource) => void,
): m.Vnode {
  const level = levelOf(view, resource, isStale);
  const shown = level === "unknown" ? null : shownPercentOf(view.readings, resource);
  const width = shown === null ? 0 : Math.min(Math.max(shown, 0), 100);
  const isAlerting = level === "warning" || level === "critical";
  return m(
    "button",
    {
      key: resource,
      type: "button",
      "data-resource-gauge-bar": resource,
      "data-level": level,
      class:
        "flex w-9 shrink-0 cursor-pointer flex-col items-stretch gap-1 rounded-sm border-0 bg-transparent px-1 py-1 " +
        "hover:bg-neutral-hover active:bg-neutral-pressed focus-ring-gap in-data-touch:min-h-touch in-data-touch:justify-center",
      "aria-label": describeBar(view, resource, isStale),
      onclick: () => onOpen(resource),
    },
    [
      m(
        "span",
        { class: `text-center type-micro ${BAR_LABEL_CLASS[level]}` },
        isAlerting ? `${RESOURCE_SHORT_LABELS[resource]} !` : RESOURCE_SHORT_LABELS[resource],
      ),
      m(
        "span",
        {
          class:
            level === "unknown"
              ? "relative block h-1 overflow-hidden rounded-full border border-dashed border-strong"
              : "relative block h-1 overflow-hidden rounded-full bg-neutral-pressed",
        },
        [
          m("span", {
            "data-resource-gauge-fill": "",
            class: `absolute inset-y-0 left-0 block rounded-full ${BAR_FILL_CLASS[level]}`,
            style: { width: `${width}%` },
          }),
        ],
      ),
    ],
  );
}

function pill(alert: ResourceAlert, extraCount: number, onOpen: (resource: GaugeResource) => void): m.Vnode {
  const isCritical = alert.severity === "critical";
  return m(
    "button",
    {
      type: "button",
      "data-resource-gauge-alert": alert.resource,
      "data-severity": alert.severity,
      class:
        // On its tone's subtle pair, like a badge, with no edge of its own.
        "flex h-control-sm shrink-0 cursor-pointer items-center gap-1.5 rounded-full border-0 px-2.5 in-data-touch:h-touch " +
        "type-label focus-ring-gap active:translate-y-px " +
        (isCritical
          ? "bg-danger-subtle-surface text-danger-subtle-content"
          : "bg-warning-subtle-surface text-warning-subtle-content"),

      "aria-label": `${alert.headline}: ${alert.detail}`,
      onclick: () => onOpen(alert.resource),
    },
    [
      m("span", { "aria-hidden": "true", class: "font-bold" }, "!"),
      m("span", { class: "whitespace-nowrap" }, alert.headline),
      extraCount > 0
        ? m("span", { class: "text-content-secondary", "data-resource-gauge-more": "" }, `+${extraCount}`)
        : null,
    ],
  );
}

export const ResourceGauge: m.Component<ResourceGaugeAttrs> = {
  view(vnode) {
    const { view, isStale, onOpen, onContextMenu, cardTrigger } = vnode.attrs;
    if (view === null || !isGaugeShown(view)) return null;
    const pillAlerts = isStale ? [] : pillAlertsOf(view);
    const alert = pillAlerts[0] ?? null;
    const bars = shownBarsOf(view, isStale);
    if (alert === null && bars.length === 0) return null;
    return m(
      "div",
      {
        "data-resource-gauge": "",
        role: "group",
        "aria-label": "Workspace resources",
        class: "resource-gauge flex shrink-0 items-center gap-1",
        oncontextmenu: (event: MouseEvent) => {
          event.preventDefault();
          onContextMenu(event.clientX, event.clientY);
        },
        ...cardTrigger,
      },
      [
        alert === null ? null : pill(alert, pillAlerts.length - 1, onOpen),
        bars.map((resource) => bar(view, resource, isStale, onOpen)),
      ],
    );
  },
};

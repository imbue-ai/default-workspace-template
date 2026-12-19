/**
 * The overview: a tile per resource (each a way to its view), what is using the workspace with a way to the Apps
 * view, and the events of the last 24 hours.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal.
 */

import m from "mithril";

import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { meter } from "@imbue/workspace-ui/src/components/meter";
import { LINK_CLASS } from "@imbue/workspace-ui/src/components/page";
import { TILE_PART } from "@imbue/workspace-ui/src/themes/parts";

import type { StatsResponse, StopTarget } from "../models/api";
import { pct, plural, shownRows, size } from "../models/format";
import { miniSpark } from "./Chart";
import { EventList } from "./EventList";
import { INKS, METER_INKS, hint, section, sectionHeading } from "./parts";
import { UsageTable } from "./UsageTable";

export interface OverviewAttrs {
  stats: StatsResponse | null;
  onStop: (target: StopTarget, name: string) => void;
}

const TILE_CLASS = cardClass({
  interactive: true,
  extra:
    "tile block px-3 pt-3 pb-2.5 text-content no-underline " +
    "max-phone:grid max-phone:grid-cols-[1fr_120px] max-phone:items-center max-phone:gap-x-3 max-phone:py-2.5",
});

function tile(href: string, label: string, value: string, unit: string, graph: m.Vnode): m.Vnode {
  return m("a", { ...TILE_PART, class: TILE_CLASS, href, "aria-label": `Open the ${label} view` }, [
    m("div", { class: "mb-1 flex items-center justify-between type-title text-content max-phone:mb-0.5" }, [
      m("span", label),
      m(
        "span",
        { class: "text-content-subtlest", "aria-hidden": "true" },
        m.trust(icon("chevron-right", { size: 16 })),
      ),
    ]),
    m("div", { class: "type-heading whitespace-nowrap tabular-nums" }, [
      m("span", { "data-tile-value": label }, value),
      m("small", { class: "ml-1 type-caption text-content-subtle" }, unit),
    ]),
    graph,
  ]);
}

export const Overview: m.Component<OverviewAttrs> = {
  view({ attrs: { stats, onStop } }) {
    const history = stats?.history ?? [];
    const cpu = stats?.cpu ?? null;
    const hasCpu = cpu !== null && cpu.sampled_at !== null;
    const memoryPercent = stats === null ? null : pct(stats.memory.used, stats.memory.total);
    const diskPercent = stats === null ? null : pct(stats.disk.used, stats.disk.total);
    return m("div", { class: "view", "data-view": "overview" }, [
      section({}, [
        m("div", { class: "grid grid-cols-3 gap-2.5 max-phone:grid-cols-1 max-phone:gap-2" }, [
          tile(
            "/cpu",
            "CPU",
            cpu !== null && hasCpu ? `${Math.round(cpu.usage * 100)}%` : "--",
            cpu === null ? "" : hasCpu ? `of ${plural(cpu.cores, "core")}` : "no reading",
            miniSpark(history, "cpu", INKS.cpu, "CPU over the last 10 minutes"),
          ),
          tile(
            "/memory",
            "Memory",
            memoryPercent === null ? "--" : `${memoryPercent}%`,
            stats === null ? "" : `of ${size(stats.memory.total)}`,
            miniSpark(history, "memory", INKS.memory, "memory over the last 10 minutes"),
          ),
          tile(
            "/disk",
            "Disk",
            diskPercent === null ? "--" : `${diskPercent}%`,
            stats === null ? "" : `of ${size(stats.disk.total)}`,
            meter({
              value: (diskPercent ?? 0) / 100,
              label: "Disk in use",
              extra:
                "mt-6 max-phone:col-start-2 max-phone:row-span-2 max-phone:row-start-1 max-phone:mt-0 max-phone:self-center max-phone:h-1.5",
              fill: METER_INKS.disk,
            }),
          ),
        ]),
      ]),
      section({}, [
        sectionHeading("What's using the workspace"),
        stats !== null && stats.usage_mode !== "exact" ? hint("Memory use is approximate.") : null,
        m(UsageTable, {
          rows: stats === null ? [] : shownRows(stats.usage),
          columns: ["cpu", "mem"],
          hasHeader: true,
          onStop,
        }),
        m(
          "a",
          { class: `apps-link mt-3 block w-fit type-body no-underline ${LINK_CLASS}`, href: "/apps" },
          "Manage your apps ›",
        ),
      ]),
      section({}, [
        sectionHeading("Recent events", "last 24 hours"),
        stats === null
          ? null
          : m(EventList, { events: stats.events, emptyText: "Nothing in the last 24 hours.", hasDetailsLinks: true }),
      ]),
    ]);
  },
};

/**
 * The resource card, a menu hung above the tray's resource gauge while the pointer rests on it: for the disk, memory
 * and CPU, what is left in plain figures, what it is out of, where it is heading, and any warning in words. Each row
 * opens the System Monitor on that resource, which is where the user sees what is using it and stops things. Below
 * them, the programs the memory guard stopped lately, and the gauge's settings for the workspace's owner.
 */

import m from "mithril";
import { MENU_ROW_FOCUS, MENU_ROW_SLAB, type MenuRow } from "@imbue/workspace-ui/src/components/menu";
import {
  alertOf,
  describeCapacity,
  describeRoomLeft,
  formatAgo,
  RESOURCE_LABELS,
  type GaugeResource,
  type ResourceGaugeView,
} from "../../model/resourceGauge";

export interface ResourceCardAttrs {
  readonly view: ResourceGaugeView;
  readonly isStale: boolean;
  readonly now: Date;
  /** Whether the viewer may change the gauge's settings: the workspace's owner. */
  readonly canChangeSettings: boolean;
  readonly onOpen: (resource: GaugeResource) => void;
  readonly onOpenSettings: () => void;
}

/** The card lists what runs out first, first. */
const CARD_RESOURCES: readonly GaugeResource[] = ["disk", "memory", "cpu"];

/** A resource's row: the menu's own row slab, grown to the two or three lines a resource takes. */
const RESOURCE_ROW_CLASS =
  `flex flex-col py-1.5 text-left text-content cursor-pointer hover:bg-neutral-hover active:bg-neutral-pressed ` +
  `${MENU_ROW_SLAB} ${MENU_ROW_FOCUS}`;

function resourceRow(attrs: ResourceCardAttrs, resource: GaugeResource): MenuRow {
  const { view, isStale } = attrs;
  const alert = isStale ? null : alertOf(view, resource);
  const figure = isStale ? "Not updating" : describeRoomLeft(view.readings, resource);
  const capacity = isStale ? "" : describeCapacity(view.readings, resource);
  return {
    kind: "custom",
    key: `resource:${resource}`,
    render: () =>
      m(
        "button",
        {
          type: "button",
          role: "menuitem",
          "data-resource-card-row": resource,
          "data-severity": alert?.severity ?? "none",
          class: RESOURCE_ROW_CLASS,
          onclick: () => attrs.onOpen(resource),
        },
        [
          m("span", { class: "flex items-baseline justify-between gap-2" }, [
            m("span", { class: "text-content-subtle" }, RESOURCE_LABELS[resource]),
            m("span", { class: "font-bold", "data-resource-card-figure": "" }, figure),
          ]),
          capacity === "" ? null : m("span", { class: "text-right type-caption text-content-subtlest" }, capacity),
          alert === null
            ? null
            : m(
                "span",
                {
                  "data-resource-card-alert": "",
                  class:
                    alert.severity === "critical"
                      ? "type-caption font-medium text-content-danger"
                      : "type-caption font-medium text-content",
                },
                `! ${alert.headline}`,
              ),
        ],
      ),
  };
}

/** The card's rows, for the desktop's menu. */
export function resourceCardRows(attrs: ResourceCardAttrs): MenuRow[] {
  const stops = attrs.view.recentStops;
  const rows: MenuRow[] = CARD_RESOURCES.map((resource) => resourceRow(attrs, resource));
  if (stops.length > 0) {
    rows.push({ kind: "divider" }, { kind: "section", label: "Stopped to free memory" });
    for (const stop of stops) {
      rows.push({
        kind: "action",
        key: `stop:${stop.at}`,
        // The guard's own words, starting with a capital as a row's label does.
        label: stop.what.charAt(0).toUpperCase() + stop.what.slice(1),
        trailing: m(
          "span",
          { class: "shrink-0 type-caption text-content-subtlest" },
          formatAgo(stop.at, attrs.now.getTime()),
        ),
        onSelect: () => attrs.onOpen("memory"),
      });
    }
  }
  rows.push(
    { kind: "divider" },
    {
      kind: "custom",
      key: "hint",
      render: () =>
        m("div", { class: "px-3 py-1 type-caption text-content-subtlest" }, "Click a row to see what is using it."),
    },
  );
  if (attrs.canChangeSettings) {
    rows.push({ kind: "action", key: "settings", label: "Warnings and settings...", onSelect: attrs.onOpenSettings });
  }
  return rows;
}

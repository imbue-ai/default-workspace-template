/**
 * The Apps view: the apps the user built or installed, what each holds in memory and takes on disk, and an
 * Uninstall button that hands the app's removal to a chat. The built-in apps are the workspace itself and are not
 * listed.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { SECTION_HEADING_CLASS } from "@imbue/workspace-ui/src/components/page";

import type { AppEntry, AppsResponse } from "../models/api";
import { size } from "../models/format";
import { HINT_CLASS, section } from "./parts";

export interface AppsViewAttrs {
  apps: AppsResponse | null;
  /** The apps a chat has been asked to remove, by name: their row says so, and Uninstall can still be pressed. */
  uninstallStarted: ReadonlySet<string>;
  onUninstall: (app: AppEntry) => void;
}

// Fixed, so a long description is cut short in its cell rather than widening the table past the window.
const TABLE_CLASS = "w-full table-fixed border-collapse type-body tabular-nums";
const CELL_CLASS = "border-b border-border-subtle py-2 text-left align-middle";
// The overview breakdown's column heads.
const HEAD_CLASS = `border-b border-border pb-1.5 text-left ${SECTION_HEADING_CLASS}`;
const NUM_CLASS = "w-[96px] pl-3 text-right whitespace-nowrap max-phone:w-[72px]";
const ACTION_CLASS = "w-[104px] pl-3 text-right";
const MB = 2 ** 20;

/** A size as the other views say it, except that something under half a megabyte is not called nothing. */
function appSize(bytes: number): string {
  return bytes > 0 && bytes < MB / 2 ? "<1 MB" : size(bytes);
}

const SVG_NAMESPACE = "http://www.w3.org/2000/svg";

/** The icon's markup with the SVG namespace on its root: an image is read as XML and draws nothing without it, and
 * the registry accepts a bare ``<svg>`` (which the launcher inlines as HTML). */
export function imageSvg(icon: string): string {
  const markup = icon.trim();
  const openingTag = /^<svg\b[^>]*>/.exec(markup)?.[0] ?? "";
  if (/\sxmlns\s*=/.test(openingTag)) return markup;
  return markup.replace(/^<svg\b/, `<svg xmlns="${SVG_NAMESPACE}"`);
}

function appIcon(app: AppEntry): m.Children {
  if (app.icon === "") return m("span", { class: "inline-block size-7 shrink-0 rounded-md bg-surface-sunken" });
  // An image, so the manifest's SVG is drawn and never run.
  return m("img", {
    class: "size-7 shrink-0",
    src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(imageSvg(app.icon))}`,
    alt: "",
  });
}

function appRow(app: AppEntry, isUninstallStarted: boolean, onUninstall: (app: AppEntry) => void): m.Vnode {
  return m("tr", { key: app.name, "data-app": app.name }, [
    m(
      "td",
      { class: CELL_CLASS },
      m("div", { class: "flex items-center gap-2.5" }, [
        appIcon(app),
        m("div", { class: "min-w-0 flex-1" }, [
          m("div", { class: "font-medium text-content" }, app.display_name),
          isUninstallStarted
            ? m("div", { class: "uninstall-started type-caption text-content-subtle" }, "Uninstall started in a chat")
            : app.description === ""
              ? null
              : m("div", { class: "truncate type-caption text-content-subtle max-phone:hidden" }, app.description),
        ]),
      ]),
    ),
    m(
      "td",
      { class: `${CELL_CLASS} ${NUM_CLASS} text-content-subtle`, "data-memory": "" },
      app.memory_bytes === null ? "Stopped" : appSize(app.memory_bytes),
    ),
    m(
      "td",
      { class: `${CELL_CLASS} ${NUM_CLASS} text-content-subtle`, "data-disk": "" },
      app.disk_bytes === null ? "--" : appSize(app.disk_bytes),
    ),
    m(
      "td",
      { class: `${CELL_CLASS} ${ACTION_CLASS}` },
      m(
        Button,
        {
          sm: true,
          extra: "uninstall-button",
          "aria-label": `Uninstall ${app.display_name}`,
          onclick: () => onUninstall(app),
        },
        "Uninstall",
      ),
    ),
  ]);
}

export const AppsView: m.Component<AppsViewAttrs> = {
  view({ attrs: { apps, uninstallStarted, onUninstall } }) {
    return m("div", { class: "view", "data-view": "apps" }, [
      section({}, [
        m(
          "p",
          { class: `mb-3 ${HINT_CLASS}` },
          "The apps you built or installed. Memory is what a running app holds now; disk is its files and the data " +
            "it saved. Built-in apps are not listed.",
        ),
        apps === null
          ? null
          : apps.apps.length === 0
            ? m(
                "p",
                { class: "apps-empty type-body text-content-subtle" },
                "You have not built or installed any apps.",
              )
            : m("table", { class: `apps-table ${TABLE_CLASS}` }, [
                m(
                  "thead",
                  m("tr", [
                    m("th", { class: HEAD_CLASS }, "App"),
                    m("th", { class: `${HEAD_CLASS} ${NUM_CLASS}` }, "Memory"),
                    m("th", { class: `${HEAD_CLASS} ${NUM_CLASS}` }, "Disk"),
                    m("th", { class: `${HEAD_CLASS} ${ACTION_CLASS}` }, m("span", { class: "sr-only" }, "Actions")),
                  ]),
                ),
                m(
                  "tbody",
                  apps.apps.map((app) => appRow(app, uninstallStarted.has(app.name), onUninstall)),
                ),
              ]),
      ]),
    ]);
  },
};
